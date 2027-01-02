"""Real phone calls through Plivo.

A shop forwards its own number to the number bought for it. Plivo asks us what to
do with each call (answer_xml), then sends the caller's voice over a WebSocket and
plays back what we send. live_call holds the conversation, same as in the browser. Without Sarvam's
live speech-to-text the older way below does: whole turns, with webcall.
"""

import asyncio
import audioop
import base64
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import subprocess
import time
import wave
from collections import deque
from contextlib import aclosing
from xml.sax.saxutils import escape

import httpx

from app.speech import recording
from app.speech import voice
from app.calls import webcall
from app.security import webcall_gate

log = logging.getLogger("voiceflow.phone")

RATE = 8000  # telephone sound: 8000 mu-law bytes a second
FRAME = 160  # 20 ms
PRE_ROLL = 20  # frames kept from before speech is noticed, so the first word is whole
START_FRAMES = 6  # 120 ms of sound is somebody speaking
BARGE_FRAMES = 15  # 300 ms while the agent talks: its own echo comes back on the line
QUIET_FRAMES = 30  # 600 ms of quiet ends a turn
MIN_LOUDNESS = 200
MAX_TURN_BYTES = 15 * RATE
TICKET_SECONDS = 60
RING_SECONDS = 40  # how long a phone we call may ring

HANG_UP = '<Response><Hangup reason="rejected"/></Response>'

# shortcut: held in this one process, move to a shared store with a second server
_tickets: dict[str, dict] = {}


def configured() -> bool:
    return bool(os.getenv("PLIVO_AUTH_TOKEN"))


def can_ring() -> bool:
    """Answering needs only the token; making calls also needs to know whose account pays."""
    return configured() and bool(os.getenv("PLIVO_AUTH_ID"))


async def ring(number: str, to: str, base: str) -> tuple[int, str]:
    """Rings `to` from the shop's number. 201: Plivo tells the rest to the two addresses."""
    account = os.environ["PLIVO_AUTH_ID"]
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.post(
            f"https://api.plivo.com/v1/Account/{account}/Call/", auth=(account, os.environ["PLIVO_AUTH_TOKEN"]),
            json={"from": number, "to": to, "ring_timeout": RING_SECONDS,
                  "time_limit": webcall_gate.MAX_WEBCALL_DURATION_SECONDS + 30,
                  "answer_url": f"{base}/api/phone/outgoing", "hangup_url": f"{base}/api/phone/over"})
    return r.status_code, r.text


async def hang_up(call_id: str) -> None:
    """Plivo's pages disagree on whether a call ends when our end of the sound does, so it is told to end it."""
    account = os.getenv("PLIVO_AUTH_ID")
    if not account or not re.fullmatch(r"[0-9A-Fa-f-]{36}", call_id):  # without an id it would end every call we have
        return
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.delete(f"https://api.plivo.com/v1/Account/{account}/Call/{call_id}/",
                                  auth=(account, os.environ["PLIVO_AUTH_TOKEN"]))
        if r.status_code not in (204, 404):  # 404: they put the phone down first
            log.warning("Plivo did not end a call: %s", r.status_code)
    except httpx.HTTPError as e:
        log.warning("Plivo did not end a call: %s", type(e).__name__)


def signed_by_plivo(url: str, params: dict[str, str], nonce: str, signatures: str) -> bool:
    """Plivo's V3 signature: only it and we know the token, so nobody else can start a call here."""
    token = os.getenv("PLIVO_AUTH_TOKEN", "")
    if not token or not nonce:
        return False
    text = f"{url}?{''.join(k + params[k] for k in sorted(params))}.{nonce}"
    mine = base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha256).digest())
    return any(hmac.compare_digest(mine, s.strip().encode()) for s in signatures.split(","))


def issue_ticket(tenant: str, agent_id: int, caller: str, ringing: dict | None = None) -> str:
    """`ringing`: the campaign call this is, when we rang them."""
    now = time.monotonic()
    for old in [t for t, call in _tickets.items() if call["expires"] < now]:
        del _tickets[old]
    ticket = secrets.token_urlsafe(32)
    _tickets[ticket] = {"tenant": tenant, "agent_id": agent_id, "caller": caller, "ringing": ringing,
                        "expires": now + TICKET_SECONDS}
    return ticket


def take_ticket(ticket: str) -> dict | None:
    """Works once. The audio socket carries no login, this is what ties it to a verified call."""
    call = _tickets.pop(ticket, None)
    return call if call and call["expires"] >= time.monotonic() else None


