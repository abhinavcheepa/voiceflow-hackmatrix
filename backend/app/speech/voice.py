"""The agent's voice.

Two providers behind one interface:

  edge      Microsoft Edge's TTS. Free, no API key, no quota, 21 Indian voices
            across 8 languages. The default.
  cartesia  Better prosody and a streaming API, but the free tier is ~30 credits
            per request and runs out fast. Voice cloning is Cartesia-only.

`VOICE_PROVIDER` picks. Everything else in the app calls the same functions
either way, so switching is one line in .env.
"""

import asyncio
import json
import logging
import os
import re
import time

import httpx

from app.core import db
from app.core import load
from app.speech import studio

log = logging.getLogger("voiceflow.voice")


class TTSCircuitBreaker:
    """In-memory circuit breaker for TTS to avoid hanging calls during outages.
    Trips open after 5 failures within 30 seconds.
    Stays open for 60 seconds (switching callers to text-only mode).
    After 60 seconds, allows a single probe attempt (HALF_OPEN).
    """

    def __init__(self, failure_threshold: int = 5, window_sec: float = 30.0, reset_sec: float = 60.0):
        self.failure_threshold = failure_threshold
        self.window_sec = window_sec
        self.reset_sec = reset_sec
        self.failure_times: list[float] = []
        self.state: str = "CLOSED"  # "CLOSED", "OPEN", "HALF_OPEN"
        self.opened_at: float = 0.0

    def can_attempt(self) -> bool:
        import time

        now = time.time()
        if self.state == "OPEN":
            if now - self.opened_at >= self.reset_sec:
                self.state = "HALF_OPEN"
                log.info("TTS circuit breaker HALF_OPEN - allowing single probe attempt")
                return True
            return False
        return True

    def record_success(self) -> None:
        if self.state == "HALF_OPEN":
            log.info("TTS circuit breaker probe succeeded - resetting to CLOSED")
        self.state = "CLOSED"
        self.failure_times.clear()

    def record_failure(self) -> None:
        import time

        now = time.time()
        if self.state == "HALF_OPEN":
            log.warning("TTS probe failed - reopening circuit breaker for %ds", int(self.reset_sec))
            self.state = "OPEN"
            self.opened_at = now
            return

        self.failure_times = [t for t in self.failure_times if now - t <= self.window_sec]
        self.failure_times.append(now)
        if len(self.failure_times) >= self.failure_threshold:
            self.state = "OPEN"
            self.opened_at = now
            log.warning(
                "TTS circuit breaker OPEN (5 failures in 30s) - falling back to text-only mode for %ds",
                int(self.reset_sec),
            )

    def reset(self) -> None:
        self.state = "CLOSED"
        self.failure_times.clear()
        self.opened_at = 0.0


circuit_breaker = TTSCircuitBreaker()

def _allow_external_tts() -> bool:
    return os.getenv("ALLOW_EXTERNAL_TTS", "false").lower() in ("true", "1", "yes")


def _current_provider() -> str:
    # Per-tenant DB override lets each business pick its provider from the UI;
    # falls back to the VOICE_PROVIDER env default when unset.
    try:
        saved = (db.engine("tts") or db.get_setting("voice_provider") or "").strip().lower()
        if saved and saved in VALID_PROVIDERS:
            return saved
    except Exception:
        pass
    env_val = os.getenv("VOICE_PROVIDER", "").strip().lower()
    if "VOICE_PROVIDER" in globals() and env_val != VOICE_PROVIDER:
        return env_val
    if "PROVIDER" in globals():
        return (PROVIDER or "").strip().lower()
    return env_val


ALLOW_EXTERNAL_TTS = _allow_external_tts()

# VOICE_PROVIDER must be explicitly configured; no silent default is permitted.
# When unset in production (or set to "none"), VoiceGuru operates in text-only mode.
VALID_PROVIDERS = frozenset({"", "edge", "cartesia", "sarvam", "magpie", "voicestudio", "indicvoice", "none", "disabled", "text-only"})
VOICE_PROVIDER = _current_provider()
PROVIDER = VOICE_PROVIDER
if PROVIDER not in VALID_PROVIDERS:
    raise RuntimeError(
        f"VOICE_PROVIDER={PROVIDER!r} is not supported. Use one of: {sorted(p for p in VALID_PROVIDERS if p)}"
    )
if not PROVIDER:
    log.info("[voice:init] VOICE_PROVIDER is unset; operating in strict text-only mode (zero audio synthesis).")


VOICE_ID_KEY = "voice_id"
VOICE_NAME_KEY = "voice_name"
VOICE_SOURCE_KEY = "voice_source"  # "library" | "cloned"
# A locally cloned voice (cloning.py) is stored as "clone:<id>" — Edge speaks the
# words, the converter turns them into the owner's timbre.
CLONE_PREFIX = "clone:"
CLONE_OWNER_SEP = "__"  # "clone:<business>__<id>"; the main owner's have no business part
SARVAM_CLONE_KEY = "sarvam_clone"  # {"id": "clone:svc-...", "name", "gender"}; one per business
OMNI_PREFIX = "omni:"
INDIC_PREFIX = "indic:"
_OMNI_TENANT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VOICE_GENDER_KEY = "voice_gender"  # "female" | "male"
RATE_KEY = "voice_rate"
PITCH_KEY = "voice_pitch"

# Edge's default pace reads slow on a phone call, where people expect a brisk
# receptionist. Pitch exists because Edge ships exactly one female voice per
# Indian language — shifting pitch is the only way to get a different-sounding
# agent out of the same voice.
DEFAULT_RATE = os.getenv("VOICE_RATE") or "+15%"
DEFAULT_PITCH = os.getenv("VOICE_PITCH") or "+0Hz"


def tuning() -> dict:
    return {
        "rate": db.get_setting(RATE_KEY) or DEFAULT_RATE,
        "pitch": db.get_setting(PITCH_KEY) or DEFAULT_PITCH,
    }


def set_tuning(rate: str | None = None, pitch: str | None = None) -> dict:
    if rate:
        db.set_setting(RATE_KEY, rate)
    if pitch:
        db.set_setting(PITCH_KEY, pitch)
    return tuning()

# Both providers return mp3, which WhatsApp accepts as an audio message and
# every browser can play.
OUTPUT_MIME = "audio/mpeg"
OUTPUT_EXT = "mp3"

DEFAULT_LANGUAGE = os.getenv("VOICE_LANGUAGE", "hi")

# Our dashboard language labels -> locale.
LANGUAGE_CODES = {
    "hi": "hi", "en": "en", "mr": "mr", "ta": "ta", "te": "te",
    "Hindi": "hi", "Hinglish": "hi", "English": "en",
    "Marathi": "mr", "Tamil": "ta", "Telugu": "te",
}

# ── Edge ────────────────────────────────────────────────────────────────

EDGE_MODEL = "edge"
# Fallback voice per language, used when the caller switches to a language the
# selected voice can't speak. Reading Tamil with a Hindi voice is worse than
# swapping voice for that reply.
EDGE_BY_LANGUAGE = {
    "hi": "hi-IN-SwaraNeural",
    "en": "en-IN-NeerjaNeural",
    "mr": "mr-IN-AarohiNeural",
    "ta": "ta-IN-PallaviNeural",
    "te": "te-IN-ShrutiNeural",
    "bn": "bn-IN-TanishaaNeural",
    "gu": "gu-IN-DhwaniNeural",
    "kn": "kn-IN-SapnaNeural",
    "ml": "ml-IN-SobhanaNeural",
}

# Same, for a male agent. Swapping a male voice to a female one on a language
# switch is exactly the "sounds female, writes male" mismatch — so the swap
# keeps the speaker's gender.
EDGE_MALE_BY_LANGUAGE = {
    "hi": "hi-IN-MadhurNeural",
    "en": "en-IN-PrabhatNeural",
    "mr": "mr-IN-ManoharNeural",
    "ta": "ta-IN-ValluvarNeural",
    "te": "te-IN-MohanNeural",
    "bn": "bn-IN-BashkarNeural",
    "gu": "gu-IN-NiranjanNeural",
    "kn": "kn-IN-GaganNeural",
    "ml": "ml-IN-MidhunNeural",
}
# Male voice-name stems, for a voice chosen before gender was stored and with
# the library not loaded yet. Edge ids look like "hi-IN-MadhurNeural".
_MALE_STEMS = {v.split("-")[-1].replace("Neural", "") for v in EDGE_MALE_BY_LANGUAGE.values()} | {
    "Aarav", "Kunal", "Rehaan", "Arjun",
}

# ── Cartesia ────────────────────────────────────────────────────────────

BASE_URL = "https://api.cartesia.ai"
API_KEY = os.getenv("CARTESIA_API_KEY", "")
API_VERSION = os.getenv("CARTESIA_VERSION", "2026-03-01")
MODEL_ID = os.getenv("CARTESIA_MODEL", "sonic-3.5")
OUTPUT_FORMAT = {"container": "mp3", "sample_rate": 44100, "bit_rate": 128000}
TTS_TIMEOUT = float(os.getenv("TTS_TIMEOUT_SECONDS") or 8)
LIBRARY_LANGUAGES = os.getenv("VOICE_LIBRARY_LANGUAGES", "hi,ta,te,en").split(",")


# ── Sarvam AI (Bulbul v3) ───────────────────────────────────────────────

