"""API token authentication.

Every /api/* route requires a Bearer token matching API_TOKEN from the env.
Exceptions:
  - /health                  — monitoring, always open
  - /api/events              — uses one-time ticket (?ticket=) generated via POST /api/events/ticket
  - /api/vapi/webhook        — secured by X-Vapi-Secret
  - /api/whatsapp/webhook    — Meta verification token / HMAC signature
  - /api/whatsapp/web/incoming — secured by X-Bridge-Token / BRIDGE_SECRET

The token is intentionally a static secret, not a session: there is one owner,
one dashboard, and no user accounts. JWT would add complexity for no gain.
"""

import hashlib
import hmac
import logging
import os
import secrets
import time
from urllib.parse import quote

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

log = logging.getLogger("voiceflow.auth")

API_TOKEN = os.getenv("API_TOKEN", "").strip()
ENV = os.getenv("ENV", "development").strip().lower()
IS_PROD = ENV in ("production", "prod")

if IS_PROD and not API_TOKEN:
    log.warning("CRITICAL: ENV=production but API_TOKEN is empty! All protected routes will reject requests.")

# Paths that skip Bearer token verification because they either:
# 1. Are public health checks
# 2. Authenticate using their own webhook secret / one-time ticket
_OPEN_PATHS = frozenset({
    "/health",
    "/health/ready",
    "/api/events",                # Verified via one-time ticket inside events.sse_endpoint
    "/api/vapi/webhook",          # Verified via X-Vapi-Secret
    "/api/whatsapp/webhook",      # Verified via Meta verify token / signature
    "/api/whatsapp/web/incoming", # Verified via X-Bridge-Token
    "/api/whatsapp/web/history",  # Verified via the same bridge token
    "/api/web-call/ticket",       # Guarded by webcall_gate based on WEBCALL_PUBLIC
    "/api/assistant/auth",        # Authenticated via ASSISTANT_PIN in assistant_auth
    "/api/assistant/status",      # Verified via session token in assistant_auth
    "/api/auth/login",            # Exchanges owner API_TOKEN for short-lived HttpOnly session
    "/api/auth/logout",           # Clears session cookie
    "/api/auth/session",          # Reports session state
})

_OPEN_PREFIXES: tuple[str, ...] = ()


def _is_open(path: str) -> bool:
    if path in _OPEN_PATHS:
        return True
    for prefix in _OPEN_PREFIXES:
        if path.startswith(prefix):
            return True
    return False


def _extract_token(request: Request) -> str | None:
    """Bearer header only — query strings are disallowed to avoid leaking tokens in logs."""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def _configured_api_token() -> str:
    return os.getenv("API_TOKEN", "").strip() or API_TOKEN


_EPHEMERAL_MEDIA_KEY = secrets.token_bytes(32)


def _media_signing_key() -> bytes:
    tok = _configured_api_token()
    return tok.encode("utf-8") if tok else _EPHEMERAL_MEDIA_KEY


SESSION_COOKIE_NAME = "vf_session"
SESSION_TTL_SECONDS = 3600


def issue_session_token(tenant_id: str = "default", ttl_seconds: int = SESSION_TTL_SECONDS) -> tuple[str, int]:
    """Issue a short-lived HMAC-signed session token for the dashboard."""
    exp = int(time.time()) + ttl_seconds
    clean_tenant = (tenant_id or "default").strip() or "default"
    msg = f"sess|{clean_tenant}|{exp}".encode("utf-8")
    sig = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    return f"{clean_tenant}.{exp}.{sig}", ttl_seconds


def verify_session_token(token: str | None) -> str | None:
    if not token or token.count(".") != 2:
        return None
    clean_tenant, exp_raw, sig = token.split(".", 2)
    try:
        exp = int(exp_raw)
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    msg = f"sess|{clean_tenant}|{exp}".encode("utf-8")
    expected = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    if hmac.compare_digest(sig, expected):
        return clean_tenant or "default"
    return None


