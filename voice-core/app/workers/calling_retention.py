"""Purge expired calling artifacts. Object removal is retried until acknowledged."""
import asyncio
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import sqlalchemy as sa
from minio import Minio

from app.config import settings
from app.storage import calling as c
from app.storage.database import async_session
from app.storage.models import Tenant


def remove_object(key):
    endpoint = urlparse(settings.S3_ENDPOINT or "")
    if endpoint.hostname not in {"minio", "minio-test", "localhost", "127.0.0.1"}:
        raise RuntimeError("Calling storage requires an approved private MinIO endpoint")
    client = Minio(endpoint.netloc, access_key=settings.S3_ACCESS_KEY, secret_key=settings.S3_SECRET_KEY,
                   secure=endpoint.scheme == "https")
    client.remove_object(settings.S3_BUCKET, key)


async def purge_call_artifacts(ctx, tenant_id: str):
    now = datetime.now(timezone.utc)
    async with async_session.begin() as db:
        days = (await db.execute(sa.select(c.calling_policy.c.retention_days).where(
            c.calling_policy.c.tenant_id == tenant_id))).scalar_one_or_none()
        cutoff = now - timedelta(days=7 if days is None else days)
        rows = (await db.execute(sa.select(c.calling_artifacts).where(
            c.calling_artifacts.c.tenant_id == tenant_id, c.calling_artifacts.c.expires_at <= now
        ).order_by(c.calling_artifacts.c.expires_at).limit(100).with_for_update(skip_locked=True))).mappings().all()
        for row in rows:
            key = row["object_key"]
            if key:
                if not key.startswith(f"calling/{tenant_id}/{row['call_id']}/"):
                    raise ValueError("Calling artifact belongs to a different storage namespace")
                await asyncio.to_thread(remove_object, key)
            await db.execute(c.calling_artifacts.delete().where(
                c.calling_artifacts.c.tenant_id == tenant_id, c.calling_artifacts.c.id == row["id"]))
        await db.execute(c.call_sessions.update().where(
            c.call_sessions.c.tenant_id == tenant_id, c.call_sessions.c.ended_at < cutoff
        ).values(caller_hash=None, caller_masked=None))
        await db.execute(c.call_events.delete().where(
            c.call_events.c.tenant_id == tenant_id, c.call_events.c.created_at < cutoff))
        return len(rows)


async def schedule_call_purges(ctx):
    async with async_session() as db:
        tenants = (await db.scalars(sa.select(Tenant.id))).all()
    for tenant_id in tenants:
        await ctx["redis"].enqueue_job("purge_call_artifacts", tenant_id, _job_id=f"calling-purge:{tenant_id}")