SARVAM_MODEL = "sarvam"
SARVAM_URL = "https://api.sarvam.ai"
SARVAM_DEFAULT_VOICE = "ritu"
SARVAM_SPEAKERS = {
    "ritu", "priya", "neha", "pooja", "simran", "kavya", "ishita", "shreya",
    "roopa", "tanya", "shruti", "suhani", "kavitha", "rupali",
    "shubh", "aditya", "ashutosh", "rahul", "rohan", "amit", "dev", "ratan",
    "varun", "manan", "sumit", "kabir", "aayan", "advait", "anand", "tarun",
    "sunny", "mani", "gokul", "vijay", "mohit", "rehan", "soham",
}
_SARVAM_MALE = {
    "shubh", "aditya", "ashutosh", "rahul", "rohan", "amit", "dev", "ratan",
    "varun", "manan", "sumit", "kabir", "aayan", "advait", "anand", "tarun",
    "sunny", "mani", "gokul", "vijay", "mohit", "rehan", "soham",
}
SARVAM_LOCALES = {
    "hi": "hi-IN",
    "en": "en-IN",
    "mr": "mr-IN",
    "ta": "ta-IN",
    "te": "te-IN",
}


def _sarvam_key() -> str:
    try:
        from app.security import secrets_store
        return secrets_store.get("SARVAM_API_KEY")
    except Exception:
        return (os.getenv("SARVAM_API_KEY") or "").strip()


def _cartesia_key() -> str:
    try:
        from app.security import secrets_store
        return API_KEY or secrets_store.get("CARTESIA_API_KEY")
    except Exception:
        return API_KEY or (os.getenv("CARTESIA_API_KEY") or "").strip()


def tts_status() -> dict:
    """Structured TTS status for startup self-check and /health."""
    provider = _current_provider()
    if provider == studio.TTS:
        return {"provider": provider, "status": "configured", "voice": voice_id(),
                "detail": "VoiceStudio speech engine. Connection status is available in Voice Studio."}
    if provider == SARVAM_MODEL:
        if not _sarvam_key():
            return {"provider": "sarvam", "status": "fail", "reason": "SARVAM_API_KEY missing"}
        vid = voice_id()
        return {"provider": "sarvam", "status": "ok", "voice": vid, "detail": f"Sarvam Bulbul v3 (voice: {vid})"}
    if provider == EDGE_MODEL:
        vid = voice_id()
        return {"provider": "edge", "status": "ok", "voice": vid, "detail": f"Edge TTS (voice: {vid})"}
    if provider == "cartesia":
        if not _cartesia_key():
            return {"provider": "cartesia", "status": "fail", "reason": "CARTESIA_API_KEY missing"}
        return {"provider": "cartesia", "status": "ok", "voice": voice_id(), "detail": f"Cartesia TTS (voice: {voice_id()})"}
    return {"provider": provider, "status": "unknown", "detail": f"Provider {provider}"}


def configured() -> bool:
    # Edge needs nothing at all; Sarvam/Cartesia need their API key.
    p = _current_provider()
    if p in (EDGE_MODEL, studio.TTS):
        return True
    if p == SARVAM_MODEL:
        return bool(_sarvam_key())
    return bool(_cartesia_key())


def _saved_clone() -> dict:
    """This business's voice cloned at Sarvam. Kept while another voice is in use."""
    return json.loads(db.get_setting(SARVAM_CLONE_KEY) or "{}")


def _sarvam_clone_id(vid: str) -> str:
    """The id Sarvam gave a cloned voice, "" for every other voice."""
    return vid[len(CLONE_PREFIX):] if vid.startswith(CLONE_PREFIX + "svc-") else ""


def _usable_here(vid: str) -> bool:
    """A cloned voice is a real person's voice: only the business that recorded it may use it."""
    if _sarvam_clone_id(vid):
        return vid == _saved_clone().get("id")
    if vid.startswith(CLONE_PREFIX):
        owner, named, _ = vid[len(CLONE_PREFIX):].partition(CLONE_OWNER_SEP)
        return (owner if named else "default") == db.current_tenant()
    if vid.startswith(OMNI_PREFIX):
        return vid[len(OMNI_PREFIX):].partition(":")[0] == db.current_tenant()
    if vid.startswith(INDIC_PREFIX):
        owner, named, _ = vid[len(INDIC_PREFIX):].partition(":")
        return (owner if named else "default") == db.current_tenant()
    return True


def voice_id() -> str:
    """The chosen voice, or a sensible default so the agent is never mute."""
    provider = _current_provider()
    if provider == studio.TTS:
        return db.get_setting("studio_voice_id") or "default"
    if provider == "indicvoice":
        return db.get_setting(VOICE_ID_KEY) or "default"
    chosen = db.get_setting(VOICE_ID_KEY) or os.getenv("VOICE_ID", "")
    if not _usable_here(chosen):
        on_voice_removed(chosen)
        chosen = ""
    if provider == SARVAM_MODEL:
        if chosen and (chosen.lower() in SARVAM_SPEAKERS or chosen.startswith((CLONE_PREFIX, OMNI_PREFIX))):
            return chosen if chosen.startswith((CLONE_PREFIX, OMNI_PREFIX)) else chosen.lower()
        return SARVAM_DEFAULT_VOICE
    if chosen:
        return chosen
    return EDGE_BY_LANGUAGE[DEFAULT_LANGUAGE] if provider == EDGE_MODEL else ""


def _parse_omni_id(vid: str) -> tuple[str, str]:
    """Parse 'omni:<tenant>:<uuid>' into (tenant, uuid). Raises ValueError on bad format."""
    if not vid or not vid.startswith(OMNI_PREFIX):
        raise ValueError("Not an OmniVoice id")
    rest = vid[len(OMNI_PREFIX):]
    parts = rest.split(":")
    if len(parts) != 2:
        raise ValueError("OmniVoice id must match omni:<tenant>:<uuid>")
    tenant, raw_uuid = parts
    if not _OMNI_TENANT_RE.match(tenant) or not raw_uuid:
        raise ValueError("Invalid OmniVoice tenant or id")
    return tenant, raw_uuid


def _omni_status(vid: str) -> tuple[bool, str | None]:
    try:
        from app.speech import omnivoice_preview
        unavail = omnivoice_preview.unavailable_reason()
        last_err = omnivoice_preview.last_result.get("error")
        if vid and vid.startswith(OMNI_PREFIX):
            tenant, raw_uuid = _parse_omni_id(vid)
            usable, _ = omnivoice_preview.is_voice_usable(tenant, raw_uuid)
            return (unavail is None and usable), last_err if isinstance(last_err, str) else None
        return (unavail is None), last_err if isinstance(last_err, str) else None
    except Exception:
        return False, None


def profile() -> dict:
    vid = voice_id()
    prov = _current_provider()
    omni_ready, omni_last_err = _omni_status(vid)
    # VoiceStudio is a program on the owner's own computer; the small hosted server (LIGHT) has none.
    usable = {"edge": True, "sarvam": _sarvam_key(), "cartesia": _cartesia_key(),
              "voicestudio": os.getenv("VOICESTUDIO_URL") or not os.getenv("LIGHT")}
    providers = [p for p, ok in usable.items() if ok or p == prov]
    if prov == studio.TTS:
        return {"voiceId": vid, "name": db.get_setting("studio_voice_name") or "Engine default",
                "source": "studio", "ready": True, "cloned": False, "configured": True,
                "provider": prov, "providers": providers, "canClone": True, "cloneMissing": None, "gender": gender(),
                "omniReady": omni_ready, "omniLastError": omni_last_err, **tuning()}
    source = db.get_setting(VOICE_SOURCE_KEY)
    return {
        "voiceId": vid,
        "name": db.get_setting(VOICE_NAME_KEY) or vid,
        "source": source,
        "ready": bool(vid),
        "cloned": source == "cloned",
        "configured": configured(),
        "provider": prov,
        "providers": providers,
        "canClone": bool(API_KEY) if prov == "cartesia" else _clone_missing() is None,
        # Why local cloning can't run yet (what to install), or None.
        "cloneMissing": None if prov == "cartesia" else _clone_missing(),
        "myClone": _saved_clone().get("name"),
        "cloneConsent": _clone_consent(),
        "cloneLastError": _clone_last_error(),
        "omniReady": omni_ready,
        "omniLastError": omni_last_err,
        "gender": gender(vid) if vid else None,
        **tuning(),
    }


def _gender_from_text(text: str) -> str | None:
    t = (text or "").lower()
    # "female" first — it contains "male".
    if "female" in t or "woman" in t:
        return "female"
    if re.search(r"\bmale\b|\bman\b", t):
        return "male"
    return None


def gender(vid: str | None = None) -> str:
    """"female" or "male" — who the agent sounds like.

    The reply text must agree with it: Hindi first-person verbs are gendered
    ("kar sakti hoon" vs "kar sakta hoon"), and a female voice reading male
    grammar is the mismatch callers notice instantly. VOICE_GENDER in .env
    overrides everything (useful for a cloned voice).
    """
    forced = (os.getenv("VOICE_GENDER") or "").lower()
    if forced in ("female", "male"):
        return forced
    vid = vid or voice_id()
    if PROVIDER != studio.TTS and vid == voice_id():
        stored = db.get_setting(VOICE_GENDER_KEY)
        if stored in ("female", "male"):
            return stored
    if _sarvam_clone_id(vid):
        return _saved_clone().get("gender") or "female"
    for v in sum(_library_cache.values(), []):
        if v["id"] == vid and (g := _gender_from_text(v.get("description", ""))):
            return g
    if vid.lower() in _SARVAM_MALE:
        return "male"
    if vid.lower() in SARVAM_SPEAKERS:
        return "female"
    stem = vid.split("-")[-1].replace("Neural", "")
    return "male" if stem in _MALE_STEMS else "female"


