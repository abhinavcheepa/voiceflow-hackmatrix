"""WhatsApp automation on the Meta Cloud API.

Flow for one incoming message:

    text  in ──► Groq reply ─────────────────────────► text out
    voice in ──► Whisper ──► Groq reply ──► ElevenJs ─► voice note out

A voice note gets a voice note back, in the owner's cloned voice. A text gets
text back, written in the owner's style. Both are logged to the dashboard.
"""

import asyncio
import logging
import os
import random
import time
from datetime import datetime, timedelta, timezone

import httpx

from app.ai import brain
from app.core import db
from app.core import load
from app.core import events
from app.speech import voice
from app.chat import whatsapp_web

log = logging.getLogger("voiceflow.whatsapp")

GRAPH_VERSION = os.getenv("WHATSAPP_API_VERSION", "v21.0")
BASE_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"
TOKEN = os.getenv("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")

# "meta" = official Cloud API (needs business KYC).
# "web"  = the local wa-bridge driving WhatsApp Web (no KYC, against WhatsApp's
#          terms, ban risk — use a dedicated number).

class WhatsAppRateLimiter:
    def __init__(self):
        self._last_reply_by_number: dict[str, float] = {}
        self._global_send_times: list[float] = []
        self._daily_sends: dict[str, int] = {}

    def reset(self):
        self._last_reply_by_number.clear()
        self._global_send_times.clear()
        self._daily_sends.clear()

    def check(self, phone: str) -> str | None:
        now = time.time()
        norm = db.normalize_phone(phone)
        cooldown_sec = float(os.getenv("REPLY_COOLDOWN_SECONDS", "10"))
        if cooldown_sec > 0 and norm in self._last_reply_by_number:
            elapsed = now - self._last_reply_by_number[norm]
            if elapsed < cooldown_sec:
                return f"per-number cooldown active ({elapsed:.1f}s < {cooldown_sec}s)"

        max_per_min = int(os.getenv("MAX_GLOBAL_SENDS_PER_MINUTE", "10"))
        if max_per_min > 0:
            one_min_ago = now - 60.0
            self._global_send_times = [t for t in self._global_send_times if t > one_min_ago]
            if len(self._global_send_times) >= max_per_min:
                return f"global sends/min cap reached ({len(self._global_send_times)} >= {max_per_min})"

        max_daily = int(os.getenv("MAX_DAILY_AUTO_REPLIES", "100"))
        if max_daily > 0:
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            today_count = self._daily_sends.get(today_str, 0)
            if today_count >= max_daily:
                return f"daily auto-reply cap reached ({today_count} >= {max_daily})"

        return None

    def record_send(self, phone: str):
        now = time.time()
        norm = db.normalize_phone(phone)
        self._last_reply_by_number[norm] = now
        self._global_send_times.append(now)
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._daily_sends[today_str] = self._daily_sends.get(today_str, 0) + 1


rate_limiter = WhatsAppRateLimiter()

PROVIDER = (os.getenv("WHATSAPP_PROVIDER") or "meta").lower()


def configured() -> bool:
    if PROVIDER == "web":
        return whatsapp_web.configured()
    return bool(TOKEN and PHONE_NUMBER_ID)


def _headers() -> dict:
    if not configured():
        raise RuntimeError(
            "WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID are not set — add them to backend/.env"
        )
    return {"Authorization": f"Bearer {TOKEN}"}


def verify(mode: str, token: str, challenge: str) -> str:
    """Meta's one-time webhook handshake. Must echo the challenge verbatim."""
    import hmac
    if mode == "subscribe" and token and VERIFY_TOKEN and hmac.compare_digest(token.encode(), VERIFY_TOKEN.encode()):
        return challenge
    raise PermissionError("verify token mismatch")


def verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    """Validate Meta's X-Hub-Signature-256 header.

    FAIL CLOSED in production: if WHATSAPP_APP_SECRET is unset, reject incoming
    webhooks. ALLOW_UNSIGNED_WEBHOOKS=true is strictly ignored when ENV=production.
    """
    is_prod = os.getenv("ENV", "").lower() in ("production", "prod")
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    if not app_secret:
        if not is_prod and os.getenv("ALLOW_UNSIGNED_WEBHOOKS", "").lower() in ("true", "1", "yes"):
            return True
        log.warning(
            "Rejecting WhatsApp webhook: WHATSAPP_APP_SECRET is not configured (fail closed). "
            "Set ALLOW_UNSIGNED_WEBHOOKS=true only for local development (ignored in production)."
        )
        return False
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    import hashlib
    import hmac
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header[7:].encode(), expected.encode())


