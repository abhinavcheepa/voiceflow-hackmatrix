from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.storage import calling as c
from app.storage.database import Base
from app.storage.models import Tenant
from app.workers import calling_retention as retention


@pytest.mark.asyncio
async def test_calling_retention_retries_objects_and_preserves_other_shop(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/retention_test.db")
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(retention, "async_session", factory)
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=9)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with factory.begin() as db:
            for shop in ["a", "b"]:
                db.add(Tenant(id=shop, name="Synthetic fixture"))
                await db.execute(c.phone_numbers.insert().values(id=shop, tenant_id=shop, e164=shop,
                    provider="mock", status="disabled", agent_id=shop, business_hours={}, created_at=old))
                await db.execute(c.call_sessions.insert().values(id=shop, tenant_id=shop, number_id=shop,
                    provider_call_id=shop, caller_masked="***0123", caller_hash="fixture", started_at=old,
                    ended_at=old, deadline_at=old))
                await db.execute(c.call_events.insert().values(id=shop, call_id=shop, tenant_id=shop,
                    kind="end", payload={"provider": "mock", "is_mock": True}, created_at=old))
                await db.execute(c.calling_artifacts.insert().values(id=shop, call_id=shop, tenant_id=shop,
                    kind="recording", object_key=f"calling/{shop}/{shop}/fixture.wav", expires_at=old))
        store = Mock(side_effect=OSError("synthetic storage unavailable"))
        monkeypatch.setattr(retention, "remove_object", store)
        with pytest.raises(OSError):
            await retention.purge_call_artifacts({}, "a")
        store.side_effect = None
        assert await retention.purge_call_artifacts({}, "a") == 1
        assert await retention.purge_call_artifacts({}, "a") == 0
        async with factory() as db:
            assert (await db.scalars(sa.select(c.calling_artifacts.c.tenant_id))).all() == ["b"]
            assert (await db.scalars(sa.select(c.call_events.c.tenant_id))).all() == ["b"]
            assert await db.scalar(sa.select(c.call_sessions.c.caller_hash).where(c.call_sessions.c.id == "a")) is None
            assert await db.scalar(sa.select(c.call_sessions.c.caller_hash).where(c.call_sessions.c.id == "b")) == "fixture"
        async with factory.begin() as db:
            await db.execute(c.calling_artifacts.update().where(c.calling_artifacts.c.id == "b").values(
                object_key="calling/a/a/another.wav"))
        with pytest.raises(ValueError, match="namespace"):
            await retention.purge_call_artifacts({}, "b")
        queue = SimpleNamespace(enqueue_job=AsyncMock())
        await retention.schedule_call_purges({"redis": queue})
        assert queue.enqueue_job.await_count == 2
    finally:
        await engine.dispose()


def test_calling_storage_uses_private_bucket(monkeypatch):
    store = Mock()
    monkeypatch.setattr(retention, "Minio", store)
    monkeypatch.setattr(retention.settings, "S3_ENDPOINT", "https://minio-test:9000")
    monkeypatch.setattr(retention.settings, "S3_BUCKET", "calling-test")
    retention.remove_object("calling/a/a/fixture.wav")
    store.return_value.remove_object.assert_called_once_with("calling-test", "calling/a/a/fixture.wav")
    monkeypatch.setattr(retention.settings, "S3_ENDPOINT", "https://storage.invalid")
    with pytest.raises(RuntimeError, match="private"):
        retention.remove_object("unused")