def select(voice_id: str, name: str) -> None:
    if PROVIDER == studio.TTS:
        db.set_setting("studio_voice_id", voice_id)
        db.set_setting("studio_voice_name", name)
        return
    if not _usable_here(voice_id):
        raise ValueError("This voice belongs to another account.")
    if voice_id.startswith(OMNI_PREFIX):
        tenant, raw_uuid = _parse_omni_id(voice_id)
        from app.speech import omnivoice_preview
        usable, reason = omnivoice_preview.is_voice_usable(tenant, raw_uuid)
        if not usable:
            raise ValueError(reason or "OmniVoice voice does not exist or has been revoked.")
    db.set_setting(VOICE_ID_KEY, voice_id)
    db.set_setting(VOICE_NAME_KEY, name)
    db.set_setting(VOICE_SOURCE_KEY, "cloned" if voice_id.startswith((CLONE_PREFIX, OMNI_PREFIX, INDIC_PREFIX)) else "library")
    db.set_setting(VOICE_GENDER_KEY, "")  # re-derive for the new voice
    db.set_setting(VOICE_GENDER_KEY, gender(voice_id))


def on_voice_removed(vid: str) -> None:
    """Clear saved voice and agent references when a voice clone is revoked or deleted."""
    if not vid:
        return
    try:
        if db.get_setting(VOICE_ID_KEY) == vid:
            for key in (VOICE_ID_KEY, VOICE_NAME_KEY, VOICE_SOURCE_KEY, VOICE_GENDER_KEY):
                db.set_setting(key, "")
        with db.connect() as conn:
            conn.execute("UPDATE agents SET voice_id = '' WHERE voice_id = ?", (vid,))
    except Exception as exc:
        log.warning("on_voice_removed cleanup error for %s: %s", vid, exc)


def _headers() -> dict:
    key = _cartesia_key()
    if not key:
        raise RuntimeError("CARTESIA_API_KEY is not set — add it to backend/.env")
    return {"Authorization": f"Bearer {key}", "Cartesia-Version": API_VERSION}


# ── voice library ───────────────────────────────────────────────────────

_library_cache: dict[str, list[dict]] = {}  # provider -> its voices: shops can have different ones


def _local_clone_voices() -> list[dict]:
    """List this business's ready OpenVoice and OmniVoice clones so VoicePicker can select them."""
    clones: list[dict] = []
    saved_vid = db.get_setting(VOICE_ID_KEY) or ""
    saved_name = db.get_setting(VOICE_NAME_KEY) or ""

    if mine := _saved_clone():
        clones.append({"id": mine["id"], "name": mine["name"], "language": "hi",
                       "description": f"{mine['gender'].title()} · Your own voice"})

    try:
        from app.speech import cloning

        if cloning.missing() is None and cloning._CLONES_DIR.is_dir():
            for pt in sorted(cloning._CLONES_DIR.glob("*.pt"), key=lambda p: p.stat().st_mtime, reverse=True):
                vid = f"{CLONE_PREFIX}{pt.stem}"
                if not _usable_here(vid):
                    continue
                friendly = saved_name if saved_vid == vid and saved_name else f"Cloned Voice ({pt.stem[:8]})"
                clones.append({
                    "id": vid,
                    "name": friendly,
                    "language": "hi",
                    "description": "Cloned voice · OpenVoice v2 (WebCall, WhatsApp & Agents)",
                })
    except Exception:
        pass

    try:
        from app.speech import omnivoice_preview

        clones.extend(omnivoice_preview.list_usable_voices(db.current_tenant()))
    except Exception:
        pass

    return clones


async def library(refresh: bool = False) -> list[dict]:
    """Voices to choose from, Indian languages plus any saved cloned voices."""
    p = _current_provider()
    if p == studio.TTS:
        return await studio.voices()
    local_clones = _local_clone_voices()
    if p == SARVAM_MODEL:
        return local_clones + _sarvam_library()
    if refresh or not _library_cache.get(p):
        _library_cache[p] = await (_edge_library() if p == EDGE_MODEL else _cartesia_library())
    return local_clones + _library_cache[p]


def _sarvam_library() -> list[dict]:
    featured = [
        ("ritu", "Ritu", "Female · Hindi / Multilingual (Bulbul v3)"),
        ("priya", "Priya", "Female · Hindi / Hinglish (Bulbul v3)"),
        ("neha", "Neha", "Female · Hindi / English (Bulbul v3)"),
        ("shreya", "Shreya", "Female · Hindi / Indian Languages (Bulbul v3)"),
        ("kavya", "Kavya", "Female · Conversational Hindi (Bulbul v3)"),
        ("shubh", "Shubh", "Male · Hindi / Multilingual (Bulbul v3)"),
        ("aditya", "Aditya", "Male · Hindi / English (Bulbul v3)"),
        ("rohan", "Rohan", "Male · Conversational Hindi (Bulbul v3)"),
        ("kabir", "Kabir", "Male · Warm Hindi (Bulbul v3)"),
    ]
    return [
        {"id": sid, "name": name, "language": "hi", "description": desc}
        for sid, name, desc in featured
    ]


async def _edge_library() -> list[dict]:
    if not _allow_external_tts():
        raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Edge TTS library lookup connects to external cloud endpoints.")
    import edge_tts

    voices = await edge_tts.list_voices()
    indian = [v for v in voices if v["Locale"].endswith("-IN")]
    indian.sort(key=lambda v: (v["Locale"], v["ShortName"]))
    return [
        {
            "id": v["ShortName"],
            # "hi-IN-SwaraNeural" -> "Swara" reads better than the raw id.
            "name": v["ShortName"].split("-")[-1].replace("Neural", ""),
            "language": v["Locale"].split("-")[0],
            "description": f"{v['Gender']} · {v['Locale']}",
        }
        for v in indian
    ]


async def _cartesia_library() -> list[dict]:
    if not _allow_external_tts():
        raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Cartesia library lookup connects to external cloud endpoints.")
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(f"{BASE_URL}/voices/", headers=_headers(), params={"limit": 100})
        r.raise_for_status()
        voices = r.json().get("data", [])

    wanted = [v for v in voices if v.get("language") in LIBRARY_LANGUAGES]
    order = {lang: i for i, lang in enumerate(LIBRARY_LANGUAGES)}
    wanted.sort(key=lambda v: (order.get(v.get("language"), 99), v.get("name", "")))
    return [
        {
            "id": v["id"],
            "name": v.get("name", "Unnamed"),
            "language": v.get("language", ""),
            "description": (v.get("description") or "")[:140],
        }
        for v in wanted
    ]


# ── emoji prosody and speech sanitization ──────────────────────────────

EMOJI_CLASSES = {
    "happy": {
        "emojis": ["😊", "😄", "😃", "😀", "😁", "🙂", "☺️", "✨", "🎉", "👍"],
        "emoticons": [r":\)", r":-\)", r"\(:", r"=\)", r"\^_^"],
        "descriptions": ["smiling face", "happy face", "grinning face"],
        "stage_directions": [r"\*smile\*", r"\*smiles\*", r"\*smiling\*"],
        "prosody": {"rate": "+5%", "pitch": "+5Hz", "volume": "+5%"},
    },
    "sad_sorry": {
        "emojis": ["😢", "😭", "😔", "😞", "🥺", "☹️", "🙁", "💔", "😿", "😥"],
        "emoticons": [r":\(", r":-\(", r":\'\(", r"=\("],
        "descriptions": ["sad face", "crying face", "pensive face"],
        "stage_directions": [r"\*sad\*", r"\*sigh\*", r"\*crying\*"],
        "prosody": {"rate": "-10%", "pitch": "-6Hz", "volume": "-10%"},
    },
    "warm_love": {
        "emojis": ["❤️", "💖", "💕", "💓", "🥰", "🫂", "🌸", "💐"],
        "emoticons": [r"<3"],
        "descriptions": ["heart", "hugging face", "folded hands with heart"],
        "stage_directions": [r"\*warmly\*", r"\*hug\*", r"\*love\*"],
        "prosody": {"rate": "-5%", "pitch": "+0Hz", "volume": "-5%"},
    },
    "playful_wink": {
        "emojis": ["😉", "😜", "😝", "😋", "😏", "🤪"],
        "emoticons": [r";\)", r";-\)"],
        "descriptions": ["winking face", "playful"],
        "stage_directions": [r"\*wink\*"],
        "prosody": {"rate": "+0%", "pitch": "+5Hz", "volume": "+0%"},
    },
    "polite": {
        "emojis": ["🙏", "🤝", "😇", "🙇"],
        "emoticons": [],
        "descriptions": ["folded hands", "praying hands", "namaste emoji"],
        "stage_directions": [r"\*bows\*", r"\*namaste\*"],
        "prosody": {"rate": "+0%", "pitch": "+0Hz", "volume": "-5%"},
    },
    "laugh": {
        "emojis": ["😂", "🤣", "😆"],
        "emoticons": [r":D", r":-D", r"xD", r"XD"],
        "descriptions": ["laughing face", "tears of joy", "rolling on the floor laughing"],
        "stage_directions": [r"\*hehe\*", r"\*haha\*", r"\*chuckle\*", r"\*laughs\*"],
        "prosody": {"rate": "+5%", "pitch": "+4Hz", "volume": "+5%"},
    },
}

