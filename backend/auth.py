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
import threading
import time
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

import db

log = logging.getLogger("voiceflow.auth")

API_TOKEN = os.getenv("API_TOKEN", "").strip()
ENV = (os.getenv("ENV") or "production").strip().lower()
IS_PROD = ENV in ("production", "prod")


def _is_dev_open() -> bool:
    """Open (no-auth) mode is enabled ONLY when ENV is explicitly 'development'."""
    return (ENV or "").strip().lower() == "development" and not IS_PROD


def _no_login_needed() -> bool:
    """Development without an API_TOKEN is open only until an owner passphrase exists."""
    return _is_dev_open() and not db.has_any_owner_credential()


if not _is_dev_open() and not API_TOKEN:
    log.warning("CRITICAL: ENV=%s (non-development) but API_TOKEN is empty! All protected routes will reject requests.", ENV)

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
    "/api/auth/login",            # Exchanges owner credential/API_TOKEN for short-lived HttpOnly session
    "/api/auth/logout",           # Revokes session server-side and clears session cookies
    "/api/auth/session",          # Reports session state
    "/api/auth/bootstrap",        # First-owner passphrase setup (only when unbootstrapped)
    "/api/auth/bootstrap/status", # Reports whether first-owner credential is configured
})

_CSRF_EXEMPT_PATHS = frozenset({
    "/api/auth/login",
    "/api/auth/bootstrap",
})
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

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
CSRF_COOKIE_NAME = "vf_csrf"
SESSION_TTL_SECONDS = 3600

_PASSWORD_HASHER = PasswordHasher()

LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
LOGIN_WINDOW_SECONDS = int(os.getenv("LOGIN_WINDOW_SECONDS", "300"))
LOGIN_LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "300"))
_LOGIN_LOCK = threading.Lock()
_LOGIN_ATTEMPTS: dict[str, dict] = {}


def hash_passphrase(passphrase: str) -> str:
    """Hash an owner passphrase with Argon2id."""
    return _PASSWORD_HASHER.hash(passphrase)


def verify_passphrase(passphrase: str, password_hash: str) -> bool:
    """Verify an owner passphrase against a stored Argon2id hash."""
    if not passphrase or not password_hash:
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, passphrase))
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def is_https_request(request: Request) -> bool:
    """Return True when the request arrived over HTTPS (direct or via X-Forwarded-Proto)."""
    if request.url.scheme.lower() == "https":
        return True
    xfp = request.headers.get("x-forwarded-proto", "")
    return xfp.split(",")[0].strip().lower() == "https"


def login_rate_limit_key(request: Request, tenant_id: str = "default") -> str:
    client_ip = request.client.host if request.client else "unknown"
    clean_tenant = (tenant_id or "default").strip() or "default"
    return f"{client_ip}:{clean_tenant}"


def check_login_rate_limit(key: str) -> int | None:
    """Return remaining lockout seconds if locked out, else None."""
    now = time.time()
    with _LOGIN_LOCK:
        entry = _LOGIN_ATTEMPTS.get(key)
        if not entry:
            return None
        locked_until = entry.get("locked_until", 0.0)
        if locked_until > now:
            return max(1, int(locked_until - now))
        if locked_until and locked_until <= now:
            _LOGIN_ATTEMPTS.pop(key, None)
        return None


def record_login_failure(key: str) -> int | None:
    """Record a failed login attempt; returns lockout seconds if threshold reached."""
    now = time.time()
    with _LOGIN_LOCK:
        entry = _LOGIN_ATTEMPTS.setdefault(key, {"failures": [], "locked_until": 0.0})
        cutoff = now - LOGIN_WINDOW_SECONDS
        failures = [t for t in entry["failures"] if t >= cutoff]
        failures.append(now)
        entry["failures"] = failures
        if len(failures) >= LOGIN_MAX_ATTEMPTS:
            entry["locked_until"] = now + LOGIN_LOCKOUT_SECONDS
            entry["failures"] = []
            return LOGIN_LOCKOUT_SECONDS
        return None


