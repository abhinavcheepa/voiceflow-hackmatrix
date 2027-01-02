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

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app import BACKEND
from app.core import activity
from app.security import admin_link
from app.core import db
from app.security import webcall_gate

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
    "/api/plans",                 # The prices on the public website
    "/api/events",                # Verified via one-time ticket inside events.sse_endpoint
    "/api/vapi/webhook",          # Verified via X-Vapi-Secret
    "/api/phone/answer",          # Verified via Plivo's signature
    "/api/phone/outgoing",        # The same, for a call we made
    "/api/phone/over",            # The same, when that call has ended
    "/api/whatsapp/webhook",      # Verified via Meta verify token / signature
    "/api/whatsapp/web/incoming", # Verified via X-Bridge-Token
    "/api/whatsapp/web/history",  # Verified via the same bridge token
    "/api/web-call/ticket",       # Guarded by webcall_gate based on WEBCALL_PUBLIC
    "/api/assistant/auth",        # Authenticated via ASSISTANT_PIN in assistant_auth
    "/api/assistant/status",      # Verified via session token in assistant_auth
    "/api/auth/login",            # Exchanges owner credential/API_TOKEN for short-lived HttpOnly session
    "/api/auth/signup",           # Creates a new business account + its own isolated workspace
    "/api/auth/verify-otp",       # Confirms a signup email with a one-time code
    "/api/auth/resend-otp",       # Re-sends the signup email code
    "/api/auth/forgot",           # Emails a code for a new password
    "/api/auth/reset",            # Sets a new password with that code
    "/api/auth/logout",           # Revokes session server-side and clears session cookies
    "/api/auth/session",          # Reports session state
    "/api/auth/bootstrap",        # First-owner passphrase setup (only when unbootstrapped)
    "/api/auth/bootstrap/status", # Reports whether first-owner credential is configured
    "/api/auth/google",           # Verifies a Google ID token against the owner allowlist
    "/api/auth/google/config",    # Public client id for the sign-in button
    "/api/customer/login",        # Customer Google login (verifies ID token, sets customer session cookie)
})

_CSRF_EXEMPT_PATHS = frozenset({
    "/api/auth/login",
    "/api/auth/google",
    "/api/auth/bootstrap",
    "/api/customer/login",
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
_SESSION_KEY_FILE = os.path.join(BACKEND, ".session_key")


def _persistent_media_key() -> bytes:
    """A stable 32-byte signing key kept in .session_key so sessions survive
    restarts (no API_TOKEN set). Without this a fresh random key each start
    invalidated every login on every restart."""
    try:
        if os.path.exists(_SESSION_KEY_FILE):
            data = open(_SESSION_KEY_FILE, encoding="utf-8").read().strip()
            if len(data) >= 64:
                return bytes.fromhex(data)
    except Exception:
        pass
    try:
        key = secrets.token_bytes(32)
        with open(_SESSION_KEY_FILE, "w", encoding="utf-8") as f:
            f.write(key.hex())
        return key
    except Exception:
        return _EPHEMERAL_MEDIA_KEY


def visitor_id(ip: str, agent: str) -> str:
    """The same phone or computer for one day, without keeping its address."""
    seen = f"visitor|{db._usage_day()}|{ip}|{agent}".encode()
    return hmac.new(_media_signing_key(), seen, hashlib.sha256).hexdigest()[:16]


def _media_signing_key() -> bytes:
    tok = _configured_api_token()
    return tok.encode("utf-8") if tok else _persistent_media_key()


SESSION_COOKIE_NAME = "vf_session"
CSRF_COOKIE_NAME = "vf_csrf"
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", str(30 * 24 * 3600)))

_PASSWORD_HASHER = PasswordHasher()
# One password check takes 64 MB, so only two run at a time; the others wait their turn.
_HASH_SLOTS = threading.BoundedSemaphore(2)

LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
LOGIN_WINDOW_SECONDS = int(os.getenv("LOGIN_WINDOW_SECONDS", "300"))
LOGIN_LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "300"))
_LOGIN_LOCK = threading.RLock()
_LOGIN_ATTEMPTS: dict[str, dict] = {}
# Checked when no such account exists, so a wrong name takes as long as a wrong password and tells nothing.
NOBODY = _PASSWORD_HASHER.hash(secrets.token_hex(16))
_EASY = frozenset("""password passwd pass admin administrator qwerty qwertyuiop asdfgh asdfghjkl abc abcd abcdef abcdefgh test
    testing welcome login user guest india bharat hello letmein iloveyou dragon monkey master secret krishna ganesh mummy papa
    dukaan shop voiceguru voiceguruai voiceflow""".split())