_DEV_RANGE = r"[\u0900-\u097F]"


def detect_emoji_emotion(text: str) -> tuple[str, dict[str, str]]:
    """Detect emotion class and prosody modifiers from emojis, emoticons, or descriptions."""
    for cls_name, cls_info in EMOJI_CLASSES.items():
        for e in cls_info["emojis"]:
            if e in text:
                return cls_name, cls_info["prosody"]
        for desc in cls_info["descriptions"]:
            if re.search(rf"\b{re.escape(desc)}\b", text, re.I):
                return cls_name, cls_info["prosody"]
        for sd in cls_info["stage_directions"]:
            if re.search(sd, text, re.I):
                return cls_name, cls_info["prosody"]
        for emo in cls_info["emoticons"]:
            if re.search(rf"(?:^|\s){emo}(?:$|\s|[.,!?])", text):
                return cls_name, cls_info["prosody"]
    return "neutral", {"rate": "+0%", "pitch": "+0Hz", "volume": "+0%"}


def strip_emojis(text: str) -> str:
    """Strip emojis, emoticons, variation selectors, and descriptions from speech text.
    Strictly preserves Devanagari ZWJ/ZWNJ (\u200C, \u200D) and plain numbers/symbols (0-9, #, *).
    """
    if not text:
        return ""

    # 1. Strip spelled-out descriptions
    for cls_info in EMOJI_CLASSES.values():
        for desc in cls_info["descriptions"]:
            text = re.sub(rf"\b{re.escape(desc)}\b", " ", text, flags=re.I)

    # 2. Strip stage directions
    text = re.sub(
        r"\*(?:smile|smiles|smiling|sad|sigh|crying|warmly|hug|love|wink|bows|namaste|hehe|haha|chuckle|laughs)\*",
        " ",
        text,
        flags=re.I,
    )

    # 3. Strip emoticons
    emoticon_patterns = [
        r"(?:^|(?<=\s)):-?\)(?=$|\s|[.,!?])",
        r"(?:^|(?<=\s)):-?\((?=$|\s|[.,!?])",
        r"(?:^|(?<=\s)):-?D(?=$|\s|[.,!?])",
        r"(?:^|(?<=\s));-?\)(?=$|\s|[.,!?])",
        r"(?:^|(?<=\s))[xX][dD](?=$|\s|[.,!?])",
        r"(?:^|(?<=\s))<3(?=$|\s|[.,!?])",
        r"(?:^|(?<=\s))=\)(?=$|\s|[.,!?])",
        r"(?:^|(?<=\s))=\((?=$|\s|[.,!?])",
    ]
    for ep in emoticon_patterns:
        text = re.sub(ep, " ", text)

    # 4. Strip keycap combining marks without touching plain numbers/symbols
    text = re.sub(r"[\uFE00-\uFE0F]?\u20E3", "", text)

    # 5. Strip variation selectors and skin-tone modifiers
    text = re.sub(r"[\uFE00-\uFE0F]", "", text)
    text = re.sub(r"[\U0001F3FB-\U0001F3FF]", "", text)

    # 6. Strip flags
    text = re.sub(r"[\U0001F1E6-\U0001F1FF]{2}", "", text)

    # 7. Strip unicode emoji ranges
    text = re.sub(r"[\U0001F000-\U0001FAFF]", "", text)
    text = re.sub(r"[\u2600-\u27BF]", "", text)
    text = re.sub(r"[\u2300-\u23FF]", "", text)
    text = re.sub(r"[\u2B50-\u2B55]", "", text)

    # 8. Strip ZWJ/ZWNJ ONLY when not adjacent to Devanagari (\u0900-\u097F)
    def clean_zw(m: re.Match) -> str:
        full = text
        start, end = m.start(), m.end()
        before_is_dev = start > 0 and bool(re.search(_DEV_RANGE, full[start - 1]))
        after_is_dev = end < len(full) and bool(re.search(_DEV_RANGE, full[end]))
        if before_is_dev or after_is_dev:
            return m.group(0)  # Preserve Devanagari ZWJ/ZWNJ
        return ""

    text = re.sub(r"[\u200C\u200D]", clean_zw, text)

    # 9. Clean markdown formatting without stripping plain * attached to digits (e.g. *99# or 2*3)
    text = re.sub(r"(?<!\d)\*(?!\d)|[_~`]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def speech_text(text: str) -> tuple[str, dict[str, str], str]:
    """Separate DISPLAY text from SPEECH text.
    Returns: (clean_speech_text, prosody_modifiers, emotion_class)
    """
    emotion_class, prosody = detect_emoji_emotion(text)
    clean = strip_emojis(text)
    return clean, prosody, emotion_class


def adjust_percentage(base_str: str, delta_str: str, min_val: int = -20, max_val: int = 35) -> str:
    """Adjust rate or volume percentage string within capped limits."""
    def parse_pct(s: str) -> int:
        m = re.search(r"([+-]?\d+)", str(s))
        return int(m.group(1)) if m else 0

    b = parse_pct(base_str)
    d = parse_pct(delta_str)
    tot = max(min_val, min(max_val, b + d))
    return f"{tot:+d}%"


def adjust_pitch(base_str: str, delta_str: str, min_hz: int = -20, max_hz: int = 25) -> str:
    """Adjust pitch (Hz or %) within capped limits."""
    def parse_val(s: str) -> int:
        m = re.search(r"([+-]?\d+)", str(s))
        return int(m.group(1)) if m else 0

    b = parse_val(base_str)
    d = parse_val(delta_str)
    tot = max(min_hz, min(max_hz, b + d))
    unit = "Hz" if "hz" in str(base_str).lower() or "hz" in str(delta_str).lower() else "%"
    return f"{tot:+d}{unit}"


# ── speech ──────────────────────────────────────────────────────────────

# Read-aloud clean-up. The text on screen stays as written; only what the voice
# says changes. Each rule is a measured mis-reading (Edge Hindi voices,
# re-transcribed with Whisper):
#   "batayein.Ji"      -> "batayein DOT ji"   (a period with no space after it)
#   "BILL-0001"        -> "bill bill 00001"
#   "V-O-I-C-E"        -> letters spelled one by one
#   "(Waiting for …)"  -> the model's own stage note, read out loud
_ACRONYMS = {
    "AI", "GST", "UPI", "OTP", "PDF", "EMI", "SMS", "HOD", "CSE", "ECE", "IT",
    "ID", "OK", "TV", "AC", "KYC", "PAN", "HTML", "CSS", "JS", "URL", "HTTP",
    "SIM", "GSM", "PBX", "SIP", "CRM", "CEO", "CTO", "HR", "FAQ", "MB", "GB", "KB",
}
_SPEECH_RULES = [
    (re.compile(r"\((?:waiting|note|pause|thinking|silence)[^)]*\)\.?", re.I), " "),
    (re.compile(r"[*_#`~]+"), ""),                                   # markdown
    (re.compile(r"[“”\"«»]"), ""),                                    # quote marks
    (re.compile(r"\s*[—–]\s*"), ", "),                               # dashes -> pause
    (re.compile(r"(?<=\w)[‑‐](?=\w)"), " "),                         # "10‑digit"
    (re.compile(r"\b(?:[A-Za-z]-){2,}[A-Za-z]\b"), lambda m: m.group(0).replace("-", "")),
    (re.compile(r"\b([A-Za-z]+)\s+\1-0*(\d+)\b", re.I), r"\1 \2"),   # "Bill BILL-0001" -> "Bill 1"
    (re.compile(r"\b([A-Za-z]+)-0*(\d+)\b"), r"\1 \2"),              # BILL-0001 -> BILL 1
    (re.compile(r"₹\s*(\d(?:[\d,]*\d)?(?:\.\d+)?)"), r"\1 rupaye"),
    (re.compile(r"\bRs\.?\s*(\d(?:[\d,]*\d)?(?:\.\d+)?)", re.I), r"\1 rupaye"),
    (re.compile(r"(\d+)%"), r"\1 percent"),                           # percentages
    # Spacing 10-digit phone numbers for clean digit-by-digit pronunciation
    (re.compile(r"\b(\d{5})(\d{5})\b"), r"\1 \2"),
    (re.compile(r"\b(\d)(\d)(\d)(\d)(\d)\b"), r"\1 \2 \3 \4 \5"),
    # Natural breathing pause after common Indian discourse markers
    (re.compile(r"\b(haanji|ji|bilkul|namaste|shukriya|dhanyawad|ji haan)\b[,.]?", re.I), r"\1, "),
    (re.compile(r"(?<=[^\s\d.])([.!?।])(?=[^\s\d.!?।)])"), r"\1 "),  # "hai.Ji" -> "hai. Ji"
    (re.compile(r"[()\[\]]"), " "),
]


def speakable(text: str) -> str:
    """`text` as it should be SAID — stripped of emojis and stage directions."""
    clean, _, _ = speech_text(text)
    for pattern, repl in _SPEECH_RULES:
        clean = pattern.sub(repl, clean)
    # ALL-CAPS words are a shout or STT noise ("VICE FLOW"), not an acronym —
    # say them as words. Real acronyms keep their letters.
    clean = re.sub(r"\b[A-Z]{3,}\b", lambda m: m.group(0) if m.group(0) in _ACRONYMS
                   else m.group(0).capitalize(), clean)
    return re.sub(r"\s{2,}", " ", clean).strip()


def _record_tts(provider_id: str, ok: bool, ms: int, locale: str, err: Exception | None = None) -> None:
    try:
        err_name = type(err).__name__ if err is not None else ""
        db.record_provider_call("tts", provider_id, ok, ms, language=locale or "", error=err_name)
    except Exception:
        pass


async def _timed_tts(provider_id: str, locale: str, coro):
    t0 = time.perf_counter()
    try:
        audio = await coro
    except (Exception, asyncio.CancelledError) as e:
        ms = int((time.perf_counter() - t0) * 1000)
        _record_tts(provider_id, False, ms, locale, e)
        raise
    ms = int((time.perf_counter() - t0) * 1000)
    _record_tts(provider_id, True, ms, locale, None)
    return audio


def _default_voice_for(provider: str, locale: str, vid: str = "") -> str:
    """Default voice belonging to `provider` (never another provider's voice id)."""
    if provider == SARVAM_MODEL:
        return SARVAM_DEFAULT_VOICE
    if provider == EDGE_MODEL:
        by_language = EDGE_MALE_BY_LANGUAGE if gender(vid) == "male" else EDGE_BY_LANGUAGE
        return by_language.get(locale) or EDGE_BY_LANGUAGE.get(DEFAULT_LANGUAGE, "hi-IN-SwaraNeural")
    if provider == "cartesia":
        return (os.getenv("CARTESIA_DEFAULT_VOICE") or os.getenv("VOICE_ID") or "default").strip()
    if provider == "magpie":
        return (os.getenv("NVIDIA_MAGPIE_VOICE") or "Magpie-Multilingual.EN-US.Mia").strip()
    if provider == studio.TTS:
        return db.get_setting("studio_voice_id") or "default"
    if provider == "indicvoice":
        return db.get_setting(VOICE_ID_KEY) or "default"
    return "default"


async def _speak_with(
    provider: str,
    text: str,
    vid: str,
    locale: str,
    prosody: dict | None = None,
    allow_fallback: bool = True,
) -> bytes:
    if provider == studio.TTS:
        return await _timed_tts(studio.TTS, locale, studio.speak(text, vid, locale))
    if _sarvam_clone_id(vid):
        return await _timed_tts(SARVAM_MODEL, locale, _sarvam_speak(text, vid, locale))
    if vid.startswith(CLONE_PREFIX):
        log.info("Reply voice requested: clone %s (locale: %s)", vid, locale)
        return await _timed_tts("openvoice", locale, _clone_speak(text, vid, locale, prosody=prosody))
    if provider == "magpie" or vid.startswith("Magpie"):
        if not _allow_external_tts():
            raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). NVIDIA Magpie TTS connects to external cloud endpoints.")
        log.info("Reply synthesized using Magpie voice: %s (locale: %s)", vid, locale)
        return await _timed_tts("magpie", locale, _magpie_speak(text, vid, locale))
    if provider == EDGE_MODEL:
        if not _allow_external_tts():
            raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Edge TTS connects to external cloud endpoints.")
        by_language = EDGE_MALE_BY_LANGUAGE if gender(vid) == "male" else EDGE_BY_LANGUAGE
        effective_voice = vid if vid.startswith(f"{locale}-") else by_language.get(locale, vid)
        log.info("Reply synthesized using Edge voice: %s (locale: %s)", effective_voice, locale)
        try:
            return await _timed_tts(EDGE_MODEL, locale, _edge_speak(text, vid, locale, prosody=prosody))
        except Exception as edge_err:
            nv_enabled = os.getenv("NVIDIA_ENABLED", "0").lower() in ("1", "true", "yes")
            if allow_fallback and nv_enabled and os.getenv("NVIDIA_KEY_TTS"):
                if not _allow_external_tts():
                    raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false).") from edge_err
                log.warning("Edge TTS failed (%s), attempting Magpie TTS fallback", edge_err)
                return await _timed_tts("magpie", locale, _magpie_speak(text, vid, locale))
            raise
    if provider == SARVAM_MODEL:
        if not _allow_external_tts():
            raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Sarvam TTS connects to external cloud endpoints.")
        log.info("Reply synthesized using Sarvam Bulbul v3 voice: %s (locale: %s)", vid, locale)
        return await _timed_tts(SARVAM_MODEL, locale, _sarvam_speak(text, vid, locale, prosody=prosody))
    if provider == "cartesia":
        if not _allow_external_tts():
            raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Cartesia TTS connects to external cloud endpoints.")
        log.info("Reply synthesized using Cartesia voice: %s (locale: %s)", vid, locale)
        return await _timed_tts("cartesia", locale, _cartesia_speak(text, vid, locale))
    if provider == "indicvoice":
        return await _indic_speak(provider, text, vid, locale, prosody, "call", allow_fallback=allow_fallback)
    raise RuntimeError(f"Unreachable TTS provider: {provider!r}")