# --- outbound -----------------------------------------------------------

def receipt_id(receipt: dict | None) -> str | None:
    if not isinstance(receipt, dict):
        return None
    messages = receipt.get("messages") or []
    return receipt.get("id") or (messages[0].get("id") if messages else None)


async def send_text(to: str, body: str) -> dict:
    """Send a text reply through whichever provider is active."""
    if PROVIDER == "web":
        return await whatsapp_web.send_text(to, body)
    return await _meta_send_text(to, body)


async def send_voice(to: str, audio: bytes) -> dict:
    if PROVIDER == "web":
        return await whatsapp_web.send_voice(to, audio, voice.OUTPUT_MIME)
    return await _meta_send_voice(to, audio)


async def _meta_send_text(to: str, body: str) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{BASE_URL}/{PHONE_NUMBER_ID}/messages",
            headers={**_headers(), "Content-Type": "application/json"},
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                "text": {"body": body},
            },
        )
        r.raise_for_status()
        return r.json()


async def _meta_send_voice(to: str, audio: bytes) -> dict:
    """Upload the synthesised audio, then send it as a message."""
    async with httpx.AsyncClient(timeout=60) as client:
        up = await client.post(
            f"{BASE_URL}/{PHONE_NUMBER_ID}/media",
            headers=_headers(),
            data={"messaging_product": "whatsapp", "type": voice.OUTPUT_MIME},
            files={"file": (f"reply.{voice.OUTPUT_EXT}", audio, voice.OUTPUT_MIME)},
        )
        up.raise_for_status()
        media_id = up.json()["id"]

        r = await client.post(
            f"{BASE_URL}/{PHONE_NUMBER_ID}/messages",
            headers={**_headers(), "Content-Type": "application/json"},
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "audio",
                "audio": {"id": media_id},
            },
        )
        r.raise_for_status()
        return r.json()


async def download_media(media_id: str) -> bytes:
    """Two hops: media id -> signed URL -> bytes. The URL needs the token too."""
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        meta = await client.get(f"{BASE_URL}/{media_id}", headers=_headers())
        meta.raise_for_status()
        blob = await client.get(meta.json()["url"], headers=_headers())
        blob.raise_for_status()
        return blob.content


# --- inbound ------------------------------------------------------------

def parse(payload: dict) -> list[dict]:
    """Flatten Meta's nested webhook envelope into a list of messages.

    Delivery/read receipts arrive on the same webhook under `statuses` — those
    carry no `messages` key and fall out here, which is what we want.
    """
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c["wa_id"]: c.get("profile", {}).get("name") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                m_type = m.get("type")
                media_id = (m.get("audio") or m.get("voice") or m.get("image") or {}).get("id")
                image_info = m.get("image")
                caption = (image_info or {}).get("caption", "") if isinstance(image_info, dict) else ""
                out.append({
                    "id": m.get("id"),
                    "at": _sent_at(m.get("timestamp")),
                    "from": m.get("from", ""),
                    "name": names.get(m.get("from", "")),
                    "type": m_type,
                    "text": m.get("text", {}).get("body", "") or caption,
                    "media_id": media_id,
                    "image": image_info,
                })
    return out


def _sent_at(seconds) -> str | None:
    """Meta writes the time as text, in seconds since 1970."""
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _too_old(at: str | None) -> bool:
    """A message sent again a day later (or by somebody who recorded it) is kept, but gets no answer."""
    return bool(at) and datetime.now(timezone.utc) - db._parse(at).astimezone(timezone.utc) > timedelta(hours=24)