def answer_xml(stream_url: str) -> str:
    return ('<Response><Stream bidirectional="true" keepCallAlive="true" '
            f'contentType="audio/x-mulaw;rate={RATE}">{escape(stream_url)}</Stream></Response>')


def to_phone_sound(audio: bytes, rate: int = RATE) -> bytes:
    done = subprocess.run(
        [recording.ffmpeg_exe(), "-v", "error", "-i", "pipe:0", "-ar", str(rate), "-ac", "1", "-f", "mulaw", "pipe:1"],
        input=audio, capture_output=True, check=True, timeout=20)
    return done.stdout


def to_wav(ulaw: bytes, rate: int = RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(audioop.ulaw2lin(ulaw, 2))
    return out.getvalue()


class Listener:
    """Cuts the caller's sound into turns.

    shortcut: judged by loudness against the line's own noise, so a loud TV counts as
    speech. Move to a trained voice detector if shops report false turns.
    """

    def __init__(self) -> None:
        self.recent: deque[int] = deque(maxlen=150)  # loudness of the last 3 s
        self.before: deque[bytes] = deque(maxlen=PRE_ROLL)
        self.turn = bytearray()
        self.loud = self.quiet = 0

    def feed(self, frame: bytes, agent_talking: bool) -> bytes | None:
        """The finished turn once the caller goes quiet, else None. `turn` is filled while they speak."""
        loudness = audioop.rms(audioop.ulaw2lin(frame, 2), 2)
        self.recent.append(loudness)
        noise = sorted(self.recent)[len(self.recent) // 10]
        is_loud = loudness > max(MIN_LOUDNESS, 2.5 * noise) * (2 if agent_talking else 1)
        if not self.turn:
            self.before.append(frame)
            self.loud = self.loud + 1 if is_loud else max(0, self.loud - 1)
            if self.loud >= (BARGE_FRAMES if agent_talking else START_FRAMES):
                self.turn += b"".join(self.before)
                self.before.clear()
                self.loud = self.quiet = 0
            return None
        self.turn += frame
        self.quiet = 0 if is_loud else self.quiet + 1
        if self.quiet < QUIET_FRAMES and len(self.turn) < MAX_TURN_BYTES:
            return None
        done, self.turn = bytes(self.turn), bytearray()
        return done


class PlivoSocket:
    """Plivo's messages, in the shape of a browser's socket."""

    def __init__(self, ws, stream_id: str, call_id: str = "") -> None:
        self.ws, self.stream_id, self.call_id = ws, stream_id, call_id

    async def receive(self) -> dict:
        while True:
            message = json.loads(await self.ws.receive_text())
            if message.get("event") == "media":
                return {"type": "websocket.receive", "bytes": base64.b64decode(message["media"]["payload"])}
            if message.get("event") == "stop":
                return {"type": "websocket.disconnect"}

    async def send_bytes(self, sound: bytes) -> None:
        await self.ws.send_json({"event": "playAudio", "media": {
            "contentType": "audio/x-mulaw", "sampleRate": RATE, "payload": base64.b64encode(sound).decode()}})

    async def send_json(self, data: dict) -> None:
        if data["type"] == "hush":  # a phone has no screen for the rest
            await self.ws.send_json({"event": "clearAudio", "streamId": self.stream_id})

    async def close(self, code: int = 1000) -> None:
        """main closes the socket itself as soon as the talk is over."""
        await hang_up(self.call_id)


class PhoneLine:
    """Stands in for the browser's socket in webcall, and voices its sentences on the phone."""

    def __init__(self, ws: PlivoSocket, session: webcall.Session) -> None:
        self.ws, self.session = ws, session
        self.playing_until = 0.0
        self.busy = False  # an answer is being prepared
        self.cut_off = False  # the caller spoke over it, so the rest is not played
        self.hung_up = False
        self.last = ""
        self.nod = b""  # a short "ji", so the caller knows they were heard while the answer is made
        self.asked_at = 0.0

    def talking(self) -> bool:
        return time.monotonic() < self.playing_until

    async def send_json(self, data: dict) -> None:
        self.last = data["type"]  # a phone has no screen to show it on
        if self.last == "caller" and data["text"] != "...":  # understood
            await self._play(self.nod)

    async def say(self, text: str) -> None:
        if not await self._play(b""):  # nobody is listening any more, so do not pay for the speech
            return
        said, language = b"", self.session.voice_language
        async with aclosing(voice.phone_stream(text, language)) as pieces:
            async for piece in pieces:
                if not await self._play(piece):
                    break
                said += piece
        if not said and not self.cut_off and (audio := await voice.synthesize(text, language, channel="call")):
            sound = await asyncio.to_thread(to_phone_sound, audio)
            if await self._play(sound):
                said = sound
        if said:
            self.session.recorder.add("agent", to_wav(said), "wav")

    async def _play(self, sound: bytes) -> bool:
        if self.cut_off or self.hung_up:
            self.session._interrupted_turn = True  # stops webcall from voicing the remaining sentences
            return False
        if not sound:
            return True
        now = time.monotonic()
        if self.asked_at:
            log.info("%s: first sound %.1f s after the caller's turn", self.session.id, now - self.asked_at)
            self.asked_at = 0.0
        self.playing_until = max(now, self.playing_until) + len(sound) / RATE
        await self.ws.send_bytes(sound)
        return True

    async def learn_to_nod(self) -> None:
        text = "Okay." if self.session.voice_language == "English" else "जी।"
        self.nod = b"".join([piece async for piece in voice.phone_stream(text, self.session.voice_language)])

    async def hush(self) -> None:
        self.cut_off = True
        self.playing_until = 0.0
        await self.ws.send_json({"type": "hush"})


async def _answer(line: PhoneLine, listener: Listener, turns: asyncio.Queue) -> None:
    session = line.session
    await webcall.speak(line, session, session.greeting)
    while not (line.hung_up and turns.empty()):
        line.busy = False
        sound = await turns.get()
        while listener.turn or not turns.empty():  # still speaking: answer the whole of it
            sound += await turns.get()
        was_cut_off, line.cut_off, line.busy = line.cut_off, False, True
        line.asked_at = time.monotonic()
        if was_cut_off:
            session.interrupted()
        try:
            await webcall.handle_turn(line, session, to_wav(sound))
        except Exception as e:  # noqa: BLE001 - one bad turn must not leave the caller in silence
            log.warning("turn failed on %s: %s", session.id, webcall.mask_error(e))
            line.last = "error"
        # The browser shows these two on screen. On the phone they would be dead air.
        if line.last == "error":
            await webcall.speak(line, session, webcall.get_fallback_text(session.language))
        elif line.last == "idle" and was_cut_off:
            await webcall.speak(line, session, "Yes, go on." if session.language == "English" else "Ji, boliye.")


async def talk(ws, session: webcall.Session) -> None:
    """The call, from the greeting until either side ends it."""
    idle = webcall_gate.WEBCALL_IDLE_TIMEOUT_SECONDS
    message = {}
    while message.get("event") != "start":
        message = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
    ws = PlivoSocket(ws, message["start"]["streamId"], message["start"].get("callId", ""))
    from app.calls import live_call  # it needs this module's sound helpers

    if live_call.available():
        return await live_call.talk(ws, session, on_phone=True)
    line = PhoneLine(ws, session)
    listener, turns, rest = Listener(), asyncio.Queue(), b""
    answering = asyncio.create_task(_answer(line, listener, turns))
    nodding = asyncio.create_task(line.learn_to_nod())
    started = last_heard = time.monotonic()
    try:
        while not answering.done():
            message = await asyncio.wait_for(ws.receive(), idle)
            now = time.monotonic()
            if message["type"] == "websocket.disconnect":
                return
            if now - started > webcall_gate.MAX_WEBCALL_DURATION_SECONDS:
                return await ws.close()
            rest += message["bytes"]
            while len(rest) >= FRAME:
                frame, rest = rest[:FRAME], rest[FRAME:]
                finished = listener.feed(frame, line.talking())
                if finished:
                    turns.put_nowait(finished)
                elif listener.turn and (line.talking() or line.busy) and not line.cut_off:
                    await line.hush()
            if listener.turn or line.busy:
                last_heard = now
            # shortcut: a silence without a goodbye still lasts a minute here, live_call ends it sooner
            if now - max(last_heard, line.playing_until) > (webcall.AFTER_GOODBYE if session.over else idle):
                return await ws.close()
        answering.result()  # it only stops by failing: say why in the log
    except asyncio.TimeoutError:
        log.info("no sound on %s, hanging up", session.id)
    finally:
        line.hung_up = True
        if listener.turn:
            turns.put_nowait(bytes(listener.turn))
            listener.turn.clear()
        if line.busy or not turns.empty():  # "book kar do" and hangs up: it must still get booked
            await asyncio.wait({answering}, timeout=20)
        answering.cancel()
        nodding.cancel()
