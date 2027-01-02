"""Around every request: a firewall, limits, a request id, the time it took, gzip for big lists.

Plain ASGI, not BaseHTTPMiddleware, so live events, audio and downloads pass through unbuffered.
"""

import json
import logging
import re
import secrets
import time
from collections import Counter, deque
from urllib.parse import unquote_plus

from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse

from app.security import auth
from app.security import egress
from app.security import webcall_gate

log = logging.getLogger("voiceflow.request")

PER_MINUTE = 1200  # high on purpose: one mobile network address can hide many real users
PAGES_PER_MINUTE = 4 * PER_MINUTE  # pages, pictures and scripts of the website
ALL_PER_MINUTE = 20_000  # from everybody together; above it, or
MAX_BUSY = 300           # with this many requests at work at once, only people who are logged in are served
MAX_BODY = 40 * 1024 * 1024  # the voice samples for a clone are the biggest upload, 30 MB
MAX_TEXT = 2 * 1024 * 1024  # anything that is not a file: reading 40 MB of text takes more memory than the server has
SLOW_MS = 1000

# Lists and pages only. Login answers must stay uncompressed (BREACH), streams and audio must not be buffered.
GZIP = re.compile(
    r"/api/(conversations(/\d+/messages)?|calls|contacts|analytics|bookings|bills|stock|learned|agents"
    r"|campaigns|customer-accounts|whatsapp/decisions|models/hub|voice/library|admin/(live/)?\w+)"
    r"|/[a-z-]*"
)

SAFETY = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(self), geolocation=(), microphone=(self)",
    "Strict-Transport-Security": "max-age=15552000",  # browsers ignore it on plain http
}
DOMAIN = "voiceguruai.in"  # Cloudflare passes it on (deploy/cloudflare-worker.js), so the Host header says Railway
# Code runs only from our own files, Google sign-in and Razorpay, so text written by a stranger can never run.
# blob: is the microphone worklet of the web call. Nobody can show our login inside their page (frame-ancestors).
CSP = ("default-src 'self'; script-src 'self' blob: https://accounts.google.com https://checkout.razorpay.com; "
       "worker-src 'self' blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://accounts.google.com; "
       "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' data: blob: https:; "
       "connect-src 'self' blob: https://accounts.google.com https://*.razorpay.com{sockets}; "
       "frame-src 'self' https://accounts.google.com https://*.razorpay.com; object-src 'none'; base-uri 'self'; "
       "form-action 'self' https://*.razorpay.com; frame-ancestors 'self'")
_HOST = re.compile(r"[A-Za-z0-9.-]+(:\d+)?")

# What scanners and attack tools send. Only the address is checked: a shop may write anything in its own texts.
_PROBES = re.compile(r"/\.(env|git|svn|hg|aws|ssh|ht(access|passwd)|ds_store)|/(wp-(admin|login|content|includes)|phpmyadmin|"
                     r"cgi-bin|actuator|vendor/phpunit)|\.(php\d?|aspx?|jsp|cgi|bak|sql|pem)$", re.I)
_ATTACKS = {
    "SQL": re.compile(r"\bunion\b.{1,40}\bselect\b|\b(sleep|benchmark|pg_sleep)\s*\(|'\s*or\s+['\"\d(].{0,20}=|"
                      r";\s*(drop|delete|insert|update|alter)\s|\binformation_schema\b", re.I | re.S),
    "Script": re.compile(r"<\s*(script|iframe|svg|img)\b|javascript:|\bon(error|load|click)\s*=|\$\{jndi:", re.I),
    "File": re.compile(r"\.\.[/\\]|/etc/(passwd|shadow)|\x00|win\.ini", re.I),
}
_TOOLS = re.compile(r"sqlmap|nikto|nuclei|masscan|zgrab|wpscan|dirbuster|gobuster|acunetix|nessus|havij", re.I)

# shortcut: these live in this one process and are lost on restart, move to Redis with a second server
recent: deque = deque(maxlen=5000)  # (route, ms, status)
blocked: Counter = Counter()  # reason -> times
blocked_last: deque = deque(maxlen=30)
_minute: list = [0, Counter()]
_busy = 0