async def handle(message: dict) -> None:
    """Process one inbound message end to end. Runs as a background task.

    Anything that fails is logged as a message on the thread rather than
    raised, so the owner sees the gap in the dashboard instead of silence.
    """
    sender = message["from"]
    name = message.get("name")
    is_voice = message["type"] in ("audio", "voice")
    is_image = message["type"] == "image"
    wa_id = message.get("id")
    if wa_id and db.has_live_message(wa_id):  # before a voice note or picture costs money a second time
        log.info("[whatsapp:trace] duplicate message %s from %s ignored", wa_id, db.mask_phone(sender))
        return

    try:
        if is_voice:
            # The web bridge hands us the bytes directly; Meta gives a media id
            # that needs fetching first.
            audio = message.get("audio")
            if audio is None:
                if not message.get("media_id"):
                    return
                audio = await download_media(message["media_id"])
            last_lang = None
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT language FROM conversations WHERE phone = ?",
                    (db.normalize_phone(sender),),
                ).fetchone()
                if row and row[0]:
                    last_lang = row[0]
            try:
                incoming = await brain.transcribe(audio, fallback_language=last_lang or os.getenv("VOICE_LANGUAGE", "hi"))
            except Exception as err:
                log.warning("Voice note transcription unavailable: %s", describe(err))
                incoming = ""
            if not incoming or not incoming.strip():
                status = None if db.may_auto_reply(phone=sender).allowed else "skipped_not_allowed"
                db.add_message(sender, "them", "voice", "Voice note", name=name, at=message.get("at"),
                               wa_id=wa_id, reply_status=status)
                events.broadcast("message_update", {"phone": sender, "direction": "them"})
                return
        elif is_image:
            from app.ai import vision
            wa_agent_id = db.get_setting("whatsapp_agent_id")
            default_agent = (
                (db.get_agent(int(wa_agent_id)) if wa_agent_id else None)
                or (db.get_default_agent() if hasattr(db, "get_default_agent") else None)
                or db.get_agent()
            )
            if not vision.is_vision_enabled(default_agent):
                log.info("[whatsapp:trace] image received from %s but vision is not enabled", sender)
                incoming = "[Customer sent an image. Image processing is disabled for this agent.]"
            else:
                img_bytes = message.get("image_bytes")
                if img_bytes is None and message.get("media_id"):
                    img_bytes = await download_media(message["media_id"])
                if img_bytes:
                    caption = message.get("text", "")
                    description = await vision.describe_image(img_bytes, caption=caption, agent=default_agent)
                    incoming = f"[Customer sent an image]: {description}"
                    if caption:
                        incoming += f" (Caption: {caption})"
                else:
                    incoming = "[Customer sent an image that could not be downloaded]"
        else:
            incoming = message.get("text", "")

        if not incoming.strip():
            log.info("[whatsapp:trace] dropped empty incoming message from %s", sender)
            return

        language = brain.detect_language(incoming)

        # Check for groups, broadcasts, status updates - never auto-replied
        is_group_or_broadcast = (
            message.get("is_group", False)
            or message.get("is_broadcast", False)
            or "@g.us" in sender
            or "-g.us" in sender
            or "@broadcast" in sender
            or "@newsletter" in sender
            or message.get("type") in ("status", "broadcast")
            or sender == "status@broadcast"
        )
        if is_group_or_broadcast:
            db.log_decision(sender, "inbound_group_broadcast", "denied", "group, broadcast, or status message")
            log.info("[whatsapp:trace] handle() decision: ignored group/broadcast/status update from %s", db.mask_phone(sender))
            return

        # Central Gate evaluation (DEFAULT DENY)
        dec = db.may_auto_reply(phone=sender, is_group=is_group_or_broadcast)
        if dec.allowed and _too_old(message.get("at")):
            dec = db.AutoReplyDecision(False, "message is more than a day old")

        # Check for opt-out / STOP keywords (ISSUE-15)
        from app.chat import opt_out
        if opt_out.is_opt_out_keyword(incoming):
            log.info("[whatsapp:trace] handle() decision: opt-out request from %s: '%s'", db.mask_phone(sender), incoming)
            mid = db.add_message(sender, "them", "voice" if is_voice else "text", incoming, name=name, language=language,
                                 needs_reply=False, at=message.get("at"), wa_id=wa_id)
            if wa_id and mid is None:
                return
            events.broadcast("message_update", {"phone": sender, "direction": "them"})
            db.opt_out(sender, reason=f"keyword: {incoming[:50]}")
            if dec.allowed:
                receipt = await send_text(sender, opt_out.ACK_OPTOUT_TEXT)
                db.add_message(sender, "us", "text", opt_out.ACK_OPTOUT_TEXT, name=name, language=language, wa_id=receipt_id(receipt), origin="ai")
                db.log_decision(sender, "opt_out_ack", "allowed", "opt-out ACK sent to allowlisted sender")
                log.info("[whatsapp:trace] send result: opt-out confirmation sent to %s", db.mask_phone(sender))
            else:
                db.log_decision(sender, "opt_out_ack", "denied", f"opt-out ACK suppressed: {dec.reason}")
                log.info("[whatsapp:trace] opt-out confirmation suppressed for non-allowed sender %s (%s)", db.mask_phone(sender), dec.reason)
            return

        # Check for resubscribe / START keywords (ISSUE-15)
        if opt_out.is_resubscribe_keyword(incoming):
            log.info("[whatsapp:trace] handle() decision: resubscribe request from %s: '%s'", db.mask_phone(sender), incoming)
            mid = db.add_message(sender, "them", "voice" if is_voice else "text", incoming, name=name, language=language,
                                 needs_reply=False, at=message.get("at"), wa_id=wa_id)
            if wa_id and mid is None:
                return
            events.broadcast("message_update", {"phone": sender, "direction": "them"})
            db.opt_in(sender)
            resub_dec = db.may_auto_reply(phone=sender, is_group=is_group_or_broadcast)
            if resub_dec.allowed:
                receipt = await send_text(sender, opt_out.ACK_RESUBSCRIBE_TEXT)
                db.add_message(sender, "us", "text", opt_out.ACK_RESUBSCRIBE_TEXT, name=name, language=language, wa_id=receipt_id(receipt), origin="ai")
                db.log_decision(sender, "resubscribe_ack", "allowed", "resubscribe ACK sent to allowlisted sender")
                log.info("[whatsapp:trace] send result: resubscribe confirmation sent to %s", db.mask_phone(sender))
            else:
                db.log_decision(sender, "resubscribe_ack", "denied", f"resubscribe ACK suppressed: {resub_dec.reason}")
                log.info("[whatsapp:trace] resubscribe confirmation suppressed for non-allowed sender %s (%s)", db.mask_phone(sender), resub_dec.reason)
            return

        # The message is recorded whatever happens next.
        # If allowed: needs_reply=True so crashes can be recovered.
        # If not allowed: needs_reply=False, reply_status='skipped_not_allowed', NO LLM, NO send.
        msg_needs_reply = bool(dec.allowed)
        reply_status = None if dec.allowed else "skipped_not_allowed"
        message_id = db.add_message(
            sender, "them", "voice" if is_voice else "text", incoming,
            name=name, language=language, needs_reply=msg_needs_reply,
            wa_id=wa_id, reply_status=reply_status, at=message.get("at"),
        )
        db.log_decision(sender, "inbound", "allowed" if dec.allowed else "denied", dec.reason)
        log.info(
            "[whatsapp:trace] stored: message_id=%s from=%s type=%s needs_reply=%s",
            message_id, db.mask_phone(sender), "voice" if is_voice else "text", msg_needs_reply,
        )

        if wa_id and message_id is None:
            log.info("[whatsapp:trace] duplicate message %s from %s ignored", wa_id, db.mask_phone(sender))
            return

        events.broadcast("message_update", {"phone": sender, "direction": "them", "name": name})

        if not dec.allowed:
            log.warning("[whatsapp:trace] handle() decision: auto-reply blocked (%s) for %s — stored only", dec.reason, db.mask_phone(sender))
            return

        # Atomically claim pending reply to prevent duplicate sweep sends (ISSUE-13)
        if message_id and not db.claim_pending_reply(message_id):
            log.info("[whatsapp:trace] message_id=%s already claimed by another worker/sweep", message_id)
            return

        log.info("[whatsapp:trace] handle() decision: generating auto-reply for %s", db.mask_phone(sender))
        await reply_to(sender, name, incoming, is_voice, language, message_id)

    except Exception as e:  # noqa: BLE001 - never let a webhook crash the worker
        # Logged on the thread so the owner sees the gap, with status chip instead of raw error text
        log.warning("[whatsapp:trace] send result: auto-reply failed for %s: %s", db.mask_phone(sender), describe(e))
        db.add_message(sender, "us", "text", "[Reply failed to send]",
                       name=name, failed=True, reply_status="failed", origin="ai")