def hash_passphrase(passphrase: str) -> str:
    """Hash an owner passphrase with Argon2id."""
    with _HASH_SLOTS:
        return _PASSWORD_HASHER.hash(passphrase)


def verify_passphrase(passphrase: str, password_hash: str) -> bool:
    """Verify an owner passphrase against a stored Argon2id hash."""
    if not passphrase or not password_hash:
        return False
    try:
        with _HASH_SLOTS:
            return bool(_PASSWORD_HASHER.verify(password_hash, passphrase))
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def password_problem(password: str, *own_names: str) -> str | None:
    """Why a new password is too easy to guess, None if it is fine. Existing passwords are never checked."""
    letters = re.sub(r"[^a-z]", "", password.lower())
    if len(password) < 8:
        return "Password kam se kam 8 characters"
    if len(password) < 15 and not (re.search(r"[^\W\d_]", password) and re.search(r"[\d\W_]", password)):
        return "Password mein akshar aur number dono rakhein"
    if len(set(password)) < 5 or letters in _EASY or letters in {re.sub(r"[^a-z]", "", n.lower()) for n in own_names if n} - {""}:
        return "Ye password aasaani se pakda jaa sakta hai. Koi aur rakhein"
    return None


# --- Two-step login: a 6-digit code from an app such as Google Authenticator (RFC 6238) ---

def _code_at(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), step.to_bytes(8, "big"), hashlib.sha1).digest()
    start = mac[-1] & 15
    return f"{(int.from_bytes(mac[start:start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def new_two_step(tenant_id: str) -> str:
    """A new secret for the app on the phone. It counts only after two_step_confirm."""
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    db.two_step_begin(tenant_id, secret)
    return secret


def two_step_on(tenant_id: str) -> bool:
    return bool((db.two_step(tenant_id) or {}).get("is_on"))