def _count(who: str) -> int:
    minute = int(time.time() // 60)
    if _minute[0] != minute:
        _minute[:] = [minute, Counter()]
    _minute[1][who] += 1
    return _minute[1][who]


def attack(path: str, query: str = "", agent: str = "") -> str | None:
    """What kind of attack this address looks like, None for an ordinary one."""
    if _PROBES.search(path):
        return "Scanner"
    if _TOOLS.search(agent):
        return "Scanner"
    text = f"{path}?{unquote_plus(unquote_plus(query))}"  # twice: attackers encode twice to slip through
    return next((name for name, shape in _ATTACKS.items() if shape.search(text)), None)


# /api/v1/calls and /api/calls are the same today. An answer that must change its shape gets /api/v2/ beside the old
# one; test_contract.py fails when anything an older app uses disappears.
VERSION = "/api/v1/"


class RequestGuard:
    def __init__(self, app):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1000, compresslevel=5)

    async def __call__(self, scope, receive, send):
        global _busy
        if scope.get("path", "").startswith(VERSION):  # here, so that the login check and the firewall see the real address
            scope = {**scope, "path": "/api/" + scope["path"][len(VERSION):], "raw_path": None}
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id, started, path = secrets.token_hex(6), time.perf_counter(), scope["path"]
        visitor = HTTPConnection(scope)
        host = visitor.headers.get("host", "")
        csp = CSP.format(sockets=f" wss://{DOMAIN}" + (f" wss://{host} ws://{host}" if _HOST.fullmatch(host) else ""))  # old iPhones need the name

        async def timed(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["X-Request-ID"] = request_id
                if path.startswith("/api/"):
                    out["API-Version"] = "1"
                for name, value in SAFETY.items():
                    out.setdefault(name, value)
                if path not in ("/docs", "/redoc"):  # development only, their scripts come from elsewhere
                    out.setdefault("Content-Security-Policy", csp)
                # The route pattern, never the address: addresses carry phone numbers.
                route = getattr(scope.get("route"), "path", "other")
                ms, status = (time.perf_counter() - started) * 1000, message["status"]
                recent.append((route, ms, status))
                if status >= 500 or ms >= SLOW_MS:
                    log.warning(json.dumps({"id": request_id, "method": scope["method"], "route": route,
                                            "status": status, "ms": round(ms)}))
            await send(message)

        ip = webcall_gate.get_real_client_ip(visitor)

        async def refuse(status, why, text, wait=0):
            blocked[why] += 1
            blocked_last.append({"ts": time.time(), "why": why, "from": webcall_gate.mask_ip(ip)})
            log.warning(json.dumps({"id": request_id, "blocked": why, "from": webcall_gate.mask_ip(ip)}))
            headers = {"Retry-After": str(wait)} if wait else None
            await JSONResponse({"detail": text}, status, headers=headers)(scope, receive, timed)

        if kind := attack(path, scope["query_string"].decode("latin-1"), visitor.headers.get("user-agent", "")):
            if kind == "Scanner":
                return await refuse(404, kind, "Not Found")  # tells it nothing
            return await refuse(400, kind, "Ye request suraksha ke liye roki gayi.")
        # Still a trusted address after unwrapping the proxy = this computer (the WhatsApp bridge).
        if not webcall_gate.is_trusted_proxy(ip) and not path.startswith("/health"):
            limit, who = (PER_MINUTE, ip) if path.startswith("/api/") else (PAGES_PER_MINUTE, f"{ip} pages")
            if _count(who) > limit:
                return await refuse(429, "Ek hi jagah se bheed", "Bahut zyada requests. Ek minute baad try karein.", 60)
            if (_count("everybody") > ALL_PER_MINUTE or _busy >= MAX_BUSY) and not auth.signed_jti(visitor.cookies.get(auth.SESSION_COOKIE_NAME)):
                return await refuse(503, "Sab jagah se bheed", "Abhi bahut bheed hai. Ek minute baad try karein.", 60)
            most = MAX_BODY if visitor.headers.get("content-type", "").lower().startswith("multipart/") else MAX_TEXT
            if int(visitor.headers.get("content-length") or 0) > most:
                return await refuse(413, "Bahut badi file", "File bahut badi hai.")
            receive = _at_most(receive, most)

        app = self.gzip if scope["method"] == "GET" and GZIP.fullmatch(path) else self.app
        counts = path != "/api/events"  # open for as long as the page is
        _busy += counts
        try:
            await app(scope, receive, timed)
        finally:
            _busy -= counts


def _at_most(receive, most):
    """The size again while the body arrives: a sender can leave the length out."""
    size = 0

    async def counted():
        nonlocal size
        message = await receive()
        size += len(message.get("body", b""))
        return message if size <= most else {"type": "http.disconnect"}

    return counted


def report() -> dict:
    """Response times since the last restart: p50 is a typical visitor, p95 the slow ones. And what was refused."""
    routes: dict[str, list] = {}
    for route, ms, status in list(recent):
        routes.setdefault(route, []).append((ms, status))
    rows = []
    for route, hits in routes.items():
        times = sorted(ms for ms, _ in hits)
        rows.append({"route": route, "count": len(hits), "p50": round(times[(len(times) - 1) // 2]),
                     "p95": round(times[int(0.95 * (len(times) - 1))]), "errors": sum(s >= 500 for _, s in hits)})
    return {"routes": sorted(rows, key=lambda r: -r["p95"])[:20],
            "blocked": [{"why": why, "count": n} for why, n in blocked.most_common()],
            "blockedLast": list(blocked_last)[::-1],
            "outgoing": [{"host": host, "count": n} for host, n in egress.refused.most_common(20)]}
