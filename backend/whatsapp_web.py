"""WhatsApp via the local wa-bridge (WhatsApp Web).

The alternative to Meta's Cloud API: no business KYC, no approval wait — scan a
QR code with an ordinary WhatsApp account and it works. The bridge is a small
Node service in ../wa-bridge that drives WhatsApp Web; this module is just the
client for it.

⚠ Driving WhatsApp Web is against WhatsApp's Terms of Service and numbers do
  get banned. Use a dedicated number, never a personal or primary one.
"""

import base64
import os

import httpx

import logging
import os
import hmac

import db

log = logging.getLogger("voiceflow.whatsapp_web")

def get_bridge_url() -> str:
    return (os.getenv("WA_BRIDGE_URL") or "http://127.0.0.1:8100").rstrip("/")

TOKEN = ""

def get_bridge_token() -> str:
    tok = os.getenv("WA_BRIDGE_TOKEN")
    if not tok and os.getenv("BRIDGE_SECRET"):
        log.warning("[DEPRECATION WARNING] BRIDGE_SECRET is deprecated; please use WA_BRIDGE_TOKEN instead.")
        tok = os.getenv("BRIDGE_SECRET")
    if not tok and TOKEN:
        tok = TOKEN
    return tok or ""

def configured() -> bool:
    return bool(get_bridge_url())


def _headers() -> dict:
    # X-Tenant-Id tells the bridge manager which business's WhatsApp worker to
    # use; it is always present. The token is the bridge's shared secret.
    tok = get_bridge_token()
    h = {"X-Tenant-Id": db.current_tenant()}
    if tok:
        h["X-Bridge-Token"] = tok
    return h


async def status() -> dict:
    """Link state: starting | qr | connected | disconnected | auth_failure."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=2.0)) as client:
            r = await client.get(f"{get_bridge_url()}/status", headers=_headers())
            r.raise_for_status()
            return r.json()
    except Exception as e:
        # A bridge that isn't running is a normal state, not an error worth
        # failing the dashboard over.
        return {"status": "offline", "error": str(e), "qr": None, "me": None}


async def send_text(to: str, body: str) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{get_bridge_url()}/send/text", headers=_headers(), json={"to": to, "text": body}
        )
        r.raise_for_status()
        return r.json()


async def send_voice(to: str, audio: bytes, mime: str = "audio/mpeg") -> dict:
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"{get_bridge_url()}/send/audio",
            headers=_headers(),
            json={
                "to": to,
                "audio_base64": base64.b64encode(audio).decode(),
                "mime": mime,
            },
        )
        r.raise_for_status()
        return r.json()


async def sync(chats: int = 20, messages: int = 10) -> list[dict]:
    """A bounded snapshot of the most recently active WhatsApp chats."""
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(
            f"{get_bridge_url()}/sync", headers=_headers(), json={"chats": chats, "messages": messages}
        )
        r.raise_for_status()
        return r.json().get("threads", [])


async def start_sync() -> dict:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(f"{get_bridge_url()}/sync", headers=_headers(), json={"full": True})
        r.raise_for_status()
        return r.json()


async def sync_chat(phone: str, limit: int = 40) -> list[dict]:
    """Pull up to `limit` (<= 40) messages for a single direct WhatsApp contact."""
    clean_phone = (phone or "").strip()
    if not clean_phone or "@" in clean_phone:
        raise ValueError("Direct individual phone number is required")
    clamped = max(1, min(int(limit), 40))
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"{get_bridge_url()}/sync-chat",
            headers=_headers(),
            json={"phone": clean_phone, "limit": clamped},
        )
        r.raise_for_status()
        return r.json().get("threads", [])


async def logout() -> bool:
    """Unlink the number and delete its session. True if the phone confirmed the unlink."""
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(f"{get_bridge_url()}/logout", params={"wipe": "true"}, headers=_headers())
        r.raise_for_status()
        return r.json().get("unlinked") is True


async def start_link() -> dict:
    """Ask the bridge manager to spawn this tenant's WhatsApp worker (QR flow).
    The worker's QR/pairing code then shows up on the next status() poll."""
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(f"{get_bridge_url()}/start", headers=_headers())
        r.raise_for_status()
        return r.json()


async def request_pairing_code(phone: str) -> dict:
    """Ask the bridge for an 8-char code to link WhatsApp by phone number
    (the alternative to scanning the QR). Returns {pairingCode} or {pending}."""
    clean = "".join(ch for ch in (phone or "") if ch.isdigit())
    if not (8 <= len(clean) <= 15):
        raise ValueError("Country code ke saath sahi number chahiye")
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{get_bridge_url()}/pair", headers=_headers(), json={"phone": clean}
        )
        r.raise_for_status()
        return r.json()


def parse(payload: dict) -> dict:
    """One message from the bridge, in the shape whatsapp.handle() expects.

    The bridge sends audio inline as base64 — unlike Meta, which gives a media
    id that needs a second fetch — so there is no download step on this path.
    """
    audio_b64 = payload.get("audio_base64")
    return {
        "id": payload.get("id"),
        "at": payload.get("at"),
        "from": payload.get("from", ""),
        "name": payload.get("name"),
        "type": payload.get("type", "text"),
        "text": payload.get("text", ""),
        "audio": base64.b64decode(audio_b64) if audio_b64 else None,
    }
