"""Kaggle GPU OmniVoice inference server (DEV ONLY - CC-BY-NC weights).

Run inside your Kaggle GPU (T4 x2) notebook after installing:
  pip install -q omnivoice==0.2.1 transformers==5.3.0 fastapi uvicorn python-multipart soundfile
Expose via ngrok / cloudflared and set in local backend/.env:
  ALLOW_EXTERNAL_OMNIVOICE_KAGGLE=true
  OMNIVOICE_KAGGLE_URL=https://<your-tunnel-url>
  OMNIVOICE_KAGGLE_TOKEN=<your-random-secret>
"""
from __future__ import annotations

import hmac
import io
import os
import threading
from pathlib import Path

import soundfile as sf
import torch
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Response, UploadFile
from omnivoice import OmniVoice, VoiceClonePrompt
from pydantic import BaseModel, Field

TOKEN = os.environ.get("OMNIVOICE_KAGGLE_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("Set OMNIVOICE_KAGGLE_TOKEN before starting the Kaggle OmniVoice server.")

STORE = Path(os.environ.get("OMNIVOICE_KAGGLE_STORE", "/tmp/omnivoice_prompts"))
STORE.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="VoiceFlow Kaggle OmniVoice GPU Worker (DEV ONLY)")
_lock = threading.Lock()
_device = "cuda:0" if torch.cuda.is_available() else "cpu"
_dtype = torch.float16 if _device.startswith("cuda") else torch.float32
_model = OmniVoice.from_pretrained("k2-fsa/OmniVoice", device_map=_device, dtype=_dtype)


def _require_token(x_omnivoice_token: str = Header(default="")) -> None:
    if not x_omnivoice_token or not hmac.compare_digest(x_omnivoice_token, TOKEN):
        raise HTTPException(401, "Invalid X-OmniVoice-Token")


@app.get("/health")
def health():
    return {"status": "ok", "device": _device, "model": "k2-fsa/OmniVoice"}


@app.post("/enroll", dependencies=[Depends(_require_token)])
async def enroll(
    voice_id: str = Form(...),
    ref_text: str = Form(...),
    audio: UploadFile = File(...),
):
    raw = await audio.read(8 * 1024 * 1024)
    wav_path = STORE / f"{voice_id}.wav"
    pt_path = STORE / f"{voice_id}.pt"
    wav_path.write_bytes(raw)
    with _lock:
        prompt = _model.create_voice_clone_prompt(
            ref_audio=str(wav_path),
            ref_text=ref_text,
            preprocess_prompt=True,
        )
        prompt.save(str(pt_path))
    return {"status": "enrolled", "voice_id": voice_id}


class PreviewReq(BaseModel):
    voice_id: str
    text: str = Field(min_length=1, max_length=240)
    language: str | None = None


@app.post("/preview", dependencies=[Depends(_require_token)])
def preview(req: PreviewReq):
    pt_path = STORE / f"{req.voice_id}.pt"
    if not pt_path.is_file():
        raise HTTPException(404, "Voice not enrolled on Kaggle worker")
    with _lock:
        prompt = VoiceClonePrompt.load(str(pt_path))
        wav = _model.generate(
            text=req.text,
            language=req.language,
            voice_clone_prompt=prompt,
            normalize_text=False,
        )[0]
    buf = io.BytesIO()
    sf.write(buf, wav, _model.sampling_rate, format="WAV", subtype="PCM_16")
    return Response(buf.getvalue(), media_type="audio/wav")


@app.delete("/voices/{voice_id}", dependencies=[Depends(_require_token)])
def delete_voice(voice_id: str):
    for ext in (".wav", ".pt"):
        (STORE / f"{voice_id}{ext}").unlink(missing_ok=True)
    return {"status": "purged"}

