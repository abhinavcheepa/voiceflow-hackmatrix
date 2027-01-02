"""A call that listens and thinks while the caller is still speaking.

The browser, or the phone line (phone_call.py), sends the microphone without a break. The words come back from speech-to-text as they
are said, and at every short pause an answer to them is begun. It is kept only if the caller was
really done, so the wait after their last word is mostly over before it starts. The conversation
itself is webcall's, same as everywhere else.
"""

import asyncio
import audioop
import base64
import json
import logging
import re
import ssl
import time
from collections import deque
from contextlib import aclosing
from difflib import get_close_matches
from functools import cache
from urllib.parse import urlencode

import websockets
from fastapi import WebSocketDisconnect

from app.ai import brain
from app.core import db
from app.speech import voice
from app.calls import webcall
from app.security import webcall_gate
from app.calls import phone_call
from app.calls.phone_call import MIN_LOUDNESS, to_phone_sound, to_wav

log = logging.getLogger("voiceflow.live")

RATE = 16000  # mu-law both ways: 16000 bytes a second, half of what plain sound needs. A phone line has 8000.
FRAME = RATE // 50  # 20 ms

# Counted in frames of 20 ms.
PRE_ROLL = 15  # kept from before speech is noticed, so the first word is whole
START = 6  # 120 ms of sound is somebody speaking
START_OVER_AGENT = 10
GUESS = 6  # 120 ms of quiet: begin an answer to what was said so far
EXACT = 10  # 200 ms: ask speech-to-text for its final words
DONE = 38  # 0.76 s ends the turn: the answer needs about that long anyway
DONE_HANGING = 70  # 1.4 s if the last word promises more ("kal subah aur...")
LATE_WORDS = 100  # 2 s more for the final words on a slow line: late is better than answering half a question
NO_WORDS = 60  # 1.2 s: it was a cough or a door

STUCK_SECONDS = 2  # no new word for this long in a room that never gets quiet also ends a turn
NOD_AFTER = 0.15
NOD_AFTER_ON_PHONE = 1.5  # only for a slow answer: a "ji" after every sentence annoyed the first real caller
TAKE_BACK_SECONDS = 1.2  # speaking up this soon means they had only paused
LANGUAGES = {"English": "en-IN", "Marathi": "mr-IN", "Tamil": "ta-IN", "Telugu": "te-IN"}  # else Hindi, which knows English too

_HANGING = set("और या कि के का की को से में पर तो लेकिन मगर अगर क्योंकि मतलब जैसे एक मेरा मेरी मेरे मुझे मैं हम वो अ उम "
               "aur ya ki ke ka ko se mein par to lekin magar agar kyunki matlab jaise ek mera meri mere mujhe main hum "
               "and or but if so because the a an my i to for with of is um uh".split())
_NODS = webcall.NODS
_GO_ON = set("बोलिए बोलिये बोलो बताइए बताइये बताओ boliye bolo bataiye batao".split())
_FILLERS = set("है हैं हूँ हूं जी प्लीज़ प्लीज hai hain hoon ji please".split())


@cache
def _tls() -> ssl.SSLContext:
    return ssl.create_default_context()  # reading the certificates takes 0.3 s on Windows, so only once


def _connect(url: str):
    return websockets.connect(url, ssl=_tls(), open_timeout=5,
                              additional_headers={"api-subscription-key": voice._sarvam_key()})


def available() -> bool:
    return brain.ALLOW_EXTERNAL_STT and bool(voice._sarvam_key()) and db.engine("stt") in ("", "sarvam-stt")


def _words(text: str) -> list[str]:
    return re.findall(r"[\w\u0900-\u0963\u0966-\u097F]+", text.lower())  # without the full stop "।"


