"""VoiceGuru AI backend.

Serves the dashboard API and handles Vapi's webhooks. Telephony is ours —
Vapi only runs the conversation.

    uvicorn main:app --reload --port 8000
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Ensure .env is found whether started from repository root, backend/, or container
_base_dir = Path(__file__).resolve().parent
_root_dir = _base_dir.parent

if os.getenv("VF_TEST_MODE") != "1":
    if (_base_dir / ".env").is_file():
        load_dotenv(_base_dir / ".env")
    if (_root_dir / ".env").is_file():
        load_dotenv(_root_dir / ".env")
    load_dotenv()

    # If GROQ_API_KEY / CHAT_API_KEY was shadowed or empty, re-try loading with override
    if not os.getenv("GROQ_API_KEY") and not os.getenv("CHAT_API_KEY"):
        if (_base_dir / ".env").is_file():
            load_dotenv(_base_dir / ".env", override=True)
        if (_root_dir / ".env").is_file():
            load_dotenv(_root_dir / ".env", override=True)

# A key that exists in .env but is left blank returns "", and os.getenv's
# default never fires — so `CHAT_BASE_URL=` silently became an empty URL rather
# than falling back. Dropping blanks makes "left blank" mean "use the default"
# everywhere at once, instead of patching ~19 call sites.
for _key, _value in list(os.environ.items()):
    if _value == "":
        del os.environ[_key]

from app.security import logsafe  # noqa: E402

logsafe.install()  # before anything can write a line

import asyncio  # noqa: E402
import logging  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from typing import Annotated, Literal  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

import httpx  # noqa: E402

from fastapi import (  # noqa: E402
    BackgroundTasks,
    Body,
    FastAPI,
    File,
    Form,
    Header,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exception_handlers import http_exception_handler  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse  # noqa: E402
from pydantic import BaseModel, Field, ValidationError  # noqa: E402

from app.calls import asterisk_ari  # noqa: E402
from app.ai import brain  # noqa: E402
from app.core import db  # noqa: E402
from app.core import mailer  # noqa: E402
import secrets  # noqa: E402
from app.ai import kb  # noqa: E402
from app.calls import live_call  # noqa: E402
from app.chat import opt_out  # noqa: E402
from app.calls import phone_call  # noqa: E402
from app.ai import rag  # noqa: E402
from app.speech import recording  # noqa: E402
from app.calls import vapi  # noqa: E402
from app.speech import voice  # noqa: E402
from app.speech import studio  # noqa: E402
from app.speech import omnivoice_preview  # noqa: E402
from app.security import request_guard  # noqa: E402
from app.speech import indicvoice_client  # noqa: E402
from app.calls import webcall
from app.security import webcall_gate  # noqa: E402
from app.security import upload_security  # noqa: E402
from app.chat import whatsapp  # noqa: E402
from app.chat import whatsapp_web  # noqa: E402
from app.security import admin_link  # noqa: E402
from app.security import api_keys  # noqa: E402
from app.security import secrets_store  # noqa: E402
from app.shop import bill_paper  # noqa: E402
from app.shop import billing  # noqa: E402
from app.calls import campaign_calls  # noqa: E402
from app.security import egress  # noqa: E402
from app.core import load  # noqa: E402
from app.core import outbox  # noqa: E402
import recover  # noqa: E402
from app.core import saga  # noqa: E402
from app.health import watch  # noqa: E402
from app.security import assistant_auth  # noqa: E402
from app.security import auth
from app.security.auth import TokenAuthMiddleware  # noqa: E402
from app.core import events  # noqa: E402
from app.core import push  # noqa: E402
from app.core import worker  # noqa: E402

# /docs and the OpenAPI schema list every endpoint; hide them in production.
_DOCS_OFF = os.getenv("ENV", "").strip().lower() == "production"
app = FastAPI(
    title="VoiceGuru AI", version="0.1.0",
    docs_url=None if _DOCS_OFF else "/docs",
    redoc_url=None if _DOCS_OFF else "/redoc",
    openapi_url=None if _DOCS_OFF else "/openapi.json",
)
app.include_router(studio.router)
app.include_router(billing.router)
app.include_router(bill_paper.router)
app.include_router(indicvoice_client.router)
if not auth.IS_PROD:
    app.include_router(omnivoice_preview.router)


def validate_production_omnivoice_guard() -> None:
    env = (os.getenv("ENV") or os.getenv("APP_ENV") or "production").strip().lower()
    flag = os.getenv("ENABLE_OMNIVOICE_PREVIEW", "").strip().lower()
    if env in ("production", "prod") and flag in ("1", "true", "yes", "on"):
        raise RuntimeError("Refusing to start in production with ENABLE_OMNIVOICE_PREVIEW enabled (CC-BY-NC weights).")

log = logging.getLogger("voiceflow")

NO_CREDITS = "Is mahine ke credits khatam ho gaye. Menu mein Credits page se aur lein."
PLAIN_ERROR = "Yeh suvidha abhi uplabdh nahi hai. Thodi der baad dobara koshish karein."
_TECHNICAL = re.compile(r"\.env\b|[A-Z]{2,}_[A-Z_]{2,}|\bpolicy\b|\bbridge\b|https?://|localhost|127\.0\.0\.1|not installed")


@app.exception_handler(HTTPException)
async def plain_errors(request: Request, exc: HTTPException):
    """Setup details help only the main owner; a shop or a visitor gets a plain sentence instead."""
    if isinstance(exc.detail, str) and _TECHNICAL.search(exc.detail) and not auth.check_auth(request):
        log.warning("%s %s -> %s %s", request.method, request.url.path, exc.status_code, exc.detail)
        exc = HTTPException(exc.status_code, PLAIN_ERROR, exc.headers)
    return await http_exception_handler(request, exc)


@app.middleware("http")
async def surface_errors(request: Request, call_next):
    """Turn any unhandled exception into JSON the browser can actually read.

    Without this, an exception escapes to Starlette's outermost error handler,
    which sits ABOVE the CORS middleware — so the 500 arrives with no
    Access-Control-Allow-Origin header and the browser reports a CORS failure
    instead of the real cause. Every provider error looked like a CORS bug.

    Registered BEFORE CORSMiddleware on purpose: add_middleware prepends, so
    whatever is added last ends up outermost. CORS must stay outermost to wrap
    these responses.
    """
    try:
        return await call_next(request)
    except httpx.HTTPStatusError as e:
        # Providers explain themselves in the response body — pass that through
        # rather than a generic 500.
        detail = f"{e.request.url.host} returned {e.response.status_code}: {e.response.text[:400]}"
        log.warning("%s %s -> %s", request.method, request.url.path, detail)
        return JSONResponse({"detail": detail if auth.check_auth(request) else PLAIN_ERROR}, status_code=502)
    except OverflowError:  # an id or a limit too big for the database: made up by whoever sent it
        return JSONResponse({"detail": "Ye number bahut bada hai."}, status_code=422)
    except db._dbdriver.IntegrityError as e:  # points to something deleted meanwhile, or exists already; nothing was saved
        log.warning("%s %s refused by the database: %s", request.method, request.url.path, e)
        return JSONResponse({"detail": "Save nahi hua: ye pehle se maujood hai ya hata diya gaya hai. Page refresh karke dobara koshish karein."}, status_code=409)
    except Exception as e:  # noqa: BLE001
        log.exception("%s %s failed", request.method, request.url.path)
        detail = f"{type(e).__name__}: {e}" if auth.check_auth(request) else PLAIN_ERROR
        return JSONResponse({"detail": detail}, status_code=500)


app.add_middleware(TokenAuthMiddleware)
app.add_middleware(request_guard.RequestGuard)


def _allowed_origins(listed: str | None, production: bool) -> list[str]:
    """Other websites that may read this API from a visitor's browser. Our own pages need no entry."""
    listed = ("" if production else "http://localhost:5174,http://127.0.0.1:5174") if listed is None else listed
    origins = [o.strip().rstrip("/") for o in listed.split(",") if o.strip()]
    if "*" in origins:  # with logins allowed, "*" would let any website read a signed-in shop's data
        log.error("CORS_ORIGINS=* is ignored: name each website")
    return [o for o in origins if o != "*"]


app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(os.getenv("CORS_ORIGINS"), auth.IS_PROD),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


ShopId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{0,64}$")]  # becomes part of the login cookie
Short = Annotated[str, Field(max_length=254)]  # strangers fill these in: 30,000 letters as an email froze the site for seconds
Token = Annotated[str, Field(max_length=8000)]


class LoginRequest(BaseModel):
    token: Short = ""
    identifier: Short = ""      # email OR username
    username: Short = ""        # legacy
    password: Short = ""
    passphrase: Short = ""      # legacy
    tenant_id: Short = "default"
    code: Short = ""            # two-step login


class SignupRequest(BaseModel):
    email: Short = ""
    username: Short = ""
    password: Short = ""


class VerifyOtpRequest(BaseModel):
    email: Short = ""
    code: Short = ""


class ResendOtpRequest(BaseModel):
    email: Short = ""


class ForgotRequest(BaseModel):
    identifier: Short = ""      # email OR username


class ResetRequest(ForgotRequest):
    code: Short = ""
    password: Short = ""


class PairRequest(BaseModel):
    phone: Short = ""


class GoogleLoginRequest(BaseModel):
    credential: Token = ""
    tenant_id: Short = "default"
    code: Short = ""


class CustomerLoginRequest(BaseModel):
    credential: Token = ""
    phone: Short = ""
    tenant_id: ShopId = "default"


class PasswordCheck(BaseModel):
    password: Short = ""
    code: Short = ""


class PasswordChange(BaseModel):
    current: Short = ""
    new: Short = ""


class BulkAction(BaseModel):
    what: Literal["contacts", "bookings", "bills", "stock"]
    action: Literal["delete", "status"]
    ids: list[int] = Field(min_length=1, max_length=500)
    status: str = Field("", max_length=40)


class CreditChange(BaseModel):
    limit: int | None = Field(None, ge=0, le=1_000_000)
    add: int | None = Field(None, ge=-1_000_000, le=1_000_000)


class EngineChoice(BaseModel):
    llm: str = ""
    tts: str = ""
    stt: str = ""


