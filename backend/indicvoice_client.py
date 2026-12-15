"""IndicVoice backend client, consent-enrollment router, and language gate helpers (Phase 7)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, Response, UploadFile

import auth
import brain
import db
from upload_security import read_bounded
from voice_core_client import voice_core_client

_INDIC_ROOT = Path(__file__).resolve().parents[1] / "indic-tts"
if _INDIC_ROOT.is_dir() and str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

try:
    from indic_tts.consent import (  # type: ignore  # noqa: E402
        ConsentConfig,
        ConsentManager,
        consent_phrase_matches,
    )
except ImportError:  # pragma: no cover - standalone backend Docker image has no ../indic-tts
    _BASE_PHRASES = {
        "hi": "यह मेरी आवाज़ है और मैं इस आवाज़ क्लोनिंग की अनुमति देता हूँ",
        "mr": "हा माझा आवाज आहे आणि मी या आवाज वापरास संमती देतो",
        "ta": "இது என் குரல் மற்றும் இந்த குரல் பயன்பாட்டிற்கு நான் அனுமதி அளிக்கிறேன்",
        "te": "ఇది నా గొంతు మరియు ఈ వాయిస్ క్లోనింగ్ కోసం నా అనుమతి ఇస్తున్నాను",
        "en": "This is my voice and I authorize using it for IndicVoice synthesis",
    }
    _DIGIT_WORDS = {
        "hi": ("शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ"),
        "mr": ("शून्य", "एक", "दोन", "तीन", "चार", "पाच", "सहा", "सात", "आठ", "नऊ"),
        "ta": ("பூஜ்ஜியம்", "ஒன்று", "இரண்டு", "மூன்று", "நான்கு", "ஐந்து", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது"),
        "te": ("సున్నా", "ఒకటి", "రెండు", "మూడు", "నాలుగు", "ఐదు", "ఆరు", "ఏడు", "ఎనిమిది", "తొమ్మిది"),
        "en": ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"),
    }
    _CODE_LABEL = {"hi": "कोड", "mr": "कोड", "ta": "குறியீடு", "te": "కోడ్", "en": "code"}
    _TOKEN_DIGIT_MAP = {
        **{w: str(i) for words in _DIGIT_WORDS.values() for i, w in enumerate(words)},
        **{str(i): str(i) for i in range(10)},
        "पांच": "5",
    }

    def _normalize_phrase_tokens(text: str) -> list[str]:
        nfc = unicodedata.normalize("NFC", (text or "").casefold())
        nfc = nfc.replace("\u093c", "").replace("\u0901", "\u0902")
        cleaned = "".join(" " if unicodedata.category(ch).startswith(("P", "S")) else ch for ch in nfc)
        tokens: list[str] = []
        for tok in cleaned.split():
            mapped = _TOKEN_DIGIT_MAP.get(tok, tok)
            if mapped.isdigit() and len(mapped) > 1:
                tokens.extend(list(mapped))
            else:
                tokens.append(mapped)
        return tokens

    def consent_phrase_matches(transcript: str, expected_phrase: str, min_overlap: float = 0.60) -> bool:
        got = _normalize_phrase_tokens(transcript)
        exp = _normalize_phrase_tokens(expected_phrase)
        if not got or not exp:
            return False
        exp_digits = [t for t in exp if t.isdigit() and len(t) == 1]
        got_digits = [t for t in got if t.isdigit() and len(t) == 1]
        if exp_digits and got_digits[-len(exp_digits) :] != exp_digits and got_digits != exp_digits:
            return False
        code_words = set(_CODE_LABEL.values())
        exp_words = [t for t in exp if not t.isdigit() and t not in code_words]
        if not exp_words:
            return True
        got_set = set(got)
        return (sum(1 for w in exp_words if w in got_set) / float(len(exp_words))) >= float(min_overlap)

    class ConsentConfig:
        def __init__(self, challenge_ttl_seconds: int = 600) -> None:
            self.challenge_ttl_seconds = challenge_ttl_seconds

    class ConsentManager:
        def __init__(self, storage_dir: str | Path, config: ConsentConfig | None = None) -> None:
            self.storage_dir = Path(storage_dir)
            self.config = config or ConsentConfig()
            self._lock = threading.Lock()
            self._challenges: dict[str, dict[str, Any]] = {}

        def issue_challenge(self, owner_id: str, tenant: str = "default", language: str = "hi") -> dict[str, Any]:
            lang = language if language in _BASE_PHRASES else "en"
            digits = [secrets.randbelow(10) for _ in range(3)]
            digit_words = " ".join(_DIGIT_WORDS[lang][d] for d in digits)
            phrase = f"{_BASE_PHRASES[lang]} {_CODE_LABEL[lang]} {digit_words}"
            cid = str(uuid4())
            now = time.time()
            rec = {
                "challenge_id": cid,
                "owner_id": owner_id,
                "tenant": tenant,
                "language": lang,
                "phrase": phrase,
                "digits": digits,
                "expires_at": now + float(self.config.challenge_ttl_seconds),
            }
            with self._lock:
                self._challenges[cid] = rec
            return dict(rec)

log = logging.getLogger("voiceflow.indicvoice")
router = APIRouter(prefix="/api/voice/indic", tags=["IndicVoice"])

LIMIT = 4 * 1024 * 1024  # 4 MiB max per uploaded clip
MIN_AUDIO_SECONDS = 2.0
MAX_AUDIO_SECONDS = 30.0
ALLOWED_AUDIO_EXTENSIONS = frozenset({".wav", ".webm", ".ogg", ".oga", ".mp3", ".m4a", ".flac"})
_CHALLENGE_RATE_MAX = int(os.getenv("INDIC_CHALLENGE_MAX", "10"))
_CHALLENGE_RATE_WINDOW = int(os.getenv("INDIC_CHALLENGE_WINDOW", "60"))
_ENROLL_RATE_MAX = int(os.getenv("INDIC_ENROLL_MAX", "10"))
_ENROLL_RATE_WINDOW = int(os.getenv("INDIC_ENROLL_WINDOW", "3600"))
EXPERIMENTAL_SETTING_KEY = "indicvoice_experimental_languages"
LANGUAGE_NAMES = {
    "hi": "Hindi",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
}

_CHALLENGE_MGR_LOCK = threading.Lock()
_CHALLENGE_MANAGER: ConsentManager | None = None
_RATE_LOCK = threading.Lock()
_CHALLENGE_RATE: dict[str, list[float]] = {}
_ENROLL_RATE: dict[str, list[float]] = {}
_LAST_RESULT: dict[str, Any] = {"ok": None, "error": None, "elapsed_ms": None, "at": None}


def _check_user_rate_limit(
    bucket: dict[str, list[float]],
    key: str,
    max_attempts: int,
    window_seconds: int,
    label: str,
) -> None:
    now = time.time()
    cutoff = now - float(window_seconds)
    with _RATE_LOCK:
        recent = [t for t in bucket.get(key, []) if t >= cutoff]
        if len(recent) >= max_attempts:
            raise HTTPException(
                429,
                f"Rate limit exceeded for {label} ({max_attempts} per {window_seconds}s).",
                headers={"Retry-After": str(window_seconds)},
            )
        recent.append(now)
        bucket[key] = recent


class IndicVoiceError(RuntimeError):
    """Base IndicVoice integration error."""


class IndicVoiceConsentError(IndicVoiceError):
    """Raised on missing, revoked, invalid consent, or tenant mismatch. NEVER fall back silently."""

    def __init__(self, reason: str, status_code: int = 403) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status_code = int(status_code)


class IndicVoiceUnavailableError(IndicVoiceError):
    """Raised when IndicVoice is unconfigured, timed out, errored, or language is gated."""

    def __init__(self, reason: str, status_code: int = 503) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status_code = int(status_code)


def _get_challenge_manager() -> ConsentManager:
    global _CHALLENGE_MANAGER
    with _CHALLENGE_MGR_LOCK:
        if _CHALLENGE_MANAGER is None:
            tmp_dir = Path(tempfile.gettempdir()) / "voiceflow_indic_challenges"
            _CHALLENGE_MANAGER = ConsentManager(tmp_dir, config=ConsentConfig())
        return _CHALLENGE_MANAGER


def indic_tts_url() -> str:
    return (os.getenv("INDIC_TTS_URL") or "").strip().rstrip("/")


def indic_tts_token() -> str:
    try:
        import secrets_store
        val = secrets_store.get("INDIC_TTS_TOKEN")
        if val:
            return val.strip()
    except Exception:
        pass
    return (os.getenv("INDIC_TTS_TOKEN") or "").strip()


def indic_tts_timeout_ms() -> int:
    raw = (os.getenv("INDIC_TTS_TIMEOUT_MS") or "3000").strip()
    try:
        return max(100, int(raw))
    except ValueError:
        return 3000


def indic_tts_steps(channel: str = "call") -> int:
    override = (os.getenv("INDIC_TTS_STEPS") or "").strip()
    if override:
        try:
            return max(4, min(64, int(override)))
        except ValueError:
            pass
    return 16 if (channel or "").strip().lower() == "whatsapp" else 8


def is_configured() -> bool:
    return bool(indic_tts_url() and indic_tts_token())


def experimental_enabled() -> bool:
    try:
        return db.get_setting(EXPERIMENTAL_SETTING_KEY) == "1"
    except Exception:
        return False


def set_experimental_enabled(enabled: bool) -> bool:
    db.set_setting(EXPERIMENTAL_SETTING_KEY, "1" if enabled else "0")
    return bool(enabled)


def _sign_tenant_header(token: str, tenant_id: str) -> str:
    mac = hmac.new(token.encode("utf-8"), tenant_id.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{tenant_id}:{mac}"


def _auth_headers(tenant_id: str = "default") -> dict[str, str]:
    token = indic_tts_token()
    return {
        "Authorization": f"Bearer {token}",
        "X-Indic-Tenant-Auth": _sign_tenant_header(token, tenant_id or "default"),
    }


def parse_indic_voice_id(vid: str) -> tuple[str, str]:
    """Parse `indic:<tenant>:<voice_id>` or `indic:<voice_id>` into `(tenant, voice_id)`."""
    raw = (vid or "").strip()
    if not raw.startswith("indic:"):
        return "default", raw
    rest = raw[len("indic:") :]
    if ":" in rest:
        t, v = rest.split(":", 1)
        return (t.strip() or "default"), v.strip()
    return "default", rest.strip()


def _normalize_lang(language: str | None) -> str:
    if not language:
        return "hi"
    iso = brain.to_iso_lang(language)
    if iso:
        return iso
    head = str(language).strip().lower().split("-")[0].split("_")[0]
    return head or "hi"


def _attribution_text() -> str:
    p = _INDIC_ROOT / "ATTRIBUTION.md"
    if p.is_file():
        return p.read_text(encoding="utf-8")
    return "IndicVoices-R (AI4Bharat, CC-BY-4.0) & Mozilla Common Voice (CC0-1.0)."


def _fallback_languages_payload() -> dict[str, Any]:
    return {
        "model_status": "unavailable",
        "experimental_enabled": experimental_enabled(),
        "languages": [
            {
                "code": code,
                "name": name,
                "status": "unavailable",
                "wer": None,
                "speaker_cosine": None,
                "reasons": ["service_unconfigured_or_unreachable"],
            }
            for code, name in LANGUAGE_NAMES.items()
        ],
    }


async def get_languages(tenant_id: str = "default") -> dict[str, Any]:
    """Fetch language readiness statuses from `indic-tts` `/v1/languages` cleanly."""
    url = indic_tts_url()
    token = indic_tts_token()
    if not url or not token:
        return _fallback_languages_payload()

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{url}/v1/languages", headers=_auth_headers(tenant_id))
        if resp.status_code >= 400:
            return _fallback_languages_payload()
        data = resp.json()
        if not isinstance(data, dict) or not isinstance(data.get("languages"), list):
            return _fallback_languages_payload()
        data["experimental_enabled"] = experimental_enabled()
        return data
    except Exception as exc:
        log.warning("IndicVoice /v1/languages check failed (%s); treating languages as unavailable", exc.__class__.__name__)
        return _fallback_languages_payload()


async def check_language_allowed(language: str, tenant_id: str = "default") -> str:
    """Ensure target language is `stable`, or `experimental` when explicitly enabled by owner."""
    norm = _normalize_lang(language)
    payload = await get_languages(tenant_id=tenant_id)
    statuses = {
        str(item.get("code", "")).lower(): str(item.get("status", "unavailable")).lower()
        for item in (payload.get("languages") or [])
        if isinstance(item, dict)
    }
    status = statuses.get(norm, "unavailable")
    if status == "stable":
        return "stable"
    if status == "experimental":
        if experimental_enabled():
            return "experimental"
        raise IndicVoiceUnavailableError(
            f"IndicVoice language '{norm}' is experimental and disabled in settings."
        )
    raise IndicVoiceUnavailableError(f"IndicVoice language '{norm}' is unavailable.")


def _record_last_result(ok: bool, error: str | None = None, elapsed_ms: int | None = None) -> None:
    _LAST_RESULT["ok"] = ok
    _LAST_RESULT["error"] = error
    _LAST_RESULT["elapsed_ms"] = elapsed_ms
    _LAST_RESULT["at"] = int(time.time())


async def synthesize(
    text: str,
    language: str,
    voice_id: str,
    tenant_id: str = "default",
    channel: str = "call",
    speed: float = 1.0,
) -> bytes:
    """Synthesize speech via the remote `indic-tts` service.

    Raises:
        IndicVoiceConsentError: revoked/missing consent or tenant mismatch (NEVER fall back).
        IndicVoiceUnavailableError: service/checkpoint unavailable, timeout, rate limit, or gated language.
    """
    t0 = time.perf_counter()
    url = indic_tts_url()
    token = indic_tts_token()
    if not url or not token:
        raise IndicVoiceUnavailableError("IndicVoice service URL or token is not configured.")

    parsed_tenant, raw_voice_id = parse_indic_voice_id(voice_id)
    if voice_id.startswith("indic:") and parsed_tenant != tenant_id:
        raise IndicVoiceConsentError("Tenant mismatch for selected IndicVoice.", status_code=403)
    if not raw_voice_id or raw_voice_id == "default":
        raise IndicVoiceUnavailableError("No consented IndicVoice voice_id selected.")

    norm_lang = _normalize_lang(language)
    await check_language_allowed(norm_lang, tenant_id=tenant_id)

    timeout_sec = max(0.1, indic_tts_timeout_ms() / 1000.0)
    if (channel or "").strip().lower() == "whatsapp":
        timeout_sec = max(timeout_sec, 10.0)

    req_body = {
        "text": (text or "").strip(),
        "language": norm_lang,
        "voice_id": raw_voice_id,
        "speed": float(speed),
        "steps": indic_tts_steps(channel),
    }

    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(
                f"{url}/v1/synthesize",
                headers=_auth_headers(tenant_id),
                json=req_body,
            )
    except httpx.TimeoutException as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        msg = f"IndicVoice timed out after {timeout_sec:.1f}s"
        _record_last_result(False, msg, elapsed)
        raise IndicVoiceUnavailableError(msg) from exc
    except httpx.RequestError as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        msg = f"IndicVoice network error ({exc.__class__.__name__})"
        _record_last_result(False, msg, elapsed)
        raise IndicVoiceUnavailableError(msg) from exc

    elapsed = int((time.perf_counter() - t0) * 1000)
    if resp.status_code in (403, 404):
        detail = resp.text[:200] or "Voice consent missing, revoked, or tenant mismatch."
        try:
            detail = str(resp.json().get("detail") or detail)
        except Exception:
            pass
        _record_last_result(False, detail, elapsed)
        raise IndicVoiceConsentError(detail, status_code=resp.status_code)

    if resp.status_code >= 400:
        detail = resp.text[:200] or f"IndicVoice error HTTP {resp.status_code}"
        try:
            detail = str(resp.json().get("detail") or detail)
        except Exception:
            pass
        _record_last_result(False, detail, elapsed)
        raise IndicVoiceUnavailableError(detail, status_code=resp.status_code)

    _record_last_result(True, None, elapsed)
    return resp.content


def _verify_asr_sync(wav_16k: bytes, language: str) -> str:
    import omnivoice_preview
    return omnivoice_preview._transcribe_consent_local(wav_16k, language)


def _speaker_cosine_self_check(wav_bytes: bytes, ref_bytes: bytes | None) -> float:
    """Compute speaker similarity between consent & ref clip cleanly without external downloads."""
    import wave
    import numpy as np

    def _spectral_fingerprint(raw_wav: bytes) -> np.ndarray:
        with wave.open(io.BytesIO(raw_wav), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
        arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if arr.size < 64:
            return np.zeros(32, dtype=np.float32)
        fft = np.abs(np.fft.rfft(arr[: min(len(arr), 16000 * 5)]))
        bins = np.array_split(fft, 32)
        vec = np.asarray([float(np.mean(b)) for b in bins], dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else vec

    if ref_bytes is None:
        # Single recording serves as both consent and reference
        return 1.0
    v1 = _spectral_fingerprint(wav_bytes)
    v2 = _spectral_fingerprint(ref_bytes)
    denom = float(np.linalg.norm(v1) * np.linalg.norm(v2))
    return float(np.dot(v1, v2) / denom) if denom > 0 else 0.0


def _validate_upload_extension(filename: str | None) -> str:
    """Validate optional client extension against allowlist; never trust client paths."""
    raw_name = (filename or "").strip()
    if not raw_name:
        return ".bin"
    # Extract suffix from basename only; client path components are discarded.
    ext = Path(raw_name).suffix.lower()
    if ext and ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(
            422,
            f"Unsupported audio format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_AUDIO_EXTENSIONS))}.",
        )
    return ext or ".bin"


def _to_wav_16k_mono(
    raw_bytes: bytes,
    filename: str | None = None,
    work_dir: Path | None = None,
) -> tuple[bytes, float]:
    """Safely decode uploaded audio to 16 kHz mono PCM16 WAV with random server filenames."""
    import numpy as np
    import soundfile as sf
    import recording

    if not raw_bytes or len(raw_bytes) < 64:
        raise HTTPException(422, "Uploaded audio file is empty or too short.")

    safe_ext = _validate_upload_extension(filename)

    # 1. Try decoding directly in memory with soundfile (safe libsndfile parser for WAV/FLAC/OGG)
    try:
        data, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32", always_2d=True)
        if sr > 0 and data.shape[0] > 0:
            dur = float(data.shape[0]) / float(sr)
            if dur < MIN_AUDIO_SECONDS:
                raise HTTPException(422, f"Recording too short ({dur:.1f}s < {MIN_AUDIO_SECONDS:.0f}s).")
            if dur > MAX_AUDIO_SECONDS:
                raise HTTPException(422, f"Recording exceeds {MAX_AUDIO_SECONDS:.0f}s limit ({dur:.1f}s).")
            mono = data.mean(axis=1)
            if int(sr) != 16000:
                target_len = max(1, int(round(mono.shape[0] * (16000.0 / float(sr)))))
                x_old = np.linspace(0.0, 1.0, num=mono.shape[0], endpoint=False)
                x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
                mono = np.interp(x_new, x_old, mono).astype(np.float32)
            out_buf = io.BytesIO()
            pcm16 = np.clip(mono, -1.0, 1.0)
            sf.write(out_buf, pcm16, 16000, subtype="PCM_16", format="WAV")
            return out_buf.getvalue(), dur
    except HTTPException:
        raise
    except Exception:
        pass

    # 2. Fallback to ffmpeg inside an isolated temporary directory using random UUID filenames ONLY
    exe = recording.ffmpeg_exe()
    if not exe:
        raise HTTPException(422, "Cannot decode audio format cleanly.")

    own_tmp = work_dir is None
    tmp_path = Path(tempfile.mkdtemp(prefix="indic_upload_")) if own_tmp else work_dir
    try:
        src = tmp_path / f"{uuid4().hex}{safe_ext}"
        dst = tmp_path / f"{uuid4().hex}.wav"
        src.write_bytes(raw_bytes)
        cmd = [
            exe,
            "-y",
            "-i",
            str(src),
            "-t",
            str(MAX_AUDIO_SECONDS + 1.0),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(dst),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
        if proc.returncode != 0 or not dst.is_file():
            raise HTTPException(422, "Cannot decode this audio file. Upload valid WAV, WebM, OGG, MP3, M4A, or FLAC.")
        wav_bytes = dst.read_bytes()
    finally:
        if own_tmp:
            shutil.rmtree(tmp_path, ignore_errors=True)

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
            if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) != (16000, 1, 2):
                raise HTTPException(422, "Expected 16 kHz mono PCM16 audio.")
            dur = reader.getnframes() / 16000.0
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Invalid decoded audio stream.") from exc

    if dur < MIN_AUDIO_SECONDS:
        raise HTTPException(422, f"Recording too short ({dur:.1f}s < {MIN_AUDIO_SECONDS:.0f}s).")
    if dur > MAX_AUDIO_SECONDS:
        raise HTTPException(422, f"Recording exceeds {MAX_AUDIO_SECONDS:.0f}s limit ({dur:.1f}s).")
    return wav_bytes, dur


@router.get("")
async def workspace(tenant: str = Depends(auth.require_strict_principal)) -> dict[str, Any]:
    import voice as _voice
    langs = await get_languages(tenant_id=tenant)
    mgr = _get_challenge_manager()
    voices_list: list[dict[str, Any]] = []
    try:
        res = await voice_core_client.list_voices(provider="indicvoice")
        voices_list = list(res.get("voices") or [])
    except Exception as exc:
        log.debug("voice-core IndicVoice list unavailable: %s", exc.__class__.__name__)

    challenges = {
        code: mgr.issue_challenge(owner_id=tenant, tenant=tenant, language=code)
        for code in LANGUAGE_NAMES
    }
    return {
        "configured": is_configured(),
        "model_status": langs.get("model_status", "unavailable"),
        "experimental_enabled": experimental_enabled(),
        "selected_voice": _voice.voice_id(),
        "languages": langs.get("languages", []),
        "challenges": {
            code: {"challenge_id": c["challenge_id"], "phrase": c["phrase"]}
            for code, c in challenges.items()
        },
        "voices": voices_list,
        "notice": "Cloned voices are synthetic and require explicit consent from the speaker.",
        "attribution": _attribution_text(),
    }


@router.post("/challenge")
async def issue_challenge(
    language: str = Body("hi", embed=True),
    tenant: str = Depends(auth.require_strict_principal),
) -> dict[str, Any]:
    _check_user_rate_limit(
        _CHALLENGE_RATE,
        tenant,
        _CHALLENGE_RATE_MAX,
        _CHALLENGE_RATE_WINDOW,
        "consent challenge",
    )
    lang = _normalize_lang(language)
    if lang not in LANGUAGE_NAMES and lang != "en":
        lang = "hi"
    mgr = _get_challenge_manager()
    rec = mgr.issue_challenge(owner_id=tenant, tenant=tenant, language=lang)
    return {
        "challenge_id": rec["challenge_id"],
        "language": rec["language"],
        "phrase": rec["phrase"],
        "expires_at": rec["expires_at"],
    }


@router.put("/experimental")
def toggle_experimental(
    enabled: bool = Body(..., embed=True),
    tenant: str = Depends(auth.require_strict_principal),
) -> dict[str, Any]:
    _ = tenant
    val = set_experimental_enabled(bool(enabled))
    return {"experimental_enabled": val}


@router.post("/enroll", status_code=201)
async def enroll(
    name: str = Form(..., min_length=1, max_length=80),
    language: str = Form("hi"),
    challenge_id: str = Form(...),
    recording: UploadFile = File(...),
    ref_audio: UploadFile | None = File(default=None),
    tenant: str = Depends(auth.require_strict_principal),
) -> dict[str, Any]:
    _check_user_rate_limit(
        _ENROLL_RATE,
        tenant,
        _ENROLL_RATE_MAX,
        _ENROLL_RATE_WINDOW,
        "voice enrollment",
    )
    mgr = _get_challenge_manager()
    with mgr._lock:
        challenge = mgr._challenges.get(challenge_id)
    now = time.time()
    lang = _normalize_lang(language)
    if (
        not challenge
        or challenge["owner_id"] != tenant
        or challenge["tenant"] != tenant
        or challenge["language"] != lang
    ):
        raise HTTPException(422, "Invalid or mismatched consent challenge.")
    if now > float(challenge["expires_at"]):
        raise HTTPException(422, "Consent challenge expired. Request a new phrase.")

    tmp_dir = Path(tempfile.mkdtemp(prefix="indic_enroll_"))
    try:
        consent_raw = await read_bounded(recording, LIMIT)
        wav_16k, _seconds = _to_wav_16k_mono(
            consent_raw,
            filename=recording.filename,
            work_dir=tmp_dir,
        )

        try:
            heard = await asyncio.to_thread(_verify_asr_sync, wav_16k, lang)
        except Exception as exc:
            raise HTTPException(503, f"Consent ASR verification unavailable: {exc.__class__.__name__}") from exc

        if not consent_phrase_matches(heard, challenge["phrase"]):
            raise HTTPException(
                422,
                f"Recording did not match issued consent phrase and OTP (heard: {heard[:80]!r}).",
            )

        ref_wav_16k = wav_16k
        if ref_audio is not None:
            ref_raw = await read_bounded(ref_audio, LIMIT)
            ref_wav_16k, _ref_sec = _to_wav_16k_mono(
                ref_raw,
                filename=ref_audio.filename,
                work_dir=tmp_dir,
            )
            cos = _speaker_cosine_self_check(wav_16k, ref_wav_16k)
            if cos < 0.65:
                raise HTTPException(
                    422,
                    f"Speaker mismatch between consent and reference sample (score={cos:.2f}).",
                )
        else:
            cos = 1.0

        exp_words = challenge["phrase"].split()
        got_words = (heard or "").split()
        wer_est = (
            min(1.0, abs(len(exp_words) - len(got_words)) / float(max(len(exp_words), 1)))
            if exp_words
            else 0.0
        )

        consent_payload = {
            "text": challenge["phrase"],
            "accepted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "consent_verified": True,
            "speaker_cosine": round(float(cos), 4),
            "wer_score": round(float(wer_est), 4),
            "language": lang,
        }
        try:
            enrolled = await voice_core_client.enroll_indic_voice(
                owner_id=tenant,
                name=name.strip(),
                sample_wav_bytes=ref_wav_16k,
                consent_wav_bytes=wav_16k,
                consent_json_dict=consent_payload,
            )
        except Exception as exc:
            raise HTTPException(503, f"Could not store consented voice in voice-core: {exc}") from exc

        with mgr._lock:
            mgr._challenges.pop(challenge_id, None)

        return enrolled
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@router.post("/{voice_id}/preview")
async def preview(
    voice_id: str,
    text: str = Body(..., embed=True),
    language: str = Body("hi", embed=True),
    steps: int | None = Body(None, embed=True),
    tenant: str = Depends(auth.require_strict_principal),
) -> Response:
    if not (text or "").strip():
        raise HTTPException(422, "Enter preview text.")
    try:
        wav = await synthesize(
            text=text.strip(),
            language=language,
            voice_id=f"indic:{tenant}:{voice_id}",
            tenant_id=tenant,
            channel="whatsapp",
        )
    except IndicVoiceConsentError as err:
        raise HTTPException(err.status_code, err.reason) from err
    except IndicVoiceUnavailableError as err:
        raise HTTPException(err.status_code, err.reason) from err
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/{voice_id}/revoke")
@router.delete("/{voice_id}")
async def revoke_or_delete(
    voice_id: str,
    tenant: str = Depends(auth.require_strict_principal),
) -> dict[str, Any]:
    try:
        res = await voice_core_client.delete_voice(voice_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(404, "Voice not found.") from exc
        raise HTTPException(503, f"voice-core revoke failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(503, f"voice-core unavailable: {exc}") from exc

    import voice as _voice
    _voice.on_voice_removed(f"indic:{tenant}:{voice_id}")
    _voice.on_voice_removed(f"indic:{voice_id}")
    return res

