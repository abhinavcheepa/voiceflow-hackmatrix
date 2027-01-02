"""Local, consented OmniVoice voice cloning & preview workspace (runs directly in backend)."""
from __future__ import annotations

import asyncio
import gc
import hashlib
import io
import json
import logging
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
import unicodedata
import wave
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
import httpx
from pydantic import BaseModel, Field

from app.security import auth
from app.ai import brain
from app.speech import recording
from app.security.upload_security import read_bounded

router = APIRouter(prefix="/api/voice/omnivoice", tags=["OmniVoice"])
log = logging.getLogger("voiceflow.omnivoice")

LIMIT = 4 * 1024 * 1024
ConsentLanguage = Literal["hi", "en"]

PHRASES = {
    "hi": "यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है",
    "en": "This is my voice and I agree to use it for this preview",
}

_LANGS_PATH = Path(__file__).with_name("omnivoice_languages.json")
PREVIEW_LANGUAGES: dict[str, str] = {
    "hinglish": "Hinglish (Code-switched Hindi/English)",
    **({"hi": "Hindi", "en": "English"} if not _LANGS_PATH.is_file() else json.loads(_LANGS_PATH.read_text(encoding="utf-8"))),
}

_SAFE_TENANT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_lock = threading.Lock()
_model = None
_CHALLENGES: dict[str, dict] = {}
_PROMPT_CACHE: dict[str, object] = {}
_CHALLENGE_TTL_SECONDS = 600
_CHALLENGE_MAX_ATTEMPTS = int(os.getenv("OMNIVOICE_CHALLENGE_MAX", "10"))
_CHALLENGE_WINDOW_SECONDS = int(os.getenv("OMNIVOICE_CHALLENGE_WINDOW", "60"))
_CHALLENGE_RATE: dict[str, list[float]] = {}

last_result: dict[str, object] = {
    "ok": None,
    "error": None,
    "elapsed_ms": None,
    "at": None,
}


class OmniVoiceError(RuntimeError):
    """Domain error raised during OmniVoice live synthesis or preview."""

    def __init__(self, reason: str, kind: str = "failed"):
        super().__init__(reason)
        self.reason = reason
        self.kind = kind  # revoked | missing | unavailable | failed


def _record_result(ok: bool, error: str | None = None, elapsed_ms: int | None = None) -> None:
    last_result["ok"] = ok
    last_result["error"] = error
    last_result["elapsed_ms"] = elapsed_ms
    last_result["at"] = datetime.now(timezone.utc).isoformat()


def _normalize_omni_language(language: str | None) -> str:
    raw = (language or "hi").strip()
    low = raw.lower()
    if raw in PREVIEW_LANGUAGES:
        return raw
    if low in PREVIEW_LANGUAGES:
        return low
    if low in ("hindi", "hi-in"):
        return "hi"
    if low in ("english", "en-in", "en-us"):
        return "en"
    if low in ("hinglish",):
        return "hinglish"
    head = low.split("-")[0].split("_")[0]
    if head in PREVIEW_LANGUAGES:
        return head
    return "hi"


def is_voice_usable(tenant: str, voice_id: str) -> tuple[bool, str | None]:
    """Return (True, None) if voice exists and is not revoked; else (False, reason)."""
    if not _SAFE_TENANT.match(tenant or ""):
        return False, "Invalid tenant scope."
    try:
        UUID(str(voice_id))
    except Exception:
        return False, "Invalid OmniVoice id."
    folder = _private_dir(tenant)
    meta_path = folder / f"{voice_id}.json"
    prompt_path = folder / f"{voice_id}.pt"
    if not meta_path.is_file():
        return False, "Voice not found."
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return False, "Voice metadata unreadable."
    if meta.get("revoked_at"):
        return False, "Consent for this voice has been revoked."
    if not prompt_path.is_file():
        return False, "Voice not found."
    return True, None


def _check_challenge_rate_limit(request: Request, tenant: str) -> None:
    ip = request.client.host if request.client else "unknown"
    key = f"{ip}:{tenant}"
    now = time.time()
    cutoff = now - _CHALLENGE_WINDOW_SECONDS
    with _lock:
        recent = [t for t in _CHALLENGE_RATE.get(key, []) if t >= cutoff]
        if len(recent) >= _CHALLENGE_MAX_ATTEMPTS:
            raise HTTPException(
                429,
                "Too many consent challenge requests. Try again shortly.",
                headers={"Retry-After": str(_CHALLENGE_WINDOW_SECONDS)},
            )
        recent.append(now)
        _CHALLENGE_RATE[key] = recent


