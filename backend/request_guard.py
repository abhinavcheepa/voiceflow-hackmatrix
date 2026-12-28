"""Around every request: a limit per visitor, a request id, the time it took, gzip for big lists.

Plain ASGI, not BaseHTTPMiddleware, so live events, audio and downloads pass through unbuffered.
"""

import json
import logging
import re
import secrets
import time
from collections import Counter, deque

from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse

import webcall_gate

log = logging.getLogger("voiceflow.request")

PER_MINUTE = 1200  # high on purpose: one mobile network address can hide many real users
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
    "Content-Security-Policy": "frame-ancestors 'self'",  # nobody can show our login inside their page
    "Strict-Transport-Security": "max-age=15552000",  # browsers ignore it on plain http
}

# shortcut: both live in this one process and are lost on restart, move to Redis with a second server
recent: deque = deque(maxlen=5000)  # (route, ms, status)
_minute: list = [0, Counter()]


def _over_limit(ip: str) -> bool:
    minute = int(time.time() // 60)
    if _minute[0] != minute:
        _minute[:] = [minute, Counter()]
    _minute[1][ip] += 1
    return _minute[1][ip] > PER_MINUTE


class RequestGuard:
    def __init__(self, app):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1000, compresslevel=5)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id, started, path = secrets.token_hex(6), time.perf_counter(), scope["path"]

        async def timed(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["X-Request-ID"] = request_id
                for name, value in SAFETY.items():
                    out.setdefault(name, value)
                # The route pattern, never the address: addresses carry phone numbers.
                route = getattr(scope.get("route"), "path", "other")
                ms, status = (time.perf_counter() - started) * 1000, message["status"]
                recent.append((route, ms, status))
                if status >= 500 or ms >= SLOW_MS:
                    log.warning(json.dumps({"id": request_id, "method": scope["method"], "route": route,
                                            "status": status, "ms": round(ms)}))
            await send(message)

        if path.startswith("/api/"):
            ip = webcall_gate.get_real_client_ip(HTTPConnection(scope))
            # Still a trusted address after unwrapping the proxy = this computer (the WhatsApp bridge).
            if not webcall_gate.is_trusted_proxy(ip) and _over_limit(ip):
                refusal = JSONResponse({"detail": "Bahut zyada requests. Ek minute baad try karein."},
                                       429, headers={"Retry-After": "60"})
                return await refusal(scope, receive, timed)
        app = self.gzip if scope["method"] == "GET" and GZIP.fullmatch(path) else self.app
        await app(scope, receive, timed)


def report() -> dict:
    """Response times since the last restart: p50 is a typical visitor, p95 the slow ones."""
    routes: dict[str, list] = {}
    for route, ms, status in list(recent):
        routes.setdefault(route, []).append((ms, status))
    rows = []
    for route, hits in routes.items():
        times = sorted(ms for ms, _ in hits)
        rows.append({"route": route, "count": len(hits), "p50": round(times[len(times) // 2]),
                     "p95": round(times[int(0.95 * (len(times) - 1))]), "errors": sum(s >= 500 for _, s in hits)})
    return {"routes": sorted(rows, key=lambda r: -r["p95"])[:20]}