class Pack(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    inr: int = Field(ge=1, le=500_000)
    credits: int = Field(ge=1, le=1_000_000)


class Plans(BaseModel):
    freeCredits: int = Field(ge=0, le=1_000_000)
    packs: list[Pack] = Field(max_length=10)
    upiId: str = Field("", pattern=r"^([A-Za-z0-9._-]{2,100}@[A-Za-z][A-Za-z0-9.]{1,40})?$")  # "" = no payment by QR code
    upiName: str = Field("", max_length=60)


class PaymentCheck(BaseModel):
    arrived: bool


class BootstrapRequest(BaseModel):
    username: Short = ""
    passphrase: Short
    tenant_id: ShopId = "default"


def _owner_only() -> None:
    """For what every business shares. 403, not 401: a 401 would sign the dashboard out."""
    if db.current_tenant() != "default":
        raise HTTPException(403, "Owner only")


def _needs_credits() -> None:
    """For what runs on the owner's paid services."""
    if not db.has_credits(db.current_tenant()):
        raise HTTPException(429, NO_CREDITS)


def _admin_panel_only(request: Request) -> None:
    """The admin panel answers only on this machine, or to a request the owner's laptop signed (admin_link).
    404, so the public link never shows it exists."""
    if getattr(request.state, "from_the_owner", False):
        return
    if not _from_this_computer(request):
        raise HTTPException(404, "Not Found")
    _owner_only()


def _set_session_cookies(response: Response, request: Request, tok: str, csrf_tok: str, ttl: int) -> None:
    secure = auth.is_https_request(request)
    response.set_cookie(
        key=auth.SESSION_COOKIE_NAME,
        value=tok,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        key=auth.CSRF_COOKIE_NAME,
        value=csrf_tok,
        max_age=ttl,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


@app.get("/api/auth/bootstrap/status")
def auth_bootstrap_status(tenant_id: str = "default") -> dict:
    return {
        "bootstrapped": db.has_owner_credential(tenant_id),
        "apiTokenConfigured": bool(auth._configured_api_token()),
    }


@app.post("/api/auth/bootstrap", status_code=201)
def auth_bootstrap(payload: BootstrapRequest, request: Request, response: Response) -> dict:
    if auth._configured_api_token() or db.has_any_owner_credential():
        auth.require_auth(request)
    username = (payload.username or "").strip()
    passphrase = (payload.passphrase or "").strip()
    if len(username) < 3:
        raise HTTPException(400, "ID must be at least 3 characters")
    if problem := auth.password_problem(passphrase, username):
        raise HTTPException(400, problem)
    if db.has_owner_credential(payload.tenant_id):
        raise HTTPException(409, "Owner credential is already bootstrapped")
    # shortcut: ID + password hashed together, no separate username column; add a username column if you ever need to show or change the ID on its own.
    pw_hash = auth.hash_passphrase(f"{username}\x00{passphrase}")
    if not db.create_owner_credential(payload.tenant_id, pw_hash):
        raise HTTPException(409, "Owner credential is already bootstrapped")
    tok, csrf_tok, ttl = auth.issue_session(payload.tenant_id, request=request)
    _set_session_cookies(response, request, tok, csrf_tok, ttl)
    return {
        "bootstrapped": True,
        "authenticated": True,
        "sessionToken": tok,
        "csrfToken": csrf_tok,
        "expiresIn": ttl,
        "tenantId": payload.tenant_id,
    }


def _device(request: Request) -> str:
    return auth.device_name(request.headers.get("user-agent", ""))


def _second_step(tenant: str, code: str, request: Request) -> None:
    """After the password: the code from the phone, for a business that switched two-step login on."""
    if not auth.two_step_on(tenant):
        return
    asking = {"field": "code", "needsCode": True, "message": "Phone ki authenticator app mein dikh raha 6 ank ka code daalein."}
    if not code.strip():
        raise HTTPException(403, detail=asking)
    key = f"code:{tenant}"  # per account: many addresses must not get many guesses
    wait = auth.take_login_try(key)
    if wait is None and not auth.code_fits(tenant, code):
        wait = auth.check_login_rate_limit(key)
        db.record_usage_event(tenant, "account", "Login nahi hua: galat code", 0, _device(request))
        if wait is None:
            raise HTTPException(403, detail={**asking, "message": "Ye code galat hai ya purana ho gaya. Naya code daalein."})
    if wait is not None:
        raise HTTPException(429, "Bahut baar galat koshish. Thodi der baad try karein.", headers={"Retry-After": str(wait)})
    auth.clear_login_failures(key)


@app.post("/api/auth/login")
def auth_login(payload: LoginRequest, request: Request, response: Response) -> dict:
    rl_key = auth.login_rate_limit_key(request, "users")
    identifier = (payload.identifier or payload.username or "").strip()
    one_key = f"{rl_key}:{identifier.lower()}"  # a whole class behind one address may log in at the same moment
    retry_after = auth.check_login_rate_limit(rl_key) or auth.take_login_try(one_key)
    if retry_after is not None:
        raise HTTPException(
            429, "Bahut baar galat koshish. Thodi der baad try karein.",
            headers={"Retry-After": str(retry_after)},
        )

    password = (payload.password or payload.passphrase or "").strip()
    user = db.get_user_by_login(identifier) if identifier else None
    valid = auth.verify_passphrase(password, user["password_hash"] if user else auth.NOBODY) and bool(user)

    if not valid:
        lockout = auth.record_login_failure(rl_key)
        if lockout is not None:
            raise HTTPException(
                429, "Bahut baar galat koshish. Thodi der baad try karein.",
                headers={"Retry-After": str(lockout)},
            )
        if user:
            db.record_usage_event(str(user["tenant_id"]), "account", "Login nahi hua: galat password", 0, _device(request))
        # Deliberately vague (don't reveal which of the two is wrong).
        raise HTTPException(401, detail={"field": "both", "message": "Email/username ya password galat hai"})

    auth.clear_login_failures(rl_key)
    auth.clear_login_failures(one_key)
    if not user.get("verified", 1):
        # Phase 3: email not confirmed yet — send them back to the OTP screen.
        raise HTTPException(403, detail={"field": "both", "message": "Pehle apni email verify karein.", "needsVerification": True, "email": user["email"]})
    tenant = str(user["tenant_id"])
    _second_step(tenant, payload.code, request)
    if tenant != "default":
        db.ensure_tenant_db(tenant)  # make sure this business's own workspace file exists
    db.record_usage_event(tenant, "account", "Login kiya", 0, _device(request))
    db.record_visit(_visitor(request), db.INSIDE)
    tok, csrf_tok, ttl = auth.issue_session(tenant, request=request)
    _set_session_cookies(response, request, tok, csrf_tok, ttl)
    return {
        "authenticated": True,
        "sessionToken": tok,
        "csrfToken": csrf_tok,
        "expiresIn": ttl,
        "tenantId": tenant,
        "username": user["username"],
        "email": user["email"],
    }


def _visitor(request: Request) -> str:
    return auth.visitor_id(webcall_gate.get_real_client_ip(request), request.headers.get("user-agent", ""))


SIGNUPS_PER_HOUR = 20  # per address: a whole office or class can share one
_SIGNUPS: dict[str, list[float]] = {}


@app.post("/api/auth/signup", status_code=201)
def auth_signup(payload: SignupRequest, request: Request, response: Response) -> dict:
    """Open signup: anyone can create a business account with its own isolated workspace."""
    rl_key = auth.login_rate_limit_key(request, "signup")
    retry_after = auth.check_login_rate_limit(rl_key)
    if retry_after is not None:
        raise HTTPException(
            429, "Bahut saare signup. Thodi der baad try karein.",
            headers={"Retry-After": str(retry_after)},
        )

    email = (payload.email or "").strip().lower()
    username = (payload.username or "").strip()
    password = (payload.password or "").strip()

    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(400, detail={"field": "email", "message": "Sahi email daalein"})
    if len(username) < 3 or not re.match(r"^[A-Za-z0-9_]+$", username):
        raise HTTPException(400, detail={"field": "username", "message": "Username 3+ akshar (sirf a-z, 0-9, _)"})
    if problem := auth.password_problem(password, username, email.split("@")[0]):
        raise HTTPException(400, detail={"field": "password", "message": problem})
    if db.email_exists(email):
        auth.record_login_failure(rl_key)
        raise HTTPException(409, detail={"field": "email", "message": "Ye email pehle se registered hai"})
    if db.username_exists(username):
        auth.record_login_failure(rl_key)
        raise HTTPException(409, detail={"field": "username", "message": "Ye username pehle se liya gaya hai"})

    ip = webcall_gate.get_real_client_ip(request)
    recent = [t for t in _SIGNUPS.get(ip, []) if t > time.time() - 3600]
    if len(recent) >= SIGNUPS_PER_HOUR:
        raise HTTPException(429, "Bahut saare signup. Ek ghante baad try karein.", headers={"Retry-After": "3600"})
    _SIGNUPS[ip] = [*recent, time.time()]

    tenant = "t_" + os.urandom(8).hex()
    # Phase 3: when email OTP is configured, create the account UNVERIFIED and email a
    # code — no session until it's confirmed. When OTP is not configured, the account
    # is active immediately (so no one is ever locked out before setup).
    otp_on = mailer.otp_enabled()
    with saga.steps() as undo:  # a half-made account would answer the next try with "already registered"
        undo(lambda: db.forget_new_business(tenant))
        db.ensure_tenant_db(tenant)  # brand-new empty workspace for this business
        if not db.create_user(email, username, auth.hash_passphrase(password), tenant, verified=0 if otp_on else 1):
            raise HTTPException(409, detail={"field": "email", "message": "Account pehle se mojood hai"})
        if otp_on:
            code = f"{secrets.randbelow(1000000):06d}"
            db.store_email_otp(email, auth.hash_passphrase(code), int(time.time()) + 600)
            if not mailer.send_otp(email, code):
                raise HTTPException(502, detail={"field": "email", "message": "Is email par code nahi ja paya. Email dekh lein aur thodi der baad dobara koshish karein."})
    db.record_usage_event(tenant, "account", "Account banaya", 0, _device(request))
    db.record_visit(_visitor(request), "Sign-up form bhara")
    if otp_on:
        return {"pendingVerification": True, "email": email}

    tok, csrf_tok, ttl = auth.issue_session(tenant, request=request)
    _set_session_cookies(response, request, tok, csrf_tok, ttl)
    return {
        "authenticated": True,
        "sessionToken": tok,
        "csrfToken": csrf_tok,
        "expiresIn": ttl,
        "tenantId": tenant,
        "username": username,
        "email": email,
    }


@app.post("/api/auth/verify-otp")
def auth_verify_otp(payload: VerifyOtpRequest, request: Request, response: Response) -> dict:
    email = (payload.email or "").strip().lower()
    code = (payload.code or "").strip()
    rl_key = auth.login_rate_limit_key(request, "otp")
    if auth.check_login_rate_limit(rl_key) is not None:
        raise HTTPException(429, "Bahut baar galat koshish. Thodi der baad try karein.")

    rec = db.get_email_otp(email)
    if not rec:
        raise HTTPException(400, detail={"field": "code", "message": "Code nahi mila — naya code bhejein"})
    if rec["expires_at"] < int(time.time()):
        db.delete_email_otp(email)
        raise HTTPException(400, detail={"field": "code", "message": "Code expire ho gaya. Naya bhejein."})
    if db.bump_email_otp_attempt(email) > 5:  # counted before it is checked: many sent at once get no extra tries
        raise HTTPException(429, detail={"field": "code", "message": "Bahut galat koshish. Naya code bhejein."})
    if not auth.verify_passphrase(code, rec["code_hash"]):
        auth.record_login_failure(rl_key)
        raise HTTPException(400, detail={"field": "code", "message": "Galat code"})

    tenant = db.mark_user_verified_by_email(email)
    db.delete_email_otp(email)
    auth.clear_login_failures(rl_key)
    if not tenant:
        raise HTTPException(400, detail={"field": "code", "message": "Account nahi mila"})
    db.record_usage_event(tenant, "account", "Email verify kiya", 0, _device(request))
    db.record_visit(_visitor(request), db.INSIDE)
    if tenant != "default":
        db.ensure_tenant_db(tenant)
    tok, csrf_tok, ttl = auth.issue_session(tenant, request=request)
    _set_session_cookies(response, request, tok, csrf_tok, ttl)
    return {
        "authenticated": True,
        "sessionToken": tok,
        "csrfToken": csrf_tok,
        "expiresIn": ttl,
        "tenantId": tenant,
        "email": email,
    }


@app.post("/api/auth/resend-otp")
def auth_resend_otp(payload: ResendOtpRequest, request: Request) -> dict:
    email = (payload.email or "").strip().lower()
    rl_key = auth.login_rate_limit_key(request, "otpsend")
    if auth.check_login_rate_limit(rl_key) is not None:
        raise HTTPException(429, "Bahut baar. Thodi der baad try karein.")
    auth.record_login_failure(rl_key)  # throttle resends per IP
    user = db.get_user_by_login(email)
    # Never reveal whether the email exists; only actually send for a real pending user.
    if mailer.otp_enabled() and user and not user.get("verified", 1):
        code = f"{secrets.randbelow(1000000):06d}"
        db.store_email_otp(email, auth.hash_passphrase(code), int(time.time()) + 600)
        mailer.send_otp(email, code)
    return {"ok": True}


RESET_CODES_PER_DAY = 5  # per account, five guesses each: too few to hit six digits by luck
_RESET_ASKED = "Naye password ka code mangaya"


@app.post("/api/auth/forgot")
def auth_forgot(payload: ForgotRequest, request: Request) -> dict:
    """Email a code for a new password. An unknown name is told so: sign-up tells it anyway, and silence left owners waiting."""
    rl_key = auth.login_rate_limit_key(request, "forgot")
    if auth.check_login_rate_limit(rl_key) is not None:
        raise HTTPException(429, "Bahut baar code mangaya. 5 minute baad try karein.")
    auth.record_login_failure(rl_key)  # throttle per IP
    if not mailer.otp_enabled():
        raise HTTPException(503, "Email par code bhejna abhi band hai. Humein message karein.")
    user = db.get_user_by_login(payload.identifier)
    if not user:
        raise HTTPException(404, detail={"field": "both", "message": "Is email ya username se koi account nahi hai. Spelling dekhein, ya apna username daal kar dekhein."})
    tenant = str(user["tenant_id"])
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    if sum(e["did"] == _RESET_ASKED and e["ts"] > day_ago for e in db.activity_log(tenant, 1000)) >= RESET_CODES_PER_DAY:
        raise HTTPException(429, f"Is account ke liye 24 ghante mein {RESET_CODES_PER_DAY} code ja chuke hain. Kal try karein ya humein message karein.")
    code = f"{secrets.randbelow(1000000):06d}"
    # "reset:" keeps it apart from the sign-up code: /verify-otp logs in at once, without the two-step code.
    db.store_email_otp("reset:" + user["email"], auth.hash_passphrase(code), int(time.time()) + 600)
    if not mailer.send_otp(user["email"], code, "password reset"):
        raise HTTPException(502, "Code nahi ja paya. Thodi der baad dobara koshish karein.")
    db.record_usage_event(tenant, "account", _RESET_ASKED, 0, _device(request))
    name, _, host = user["email"].partition("@")
    return {"sentTo": f"{name[:2]}***@{host}"}


@app.post("/api/auth/reset")
def auth_reset(payload: ResetRequest, request: Request) -> dict:
    """Set a new password with the emailed code and log out every device. The normal login comes after it."""
    rl_key = auth.login_rate_limit_key(request, "reset")
    if auth.check_login_rate_limit(rl_key) is not None:
        raise HTTPException(429, "Bahut baar galat koshish. 5 minute baad try karein.")
    user = db.get_user_by_login(payload.identifier)
    new = payload.password.strip()
    if problem := auth.password_problem(new, *((user["username"], user["email"].split("@")[0]) if user else ())):
        raise HTTPException(400, detail={"field": "password", "message": problem})
    key = "reset:" + user["email"] if user else ""
    rec = db.get_email_otp(key)
    # Each guess is counted before it is checked, so many sent at once get no extra tries.
    if not (rec and rec["expires_at"] >= time.time() and db.bump_email_otp_attempt(key) <= 5
            and auth.verify_passphrase(payload.code.strip(), rec["code_hash"])):
        auth.record_login_failure(rl_key)
        raise HTTPException(400, detail={"field": "code", "message": "Code galat ya purana hai. Email dekhein ya naya code mangayein."})
    db.delete_email_otp(key)
    tenant = str(user["tenant_id"])
    db.set_password(tenant, auth.hash_passphrase(new))
    db.mark_user_verified_by_email(user["email"])  # the code came from that mailbox
    db.record_usage_event(tenant, "account", "Email ke code se naya password banaya", 0, _device(request))
    _log_out(tenant, request)
    here = auth.login_rate_limit_key(request, "users")
    for key in (here, auth.login_rate_limit_key(request, "reset"), *(f"{here}:{user[n].lower()}" for n in ("email", "username"))):
        auth.clear_login_failures(key)  # the wrong passwords typed before this must not block the login now
    return {"ok": True}


def _google_claims(credential: str) -> dict | None:
    """Return Google ID-token claims via the tokeninfo endpoint (which verifies the
    signature), or None. shortcut: one HTTPS call per login; fine for low volume,
    switch to local JWKS verification if login volume grows."""
    if not credential:
        return None
    try:
        import requests
        r = requests.get("https://oauth2.googleapis.com/tokeninfo",
                         params={"id_token": credential}, timeout=5)
        if r.status_code == 200:
            return r.json()
    except requests.RequestException:
        return None
    return None


@app.get("/api/auth/google/config")
def auth_google_config() -> dict:
    """Public: the Google client id for the sign-in button (empty = not set up)."""
    return {"clientId": os.getenv("GOOGLE_CLIENT_ID", "").strip()}


@app.post("/api/auth/google")
def auth_google(payload: GoogleLoginRequest, request: Request, response: Response) -> dict:
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    allow = auth.owner_emails()
    if not client_id or not allow:
        raise HTTPException(503, "Google login is not configured (set GOOGLE_CLIENT_ID and OWNER_EMAILS in backend/.env).")

    rl_key = auth.login_rate_limit_key(request, payload.tenant_id)
    retry_after = auth.check_login_rate_limit(rl_key)
    if retry_after is not None:
        raise HTTPException(429, "Too many failed login attempts. Try again later.",
                            headers={"Retry-After": str(retry_after)})

    claims = _google_claims((payload.credential or "").strip())
    tenant = auth.google_owner_tenant(claims, client_id, allow) if claims else None
    if tenant is None:
        lockout = auth.record_login_failure(rl_key)
        if lockout is not None:
            raise HTTPException(429, "Too many failed login attempts. Try again later.",
                                headers={"Retry-After": str(lockout)})
        raise HTTPException(403, "This Google account is not an authorised owner.")

    auth.clear_login_failures(rl_key)
    _second_step(tenant, payload.code, request)
    db.record_usage_event(tenant, "account", "Google se login kiya", 0, _device(request))
    tok, csrf_tok, ttl = auth.issue_session(tenant, request=request)
    _set_session_cookies(response, request, tok, csrf_tok, ttl)
    return {"authenticated": True, "sessionToken": tok, "csrfToken": csrf_tok,
            "expiresIn": ttl, "tenantId": tenant}


@app.post("/api/customer/login")
def customer_login(payload: CustomerLoginRequest, request: Request, response: Response) -> dict:
    """Customer Google login. Upserts the account; issues a customer session only
    once the owner has approved the email<->phone link."""
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        raise HTTPException(503, "Customer login is not configured (set GOOGLE_CLIENT_ID in backend/.env).")

    rl_key = auth.login_rate_limit_key(request, "customer")
    retry_after = auth.check_login_rate_limit(rl_key)
    if retry_after is not None:
        raise HTTPException(429, "Too many attempts. Try again later.", headers={"Retry-After": str(retry_after)})

    claims = _google_claims((payload.credential or "").strip())
    identity = auth.google_customer_identity(claims, client_id) if claims else None
    if identity is None:
        lockout = auth.record_login_failure(rl_key)
        if lockout is not None:
            raise HTTPException(429, "Too many attempts. Try again later.", headers={"Retry-After": str(lockout)})
        raise HTTPException(403, "Could not verify this Google account.")

    auth.clear_login_failures(rl_key)
    email, name = identity
    account = db.customer_account_login(email, name, (payload.phone or "").strip() or None, payload.tenant_id)
    if account is None:
        raise HTTPException(500, "Could not create customer account.")

    status = account["status"]
    result = {
        "status": status,
        "needsPhone": not account.get("phone"),
        "name": account.get("name") or name,
        "email": email,
        "authenticated": False,
    }
    # A session is issued only when the owner has already approved the phone link.
    if status == "approved" and account.get("phone"):
        tok, csrf_tok, ttl = auth.issue_session(payload.tenant_id, role="customer", phone=account["phone"], request=request)
        _set_session_cookies(response, request, tok, csrf_tok, ttl)
        result.update({"authenticated": True, "csrfToken": csrf_tok, "expiresIn": ttl})
    return result


@app.get("/api/customer/me")
def customer_me(request: Request) -> dict:
    """The logged-in customer's own info. The phone comes from the session, never a query param."""
    phone = auth.require_customer(request)
    return {"phone": phone, "overview": db.customer_overview(phone) or {}}


@app.get("/api/customer-accounts")
def list_customer_accounts(request: Request, status: str = "", tenant_id: str = "default") -> dict:
    auth.require_principal(request)
    return {"accounts": db.customer_accounts_list(status.strip() or None, tenant_id)}


@app.post("/api/customer-accounts/{account_id}/approve")
def approve_customer_account(account_id: int, request: Request, tenant_id: str = "default") -> dict:
    auth.require_principal(request)
    try:
        acc = db.customer_account_set_status(account_id, "approved", tenant_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if acc is None:
        raise HTTPException(404, "Customer account not found")
    return acc


@app.post("/api/customer-accounts/{account_id}/reject")
def reject_customer_account(account_id: int, request: Request, tenant_id: str = "default") -> dict:
    auth.require_principal(request)
    acc = db.customer_account_set_status(account_id, "rejected", tenant_id)
    if acc is None:
        raise HTTPException(404, "Customer account not found")
    return acc


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict:
    cookie_tok = request.cookies.get(auth.SESSION_COOKIE_NAME)
    if cookie_tok:
        auth.revoke_session_token(cookie_tok)
    bearer_tok = auth._extract_token(request)
    if bearer_tok:
        auth.revoke_session_token(bearer_tok)
    response.delete_cookie(key=auth.SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(key=auth.CSRF_COOKIE_NAME, path="/")
    return {"authenticated": False}


# --- security page: devices, two-step login, password, who did what ------

def _own_password(tenant: str, password: str) -> None:
    """The password again before a big change, so an unlocked phone in the wrong hands is not enough."""
    user = db.get_user(tenant)
    if not user:
        return  # the main owner who signs in with Google has none
    key = f"password:{tenant}"
    wait = auth.take_login_try(key)
    if wait is None and not auth.verify_passphrase(password.strip(), user["password_hash"]):
        wait = auth.check_login_rate_limit(key)
        if wait is None:  # 403, not 401: a 401 would sign the dashboard out
            raise HTTPException(403, detail={"field": "password", "message": "Password galat hai"})
    if wait is not None:
        raise HTTPException(429, "Bahut baar galat koshish. Thodi der baad try karein.", headers={"Retry-After": str(wait)})
    auth.clear_login_failures(key)


@app.get("/api/auth/security")
def auth_security(request: Request, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    saved = db.two_step(tenant) or {}
    return {"twoStep": bool(saved.get("is_on")), "recoveryLeft": len(saved.get("recovery", [])),
            "hasPassword": db.get_user(tenant) is not None, "devices": db.logins(tenant, auth.current_login(request))}


@app.get("/api/auth/activity")
def auth_activity(limit: int = Query(100, ge=1, le=1000), tenant: str = Depends(auth.require_strict_principal)) -> list[dict]:
    return db.activity_log(tenant, limit)


def _log_out(tenant: str, request: Request, only: int | None = None) -> int:
    gone = db.revoke_logins(tenant, auth.current_login(request), only)
    if gone:
        events.hang_up(tenant)
    return gone


@app.delete("/api/auth/devices")
def auth_log_out_others(request: Request, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    gone = _log_out(tenant, request)
    db.record_usage_event(tenant, "account", "Baaki sab devices logout kiye", 0, _device(request))
    return {"loggedOut": gone}


@app.delete("/api/auth/devices/{device_id}")
def auth_log_out_device(device_id: int, request: Request, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    if not _log_out(tenant, request, device_id):
        raise HTTPException(404, "Ye device pehle hi logout ho chuka hai")
    db.record_usage_event(tenant, "account", "Ek device logout kiya", 0, _device(request))
    return {"loggedOut": 1}


@app.post("/api/auth/password")
def auth_change_password(change: PasswordChange, request: Request, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    user = db.get_user(tenant)
    if not user:
        raise HTTPException(409, "Is account mein password nahi hai, ye Google se login hota hai.")
    _own_password(tenant, change.current)
    if problem := auth.password_problem(change.new.strip(), user["username"], user["email"].split("@")[0]):
        raise HTTPException(400, detail={"field": "new", "message": problem})
    db.set_password(tenant, auth.hash_passphrase(change.new.strip()))
    db.record_usage_event(tenant, "account", "Password badla", 0, _device(request))
    return {"loggedOut": _log_out(tenant, request)}


@app.post("/api/auth/two-step/begin")
def auth_two_step_begin(check: PasswordCheck, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    _own_password(tenant, check.password)
    if auth.two_step_on(tenant):
        raise HTTPException(409, "Do-step login pehle se chalu hai.")
    secret = auth.new_two_step(tenant)
    name = (db.get_user(tenant) or {}).get("username") or "owner"
    return {"secret": secret, "qr": billing.qr(f"otpauth://totp/VoiceGuru%20AI:{name}?secret={secret}&issuer=VoiceGuru%20AI")}


@app.post("/api/auth/two-step/confirm")
def auth_two_step_confirm(check: PasswordCheck, request: Request, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    codes = auth.two_step_confirm(tenant, check.code)
    if codes is None:
        raise HTTPException(400, detail={"field": "code", "message": "Ye code galat hai ya purana ho gaya. App mein dikh raha naya code daalein."})
    db.record_usage_event(tenant, "account", "Do-step login chalu kiya", 0, _device(request))
    return {"recovery": codes}


@app.post("/api/auth/two-step/off")
def auth_two_step_off(check: PasswordCheck, request: Request, tenant: str = Depends(auth.require_strict_principal)) -> dict:
    _own_password(tenant, check.password)
    _second_step(tenant, check.code, request)
    if db.two_step_off(tenant):
        db.record_usage_event(tenant, "account", "Do-step login band kiya", 0, _device(request))
    return {"twoStep": False}


@app.get("/api/auth/session")
def auth_session(request: Request) -> dict:
    sess = auth.verify_session_token(request.cookies.get(auth.SESSION_COOKIE_NAME))
    return {"authenticated": sess is not None, "tenantId": sess or "default"}


async def run_startup_self_check() -> dict:
    """Check and print one-line status for STT, TTS, ffmpeg, LLM, and WhatsApp bridge."""
    from app.speech import recording
    stt = brain.stt_status()
    tts = voice.tts_status()
    ff = recording.ffmpeg_status()
    llm = brain.llm_status()

    wa_provider = whatsapp.PROVIDER
    wa_status = "ok"
    wa_detail = ""
    if wa_provider == "web":
        try:
            ws_data = await whatsapp_web.status()
            # "offline" without an error: the bridge answered, this account just has no WhatsApp linked.
            if ws_data.get("status") == "offline" and ws_data.get("error"):
                wa_status = "fail"
                wa_detail = "bridge offline / unreachable"
            else:
                wa_status = "ok"
                wa_detail = f"bridge reachable ({ws_data.get('status')})"
        except Exception as e:
            wa_status = "fail"
            wa_detail = f"bridge check error: {e}"
    else:
        wa_status = "ok" if whatsapp.configured() else "info"
        wa_detail = "Meta Cloud API configured" if whatsapp.configured() else "Meta credentials not set"

    print(f"[SELF-CHECK] STT:      {'OK' if stt.get('status') == 'ok' else 'FAIL'} - {stt.get('detail') or stt.get('reason')}")
    print(f"[SELF-CHECK] TTS:      {'OK' if tts.get('status') == 'ok' else 'FAIL'} - {tts.get('detail') or tts.get('reason')}")
    print(f"[SELF-CHECK] FFMPEG:   {'OK' if ff.get('status') == 'ok' else 'FAIL'} - {ff.get('detail') or ff.get('reason')}")
    print(f"[SELF-CHECK] LLM:      {'OK' if llm.get('status') == 'ok' else 'FAIL'} - {llm.get('detail') or llm.get('reason')}")
    print(f"[SELF-CHECK] WHATSAPP: {'OK' if wa_status == 'ok' else 'FAIL'} - {wa_detail}")

    return {
        "stt": stt,
        "tts": tts,
        "ffmpeg": ff,
        "llm": llm,
        "whatsapp": {"status": wa_status, "detail": wa_detail, "provider": wa_provider},
    }


@app.on_event("startup")
async def startup() -> None:
    validate_production_omnivoice_guard()
    egress.guard()
    if auth.IS_PROD and not auth.API_TOKEN:
        raise RuntimeError("FATAL: API_TOKEN must be configured when ENV=production")
    if os.getenv("WHATSAPP_PROVIDER", "web").lower() == "web":
        from app.chat import whatsapp_web
        b_tok = whatsapp_web.get_bridge_token()
        if b_tok and len(b_tok) < 32:
            raise RuntimeError("FATAL: WA_BRIDGE_TOKEN is too weak (< 32 characters)! Backend refuses to start with an insecure token (fail-closed).")
    recover.if_asked()
    db.init()
    db.init_platform()  # central users + sessions store for multi-tenant login
    secrets_store.load()  # keys changed in the admin panel, before anything uses the ones from the settings
    for tenant in db.tenant_ids():  # a login lasts 30 days, too long to wait for a schema upgrade
        try:
            db.ensure_tenant_db(tenant)
            with db.business(tenant):
                db.fail_interrupted_targets()
        except Exception as e:
            log.warning("workspace %s could not be upgraded: %s", tenant, e)
    db.fail_interrupted_targets()
    try:
        startup_purged = db.purge_old_non_allowed_messages()
        if startup_purged:
            log.info("[privacy] startup purge redacted %d expired non-allowed message(s)", startup_purged)
    except Exception as e:
        log.warning("[privacy] startup purge failed: %s", e)
    # Restore user model preferences from SQLite if persisted
    persisted_llm = db.get_setting("chat_model")
    if persisted_llm:
        brain.CHAT_MODEL = persisted_llm
        if "nvidia" in persisted_llm or "deepseek" in persisted_llm or "nemotron" in persisted_llm:
            brain.CHAT_BASE_URL = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/")
            brain.CHAT_API_KEY = lookup_key("NVIDIA_KEY_LLM_1") or lookup_key("CHAT_API_KEY")
        elif "groq" in persisted_llm or "gpt-oss" in persisted_llm:
            brain.CHAT_BASE_URL = brain.GROQ_URL
            brain.CHAT_API_KEY = lookup_key("GROQ_API_KEY")

    persisted_tts = db.get_setting("voice_provider")
    if persisted_tts:
        voice.PROVIDER = persisted_tts

    persisted_stt = db.get_setting("stt_provider")
    if persisted_stt:
        brain.STT_PROVIDER = persisted_stt

    assistant_auth.auth_manager.check_startup()
    if not os.getenv("WHATSAPP_APP_SECRET", "").strip():
        if os.getenv("ALLOW_UNSIGNED_WEBHOOKS", "").lower() in ("true", "1", "yes"):
            log.warning("SECURITY WARNING: WHATSAPP_APP_SECRET is unset! ALLOW_UNSIGNED_WEBHOOKS=true is enabled. WhatsApp webhooks are vulnerable to spoofing.")
        else:
            log.warning("WHATSAPP_APP_SECRET is unset. Inbound WhatsApp webhooks will FAIL CLOSED (HTTP 403).")
    
    app.state.self_check = await run_startup_self_check()
    # Preload Whisper in background so first call has no model loading delay
    asyncio.create_task(asyncio.to_thread(brain.preload_local_model))

    # Anything that arrived while we were down, or whose reply threw, still
    # deserves an answer — once now, then on a timer.
    asyncio.create_task(whatsapp.answer_pending())
    asyncio.create_task(whatsapp.sweep_forever())
    # Only when Asterisk is configured — a machine without it starts normally.
    if asterisk_ari.configured():
        asyncio.create_task(asterisk_ari.listen())
    asyncio.create_task(voice.warm_up())
    asyncio.create_task(worker.run_forever())
    asyncio.create_task(worker.backup_daily())
    asyncio.create_task(outbox.run_forever())
    asyncio.create_task(watch.run_forever())


@app.on_event("shutdown")
async def shutdown() -> None:
    await brain.close_http()


@app.get("/api/system/info", dependencies=[Depends(_owner_only)])
def get_system_info(request: Request) -> dict:
    """System diagnostics — requires owner Bearer token.

    Returns only the DB *filename* (not the absolute path) so the endpoint
    is safe to expose in browser dev-tools without leaking host paths.
    """
    auth.require_auth(request)
    import subprocess
    commit = "unknown"
    dirty = False
    try:
        commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
        status = subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
        dirty = bool(status)
        if dirty:
            commit = commit + "*"
    except Exception:
        pass
    instance = "docker" if (os.path.exists("/.dockerenv") or os.getenv("DOCKER_CONTAINER") == "1") else "local"
    return {
        "instance": instance,
        "db_path": os.path.basename(db.DB_PATH),   # filename only — never the absolute path
        "commit_hash": commit,
        "dirty": dirty,
        "version": "1.0.0",
        "live_allowlist_count": len(db.get_allowlist()),
    }


@app.get("/health/ready")
async def health_ready() -> dict:
    """Readiness check verifying core subsystems are initialized and responsive."""
    return {"ready": True, "worker": worker.state().get("running", False), "db": True, "checks": watch.all_good()}


@app.get("/health")
def health(request: Request) -> dict:  # not async: it reads the database for ~0.1 s, which would freeze live calls
    """Which integrations are live, for a signed-in dashboard. Everyone else learns only that it runs."""
    if not auth.check_auth(request) and not auth.verify_session_token(
            auth._extract_token(request) or request.cookies.get(auth.SESSION_COOKIE_NAME)):
        return {"ok": True}
    from app.speech import recording
    self_chk = getattr(app.state, "self_check", None)
    if not self_chk:
        self_chk = {
            "stt": brain.stt_status(),
            "tts": voice.tts_status(),
            "ffmpeg": recording.ffmpeg_status(),
            "llm": brain.llm_status(),
            "whatsapp": {"provider": whatsapp.PROVIDER, "configured": whatsapp.configured()},
        }
    from app.speech import cloning as _cloning
    from app.speech import provider_router as _provider_router
    return {
        "ok": True,
        "vapi": vapi.configured(),
        "whatsapp": whatsapp.configured(),
        "voice": voice.configured(),
        "brain": brain.configured(),
        "voiceReady": bool(voice.voice_id()),
        "stt": brain.stt_backend(),
        "ffmpeg": recording.ffmpeg_status().get("status") == "ok",
        "asterisk": asterisk_ari.configured(),
        "model": brain.CHAT_MODEL,
        # Empty until the first reply. The per-minute token cap is the ceiling
        # a live call actually runs into, and it is invisible otherwise.
        "budget": brain.budget,
        "worker": worker.state(),
        "clone": _cloning.last_result,
        "omnivoice": omnivoice_preview.last_result,
        "push": push.configured(),
        "sseClients": events.client_count(),
        "pendingJobs": db.get_pending_jobs_count(),
        "automation": worker.automation_enabled(),
        "routing": _provider_router.routing_summary(),
        "self_check": self_chk,
    }


from app.ai.provider_registry import (
    PROVIDER_REGISTRY,
    is_nvidia_enabled,
    is_provider_configured,
    check_rag_eval_gate,
    lookup_key,
)


def _effective_tts_provider() -> str:
    return (getattr(voice, "PROVIDER", "") or "edge").strip().lower() or "edge"


@app.get("/api/models/hub", dependencies=[Depends(_owner_only)])
def get_models_hub() -> dict:
    from app.security import secrets_store
    active_llm = brain.CHAT_MODEL
    active_tts = _effective_tts_provider()
    active_stt = brain.stt_backend()
    stats_by_kind = {}
    for k in ("llm", "tts", "stt"):
        try:
            stats_by_kind[k] = db.provider_stats_summary(k)
        except Exception:
            stats_by_kind[k] = {}

    providers_by_cat = {"llm": [], "tts": [], "stt": []}
    for model_id, entry in PROVIDER_REGISTRY.items():
        cat = entry["type"]
        is_conf = is_provider_configured(entry)
        key_env = entry.get("key_env")
        try:
            key_status = (
                secrets_store.status(key_env)
                if key_env
                else {"configured": True, "last4": None, "source": "local"}
            )
        except Exception:
            key_status = {"configured": is_conf, "last4": None, "source": "env" if is_conf else None}

        if cat == "llm":
            active = (active_llm == model_id) and is_conf
        elif cat == "tts":
            active = (active_tts == model_id) and is_conf
        elif cat == "stt":
            active = (active_stt == model_id)
        else:
            active = False

        badge = entry["badge"]
        if entry.get("requires_nvidia") and cat == "llm" and not check_rag_eval_gate(model_id):
            badge = "experimental: test calls only, never customer traffic"

        stats = stats_by_kind.get(cat, {}).get(model_id)
        card = {
            "id": entry["id"],
            "name": entry["name"],
            "provider": entry["provider_display"],
            "badge": badge,
            "latency": entry["latency"],
            "indicative": bool(entry.get("indicative", True)),
            "cost": entry["cost"],
            "description": entry["description"],
            "configured": is_conf,
            "is_active": active,
            "keyEnv": key_env,
            "keyStatus": key_status,
            "stats": stats,
        }
        if stats and stats.get("n"):
            pct = int(round((stats.get("success_rate") or 0) * 100)) if stats.get("success_rate") is not None else 0
            med = stats.get("median_ms", stats.get("medianMs", 0))
            p95 = stats.get("p95_ms", stats.get("p95Ms", 0))
            card["liveLatency"] = f"median {med} ms, p95 {p95} ms, {pct}% ok, n={stats['n']}"
        if "model_name" in entry:
            card["model_name"] = entry["model_name"]
        providers_by_cat[cat].append(card)

    tts_entry = PROVIDER_REGISTRY.get(active_tts, {})
    tts_configured = is_provider_configured(tts_entry) if tts_entry else False
    tts_misconfigured = not tts_configured
    if tts_misconfigured:
        key_env = tts_entry.get("key_env")
        tts_misconfigured_reason = (
            f"{active_tts} key missing ({key_env})" if key_env else f"{active_tts} key missing"
        )
    else:
        tts_misconfigured_reason = None

    from app.speech import provider_router as _provider_router
    return {
        "active": {
            "llm": active_llm,
            "llm_name": PROVIDER_REGISTRY.get(active_llm, {}).get("name", active_llm),
            "tts": active_tts,
            "tts_name": tts_entry.get("name", active_tts),
            "ttsMisconfigured": tts_misconfigured,
            "ttsMisconfiguredReason": tts_misconfigured_reason,
            "stt": active_stt,
            "stt_name": PROVIDER_REGISTRY.get(active_stt, {}).get("name", "Groq Whisper Large V3 Turbo"),
            "stt_model": PROVIDER_REGISTRY.get(active_stt, {}).get("model_name", "whisper-large-v3-turbo"),
        },
        "routing": _provider_router.routing_summary(),
        "providers": providers_by_cat,
    }


@app.get("/api/models/routing")
def get_models_routing() -> dict:
    from app.speech import provider_router
    return provider_router.routing_summary()


@app.put("/api/models/routing", dependencies=[Depends(_owner_only)])
def put_models_routing(request: Request, payload: dict = Body(...)) -> dict:
    _require_key_management_allowed(request)
    from app.speech import provider_router
    mode = (payload.get("mode") or "").strip().lower()
    try:
        provider_router.set_routing_mode(mode)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return provider_router.routing_summary()


def _usable_model(cat: str, model_id: str) -> dict:
    """The registry entry of a model that customers may get, or the reason it cannot be used."""
    # Explicit registry check (no substring matching)
    entry = PROVIDER_REGISTRY.get(model_id)
    if not entry or entry["type"] != cat:
        raise HTTPException(400, f"Unknown or unregistered model_id: '{model_id}' for type '{cat}'")
    if entry.get("retired"):
        raise HTTPException(400, entry["retired"])
    if model_id in (studio.TTS, studio.ASR):
        try:
            # This sync endpoint runs in FastAPI's worker thread. Confirm the
            # local runtime before replacing a working call provider.
            available = asyncio.run(studio.models())
            expected = "tts-1" if cat == "tts" else "whisper-1"
            if not any(model.get("id") == expected for model in available):
                raise studio.StudioError(f"VoiceStudio does not offer {expected} on this service.")
        except (studio.StudioError, ValueError) as e:
            raise HTTPException(503, str(e)) from e

    # NVIDIA_ENABLED check
    if entry.get("requires_nvidia") and not is_nvidia_enabled():
        raise HTTPException(400, f"Cannot activate {model_id}: NVIDIA endpoints are disabled. Set NVIDIA_ENABLED=1 in backend/.env to enable.")

    # Credential configuration check
    if not is_provider_configured(entry):
        raise HTTPException(
            400,
            f"Cannot activate {model_id}: Required key ({entry.get('key_env')}) is not configured (set it in Model Engine or backend/.env)",
        )
    if model_id == "local" and not brain._local_stt_available():
        raise HTTPException(400, "Whisper is not installed on this server")

    # Customer-facing RAG eval gate check for LLMs
    # TTS (Magpie) requires only NVIDIA_ENABLED=1; LLMs require BOTH NVIDIA_ENABLED=1 and eval pass (dev + held-out)
    if cat == "llm" and entry.get("eval_gate_required") and not check_rag_eval_gate(model_id):
        raise HTTPException(
            400,
            f"Cannot activate {model_id} for customer traffic: Model has not passed the RAG evaluation gate "
            f"(both dev eval and held-out run required in DB). Marked as 'experimental: test calls only, never customer traffic'."
        )
    return entry


@app.post("/api/models/switch", dependencies=[Depends(_owner_only)])
def switch_model(request: Request, payload: dict = Body(...)) -> dict:
    # 1. Bearer token auth check
    if auth.API_TOKEN and not auth.check_auth(request):
        raise HTTPException(401, "Missing or invalid API token")

    cat = payload.get("type")
    model_id = payload.get("model_id")
    if not cat or not model_id:
        raise HTTPException(400, "Missing type or model_id")

    entry = _usable_model(cat, model_id)

    # 2. Apply runtime globals and persist choice in SQLite
    if cat == "llm":
        brain.CHAT_MODEL = model_id
        brain.CHAT_BASE_URL = entry["base_url"]
        key_env = entry.get("key_env")
        if key_env:
            brain.CHAT_API_KEY = lookup_key(key_env) or brain.CHAT_API_KEY
        db.set_setting("chat_model", model_id)
        db.set_setting("chat_provider", entry["provider"])
        log.info("Switched primary LLM to %s (provider: %s)", model_id, entry["provider"])
    elif cat == "tts":
        voice.PROVIDER = model_id
        db.set_setting("voice_provider", model_id)
        db.set_setting("voice_provider_id", entry["provider"])
        log.info("Switched primary TTS to %s (provider: %s)", model_id, entry["provider"])
    elif cat == "stt":
        brain.STT_PROVIDER = model_id
        db.set_setting("stt_provider", model_id)
        db.set_setting("stt_provider_id", entry["provider"])
        log.info("Switched primary STT to %s (provider: %s)", model_id, entry["provider"])

    active_hub = get_models_hub()["active"]
    return {"ok": True, "active": active_hub}


_KEY_WRITE_TIMESTAMPS: dict[str, list[float]] = {}


def _enforce_key_write_rate(request: Request) -> None:
    ip = webcall_gate.get_real_client_ip(request)
    now = time.time()
    recent = [t for t in _KEY_WRITE_TIMESTAMPS.get(ip, []) if t >= now - 60.0]
    if len(recent) >= 10:
        raise HTTPException(429, "Too many key update requests. Please wait a minute.")
    recent.append(now)
    _KEY_WRITE_TIMESTAMPS[ip] = recent


def _require_key_management_allowed(request: Request) -> None:
    if not auth._configured_api_token():
        raise HTTPException(403, "Set API_TOKEN first before managing provider keys from UI")
    auth.require_strict_principal(request)


@app.put("/api/models/{model_id:path}/key", dependencies=[Depends(_admin_panel_only)])
def set_model_key(model_id: str, request: Request, payload: dict = Body(...)) -> dict:
    from app.security import secrets_store
    _require_key_management_allowed(request)
    _enforce_key_write_rate(request)
    entry = PROVIDER_REGISTRY.get(model_id)
    if not entry:
        raise HTTPException(404, f"Unknown provider: {model_id}")
    key_env = entry.get("key_env")
    if not key_env:
        raise HTTPException(400, f"Provider '{model_id}' does not require an API key")
    value = (payload.get("value") or "").strip()
    if not value:
        raise HTTPException(400, "Key value must not be empty (use DELETE to remove)")
    try:
        secrets_store.set(key_env, value)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True, "keyEnv": key_env, "keyStatus": secrets_store.status(key_env)}


@app.delete("/api/models/{model_id:path}/key", dependencies=[Depends(_admin_panel_only)])
def delete_model_key(model_id: str, request: Request) -> dict:
    from app.security import secrets_store
    _require_key_management_allowed(request)
    entry = PROVIDER_REGISTRY.get(model_id)
    if not entry:
        raise HTTPException(404, f"Unknown provider: {model_id}")
    key_env = entry.get("key_env")
    if not key_env:
        raise HTTPException(400, f"Provider '{model_id}' does not use an API key")
    secrets_store.delete(key_env)
    return {"ok": True, "keyEnv": key_env, "keyStatus": secrets_store.status(key_env)}


@app.post("/api/models/{model_id:path}/test", dependencies=[Depends(_owner_only)])
async def test_model_provider(model_id: str, request: Request) -> dict:
    _require_key_management_allowed(request)
    entry = PROVIDER_REGISTRY.get(model_id)
    if not entry:
        raise HTTPException(404, f"Unknown provider: {model_id}")
    cat = entry["type"]
    t0 = time.perf_counter()
    try:
        if cat == "tts":
            if model_id == "sarvam":
                audio = await voice._sarvam_speak("ok", "ritu", "hi")
            elif model_id == "edge":
                audio = await voice._edge_speak("ok", "hi-IN-SwaraNeural", "hi")
            elif model_id == "cartesia":
                audio = await voice._cartesia_speak("ok", voice.voice_id() or "default", "hi")
            elif model_id == "magpie":
                audio = await voice._magpie_speak("ok", "", "hi-IN")
            elif model_id == studio.TTS:
                models = await studio.models()
                audio = b"ok" if models is not None else b""
            elif model_id == "indicvoice":
                langs_info = await indicvoice_client.get_languages()
                if langs_info.get("model_status") != "ready":
                    raise RuntimeError("IndicVoice service/checkpoint unavailable")
                audio = b"ok"
            else:
                raise RuntimeError(f"Unsupported TTS test target: {model_id}")
            if not audio:
                raise RuntimeError("Empty audio response")
        elif cat == "stt":
            if model_id == "groq":
                headers = brain._stt_headers()
                if not headers.get("Authorization"):
                    raise RuntimeError("GROQ_API_KEY missing")
                from app.security import outbound_http
                outbound_http.check_outbound_url_policy(f"{brain.GROQ_URL}/models", purpose="stt")
                async with httpx.AsyncClient(timeout=6.0) as client:
                    r = await client.get(f"{brain.GROQ_URL}/models", headers=headers)
                    if r.status_code != 200:
                        raise RuntimeError(f"HTTP {r.status_code}")
            elif model_id == "local":
                if not brain._local_stt_available():
                    raise RuntimeError("faster-whisper not installed")
            elif model_id == "sarvam-stt":
                import io as _io, struct as _struct, wave as _wave
                if not brain._secret("SARVAM_API_KEY"):
                    raise RuntimeError("SARVAM_API_KEY missing")
                buf = _io.BytesIO()
                with _wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(_struct.pack("<4800h", *([0] * 4800)))
                await brain._transcribe_sarvam(buf.getvalue(), "test.wav", "", "hi", None)
            elif model_id == studio.ASR:
                await studio.models()
        elif cat == "llm":
            key = brain._secret(entry.get("key_env") or "CHAT_API_KEY") or brain._secret("GROQ_API_KEY")
            if not key and entry.get("key_env"):
                raise RuntimeError(f"Missing {entry['key_env']}")
            from app.security import outbound_http
            outbound_http.check_outbound_url_policy(f"{entry['base_url']}/models", purpose="llm")
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(f"{entry['base_url']}/models", headers={"Authorization": f"Bearer {key}"} if key else {})
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
        latency_ms = int((time.perf_counter() - t0) * 1000)
        db.record_provider_call(cat, model_id, True, latency_ms)
        return {"ok": True, "latencyMs": latency_ms, "error": None}
    except Exception as e:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        safe_err = webcall.mask_error(e)[:180]
        _k = brain._secret(entry.get("key_env") or "") if entry.get("key_env") else ""
        if _k and _k in safe_err:
            safe_err = safe_err.replace(_k, "***")
        try:
            db.record_provider_call(cat, model_id, False, latency_ms, error=safe_err)
        except Exception:
            pass
        return {"ok": False, "latencyMs": latency_ms, "error": safe_err}


@app.post("/api/models/benchmark", dependencies=[Depends(_owner_only)])
async def run_models_benchmark(request: Request) -> dict:
    """Measure latency across configured TTS providers and save summary."""
    _require_key_management_allowed(request)
    import json as _json
    results = []
    for mid, entry in PROVIDER_REGISTRY.items():
        if entry["type"] != "tts" or not is_provider_configured(entry) or mid == studio.TTS:
            continue
        res = await test_model_provider(mid, request)
        results.append({"id": mid, "name": entry["name"], **res})
    summary = {"ts": datetime.now(timezone.utc).isoformat(), "results": results}
    db.set_setting("benchmark:latest", _json.dumps(summary))
    return summary


@app.get("/api/models/benchmark/latest")
def get_latest_benchmark() -> dict:
    import json as _json
    raw = db.get_setting("benchmark:latest")
    if not raw:
        return {"ts": None, "results": []}
    try:
        return _json.loads(raw)
    except Exception:
        return {"ts": None, "results": []}

@app.post("/api/events/ticket")
def sse_ticket() -> dict:
    """Issue a 60-second single-use ticket to connect to the SSE stream.

    Protected by TokenAuthMiddleware (requires Bearer API_TOKEN).
    The real API token never appears in the EventSource URL or proxy logs.
    """
    return {"ticket": events.create_ticket()}


@app.get("/api/events")
async def sse_events(request: Request):
    """Server-Sent Events stream for real-time dashboard updates."""
    return await events.sse_endpoint(request)


@app.get("/api/push/vapid-key")
def push_vapid_key() -> dict:
    return {"publicKey": push.VAPID_PUBLIC_KEY}


@app.post("/api/push/subscribe")
def push_subscribe(subscription: dict = Body(...)) -> dict:
    try:
        push.subscribe(subscription)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/push/unsubscribe")
def push_unsubscribe(payload: dict = Body(...)) -> dict:
    endpoint = payload.get("endpoint", "")
    if endpoint:
        push.unsubscribe(endpoint)
    return {"ok": True}


@app.post("/api/push/test")
def push_test() -> dict:
    sent = push.notify("VoiceGuru AI Test", "Push notifications are working!", {"url": "/app"})
    return {"ok": True, "sent": sent}


@app.get("/api/system/status")
def system_status() -> dict:
    return {
        "automation": worker.automation_enabled(),
        "whatsappAutoReply": db.auto_reply_global(),
        "isMainOwner": db.current_tenant() == "default",
        "worker": worker.state(),
        "pendingJobs": db.get_pending_jobs_count(),
        "recentJobs": db.get_recent_jobs(10),
    }


@app.get("/api/doctor", dependencies=[Depends(_owner_only)])
async def get_doctor_diagnostics(request: Request) -> dict:
    """Run full diagnostic doctor checks and return results for the dashboard System Check card."""
    auth.require_auth(request)
    from app.health import doctor
    checks = await doctor.run_doctor_checks()
    return {
        "ok": all(c.get("status") != "FAIL" for c in checks),
        "checks": checks,
    }


@app.post("/api/system/controls")
def system_controls(
    automation: bool | None = Body(None),
    whatsapp_auto_reply: bool | None = Body(None),
) -> dict:
    if automation is not None:
        worker.set_automation_enabled(automation)
    if whatsapp_auto_reply is not None:
        db.set_auto_reply_global(whatsapp_auto_reply)
        events.broadcast("status_change", {"whatsappAutoReply": whatsapp_auto_reply})
    return {
        "automation": worker.automation_enabled(),
        "whatsappAutoReply": db.auto_reply_global(),
    }

# --- dashboard ----------------------------------------------------------

@app.get("/api/stats")
def stats() -> dict:
    return load.once(("stats", db.current_db_path()), db.get_stats)


@app.get("/api/calls")
def calls(limit: int = Query(50, ge=1), q: str = "", outcome: str = "",
          tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    items = db.get_calls(limit, tenant_id=tenant_id, q=q, outcome=outcome)
    for item in items:
        if item.get("recordingUrl") and item["recordingUrl"].startswith("/api/"):
            item["recordingUrl"] = auth.sign_media_url(item["recordingUrl"], tenant_id=tenant_id)
        if item.get("recordUrl") and item["recordUrl"].startswith("/api/"):
            item["recordUrl"] = auth.sign_media_url(item["recordUrl"], tenant_id=tenant_id)
    return items


def _part(name: str, work):
    """One piece of a screen. A broken piece is left out (null), the rest still shows."""
    try:
        return work()
    except Exception:  # noqa: BLE001
        log.exception("the %s part of a screen failed", name)
        return None


# What the list on a phone shows; the wide screen has room for the rest.
_CALL_ON_PHONE = ("id", "name", "intent", "language", "outcome", "campaign", "summary")


@app.get("/api/screens/dashboard")
def dashboard_screen(request: Request, view: Literal["web", "phone"] = "web",
                     tenant_id: str = Depends(auth.require_principal)) -> dict:
    """The first screen in one answer instead of six: a phone far from the server waits once, not six times."""
    is_owner = db.current_tenant() == "default"

    def recent() -> list[dict]:
        rows = db.get_calls(5, tenant_id=tenant_id)
        return [{k: r[k] for k in (_CALL_ON_PHONE if view == "phone" else (*_CALL_ON_PHONE, "duration", "time"))} for r in rows]

    return {
        "stats": _part("stats", stats),
        "hours": _part("hours", lambda: calls_by_hour(tenant_id)),
        "languages": _part("languages", languages),
        "calls": _part("calls", recent),
        "isMainOwner": is_owner,
        "health": _part("health", lambda: health(request)) if is_owner else None,
    }


@app.get("/api/calls/{call_id}")
def call_detail(call_id: str, tenant_id: str = Depends(auth.require_principal)) -> dict:
    item = db.get_call_by_id(call_id, tenant_id=tenant_id)
    if not item:
        raise HTTPException(404, "Call not found")
    if item.get("recordingUrl") and item["recordingUrl"].startswith("/api/"):
        item["recordingUrl"] = auth.sign_media_url(item["recordingUrl"], tenant_id=tenant_id)
    if item.get("recordUrl") and item["recordUrl"].startswith("/api/"):
        item["recordUrl"] = auth.sign_media_url(item["recordUrl"], tenant_id=tenant_id)
    return item


def _call_file(call_id: str, ext: str, tenant_id: str) -> str:
    owner = db.get_call_owner(call_id)
    # Fail closed: the request is already routed to this tenant's own DB file, so a
    # call missing from it (owner is None) belongs to another business — never serve
    # its file from the shared recordings dir just because the file happens to exist.
    if owner != tenant_id:
        raise HTTPException(404, "No such recording")
    try:
        p = recording.path(call_id, ext)
    except ValueError:
        raise HTTPException(400, "Bad call id")
    if not os.path.exists(p):
        raise HTTPException(404, "No such recording")
    return p


@app.get("/api/calls/{call_id}/recording")
def call_recording(call_id: str, tenant_id: str = Depends(auth.require_media_access)) -> FileResponse:
    """The whole call as one mp3 — caller and agent, in order."""
    return FileResponse(_call_file(call_id, "mp3", tenant_id), media_type="audio/mpeg",
                        filename=f"{call_id}.mp3", content_disposition_type="inline")


@app.get("/api/calls/{call_id}/record.txt")
def call_record(call_id: str, tenant_id: str = Depends(auth.require_media_access)) -> FileResponse:
    """Plain-text record: details, summary, timestamped transcript."""
    return FileResponse(_call_file(call_id, "txt", tenant_id), media_type="text/plain; charset=utf-8",
                        filename=f"{call_id}.txt")


@app.get("/api/calls-by-hour")
def calls_by_hour(tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    return load.once(("hours", db.current_db_path()), db.get_calls_by_hour)


@app.get("/api/languages")
def languages() -> list[dict]:
    return load.once(("languages", db.current_db_path()), db.get_languages)


@app.get("/api/conversations")
def conversations(summary: bool = False, tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    return db.filter_rows_by_tenant("conversations", db.get_conversations(summary=summary), tenant_id)


@app.get("/api/conversations/{conversation_id}/messages")
def conversation_messages(
    conversation_id: int, limit: int = Query(50, ge=1), tenant_id: str = Depends(auth.require_principal)
) -> dict:
    if not db.check_tenant_row("conversations", conversation_id, tenant_id):
        raise HTTPException(404, "No such conversation")
    return db.get_thread_messages(conversation_id, limit)


# --- outbound / setup ---------------------------------------------------

_E164_RE = re.compile(r"\A\+[1-9]\d{7,14}\Z")


def _normalize_e164(raw: str) -> str:
    """Strip spaces and dashes and enforce strict E.164 format (+[1-9] + 7..14 digits)."""
    cleaned = (raw or "").replace(" ", "").replace("-", "")
    if not _E164_RE.fullmatch(cleaned):
        raise HTTPException(
            422,
            "Invalid phone number: expected E.164 format (e.g. +919812345678, 8-15 digits starting with '+')",
        )
    return cleaned


@app.post("/api/calls/outbound", dependencies=[Depends(_needs_credits)])
async def outbound(number: str = Body(..., embed=True)) -> dict:
    cleaned = _normalize_e164(number)
    if opt_out.is_number_opted_out(cleaned, channel="voice"):
        raise HTTPException(403, "Outbound call blocked: recipient has opted out")
    retry_after = vapi.outbound_rate_limiter.check_and_record()
    if retry_after is not None:
        raise HTTPException(
            429,
            "Outbound call hourly rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        return await vapi.create_call(cleaned)
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.post("/api/vapi/sip-number", dependencies=[Depends(_owner_only)])
async def sip_number(sip_uri: str = Body(..., embed=True)) -> dict:
    """One-time setup: give our own PBX a Vapi SIP endpoint to dial."""
    try:
        return await vapi.register_sip_number(sip_uri)
    except RuntimeError as e:
        raise HTTPException(503, str(e))


# --- whatsapp -----------------------------------------------------------

@app.get("/api/whatsapp/webhook")
def whatsapp_verify(request: Request) -> Response:
    """Meta's subscription handshake. Must return the raw challenge, not JSON."""
    q = request.query_params
    try:
        challenge = whatsapp.verify(
            q.get("hub.mode", ""), q.get("hub.verify_token", ""), q.get("hub.challenge", "")
        )
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return Response(content=challenge, media_type="text/plain")


@app.post("/api/whatsapp/webhook")
async def whatsapp_receive(request: Request, tasks: BackgroundTasks) -> dict:
    """Ack immediately, reply in the background.

    Meta retries anything it doesn't get a 200 for within seconds, and a full
    reply (transcribe -> LLM -> synthesise -> upload) takes longer than that.
    """
    raw_body = await request.body()
    sig = request.headers.get("x-hub-signature-256")
    if not whatsapp.verify_signature(raw_body, sig):
        raise HTTPException(403, "invalid or missing webhook signature")
    import json
    try:
        payload = json.loads(raw_body)
    except Exception:
        raise HTTPException(400, "invalid json payload")
    for message in whatsapp.parse(payload):
        tasks.add_task(whatsapp.handle, message)
    return {"ok": True}


def _verify_bridge_token(token: str | None) -> None:
    import hmac
    is_prod = os.getenv("ENV", "").lower() in ("production", "prod")
    bridge_secret = whatsapp_web.get_bridge_token()
    if not bridge_secret:
        if not is_prod and os.getenv("ALLOW_UNSIGNED_WEBHOOKS", "").lower() in ("true", "1", "yes"):
            return
        raise HTTPException(401, "BRIDGE_SECRET / WA_BRIDGE_TOKEN is unset (fail closed)")
    if not token or not hmac.compare_digest(token.encode(), bridge_secret.encode()):
        raise HTTPException(401, "bad or missing bridge token")


def _bridge_tenant(x_tenant_id: str | None) -> str:
    """The business an inbound bridge message belongs to. Unknown/blank is
    rejected so a message never silently lands in the owner's DB."""
    tenant = (x_tenant_id or "").strip()
    if not db.tenant_exists(tenant):
        raise HTTPException(400, "unknown or missing X-Tenant-Id")
    return tenant


async def _handle_in_tenant(tenant: str, message: dict) -> None:
    """Run the inbound pipeline under the business the message belongs to, so it
    is stored in that tenant's DB and its reply goes out from that number.
    Set inside the background task because the request context is gone by then."""
    dtok = db.set_active_tenant(tenant)
    ptok = db.set_active_db_path(db.tenant_db_path(tenant)) if tenant != "default" else None
    try:
        await whatsapp.handle(message)
    finally:
        if ptok is not None:
            db.reset_active_db_path(ptok)
        db.reset_active_tenant(dtok)


@app.post("/api/whatsapp/web/incoming")
async def whatsapp_web_incoming(
    request: Request, tasks: BackgroundTasks,
    x_bridge_token: str | None = Header(default=None),
    x_tenant_id: str | None = Header(default=None),
) -> dict:
    """Inbound from the local wa-bridge. Same pipeline as the Meta webhook."""
    _verify_bridge_token(x_bridge_token)
    tenant = _bridge_tenant(x_tenant_id)
    payload = await request.json()
    log.info("[whatsapp:trace] backend accepted: msg_id=%s tenant=%s", payload.get("id"), tenant)
    tasks.add_task(_handle_in_tenant, tenant, whatsapp_web.parse(payload))
    return {"ok": True}


async def _store_chat_history(threads: list[dict], tasks: BackgroundTasks | None = None) -> dict:
    try:
        count, touched_phones = await asyncio.to_thread(db.import_whatsapp_history_detailed, threads)
    except (KeyError, TypeError, ValueError) as err:
        raise HTTPException(422, "Invalid WhatsApp history batch") from err
    if count:
        events.broadcast("message_update", {"history": True, "messages": count})
    if touched_phones and tasks is not None:
        try:
            from app.ai import tone_adapter
            if tone_adapter.is_globally_enabled():
                tasks.add_task(tone_adapter.maybe_refresh_for_phones, touched_phones)
        except Exception as exc:
            log.warning("tone history refresh schedule error: %s", type(exc).__name__)
    return {"threads": len(threads), "messages": count}


@app.post("/api/whatsapp/web/history")
async def whatsapp_web_history(
    tasks: BackgroundTasks,
    threads: list[dict] = Body(embed=True),
    x_bridge_token: str | None = Header(default=None),
    x_tenant_id: str | None = Header(default=None),
) -> dict:
    _verify_bridge_token(x_bridge_token)
    if whatsapp.PROVIDER != "web":
        raise HTTPException(400, "WhatsApp Web history requires the web provider")
    tenant = _bridge_tenant(x_tenant_id)
    dtok = db.set_active_tenant(tenant)
    ptok = db.set_active_db_path(db.tenant_db_path(tenant)) if tenant != "default" else None
    try:
        return await _store_chat_history(threads, tasks=tasks)
    finally:
        if ptok is not None:
            db.reset_active_db_path(ptok)
        db.reset_active_tenant(dtok)


@app.get("/api/whatsapp/status")
async def whatsapp_status(request: Request) -> dict:
    """Auth-protected status endpoint for WhatsApp connection status."""
    auth.require_principal(request)
    provider = whatsapp.PROVIDER
    bridge_reachable = False
    bridge_state = "offline"
    qr_state = "none"
    qr_data = None
    last_error = None

    if provider == "web":
        try:
            st = await whatsapp_web.status()
            s_status = st.get("status")
            bridge_state = s_status or "offline"
            qr_data = st.get("qr")
            last_error = st.get("error")
            if s_status == "offline":
                bridge_reachable = False
                qr_state = "offline"
            else:
                bridge_reachable = True
                if s_status in ("ready", "connected"):
                    qr_state = "scanned"
                elif st.get("qr") or s_status == "qr":
                    qr_state = "waiting"
                else:
                    qr_state = s_status or "none"
        except Exception as e:
            bridge_reachable = False
            bridge_state = "offline"
            qr_state = "offline"
            last_error = str(e)
    else:
        bridge_reachable = True
        bridge_state = "connected" if whatsapp.configured() else "offline"
        qr_state = "scanned" if whatsapp.configured() else "none"

    last_incoming = None
    last_incoming_time = None
    with db.connect() as conn:
        row = conn.execute(
            """SELECT c.phone, m.body, m.created_at, c.name
               FROM messages m
               JOIN conversations c ON m.conversation_id = c.id
               WHERE m.sender = 'them'
               ORDER BY m.created_at DESC LIMIT 1"""
        ).fetchone()
        if row:
            last_incoming = {
                "phone": row[0],
                "text": row[1],
                "time": row[2],
                "name": row[3],
            }
            last_incoming_time = row[2]

        if not last_error:
            # Only report error if the most recent outbound message failed.
            # If newer messages succeeded, past errors are considered resolved.
            last_outbound = conn.execute(
                "SELECT body, failed FROM messages WHERE sender = 'us' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if last_outbound and last_outbound[1] == 1:
                last_error = last_outbound[0]

    return {
        "provider": provider,
        "bridge_reachable": bridge_reachable,
        "bridge_state": bridge_state,
        "qr": qr_data,
        "qr_state": qr_state,
        "last_incoming": last_incoming,
        "last_incoming_time": last_incoming_time,
        "last_error": last_error,
        "auto_reply_mode": os.getenv("AUTO_REPLY_MODE", "allowlist").strip().lower(),
    }


@app.post("/api/whatsapp/clear-error")
def clear_whatsapp_error(request: Request) -> dict:
    auth.require_principal(request)
    with db.connect() as conn:
        conn.execute("UPDATE messages SET failed = 0 WHERE failed = 1")
    return {"ok": True}


@app.post("/api/whatsapp/allowlist")
def allowlist_add(request: Request, phone: str = Body(..., embed=True)) -> dict:
    auth.require_principal(request)
    return {"allowlist": db.add_to_allowlist(phone)}


@app.delete("/api/whatsapp/allowlist/{phone}")
def allowlist_remove(request: Request, phone: str) -> dict:
    auth.require_principal(request)
    return {"allowlist": db.remove_from_allowlist(phone)}


@app.get("/api/whatsapp/link")
async def whatsapp_link() -> dict:
    """Connection state for the dashboard: whether a QR needs scanning."""
    if whatsapp.PROVIDER != "web":
        return {"provider": "meta", "status": "connected" if whatsapp.configured() else "offline"}
    state = await whatsapp_web.status()
    # "connected" alone has been wrong before — the bridge once sat healthy for
    # three hours without receiving anything. Surface how long it has been
    # quiet so the dashboard can say so.
    last = state.get("lastEventAt") or state.get("lastCheckAt")
    quiet_minutes = round((time.time() * 1000 - last) / 60000) if last else None
    return {
        "provider": "web",
        "status": state.get("status", "offline"),
        "number": state.get("me"),
        "qr": state.get("qr"),
        "pairingCode": state.get("pairingCode"),
        "pairingError": state.get("pairingError"),
        "error": state.get("error"),
        "quietMinutes": quiet_minutes,
        "recoveries": state.get("recoveries", 0),
        "sync": state.get("sync"),
    }


@app.get("/api/whatsapp/auto-reply")
def auto_reply_get(tenant_id: str = Depends(auth.require_principal)) -> dict:
    wa_agent_id = db.get_setting("whatsapp_agent_id")
    current_agent = db.get_agent(int(wa_agent_id)) if wa_agent_id else db.get_agent()
    return {
        "enabled": db.auto_reply_global(),
        "allowlist": db.get_allowlist(),
        "agent_id": current_agent.get("id") if current_agent else None,
        "agent_name": current_agent.get("name") if current_agent else None,
    }


@app.put("/api/whatsapp/agent")
def set_whatsapp_agent(agent_id: int = Body(..., embed=True), tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Set which AI agent persona handles WhatsApp auto-replies."""
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    db.set_setting("whatsapp_agent_id", str(agent_id))
    events.broadcast("status_change", {"whatsapp_agent_id": agent_id, "whatsapp_agent_name": agent.get("name")})
    return {"ok": True, "agent_id": agent_id, "agent_name": agent.get("name")}


@app.get("/api/whatsapp/decisions")
def get_whatsapp_decisions(request: Request, limit: int = 50) -> list[dict]:
    """Last 50 auto-reply decisions for audit and privacy monitoring."""
    auth.require_principal(request)
    return db.get_recent_decisions(min(limit, 100))


@app.get("/api/whatsapp/retention")
def get_whatsapp_retention(request: Request) -> dict:
    auth.require_principal(request)
    return {"days": db.get_retention_days()}


@app.put("/api/whatsapp/retention")
def set_whatsapp_retention(request: Request, days: int = Body(..., embed=True)) -> dict:
    auth.require_principal(request)
    updated = db.set_retention_days(days)
    purged = db.purge_old_non_allowed_messages(updated)
    return {"days": updated, "purged_now": purged}


@app.put("/api/whatsapp/allowlist")
def allowlist_set(numbers: str = Body(..., embed=True), tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Restrict auto-replies to specific numbers. Single source of truth."""
    res = db.set_allowlist(numbers.replace("\n", ",").split(","))
    events.broadcast("status_change", {"allowlist_updated": res})
    return {"allowlist": res}


@app.put("/api/whatsapp/auto-reply")
def auto_reply_set(enabled: bool = Body(..., embed=True), tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Master switch. Off means the agent answers nobody — messages still
    arrive and are stored, they just don't get a reply."""
    db.set_auto_reply_global(enabled)
    events.broadcast("status_change", {"auto_reply_global": enabled})
    return {"enabled": enabled}


@app.put("/api/conversations/{phone}/auto-reply")
def auto_reply_thread(phone: str, enabled: bool = Body(..., embed=True), tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Per-thread override: single source of truth atomically synchronized with allowlist."""
    res = db.set_auto_reply_for(phone, enabled)
    events.broadcast("status_change", {"whatsapp_auto_reply_toggle": res})
    events.broadcast("conversation_update", {"phone": res.get("phone", phone), "autoReply": enabled})
    return res


@app.post("/api/whatsapp/sync")
async def whatsapp_sync(request: Request, tasks: BackgroundTasks, chats: int = Body(20, embed=True, gt=0), messages: int = Body(10, embed=True, gt=0),
                        full: bool = Body(False, embed=True)) -> dict:
    """Pull existing WhatsApp chats into the dashboard.

    History only — these are written straight to the database and never run
    through the agent, so importing cannot fire replies at old conversations.
    Requires authenticated owner action (Bearer token).
    """
    auth.require_principal(request)
    if whatsapp.PROVIDER != "web":
        raise HTTPException(400, "Chat import is only available on the WhatsApp Web provider")

    try:
        if full:
            return await whatsapp_web.start_sync()
        threads = await whatsapp_web.sync(chats, messages)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 503:
            raise HTTPException(503, e.response.json().get("error", "Chat import unavailable"))
        raise
    return await _store_chat_history(threads, tasks=tasks)


@app.post("/api/whatsapp/logout")
async def whatsapp_logout(
    delete_chats: bool = Body(False, embed=True), tenant_id: str = Depends(auth.require_principal)
) -> dict:
    if whatsapp.PROVIDER != "web":
        raise HTTPException(400, "Only the WhatsApp Web provider can log out")
    try:
        unlinked = await whatsapp_web.logout()
    except Exception as e:
        log.warning("WhatsApp logout failed: %s", e)
        raise HTTPException(502, "WhatsApp unlink nahi hua, dobara koshish karein. Chats nahi hataye gaye.")
    deleted = await asyncio.to_thread(db.delete_all_conversations, tenant_id) if delete_chats else 0
    return {"ok": True, "unlinked": unlinked, "chats_deleted": deleted}


@app.post("/api/whatsapp/pair")
async def whatsapp_pair(payload: PairRequest, tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Link WhatsApp by phone number: returns an 8-char code to type into the app
    (WhatsApp → Linked Devices → Link with phone number), alongside the QR option."""
    if whatsapp.PROVIDER != "web":
        raise HTTPException(400, "Sirf WhatsApp Web provider number se link kar sakta hai")
    try:
        return await whatsapp_web.request_pairing_code(payload.phone)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Code nahi mila: {e}")


@app.post("/api/whatsapp/start")
async def whatsapp_start(tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Spawn this business's own WhatsApp worker so its QR/pairing appears.
    A plain status poll does not start a worker, so the dashboard calls this
    when the owner clicks Connect."""
    if whatsapp.PROVIDER != "web":
        raise HTTPException(400, "Sirf WhatsApp Web provider QR/number se link hota hai")
    try:
        return await whatsapp_web.start_link()
    except Exception as e:
        raise HTTPException(502, f"WhatsApp start nahi hua (bridge chaloo hai?): {e}")


@app.post("/api/whatsapp/send")
async def whatsapp_send(
    tasks: BackgroundTasks,
    to: str = Body(...),
    text: str = Body(...),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    """Manual send from the dashboard — the owner taking over a thread."""
    try:
        result = await whatsapp.send_text(to, text)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    db.add_message(to, "us", "text", text, wa_id=whatsapp.receipt_id(result), origin="human_dashboard")
    events.broadcast("message_update", {"phone": to, "direction": "us"})
    try:
        from app.ai import tone_adapter
        if tone_adapter.is_globally_enabled():
            tasks.add_task(tone_adapter.maybe_refresh_for_phones, [to], tenant_id)
    except Exception as exc:
        log.warning("tone send refresh schedule error: %s", type(exc).__name__)
    return result


@app.get("/api/whatsapp/tone-settings")
def get_whatsapp_tone_settings(tenant_id: str = Depends(auth.require_principal)) -> dict:
    from app.ai import tone_adapter
    return {
        "enabled": tone_adapter.is_globally_enabled(),
        "min_owner_messages": tone_adapter._min_owner_messages(),
        "max_per_day": tone_adapter._max_per_day(),
        "daily_used": tone_adapter._daily_count(),
    }


@app.put("/api/whatsapp/tone-settings")
def update_whatsapp_tone_settings(
    payload: dict = Body(...),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    from app.ai import tone_adapter
    if "enabled" in payload:
        db.set_setting(tone_adapter.ADAPTIVE_TONE_SETTING, "on" if bool(payload["enabled"]) else "off")
    if "min_owner_messages" in payload and payload["min_owner_messages"] is not None:
        try:
            n = max(1, min(50, int(payload["min_owner_messages"])))
        except (TypeError, ValueError):
            raise HTTPException(422, "min_owner_messages must be an integer")
        db.set_setting(tone_adapter.MIN_MSGS_SETTING, str(n))
    tone_adapter.invalidate_style_cache()
    events.broadcast("status_change", {"adaptive_tone_enabled": tone_adapter.is_globally_enabled()})
    return {
        "enabled": tone_adapter.is_globally_enabled(),
        "min_owner_messages": tone_adapter._min_owner_messages(),
        "max_per_day": tone_adapter._max_per_day(),
        "daily_used": tone_adapter._daily_count(),
    }


@app.get("/api/whatsapp/styles")
def list_whatsapp_styles(tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    from app.ai import tone_adapter
    return tone_adapter.list_contact_styles(tenant_id=tenant_id)


@app.get("/api/whatsapp/styles/{phone}")
def get_whatsapp_contact_style(phone: str, tenant_id: str = Depends(auth.require_principal)) -> dict:
    from app.ai import tone_adapter
    norm = db.normalize_phone(phone)
    if not norm or "@" in norm:
        raise HTTPException(422, "Invalid direct phone number")
    _, owner_cnt, _ = tone_adapter.fetch_owner_training_pairs(norm, tenant_id=tenant_id)
    return {
        "phone": norm,
        "tenant_id": tenant_id,
        "globally_enabled": tone_adapter.is_globally_enabled(),
        "min_owner_messages": tone_adapter._min_owner_messages(),
        "owner_message_count": owner_cnt,
        "profile": tone_adapter.get_contact_style(norm, tenant_id=tenant_id),
    }


@app.put("/api/whatsapp/styles/{phone}")
def update_whatsapp_contact_style(
    phone: str,
    payload: dict = Body(...),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    from app.ai import tone_adapter
    norm = db.normalize_phone(phone)
    if not norm or "@" in norm:
        raise HTTPException(422, "Invalid direct phone number")
    saved = tone_adapter.update_contact_style_controls(
        norm,
        tenant_id=tenant_id,
        enabled=payload.get("enabled") if "enabled" in payload else None,
        locked=payload.get("locked") if "locked" in payload else None,
        manual_override=payload.get("manual_override") if "manual_override" in payload else None,
        formality=payload.get("formality") if "formality" in payload else None,
        style_summary=payload.get("style_summary") if "style_summary" in payload else None,
        address_form=payload.get("address_form") if "address_form" in payload else None,
    )
    return {"ok": True, "profile": saved}


@app.delete("/api/whatsapp/styles/{phone}")
def delete_whatsapp_contact_style(phone: str, tenant_id: str = Depends(auth.require_principal)) -> dict:
    from app.ai import tone_adapter
    norm = db.normalize_phone(phone)
    if not norm or "@" in norm:
        raise HTTPException(422, "Invalid direct phone number")
    return {"ok": True, "deleted": tone_adapter.delete_contact_style(norm, tenant_id=tenant_id)}


async def _maybe_deep_sync_contact(phone: str, limit: int = 40) -> dict:
    """Pull up to `limit` historical messages for one direct contact, rate-limited to 1/hour."""
    norm = db.normalize_phone(phone)
    if not norm or "@" in norm or whatsapp.PROVIDER != "web" or db.is_opted_out(norm):
        return {"synced": False, "reason": "ineligible"}
    key = f"tone_deep_sync_at:{norm}"
    now_ts = int(time.time())
    try:
        prev_ts = int(db.get_setting(key, "0") or "0")
    except (TypeError, ValueError):
        prev_ts = 0
    if prev_ts > 0 and (now_ts - prev_ts) < 3600:
        return {"synced": False, "reason": "rate_limited"}
    try:
        threads = await whatsapp_web.sync_chat(norm, limit=min(40, max(1, int(limit))))
    except Exception as exc:
        log.warning("single-chat deep sync failed for *%s: %s", norm[-4:], type(exc).__name__)
        return {"synced": False, "reason": "bridge_unavailable"}
    db.set_setting(key, str(now_ts))
    if not threads:
        return {"synced": True, "messages": 0}
    try:
        count, _ = await asyncio.to_thread(db.import_whatsapp_history_detailed, threads)
    except Exception as exc:
        log.warning("single-chat deep sync import failed for *%s: %s", norm[-4:], type(exc).__name__)
        return {"synced": False, "reason": "import_failed"}
    if count:
        events.broadcast("message_update", {"history": True, "messages": count})
    return {"synced": True, "messages": count}


@app.post("/api/whatsapp/styles/{phone}/refresh", dependencies=[Depends(_needs_credits)])
async def refresh_whatsapp_contact_style(
    phone: str,
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    from app.ai import tone_adapter
    norm = db.normalize_phone(phone)
    if not norm or "@" in norm:
        raise HTTPException(422, "Tone learning applies to direct individual chats only")
    need = tone_adapter._min_owner_messages()
    _, owner_cnt, _ = await asyncio.to_thread(
        tone_adapter.fetch_owner_training_pairs, norm, tenant_id=tenant_id
    )
    deep_sync = None
    if owner_cnt < need:
        deep_sync = await _maybe_deep_sync_contact(norm, limit=40)
        if deep_sync.get("synced"):
            _, owner_cnt, _ = await asyncio.to_thread(
                tone_adapter.fetch_owner_training_pairs, norm, tenant_id=tenant_id
            )
    try:
        saved = await tone_adapter.refresh_contact_style(norm, tenant_id=tenant_id, force=True)
    except tone_adapter.ToneBudgetError as exc:
        raise HTTPException(429, str(exc))
    except Exception as exc:
        log.warning("tone refresh failed for *%s: %s", norm[-4:], type(exc).__name__)
        raise HTTPException(503, f"Could not analyze contact tone: {type(exc).__name__}")
    if not saved:
        return {
            "ok": False,
            "detail": f"Need at least {need} eligible messages written by you in this chat (currently {owner_cnt}).",
            "owner_message_count": owner_cnt,
            "deep_sync": deep_sync,
            "profile": tone_adapter.get_contact_style(norm, tenant_id=tenant_id),
        }
    return {"ok": True, "owner_message_count": owner_cnt, "deep_sync": deep_sync, "profile": saved}


@app.post("/api/whatsapp/styles/{phone}/approve")
def approve_whatsapp_contact_style(
    phone: str,
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    from app.ai import tone_adapter
    norm = db.normalize_phone(phone)
    if not norm or "@" in norm:
        raise HTTPException(422, "Invalid direct phone number")
    saved = tone_adapter.approve_contact_style(norm, tenant_id=tenant_id)
    if not saved:
        raise HTTPException(404, "No tone profile found for this contact")
    return {"ok": True, "profile": saved}


@app.post("/api/whatsapp/styles/{phone}/preview", dependencies=[Depends(_needs_credits)])
async def preview_whatsapp_contact_style(
    phone: str,
    payload: dict = Body(...),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    from app.ai import tone_adapter
    norm = db.normalize_phone(phone)
    msg = (payload.get("message") or "").strip()
    if not norm or "@" in norm:
        raise HTTPException(422, "Invalid direct phone number")
    if not msg:
        raise HTTPException(422, "Preview message is required")
    try:
        return await tone_adapter.preview_contact_reply(norm, msg, tenant_id=tenant_id)
    except Exception as exc:
        raise HTTPException(503, f"Preview failed: {type(exc).__name__}")


@app.get("/api/business/profile")
def get_business_profile(request: Request) -> dict:
    auth.require_principal(request)
    default_agent = db.get_agent() or {}
    agent_name = default_agent.get("name", "Front desk")
    raw_b, owner_name, owner_name_hindi = db.business_identity()
    is_set = bool(raw_b) and (raw_b.lower() != agent_name.lower())
    return {
        "business_name": raw_b if is_set else "",
        "owner_name": owner_name,
        "owner_name_hindi": owner_name_hindi,
        "country": db.get_setting("country") or "IN",
        "agent_name": agent_name,
        "needs_business_name": not is_set,
        "needs_owner_name": not bool(owner_name),
    }


@app.post("/api/business/profile")
def update_business_profile(request: Request, payload: dict | None = None) -> dict:
    auth.require_principal(request)
    data = payload or {}
    b_name = (data.get("business_name") or "").strip()
    o_name = (data.get("owner_name") or "").strip()
    o_name_hi = (data.get("owner_name_hindi") or "").strip()
    default_agent = db.get_agent() or {}
    agent_name = (default_agent.get("name") or "Front desk").strip()

    if b_name and (b_name.lower() == agent_name.lower() or b_name.lower() == "front desk"):
        raise HTTPException(
            400,
            f"business_name cannot be the same as agent role/name ('{agent_name}'). Please provide your real business or shop name."
        )

    if "country" in data and data["country"] not in db.CURRENCY:
        raise HTTPException(400, "Ye desh abhi list mein nahi hai")

    if "country" in data:
        db.set_setting("country", data["country"])
    if "business_name" in data:
        db.set_setting("business_name", b_name)
    if "owner_name" in data:
        db.set_setting("owner_name", o_name)
    if "owner_name_hindi" in data:
        db.set_setting("owner_name_hindi", o_name_hi)

    return get_business_profile(request)


# --- voice cloning ------------------------------------------------------

@app.get("/api/voice/profile")
def voice_profile() -> dict:
    profile = {**voice.profile(), "style": db.get_setting(brain.STYLE_KEY, brain.DEFAULT_STYLE)}
    if db.current_tenant() != "default":
        profile.pop("providers", None)  # which service speaks for a shop is the owner's choice, in the admin panel
    return profile


@app.get("/api/voice/library")
async def voice_library(
    refresh: bool = False,
    _: str = Depends(auth.require_principal),
) -> list[dict]:
    """Ready-made and cloned voices selectable across WebCall, WhatsApp, and Agents."""
    try:
        return await voice.library(refresh)
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.put("/api/voice/tuning")
def voice_tuning(rate: str = Body(None), pitch: str = Body(None)) -> dict:
    """Speaking speed and pitch.

    Edge ships one female voice per Indian language, so pitch is the only way
    to make two agents sound different.
    """
    return voice.set_tuning(rate, pitch)


@app.post("/api/voice/select")
def voice_select(voice_id: str = Body(...), name: str = Body(...)) -> dict:
    try:
        voice.select(voice_id, name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return voice.profile()


def _fitting_voice() -> None:
    """Give the provider in use a ready-made voice of its own, so it speaks immediately."""
    ready_made = {"sarvam": ("ritu", "Ritu"), "edge": ("hi-IN-SwaraNeural", "Swara"),
                  "cartesia": ("e6b71342-48f1-4c70-a13a-d197b176ff24", "Sana")}
    if fitting := ready_made.get(voice._current_provider()):
        try:
            voice.select(*fitting)
        except ValueError:
            pass


@app.post("/api/voice/provider", dependencies=[Depends(_owner_only)])
def voice_provider(provider: str = Body(..., embed=True)) -> dict:
    """Let the user switch TTS provider from the dashboard (per-tenant)."""
    p = (provider or "").strip().lower()
    if p not in voice.VALID_PROVIDERS:
        raise HTTPException(400, f"Unknown provider: {provider}")
    db.set_setting("voice_provider", p)
    _fitting_voice()
    return voice.profile()


@app.post("/api/voice/omnivoice/{voice_id}/benchmark")
async def omnivoice_benchmark(
    voice_id: str,
    tenant: str = Depends(auth.require_strict_principal),
) -> dict:
    from uuid import UUID as _UUID
    import json as _json
    try:
        parsed_id = str(_UUID(voice_id))
    except Exception as e:
        raise HTTPException(400, "Invalid OmniVoice voice_id") from e

    lang = "hi"
    try:
        meta_path = omnivoice_preview._private_dir(tenant) / f"{parsed_id}.json"
        if meta_path.is_file():
            lang = (_json.loads(meta_path.read_text(encoding="utf-8")).get("language") or "hi").lower()
    except Exception:
        lang = "hi"

    sentences = (
        (
            "Hello, how can I help you today?",
            "Your appointment is confirmed for tomorrow morning.",
            "Thank you for calling us today.",
        )
        if lang == "en"
        else (
            "Namaste, main aapki kaise madad kar sakti hoon?",
            "Aapka appointment kal subah 10 baje confirm hai.",
            "Dhanyavaad, phir milenge.",
        )
    )
    samples_ms: list[int] = []
    for sentence in sentences:
        t0 = time.perf_counter()
        try:
            await omnivoice_preview.synthesize_voice(tenant, parsed_id, sentence, lang)
        except omnivoice_preview.OmniVoiceError as err:
            if err.kind in ("unavailable", "revoked"):
                raise HTTPException(403, err.reason) from err
            if err.kind == "missing":
                raise HTTPException(404, err.reason) from err
            raise HTTPException(503, err.reason) from err
        samples_ms.append(int((time.perf_counter() - t0) * 1000))

    median_ms = sorted(samples_ms)[len(samples_ms) // 2]
    db.set_setting(f"omni_latency_ms:{parsed_id}", str(median_ms))
    return {"voice_id": parsed_id, "samples_ms": samples_ms, "median_ms": median_ms}


@app.put("/api/voice/omnivoice/live-calls")
def omnivoice_live_calls_toggle(
    enabled: bool = Body(..., embed=True),
    tenant: str = Depends(auth.require_strict_principal),
) -> dict:
    _ = tenant
    db.set_setting("omni_live_calls", "1" if enabled else "0")
    return {"enabled": enabled, "omni_live_calls": "1" if enabled else "0"}


@app.post("/api/voice/clone")
async def voice_clone(request: Request, name: str = Form(...), samples: list[UploadFile] = File(...),
                      gender: str = Form("female")) -> dict:
    """Upload 30s+ of the owner's speech to create the cloned voice with bounded streaming & magic validation."""
    client_ip = webcall_gate.get_real_client_ip(request)
    await upload_security.quota_manager.acquire(client_ip)
    try:
        if not samples:
            raise HTTPException(400, "No audio samples provided.")

        total_bytes = 0
        payload = []
        for f in samples:
            safe_name = upload_security.sanitize_filename(f.filename or "sample.wav")
            data = await upload_security.read_bounded(f, upload_security.MAX_AUDIO_SAMPLE_BYTES)
            total_bytes += len(data)
            if total_bytes > upload_security.MAX_TOTAL_CLONE_BYTES:
                raise HTTPException(
                    413, f"Total audio samples exceed limit of {upload_security.MAX_TOTAL_CLONE_BYTES // (1024*1024)} MB."
                )
            mime = upload_security.validate_magic_bytes_audio(data, safe_name)
            payload.append((safe_name, data, mime))

        clone_timeout = float(os.getenv("VOICE_CLONE_TIMEOUT", "120.0"))
        try:
            voice_id = await asyncio.wait_for(
                voice.clone(name, payload, gender_=gender),
                timeout=clone_timeout
            )
        except asyncio.TimeoutError:
            raise HTTPException(408, "Voice cloning operation timed out.")
        except ValueError as e:
            raise HTTPException(400, str(e))
        except RuntimeError as e:
            raise HTTPException(503, str(e))
        return {"voiceId": voice_id, **voice.profile()}
    finally:
        await upload_security.quota_manager.release(client_ip)


@app.delete("/api/voice/clone")
async def voice_clone_delete() -> dict:
    try:
        await voice.delete_clone()
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    return voice.profile()


# --- knowledge base -----------------------------------------------------

@app.get("/api/kb")
def kb_list(agent_id: int | None = None, tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    """Reference documents. Pass ?agent_id= to include an agent's own files."""
    return db.filter_rows_by_tenant("kb_docs", db.list_kb_docs(agent_id), tenant_id)


async def _prepare_kb_files(request: Request, files: list[UploadFile]) -> list[db.PreparedDocument]:
    """Validate and index the whole selection before committing any of it."""
    client_ip = webcall_gate.get_real_client_ip(request)
    documents = []
    total_bytes = 0
    timeout = upload_security.PARSING_TIMEOUT_SECONDS
    for file in files:
        safe_name = upload_security.sanitize_filename(file.filename or "document")
        await upload_security.quota_manager.acquire(client_ip)
        try:
            data = await upload_security.read_bounded(file, min(kb.MAX_BYTES, upload_security.MAX_KB_FILE_BYTES))
            total_bytes += len(data)
            upload_security.check_total_storage_cap(total_bytes)
            chunks = await asyncio.wait_for(load.slow(kb.document_chunks, safe_name, data), timeout)
            try:
                embeddings = await asyncio.wait_for(load.slow(kb.document_embeddings, chunks), timeout)
            except asyncio.TimeoutError:
                # Text is already searchable even if the optional embedding model is cold.
                embeddings = None
            documents.append(db.PreparedDocument(filename=safe_name, chunks=chunks, embeddings=embeddings))
        except HTTPException as e:
            raise HTTPException(e.status_code, f"{safe_name}: {e.detail}") from e
        except asyncio.TimeoutError:
            raise HTTPException(408, f"{safe_name}: Document parsing timed out.")
        except ValueError as e:
            raise HTTPException(400, f"{safe_name}: {e}") from e
        finally:
            await upload_security.quota_manager.release(client_ip)
    return documents


@app.post("/api/kb")
async def kb_upload(
    request: Request,
    file: UploadFile = File(...),
    agent_id: int | None = Form(None),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    (document,) = await _prepare_kb_files(request, [file])
    try:
        record = db.add_kb_document(agent_id, **document, require_agent=agent_id is not None)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    rag.clear_rag_cache()
    return record


@app.delete("/api/kb/{doc_id}")
def kb_delete(doc_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("kb_docs", doc_id, tenant_id):
        raise HTTPException(404, "No such document")
    db.delete_kb_doc(doc_id)
    rag.clear_rag_cache()
    return {"ok": True}


# --- bookings (recorded by agent tool calls) ----------------------------

@app.get("/api/bookings")
def bookings(tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    """Bookings and escalations the agent recorded during conversations."""
    return db.filter_rows_by_tenant("bookings", db.get_bookings(500), tenant_id)


@app.delete("/api/bookings/{booking_id}")
def booking_delete(booking_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("bookings", booking_id, tenant_id):
        raise HTTPException(404, "No such booking")
    db.delete_booking(booking_id)
    return {"ok": True}


@app.get("/api/voices/languages")
async def voices_languages(tenant: str = Depends(auth.require_principal)) -> dict:
    """List IndicVoice supported languages with real evaluation status badges."""
    return await indicvoice_client.get_languages(tenant_id=tenant)


@app.post("/api/voice/preview", dependencies=[Depends(_needs_credits)])
async def voice_preview(
    text: str = Body(...),
    voice_id: str = Body(None),
    language: str = Body(None),
    provider: str = Body(None),
) -> Response:
    """Speak `text`. Pass `voice_id` or `provider` to audition without switching."""
    chosen_provider = (provider or "").strip().lower() or None
    if chosen_provider is not None:
        entry = PROVIDER_REGISTRY.get(chosen_provider)
        if not entry or entry.get("type") != "tts":
            raise HTTPException(400, f"Unknown TTS provider: {provider!r}")
        if not is_provider_configured(entry):
            raise HTTPException(400, f"TTS provider {chosen_provider!r} is not configured")
    if len(text) > 3000:  # about four minutes of speech, and the owner pays for each letter
        raise HTTPException(400, "Ek baar mein 3,000 akshar tak likhein.")
    try:
        audio = await voice.synthesize(text, language, as_voice=voice_id, provider=chosen_provider)
    except indicvoice_client.IndicVoiceConsentError as err:
        raise HTTPException(err.status_code, err.reason) from err
    except TimeoutError as e:
        raise HTTPException(503, "Awaaz time par nahi bani, internet kamzor ho sakta hai. Thodi der baad dobara dabayein.") from e
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    db.record_usage_event(db.current_tenant(), "voice", "Awaaz banayi", math.ceil(len(text) / 300))
    return Response(content=audio, media_type=voice.OUTPUT_MIME)


@app.put("/api/voice/style")
def voice_style(style: str = Body(..., embed=True)) -> dict:
    """The writing style WhatsApp text replies imitate."""
    db.set_setting(brain.STYLE_KEY, style)
    return {"style": style}


@app.get("/api/voice/cloned-audios")
def list_cloned_audios(limit: int = 50, tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    """List all saved cloned audio files."""
    items = db.list_cloned_audios(limit=limit, tenant_id=tenant_id)
    for item in items:
        fname = item.get("filename")
        if fname:
            item["playUrl"] = auth.sign_media_url(f"/api/voice/cloned-audios/play/{fname}", tenant_id=tenant_id)
    return items


@app.get("/api/voice/cloned-audios/play/{filename:path}")
def play_cloned_audio(filename: str, tenant_id: str = Depends(auth.require_media_access)):
    """Serve saved cloned audio file with strict traversal and tenant checks."""
    from app.speech import cloning
    from pathlib import Path
    from fastapi.responses import FileResponse
    if not filename or "/" in filename or "\\" in filename or ".." in filename or Path(filename).name != filename:
        raise HTTPException(400, "Invalid filename")
    owner = db.get_cloned_audio_owner(filename)
    # Fail closed: a file missing from this tenant's own DB (owner is None) belongs to
    # another business — never serve it from the shared clones dir just because it exists.
    if owner != tenant_id:
        raise HTTPException(404, "Audio file not found")
    base_dir = cloning.CLONED_AUDIO_DIR.resolve()
    path = (base_dir / filename).resolve()
    if path.parent != base_dir:
        raise HTTPException(400, "Invalid filename")
    if not path.exists():
        raise HTTPException(404, "Audio file not found")
    return FileResponse(str(path), media_type="audio/mpeg")


@app.delete("/api/voice/cloned-audios/{audio_id}")
def delete_cloned_audio(audio_id: int, tenant_id: str = Depends(auth.require_principal)):
    """Delete a saved cloned audio entry and file."""
    deleted = db.delete_cloned_audio(audio_id, tenant_id=tenant_id)
    if not deleted:
        raise HTTPException(404, "Cloned audio not found")
    return {"ok": True, "id": audio_id}


# --- agents -------------------------------------------------------------

@app.get("/api/agents")
def agents() -> list[dict]:
    return db.get_agents()


class AgentProfile(BaseModel):
    name: str
    prompt: str
    greeting: str
    language: str = "Hindi"
    facts: str = ""
    is_default: bool = False


@app.post("/api/agents")
def agent_create(profile: AgentProfile) -> dict:
    return db.save_agent(None, **profile.model_dump())


@app.put("/api/agents/{agent_id}")
def agent_update(agent_id: int, profile: AgentProfile) -> dict:
    try:
        return db.save_agent(agent_id, **profile.model_dump())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@app.post("/api/agents/with-documents")
async def agent_save_with_documents(
    request: Request, profile: str = Form(...), agent_id: int | None = Form(None),
    files: list[UploadFile] = File(default=[]), remove_ids: list[int] = Form(default=[]),
) -> dict:
    try:
        fields = AgentProfile.model_validate_json(profile)
    except ValidationError as e:
        raise HTTPException(422, "Provide a valid agent name, instructions and greeting.") from e
    if remove_ids and agent_id is None:
        raise HTTPException(400, "Only saved agents have documents to remove.")
    documents = await _prepare_kb_files(request, files)
    try:
        agent = db.save_agent(agent_id, **fields.model_dump(), documents=documents, remove_document_ids=remove_ids)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    rag.clear_rag_cache()
    return agent


@app.delete("/api/agents/{agent_id}")
def agent_delete(agent_id: int) -> dict:
    try:
        db.delete_agent(agent_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    rag.clear_rag_cache()
    return {"ok": True}


# --- contacts -----------------------------------------------------------

@app.get("/api/contacts")
def contacts(limit: int = Query(200, ge=1), q: str = "", status: str = "",
             tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    return db.filter_rows_by_tenant("contacts", db.get_contacts(limit, q, status), tenant_id)


@app.post("/api/bulk")
def bulk(job: BulkAction, tenant_id: str = Depends(auth.require_principal)) -> dict:
    """One change to many rows at once. Rows of someone else are left out."""
    delete = {"contacts": db.delete_contact, "bookings": db.delete_booking, "bills": db.delete_bill, "stock": db.delete_stock_item}[job.what]
    if job.action == "status" and (job.what != "contacts" or not job.status):
        raise HTTPException(422, "Sirf contacts ka status ek saath badal sakta hai")
    done = 0
    for row in dict.fromkeys(job.ids):
        if db.check_tenant_row(job.what, row, tenant_id):
            db.update_contact(row, status=job.status) if job.action == "status" else delete(row)
            done += 1
    return {"done": done}


@app.get("/api/customer/overview")
def customer_overview(phone: str = Query(..., min_length=3),
                      tenant_id: str = Depends(auth.require_principal)) -> dict:
    """Everything known about one customer, by phone, for the web-call client box."""
    return db.customer_overview(phone, tenant_id)


@app.get("/api/contacts/{contact_id}")
def contact(contact_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("contacts", contact_id, tenant_id):
        raise HTTPException(404, "No such contact")
    found = db.get_contact(contact_id)
    if not found:
        raise HTTPException(404, "No such contact")
    return found


@app.delete("/api/contacts/{contact_id}")
def contact_delete(contact_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("contacts", contact_id, tenant_id):
        raise HTTPException(404, "No such contact")
    db.delete_contact(contact_id)
    return {"ok": True}


@app.delete("/api/campaigns/{campaign_id}")
def campaign_delete(campaign_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("campaigns", campaign_id, tenant_id):
        raise HTTPException(404, "No such campaign")
    db.delete_campaign(campaign_id)
    return {"ok": True}


@app.delete("/api/conversations/{conversation_id}")
def conversation_delete(conversation_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("conversations", conversation_id, tenant_id):
        raise HTTPException(404, "No such conversation")
    db.delete_conversation(conversation_id)
    return {"ok": True}


@app.delete("/api/conversations/{conversation_id}/messages/{message_id}")
def conversation_message_delete(conversation_id: int, message_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("conversations", conversation_id, tenant_id):
        raise HTTPException(404, "No such conversation")
    if not db.delete_message(conversation_id, message_id):
        raise HTTPException(404, "No such message")
    return {"ok": True}


@app.put("/api/contacts/{contact_id}")
def contact_update(
    contact_id: int,
    name: str = Body(None),
    email: str = Body(None),
    status: str = Body(None),
    notes: str = Body(None),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    if not db.check_tenant_row("contacts", contact_id, tenant_id):
        raise HTTPException(404, "No such contact")
    fields = {k: v for k, v in
              {"name": name, "email": email, "status": status, "notes": notes}.items()
              if v is not None}
    updated = db.update_contact(contact_id, **fields)
    if not updated:
        raise HTTPException(404, "No such contact")
    return updated


# --- campaigns ----------------------------------------------------------

@app.get("/api/campaigns")
def campaigns(tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    return db.filter_rows_by_tenant("campaigns", db.get_campaigns(), tenant_id)


@app.get("/api/campaigns/{campaign_id}/targets")
def campaign_targets(campaign_id: int, tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    if not db.check_tenant_row("campaigns", campaign_id, tenant_id):
        raise HTTPException(404, "No such campaign")
    return db.get_campaign_targets(campaign_id)


class Person(BaseModel):
    name: str = Field("", max_length=60)
    phone: str = Field(max_length=30)
    note: str = Field("", max_length=200)
    skip: bool = False


def _not_the_shop(people: list[dict]) -> list[dict]:
    """The shop's own numbers stand at the top of most lists."""
    line = db.phone_line(db.current_tenant())
    return [p for p in people if p["phone"] not in (line["ownNumber"], line["number"])]


@app.post("/api/campaigns/read-list")
async def campaign_read_list(file: UploadFile | None = File(None), text: str = Form("", max_length=100_000)) -> dict:
    """Names and numbers from a PDF, a photo or pasted text, for the owner to check before anybody is called."""
    if not file:
        return {"people": _not_the_shop(campaign_calls.people_in(text))[:campaign_calls.MAX_PEOPLE]}
    tenant = db.current_tenant()
    try:
        await _list_files.acquire(tenant)
    except HTTPException:
        raise HTTPException(429, "Aaj ke liye itni hi photo aur PDF padhi ja sakti hain. Number neeche likh kar jod dijiye.") from None
    try:
        people = await campaign_calls.read_file(await upload_security.read_bounded(file, bill_paper.MAX_FILE))
    except HTTPException:
        raise
    except RuntimeError as e:
        log.warning("a list was not read: %s", e)
        raise HTTPException(503, "Photo abhi padhi nahi ja saki. Thodi der baad try karein ya number neeche likh dijiye.") from e
    except Exception as e:  # noqa: BLE001 - a broken file can fail anywhere inside the readers
        log.info("a list could not be opened: %s", type(e).__name__)
        raise HTTPException(400, "Ye file khul nahi rahi. PDF ya saaf photo chuniye.") from e
    finally:
        await _list_files.release(tenant)
    return {"people": _not_the_shop(people)[:campaign_calls.MAX_PEOPLE]}


_list_files = upload_security.UploadQuotaManager(max_concurrent=1, max_daily=15)


@app.post("/api/campaigns")
def campaign_create(
    name: str = Body(..., max_length=80),
    numbers: str = Body("", max_length=100_000),
    people: list[Person] = Body([]),
    purpose: str = Body("", max_length=1000),
    consent: bool = Body(False),
    agent_id: int = Body(None),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    """`people` is the checked list. `numbers` is pasted text, from a page opened before this version."""
    targets = [{**p.model_dump(), "phone": db.normalize_phone(p.phone)} for p in people] or campaign_calls.people_in(numbers)
    if wrong := next((t for t in targets if not _INDIAN_NUMBER.fullmatch(t["phone"])), None):
        raise HTTPException(422, f"Ye number sahi nahi hai: {wrong['name']} {wrong['phone']}".strip())
    targets = list({t["phone"]: t for t in reversed(_not_the_shop(targets))}.values())[::-1]  # nobody twice
    if not targets:
        raise HTTPException(400, "List mein koi sahi phone number nahi mila.")
    if len(targets) > campaign_calls.MAX_PEOPLE:
        raise HTTPException(422, f"Ek campaign mein {campaign_calls.MAX_PEOPLE} log tak ho sakte hain.")
    if campaign_calls.is_offer(" . ".join([purpose, *(t.get("note", "") for t in targets)])):
        raise HTTPException(422, "Is number se offer, discount ya scheme wali call karna sarkari niyam (TRAI) mein mana hai. "
                                 "Udhaar, order, delivery ya appointment jaisi baat likhiye.")
    return {"id": db.create_campaign(name, agent_id, targets, purpose.strip(), consent), "targets": len(targets)}


@app.put("/api/campaigns/{campaign_id}/targets/{target_id}")
def campaign_target_skip(campaign_id: int, target_id: int, skip: bool = Body(..., embed=True),
                         tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("campaigns", campaign_id, tenant_id):
        raise HTTPException(404, "No such campaign")
    if not db.skip_target(campaign_id, target_id, skip):
        raise HTTPException(409, "Inhe call ja chuki hai.")
    return {"ok": True}


@app.post("/api/campaigns/{campaign_id}/start")
async def campaign_start(campaign_id: int, tasks: BackgroundTasks, request: Request,
                         tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("campaigns", campaign_id, tenant_id) or not (campaign := db.get_campaign(campaign_id)):
        raise HTTPException(404, "No such campaign")
    if not phone_call.can_ring() and (vapi.configured() or asterisk_ari.configured()):
        db.set_campaign_status(campaign_id, "running")
        tasks.add_task(_run_campaign, campaign_id)
        return {"ok": True, "status": "running"}
    if campaign_calls.busy():
        raise HTTPException(409, "Abhi ek call chal rahi hai. Uske khatam hone par 'Call shuru karein' dabaiye.")
    if why := campaign_calls.why_not(campaign):
        raise HTTPException(409, why)
    campaign_calls.start(campaign_id, _public_base(request))
    return {"ok": True, "status": "running"}


@app.post("/api/campaigns/{campaign_id}/stop")
def campaign_stop(campaign_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("campaigns", campaign_id, tenant_id):
        raise HTTPException(404, "No such campaign")
    db.set_campaign_status(campaign_id, "paused")
    return {"ok": True, "status": "paused"}


async def _run_campaign(campaign_id: int) -> None:
    """Dial targets one at a time through Vapi or Asterisk; campaign_calls does it through Plivo.

    Sequential on purpose: a parallel dialer on an unverified trunk is how you
    get rate-limited or flagged for spam on the first run.
    """
    while True:
        if not worker.automation_enabled():
            log.info("campaign %d paused: automation disabled globally", campaign_id)
            db.set_campaign_status(campaign_id, "paused")
            events.broadcast("status_change", {"campaign_paused": campaign_id})
            return
        if db.get_campaigns() and next(
            (c for c in db.get_campaigns() if c["id"] == campaign_id), {}
        ).get("status") != "running":
            return  # stopped from the dashboard

        if not (target := db.claim_next_target(campaign_id)):
            break
        # ISSUE-15: Check suppression table before dialing
        if db.is_opted_out(target["phone"]):
            log.info("campaign %d: skipping target %s (suppressed/opted-out)", campaign_id, target["phone"])
            db.set_target_status(target["id"], "opted_out", error="Recipient opted out (suppression list)")
            continue
        try:
            if vapi.configured():
                result = await vapi.create_call(target["phone"])
                db.set_target_status(target["id"], "called", call_id=result.get("id", ""))
            elif asterisk_ari.configured():
                endpoint = f"PJSIP/{target['phone']}@trunk"
                res = await asterisk_ari._rest("POST", "/channels", endpoint=endpoint, app=asterisk_ari.APP_NAME)
                db.set_target_status(target["id"], "called", call_id=(res or {}).get("id", ""))
            else:
                db.set_target_status(target["id"], "failed", error="No telephony configured")
        except Exception as e:  # noqa: BLE001
            db.set_target_status(target["id"], "failed", error=str(e)[:200])
        await asyncio.sleep(float(os.getenv("CAMPAIGN_GAP_SECONDS", "5")))
    db.set_campaign_status(campaign_id, "done")


# --- analytics ----------------------------------------------------------

@app.get("/api/analytics")
def analytics(days: int = Query(30, ge=1, le=3650)) -> dict:
    return load.once(("analytics", days, db.current_db_path()), lambda: db.get_analytics(days))


# --- usage tracking + owner admin ---------------------------------------

@app.post("/api/track")
def track_usage(feature: str = Body("", embed=True)) -> dict:
    """Fire-and-forget: which page a logged-in business opened."""
    db.record_usage_event(db.current_tenant(), "feature", feature)
    return {"ok": True}


def _admin_plans() -> dict:
    plans = {"upiId": "", "upiName": "", **db.plans(), **billing.prices()}
    # A code for Rs 1: scanning it shows the owner whose name the money goes to.
    return {**plans, "upiQr": billing.upi_pay(1)["qr"] if plans["upiId"] else ""}


@app.get("/api/admin/overview", dependencies=[Depends(_admin_panel_only)])
def admin_overview(days: int = 30, recent: int = Query(40, ge=1, le=2000)) -> dict:
    claims = [{"id": o["order_id"], "tenantId": o["tenant_id"], "utr": o["order_id"].removeprefix(db.UPI), "inr": o["inr"],
               "credits": o["credits"], "ts": o["created_at"]} for o in db.upi_claims()]
    return {**db.admin_overview(days, recent), "plans": _admin_plans(), "claims": claims}


@app.put("/api/admin/payments/{order_id}", dependencies=[Depends(_admin_panel_only)])
def admin_payment(order_id: str, check: PaymentCheck) -> dict:
    billing.judge_upi(order_id, check.arrived)
    return {"ok": True}


@app.get("/api/admin/users/{tenant}", dependencies=[Depends(_admin_panel_only)])
def admin_user(tenant: str, rows: int = Query(200, ge=1, le=20000)) -> dict:
    """What one business did, newest first."""
    found = db.admin_user_history(tenant, rows)
    if not found:
        raise HTTPException(404, "Ye account nahi mila")
    return found


def _admin_row(tenant: str) -> dict:
    row = next((u for u in db.admin_overview()["users"] if u["id"] == tenant), None)
    if not row:
        raise HTTPException(404, "Ye account nahi mila")
    return row


@app.put("/api/admin/users/{tenant}/credits", dependencies=[Depends(_admin_panel_only)])
def admin_credits(tenant: str, change: CreditChange) -> dict:
    _admin_row(tenant)
    if tenant == "default":
        raise HTTPException(422, "Main account par koi limit nahi lagti.")
    asked = change.model_dump(exclude_unset=True)
    if asked.get("add", 0) is None or not asked:
        raise HTTPException(422, "Limit ya credits daalein.")
    db.change_credits(tenant, asked)
    if "limit" in asked:
        db.record_usage_event(tenant, "admin", "Admin ne limit rakhi: " + ("sabke jaisi" if change.limit is None else str(change.limit)))
    if asked.get("add"):
        db.record_usage_event(tenant, "admin", f"Admin ne credits badle: {change.add:+d}")
    return _admin_row(tenant)


# Models no shop can get, with the reason the owner sees. Last tried on 30 December 2026; take a line out once it works.
_NOT_FOR_SHOPS = {
    studio.TTS: "Sirf aapke laptop ke VoiceStudio program se chalta hai, dukaanon ke liye nahi",
    studio.ASR: "Sirf aapke laptop ke VoiceStudio program se chalta hai, dukaanon ke liye nahi",
    "indicvoice": "Iske liye alag GPU server chahiye, jo abhi nahi hai",
    "magpie": "Key sahi hai, par NVIDIA ki ye awaaz jawab nahi de rahi",
    "local": "Laptop wala chhota Whisper Hindi galat likhta hai. Groq Whisper chunein, wo bada Whisper hai",
    "nvidia/nemotron-3.5-lightning-30b-a3b": "Chalta hai, par dukaan ka pata aur time apne mann se bana deta hai. Nemotron Super 120B chunein",
}


def _shop_model(part: str, model_id: str) -> None:
    """Raises the reason if a shop cannot get this model."""
    if model_id in _NOT_FOR_SHOPS:
        raise HTTPException(422, _NOT_FOR_SHOPS[model_id])
    _usable_model(part, model_id)


@app.get("/api/admin/engines", dependencies=[Depends(_admin_panel_only)])
def admin_engines() -> dict:
    """The models the owner can give a business, and why one cannot be used right now."""
    out: dict[str, list] = {part: [] for part in db.ENGINE_PARTS}
    for model_id, entry in PROVIDER_REGISTRY.items():
        why = ""
        try:
            _shop_model(entry["type"], model_id)
        except HTTPException as e:
            why = str(e.detail)
        out[entry["type"]].append({"id": model_id, "name": entry["name"], "note": entry["description"], "ready": not why, "why": why})
    return out


@app.put("/api/admin/users/{tenant}/two-step-off", dependencies=[Depends(_admin_panel_only)])
def admin_two_step_off(tenant: str) -> dict:
    """For someone who lost the phone and the recovery codes."""
    _admin_row(tenant)
    if db.two_step_off(tenant):
        db.record_usage_event(tenant, "admin", "Admin ne do-step login band kiya")
    return _admin_row(tenant)


@app.put("/api/admin/users/{tenant}/engine", dependencies=[Depends(_admin_panel_only)])
def admin_engine(tenant: str, choice: EngineChoice) -> dict:
    _admin_row(tenant)
    chosen = choice.model_dump()
    for part, model_id in chosen.items():
        if model_id:
            _shop_model(part, model_id)
    with db.business(tenant):
        before = voice._current_provider()
    db.set_engine(tenant, chosen)
    with db.business(tenant):
        if voice._current_provider() != before:
            _fitting_voice()
    db.record_usage_event(tenant, "admin", "Admin ne engine badla")
    return _admin_row(tenant)


@app.put("/api/admin/plans", dependencies=[Depends(_admin_panel_only)])
def admin_plans(new: Plans) -> dict:
    db.set_plans(new.model_dump())
    return _admin_plans()


class NewKey(BaseModel):
    key: str
    id: str = ""  # Plivo's account, changed together with its token
    anyway: bool = False


@app.get("/api/admin/keys", dependencies=[Depends(_admin_panel_only)])
async def admin_keys(fresh: bool = False) -> dict:
    return {"services": await api_keys.look_at_all(fresh)}


@app.put("/api/admin/keys/{service}", dependencies=[Depends(_admin_panel_only)])
async def admin_key_change(service: str, new: NewKey, request: Request) -> dict:
    if service not in api_keys.SERVICES:
        raise HTTPException(404, "Not Found")
    _enforce_key_write_rate(request)
    try:
        lost = await api_keys.change(service, [new.id, new.key] if service == "plivo" else [new.key], new.anyway)
    except api_keys.Refused as e:
        raise HTTPException(e.code, str(e)) from e
    return {"saved": not lost, "confirm": lost, "service": await api_keys.look(service)}


@app.api_route("/api/admin/live/{rest:path}", methods=["GET", "PUT"], dependencies=[Depends(_admin_panel_only)])
async def admin_live(rest: str, request: Request) -> Response:
    """The public server's admin panel, for this computer only: it signs, that one checks (admin_link)."""
    if not os.getenv("LIVE_ADMIN_URL", "").strip():
        raise HTTPException(503, "Live website ka pata is computer par nahi hai (LIVE_ADMIN_URL).")
    target = f"/api/admin/{rest}" + (f"?{request.url.query}" if request.url.query else "")
    try:
        r = await admin_link.ask_live(brain.http(), request.method, target, await request.body())
    except httpx.HTTPError as e:
        raise HTTPException(502, "Live website ne jawab nahi diya. Internet dekh kar dobara koshish karein.") from e
    if r.status_code == 401:  # passed on as it is, it would sign the owner out here
        raise HTTPException(502, "Live website is computer ko abhi nahi pehchanti (ADMIN_PUBLIC_KEY).")
    return Response(r.content, r.status_code, media_type=r.headers.get("content-type"))


@app.get("/api/admin/latency", dependencies=[Depends(_admin_panel_only)])
def admin_latency() -> dict:
    """How fast each part of the server answers, slowest first, and what the robot found."""
    return {**request_guard.report(), "checks": watch.report()}


# --- stock management ---------------------------------------------------

@app.get("/api/stock")
def stock_list(agent_id: int | None = None, tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    return db.filter_rows_by_tenant("stock", db.get_stock_items(agent_id), tenant_id)


@app.post("/api/stock")
def stock_create(
    name: str = Body(...),
    category: str = Body(None),
    quantity: float = Body(0),
    unit: str = Body("pcs"),
    rate: float = Body(0),
    gst_percent: float = Body(0),
    min_stock: float = Body(0),
    agent_id: int = Body(None),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    return db.add_stock_item(name=name, category=category, quantity=quantity,
                             unit=unit, rate=rate, gst_percent=gst_percent,
                             min_stock=min_stock, agent_id=agent_id)


@app.put("/api/stock/{stock_id}")
def stock_update(
    stock_id: int,
    name: str = Body(None),
    category: str = Body(None),
    quantity: float = Body(None),
    unit: str = Body(None),
    rate: float = Body(None),
    gst_percent: float = Body(None),
    min_stock: float = Body(None),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    if not db.check_tenant_row("stock", stock_id, tenant_id):
        raise HTTPException(404, "No such stock item")
    fields = {k: v for k, v in
              {"name": name, "category": category, "quantity": quantity,
               "unit": unit, "rate": rate, "gst_percent": gst_percent,
               "min_stock": min_stock}.items()
              if v is not None}
    updated = db.update_stock_item(stock_id, **fields)
    if not updated:
        raise HTTPException(404, "No such stock item")
    return updated


@app.delete("/api/stock/{stock_id}")
def stock_delete(stock_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("stock", stock_id, tenant_id):
        raise HTTPException(404, "No such stock item")
    db.delete_stock_item(stock_id)
    return {"ok": True}


@app.get("/api/stock/{stock_id}/entries")
def stock_entries(stock_id: int, tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    if not db.check_tenant_row("stock", stock_id, tenant_id):
        raise HTTPException(404, "No such stock item")
    return db.get_stock_entries(stock_id)


@app.post("/api/stock/{stock_id}/entries")
def stock_entry_create(
    stock_id: int,
    entry_type: str = Body(...),
    quantity: float = Body(...),
    notes: str = Body(None),
    tenant_id: str = Depends(auth.require_principal),
) -> dict:
    if not db.check_tenant_row("stock", stock_id, tenant_id):
        raise HTTPException(404, "No such stock item")
    if entry_type not in ("in", "out", "adjust"):
        raise HTTPException(400, "entry_type must be 'in', 'out', or 'adjust'")
    return db.add_stock_entry(stock_id, entry_type, quantity, notes)


# --- bills --------------------------------------------------------------

@app.get("/api/bills")
def bills_list(tenant_id: str = Depends(auth.require_principal)) -> list[dict]:
    return db.filter_rows_by_tenant("bills", db.get_bills(500), tenant_id)


@app.get("/api/bills/{bill_id}")
def bill_detail(bill_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("bills", bill_id, tenant_id):
        raise HTTPException(404, "No such bill")
    found = db.get_bill(bill_id)
    if not found:
        raise HTTPException(404, "No such bill")
    return found


@app.delete("/api/bills/{bill_id}")
def bill_delete(bill_id: int, tenant_id: str = Depends(auth.require_principal)) -> dict:
    if not db.check_tenant_row("bills", bill_id, tenant_id):
        raise HTTPException(404, "No such bill")
    db.delete_bill(bill_id)
    return {"ok": True}


# --- adaptive learning --------------------------------------------------

@app.get("/api/learned")
def learned_list(agent_id: int | None = None, status: str | None = None) -> list[dict]:
    return db.get_learned_answers(agent_id, status)


@app.put("/api/learned/{learned_id}")
def learned_update(learned_id: int, status: str = Body(..., embed=True)) -> dict:
    if status not in ("approved", "rejected"):
        raise HTTPException(400, "status must be 'approved' or 'rejected'")
    result = db.update_learned_status(learned_id, status)
    if not result:
        raise HTTPException(404, "No such learned answer")
    return result


@app.delete("/api/learned/{learned_id}")
def learned_delete(learned_id: int) -> dict:
    db.delete_learned(learned_id)
    return {"ok": True}


# --- evals / simulations ------------------------------------------------

@app.get("/api/evals")
def evals_list() -> list[dict]:
    return db.get_eval_cases()


@app.post("/api/evals")
def eval_create(
    name: str = Body(...),
    rubric: str = Body(...),
    mode: str = Body("script"),
    agent_id: int | None = Body(None),
    turns: str = Body(""),
    persona: str = Body(""),
    max_turns: int = Body(4),
) -> dict:
    if mode not in ("script", "simulate"):
        raise HTTPException(400, "mode must be 'script' or 'simulate'")
    if mode == "script" and not turns.strip():
        raise HTTPException(400, "A script test needs at least one caller line")
    if len(turns.splitlines()) > 20:  # each line is an answer from a paid model
        raise HTTPException(400, "A script test can have up to 20 caller lines")
    if mode == "simulate" and not persona.strip():
        raise HTTPException(400, "A simulation needs a caller persona")
    if not name.strip() or not rubric.strip():
        raise HTTPException(400, "Name and pass criteria are required")
    # Bounded: each simulated turn is two model calls on a per-minute budget.
    max_turns = min(max(max_turns, 1), 8)
    case_id = db.add_eval_case(name.strip(), agent_id, mode, turns, persona, max_turns, rubric)
    return {"id": case_id}


@app.post("/api/evals/{case_id}/run", dependencies=[Depends(_needs_credits)])
async def eval_run(case_id: int) -> dict:
    from app.ai import evals

    case = db.get_eval_case(case_id)
    if not case:
        raise HTTPException(404, "No such test")
    return await evals.run_case(case)


@app.delete("/api/evals/{case_id}")
def eval_delete(case_id: int) -> dict:
    db.delete_eval_case(case_id)
    return {"ok": True}


# --- web calling --------------------------------------------------------

@app.api_route("/api/web-call/ticket", methods=["GET", "POST"])
async def web_call_ticket(request: Request) -> dict:
    """Issue a single-use ticket (TTL 30s) for browser calling."""
    if not webcall_gate.WEBCALL_PUBLIC:
        auth.require_principal(request)
    client_ip = webcall_gate.get_real_client_ip(request)
    mode = request.query_params.get("mode", "customer")
    agent_id_raw = request.query_params.get("agent")
    agent_id = int(agent_id_raw) if agent_id_raw and agent_id_raw.isdigit() else None

    # Owner/assistant mode verification: Host header and IP must both be loopback
    if mode in ("assistant", "owner"):
        if not _from_this_computer(request):
            # The owner's dashboard login (same-origin cookie or bearer session)
            # authorises their OWN business's assistant — no separate PIN needed.
            bearer = auth._extract_token(request) or ""
            owner_session = (
                auth.verify_session_token(bearer)
                or auth.verify_session_token(request.cookies.get(auth.SESSION_COOKIE_NAME))
            )
            if not owner_session and not assistant_auth.auth_manager.verify_session_token(bearer):
                raise HTTPException(403, "Assistant mode requires owner login.")

    # The calls run on the OWNER's API keys: the main business is unlimited, every other
    # one has the credits the owner gave it in the admin panel plus what it bought.
    sess_tenant = (
        auth.verify_session_token(auth._extract_token(request))
        or auth.verify_session_token(request.cookies.get(auth.SESSION_COOKIE_NAME))
    )
    if sess_tenant and not db.has_credits(sess_tenant):
        raise HTTPException(429, NO_CREDITS)

    try:
        token = await webcall_gate.gate.issue_ticket(client_ip, mode=mode, agent_id=agent_id,
                                                     budget=not sess_tenant or _on_free_credits(sess_tenant))
        return {"ticket": token, "ttl": 30, "expiresIn": 30}
    except PermissionError as e:
        raise HTTPException(429, "Bahut jaldi-jaldi call shuru ho rahi hain. 10 minute baad koshish karein.") from e
    except ValueError as e:
        raise HTTPException(402, "Aaj ke free call minute khatam ho gaye. Kal dobara koshish karein.") from e


@app.websocket("/api/web-call/ws")
async def web_call(ws: WebSocket) -> None:
    """Talk to the agent from the browser. One socket per call."""
    client_ip = webcall_gate.get_real_client_ip(ws)
    origin = ws.headers.get("origin")

    # 1. Origin check
    if not webcall_gate.gate.check_origin(origin):
        await ws.close(code=webcall_gate.WS_CLOSE_FORBIDDEN_ORIGIN)
        return

    # 2. Read the ticket (subprotocol or first message ONLY - never from query string)
    ticket_token = None
    subprotocol_selected = None
    protocols = ws.headers.get("sec-websocket-protocol", "").split(",")
    for proto in protocols:
        proto = proto.strip()
        if proto.startswith("vf-ticket."):
            ticket_token = proto.split(".", 1)[1]
            subprotocol_selected = proto
            break

    # Accept before refusing: a browser never sees the close code of a refused handshake,
    # so "too many calls" looked like a dead server.
    await ws.accept(subprotocol=subprotocol_selected)

    # 3. Daily budget check (global and per-IP)
    caller = (auth.verify_session_record(ws.cookies.get(auth.SESSION_COOKIE_NAME)) or {}).get("tenant_id")
    budgeted = not caller or _on_free_credits(caller)
    if budgeted and not await webcall_gate.gate.check_budget_ok(client_ip):
        await ws.close(code=webcall_gate.WS_CLOSE_BUDGET_EXCEEDED)
        return

    # 4. WS connect rate limit check (separate from ticket-issue rate limit)
    if not await webcall_gate.gate.check_ws_rate_limit(client_ip):
        await ws.close(code=webcall_gate.WS_CLOSE_RATE_LIMITED)
        return

    if not ticket_token:
        try:
            init_msg = await asyncio.wait_for(ws.receive(), timeout=5.0)
            if init_msg.get("type") == "websocket.receive" and "text" in init_msg:
                import json
                init_data = json.loads(init_msg["text"])
                ticket_token = init_data.get("ticket")
        except Exception:
            ticket_token = None

    ticket_data = await webcall_gate.gate.consume_ticket(ticket_token, client_ip)
    if not ticket_data:
        await ws.close(code=webcall_gate.WS_CLOSE_INVALID_TICKET)
        return

    agent_id = ticket_data.get("agent_id") or ws.query_params.get("agent")
    mode = ticket_data.get("mode") or ws.query_params.get("mode")
    assistant = mode == "assistant"
    # The login middleware covers http only, so read the session here too: a
    # signed-in business must reach its OWN agents, not the main owner's.
    login = auth.verify_session_record(ws.cookies.get(auth.SESSION_COOKIE_NAME)) or {}
    tenant = str(login.get("tenant_id") or "default")
    if assistant:
        tenant = await _owner_ok(ws)
        if not tenant:
            await ws.send_json({"type": "error", "text": "Assistant ke liye pehle dashboard mein login karein."})
            await ws.close()
            return

    # The whole call runs in the owner's OWN business DB (physical isolation): the
    # dashboard login's tenant, so one business never reaches another's data.
    tenant_tok = db.set_active_tenant(tenant)
    tenant_db_tok = db.set_active_db_path(db.tenant_db_path(tenant)) if tenant != "default" else None

    def _reset_tenant() -> None:
        if tenant_db_tok is not None:
            db.reset_active_db_path(tenant_db_tok)
        db.reset_active_tenant(tenant_tok)

    session = webcall.Session(int(agent_id) if agent_id else None,
                              caller_key=ws.query_params.get("caller"), assistant=assistant)

    slot_acquired = False
    # 5. Concurrent slot acquisition
    if not await webcall_gate.gate.acquire_slot(session.id, client_ip):
        await ws.close(code=webcall_gate.WS_CLOSE_SERVER_BUSY)
        _reset_tenant()
        return
    slot_acquired = True

    # A page that can send the microphone without a break asks for it. Older open pages do not.
    live = ws.query_params.get("live") == "1" and live_call.available()
    call_start_time = time.time()
    frame_times: list[float] = []
    session.open_record()
    if login:
        db.record_usage_event(tenant, "call", "Assistant se baat ki" if assistant else "Web call ki", db.CREDITS_PER_MINUTE)
    await ws.send_json(
        {"type": "connected", "callId": session.id, "agent": session.agent.get("name", ""), "live": live}
    )

    try:
        if live:
            return await live_call.talk(ws, session)
        await webcall.speak(ws, session, session.greeting)
        while True:
            # Duration limit check
            elapsed = time.time() - call_start_time
            if elapsed > webcall_gate.MAX_WEBCALL_DURATION_SECONDS:
                await ws.send_json({"type": "ended", "reason": "duration_limit"})
                await ws.close(code=webcall_gate.WS_CLOSE_DURATION_EXCEEDED)
                break

            # Idle timeout
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=webcall_gate.WEBCALL_IDLE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "ended", "reason": "idle_timeout"})
                await ws.close()
                break

            if message.get("type") == "websocket.disconnect":
                break

            if (time.time() - call_start_time) > webcall_gate.MAX_WEBCALL_DURATION_SECONDS:
                await ws.send_json({"type": "ended", "reason": "duration_limit"})
                await ws.close(code=webcall_gate.WS_CLOSE_DURATION_EXCEEDED)
                break

            # Frame rate cap safeguard
            now_frame = time.time()
            frame_times = [t for t in frame_times if now_frame - t <= 1.0]
            if len(frame_times) >= webcall_gate.MAX_FRAME_RATE_PER_SEC:
                await ws.close(code=webcall_gate.WS_CLOSE_FRAME_TOO_LARGE)
                break
            frame_times.append(now_frame)

            # Frame size safeguard
            if "bytes" in message and len(message["bytes"]) > webcall_gate.MAX_FRAME_SIZE_BYTES:
                await ws.close(code=webcall_gate.WS_CLOSE_FRAME_TOO_LARGE)
                break
            if "text" in message and len(message["text"].encode()) > webcall_gate.MAX_FRAME_SIZE_BYTES:
                await ws.close(code=webcall_gate.WS_CLOSE_FRAME_TOO_LARGE)
                break

            if "text" in message:
                try:
                    import json
                    payload = json.loads(message["text"])
                    kind = payload.get("type")
                except Exception:
                    payload, kind = {}, None
                if kind == "ping":
                    await ws.send_json({"type": "pong"})
                elif kind == "barge":
                    session.interrupted()
                elif kind == "say" and isinstance(payload.get("text"), str):
                    await webcall.respond(ws, session, payload["text"])
                continue
            if (audio := message.get("bytes")) is not None:
                await webcall.handle_turn(ws, session, audio)
    except WebSocketDisconnect:
        pass
    finally:
        if slot_acquired:
            duration_sec = time.time() - call_start_time
            await webcall_gate.gate.release_slot(session.id, client_ip, duration_sec if budgeted else 0)
            if login:
                _charge_minutes(tenant, duration_sec)
        session.close_record()
        _finalize_later(session)
        _reset_tenant()


def _on_free_credits(tenant: str) -> bool:
    """The free daily minutes of all callers together protect the owner's bill from made-up accounts.
    Shops that bought credits, or got their own limit from the owner, do not share them."""
    now = db.credits(tenant)
    return not (now["bought"] or now["customLimit"])


def _charge_minutes(tenant: str, seconds: float) -> None:
    """The first minute was paid at the start of the call.

    shortcut: a call that is running is not cut when the credits end; the maximum call length bounds the loss."""
    if (more := math.ceil(seconds / 60) - 1) > 0:
        db.record_usage_event(tenant, "minutes", f"Call {more + 1} minute chali", more * db.CREDITS_PER_MINUTE)


_finalizing: set[asyncio.Task] = set()


def _finalize_later(session) -> None:
    task = asyncio.create_task(_finalize(session))
    _finalizing.add(task)
    task.add_done_callback(_finalizing.discard)

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _get_loopback_set() -> set[str]:
    """In production, strictly loopback addresses (127.0.0.1, ::1, localhost).
    testclient/testserver are excluded from production.
    """
    if os.getenv("ENV", "").lower() == "production":
        return _LOOPBACK
    return {"127.0.0.1", "::1", "localhost", "testclient", "testserver"}


def _from_this_computer(conn: Request | WebSocket) -> bool:
    """True for a browser on the machine the app runs on, never for the public link."""
    loopback = _get_loopback_set()
    fwd = conn.headers.get("x-forwarded-for", "")
    return (
        webcall_gate.get_real_client_ip(conn) in loopback
        and conn.headers.get("host", "").split(":")[0].strip().lower() in loopback
        and (not fwd or all(p.strip() in loopback for p in fwd.split(",")))
    )


async def _owner_ok(ws: WebSocket) -> str | None:
    """Tenant for a socket allowed to drive the owner assistant, else None.

    The dashboard login authorises it: the same-origin session cookie carries that
    login's tenant, so a business can only ever reach its OWN assistant and data.
    Without a login, loopback on this machine is the main owner (tenant
    "default"). A session token — or a legacy
    ASSISTANT_PIN-exchanged token — in the first message is also accepted.
    """
    # The dashboard login cookie travels with the same-origin WS handshake. It
    # comes first, so a business signed in on this machine still gets its own.
    cookie_tenant = auth.verify_session_token(ws.cookies.get(auth.SESSION_COOKIE_NAME))
    if cookie_tenant:
        return cookie_tenant

    if _from_this_computer(ws):
        return "default"

    # Fallback: a token in the first message — a dashboard session token, or a
    # legacy ASSISTANT_PIN-exchanged token (which maps to the main owner).
    try:
        first = await asyncio.wait_for(ws.receive_json(), timeout=15)
    except Exception:  # noqa: BLE001 - timeout, bad json, disconnect: all a no
        return None

    if not isinstance(first, dict) or first.get("type") != "auth":
        return None

    token = str(first.get("token") or "").strip()
    if not token:
        if hasattr(ws, "send_json"):
            await ws.send_json({
                "type": "error",
                "text": "Assistant ke liye owner login chahiye — pehle dashboard mein login karein.",
                "retry_after": 5,
            })
        return None

    sess_tenant = auth.verify_session_token(token)
    if sess_tenant:
        return sess_tenant
    if assistant_auth.auth_manager.verify_session_token(token):
        return "default"

    if hasattr(ws, "send_json"):
        await ws.send_json({"type": "error", "text": assistant_auth.GENERIC_ERROR_MESSAGE, "retry_after": 5})
    return None

@app.post("/api/assistant/auth")
async def assistant_auth_endpoint(request: Request, payload: dict = Body(...)) -> dict:
    """Exchange ASSISTANT_PIN for a short-lived random session token."""
    client_ip = webcall_gate.get_real_client_ip(request)
    pin = payload.get("pin")
    # Identity is strictly None on unauthenticated HTTP endpoints: unauthenticated clients
    # cannot specify an identity (e.g. owner phone) to cause a denial-of-service/lockout against another user.
    # Identity tracking is reserved for authenticated/tamper-proof channels (e.g. verified WhatsApp sender phone).
    success, token, retry_after, error_msg = assistant_auth.auth_manager.authenticate(
        pin, ip=client_ip
    )
    if not success:
        return JSONResponse(
            status_code=401,
            content={"detail": error_msg, "retry_after": retry_after},
            headers={"Retry-After": str(retry_after)},
        )
    return {
        "status": "ok",
        "token": token,
        "expires_in": assistant_auth.SESSION_TTL_SECONDS,
    }


@app.get("/api/assistant/status")
async def assistant_status_endpoint(request: Request, authorization: str | None = Header(default=None)) -> dict:
    """Check session authentication status. Never leaks whether PIN is unset, lengths, or lockouts to unauthenticated callers."""
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()

    if not token or not assistant_auth.auth_manager.verify_session_token(token):
        return {"authenticated": False}

    return {
        "authenticated": True,
        "expires_in": assistant_auth.auth_manager.get_session_remaining_ttl(token),
    }



async def _finalize(session) -> None:
    try:
        await webcall.finalize(session)
        events.broadcast("call_update", {"callId": session.id, "status": "ended"})
    except Exception as e:  # noqa: BLE001
        log.warning("post-call processing failed for %s: %s", session.id, e)


# --- phone calls (Plivo) ------------------------------------------------

_INDIAN_NUMBER = re.compile(r"91[1-9]\d{9}")


def _indian_number(raw: str) -> str:
    number = db.normalize_phone(raw)
    if number and not _INDIAN_NUMBER.fullmatch(number):
        raise HTTPException(422, "10 ank ka sahi number daalein, jaise 98123 45678.")
    return number


@app.get("/api/phone/line")
def phone_line() -> dict:
    return db.phone_line(db.current_tenant())


@app.put("/api/phone/line")
def phone_line_save(own_number: str = Body(..., embed=True)) -> dict:
    db.set_own_number(db.current_tenant(), _indian_number(own_number))
    return db.phone_line(db.current_tenant())


@app.put("/api/agents/{agent_id}/answers-calls")
def agent_answers_calls(agent_id: int, on: bool = Body(..., embed=True)) -> dict:
    try:
        db.set_answers_calls(agent_id, on)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    return {"ok": True}


@app.get("/api/admin/phone-lines", dependencies=[Depends(_admin_panel_only)])
def admin_phone_lines() -> dict:
    return {"connected": phone_call.configured(), "lines": db.phone_lines()}


@app.put("/api/admin/phone-lines/{tenant}", dependencies=[Depends(_admin_panel_only)])
def admin_phone_line_assign(tenant: str, number: str = Body(..., embed=True)) -> dict:
    _admin_row(tenant)
    number = _indian_number(number)
    if number and number == db.phone_line(tenant)["ownNumber"]:
        raise HTTPException(422, "Ye to dukaan ka apna number hai. Yahan khareeda hua number daalein.")
    try:
        db.assign_phone_number(tenant, number)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


def _public_base(request: Request) -> str:
    return os.getenv("PUBLIC_URL", "").rstrip("/") or (
        f"http{'s' if auth.is_https_request(request) else ''}://{request.headers.get('host', '')}")


async def _from_plivo(request: Request) -> tuple[str, dict]:
    """(our address as Plivo knows it, what it says). Anybody else is refused."""
    base = _public_base(request)
    form = {k: str(v) for k, v in (await request.form()).items()}
    if not phone_call.signed_by_plivo(base + request.url.path, form,
                                      request.headers.get("x-plivo-signature-v3-nonce", ""),
                                      request.headers.get("x-plivo-signature-ma-v3", "")):
        raise HTTPException(403, "Bad signature")
    if not db.webhook_is_new("plivo", request.headers["x-plivo-signature-v3-nonce"]):
        raise HTTPException(409, "Already answered")
    return base, form


def _stream_xml(base: str, ticket: str) -> str:
    return phone_call.answer_xml(f"{base.replace('http', 'ws', 1)}/api/phone/stream/{ticket}")


@app.post("/api/phone/outgoing")
async def phone_outgoing(request: Request) -> Response:
    """Somebody a campaign rang has picked up."""
    base, form = await _from_plivo(request)
    call = campaign_calls.ringing(form)
    xml = _stream_xml(base, phone_call.issue_ticket(call["tenant"], call["agent_id"], call["caller"], call)) if call else phone_call.HANG_UP
    return Response(xml, media_type="application/xml")


@app.post("/api/phone/over")
async def phone_over(request: Request) -> dict:
    """A call that a campaign made has ended, or was never picked up."""
    _, form = await _from_plivo(request)
    if call := campaign_calls.ringing(form):
        call["outcome"] = form.get("CallStatus", "")
        call["over"].set()
    return {"ok": True}


@app.post("/api/phone/answer")
async def phone_answer(request: Request) -> Response:
    """Plivo asks what to do with a call. Only a shop with an agent switched on picks up."""
    base, form = await _from_plivo(request)

    def answer(xml: str, why: str) -> Response:
        log.info("phone call %s: %s", form.get("CallUUID"), why)
        return Response(xml, media_type="application/xml")

    tenant = db.business_for_number(db.normalize_phone(form.get("To", "")))
    if not tenant:
        return answer(phone_call.HANG_UP, "this number belongs to no shop")
    with db.business(tenant):
        agent_id = db.answering_agent()
    if not agent_id:
        return answer(phone_call.HANG_UP, "no agent is switched on")
    if webcall_gate.gate.active_count >= webcall_gate.MAX_CONCURRENT_WEBCALLS:
        return answer(phone_call.HANG_UP, "all lines are busy")
    if not db.has_credits(tenant):
        return answer(phone_call.HANG_UP, "this shop has no credits left")
    caller = db.normalize_phone(form.get("From", ""))
    # Some networks show the forwarding shop instead of the caller. Then we do not know who it is.
    if not caller.isdigit() or caller == db.phone_line(tenant)["ownNumber"]:
        caller = "unknown"
    ticket = phone_call.issue_ticket(tenant, agent_id, caller)
    return answer(_stream_xml(base, ticket), "answered")


@app.websocket("/api/phone/stream/{ticket}")
async def phone_stream(ws: WebSocket, ticket: str) -> None:
    """The caller's voice, for a call that phone_answer or phone_outgoing just accepted."""
    call = phone_call.take_ticket(ticket)
    if not call:
        await ws.close(code=webcall_gate.WS_CLOSE_INVALID_TICKET)
        return
    with db.business(call["tenant"]):
        caller, ringing = call["caller"], call["ringing"]
        session = webcall.Session(call["agent_id"], caller_key=None if caller == "unknown" else caller, phone=caller,
                                  calling=ringing and ringing["calling"])
        if not await webcall_gate.gate.acquire_slot(session.id, "phone"):
            await ws.close(code=webcall_gate.WS_CLOSE_SERVER_BUSY)
            return
        started = time.time()
        try:
            await ws.accept()
            session.open_record()
            if ringing:
                ringing["answered"] = True
                db.set_target_status(ringing["target"], "called", call_id=session.id)
            db.record_usage_event(call["tenant"], "call", "Phone call", db.CREDITS_PER_MINUTE)
            await phone_call.talk(ws, session)
            await ws.close()  # ends the call on Plivo's side too
        except (WebSocketDisconnect, asyncio.TimeoutError):
            pass
        finally:
            # 0 seconds: phone calls use credits and must not use up the web calls' daily minutes.
            await webcall_gate.gate.release_slot(session.id)
            _charge_minutes(call["tenant"], time.time() - started)
            session.close_record()
            if ringing:
                if any(who == "Caller" and opt_out.wants_no_calls(text) for _, who, text in session.log):
                    db.no_more_calls(caller)
                    db.set_target_status(ringing["target"], "opted_out", session.id, "Inhone aage call karne se mana kiya")
                ringing["over"].set()
            _finalize_later(session)


# --- vapi webhook -------------------------------------------------------

# endedReason -> what the dashboard shows. Anything unmapped is just "Answered".
OUTCOME_BY_REASON = {
    "customer-did-not-answer": "Missed",
    "customer-busy": "Missed",
    "assistant-forwarded-call": "Escalated",
    "assistant-error": "Escalated",
    "pipeline-error": "Escalated",
}


@app.post("/api/vapi/webhook")
async def webhook(request: Request, x_vapi_secret: str | None = Header(default=None)) -> dict:
    import hmac
    if not vapi.WEBHOOK_SECRET or not x_vapi_secret or not hmac.compare_digest(x_vapi_secret.encode(), vapi.WEBHOOK_SECRET.encode()):
        raise HTTPException(401, "bad or missing webhook secret")

    msg = (await request.json()).get("message", {})
    kind = msg.get("type")
    sent = msg.get("timestamp")  # milliseconds. A report is saved under its call, so a late one does no harm.
    if kind != "end-of-call-report" and isinstance(sent, (int, float)) and abs(time.time() - sent / 1000) > 300:
        raise HTTPException(409, "This message is too old")

    # Inbound call arrives from our own SIP trunk; tell Vapi how to behave.
    if kind == "assistant-request":
        return {"assistant": vapi.assistant()}

    if kind == "status-update":
        call = msg.get("call", {})
        if call.get("id"):
            db.upsert_call(
                call["id"],
                status=msg.get("status", "unknown"),
                phone=_caller(call),
            )
        return {"ok": True}

    if kind == "end-of-call-report":
        _save_report(msg)
        # M6 post-call pipeline: emit telephony.call.ended event to trigger automation rules
        try:
            from app.chat import automation
            call_obj = msg.get("call") or {}
            phone_num = _caller(call_obj)
            analysis = msg.get("analysis") or {}
            structured = analysis.get("structuredData") or {}
            asyncio.create_task(automation.emit_event(
                event_type="telephony.call.ended",
                payload={
                    "call_id": call_obj.get("id"),
                    "caller_phone": phone_num,
                    "duration_seconds": _duration(msg, call_obj),
                    "outcome": structured.get("outcome") or "Answered",
                    "intent": structured.get("intent") or "General enquiry",
                    "transcript_summary": analysis.get("summary") or msg.get("transcript") or ""
                },
                idempotency_key=f"vapi_eoc_{call_obj.get('id')}"
            ))
        except Exception as e:
            log.warning(f"Failed to emit post-call automation event: {e}")
        return {"ok": True}

    if kind == "tool-calls":
        return {"results": _run_tools(msg)}

    return {"ok": True}


def _caller(call: dict) -> str:
    return call.get("customer", {}).get("number") or "unknown"


def _duration(msg: dict, call: dict) -> int:
    if msg.get("durationSeconds"):
        return round(msg["durationSeconds"])
    started, ended = call.get("startedAt"), call.get("endedAt")
    if started and ended:
        delta = datetime.fromisoformat(ended.replace("Z", "+00:00")) - datetime.fromisoformat(
            started.replace("Z", "+00:00")
        )
        return round(delta.total_seconds())
    return 0


def _save_report(msg: dict) -> None:
    call = msg.get("call", {})
    artifact = msg.get("artifact", {})
    analysis = msg.get("analysis", {})
    structured = analysis.get("structuredData") or {}

    db.upsert_call(
        call.get("id", ""),
        status="ended",
        phone=_caller(call),
        name=structured.get("name") or "Unknown",
        language=structured.get("language") or "Hindi",
        intent=structured.get("intent") or (analysis.get("summary") or "General enquiry")[:80],
        duration_sec=_duration(msg, call),
        outcome=structured.get("outcome")
        or OUTCOME_BY_REASON.get(msg.get("endedReason", ""), "Answered"),
        transcript=artifact.get("transcript") or msg.get("transcript"),
        recording_url=artifact.get("recordingUrl") or msg.get("recordingUrl"),
        started_at=call.get("startedAt") or datetime.now().astimezone().isoformat(),
    )
    caller_phone = _caller(call)
    call_outcome = structured.get("outcome") or OUTCOME_BY_REASON.get(msg.get("endedReason", ""), "Answered")
    events.broadcast("call_update", {"callId": call.get("id", ""), "phone": caller_phone, "status": "ended", "outcome": call_outcome})


def _run_tools(msg: dict) -> list[dict]:
    """Assistant-callable functions. Only what the demo needs, added on demand."""
    import json as _json
    from app.ai import tools

    phone = _caller(msg.get("call") or {})
    results = []
    for tc in msg.get("toolCallList", []):
        name = tc.get("name") or tc.get("function", {}).get("name", "")
        args = tc.get("arguments") or tc.get("function", {}).get("arguments") or {}
        if isinstance(args, str):
            try:
                args = _json.loads(args)
            except ValueError:
                args = {}
        if name == "book_appointment":
            results.append({
                "name": name,
                "toolCallId": tc.get("id"),
                "result": tools.run(name, {
                    "item": args.get("item") or "Appointment",
                    "name": args.get("name"),
                    "when": args.get("slot"),
                }, {"channel": "call", "phone": None if phone == "unknown" else phone}),
            })
        else:
            results.append({"name": name, "toolCallId": tc.get("id"),
                            "result": "Not available right now."})
    return results


# ---- Serve the built web UI (single-service deploy). Keep at the very end so
# every API and WebSocket route is matched before this SPA fallback. ----
import mimetypes  # noqa: E402

from fastapi.staticfiles import StaticFiles  # noqa: E402

mimetypes.add_type("image/webp", ".webp")  # missing from Python's list on Windows


class BuiltFiles(StaticFiles):
    """The website's build output. File names change with their content, so browsers keep them for a year."""

    async def get_response(self, path: str, scope):
        accepts = dict(scope["headers"]).get(b"accept-encoding", b"")
        small = b"br" in accepts and self.lookup_path(path + ".br")[1]  # written by the website build
        response = await super().get_response(path + ".br" if small else path, scope)
        if small:
            response.headers["Content-Encoding"] = "br"
        response.headers["Vary"] = "Accept-Encoding"
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


_WEBUI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui")
if os.path.isdir(_WEBUI):
    _assets_dir = os.path.join(_WEBUI, "assets")
    if os.path.isdir(_assets_dir):
        app.mount("/assets", BuiltFiles(directory=_assets_dir), name="assets")

    _SITE = os.path.join(_WEBUI, "site")  # the public pages, finished by the website build
    _OLD_ADDRESS, _ADDRESS = "voiceflow-hackmatrix-production.up.railway.app", request_guard.DOMAIN
    _PAGES = {"home": "Website ka pehla page", "app": "Login page", "me": "Customer page", "pricing": "Pricing page", "features": "Advertisement page",
              "how-it-works": "Kaise kaam karta hai", "privacy": "Privacy page", "terms": "Terms page", "refunds": "Refund page"}

    def _source(request: Request) -> str:
        """The site or campaign that sent this visitor."""
        came_from = request.query_params.get("utm_source") or urlsplit(request.headers.get("referer", "")).hostname or ""
        if came_from in (_ADDRESS, (request.headers.get("host") or "").split(":")[0]):
            return ""
        return re.sub(r"[^\w.-]", "", came_from).removeprefix("www.")[:40] or "Seedha link"

    @app.get("/{full_path:path}")
    def _serve_page(full_path: str, request: Request):
        """A built file, the app itself for /app and /me, or a public page. Anything else is a real 404."""
        if full_path.startswith("api/") or full_path == "health":
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        target = os.path.normpath(os.path.join(_WEBUI, full_path))
        if full_path and target.startswith(_WEBUI + os.sep) and os.path.isfile(target):
            return FileResponse(target)
        no_cache = {"Cache-Control": "no-cache"}
        if request.url.hostname == _OLD_ADDRESS:  # only pages move: phone calls still come in at the old one
            return RedirectResponse(request.url.replace(scheme="https", netloc=_ADDRESS), 302, no_cache)
        name = full_path.strip("/") or "home"
        first = name.split("/")[0]
        here = _from_this_computer(request)
        inside = first == "app" and auth.verify_session_token(request.cookies.get(auth.SESSION_COOKIE_NAME))
        if name == "app" and not inside and not here and not {"login", "signup"} & request.query_params.keys():
            # A shared link shows a stranger the website first. Its own buttons ask for the login by name.
            return RedirectResponse("/" + (f"?{request.url.query}" if request.url.query else ""), 302, no_cache)
        if first in ("app", "me") or (first == "admin" and here) or not os.path.isdir(_SITE):
            page = os.path.join(_WEBUI, "index.html")
        else:
            page = os.path.join(_SITE, f"{name}.html")
            if not re.fullmatch(r"[a-z-]+", name) or name == "404" or not os.path.isfile(page):
                return FileResponse(os.path.join(_SITE, "404.html"), 404, no_cache)
        agent = request.headers.get("user-agent", "")
        if "Mozilla" in agent and not re.search("bot|crawl|spider", agent, re.I) and not here:
            db.record_visit(_visitor(request), db.INSIDE if inside else _PAGES.get(first, first), _source(request))
        return FileResponse(page, headers=no_cache)