def describe(e: Exception) -> str:
    """Never produce an empty error string.

    httpx timeout exceptions stringify to "", which produced the useless
    "[auto-reply failed: ]" on the thread — an error that told nobody anything.
    """
    text = str(e).strip()
    return f"{type(e).__name__}: {text}" if text else type(e).__name__


async def _voice_reply_streamed(sender, name, incoming, language, agent, brief,
                                kb_context, tone_context, tools_ctx):
    """Stream the reply as voice: the first sentence goes out as a voice note
    immediately, the remaining sentences follow as one more note — the customer
    hears a reply sooner instead of waiting for the whole answer to synthesize.
    Returns the full text when at least one note was sent, else None (caller uses
    the full path). Raises only when nothing was sent yet, so falling back is
    always safe and never double-sends."""
    agent_vid = (agent.get("voice_id") or agent.get("voiceId") or "").strip()
    effective_vid = agent_vid or voice.voice_id()
    # Omni / voice-core keep their own routing in the full path; stream only the
    # plain text->audio providers (sarvam / edge / cartesia).
    if effective_vid.startswith(voice.OMNI_PREFIX):
        return None
    prompt = brain.system_prompt(name, agent, brief["goal"], tone_context=tone_context)
    full: list[str] = []
    pending: list[str] = []
    first_sent = False
    last_receipt = None

    async def _send(text: str):
        nonlocal last_receipt
        text = text.strip()
        if not text:
            return
        audio = await voice.synthesize(text, language, channel="whatsapp")
        last_receipt = await send_voice(sender, audio)

    try:
        async for sentence in brain.reply_stream(
            sender, incoming, customer=name, kb_context=kb_context,
            prompt=prompt, tools_ctx=tools_ctx, agent_id=agent.get("id"),
        ):
            s = (sentence or "").strip()
            if not s:
                continue
            full.append(s)
            if not first_sent:
                await _send(s)
                first_sent = True
            else:
                pending.append(s)
        if pending:
            await _send(" ".join(pending))
    except Exception as e:  # noqa: BLE001
        if not first_sent:
            raise  # nothing sent — safe for the caller to fall back
        log.warning("[whatsapp] voice stream error after first note (%s); keeping partial", e)

    if not first_sent:
        return None
    answer = " ".join(full).strip()
    db.add_message(sender, "us", "voice", answer, seconds=_estimate_seconds(answer),
                   name=name, language=language, reply_status="sent",
                   wa_id=receipt_id(last_receipt), origin="ai")
    return answer