async def _indic_speak(
    provider: str,
    text: str,
    vid: str,
    locale: str,
    prosody: dict | None,
    channel: str,
    allow_fallback: bool = True,
) -> bytes:
    from app.speech import cloning
    from app.speech import indicvoice_client

    async def _fallback_base() -> bytes:
        fb_provider = (
            provider
            if provider not in ("", "indicvoice", "none", "disabled", "text-only")
            else (SARVAM_MODEL if os.getenv("SARVAM_API_KEY", "").strip() else EDGE_MODEL)
        )
        fb_vid = _default_voice_for(fb_provider, locale, vid)
        return await _speak_with(fb_provider, text, fb_vid, locale, prosody, allow_fallback=True)

    parsed_tenant, _ = indicvoice_client.parse_indic_voice_id(vid)
    try:
        wav = await _timed_tts(
            "indicvoice",
            locale,
            indicvoice_client.synthesize(
                text=text,
                language=locale,
                voice_id=vid,
                tenant_id=parsed_tenant,
                channel=channel,
            ),
        )
    except indicvoice_client.IndicVoiceConsentError as err:
        if "revoked" in err.reason.lower():
            on_voice_removed(vid)
        log.warning("IndicVoice consent failure (%s); NOT falling back silently", err.reason)
        raise
    except (indicvoice_client.IndicVoiceUnavailableError, asyncio.TimeoutError) as err:
        log.warning("IndicVoice unavailable (%s); falling back to current/base provider", err)
        if not allow_fallback:
            raise
        return await _fallback_base()

    return cloning._wav_to_mp3(wav, strict=False)


async def _omni_speak(
    provider: str,
    text: str,
    vid: str,
    locale: str,
    prosody: dict | None,
    channel: str,
) -> bytes:
    from app.speech import cloning
    from app.speech import omnivoice_preview

    async def _fallback_base() -> bytes:
        base_vid = _default_voice_for(provider, locale, vid)
        return await _speak_with(provider, text, base_vid, locale, prosody)

    if channel == "call" and db.get_setting("omni_live_calls") != "1":
        omnivoice_preview._record_result(False, "omni disabled for live calls", 0)
        log.info("OmniVoice skipped on live call (omni_live_calls disabled); using base default voice")
        return await _fallback_base()

    try:
        tenant, raw_uuid = _parse_omni_id(vid)
    except ValueError as err:
        omnivoice_preview._record_result(False, str(err), 0)
        log.warning("Invalid OmniVoice id %r (%s); using base default voice", vid, err)
        return await _fallback_base()

    timeout = float(os.getenv("OMNIVOICE_TIMEOUT_SECONDS") or 20)
    try:
        wav = await _timed_tts(
            "omnivoice",
            locale,
            asyncio.wait_for(
                omnivoice_preview.synthesize_voice(tenant, raw_uuid, text, locale),
                timeout=timeout,
            ),
        )
    except omnivoice_preview.OmniVoiceError as err:
        if err.kind == "revoked":
            on_voice_removed(vid)
        omnivoice_preview._record_result(False, err.reason, 0)
        log.warning("OmniVoice synthesis unavailable (%s: %s); falling back to %s default", err.kind, err.reason, provider)
        return await _fallback_base()
    except asyncio.TimeoutError:
        msg = f"OmniVoice timed out after {timeout}s"
        omnivoice_preview._record_result(False, msg, int(timeout * 1000))
        log.warning("%s; falling back to %s default", msg, provider)
        return await _fallback_base()

    return cloning._wav_to_mp3(wav, strict=True)


