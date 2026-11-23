import hmac
from typing import Optional
from fastapi import Header, HTTPException, status
from app.config import settings


async def verify_api_key(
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

    if not token or not settings.VOICE_CORE_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "Missing or invalid API key"},
        )

    # Constant-time comparison to prevent timing attacks
    if not hmac.compare_digest(token.encode("utf-8"), settings.VOICE_CORE_API_KEY.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "Invalid API key credentials"},
        )

    return token

