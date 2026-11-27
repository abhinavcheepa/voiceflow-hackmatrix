"""Isolated Postgres migration checks. Run with dedicated *_test databases only."""
import asyncio
import os
from urllib.parse import urlparse

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import create_async_engine


def migration_config(case):
    url = os.environ.get("CALLING_PG_" + case.upper())
    if not url:
        pytest.skip("Dedicated calling migration database is required")
    target = urlparse(url)
    if (target.hostname not in {"localhost", "127.0.0.1", "postgres-test"}
            or not target.path.endswith("_test") or target.scheme != "postgresql+asyncpg"):
        pytest.fail("Refusing to use a non-isolated migration database")
    config = Config("alembic.ini")
    config.set_main_option("custom_db_url", url)
    return config, url


async def verify_fresh_database(url):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            assert not await conn.scalar(sa.text("SELECT to_regclass('public.alembic_version')"))
    finally:
        await engine.dispose()


async def existing_tenant(url, insert):
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            if insert:
                await conn.execute(sa.text("INSERT INTO tenants (id, name) VALUES ('migration-fixture', 'Synthetic shop')"))
            assert await conn.scalar(sa.text("SELECT name FROM tenants WHERE id = 'migration-fixture'")) == "Synthetic shop"
    finally:
        await engine.dispose()


@pytest.mark.parametrize("case", ["empty", "existing"])
def test_calling_postgres_upgrade_and_drift(case):
    config, url = migration_config(case)
    asyncio.run(verify_fresh_database(url))
    if case == "existing":
        command.upgrade(config, "0005_tenants_table")
        asyncio.run(existing_tenant(url, True))
    command.upgrade(config, "head")
    command.check(config)
    if case == "existing":
        asyncio.run(existing_tenant(url, False))
    else:
        command.downgrade(config, "0005_tenants_table")
        command.upgrade(config, "head")
        command.check(config)