async def synthesize(text: str, language: str | None = None,
                     as_voice: str | None = None,
                     prosody: dict | None = None,
                     channel: str = "call",
                     provider: str | None = None) -> bytes:
    """Speak `text`. Returns mp3 bytes.

    `as_voice` auditions a specific voice without changing the saved one.
    `provider` auditions a single TTS provider once (no router, no fallback).
    """
    if as_voice and not _usable_here(as_voice):
        raise RuntimeError("This voice belongs to another account.")
    if not circuit_breaker.can_attempt():
        raise RuntimeError("TTS circuit breaker is OPEN (text-only mode active)")

    clean_raw, emoji_prosody, emotion = speech_text(text)
    text = speakable(clean_raw)
    effective_prosody = prosody or emoji_prosody

    # Guard: never synthesize emoji-only, punctuation-only, or empty speech chunk
    if not text or not re.search(r"[\w\u0900-\u097F]", text):
        log.debug("synthesize: skipped empty/emoji-only text: %r", clean_raw)
        return b""

    locale = LANGUAGE_CODES.get(language or "", DEFAULT_LANGUAGE)

    if provider is not None:
        explicit_provider = provider.strip().lower()
        if (
            not explicit_provider
            or explicit_provider in ("none", "disabled", "text-only")
            or explicit_provider not in VALID_PROVIDERS
        ):
            raise RuntimeError(f"Unsupported TTS provider override: {provider!r}")
        saved_vid = voice_id()
        if as_voice:
            explicit_vid = as_voice
        elif explicit_provider == _current_provider() and saved_vid and not saved_vid.startswith((CLONE_PREFIX, OMNI_PREFIX)):
            explicit_vid = saved_vid
        else:
            explicit_vid = _default_voice_for(explicit_provider, locale, saved_vid)
        log.info("TTS AUDITION: provider=%s vid=%s locale=%s", explicit_provider, explicit_vid, locale)
        try:
            audio = await _speak_with(
                explicit_provider, text, explicit_vid, locale, effective_prosody, allow_fallback=False
            )
            circuit_breaker.record_success()
            return audio
        except Exception:
            circuit_breaker.record_failure()
            raise

    vid = as_voice or voice_id()
    if not vid:
        raise RuntimeError("No voice selected — pick one in Voice Studio first")

    log.info("TTS SPEECH: text=%r vid=%s prosody=%s (emotion=%s)", text[:60], vid, effective_prosody, emotion)

    active_provider = _current_provider()
    if active_provider not in VALID_PROVIDERS:
        raise RuntimeError(
            f"VOICE_PROVIDER={active_provider!r} is not supported. Use one of: {sorted(p for p in VALID_PROVIDERS if p)}"
        )
    if not active_provider or active_provider in ("none", "disabled", "text-only"):
        raise RuntimeError("TTS is disabled by configuration (VOICE_PROVIDER is unset or set to none/text-only). Operating in text-only mode.")

    # OmniVoice, IndicVoice, clone voices, and VoiceStudio skip the router (single path).
    if active_provider != studio.TTS and (active_provider == "indicvoice" or vid.startswith(INDIC_PREFIX)):
        try:
            audio = await _indic_speak(active_provider, text, vid, locale, effective_prosody, channel)
            circuit_breaker.record_success()
            return audio
        except Exception:
            circuit_breaker.record_failure()
            raise

    if active_provider != studio.TTS and vid.startswith(OMNI_PREFIX):
        try:
            audio = await _omni_speak(active_provider, text, vid, locale, effective_prosody, channel)
            circuit_breaker.record_success()
            return audio
        except Exception:
            circuit_breaker.record_failure()
            raise

    if active_provider == studio.TTS or vid.startswith(CLONE_PREFIX):
        try:
            audio = await _speak_with(active_provider, text, vid, locale, effective_prosody)
            circuit_breaker.record_success()
            return audio
        except Exception as e:
            if not _sarvam_clone_id(vid):
                circuit_breaker.record_failure()
                raise
            log.warning("cloned voice failed (%s: %.160s); a ready-made voice speaks", type(e).__name__, e)
            vid = "shubh" if gender(vid) == "male" else SARVAM_DEFAULT_VOICE
            if active_provider != SARVAM_MODEL:
                vid = _default_voice_for(active_provider, locale, vid)

    from app.speech import provider_router
    candidates, _ = provider_router.order("tts", locale)
    if not candidates:
        try:
            audio = await _speak_with(active_provider, text, vid, locale, effective_prosody)
            circuit_breaker.record_success()
            return audio
        except Exception:
            circuit_breaker.record_failure()
            raise

    budget = float(os.getenv("TTS_TOTAL_BUDGET_SECONDS") or 10)
    deadline = time.monotonic() + max(0.05, budget)
    last_err: Exception | None = None

    for idx, cand in enumerate(candidates):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        use_vid = vid if cand == active_provider else _default_voice_for(cand, locale, vid)
        try:
            audio = await asyncio.wait_for(
                _speak_with(cand, text, use_vid, locale, effective_prosody),
                timeout=remaining,
            )
            circuit_breaker.record_success()
            return audio
        except asyncio.TimeoutError:
            last_err = TimeoutError(f"TTS provider {cand} exceeded total budget ({budget}s)")
            log.warning("TTS provider %s timed out within budget; aborting further fallbacks", cand)
            break
        except Exception as e:
            last_err = e
            log.warning("TTS provider %s failed (%s: %.120s); trying fallback if budget allows",
                        cand, type(e).__name__, e)

    circuit_breaker.record_failure()
    if last_err is not None:
        raise last_err
    raise RuntimeError("No TTS provider succeeded")


async def warm_up() -> None:
    """Pay the first-synthesis cost at startup instead of mid-call.

    Measured: the first Edge request of a process takes ~7.7s against ~2.1s for
    every one after it — TLS, the websocket handshake and the voice list all
    happen once. That penalty landed on the caller's first question, which is
    the worst possible place for it.
    """
    if voice_id().startswith(CLONE_PREFIX):
        from app.speech import cloning

        # Loading torch + the converter is seconds; do it before the first caller.
        await asyncio.to_thread(cloning.warm)
    try:
        await synthesize("Namaste")
    except Exception as e:  # noqa: BLE001 - a cold first call is not worth a crash
        log.info("Voice warm-up skipped: %s", e)


def _sarvam_clones() -> bool:
    return bool(_sarvam_key()) and _allow_external_tts()


def _clone_missing() -> str | None:
    from app.speech import cloning

    return None if _sarvam_clones() else cloning.missing()


def _clone_consent() -> str:
    """What the owner of a voice says in the recording before it is cloned."""
    from app.speech import consent_challenge

    return consent_challenge._BASE_PHRASES["hi"]


def _clone_last_error() -> str | None:
    from app.speech import cloning

    res = getattr(cloning, "last_result", None) or {}
    return res.get("error") if res.get("ok") is False else None


async def _clone_speak(text: str, vid: str, locale: str, prosody: dict | None = None) -> bytes:
    """Edge says the words in the caller's language, the converter re-voices
    them as the owner. The base voice matches the owner's gender — converting
    across genders is where tone-colour conversion sounds worst."""
    from app.speech import cloning

    if not _allow_external_tts():
        reason = "External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Edge base TTS connects to external cloud endpoints."
        if hasattr(cloning, "_record_result"):
            cloning._record_result(False, reason)
        raise RuntimeError(reason)

    by_language = EDGE_MALE_BY_LANGUAGE if gender(vid) == "male" else EDGE_BY_LANGUAGE
    base_voice = by_language.get(locale) or by_language[DEFAULT_LANGUAGE]
    base = await _edge_speak(text, base_voice, locale, prosody=prosody)
    if cloning.missing():
        reason = cloning.missing()
        if hasattr(cloning, "_record_result"):
            cloning._record_result(False, f"cloning missing: {reason}")
        log.warning(
            "Voice cloning unavailable (%s); reply synthesized using default base voice: %s (locale: %s)",
            reason, base_voice, locale,
        )
        return base
    clone_timeout = float(os.getenv("CLONE_TIMEOUT_SECONDS", "30.0"))
    try:
        res = await asyncio.wait_for(
            asyncio.to_thread(cloning.convert, base, vid[len(CLONE_PREFIX):], 0.20, text, True),
            timeout=clone_timeout,
        )
        log.info("Reply synthesized using cloned voice: %s (base: %s, locale: %s)", vid, base_voice, locale)
        return res
    except asyncio.TimeoutError:
        if hasattr(cloning, "_record_result"):
            cloning._record_result(False, f"timeout after {clone_timeout:g}s")
        log.warning("Clone conversion timed out after %ss; falling back to base voice: %s", clone_timeout, base_voice)
        return base
    except Exception as e:  # noqa: BLE001 - a stock voice beats a silent turn
        if hasattr(cloning, "_record_result"):
            cloning._record_result(False, f"{type(e).__name__}: {e}"[:200])
        log.warning("Clone conversion failed (%s); reply synthesized using fallback base voice: %s: %s", type(e).__name__, base_voice, e)
        return base


# In-memory audio cache for synthesized common phrases (greetings, fillers, confirmations).
# Key: (clean_text, voice_id, rate, pitch, volume) -> bytes
_PHRASE_CACHE: dict[tuple[str, str, str, str, str], bytes] = {}
_MAX_PHRASE_CACHE = 128


def clear_phrase_cache() -> None:
    """Clear phrase cache between benchmark runs or tests."""
    global _PHRASE_CACHE
    _PHRASE_CACHE.clear()