_DIGIT_WORDS_EN = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_DIGIT_WORDS_HI = ("शून्य", "एक", "दो", "तीन", "चार", "पांच", "छह", "सात", "आठ", "नौ")


def _issue_challenge(tenant: str, language: str) -> dict:
    digits = [secrets.randbelow(10) for _ in range(3)]
    if language == "hi":
        code = " ".join(_DIGIT_WORDS_HI[d] for d in digits)
        phrase = f"{PHRASES['hi']} कोड {code}"
    else:
        code = " ".join(_DIGIT_WORDS_EN[d] for d in digits)
        phrase = f"{PHRASES['en']} code {code}"
    cid = str(uuid4())
    now = time.time()
    rec = {
        "challenge_id": cid,
        "tenant": tenant,
        "language": language,
        "phrase": phrase,
        "expires_at": int(now + _CHALLENGE_TTL_SECONDS),
    }
    with _lock:
        # Prune expired challenges
        for k in [k for k, v in _CHALLENGES.items() if v["expires_at"] < now]:
            _CHALLENGES.pop(k, None)
        _CHALLENGES[cid] = rec
    return rec


def _peek_challenge(challenge_id: str, tenant: str, language: str) -> str:
    now = time.time()
    with _lock:
        rec = _CHALLENGES.get(challenge_id)
        if not rec or rec["tenant"] != tenant or rec["language"] != language:
            raise HTTPException(422, "Invalid or mismatched consent challenge. Click Retry or refresh the page.")
        if rec["expires_at"] < now:
            _CHALLENGES.pop(challenge_id, None)
            raise HTTPException(422, "Consent challenge expired. Refresh the page for a new phrase.")
        return rec["phrase"]


def _consume_challenge(challenge_id: str) -> None:
    with _lock:
        _CHALLENGES.pop(challenge_id, None)


def _default_model_path() -> str:
    env_model = os.getenv("OMNIVOICE_MODEL", "").strip()
    if env_model:
        return env_model
    local_qa = Path(tempfile.gettempdir()) / "voiceflow-omni-qa-model"
    if (local_qa / "model.safetensors").is_file():
        return str(local_qa)
    return "k2-fsa/OmniVoice"


def _private_dir(tenant_id: str) -> Path:
    safe_tenant = tenant_id if _SAFE_TENANT.match(tenant_id or "") else "default"
    base = Path(os.getenv("OMNIVOICE_STORAGE_DIR") or (Path(recording.REC_DIR) / "omnivoice-private")).resolve()
    target = (base / safe_tenant).resolve()
    if base not in target.parents and target != base:
        raise HTTPException(400, "Invalid tenant scope")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _kaggle_config() -> tuple[bool, str, str]:
    enabled = os.getenv("ALLOW_EXTERNAL_OMNIVOICE_KAGGLE", "false").strip().lower() in ("true", "1", "yes")
    url = os.getenv("OMNIVOICE_KAGGLE_URL", "").strip().rstrip("/")
    token = os.getenv("OMNIVOICE_KAGGLE_TOKEN", "").strip()
    return (enabled and bool(url)), url, token


def unavailable_reason() -> str | None:
    env = (os.getenv("ENV") or os.getenv("APP_ENV") or "production").strip().lower()
    if env in {"production", "prod"}:
        return "OmniVoice (CC-BY-NC) is disabled in production."
    k_enabled, _, _ = _kaggle_config()
    if not k_enabled and find_spec("omnivoice") is None:
        return "OmniVoice package is not installed locally and ALLOW_EXTERNAL_OMNIVOICE_KAGGLE is disabled."
    return None


_WORD_TO_DIGIT = {
    **{w: str(i) for i, w in enumerate(_DIGIT_WORDS_EN)},
    **{w: str(i) for i, w in enumerate(_DIGIT_WORDS_HI)},
    "पाँच": "5", "पाच": "5", "छे": "6", "छः": "6", "छ": "6", "शुन्य": "0",
    "shunya": "0", "ek": "1", "do": "2", "teen": "3", "char": "4",
    "paanch": "5", "panch": "5", "chhe": "6", "che": "6", "saat": "7", "sat": "7",
    "aath": "8", "ath": "8", "nau": "9", "no": "9",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
    "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
}

