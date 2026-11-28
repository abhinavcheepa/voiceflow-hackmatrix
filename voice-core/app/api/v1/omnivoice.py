import hashlib
from importlib.util import find_spec
from pathlib import Path
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.v1.voices import purge_voice
from app.config import settings
from app.core.auth import get_current_tenant_id
from app.providers import omnivoice_preview as engine
from app.storage.database import async_session
from app.storage.models import ProviderCall, Voice, VoiceConsent

router = APIRouter(prefix="/omnivoice", tags=["OmniVoice previews"])
LIMIT = 4 * 1024 * 1024
ConsentLanguage = Literal["hi", "en"]


def unavailable_reason():
    if settings.APP_ENV.lower() not in {"development", "test"} or not settings.ENABLE_OMNIVOICE_PREVIEW:
        return "Enable ENABLE_OMNIVOICE_PREVIEW in a non-commercial development instance."
    if find_spec("omnivoice") is None:
        return "Install the optional OmniVoice runtime in voice-core."
    return None


@router.get("")
async def workspace(request: Request):
    tenant = get_current_tenant_id(request)
    async with async_session() as db:
        voices = (await db.scalars(select(Voice).where(
            Voice.tenant_id == tenant, Voice.provider == "omnivoice",
            Voice.status.in_(["ready", "purge_pending"]),
        ).order_by(Voice.created_at.desc()))).all()
    return {"unavailable": unavailable_reason(), "phrases": engine.PHRASES,
            "preview_languages": engine.PREVIEW_LANGUAGES,
            "voices": [{"id": v.id, "name": v.name, "status": v.status} for v in voices]}


@router.post("", status_code=201)
async def enroll(request: Request, name: str = Form(..., min_length=1, max_length=80),
                 language: ConsentLanguage = Form(...), recording: UploadFile = File(...)):
    tenant = get_current_tenant_id(request)
    if reason := unavailable_reason():
        raise HTTPException(403, reason)
    if not name.strip():
        raise HTTPException(422, "Enter a name for this voice.")
    raw = await recording.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise HTTPException(413, "Recording exceeds the 4 MB limit.")
    voice_id, consent_id = str(uuid4()), str(uuid4())
    private = Path(settings.LOCAL_STORAGE_DIR).resolve() / "omnivoice-private"
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    sample, prompt = private / f"{voice_id}.wav", private / f"{voice_id}.pt"
    started = time.monotonic()
    try:
        wav, seconds = await run_in_threadpool(engine.enroll, raw, language, sample, prompt)
        async with async_session() as db:
            db.add_all([
                Voice(id=voice_id, tenant_id=tenant, owner_id=tenant, name=name.strip(),
                      provider="omnivoice", voice_type="cloned", status="ready",
                      consent_id=consent_id, embedding_path=str(prompt)),
                VoiceConsent(id=consent_id, tenant_id=tenant, owner_id=tenant, voice_id=voice_id,
                             phrase_text=engine.PHRASES[language], phrase_audio_path=str(sample),
                             audio_hash=hashlib.sha256(wav).hexdigest(), wer_score=0),
                ProviderCall(id=str(uuid4()), tenant_id=tenant, call_type="clone",
                             provider_name="omnivoice", latency_ms=int((time.monotonic()-started)*1000),
                             input_units=round(seconds), success=True, is_mock=False),
            ])
            await db.commit()
    except BaseException:
        sample.unlink(missing_ok=True)
        prompt.unlink(missing_ok=True)
        raise
    return {"id": voice_id, "name": name.strip(), "status": "ready"}


class Preview(BaseModel):
    text: str = Field(min_length=1, max_length=240)
    language: str = Field(default="hi", min_length=2, max_length=3)


@router.post("/{voice_id}/preview")
async def preview(voice_id: UUID, payload: Preview, request: Request):
    tenant = get_current_tenant_id(request)
    if payload.language not in engine.PREVIEW_LANGUAGES:
        raise HTTPException(422, "Choose a supported OmniVoice preview language.")
    if reason := unavailable_reason():
        raise HTTPException(403, reason)
    if not payload.text.strip():
        raise HTTPException(422, "Enter preview text.")
    async with async_session() as db:
        voice = await db.scalar(select(Voice).where(
            Voice.id == str(voice_id), Voice.tenant_id == tenant, Voice.provider == "omnivoice",
        ).with_for_update())
        if not voice:
            raise HTTPException(404, "Voice not found.")
        consent = await db.scalar(select(VoiceConsent.id).where(
            VoiceConsent.id == voice.consent_id, VoiceConsent.voice_id == voice.id,
            VoiceConsent.tenant_id == tenant, VoiceConsent.revoked_at.is_(None),
        ))
        if voice.status != "ready" or not consent:
            raise HTTPException(403, "This voice has no active preview consent.")
        audio = await run_in_threadpool(engine.preview, voice.embedding_path,
                                        payload.text.strip(), payload.language)
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/{voice_id}")
async def remove(voice_id: UUID, request: Request):
    result = await purge_voice(str(voice_id), get_current_tenant_id(request), provider="omnivoice")
    return {"status": result["status"]}