def covers(guess: str, words: str) -> bool:
    """Is an answer to `guess` also the answer to `words`? The final text spells some words
    differently ("ग्यारह", "11:00"), but one new or lost word that matters needs a new answer."""
    had, now = _words(guess), _words(words)
    if not had:
        return False
    added = [w for w in now if w not in had and w not in _FILLERS and not get_close_matches(w, had, 1, 0.75)]
    lost = [w for w in had if w not in now and w not in _FILLERS and not get_close_matches(w, now, 1, 0.75)]
    if added and all(w.isdigit() for w in added):  # figures in place of one number word
        return len(lost) == 1 and len("".join(added)) <= 4
    return not added and not lost


def patience(words: str) -> int:
    """How many quiet frames end the turn, going by how the sentence stops."""
    said = _words(words)
    if said and said[-1] in _HANGING:
        return DONE_HANGING
    return DONE


def without_lead_in(sound: bytes, frame: int = FRAME) -> bytes:
    """Speech is made with up to 0.4 s of silence in front, which the caller would sit through."""
    for at in range(0, len(sound) - frame + 1, frame):
        if audioop.rms(audioop.ulaw2lin(sound[at:at + frame], 2), 2) > 250:
            return sound[max(0, at - 3 * frame):]
    return b""


def is_only_nodding(words: str) -> bool:
    return all(w in _NODS for w in _words(words))


def needs_no_answer(words: str, history: list[dict]) -> bool:
    """"Haan", "theek hai" after a statement: people say it and nobody answers. After a question it is an answer."""
    last = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "?")
    return is_only_nodding(words) and "?" not in last[-12:] and not last.endswith(webcall.INTERRUPTED)


def is_echo(words: str, agent_text: str) -> bool:
    """The agent's own voice, heard back through the caller's speaker."""
    said, own = _words(words), set(_words(agent_text))
    return len(said) >= 3 and sum(w in own for w in said) / len(said) >= 0.8


class Ears:
    """Speech-to-text that hands over words while they are being said."""

    def __init__(self, language: str, names: str, rate: int = RATE) -> None:
        query = {"language_code": language, "stream_type": "fast", "endpointing": "manual",
                 "encoding": "mulaw", "sample_rate": rate,
                 "keyterms": json.dumps([n.strip()[:64] for n in names.split(",") if n.strip()][:50], ensure_ascii=False)}
        self.url = f"wss://api.sarvam.ai/speech-to-text-realtime/ws?{urlencode(query)}"
        self.out: asyncio.Queue = asyncio.Queue()
        self.piece = 3 * rate // 50  # 60 ms
        self.sound = bytearray()
        self.heard: dict[int, str] = {}  # piece of speech -> its words
        self.first = self.begun = self.finished = 0
        self.changed_at = 0.0
        self.lost = False  # the line broke while they spoke

    def start(self) -> None:
        self.begun += 1
        self.changed_at = time.monotonic()
        self.out.put_nowait('{"event":"speech_start"}')

    def feed(self, sound: bytes) -> None:
        self.sound += sound
        if len(self.sound) >= self.piece:
            self._pass_on()

    def stop(self) -> None:
        self._pass_on()
        self.out.put_nowait('{"event":"speech_end"}')

    def _pass_on(self) -> None:
        if self.sound:
            self.out.put_nowait(bytes(self.sound))
            self.sound.clear()

    def words(self) -> str:
        pieces = [self.heard[n].strip() for n in sorted(self.heard) if self.heard[n].strip()]
        # Each piece comes with a full stop, also in the middle of a phone number ("987654. 3210").
        return " ".join([p.rstrip("।.,") for p in pieces[:-1]] + pieces[-1:])

    def settled(self) -> bool:
        return self.finished >= self.begun

    def forget(self) -> None:
        self.heard.clear()
        self.first, self.lost = self.begun, False

    async def run(self) -> None:
        base = 0
        while True:
            try:
                async with _connect(self.url) as ws:
                    reading = asyncio.create_task(self._read(ws, base))
                    try:
                        while not reading.done():
                            try:
                                await ws.send(await asyncio.wait_for(self.out.get(), 20))
                            except asyncio.TimeoutError:
                                await ws.send('{"event":"ping"}')
                        reading.result()
                    finally:
                        reading.cancel()
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException, RuntimeError) as e:
                log.warning("live listening stopped: %s", webcall.mask_error(e))
            # What was being said is gone: the caller's own recording of it is used instead.
            self.lost = self.lost or self.begun > self.first
            while not self.out.empty():
                self.out.get_nowait()
            base = self.finished = self.begun
            await asyncio.sleep(1)

    async def _read(self, ws, base: int) -> None:
        async for message in ws:
            m = json.loads(message)
            kind = m.get("event")
            if kind == "error" and m.get("is_fatal"):
                raise RuntimeError(m.get("message"))
            if kind not in ("transcript.partial", "transcript.final"):
                continue
            n = base + m["utterance_idx"]
            if n >= self.first and self.heard.get(n) != m["text"]:
                self.heard[n] = m["text"]
                self.changed_at = time.monotonic()
            if kind == "transcript.final":
                self.finished = max(self.finished, n + 1)


