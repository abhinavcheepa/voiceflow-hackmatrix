"""Local, consented OmniVoice voice cloning & preview workspace (runs directly in backend)."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
import wave
from importlib.util import find_spec
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

import auth
import brain
import recording
from upload_security import read_bounded

router = APIRouter(prefix="/api/voice/omnivoice", tags=["OmniVoice"])
log = logging.getLogger("voiceflow.omnivoice")

LIMIT = 4 * 1024 * 1024
ConsentLanguage = Literal["hi", "en"]

PHRASES = {
    "hi": "यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है",
    "en": "This is my voice and I agree to use it for this preview",
}

_LANGS_PATH = Path(__file__).with_name("omnivoice_languages.json")
PREVIEW_LANGUAGES: dict[str, str] = (
    json.loads(_LANGS_PATH.read_text(encoding="utf-8")) if _LANGS_PATH.is_file() else {"hi": "Hindi", "en": "English"}
)

_SAFE_TENANT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_lock = threading.Lock()
_model = None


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


def unavailable_reason() -> str | None:
    env = (os.getenv("ENV") or os.getenv("APP_ENV") or "development").strip().lower()
    if env in {"production", "prod"}:
        return "OmniVoice (CC-BY-NC) is disabled in production."
    if find_spec("omnivoice") is None:
        return "OmniVoice package is not installed in the backend environment."
    return None


def _words(text: str) -> str:
    normalized = unicodedata.normalize("NFD", (text or "").casefold())
    return " ".join(
        "".join(" " if unicodedata.category(c).startswith("P") else c for c in normalized).split()
    )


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


def _convert_to_wav_16k_mono(raw: bytes, max_seconds: float = 12.1) -> tuple[bytes, float]:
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
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
            str(dst),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
        if proc.returncode != 0 or not dst.is_file():
            raise HTTPException(422, "Cannot decode this recording. Try a WAV or WebM file.")
        wav = dst.read_bytes()
    with wave.open(io.BytesIO(wav)) as reader:
        if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) != (16000, 1, 2):
            raise HTTPException(422, "Expected 16 kHz mono PCM audio.")
        seconds = reader.getnframes() / 16000.0
    return wav, seconds


def _enroll_sync(wav: bytes, ref_text: str, sample_path: Path, prompt_path: Path) -> None:
    with _lock:
        sample_path.write_bytes(wav)
        prompt = _engine().create_voice_clone_prompt(
            ref_audio=str(sample_path),
            ref_text=ref_text,
            preprocess_prompt=True,
        )
        prompt.save(str(prompt_path))


def _preview_sync(prompt_path: Path, text: str, language: str) -> bytes:
    with _lock:
        import soundfile
        from omnivoice import VoiceClonePrompt

        engine = _engine()
        prompt = VoiceClonePrompt.load(str(prompt_path))
        audio = engine.generate(
            text=text,
            language=language,
            voice_clone_prompt=prompt,
            normalize_text=False,
        )[0]
        if not len(audio):
            raise ValueError("Empty synthesis")
        output = io.BytesIO()
        soundfile.write(output, audio, engine.sampling_rate, format="WAV", subtype="PCM_16")
        return output.getvalue()


@router.get("")
async def workspace(tenant: str = Depends(auth.require_principal)):
    folder = _private_dir(tenant)
    voices = []
    for meta_file in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            item = json.loads(meta_file.read_text(encoding="utf-8"))
            if (folder / f"{item['id']}.pt").is_file():
                voices.append({"id": item["id"], "name": item["name"], "status": "ready", "language": item.get("language", "hi")})
        except Exception:
            continue
    return {
        "unavailable": unavailable_reason(),
        "phrases": PHRASES,
        "preview_languages": PREVIEW_LANGUAGES,
        "voices": voices,
    }


@router.post("", status_code=201)
async def enroll(
    name: str = Form(..., min_length=1, max_length=80),
    language: ConsentLanguage = Form(...),
    recording_file: UploadFile = File(..., alias="recording"),
    tenant: str = Depends(auth.require_principal),
):
    if reason := unavailable_reason():
        raise HTTPException(403, reason)
    if not name.strip():
        raise HTTPException(422, "Enter a name for this voice.")
    content = await read_bounded(recording_file, LIMIT)
    wav, seconds = _convert_to_wav_16k_mono(content, max_seconds=12.1)
    if not 3.0 <= seconds <= 12.1:
        raise HTTPException(422, "Record between 3 and 12 seconds of clear speech.")

    # Verify consent phrase if STT is configured; otherwise fall back to displayed phrase
    ref_text = PHRASES[language]
    try:
        transcript = await brain.transcribe(wav, "consent.wav", language_hint=language)
        if transcript and _words(transcript) != _words(PHRASES[language]):
            raise HTTPException(422, "The recording must contain the displayed consent phrase. Please try again.")
        if transcript:
            ref_text = transcript
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Consent STT check skipped (%s); using displayed phrase as ref_text", exc)

    voice_id = str(uuid4())
    folder = _private_dir(tenant)
    sample_path = folder / f"{voice_id}.wav"
    prompt_path = folder / f"{voice_id}.pt"
    meta_path = folder / f"{voice_id}.json"

    try:
        await asyncio.to_thread(_enroll_sync, wav, ref_text, sample_path, prompt_path)
        meta_path.write_text(
            json.dumps({
                "id": voice_id,
                "name": name.strip(),
                "language": language,
                "created_at": int(time.time()),
            }),
            encoding="utf-8",
        )
    except HTTPException:
        sample_path.unlink(missing_ok=True)
        prompt_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        sample_path.unlink(missing_ok=True)
        prompt_path.unlink(missing_ok=True)
        log.exception("OmniVoice enrollment failed")
        raise HTTPException(503, f"OmniVoice could not create the clone: {exc}") from exc

    return {"id": voice_id, "name": name.strip(), "status": "ready"}


class Preview(BaseModel):
    text: str = Field(min_length=1, max_length=240)
    language: str = Field(default="hi", min_length=2, max_length=10)


@router.post("/{voice_id}/preview")
async def preview(
    voice_id: UUID,
    payload: Preview,
    tenant: str = Depends(auth.require_principal),
):
    if reason := unavailable_reason():
        raise HTTPException(403, reason)
    if payload.language not in PREVIEW_LANGUAGES:
        raise HTTPException(422, "Choose a supported OmniVoice preview language.")
    if not payload.text.strip():
        raise HTTPException(422, "Enter preview text.")

    folder = _private_dir(tenant)
    prompt_path = folder / f"{voice_id}.pt"
    if not prompt_path.is_file():
        raise HTTPException(404, "Voice not found.")

    try:
        audio = await asyncio.to_thread(_preview_sync, prompt_path, payload.text.strip(), payload.language)
    except Exception as exc:
        log.exception("OmniVoice preview failed")
        raise HTTPException(503, f"OmniVoice could not generate a preview: {exc}") from exc

    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/{voice_id}")
async def remove(
    voice_id: UUID,
    tenant: str = Depends(auth.require_principal),
):
    folder = _private_dir(tenant)
    for ext in (".wav", ".pt", ".json"):
        (folder / f"{voice_id}{ext}").unlink(missing_ok=True)
    return {"status": "purged"}