async def _edge_speak(text: str, vid: str, locale: str, prosody: dict | None = None) -> bytes:
    if not _allow_external_tts():
        raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false). Edge TTS connects to external cloud endpoints.")
    import edge_tts

    # An Edge voice only speaks its own language. If the caller switched, swap
    # to that language's voice for this reply rather than mangling the words.
    by_language = EDGE_MALE_BY_LANGUAGE if gender(vid) == "male" else EDGE_BY_LANGUAGE
    if not vid.startswith(f"{locale}-") and locale in by_language:
        vid = by_language[locale]

    t = tuning()
    prosody = prosody or {}
    effective_rate = adjust_percentage(t["rate"], prosody.get("rate", "+0%"))
    effective_pitch = adjust_pitch(t["pitch"], prosody.get("pitch", "+0Hz"))
    effective_volume = adjust_percentage("+0%", prosody.get("volume", "+0%"))

    cache_key = (text.strip(), vid, effective_rate, effective_pitch, effective_volume)
    if cache_key in _PHRASE_CACHE:
        log.debug("Edge TTS cache hit for phrase: %s", text[:30])
        return _PHRASE_CACHE[cache_key]

    # Edge hands back an empty stream or stalls now and then — no error, just no audio.
    # Only retry with the SAME voice (never cross-gender fallback — it causes mid-call voice change).
    # Two attempts of the same voice is enough; if Edge is truly down, we raise.
    attempts = [vid, vid]
    # Shorter timeouts = less dead air when Edge hiccups.
    # Formula: 1.0 s base + 0.02 s per char (a 50-char sentence ≈ 2 s), min 2 s.
    # Override with EDGE_TTS_TIMEOUT env var (seconds) for slow connections.
    base_timeout = float(os.getenv("EDGE_TTS_TIMEOUT", "0.0"))
    chunk_timeout = base_timeout if base_timeout > 0 else max(2.0, 1.0 + len(text) * 0.02)
    last = ""
    for attempt, voice_id_ in enumerate(attempts, 1):
        async def _fetch():
            audio_buf = bytearray()
            async for chunk in edge_tts.Communicate(
                text, voice_id_, rate=effective_rate, pitch=effective_pitch, volume=effective_volume
            ).stream():
                if chunk["type"] == "audio":
                    audio_buf += chunk["data"]
            return bytes(audio_buf)

        try:
            audio_res = await asyncio.wait_for(_fetch(), timeout=chunk_timeout)
            if audio_res:
                if attempt > 1:
                    log.info("Edge TTS needed %s attempts (voice %s)", attempt, voice_id_)
                if len(text) <= 180:
                    if len(_PHRASE_CACHE) >= _MAX_PHRASE_CACHE:
                        _PHRASE_CACHE.pop(next(iter(_PHRASE_CACHE)))
                    _PHRASE_CACHE[cache_key] = audio_res
                return audio_res
            last = f"empty stream from {voice_id_}"
        except Exception as e:  # noqa: BLE001 - any failure is worth one more try
            last = f"{type(e).__name__}: {e}"
            continue

    if "Cannot connect to host" in last or "ClientConnector" in last or "getaddrinfo failed" in last:
        raise RuntimeError(f"Edge TTS failed (no internet / speech.platform.bing.com unreachable): {last}")
    raise RuntimeError(f"Edge TTS returned no audio after {len(attempts)} tries — {last}")


# One pooled HTTP client for cloud TTS, created lazily inside the event loop, so
# each synth reuses a kept-alive connection instead of a fresh TLS handshake
# (~100-300ms per call). Not explicitly closed: the pool lives for the process.
_tts_client: "httpx.AsyncClient | None" = None


def _tts_http() -> "httpx.AsyncClient":
    global _tts_client
    if _tts_client is None or _tts_client.is_closed:
        # httpx drops an idle connection after 5 s, which is every turn of a call.
        _tts_client = httpx.AsyncClient(timeout=TTS_TIMEOUT, limits=httpx.Limits(keepalive_expiry=600))
    return _tts_client


def _sarvam_request(text: str, speaker: str, language: str, **sound) -> tuple[str, dict]:
    """Address and body for Sarvam speech. A cloned voice has its own address and takes a form.

    /stream sends plain mp3 at the bitrate we ask for. The other address always sends 128k as
    base64, three times the bytes: on a weak line the same sentence took 4-10 s, not 1.5 s.
    """
    if speaker.startswith("svc-"):
        # shortcut: Sarvam takes 1,000 characters here; a longer reply is refused and a ready-made voice speaks it. Split it if replies grow.
        form = {"text": text, "voice_id": speaker, "language_code": language, **sound}
        return SARVAM_URL + "/voices/clone/stream", {"files": {k: (None, str(v)) for k, v in form.items()}}
    return SARVAM_URL + "/text-to-speech/stream", {"json": {
        "text": text, "target_language_code": language, "speaker": speaker, "model": "bulbul:v3", **sound}}


async def _sarvam_speak(text: str, vid: str, locale: str, prosody: dict | None = None) -> bytes:
    """Hindi/Indic speech from Sarvam (MP3), in a ready-made or a cloned voice."""
    if not _allow_external_tts():
        raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false).")
    key = _sarvam_key()
    if not key:
        raise RuntimeError("SARVAM_API_KEY is not configured in backend/.env")
    speaker = _sarvam_clone_id(vid) or (vid.lower() if (vid and vid.lower() in SARVAM_SPEAKERS) else SARVAM_DEFAULT_VOICE)
    lang_code = SARVAM_LOCALES.get(locale, "hi-IN")
    cache_key = ("sarvam", speaker, lang_code, text)
    if len(text) <= 180 and cache_key in _PHRASE_CACHE:
        return _PHRASE_CACHE[cache_key]

    from app.security import outbound_http

    url, body = _sarvam_request(text, speaker, lang_code, output_audio_codec="mp3", output_audio_bitrate="64k")
    outbound_http.check_outbound_url_policy(url, purpose="tts")
    headers = {"api-subscription-key": key}
    limit = min(TTS_TIMEOUT, 4 + len(text) / 40)  # two tries at a call's sentence fit in its 10 s
    last: Exception | None = None
    for attempt in range(2):
        try:
            r = await asyncio.wait_for(_tts_http().post(url, headers=headers, **body), limit)
            if r.status_code == 200 and r.content:
                if len(text) <= 180:
                    if len(_PHRASE_CACHE) >= _MAX_PHRASE_CACHE:
                        _PHRASE_CACHE.pop(next(iter(_PHRASE_CACHE)))
                    _PHRASE_CACHE[cache_key] = r.content
                return r.content
            last = RuntimeError(f"Sarvam TTS error: HTTP {r.status_code} {r.text[:160]}")
            if r.status_code in (400, 401, 402, 403):
                break  # the same request will be refused again
        except (httpx.HTTPError, asyncio.TimeoutError) as e:
            last = RuntimeError(f"Sarvam TTS did not respond within {limit:.0f}s ({type(e).__name__})")
        log.warning("Sarvam TTS try %s/2: %s", attempt + 1, last)
    raise last


def sarvam_voice(language: str | None = None) -> tuple[str, str] | None:
    """(speaker, locale) if the saved voice can be sent piece by piece: Sarvam's own, or one cloned there."""
    vid = voice_id()
    clone_id = _sarvam_clone_id(vid)
    if not clone_id and (_current_provider() != SARVAM_MODEL or vid.lower() not in SARVAM_SPEAKERS):
        return None
    if not _sarvam_clones():
        return None
    return clone_id or vid.lower(), SARVAM_LOCALES.get(LANGUAGE_CODES.get(language or "", DEFAULT_LANGUAGE), "hi-IN")


def remember_sound(key: tuple, sound: bytes) -> None:
    if len(_PHRASE_CACHE) >= _MAX_PHRASE_CACHE:
        _PHRASE_CACHE.pop(next(iter(_PHRASE_CACHE)))
    _PHRASE_CACHE[key] = sound


async def phone_stream(text: str, language: str | None = None):
    """Speak on a phone line: 8 kHz mu-law, each piece as soon as it is ready.

    The first piece comes about 2 s sooner than a whole mp3 from synthesize(). Only Sarvam's
    ready-made voices can do this. Yields nothing for any other voice, or if it failed before
    the first piece, and synthesize() is the way then.
    """
    text, saved = speakable(text), sarvam_voice(language)
    if not saved or not re.search(r"[\w\u0900-\u097F]", text):
        return
    from app.security import outbound_http

    url, body = _sarvam_request(text, *saved, output_audio_codec="mulaw", speech_sample_rate=8000)
    outbound_http.check_outbound_url_policy(url, purpose="tts")
    cache_key = ("sarvam-phone", *saved, text)
    if cache_key in _PHRASE_CACHE:
        yield _PHRASE_CACHE[cache_key]
        return
    sound = b""
    try:
        async with _tts_http().stream("POST", url, **body, timeout=4,  # a stuck line is worse than a retry
                                      headers={"api-subscription-key": _sarvam_key()}) as r:
            r.raise_for_status()
            async for piece in r.aiter_bytes(1600):  # 200 ms
                sound += piece
                yield piece
    except httpx.HTTPError as e:
        log.warning("Sarvam phone speech stopped after %d bytes: %s", len(sound), type(e).__name__)
        return
    if sound and len(text) <= 180:
        remember_sound(cache_key, sound)