_LOCAL_DIGIT_HINTS = {
    "hi": "कोड शून्य एक दो तीन चार पांच पाँच छह सात आठ नौ।",
    "en": "code zero one two three four five six seven eight nine.",
}

_COMPOUND_DIGIT_KEYS = sorted(
    (k for k in _WORD_TO_DIGIT if not k.isdigit() and len(k) >= 2),
    key=len,
    reverse=True,
)
_COMPOUND_DIGIT_RE = re.compile(
    r"^(?:" + "|".join(re.escape(k) for k in _COMPOUND_DIGIT_KEYS) + r")+$"
)
_COMPOUND_PART_RE = re.compile(
    "|".join(re.escape(k) for k in _COMPOUND_DIGIT_KEYS)
)


def _split_digit_token(tok: str) -> list[str]:
    """Split concatenated digit words like 'पांचतीन' only if the entire token consists of digit words."""
    if tok in _WORD_TO_DIGIT:
        mapped = _WORD_TO_DIGIT[tok]
        return list(mapped) if mapped.isdigit() and len(mapped) > 1 else [mapped]
    if _COMPOUND_DIGIT_RE.fullmatch(tok):
        return [_WORD_TO_DIGIT[p] for p in _COMPOUND_PART_RE.findall(tok)]
    if tok.isdigit() and len(tok) > 1:
        return list(tok)
    return [tok]


def _words(text: str) -> str:
    # Normalize NFD/NFC, strip Devanagari nuqta (\u093c) & map chandrabindu (\u0901) -> anusvara (\u0902)
    s = unicodedata.normalize("NFC", (text or "").casefold())
    s = s.replace("\u093c", "").replace("\u0901", "\u0902")
    cleaned = "".join(" " if unicodedata.category(c).startswith(("P", "S")) else c for c in s)
    tokens: list[str] = []
    for tok in cleaned.split():
        tokens.extend(_split_digit_token(tok))
    return " ".join(tokens)


def _consent_matches(transcript: str, expected_phrase: str) -> bool:
    got_tokens = _words(transcript).split()
    exp_tokens = _words(expected_phrase).split()
    if not got_tokens or not exp_tokens:
        return False
    exp_digits = [t for t in exp_tokens if t.isdigit() and len(t) == 1]
    got_digits = [t for t in got_tokens if t.isdigit() and len(t) == 1]
    if exp_digits and got_digits[-len(exp_digits):] != exp_digits and got_digits != exp_digits:
        return False
    exp_words = [t for t in exp_tokens if not t.isdigit() and t not in ("code", "कोड")]
    got_set = set(got_tokens)
    overlap = sum(1 for w in exp_words if w in got_set) / max(len(exp_words), 1)
    # Require >=50% consent phrase overlap (or >=2 words when digits match) so Whisper Hindi quirks don't false-reject
    return overlap >= 0.50 or (bool(exp_digits) and sum(1 for w in exp_words if w in got_set) >= 2)


def _engine():
    global _model
    if _model is None:
        import torch
        from omnivoice import OmniVoice

        device = os.getenv("OMNIVOICE_DEVICE", "cpu").strip() or "cpu"
        model_id = _default_model_path()
        log.info("Loading OmniVoice model from %s on %s", model_id, device)
        _model = OmniVoice.from_pretrained(
            model_id,
            device_map=device,
            dtype=torch.float32 if device == "cpu" else torch.float16,
        )
    return _model