def two_step_confirm(tenant_id: str, code: str) -> list[str] | None:
    """Switch it on once the phone shows the right code. Returns the codes for a lost phone, shown only this once."""
    if two_step_on(tenant_id) or not code_fits(tenant_id, code):
        return None
    codes = [secrets.token_hex(5) for _ in range(8)]
    db.two_step_on(tenant_id, [_recovery_hash(c) for c in codes])
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def code_fits(tenant_id: str, code: str) -> bool:
    """The code the phone shows now, or 30 seconds to either side, or one for a lost phone. Each works once."""
    saved, typed = db.two_step(tenant_id), re.sub(r"[\s-]", "", code or "").lower()
    if not saved or not typed:
        return False
    now = int(time.time() // 30)
    for step in (now, now - 1, now + 1):
        if hmac.compare_digest(_code_at(saved["secret"], step).encode(), typed.encode()):
            return db.two_step_use(tenant_id, step)
    return bool(saved["is_on"]) and db.two_step_use_recovery(tenant_id, _recovery_hash(typed))


def device_name(agent: str) -> str:
    """'Chrome, Windows' from what the browser says about itself."""
    def first(names):
        return next((name for mark, name in names if mark in agent), "")
    browser = first((("Edg", "Edge"), ("OPR", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox", "Firefox"),
                     ("FxiOS", "Firefox"), ("Chrome", "Chrome"), ("CriOS", "Chrome"), ("Safari", "Safari")))
    system = first((("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Mac OS", "Mac"),
                    ("Linux", "Linux")))
    return ", ".join(filter(None, (browser, system)))


def is_https_request(request: Request) -> bool:
    """Return True when the request arrived over HTTPS (direct or via X-Forwarded-Proto)."""
    if request.url.scheme.lower() == "https":
        return True
    xfp = request.headers.get("x-forwarded-proto", "")
    return xfp.split(",")[0].strip().lower() == "https"


def login_rate_limit_key(request: Request, tenant_id: str = "default") -> str:
    client_ip = webcall_gate.get_real_client_ip(request)  # behind a proxy, request.client is the same for everyone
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


def take_login_try(key: str) -> int | None:
    """Count a guess before it is checked, so that many sent at once get no extra ones. Seconds to wait when none is left."""
    with _LOGIN_LOCK:
        wait = check_login_rate_limit(key)
        if wait is None:
            record_login_failure(key)
        return wait


def clear_login_failures(key: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.pop(key, None)


def reset_login_rate_limits() -> None:
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.clear()


_GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


def owner_emails() -> set[str]:
    """Emails allowed to sign in as owner via Google, from OWNER_EMAILS."""
    return {e.strip().lower() for e in os.getenv("OWNER_EMAILS", "").split(",") if e.strip()}


def _google_verified_email(claims: dict, client_id: str) -> str | None:
    """Return the verified email from already-signature-verified Google ID-token
    claims (aud, issuer, email_verified and expiry all checked), else None.
    Caller MUST verify the token's signature first (tokeninfo endpoint or JWKS)."""
    if not client_id or not claims:
        return None
    if claims.get("aud") != client_id:
        return None
    if claims.get("iss") not in _GOOGLE_ISSUERS:
        return None
    if str(claims.get("email_verified")).lower() != "true":
        return None
    try:
        if int(claims.get("exp", 0)) <= int(time.time()):
            return None
    except (TypeError, ValueError):
        return None
    email = str(claims.get("email", "")).strip().lower()
    return email or None


def google_owner_tenant(claims: dict, client_id: str, allow: set[str]) -> str | None:
    """Decide if signature-verified Google ID-token claims are an allow-listed owner.
    Returns the tenant on success, else None."""
    if not allow:
        return None
    email = _google_verified_email(claims, client_id)
    if not email or email not in allow:
        return None
    return "default"


def google_customer_identity(claims: dict, client_id: str) -> tuple[str, str] | None:
    """Validate signature-verified Google ID-token claims for a customer (any
    verified Google account). Returns (email, name) on success, else None."""
    email = _google_verified_email(claims, client_id)
    if not email:
        return None
    return (email, str(claims.get("name", "")).strip())


def issue_session(tenant_id: str = "default", ttl_seconds: int = SESSION_TTL_SECONDS, role: str = "owner", phone: str | None = None,
                  request: Request | None = None) -> tuple[str, str, int]:
    """Issue a short-lived HMAC-signed session token + CSRF token backed by server-side storage.
    The request names the device in the list of logins."""
    now = int(time.time())
    exp = now + ttl_seconds
    clean_tenant = (tenant_id or "default").strip() or "default"
    jti = secrets.token_urlsafe(16)
    csrf_token = secrets.token_urlsafe(24)
    db.store_auth_session(jti=jti, tenant_id=clean_tenant, csrf_token=csrf_token, expires_at=exp, role=role, phone=phone,
                          device=device_name(request.headers.get("user-agent", "")) if request else "",
                          place=webcall_gate.mask_ip(webcall_gate.get_real_client_ip(request)) if request else "")
    msg = f"sess|{clean_tenant}|{exp}|{jti}".encode("utf-8")
    sig = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    return f"{clean_tenant}.{exp}.{jti}.{sig}", csrf_token, ttl_seconds


def signed_jti(token: str | None) -> str | None:
    """The session id, if this server signed the token and it has not expired. It may have been revoked since."""
    if not token or token.count(".") != 3:
        return None
    clean_tenant, exp_raw, jti, sig = token.split(".", 3)
    try:
        exp = int(exp_raw)
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    msg = f"sess|{clean_tenant}|{exp}|{jti}".encode("utf-8")
    expected = hmac.new(_media_signing_key(), msg, hashlib.sha256).hexdigest()
    return jti if hmac.compare_digest(sig.encode(), expected.encode()) else None


def verify_session_record(token: str | None) -> dict | None:
    """Verify HMAC signature, expiry, and server-side revocation status for a session token."""
    jti = signed_jti(token)
    record = db.get_auth_session(jti) if jti else None
    if not record:
        return None
    if record.get("revoked_at") is not None:
        return None
    if int(record.get("expires_at", 0)) < int(time.time()):
        return None
    return record


def current_login(request: Request) -> str:
    """The id of the session this request came with, "" for the API token."""
    record = verify_session_record(_extract_token(request) or request.cookies.get(SESSION_COOKIE_NAME))
    return record["jti"] if record else ""


def verify_session_token(token: str | None) -> str | None:
    record = verify_session_record(token)
    if record is None:
        return None
    if (record.get("role") or "owner") != "owner":
        return None
    return str(record.get("tenant_id") or "default")


def verify_customer_session(token: str | None) -> str | None:
    """Return the customer's phone for a valid customer-role session, else None.
    Owner endpoints never accept these (verify_session_token rejects non-owner roles)."""
    record = verify_session_record(token)
    if record is None:
        return None
    if (record.get("role") or "owner") != "customer":
        return None
    phone = str(record.get("phone") or "").strip()
    return phone or None


def revoke_session_token(token: str | None) -> bool:
    """Revoke a session token server-side so it cannot be replayed after logout."""
    record = verify_session_record(token)
    if record is None:
        return False
    db.revoke_auth_session(record["jti"])
    return True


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
    if hmac.compare_digest(sig.encode(), expected.encode()):
        return tenant
    return None


def check_auth(request: Request) -> bool:
    configured = _configured_api_token()
    if not configured and _no_login_needed():
        return True
    token = _extract_token(request)
    if token and configured and hmac.compare_digest(token.encode(), configured.encode()):
        return True
    # The dashboard exchanges the owner's credential for a revocable session.
    # Tenant-specific sessions retain their existing non-owner privileges.
    return verify_session_token(token or request.cookies.get(SESSION_COOKIE_NAME)) == "default"


def require_auth(request: Request) -> None:
    """Main owner only. A shop's own pages use require_principal: the dashboard signs out on a 401."""
    if not check_auth(request):
        raise HTTPException(status_code=401, detail="Missing or invalid API token")


# Multi-tenant note: isolation is PHYSICAL — each business has its own DB file,
# chosen by TokenAuthMiddleware from the verified session. Inside every file the
# row-level tenant_id column stays the constant "default", so these principals
# return "default" purely as that in-file filter value, never as the isolation
# boundary. The session can never be made to read another business's file by
# changing a header or URL, because the file is picked from the signed session.
def require_principal(request: Request) -> str:
    """Require an authenticated principal (Bearer API_TOKEN, Bearer session, or HttpOnly vf_session cookie)."""
    token = _extract_token(request)
    configured = _configured_api_token()
    if token:
        if configured and hmac.compare_digest(token.encode(), configured.encode()):
            return "default"
        if verify_session_token(token) is not None:
            return "default"
    if verify_session_token(request.cookies.get(SESSION_COOKIE_NAME)) is not None:
        return "default"
    if not configured:
        if _no_login_needed():
            return "default"
        raise HTTPException(status_code=401, detail="Production server requires API_TOKEN")
    raise HTTPException(status_code=401, detail="Missing or invalid API token")


def require_strict_principal(request: Request) -> str:
    """Require an authenticated principal in ALL environments (never open without credentials).
    Returns the caller's tenant: the legacy API_TOKEN owner is "default"; a dashboard
    session carries its own business's tenant, so per-tenant storage (e.g. OmniVoice
    voices) stays isolated between businesses."""
    token = _extract_token(request)
    configured = _configured_api_token()
    if token:
        if configured and hmac.compare_digest(token.encode(), configured.encode()):
            return "default"
        session_tenant = verify_session_token(token)
        if session_tenant is not None:
            return session_tenant
        raise HTTPException(status_code=401, detail="Missing or invalid API token")
    session_tenant = verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    if session_tenant is not None:
        return session_tenant
    raise HTTPException(status_code=401, detail="Authentication required")


def require_customer(request: Request) -> str:
    """Require a valid customer-role session (cookie or bearer); return the customer's phone.
    Never accepts the owner API_TOKEN or owner sessions."""
    phone = verify_customer_session(_extract_token(request))
    if phone is None:
        phone = verify_customer_session(request.cookies.get(SESSION_COOKIE_NAME))
    if phone is None:
        raise HTTPException(status_code=401, detail="Customer authentication required")
    return phone


def require_media_access(request: Request) -> str:
    """Authenticate recording/audio access via Bearer token OR valid short-lived HMAC signature."""
    signed_tenant = verify_media_signature(request, request.scope["path"])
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
    path = request.scope["path"].rstrip("/")
    if path in _CSRF_EXEMPT_PATHS:
        return None
    header_csrf = request.headers.get("x-csrf-token", "").strip()
    expected_csrf = str(session_record.get("csrf_token") or "")
    if not header_csrf or not expected_csrf or not hmac.compare_digest(header_csrf.encode(), expected_csrf.encode()):
        return JSONResponse({"detail": "Missing or invalid CSRF token"}, status_code=403)
    return None


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Reject requests to protected paths that lack a valid API_TOKEN or session."""

    async def dispatch(self, request: Request, call_next):
        # Not request.url.path: that is built from the Host header, which the visitor writes.
        path = request.scope["path"].rstrip("/")
        token = _extract_token(request)
        cookie_record = verify_session_record(request.cookies.get(SESSION_COOKIE_NAME))

        # Cookie-authenticated unsafe requests (including /api/auth/logout) must pass CSRF
        if path.startswith("/api") and not token and cookie_record is not None:
            csrf_err = _verify_cookie_csrf(request, cookie_record)
            if csrf_err is not None:
                return csrf_err

        # Resolve the authenticated session (cookie first, then bearer session token).
        record = cookie_record
        if record is None and token:
            record = verify_session_record(token)

        # Open paths pass through; still bind the tenant DB when a session exists
        # so endpoints like /api/auth/session report the right workspace.
        if _is_open(path):
            return await self._run(record, request, call_next)

        # Signed media URLs (audio playback / downloads) are self-authenticating.
        # Route the file from the session when the same-origin fetch carries the
        # cookie, so each business's recordings come from its own DB file.
        if path.startswith("/api") and (
            path.startswith("/api/calls/") or path.startswith("/api/voice/cloned-audios/play/")
        ) and verify_media_signature(request, request.scope["path"]) is not None:
            return await self._run(record, request, call_next)

        # Everything else under /api requires a valid session, EXCEPT the dev-only
        # open mode (development, no API_TOKEN, no owner credential yet) that
        # require_principal also honors. Production stays strictly closed.
        if path.startswith("/api"):
            configured = _configured_api_token()
            if token and configured and hmac.compare_digest(token.encode(), configured.encode()):
                return await call_next(request)  # legacy API_TOKEN, kept for tooling
            if record is None and path.startswith("/api/admin/") and await admin_link.from_the_owner(request):
                request.state.from_the_owner = True
                return await self._run(record, request, call_next)
            if record is None:
                if not configured and _no_login_needed():
                    return await self._run(record, request, call_next)  # dev-open: dev only, no owner credential
                return JSONResponse({"detail": "Authentication required"}, status_code=401)
            # Many routes rely on this check alone, and a customer's session names the shop's own workspace.
            if record.get("role") == "customer" and path != "/api/customer/me":
                return JSONResponse({"detail": "Owner only"}, status_code=403)
            return await self._run(record, request, call_next)

        # Non-API paths (SPA shell, static assets) pass through.
        return await call_next(request)

    async def _run(self, record, request, call_next):
        """Serve the request, then save what the business did for the owner's admin panel."""
        if record and time.time() - (record.get("seen_at") or 0) > 600:
            await run_in_threadpool(db.touch_auth_session, record["jti"])
        response = await self._serve(record, request, call_next)
        if record and record.get("role") != "customer" and response.status_code < 400:
            did = activity.label(request.method, getattr(request.scope.get("route"), "path", ""))
            if did:
                tenant = str(record.get("tenant_id") or "default")
                await run_in_threadpool(db.record_usage_event, tenant, "action", did, 0, record.get("device") or "")
        return response

    async def _serve(self, record, request, call_next):
        """Serve the request against the session's OWN tenant DB (physical isolation).
        A missing/default/customer tenant falls back to the default DB file."""
        tenant = ""
        if record:
            tenant = str(record.get("tenant_id") or "").strip()
        # current_tenant is set for every request (owner included) so outbound
        # WhatsApp reaches the right business's worker; the DB file is switched
        # only for a real non-default tenant.
        ttok = db.set_active_tenant(tenant or "default")
        try:
            if not tenant or tenant == "default":
                return await call_next(request)
            try:
                tok = db.set_active_db_path(db.tenant_db_path(tenant))
            except Exception:  # never go on: without a file of its own it would read the main owner's
                log.exception("the data of %s could not be opened", tenant)
                return JSONResponse({"detail": "Aapka data abhi nahi khul raha. Ek minute baad dobara koshish karein."}, status_code=503)
            try:
                return await call_next(request)
            finally:
                db.reset_active_db_path(tok)
        finally:
            db.reset_active_tenant(ttok)
