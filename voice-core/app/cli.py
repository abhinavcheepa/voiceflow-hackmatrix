import sys
import argparse
import asyncio
import secrets
import uuid
import datetime
from sqlalchemy import select
from app.storage.database import async_session
from app.storage.models import Tenant, TenantApiKey
from app.core.auth import hash_api_key


async def async_create_tenant(name: str, tenant_id: str = None) -> dict:
    tid = tenant_id or f"tenant_{uuid.uuid4().hex[:12]}"
    raw_key = f"vk_{secrets.token_urlsafe(32)}"
    key_h = hash_api_key(raw_key)
    key_id = f"key_{uuid.uuid4().hex[:12]}"

    async with async_session() as session:
        # Check if tenant exists
        q = select(Tenant).where(Tenant.id == tid)
        res = await session.execute(q)
        existing = res.scalars().first()
        if existing:
            raise ValueError(f"Tenant with ID '{tid}' already exists.")

        tenant = Tenant(
            id=tid,
            name=name,
            created_at=datetime.datetime.utcnow(),
        )
        session.add(tenant)

        key_rec = TenantApiKey(
            id=key_id,
            tenant_id=tid,
            key_hash=key_h,
            name="Initial Bootstrap Key",
            is_active=True,
            created_at=datetime.datetime.utcnow(),
        )
        session.add(key_rec)
        await session.commit()

    return {
        "tenant_id": tid,
        "name": name,
        "key_id": key_id,
        "api_key": raw_key,
    }


def main():
    parser = argparse.ArgumentParser(description="Voice-Core CLI management tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create_parser = subparsers.add_parser("create-tenant", help="Create a tenant and print its API key once")
    create_parser.add_argument("--name", required=True, help="Name of the tenant organization")
    create_parser.add_argument("--tenant-id", required=False, default=None, help="Optional custom tenant ID")

    args = parser.parse_args()

    if args.command == "create-tenant":
        res = asyncio.run(async_create_tenant(args.name, args.tenant_id))
        key = res['api_key']
        masked_key = f"{key[:7]}...{key[-4:]}"
        print("Tenant created successfully:")
        print(f"  Tenant ID: {res['tenant_id']}")
        print(f"  Name: {res['name']}")
        print(f"  Key ID: {res['key_id']}")
        print(f"  API Key (shown once, store securely): {key}")
        print(f"  Key fingerprint: {masked_key}")


if __name__ == "__main__":
    main()