def _convert_to_wav_16k_mono(raw: bytes, max_seconds: float = 12.1, sample_rate: int = 16000) -> tuple[bytes, float]:
    exe = recording.ffmpeg_exe()
    if not exe:
        raise HTTPException(503, "ffmpeg is required to process voice recordings.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "input.bin"
        dst = Path(tmp) / "output.wav"
        src.write_bytes(raw)
        cmd = [
            exe, "-y", "-i", str(src),
            "-t", str(max_seconds),
            "-ar", str(sample_rate), "-ac", "1", "-c:a", "pcm_s16le",
            str(dst),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
        if proc.returncode != 0 or not dst.is_file():
            raise HTTPException(422, "Cannot decode this recording. Try a WAV or WebM file.")
        wav = dst.read_bytes()
    with wave.open(io.BytesIO(wav)) as reader:
        if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) != (sample_rate, 1, 2):
            raise HTTPException(422, f"Expected {sample_rate} Hz mono PCM audio.")
        seconds = reader.getnframes() / float(sample_rate)
    return wav, seconds


def _consent_prompt_hint(language: str) -> str:
    base = PHRASES.get(language, PHRASES["en"])
    hint = _LOCAL_DIGIT_HINTS.get(language, "")
    return f"{base} {hint}".strip()


def _transcribe_consent_local(wav_16k: bytes, language: str) -> str:
    """Transcribe consent clip using local faster-whisper without strict call-turn logprob drops."""
    # If tests monkeypatched brain._transcribe_local, honor that directly
    if getattr(brain._transcribe_local, "__module__", "") != brain.__name__:
        try:
            return brain._transcribe_local(wav_16k, vocab=(PHRASES[language] if language == "hi" else ""), language=language)
        except TypeError:
            return brain._transcribe_local(wav_16k, language=language)

    model = brain._load_local()
    prompt = _consent_prompt_hint(language)
    segments, _ = model.transcribe(
        io.BytesIO(wav_16k),
        beam_size=5,
        temperature=0.0,
        language=language,
        vad_filter=False,
        initial_prompt=prompt,
    )
    return " ".join(s.text.strip() for s in segments if getattr(s, "text", "").strip()).strip()


async def _transcribe_consent(wav_16k: bytes, language: str) -> str:
    """Transcribe spoken consent using configured multilingual STT, falling back to local faster-whisper."""
    if getattr(brain._transcribe_local, "__module__", "") != brain.__name__:
        return await asyncio.to_thread(_transcribe_consent_local, wav_16k, language)

    if brain._allow_external_stt_runtime():
        try:
            vocab = _consent_prompt_hint(language)
            text, status, _ = await brain.transcribe_detailed(
                wav_16k,
                filename="consent.wav",
                vocab=vocab,
                language=language,
                fallback_language="en" if language == "en" else "hi",
            )
            if status == "valid" and (text or "").strip():
                return text.strip()
        except Exception as exc:
            log.warning("External consent STT failed (%s); falling back to local whisper", type(exc).__name__)

    return await asyncio.to_thread(_transcribe_consent_local, wav_16k, language)


def _enroll_sync(wav_24k: bytes, ref_text: str, sample_path: Path, prompt_path: Path) -> None:
    with _lock:
        sample_path.write_bytes(wav_24k)
        prompt = _engine().create_voice_clone_prompt(
            ref_audio=str(sample_path),
            ref_text=ref_text,
            preprocess_prompt=True,
        )
        prompt.save(str(prompt_path))


def _preview_sync(prompt_path: Path, text: str, language: str) -> bytes:
    if not _lock.acquire(timeout=1.0):
        raise OmniVoiceError(
            "OmniVoice synthesis engine is busy with an active CPU job; falling back.",
            "unavailable",
        )
    try:
        import soundfile
        from omnivoice import VoiceClonePrompt

        engine = _engine()
        key = str(prompt_path)
        prompt = _PROMPT_CACHE.get(key)
        if prompt is None:
            prompt = VoiceClonePrompt.load(key)
            _PROMPT_CACHE[key] = prompt
        gen_lang = None if language == "hinglish" else language
        audio = engine.generate(
            text=text,
            language=gen_lang,
            voice_clone_prompt=prompt,
            normalize_text=False,
        )[0]
        if not len(audio):
            raise ValueError("Empty synthesis")
        output = io.BytesIO()
        soundfile.write(output, audio, engine.sampling_rate, format="WAV", subtype="PCM_16")
        return output.getvalue()
    finally:
        _lock.release()


async def _kaggle_request(method: str, path: str, **kwargs) -> httpx.Response:
    enabled, base_url, token = _kaggle_config()
    if not enabled:
        raise HTTPException(503, "Kaggle OmniVoice GPU worker is not enabled.")
    headers = dict(kwargs.pop("headers", {}) or {})
    if token:
        headers["X-OmniVoice-Token"] = token
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
            resp = await client.request(method, f"{base_url}{path}", headers=headers, **kwargs)
    except httpx.RequestError as exc:
        raise HTTPException(503, f"Cannot reach Kaggle OmniVoice GPU worker: {exc}") from exc
    if resp.is_error:
        raise HTTPException(resp.status_code, f"Kaggle OmniVoice worker error: {resp.text[:200]}")
    return resp


def _purge_voice_files(folder: Path, voice_id: str) -> None:
    key = str(folder / f"{voice_id}.pt")
    with _lock:
        _PROMPT_CACHE.pop(key, None)
    for ext in (".wav", ".pt", ".json"):
        (folder / f"{voice_id}{ext}").unlink(missing_ok=True)
    for preview_file in folder.glob(f"{voice_id}_preview_*.wav"):
        preview_file.unlink(missing_ok=True)
    gc.collect()


class ChallengeRequest(BaseModel):
    language: ConsentLanguage = "en"


@router.post("/challenge")
async def create_challenge(
    payload: ChallengeRequest,
    request: Request,
    tenant: str = Depends(auth.require_strict_principal),
):
    _check_challenge_rate_limit(request, tenant)
    return _issue_challenge(tenant, payload.language)


@router.get("")
async def workspace(tenant: str = Depends(auth.require_strict_principal)):
    from app.core import db as _db
    from app.speech import voice as _voice

    safe_tenant = tenant if _SAFE_TENANT.match(tenant or "") else "default"
    folder = _private_dir(tenant)
    voices = []
    for meta_file in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            item = json.loads(meta_file.read_text(encoding="utf-8"))
            status = "revoked" if item.get("revoked_at") else ("ready" if (folder / f"{item['id']}.pt").is_file() else "purged")
            if status in ("ready", "revoked"):
                lat_raw = _db.get_setting(f"omni_latency_ms:{item['id']}")
                voices.append({
                    "id": item["id"],
                    "name": item["name"],
                    "status": status,
                    "language": item.get("language", "hi"),
                    "consented_at": item.get("consented_at"),
                    "audio_hash": item.get("audio_hash"),
                    "latency_ms": int(lat_raw) if lat_raw and str(lat_raw).isdigit() else None,
                })
        except Exception:
            continue
    ch_hi = _issue_challenge(tenant, "hi")
    ch_en = _issue_challenge(tenant, "en")
    k_enabled, _, _ = _kaggle_config()
    return {
        "unavailable": unavailable_reason(),
        "mode": "kaggle_gpu" if k_enabled else "local_cpu",
        "tenant": safe_tenant,
        "live_calls": _db.get_setting("omni_live_calls") == "1",
        "selected_voice": _voice.voice_id(),
        "phrases": {"hi": ch_hi["phrase"], "en": ch_en["phrase"]},
        "challenges": {"hi": ch_hi["challenge_id"], "en": ch_en["challenge_id"]},
        "preview_languages": PREVIEW_LANGUAGES,
        "voices": voices,
    }


@router.post("", status_code=201)
async def enroll(
    request: Request,
    name: str = Form(..., min_length=1, max_length=80),
    language: ConsentLanguage = Form(...),
    challenge_id: str = Form(...),
    recording_file: UploadFile = File(..., alias="recording"),
    ref_audio: UploadFile | None = File(default=None),
    reference_audio: UploadFile | None = File(default=None),
    tenant: str = Depends(auth.require_strict_principal),
):
    if reason := unavailable_reason():
        raise HTTPException(403, reason)
    if ref_audio is not None or reference_audio is not None:
        raise HTTPException(422, "Separate reference audio is not permitted; the consent recording itself is the reference.")
    if not name.strip():
        raise HTTPException(422, "Enter a name for this voice.")
    expected_phrase = _peek_challenge(challenge_id, tenant, language)
    content = await read_bounded(recording_file, LIMIT)
    wav_16k, seconds = _convert_to_wav_16k_mono(content, max_seconds=12.1, sample_rate=16000)
    if not 3.0 <= seconds <= 12.1:
        raise HTTPException(422, "Record between 3 and 12 seconds of clear speech.")

    try:
        ref_text = await _transcribe_consent(wav_16k, language)
    except Exception as exc:
        log.exception("Local consent transcription failed")
        raise HTTPException(503, "The local consent transcription model is unavailable. Please retry.") from exc
    if not _consent_matches(ref_text, expected_phrase):
        lang_label = "Hindi" if language == "hi" else "English"
        raise HTTPException(
            422,
            f"The recording must contain the server-issued {lang_label} consent phrase (heard: {ref_text[:80]!r}). Please try again.",
        )

    wav_24k, _ = _convert_to_wav_16k_mono(content, max_seconds=12.1, sample_rate=24000)
    voice_id = str(uuid4())
    folder = _private_dir(tenant)
    sample_path = folder / f"{voice_id}.wav"
    prompt_path = folder / f"{voice_id}.pt"
    meta_path = folder / f"{voice_id}.json"
    audio_hash = hashlib.sha256(wav_24k).hexdigest()
    consented_at = datetime.now(timezone.utc).isoformat()
    k_enabled, _, _ = _kaggle_config()

    try:
        if k_enabled:
            sample_path.write_bytes(wav_24k)
            await _kaggle_request(
                "POST",
                "/enroll",
                data={"voice_id": voice_id, "ref_text": ref_text},
                files={"audio": ("ref.wav", wav_24k, "audio/wav")},
            )
            prompt_path.write_bytes(b"kaggle_gpu_remote")
        else:
            await asyncio.to_thread(_enroll_sync, wav_24k, ref_text, sample_path, prompt_path)
        meta_path.write_text(
            json.dumps({
                "id": voice_id,
                "name": name.strip(),
                "language": language,
                "backend": "kaggle_gpu" if k_enabled else "local_cpu",
                "consent_phrase": expected_phrase,
                "audio_hash": audio_hash,
                "consented_at": consented_at,
                "revoked_at": None,
                "created_at": int(time.time()),
            }),
            encoding="utf-8",
        )
        _consume_challenge(challenge_id)
    except HTTPException:
        _purge_voice_files(folder, voice_id)
        raise
    except Exception as exc:
        _purge_voice_files(folder, voice_id)
        log.exception("OmniVoice enrollment failed")
        raise HTTPException(503, f"OmniVoice could not create the clone: {exc}") from exc

    return {
        "id": voice_id,
        "name": name.strip(),
        "status": "ready",
        "audio_hash": audio_hash,
        "consented_at": consented_at,
    }


class Preview(BaseModel):
    text: str = Field(min_length=1, max_length=240)
    language: str = Field(default="hi", min_length=2, max_length=10)


async def synthesize_voice(tenant: str, voice_id: str, text: str, language: str = "hi") -> bytes:
    """Generate WAV audio for an enrolled, unrevoked OmniVoice id. Raises OmniVoiceError."""
    t0 = time.perf_counter()
    if reason := unavailable_reason():
        _record_result(False, reason, int((time.perf_counter() - t0) * 1000))
        raise OmniVoiceError(reason, "unavailable")

    safe_text = (text or "").strip()
    if not safe_text:
        reason = "Empty text passed to OmniVoice."
        _record_result(False, reason, int((time.perf_counter() - t0) * 1000))
        raise OmniVoiceError(reason, "failed")

    folder = _private_dir(tenant)
    meta_path = folder / f"{voice_id}.json"
    prompt_path = folder / f"{voice_id}.pt"
    if not meta_path.is_file():
        _record_result(False, "Voice not found.", int((time.perf_counter() - t0) * 1000))
        raise OmniVoiceError("Voice not found.", "missing")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:
        reason = f"Voice metadata unreadable: {exc}"
        _record_result(False, reason, int((time.perf_counter() - t0) * 1000))
        raise OmniVoiceError(reason, "missing") from exc
    if meta.get("revoked_at"):
        reason = "Consent for this voice has been revoked."
        _record_result(False, reason, int((time.perf_counter() - t0) * 1000))
        raise OmniVoiceError(reason, "revoked")
    if not prompt_path.is_file():
        _record_result(False, "Voice not found.", int((time.perf_counter() - t0) * 1000))
        raise OmniVoiceError("Voice not found.", "missing")

    norm_lang = _normalize_omni_language(language)
    try:
        k_enabled, _, _ = _kaggle_config()
        if k_enabled and meta.get("backend") == "kaggle_gpu":
            gen_lang = None if norm_lang == "hinglish" else norm_lang
            resp = await _kaggle_request(
                "POST",
                "/preview",
                json={"voice_id": str(voice_id), "text": safe_text, "language": gen_lang},
            )
            audio = resp.content
        else:
            audio = await asyncio.to_thread(_preview_sync, prompt_path, safe_text, norm_lang)
    except HTTPException as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        _record_result(False, str(exc.detail), elapsed)
        kind = "unavailable" if exc.status_code == 503 else "failed"
        raise OmniVoiceError(str(exc.detail), kind) from exc
    except Exception as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        _record_result(False, f"{type(exc).__name__}: {exc}"[:200], elapsed)
        log.exception("OmniVoice synthesis failed")
        raise OmniVoiceError(f"{exc}", "failed") from exc

    elapsed = int((time.perf_counter() - t0) * 1000)
    _record_result(True, None, elapsed)
    return audio


@router.post("/{voice_id}/preview")
async def preview(
    voice_id: UUID,
    payload: Preview,
    tenant: str = Depends(auth.require_strict_principal),
):
    if reason := unavailable_reason():
        raise HTTPException(403, reason)
    if payload.language not in PREVIEW_LANGUAGES:
        raise HTTPException(422, "Choose a supported OmniVoice preview language.")
    if not payload.text.strip():
        raise HTTPException(422, "Enter preview text.")

    try:
        audio = await synthesize_voice(tenant, str(voice_id), payload.text.strip(), payload.language)
    except OmniVoiceError as err:
        if err.kind in ("unavailable", "revoked"):
            raise HTTPException(403, err.reason) from err
        if err.kind == "missing":
            raise HTTPException(404, err.reason) from err
        raise HTTPException(503, f"OmniVoice could not generate a preview: {err.reason}") from err

    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/{voice_id}/revoke")
async def revoke(
    voice_id: UUID,
    tenant: str = Depends(auth.require_strict_principal),
):
    folder = _private_dir(tenant)
    meta_path = folder / f"{voice_id}.json"
    if not meta_path.is_file():
        raise HTTPException(404, "Voice not found.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["revoked_at"] = datetime.now(timezone.utc).isoformat()
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    key = str(folder / f"{voice_id}.pt")
    with _lock:
        _PROMPT_CACHE.pop(key, None)
    (folder / f"{voice_id}.wav").unlink(missing_ok=True)
    (folder / f"{voice_id}.pt").unlink(missing_ok=True)
    for preview_file in folder.glob(f"{voice_id}_preview_*.wav"):
        preview_file.unlink(missing_ok=True)
    gc.collect()
    k_enabled, _, _ = _kaggle_config()
    if k_enabled and meta.get("backend") == "kaggle_gpu":
        try:
            await _kaggle_request("DELETE", f"/voices/{voice_id}")
        except Exception as exc:
            log.warning("Remote Kaggle voice delete skipped: %s", exc)
    from app.speech import voice as _voice
    _voice.on_voice_removed(f"omni:{tenant}:{voice_id}")
    return {"status": "revoked", "revoked_at": meta["revoked_at"]}


def list_usable_voices(tenant: str = "default") -> list[dict]:
    """Return active, non-revoked OmniVoice profiles for a tenant without scanning metadata outside module."""
    if not _SAFE_TENANT.match(tenant or "") or unavailable_reason() is not None:
        return []
    folder = _private_dir(tenant)
    items: list[dict] = []
    for meta_path in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        vid = str(meta.get("id") or "")
        if not vid or meta.get("revoked_at") or not (folder / f"{vid}.pt").is_file():
            continue
        items.append({
            "id": f"omni:{tenant}:{vid}",
            "name": f"{meta.get('name', 'Cloned Voice')} (OmniVoice)",
            "language": "hi",
            "description": "Cloned voice · OmniVoice (WebCall, WhatsApp & Agents)",
        })
    return items


@router.delete("/{voice_id}")
async def remove(
    voice_id: UUID,
    tenant: str = Depends(auth.require_strict_principal),
):
    folder = _private_dir(tenant)
    k_enabled, _, _ = _kaggle_config()
    if k_enabled:
        try:
            await _kaggle_request("DELETE", f"/voices/{voice_id}")
        except Exception as exc:
            log.warning("Remote Kaggle voice purge skipped: %s", exc)
    _purge_voice_files(folder, str(voice_id))
    from app.speech import voice as _voice
    _voice.on_voice_removed(f"omni:{tenant}:{voice_id}")
    return {"status": "purged"}
