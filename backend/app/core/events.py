"""Server-Sent Events for live dashboard updates.

Endpoints:
    POST /api/events/ticket  — returns a single-use 60s ticket (requires Bearer token)
    GET  /api/events         — the SSE stream (authenticated via ?ticket=...)

A heartbeat every 15 seconds keeps proxies from closing the connection.
The real API token NEVER appears in the EventSource URL or proxy access logs.

Usage from other modules:
    import events
    events.broadcast("call_update", {"id": "CL-abc", "status": "ended"})
"""

import asyncio
import hmac
import json
import logging
import secrets
import time
from typing import Any

from fastapi import HTTPException, Request
from starlette.responses import StreamingResponse

from app.core import db

log = logging.getLogger("voiceflow.events")

# Every connected SSE client and the business it belongs to.
_clients: dict[asyncio.Queue, str] = {}

# In-memory single-use tickets: {ticket: (expiry_timestamp, business)}
_tickets: dict[str, tuple[float, str]] = {}

HEARTBEAT_INTERVAL = 15  # seconds
TICKET_TTL = 60.0  # seconds


def _cleanup_tickets() -> None:
    now = time.time()
    expired = [t for t, (exp, _) in _tickets.items() if exp < now]
    for t in expired:
        _tickets.pop(t, None)


def create_ticket() -> str:
    """Generate a cryptographically secure 60s single-use ticket for the signed-in business."""
    _cleanup_tickets()
    ticket = secrets.token_urlsafe(32)
    _tickets[ticket] = (time.time() + TICKET_TTL, db.current_tenant())
    return ticket


def verify_and_consume_ticket(ticket: str | None) -> str | None:
    """Consume a single-use ticket; returns the business it was issued to, None if invalid."""
    if not ticket:
        return None
    _cleanup_tickets()
    matched_key = None
    for active_ticket in list(_tickets.keys()):
        if hmac.compare_digest(active_ticket.encode(), ticket.encode()):
            matched_key = active_ticket
            break
    if matched_key:
        return _tickets.pop(matched_key)[1]
    return None


def connect_client(tenant: str) -> asyncio.Queue:
    queue: asyncio.Queue = asyncio.Queue(maxsize=256)
    _clients[queue] = tenant
    return queue


def broadcast(event_type: str, data: Any = None) -> None:
    """Push an event to the current business's open dashboards. Fire-and-forget, never blocks."""
    payload = json.dumps(data) if data is not None else "{}"
    message = f"event: {event_type}\ndata: {payload}\n\n"
    dead: list[asyncio.Queue] = []
    current = db.current_tenant()
    for q, tenant in list(_clients.items()):
        if tenant != current:
            continue
        try:
            q.put_nowait(message)
        except asyncio.QueueFull:
            dead.append(q)
    for q in dead:
        _clients.pop(q, None)


async def _event_generator(request: Request, queue: asyncio.Queue):
    """Yield SSE messages until the client disconnects."""
    try:
        while True:
            if await request.is_disconnected():
                break
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_INTERVAL)
                if msg is None:
                    break
                yield msg
            except asyncio.TimeoutError:
                # Heartbeat — SSE comment line keeps proxies and browsers alive.
                yield f": heartbeat {int(time.time())}\n\n"
    finally:
        _clients.pop(queue, None)
        log.debug("SSE client disconnected (%d remaining)", len(_clients))


async def sse_endpoint(request: Request) -> StreamingResponse:
    """GET /api/events — the SSE stream.

    A valid single-use ticket is required wherever the rest of the API needs a login.
    """
    from app.security import auth

    tenant = "default"
    if auth.API_TOKEN or not auth._no_login_needed():
        tenant = verify_and_consume_ticket(request.query_params.get("ticket"))
        if not tenant:
            raise HTTPException(401, "Invalid or expired SSE ticket")

    queue = connect_client(tenant)
    log.debug("SSE client connected (%d total)", len(_clients))

    # Send an initial connected event so the client knows it's working.
    await queue.put("event: connected\ndata: {}\n\n")

    return StreamingResponse(
        _event_generator(request, queue),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # disable Nginx/reverse proxy buffering
        },
    )


def hang_up(tenant: str) -> None:
    """End the open streams of one business. Its pages connect again, which needs a login that still works."""
    for queue, owner in list(_clients.items()):
        if owner == tenant:
            _clients.pop(queue, None)
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)


def client_count() -> int:
    return len(_clients)
