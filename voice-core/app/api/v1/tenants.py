import uuid
import secrets
import datetime
from typing import Optional
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select, update
from app.storage.database import async_session
from app.storage.models import TenantApiKey
from app.core.auth import hash_api_key, get_current_tenant_id

router = APIRouter(tags=["Tenants"])


class CreateKeyPayload(BaseModel):
    name: Optional[str] = "API Key"
    tenant_id: Optional[str] = None


class KeyResponsePayload(BaseModel):
    id: str
    tenant_id: str
    name: str
    api_key: Optional[str] = None
    is_active: bool
    created_at: str
    revoked_at: Optional[str] = None


@router.post("/tenants/keys")
async def create_tenant_key(payload: CreateKeyPayload, request: Request):
    caller_tenant_id = get_current_tenant_id(request)
    # Tenant keys must NOT create tenants or create keys for other tenants
    if payload.tenant_id and payload.tenant_id != caller_tenant_id and caller_tenant_id != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant API keys cannot provision keys for other tenants or create tenants."
        )
    target_tenant = caller_tenant_id

    raw_key = f"vk_{secrets.token_urlsafe(32)}"
    key_h = hash_api_key(raw_key)
    key_id = f"key_{uuid.uuid4().hex[:12]}"

    async with async_session() as session:
        key_record = TenantApiKey(
            id=key_id,
            tenant_id=target_tenant,
            key_hash=key_h,
            name=payload.name or "API Key",
            is_active=True,
            created_at=datetime.datetime.utcnow(),
        )
        session.add(key_record)
        await session.commit()

    return {
        "id": key_id,
        "tenant_id": target_tenant,
        "name": payload.name or "API Key",
        "api_key": raw_key,
        "is_active": True,
        "created_at": key_record.created_at.isoformat()
    }


@router.get("/tenants/keys")
async def list_tenant_keys(request: Request):
    caller_tenant_id = get_current_tenant_id(request)
    async with async_session() as session:
        q = select(TenantApiKey).where(TenantApiKey.tenant_id == caller_tenant_id)
        res = await session.execute(q)
        records = res.scalars().all()
        return {
            "keys": [
                {
                    "id": r.id,
                    "tenant_id": r.tenant_id,
                    "name": r.name,
                    "is_active": r.is_active,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "revoked_at": r.revoked_at.isoformat() if r.revoked_at else None,
                }
                for r in records
            ]
        }


@router.post("/tenants/keys/{key_id}/revoke")
async def revoke_tenant_key(key_id: str, request: Request):
    caller_tenant_id = get_current_tenant_id(request)
    async with async_session() as session:
        q = select(TenantApiKey).where(TenantApiKey.id == key_id)
        # Non-default tenants can only revoke their own keys
        if caller_tenant_id != "default":
            q = q.where(TenantApiKey.tenant_id == caller_tenant_id)

        res = await session.execute(q)
        key_record = res.scalars().first()
        if not key_record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Key '{key_id}' not found or unauthorized."
            )

        key_record.is_active = False
        key_record.revoked_at = datetime.datetime.utcnow()
        await session.commit()

        return {
            "id": key_id,
            "tenant_id": key_record.tenant_id,
            "status": "revoked",
            "revoked_at": key_record.revoked_at.isoformat()
        }