async def reply_to(sender: str, name: str | None, incoming: str, is_voice: bool,
                   language: str, message_id: int | None = None) -> None:
    """Generate, send and record one reply.

    Separate from handle() so the startup catch-up can reuse it without storing
    the customer's message a second time.
    """
    # SEND-TIME GATE (DEFAULT DENY): fail-closed re-check
    dec = db.may_auto_reply(phone=sender)
    if not dec.allowed:
        db.log_decision(sender, "send_time_reply_to", "denied", dec.reason)
        if message_id:
            db.mark_message_skipped_not_allowed(message_id)
        log.warning("[whatsapp:trace] reply_to aborted at send-time: %s for %s", dec.reason, db.mask_phone(sender))
        return
    db.log_decision(sender, "send_time_reply_to", "allowed", "allowlisted recipient confirmed at send-time")
    shop = db.current_tenant()
    if not db.has_credits(shop):  # the message stays in the inbox for the shop to answer itself
        log.warning("[whatsapp:trace] no credits left, not answering %s", db.mask_phone(sender))
        if message_id:
            db.clear_needs_reply(message_id)
        return

    # Rate limits: per-number cooldown, global sends/min, daily send cap
    rate_err = rate_limiter.check(sender)
    if rate_err:
        log.warning("rate limit throttled reply to %s: %s", db.mask_phone(sender), rate_err)
        if message_id:
            db.requeue_reply(message_id)  # the sweep answers it once the limit clears
            return
        db.add_message(sender, "us", "text", f"[auto-reply rate-limited: {rate_err}]", name=name, failed=True, reply_status="failed", origin="ai")
        return

    # Typing delay (default minimal 0.0-1.0s to avoid latency spikes; env-configurable)
    delay_min = float(os.getenv("TYPING_DELAY_MIN", "0.0"))
    delay_max = float(os.getenv("TYPING_DELAY_MAX", "0.0"))
    if delay_max > 0 and delay_max >= delay_min:
        delay = random.uniform(delay_min, delay_max)
        if delay > 0:
            await asyncio.sleep(delay)
    # WhatsApp gives us the sender's profile name; pass it through so the
    # agent can greet them properly instead of guessing.
    # WhatsApp replies draw on the default agent's knowledge base, if any, and
    # can record a booking or escalation tied to this sender.
    # A thread the owner handed to a specific agent (via the assistant) is
    # answered by that agent, with the goal the owner gave it.
    brief = db.conversation_brief(sender)
    wa_agent_id = db.get_setting("whatsapp_agent_id")
    agent = (
        (db.get_agent(brief["agent_id"]) if brief["agent_id"] else None)
        or (db.get_agent(int(wa_agent_id)) if wa_agent_id else None)
        or db.get_agent()
        or {}
    )
    from app.ai import rag
    rag_res = rag.answer_query(agent.get("id"), incoming, channel="whatsapp", language=agent.get("language", "Hindi"))
    tier = rag_res.get("tier", "")
    kb_context = rag.rag_context_block(agent.get("id"), incoming, channel="whatsapp", language=agent.get("language", "Hindi"))
    tools_ctx = {"phone": sender, "name": name, "channel": "whatsapp", "agent_id": agent.get("id")}
    if tier in ("T2_GENERAL_FALLBACK", "T3_BUSINESS_REFUSAL", "T3_BUSINESS_REFUSAL_OFFLINE"):
        tools_ctx = None
    tone_context = ""
    try:
        from app.ai import tone_adapter
        conv_tenant = "default"
        norm_sender = db.normalize_phone(sender)
        if norm_sender:
            with db.connect() as conn:
                trow = conn.execute(
                    "SELECT COALESCE(tenant_id, 'default') AS tenant_id FROM conversations WHERE phone = ?",
                    (norm_sender,),
                ).fetchone()
                if trow and trow["tenant_id"]:
                    conv_tenant = trow["tenant_id"]
        tone_context = tone_adapter.style_prompt_block(sender, tenant_id=conv_tenant)
    except Exception:
        tone_context = ""
    # Streamed voice: first sentence reaches the customer as a voice note ASAP,
    # the rest follow — faster perceived reply. Off with VOICE_STREAM=0; any
    # pre-send error falls through to the full path below (no double-send).
    if is_voice and os.getenv("VOICE_STREAM", "1") != "0":
        try:
            streamed = await _voice_reply_streamed(
                sender, name, incoming, language, agent, brief, kb_context, tone_context, tools_ctx)
        except Exception as e:  # noqa: BLE001
            log.warning("[whatsapp] streamed voice reply failed pre-send (%s); full path", e)
            streamed = None
        if streamed is not None:
            events.broadcast("message_update", {"phone": sender, "direction": "us", "name": name})
            rate_limiter.record_send(sender)
            log.info("[whatsapp:trace] streamed voice reply sent to %s", db.mask_phone(sender))
            db.record_usage_event(shop, "reply", "WhatsApp ka jawab", db.CREDITS_PER_REPLY)
            if message_id:
                db.clear_needs_reply(message_id)
            return

    answer = await brain.reply(
        sender, incoming, customer=name, kb_context=kb_context,
        prompt=brain.system_prompt(name, agent, brief["goal"], tone_context=tone_context),
        tools_ctx=tools_ctx,
        agent_id=agent.get("id"),
    )

    if is_voice:
        try:
            agent_vid = (agent.get("voice_id") or agent.get("voiceId") or "").strip()
            effective_vid = agent_vid or voice.voice_id()
            if effective_vid.startswith(voice.OMNI_PREFIX):
                audio_out = await voice.synthesize(answer, language, as_voice=effective_vid, channel="whatsapp")
            else:
                # First try voice-core microservice if active
                from app.speech.voice_core_client import voice_core_client
                audio_out = None
                try:
                    vc_res = await voice_core_client.synthesize(answer, voice_id=agent_vid or "sarvam_default", language=language, audio_format="ogg_opus")
                    # If voice-core returns audio, fetch or read it
                    import httpx
                    async with httpx.AsyncClient(timeout=10) as http_c:
                        r_aud = await http_c.get(f"{voice_core_client.base_url}{vc_res['audio_url']}", headers=voice_core_client.headers)
                        if r_aud.status_code == 200:
                            audio_out = r_aud.content
                except Exception as vc_err:
                    log.info("voice-core synthesize unavailable (%s), falling back to voice module", vc_err)
                    audio_out = await voice.synthesize(answer, language, channel="whatsapp")

            receipt = await send_voice(sender, audio_out)
            # Store the words, not the bytes — the dashboard shows the text
            # under the voice-note bubble.
            db.add_message(sender, "us", "voice", answer,
                           seconds=_estimate_seconds(answer), name=name, language=language, reply_status="sent", wa_id=receipt_id(receipt), origin="ai")
        except Exception as e:  # noqa: BLE001 - if TTS fails offline, fall back to text so customer receives reply
            log.warning("TTS failed for %s (%s); falling back to text reply", db.mask_phone(sender), e)
            try:
                receipt = await send_text(sender, answer)
                db.add_message(sender, "us", "text", answer, name=name, language=language, reply_status="sent", wa_id=receipt_id(receipt), origin="ai")
            except Exception as send_err:
                log.warning("Send text failed for %s: %s", db.mask_phone(sender), send_err)
                db.add_message(sender, "us", "text", answer, name=name, language=language, failed=True, reply_status="failed", origin="ai")
                raise
    else:
        try:
            receipt = await send_text(sender, answer)
            db.add_message(sender, "us", "text", answer, name=name, language=language, reply_status="sent", wa_id=receipt_id(receipt), origin="ai")
        except Exception as send_err:
            log.warning("Send text failed for %s: %s", db.mask_phone(sender), send_err)
            db.add_message(sender, "us", "text", answer, name=name, language=language, failed=True, reply_status="failed", origin="ai")
            raise

    events.broadcast("message_update", {"phone": sender, "direction": "us", "name": name})
    rate_limiter.record_send(sender)
    log.info("[whatsapp:trace] send result: reply sent to %s (voice=%s)", db.mask_phone(sender), is_voice)
    db.record_usage_event(shop, "reply", "WhatsApp ka jawab", db.CREDITS_PER_REPLY)

    # Answered — nothing left to pick up on the next startup.
    if message_id:
        db.clear_needs_reply(message_id)