class Mouth:
    """Sarvam's live voice. The first sound comes in half a second, not after the whole sentence."""

    def __init__(self, speaker: str, language: str, rate: int = RATE) -> None:
        self.speaker, self.language, self.rate = speaker, language, rate
        self.free: list = []

    async def _connect(self):
        cloned = self.speaker.startswith("svc-")
        ws = await _connect("wss://api.sarvam.ai/" + (
            "voices/clone/ws?" if cloned else "text-to-speech/ws?model=bulbul:v3&") + "send_completion_event=true")
        await ws.send(json.dumps({"type": "config", "data": {
            "language_code": self.language, "target_language_code": self.language,
            "voice_id" if cloned else "speaker": self.speaker,
            "output_audio_codec": "mulaw", "speech_sample_rate": self.rate}}))
        return ws

    async def warm(self) -> None:
        try:
            self.free.append(await self._connect())
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            log.warning("live voice not ready: %s", webcall.mask_error(e))

    async def speak(self, text: str):
        key = ("sarvam-live", self.speaker, self.language, self.rate, text)
        if key in voice._PHRASE_CACHE:
            yield voice._PHRASE_CACHE[key]
            return
        ws = None
        while self.free and (ws is None or ws.state is not websockets.State.OPEN):  # idle ones are closed after a minute
            ws = self.free.pop()
        if ws is None or ws.state is not websockets.State.OPEN:
            ws = await self._connect()
        sound, whole = b"", False
        try:
            await ws.send(json.dumps({"type": "text", "data": {"text": text}}))
            await ws.send('{"type":"flush"}')
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if m["type"] == "audio":
                    piece = base64.b64decode(m["data"]["audio"])
                    if not sound:
                        piece = without_lead_in(piece, self.rate // 50)
                    if piece:
                        sound += piece
                        yield piece
                elif m["type"] == "error":
                    raise RuntimeError(m["data"].get("message"))
                else:
                    whole = True
                    break
        finally:
            if whole:
                self.free.append(ws)
            else:  # cut short: the rest of the sentence would come out of it next time
                spawn(ws.close())
                spawn(self.warm())
        if sound and len(text) <= 180:
            voice.remember_sound(key, sound)

    def close(self) -> None:
        while self.free:
            spawn(self.free.pop().close())


_background: set[asyncio.Task] = set()


def spawn(work) -> None:
    task = asyncio.create_task(work)
    _background.add(task)
    task.add_done_callback(_background.discard)


class Line:
    """Stands in for the browser's socket in webcall while one answer is made. Nothing is shown,
    played or booked until the caller has really finished."""

    def __init__(self, call: "LiveCall") -> None:
        self.call = call
        self.waiting: list | None = []
        self.may_speak = asyncio.Event()  # their words are certain, so the speech is worth paying for
        self.confirmed = asyncio.Event()
        self.acted = call.session.assistant  # something was done, so it cannot be taken back
        self.cut_off = False
        self.again = False  # the whole of a sentence whose first half was already shown
        self.said: list[str] = []
        self.sound_at = 0.0

    async def send_json(self, data: dict) -> None:
        await self._pass_on(data)

    async def ready(self) -> None:
        await self.confirmed.wait()
        self.acted = True

    async def say(self, text: str) -> None:
        await (self.confirmed if self.said else self.may_speak).wait()
        if self.cut_off:
            self.call.session._interrupted_turn = True
            return
        self.said.append(text)
        if self.call.over:  # hung up: finish the work, but do not pay for the speech
            return
        sound = b""
        try:
            async with aclosing(self.call.speech(text)) as pieces:
                async for piece in pieces:
                    sound += piece
                    await self._pass_on(piece)
            await self.confirmed.wait()
        finally:
            if self.confirmed.is_set():
                self.call.session.recorder.add("agent", to_wav(sound, self.call.rate) if sound else b"", "wav")

    async def _pass_on(self, item) -> None:
        if self.cut_off:
            return
        if self.waiting is not None:
            self.waiting.append(item)
            return
        if isinstance(item, dict) and item["type"] == "caller":
            item["again"] = self.again
        if isinstance(item, bytes) and not self.sound_at:
            for _ in range(75):  # they began again just now: 1.5 s to find out if they mean to go on
                if not self.call.speaking or self.cut_off:
                    break
                await asyncio.sleep(0.02)
            if self.cut_off:
                return
            self.sound_at = time.monotonic()
        await self.call.send(item)

    async def release(self, words: str = "", again: bool = False) -> None:
        self.again = again
        for item in self.waiting:
            if isinstance(item, dict) and item["type"] == "caller":
                item.update(text=words or item["text"], again=again)
        self.may_speak.set()
        while self.waiting:
            item = self.waiting.pop(0)
            if isinstance(item, bytes) and not self.sound_at:
                self.sound_at = time.monotonic()
            await self.call.send(item)
        self.waiting = None
        self.confirmed.set()


class LiveCall:
    def __init__(self, ws, session: webcall.Session, on_phone: bool = False) -> None:
        self.ws, self.session, self.on_phone = ws, session, on_phone
        self.rate = phone_call.RATE if on_phone else RATE
        session.live = True
        self.ears = Ears(LANGUAGES.get(session.voice_language, "hi-IN"), session.vocab, self.rate)
        saved = voice.sarvam_voice(session.voice_language)
        self.mouth = Mouth(*saved, self.rate) if saved else None
        self.nods = ("Okay.", "Sure.") if session.voice_language == "English" else ("जी।", "हाँ जी।")
        self.nod_sounds: list[bytes] = []
        self.before: deque[bytes] = deque(maxlen=PRE_ROLL)
        self.recent: deque[int] = deque(maxlen=150)  # loudness of the last 3 s
        self.turn = bytearray()  # what the caller is saying, until it is answered
        self.speaking = False
        self.loud = self.quiet = 0
        self.line: Line | None = None
        self.task: asyncio.Task | None = None
        self.saved: dict | None = None
        self.answered = ""  # the words the answer in `task` is for
        self.earlier = ""  # words whose answer was taken back because they went on speaking
        self.playing_until = 0.0
        self.done_at = 0.0
        self.over = False

    # ── speaking ──

    async def send(self, item) -> None:
        if self.over:
            return
        try:
            if isinstance(item, bytes):
                now = time.monotonic()
                if self.done_at and self.line and self.line.sound_at:
                    log.info("%s: answer %.2f s after the turn ended", self.session.id, now - self.done_at)
                    self.done_at = 0.0
                self.playing_until = max(now, self.playing_until) + len(item) / self.rate
                await self.ws.send_bytes(item)
            else:
                await self.ws.send_json(item)
        except (WebSocketDisconnect, RuntimeError):
            self.over = True

    async def speech(self, text: str):
        clean = voice.speakable(text)
        if not re.search(r"[\w\u0900-\u097F]", clean):
            return
        begun = False
        if self.mouth:
            try:
                async with aclosing(self.mouth.speak(clean)) as pieces:
                    async for piece in pieces:
                        begun = True
                        yield piece
                return
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException, RuntimeError) as e:
                log.warning("live voice failed on %s: %s", self.session.id, webcall.mask_error(e))
                if begun:
                    return
        if audio := await voice.synthesize(text, self.session.voice_language, channel="call"):
            yield await asyncio.to_thread(to_phone_sound, audio, self.rate)

    async def learn_to_nod(self) -> None:
        if self.mouth:
            self.nod_sounds += [sound for text in self.nods if (sound := await self._sound_of(text))]

    async def _sound_of(self, text: str) -> bytes:
        try:
            return b"".join([piece async for piece in self.speech(text)])
        except Exception as e:  # noqa: BLE001 - a call goes on without its small words
            log.warning("no voice for a short phrase on %s: %s", self.session.id, webcall.mask_error(e))
            return b""

    async def _ask_again(self) -> None:
        english = self.session.voice_language == "English"
        if sound := await self._sound_of("Sorry, please say that again." if english else "माफ़ कीजिए, एक बार फिर से बोलिए।"):
            await self.send(sound)

    def talking(self) -> bool:
        return time.monotonic() < self.playing_until

    def guessing(self) -> bool:
        return bool(self.line and not self.line.confirmed.is_set())

    def answering(self) -> bool:
        return bool(self.line and self.line.confirmed.is_set() and (self.talking() or not self.task.done()))

    # ── listening ──

    async def hear(self, frame: bytes) -> None:
        loudness = audioop.rms(audioop.ulaw2lin(frame, 2), 2)
        self.recent.append(loudness)
        noise = sorted(self.recent)[len(self.recent) // 10]
        is_loud = loudness > max(MIN_LOUDNESS, 2.5 * noise)
        if self.speaking:
            self.turn += frame
            self.ears.feed(frame)
            self.quiet = 0 if is_loud else self.quiet + 1
            if self.quiet >= EXACT:
                self._stop_listening()
        else:
            self.before.append(frame)
            self.quiet += 1
            self.loud = self.loud + 1 if is_loud else max(0, self.loud - 1)
            if self.loud >= (START_OVER_AGENT if self.talking() else START):
                self.speaking, self.loud, self.quiet = True, 0, 0
                sound = b"".join(self.before)
                self.before.clear()
                self.turn += sound
                self.ears.start()
                self.ears.feed(sound)
                if not self.session.assistant:
                    spawn(_shake_hands())
                if self.talking():
                    await self.send({"type": "duck"})  # speak softly until it is known if they mean to interrupt
        if self.turn:
            await self._decide()

    def _stop_listening(self) -> None:
        self.speaking = False
        self.ears.stop()

    def _forget_turn(self) -> None:
        if self.speaking:
            self._stop_listening()
        self.turn.clear()
        self.ears.forget()

    async def _decide(self) -> None:
        words = self.ears.words()
        if not words:
            if self.quiet >= (DONE if self.ears.lost else DONE + LATE_WORDS) and (
                    self.ears.lost or not self.ears.settled()):
                words = await self._listen_again()
            elif len(self.turn) > 10 * self.rate or (self.quiet >= NO_WORDS and self.ears.settled()):
                return self._forget_turn()
            if not words:
                return
        settled = self.ears.settled()
        parted = not self.guessing() and self.session.over
        if self.answering():
            meant = [w for w in _words(words) if w not in _NODS | _GO_ON | (webcall.PARTING if parted else set())]
            if not meant or is_echo(words, " ".join(self.line.said)):
                if self.quiet >= DONE and settled:
                    self._forget_turn()
                return
            if len(meant) == 1 and not settled and self.quiet < DONE:
                return  # one quick word may still turn out to be a "haan"
            await self.cut_in()
        words = f"{self.earlier} {words}".strip()
        if needs_no_answer(words, self.session.history) or (parted and webcall.only(words, _NODS | webcall.PARTING)):
            if self.quiet >= DONE and (settled or self.quiet >= DONE + LATE_WORDS):
                await self._drop()
                self._forget_turn()
            return
        stuck = self.speaking and time.monotonic() - self.ears.changed_at > STUCK_SECONDS
        if self.quiet >= GUESS and not self.session.assistant and not (
                self.guessing() and covers(self.answered, words)):
            await self._begin(words)
        if self.guessing() and settled and self.quiet >= EXACT:
            self.line.may_speak.set()
        enough = patience(words)
        if stuck or (self.quiet >= enough and (settled or self.quiet >= enough + LATE_WORDS)):
            await self.answer(words)

    async def _listen_again(self) -> str:
        """The live line broke or fell silent, so the recording of the turn is transcribed instead."""
        sound = to_wav(bytes(self.turn), self.rate)
        self.ears.lost = False
        try:
            # The language is given: left to guess, Whisper heard telephone Hindi as Czech.
            words = await brain.transcribe(sound, "turn.wav", vocab=self.session.vocab,
                                           language=LANGUAGES.get(self.session.voice_language, "hi-IN")[:2])
        except Exception as e:  # noqa: BLE001 - they can say it once more
            log.warning("listening again failed on %s: %s", self.session.id, webcall.mask_error(e))
            words = ""
            await self.send({"type": "warning", "text": "Aapki baat sunai nahi di, internet kamzor ho sakta hai. "
                                                        "Dobara boliye ya neeche likhiye."})
            if not self.answering():
                spawn(self._ask_again())
        if not words.strip():
            self._forget_turn()
            return ""
        self.ears.heard = {self.ears.begun - 1: words}
        self.ears.first = self.ears.finished = self.ears.begun  # the line's own words for it come too late now
        return words

    # ── answering ──

    async def _begin(self, words: str) -> None:
        """Start answering `words`, unseen, in place of any earlier guess."""
        await self._drop()
        self.saved, self.answered = self.session.snapshot(), words
        self.line = Line(self)
        token = db.settings_read.set({})
        self.task = asyncio.create_task(webcall.respond(self.line, self.session, words))
        db.settings_read.reset(token)

    async def _drop(self) -> None:
        if self.guessing():
            await self._cancel()
            self.session.restore(self.saved)
            self.line, self.answered = None, ""

    async def _cancel(self) -> None:
        self.line.cut_off = True
        self.task.cancel()
        await asyncio.wait({self.task}, timeout=2)

    async def answer(self, words: str) -> None:
        """The caller is done: let the answer out."""
        self.session.recorder.add("caller", to_wav(bytes(self.turn), self.rate), "wav")
        self._forget_turn()
        self.done_at = time.monotonic()
        await self.send({"type": "thinking"})
        again, self.earlier = bool(self.earlier), ""
        if self.guessing() and covers(self.answered, words):
            self.session.reword(self.answered, words)
        else:
            await self._begin(words)
        self.answered = words
        await self.line.release(words, again)
        if self.nod_sounds and len(_words(words)) > 2:
            spawn(self._nod(self.line))

    async def _nod(self, line: Line) -> None:
        """A short "ji", so they know they were heard, if the answer needs a moment longer."""
        await asyncio.sleep(NOD_AFTER_ON_PHONE if self.on_phone else NOD_AFTER)
        if line is self.line and not line.sound_at and not line.cut_off and not self.turn:
            self.nod_sounds.append(self.nod_sounds.pop(0))
            await self.send(self.nod_sounds[0])

    async def cut_in(self, may_take_back: bool = True) -> None:
        """The caller spoke over the agent: be quiet and listen."""
        line, now = self.line, time.monotonic()
        self.playing_until = 0.0
        await self.send({"type": "hush"})
        await self._cancel()
        audible = now - line.sound_at if line.sound_at else 0.0
        if may_take_back and self.saved and not line.acted and audible < TAKE_BACK_SECONDS:
            self.session.restore(self.saved)
            self.earlier = self.answered
        else:
            if line.said and self.session.history[-1:] and self.session.history[-1]["role"] != "assistant":
                text = " ".join(line.said)
                self.session.add("assistant", text)
                await self.send({"type": "agent", "text": text, "agent": self.session.agent.get("name")})
            self.session.interrupted()
        self.line, self.saved, self.answered = None, None, ""

    async def typed(self, text: str) -> None:
        if self.answering():
            await self.cut_in(may_take_back=False)
        self._forget_turn()
        self.earlier = ""
        await self._begin(text)
        await self.line.release()

    async def say(self, text: str) -> None:
        self.line, self.saved, self.answered = Line(self), None, ""
        await self.line.release()
        self.task = asyncio.create_task(webcall.speak(self.line, self.session, text))

    async def hang_up(self) -> None:
        self.over = True
        if self.turn and not self.answering() and (words := self.ears.words()):
            await self.answer(f"{self.earlier} {words}".strip())  # "book kar do" and hangs up: it must still get booked
        await self._drop()
        if self.task and not self.task.done():
            await asyncio.wait({self.task}, timeout=20)
            self.task.cancel()
        if self.mouth:
            self.mouth.close()


async def talk(ws, session: webcall.Session, on_phone: bool = False) -> None:
    """The call, from the greeting until either side ends it."""
    fast = brain.fast_call.set(not session.assistant)  # the owner's orders stay with the model they were tested on
    call = LiveCall(ws, session, on_phone)
    frame_size = call.rate // 50
    listening = asyncio.create_task(call.ears.run())
    spawn(call.learn_to_nod())
    spawn(_shake_hands())
    started, received, rest = time.monotonic(), 0, b""
    last_sound, patience = started, 0.0
    try:
        await call.say(session.greeting)
        while not call.over:
            try:
                message = await asyncio.wait_for(ws.receive(), webcall_gate.WEBCALL_IDLE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                await call.send({"type": "ended", "reason": "idle_timeout"})
                return await ws.close()
            if message["type"] == "websocket.disconnect":
                return
            lasted = time.monotonic() - started
            if lasted > webcall_gate.MAX_WEBCALL_DURATION_SECONDS:
                await call.send({"type": "ended", "reason": "duration_limit"})
                return await ws.close(code=webcall_gate.WS_CLOSE_DURATION_EXCEEDED)
            if sound := message.get("bytes"):
                received += len(sound)
                if received > call.rate * (lasted + 10):  # nobody speaks faster than time passes, and sound costs money
                    return await ws.close(code=webcall_gate.WS_CLOSE_FRAME_TOO_LARGE)
                rest += sound
                while len(rest) >= frame_size:
                    frame, rest = rest[:frame_size], rest[frame_size:]
                    await call.hear(frame)
                if call.turn or call.answering():
                    last_sound, patience = time.monotonic(), 0.0
                    continue
                patience = patience or session.patience()
                if time.monotonic() - last_sound <= patience:
                    continue
                if session.over:
                    log.info("goodbye was said on %s, hanging up", session.id)
                    await call.send({"type": "ended", "reason": "goodbye"})
                    return await ws.close()
                if on_phone and patience >= webcall_gate.WEBCALL_IDLE_TIMEOUT_SECONDS:
                    log.info("no sound on %s, hanging up", session.id)  # a forgotten phone call costs money
                    return await ws.close()
                if on_phone:  # in the browser they may be reading or typing
                    await call.say(webcall.GOODBYE["English" if session.reply_language == "English" else "Hindi"])
            elif text := message.get("text"):
                try:
                    data = json.loads(text)
                except ValueError:
                    continue
                if data.get("type") == "ping":
                    await call.send({"type": "pong"})
                elif data.get("type") == "say" and isinstance(data.get("text"), str) and data["text"].strip():
                    await call.typed(data["text"].strip()[:2000])
    finally:
        await call.hang_up()
        listening.cancel()
        brain.fast_call.reset(fast)


async def _shake_hands() -> None:
    """Have connections to the answering model ready. Dropping a guess closes the one it used, and
    making a new one took 0.5 s of the next answer."""
    await asyncio.gather(*(brain.http().head("https://api.sarvam.ai/", timeout=5) for _ in range(5)),
                         return_exceptions=True)  # only saves time