async def _cartesia_speak(text: str, vid: str, locale: str) -> bytes:
    payload = {
        "model_id": MODEL_ID,
        "transcript": text,
        "voice": {"mode": "id", "id": vid},
        "language": locale,
        "output_format": OUTPUT_FORMAT,
    }

    # Median is ~1.8s but roughly one request in six stalls past 25s, and a
    # 25-second silence mid-call is a lost call. No side effects, so give up
    # early and retry once.
    last: Exception | None = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=TTS_TIMEOUT) as client:
                r = await client.post(
                    f"{BASE_URL}/tts/bytes",
                    headers={**_headers(), "Content-Type": "application/json"},
                    json=payload,
                )
                if r.status_code == 402:
                    raise RuntimeError(
                        "Cartesia credits exhausted. Set VOICE_PROVIDER=edge in "
                        "backend/.env for free voices, or top up your plan."
                    )
                r.raise_for_status()
                return r.content
        except httpx.TimeoutException as e:
            last = e
            log.warning("TTS timed out after %ss (attempt %s/2)", TTS_TIMEOUT, attempt + 1)
    raise RuntimeError(f"Cartesia did not respond within {TTS_TIMEOUT}s, twice") from last


def _to_magpie_locale(locale: str) -> str:
    """Normalize language code to BCP-47 for NVIDIA Magpie TTS."""
    loc = (locale or "").lower().strip()
    if "hi" in loc:
        return "hi-IN"
    if "en" in loc:
        return "en-US"
    return locale or "hi-IN"


async def _magpie_speak(text: str, vid: str = "", locale: str = "hi-IN") -> bytes:
    """Synthesize speech via NVIDIA Magpie Multilingual TTS (NVCF endpoint)."""
    key = (os.getenv("NVIDIA_KEY_TTS") or os.getenv("NVIDIA_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("No NVIDIA_KEY_TTS set for Magpie TTS")
    url = os.getenv(
        "NVIDIA_MAGPIE_URL",
        "https://877104f7-e885-42b9-8de8-f6e4c6303969.invocation.api.nvcf.nvidia.com/v1/audio/synthesize",
    )
    voice = vid if (vid and "Magpie" in vid) else "Magpie-Multilingual.EN-US.Mia"
    magpie_locale = _to_magpie_locale(locale)
    data = {
        "text": text,
        "language": magpie_locale,
        "voice": voice,
        "encoding": "LINEAR_PCM",
        "sample_rate_hz": "44100",
    }
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post(url, headers=headers, data=data)
        if r.status_code == 200:
            return r.content
        err_msg = re.sub(r"(nvapi-[A-Za-z0-9_\-\.]{4})[A-Za-z0-9_\-\.]+", r"\1****", r.text[:80])
        raise RuntimeError(f"Magpie TTS failed: HTTP {r.status_code} {err_msg}")


# ── cloning ─────────────────────────────────────────────────────────────
# Cartesia if it is the provider, else Sarvam if its key is set, else local (cloning.py, free).

_CLIP_FAULTS = {
    "volume": "Awaaz bahut dheemi hai. Mic ke paas bolkar dobara record kijiye.",
    "single_speaker": "Recording mein ek se zyada log bol rahe hain. Sirf ek vyakti bole.",
    "clipping": "Awaaz phat rahi hai. Mic se thoda door rehkar dobara record kijiye.",
    **dict.fromkeys(("duration", "vocal_duration", "speech_ratio", "trailing_silence"),
                    "Recording chhoti hai. 10-15 second lagataar bolkar dobara record kijiye."),
}


async def _sarvam_clone(samples: list[bytes], gender_: str) -> str:
    """Clone at Sarvam: about 6 s, and no server of ours has to run. Only with the owner's spoken consent.

    shortcut: Sarvam's starter plan keeps 50 voices for all businesses together, take a bigger plan near that.
    """
    from app.speech import consent_challenge
    from app.speech import recording

    clip = await load.slow(recording.one_wav, samples)
    if not clip:
        raise ValueError("Recording khul nahi payi. Dobara record kijiye.")
    headers = {"api-subscription-key": _sarvam_key()}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            r = await client.post(SARVAM_URL + "/voices/create", headers=headers, files={"file": ("voice.wav", clip, "audio/wav")},
                                  data={"name": db.current_tenant(), "language": "hi-IN", "gender": gender_})  # no person's name
        if r.status_code == 422:
            checks = r.json().get("error", {}).get("failed_checks") or [""]
            raise ValueError(_CLIP_FAULTS.get(checks[0], "Recording saaf nahi hai. Shaant jagah par dobara record kijiye."))
        r.raise_for_status()
        made = r.json()["data"]
    except httpx.HTTPError as e:
        # The answer names the reason: credits used up, or all 50 voices of the plan taken.
        log.error("Sarvam cloning failed: %s %.200s", type(e).__name__, getattr(getattr(e, "response", None), "text", ""))
        raise RuntimeError("Awaaz abhi clone nahi ho payi. Thodi der baad dobara koshish kijiye.") from e
    heard = made.get("reference_text") or ""
    if "अनुमति" not in heard or not consent_challenge.consent_phrase_matches(heard, _clone_consent()):
        await _sarvam_forget(made["voice_id"])
        raise ValueError("Anumati wali line saaf sunai nahi di. Pehle wahi line poori padhiye, phir dobara koshish kijiye.")
    return CLONE_PREFIX + made["voice_id"]


async def _sarvam_forget(clone_id: str) -> bool:
    """Delete a cloned voice at Sarvam. False if it may still be there."""
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.delete(f"{SARVAM_URL}/voices/delete/{clone_id}", headers={"api-subscription-key": _sarvam_key()})
        gone = r.status_code in (204, 404)
    except httpx.HTTPError:
        gone = False
    if not gone:
        log.error("cloned voice %s could not be deleted at Sarvam", clone_id)
    return gone


async def clone(name: str, samples: list[tuple[str, bytes, str]],
                language: str | None = None, gender_: str = "female") -> str:
    """Clone the owner's voice from recorded samples."""
    if PROVIDER == studio.TTS:
        raise ValueError("Create a voice profile in the production workspace, then choose it as the agent voice.")
    if not samples:
        raise RuntimeError("No audio sample provided")

    if PROVIDER == "cartesia":
        # Cartesia clones from ONE clip, so send the longest — more audio, closer match.
        filename, data, mime = max(samples, key=lambda s: len(s[1]))
        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(
                f"{BASE_URL}/voices/clone",
                headers=_headers(),
                data={"name": name, "language": language or DEFAULT_LANGUAGE},
                files={"clip": (filename, data, mime)},
            )
            r.raise_for_status()
            vid = r.json()["id"]
    elif _sarvam_clones():
        gender_ = "male" if gender_ == "male" else "female"
        old = _saved_clone()
        vid = await _sarvam_clone([data for _, data, _ in samples], gender_)
        try:
            db.set_setting(SARVAM_CLONE_KEY, json.dumps({"id": vid, "name": name, "gender": gender_}))
        except BaseException:  # nobody could use it, and it would hold one of the 50 places for good
            await _sarvam_forget(_sarvam_clone_id(vid))
            raise
        if old:
            on_voice_removed(old["id"])
            await _sarvam_forget(_sarvam_clone_id(old["id"]))
    else:
        from app.speech import cloning

        if reason := cloning.missing():
            raise RuntimeError(f"Local voice cloning is not installed: {reason}")
        # Every clip counts here — the embedding is averaged over all of them.
        old = db.get_setting(VOICE_ID_KEY)
        owner = db.current_tenant()
        clone_id = await load.slow(cloning.enroll, [data for _, data, _ in samples],
                                   "" if owner == "default" else owner + CLONE_OWNER_SEP)
        if old.startswith(CLONE_PREFIX) and old[len(CLONE_PREFIX):] != clone_id and _usable_here(old):
            cloning.delete(old[len(CLONE_PREFIX):])
        vid = CLONE_PREFIX + clone_id

    db.set_setting(VOICE_ID_KEY, vid)
    db.set_setting(VOICE_NAME_KEY, name)
    db.set_setting(VOICE_SOURCE_KEY, "cloned")
    # A clone's gender can't be read from any library — the owner states it.
    db.set_setting(VOICE_GENDER_KEY, "male" if gender_ == "male" else "female")
    return vid


async def delete_clone() -> None:
    """Forget the clone locally, and best-effort remove it upstream."""
    if PROVIDER == studio.TTS:
        raise ValueError("Manage VoiceStudio voice profiles in the production workspace.")
    if mine := _saved_clone():
        if not await _sarvam_forget(_sarvam_clone_id(mine["id"])):
            raise RuntimeError("Awaaz abhi delete nahi ho payi. Thodi der baad dobara koshish kijiye.")
        on_voice_removed(mine["id"])
        db.set_setting(SARVAM_CLONE_KEY, "")
        return
    vid = db.get_setting(VOICE_ID_KEY)
    source = db.get_setting(VOICE_SOURCE_KEY)
    for key in (VOICE_ID_KEY, VOICE_NAME_KEY, VOICE_SOURCE_KEY, VOICE_GENDER_KEY):
        db.set_setting(key, "")
    if vid.startswith(CLONE_PREFIX):
        from app.speech import cloning

        if _usable_here(vid):
            cloning.delete(vid[len(CLONE_PREFIX):])
        return
    # A library voice belongs to the provider, not us — never delete it upstream.
    if not vid or source != "cloned" or PROVIDER != "cartesia" or not API_KEY:
        return
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            await client.delete(f"{BASE_URL}/voices/{vid}", headers=_headers())
    except httpx.HTTPError:
        pass  # local state is already cleared; a stray remote voice is harmless
