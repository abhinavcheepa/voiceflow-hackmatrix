import hmac
import hashlib
import secrets
from typing import Optional
from fastapi import Request, Header, HTTPException, status
from app.config import settings


def hash_api_key(key: str) -> str:
    """Computes SHA-256 hash of an API key for storage and constant-time validation."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


async def verify_api_key(
    request: Request,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> str:
    token: Optional[str] = None
    if authorization:
        parts = authorization.split(" ")
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]
    elif x_api_key:
        token = x_api_key

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "Missing or invalid API key"},
        )

    # 1. Compute hash of the presented token
    key_h = hash_api_key(token)

    # 2. Look up hashed key in database
    from app.storage.database import async_session
    from app.storage.models import TenantApiKey
    from sqlalchemy import select

    async with async_session() as session:
        q = select(TenantApiKey).where(
            TenantApiKey.key_hash == key_h,
            TenantApiKey.is_active == True,
            TenantApiKey.revoked_at.is_(None)
        )
        res = await session.execute(q)
        key_record = res.scalars().first()

    if key_record:
        request.state.tenant_id = key_record.tenant_id
        return token

    # 3. In test mode only, allow fallback to VOICE_CORE_API_KEY with test_tenant_01
    if settings.is_test and settings.VOICE_CORE_API_KEY:
        if hmac.compare_digest(token.encode("utf-8"), settings.VOICE_CORE_API_KEY.encode("utf-8")):
            request.state.tenant_id = "test_tenant_01"
            return token

    # In production or if no key matches: reject
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "UNAUTHORIZED", "message": "Invalid API key credentials"},
    )


def get_current_tenant_id(request: Request) -> str:
    """Extracts authenticated tenant_id from request state.
    Client-controlled X-Tenant-ID headers are completely ignored.
    """
    tenant_id = getattr(request.state, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "Tenant identity not established"},
        )
    return tenant_id


def is_trusted_backend_service(request: Request) -> bool:
    """Verify the trusted VoiceFlow backend service identity in constant time.

    Used strictly for privileged assertions such as `consent_verified` and `wer_score`.
    """
    expected = (settings.VOICEFLOW_SERVICE_TOKEN or "").strip()
    if not expected:
        return False
    presented = (request.headers.get("x-voiceflow-service-token") or "").strip()
    if not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))