def get_tenant_id(request: Request) -> str:
    return (request.headers.get("x-tenant-id") or "default").strip() or "default"


def sign_media_url(path: str, tenant_id: str = "default", ttl_seconds: int = 300) -> str:
    """Create a short-lived HMAC-signed URL for <audio> and download elements."""
    exp = int(time.time()) + ttl_seconds
    msg = f"{path}|{tenant_id}|{exp}".encode("utf-8")
    sig = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    sep = "&" if "?" in path else "?"
    return f"{path}{sep}tenant={quote(tenant_id)}&exp={exp}&sig={sig}"


def verify_media_signature(request: Request, path: str) -> str | None:
    sig = request.query_params.get("sig", "")
    exp_raw = request.query_params.get("exp", "")
    tenant = (request.query_params.get("tenant") or "default").strip() or "default"
    if not sig or not exp_raw:
        return None
    try:
        exp = int(exp_raw)
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    msg = f"{path}|{tenant}|{exp}".encode("utf-8")
    expected = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    if hmac.compare_digest(sig, expected):
        return tenant
    return None


def check_auth(request: Request) -> bool:
    configured = _configured_api_token()
    if not configured:
        return True
    token = _extract_token(request)
    return bool(token and hmac.compare_digest(token, configured))


def require_auth(request: Request) -> None:
    if not check_auth(request):
        raise HTTPException(status_code=401, detail="Missing or invalid API token")


def require_principal(request: Request) -> str:
    """Require an authenticated principal (Bearer API_TOKEN, Bearer session, or HttpOnly vf_session cookie)."""
    token = _extract_token(request)
    configured = _configured_api_token()
    if token:
        if configured and hmac.compare_digest(token, configured):
            return get_tenant_id(request)
        sess_tenant = verify_session_token(token)
        if sess_tenant is not None:
            return sess_tenant
    cookie_tenant = verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    if cookie_tenant is not None:
        return cookie_tenant
    if not configured:
        if ENV in ("production", "prod"):
            raise HTTPException(status_code=401, detail="Production server requires API_TOKEN")
        return get_tenant_id(request)
    raise HTTPException(status_code=401, detail="Missing or invalid API token")


def require_media_access(request: Request) -> str:
    """Authenticate recording/audio access via Bearer token OR valid short-lived HMAC signature."""
    signed_tenant = verify_media_signature(request, request.url.path)
    if signed_tenant is not None:
        return signed_tenant
    # If signature query params were supplied but invalid/expired, always reject 401
    if "sig" in request.query_params or "exp" in request.query_params:
        raise HTTPException(status_code=401, detail="Invalid or expired signed URL")
    return require_principal(request)


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Reject requests to protected paths that lack a valid API_TOKEN."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path.rstrip("/")

        # Open paths pass through to their respective endpoint security checks
        if _is_open(path):
            return await call_next(request)

        # In production without an API_TOKEN, reject all protected API routes
        if IS_PROD and not API_TOKEN and path.startswith("/api"):
            return JSONResponse(
                {"detail": "Production server requires API_TOKEN to be configured"},
                status_code=401,
            )

        # In development without an API_TOKEN, allow open access for convenience
        if not API_TOKEN:
            return await call_next(request)

        # Everything under /api/* requires the valid Bearer token, session token, or valid signed media URL
        if path.startswith("/api"):
            if (path.startswith("/api/calls/") or path.startswith("/api/voice/cloned-audios/play/")) and verify_media_signature(request, request.url.path) is not None:
                return await call_next(request)
            if verify_session_token(request.cookies.get(SESSION_COOKIE_NAME)) is not None:
                return await call_next(request)
            token = _extract_token(request)
            if token and (hmac.compare_digest(token, API_TOKEN) or verify_session_token(token) is not None):
                return await call_next(request)
            return JSONResponse(
                {"detail": "Missing or invalid API token"},
                status_code=401,
            )

        return await call_next(request)