SWEEP_SECONDS = int(os.getenv("REPLY_SWEEP_SECONDS") or 120)


async def answer_pending() -> None:
    """Reply to anything accepted but never answered.

    Two ways a reply goes missing: the process dies between "message stored" and
    "reply sent" (a deploy, a crash), or the reply throws — a provider timeout,
    a rate limit. Both leave needs_reply set, and both are picked up here.
    """
    if not db.auto_reply_global() or db.get_setting("automation_enabled", "on") != "on":
        return

    pending = db.pending_replies()
    if not pending:
        return

    log.info("picking up %d unanswered message(s)", len(pending))
    for row in pending:
        try:
            phone = row["phone"]
            dec = db.may_auto_reply(phone=phone)
            if not dec.allowed:
                db.log_decision(phone, "sweep", "denied", dec.reason)
                db.mark_message_skipped_not_allowed(row["id"])
                log.info("[whatsapp:trace] sweep skipped non-allowed message id=%s from %s (%s)", row["id"], db.mask_phone(phone), dec.reason)
                continue

            # Atomically claim pending reply before generating & sending to prevent duplicate sweep sends (ISSUE-13)
            if not db.claim_pending_reply(row["id"]):
                log.info("[whatsapp:trace] sweep skipped already-claimed message id=%s from %s", row["id"], db.mask_phone(phone))
                continue

            await reply_to(
                row["phone"], row["name"], row["body"],
                row["kind"] == "voice", brain.detect_language(row["body"]), row["id"],
            )
        except Exception as e:  # noqa: BLE001 - one bad row must not stop the rest
            log.warning("catch-up failed for %s: %s", db.mask_phone(row.get("phone")), describe(e))
            # Left set on purpose — the next sweep tries again, and
            # pending_replies() ages rows out so this can't loop forever.

    try:
        purged = db.purge_old_non_allowed_messages()
        if purged:
            log.info("[whatsapp:trace] retention purge redacted %d expired non-allowed messages", purged)
    except Exception as e:
        log.warning("retention purge error: %s", e)


async def sweep_forever() -> None:
    """Retry unanswered messages on a timer, not only at startup.

    A provider timeout at 3am shouldn't wait for the next deploy to be retried.
    """
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        for tenant in ("default", *db.tenant_ids()):
            try:
                with db.business(tenant):
                    if await load.slow(db.pending_replies):  # in a thread: all shops together would hold up a live call
                        await answer_pending()
            except Exception as e:  # noqa: BLE001 - the sweep must never die
                log.warning("reply sweep failed: %s", describe(e))


def _estimate_seconds(text: str) -> int:
    """Voice-note length for the dashboard. ~2.5 words a second, floor of 1s."""
    return max(1, round(len(text.split()) / 2.5))