def clear_login_failures(key: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.pop(key, None)


def reset_login_rate_limits() -> None:
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.clear()


def issue_session(tenant_id: str = "default", ttl_seconds: int = SESSION_TTL_SECONDS) -> tuple[str, str, int]:
    """Issue a short-lived HMAC-signed session token + CSRF token backed by server-side storage."""
    now = int(time.time())
    exp = now + ttl_seconds
    clean_tenant = (tenant_id or "default").strip() or "default"
    jti = secrets.token_urlsafe(16)
    csrf_token = secrets.token_urlsafe(24)
    db.store_auth_session(jti=jti, tenant_id=clean_tenant, csrf_token=csrf_token, expires_at=exp)
    msg = f"sess|{clean_tenant}|{exp}|{jti}".encode("utf-8")
    sig = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    return f"{clean_tenant}.{exp}.{jti}.{sig}", csrf_token, ttl_seconds


def issue_session_token(tenant_id: str = "default", ttl_seconds: int = SESSION_TTL_SECONDS) -> tuple[str, int]:
    """Issue a short-lived HMAC-signed session token for the dashboard."""
    tok, _csrf, ttl = issue_session(tenant_id=tenant_id, ttl_seconds=ttl_seconds)
    return tok, ttl


def verify_session_record(token: str | None) -> dict | None:
    """Verify HMAC signature, expiry, and server-side revocation status for a session token."""
    if not token or token.count(".") != 3:
        return None
    clean_tenant, exp_raw, jti, sig = token.split(".", 3)
    try:
        exp = int(exp_raw)
    except ValueError:
        return None
    now = int(time.time())
    if exp < now:
        return None
    msg = f"sess|{clean_tenant}|{exp}|{jti}".encode("utf-8")
    expected = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    record = db.get_auth_session(jti)
    if not record:
        return None
    if record.get("revoked_at") is not None:
        return None
    if int(record.get("expires_at", 0)) < now:
        return None
    return record


def verify_session_token(token: str | None) -> str | None:
    record = verify_session_record(token)
    if record is None:
        return None
    return str(record.get("tenant_id") or "default")


def revoke_session_token(token: str | None) -> bool:
    """Revoke a session token server-side so it cannot be replayed after logout."""
    record = verify_session_record(token)
    if record is None:
        return False
    db.revoke_auth_session(record["jti"])
    return True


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
    if not configured and not db.has_any_owner_credential():
        return True
    token = _extract_token(request)
    if token and configured and hmac.compare_digest(token, configured):
        return True
    # The dashboard exchanges the owner's credential for a revocable session.
    # Tenant-specific sessions retain their existing non-owner privileges.
    return verify_session_token(token or request.cookies.get(SESSION_COOKIE_NAME)) == "default"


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
        if _no_login_needed():
            return get_tenant_id(request)
        raise HTTPException(status_code=401, detail="Production server requires API_TOKEN")
    raise HTTPException(status_code=401, detail="Missing or invalid API token")


def require_strict_principal(request: Request) -> str:
    """Require an authenticated principal in ALL environments (never open without credentials)."""
    token = _extract_token(request)
    configured = _configured_api_token()
    if token:
        if configured and hmac.compare_digest(token, configured):
            return get_tenant_id(request)
        sess_tenant = verify_session_token(token)
        if sess_tenant is not None:
            return sess_tenant
        raise HTTPException(status_code=401, detail="Missing or invalid API token")
    cookie_tenant = verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    if cookie_tenant is not None:
        return cookie_tenant
    raise HTTPException(status_code=401, detail="Authentication required")


def require_media_access(request: Request) -> str:
    """Authenticate recording/audio access via Bearer token OR valid short-lived HMAC signature."""
    signed_tenant = verify_media_signature(request, request.url.path)
    if signed_tenant is not None:
        return signed_tenant
    # If signature query params were supplied but invalid/expired, always reject 401
    if "sig" in request.query_params or "exp" in request.query_params:
        raise HTTPException(status_code=401, detail="Invalid or expired signed URL")
    return require_principal(request)


def _verify_cookie_csrf(request: Request, session_record: dict) -> JSONResponse | None:
    """Enforce X-CSRF-Token on cookie-authenticated state-changing /api/* requests."""
    if request.method not in _UNSAFE_METHODS:
        return None
    path = request.url.path.rstrip("/")
    if path in _CSRF_EXEMPT_PATHS:
        return None
    header_csrf = request.headers.get("x-csrf-token", "").strip()
    expected_csrf = str(session_record.get("csrf_token") or "")
    if not header_csrf or not expected_csrf or not hmac.compare_digest(header_csrf, expected_csrf):
        return JSONResponse({"detail": "Missing or invalid CSRF token"}, status_code=403)
    return None


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Reject requests to protected paths that lack a valid API_TOKEN or session."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path.rstrip("/")
        token = _extract_token(request)
        cookie_record = verify_session_record(request.cookies.get(SESSION_COOKIE_NAME))

        # Cookie-authenticated unsafe requests (including /api/auth/logout) must pass CSRF
        if path.startswith("/api") and not token and cookie_record is not None:
            csrf_err = _verify_cookie_csrf(request, cookie_record)
            if csrf_err is not None:
                return csrf_err

        # Open paths pass through to their respective endpoint security checks
        if _is_open(path):
            return await call_next(request)

        configured = _configured_api_token()

        # Without an API_TOKEN, only a bootstrapped owner session gets in (or anyone,
        # in explicit development before an owner exists)
        if not configured and path.startswith("/api") and not _no_login_needed():
            if cookie_record is not None:
                return await call_next(request)
            if token and verify_session_token(token) is not None:
                return await call_next(request)
            return JSONResponse(
                {"detail": "Production server requires API_TOKEN or bootstrapped owner session"},
                status_code=401,
            )

        # In explicit ENV=development without an API_TOKEN, allow open access unless an owner credential is bootstrapped
        if not configured:
            return await call_next(request)

        # Everything under /api/* requires the valid Bearer token, session token, or valid signed media URL
        if path.startswith("/api"):
            if (path.startswith("/api/calls/") or path.startswith("/api/voice/cloned-audios/play/")) and verify_media_signature(request, request.url.path) is not None:
                return await call_next(request)
            if cookie_record is not None:
                return await call_next(request)
            if token and (hmac.compare_digest(token, configured) or verify_session_token(token) is not None):
                return await call_next(request)
            return JSONResponse(
                {"detail": "Missing or invalid API token"},
                status_code=401,
            )

        return await call_next(request)
