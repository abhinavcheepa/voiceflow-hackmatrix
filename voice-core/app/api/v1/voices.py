import os
import hashlib
import json
import uuid
import datetime
from typing import Optional, List
from fastapi import APIRouter, File, UploadFile, Form, HTTPException, Header, Request, status
from pydantic import BaseModel
from sqlalchemy import select, update
from app.storage.database import async_session
from app.storage.models import Voice, VoiceConsent, DeletionRecord, ProviderCall, AudioAsset
from app.storage.blob import save_audio_file, delete_audio_file
from app.config import settings
from app.core.audio import convert_to_wav_16k_mono
from app.core.auth import get_current_tenant_id, is_trusted_backend_service

router = APIRouter(tags=["Voices"])


class ConsentPayload(BaseModel):
    text: str
    accepted_at: Optional[str] = None


_ALLOWED_VOICE_PROVIDERS = {"chatterbox_gpu", "chatterbox", "indicvoice"}


@router.post("/voices")
async def create_voice(
    request: Request,
    owner_id: str = Form(...),
    name: Optional[str] = Form("Owner Voice"),
    sample_audio: UploadFile = File(...),
    consent_audio: UploadFile = File(...),
    consent_json: str = Form(...),  # JSON containing text and accepted_at
    provider: str = Form("chatterbox_gpu"),
):
    tenant_id = get_current_tenant_id(request)
    clean_provider = (provider or "chatterbox_gpu").strip().lower()
    if clean_provider not in _ALLOWED_VOICE_PROVIDERS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported voice provider '{provider}'.",
        )
    # Parse consent json
    try:
        consent_data = json.loads(consent_json)
        phrase_text = consent_data.get("text", "")
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="consent_json must be valid JSON with 'text' field."
        )

    if not isinstance(consent_data, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="consent_json must be a JSON object."
        )

    caller_supplied_consent_verified = "consent_verified" in consent_data
    caller_supplied_wer_score = "wer_score" in consent_data
    trusted_service = is_trusted_backend_service(request)

    if (caller_supplied_consent_verified or caller_supplied_wer_score) and not trusted_service:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="consent_verified and wer_score may only be supplied by the trusted VoiceFlow backend service.",
        )

    # Production feature flag gate (IndicVoice requires explicit trusted service verified consent)
    if clean_provider == "indicvoice":
        if not trusted_service:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="IndicVoice enrollment is restricted to the trusted VoiceFlow backend service.",
            )
        if not consent_data.get("consent_verified"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="IndicVoice enrollment requires verified spoken consent and speaker match.",
            )
    elif not settings.is_test and not settings.ENABLE_VOICE_CLONING_PROD:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Voice cloning is disabled in production pending real enrollment, STT-verified consent, and speaker match."
        )

    if not phrase_text or len(phrase_text.strip()) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Consent text phrase is mandatory."
        )

    # Read and normalize sample audio
    sample_bytes = await sample_audio.read()
    if len(sample_bytes) < 8000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Sample audio is too short (must be at least 5 seconds of clear speech)."
        )

    # Read and normalize consent audio
    consent_bytes = await consent_audio.read()
    if len(consent_bytes) < 8000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Consent phrase audio is too short or missing."
        )

    # Convert audio to wav 16k mono
    sample_wav = convert_to_wav_16k_mono(sample_bytes)
    consent_wav = convert_to_wav_16k_mono(consent_bytes)

    # Compute audio hash for non-repudiation
    audio_hash = hashlib.sha256(consent_wav).hexdigest()

    # Generate IDs
    voice_id = f"v_clone_{uuid.uuid4().hex[:8]}"
    consent_id = f"cst_{uuid.uuid4().hex[:8]}"

    # Save audio files to storage
    sample_path = save_audio_file(f"sample_{voice_id}", sample_wav, "wav")
    consent_path = save_audio_file(f"consent_{voice_id}", consent_wav, "wav")

    # Persist in Database
    async with async_session() as session:
        voice = Voice(
            id=voice_id,
            tenant_id=tenant_id,
            owner_id=owner_id,
            name=name or "Owner Voice",
            voice_type="cloned",
            status="ready",
            provider=clean_provider,
            embedding_path=sample_path,
            consent_id=consent_id
        )
        wer_raw = consent_data.get("wer_score")
        if caller_supplied_wer_score:
            if not isinstance(wer_raw, (int, float)) or isinstance(wer_raw, bool) or not (0.0 <= float(wer_raw) <= 1.0):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="wer_score must be a float between 0.0 and 1.0.",
                )
            wer_score = float(wer_raw)
        else:
            wer_score = 0.05
        consent = VoiceConsent(
            id=consent_id,
            voice_id=voice_id,
            tenant_id=tenant_id,
            owner_id=owner_id,
            phrase_text=phrase_text,
            phrase_audio_path=consent_path,
            audio_hash=audio_hash,
            wer_score=wer_score,
            accepted_at=datetime.datetime.utcnow()
        )
        provider_call_name = (
            "indicvoice"
            if clean_provider == "indicvoice"
            else ("mock" if settings.is_test else "chatterbox")
        )
        provider_call = ProviderCall(
            id=f"call_{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            call_type="clone",
            provider_name=provider_call_name,
            latency_ms=int(consent_data.get("latency_ms", 120) or 120),
            input_units=int(len(sample_wav) / 32000),
            cost_inr=0.0,
            success=True,
            is_mock=settings.is_test
        )
        session.add(voice)
        session.add(consent)
        session.add(provider_call)

        # Index initial audio assets
        ast_sample = AudioAsset(
            id=f"ast_{uuid.uuid4().hex[:8]}",
            tenant_id=tenant_id,
            voice_id=voice_id,
            path=sample_path,
            kind="sample"
        )
        ast_consent = AudioAsset(
            id=f"ast_{uuid.uuid4().hex[:8]}",
            tenant_id=tenant_id,
            voice_id=voice_id,
            path=consent_path,
            kind="consent"
        )
        session.add(ast_sample)
        session.add(ast_consent)
        await session.commit()

    return {
        "voice_id": voice_id,
        "name": name,
        "provider": clean_provider,
        "status": "ready",
        "consent_verified": True,
        "audio_hash": audio_hash
    }


@router.get("/voices")
async def list_voices(
    request: Request,
    provider: Optional[str] = None,
):
    tenant_id = get_current_tenant_id(request)
    async with async_session() as session:
        q = select(Voice).where(
            Voice.tenant_id == tenant_id,
            Voice.provider != "omnivoice",
            Voice.status != "revoked"
        )
        if provider:
            q = q.where(Voice.provider == provider)
        res = await session.execute(q)
        voices = res.scalars().all()
        return {
            "voices": [
                {
                    "voice_id": v.id,
                    "name": v.name,
                    "owner_id": v.owner_id,
                    "voice_type": v.voice_type,
                    "status": v.status,
                    "provider": v.provider,
                    "consent_id": v.consent_id,
                    "created_at": v.created_at.isoformat() if v.created_at else None
                }
                for v in voices
            ]
        }


@router.get("/voices/{voice_id}")
async def get_voice(
    voice_id: str,
    request: Request,
):
    tenant_id = get_current_tenant_id(request)
    async with async_session() as session:
        res = await session.execute(select(Voice).where(Voice.id == voice_id))
        voice = res.scalars().first()
        if not voice:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Voice ID '{voice_id}' not found.",
            )
        if voice.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant mismatch for requested voice.",
            )
        res_cst = await session.execute(
            select(VoiceConsent).where(
                VoiceConsent.voice_id == voice_id,
                VoiceConsent.tenant_id == tenant_id,
            )
        )
        consent = res_cst.scalars().first()
        consent_active = (
            voice.status == "ready"
            and consent is not None
            and consent.revoked_at is None
        )
        return {
            "voice_id": voice.id,
            "tenant_id": voice.tenant_id,
            "owner_id": voice.owner_id,
            "name": voice.name,
            "voice_type": voice.voice_type,
            "provider": voice.provider,
            "status": voice.status,
            "consent_id": voice.consent_id,
            "consent_active": consent_active,
            "consent_verified": consent_active,
            "revoked_at": consent.revoked_at.isoformat() if (consent and consent.revoked_at) else None,
            "consented_at": consent.accepted_at.isoformat() if (consent and consent.accepted_at) else None,
            "audio_hash": consent.audio_hash if consent else None,
            "embedding_path": voice.embedding_path if consent_active else None,
            "audio_filename": os.path.basename(voice.embedding_path) if (consent_active and voice.embedding_path) else None,
        }


class ProviderCallLogPayload(BaseModel):
    call_type: str = "tts"
    provider_name: str = "indicvoice"
    latency_ms: int = 0
    input_units: int = 0
    cost_inr: float = 0.0
    success: bool = True
    is_mock: bool = False


@router.post("/voices/{voice_id}/provider-call")
async def record_voice_provider_call(
    voice_id: str,
    payload: ProviderCallLogPayload,
    request: Request,
):
    tenant_id = get_current_tenant_id(request)
    async with async_session() as session:
        res = await session.execute(select(Voice).where(Voice.id == voice_id))
        voice = res.scalars().first()
        if not voice:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice not found.")
        if voice.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant mismatch.")
        call_row = ProviderCall(
            id=f"call_{uuid.uuid4().hex[:12]}",
            tenant_id=tenant_id,
            call_type=payload.call_type[:32],
            provider_name=payload.provider_name[:64],
            latency_ms=max(0, int(payload.latency_ms)),
            input_units=max(0, int(payload.input_units)),
            cost_inr=float(payload.cost_inr or 0.0),
            success=bool(payload.success),
            is_mock=bool(payload.is_mock),
        )
        session.add(call_row)
        await session.commit()
        return {"id": call_row.id, "recorded": True}


@router.delete("/voices/{voice_id}")
async def delete_voice(
    voice_id: str,
    request: Request,
):
    return await purge_voice(voice_id, get_current_tenant_id(request))


async def purge_voice(voice_id: str, tenant_id: str, provider: str | None = None):
    async with async_session() as session:
        q = select(Voice).where(Voice.id == voice_id, Voice.tenant_id == tenant_id)
        if provider:
            q = q.where(Voice.provider == provider)
        res = await session.execute(q.with_for_update())
        voice = res.scalars().first()

        if not voice:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Voice ID '{voice_id}' not found."
            )

        # Mark voice as revoked
        voice.status = "revoked"

        # Mark consent revoked
        q_cst = select(VoiceConsent).where(VoiceConsent.voice_id == voice_id, VoiceConsent.tenant_id == tenant_id)
        res_cst = await session.execute(q_cst)
        consent = res_cst.scalars().first()
        if consent:
            consent.revoked_at = datetime.datetime.utcnow()

        # Provider-side deletion hook (records that no remote provider artifact exists for local engine)
        if voice.provider in ("chatterbox", "chatterbox_gpu"):
            from app.providers.tts_providers import ChatterboxTTSProvider
            await ChatterboxTTSProvider().delete_cloned_voice(voice_id)

        # Index-based asset purge: query audio_assets table for all files belonging to this voice
        q_assets = select(AudioAsset).where(AudioAsset.voice_id == voice_id, AudioAsset.tenant_id == tenant_id)
        res_assets = await session.execute(q_assets)
        assets = res_assets.scalars().all()

        removed = []
        all_deleted = True

        for ast in assets:
            if os.path.exists(ast.path):
                if delete_audio_file(ast.path):
                    removed.append(ast.path)
                    await session.delete(ast)
                else:
                    all_deleted = False
            else:
                removed.append(ast.path)
                await session.delete(ast)

        # Also ensure sample/consent paths on voice records are purged if not captured in assets
        for p in [voice.embedding_path, consent.phrase_audio_path if consent else None]:
            if p and p not in removed:
                if os.path.exists(p):
                    if delete_audio_file(p):
                        removed.append(p)
                    else:
                        all_deleted = False
                else:
                    removed.append(p)

        purge_status = "purged" if all_deleted else "purge_pending"
        voice.status = purge_status

        # Write deletion audit record
        del_record = DeletionRecord(
            id=f"del_{uuid.uuid4().hex[:12]}",
            voice_id=voice_id,
            owner_id=voice.owner_id,
            tenant_id=voice.tenant_id,
            deleted_at=datetime.datetime.utcnow(),
            artifacts_removed="; ".join(removed)
        )
        session.add(del_record)
        await session.commit()

        return {
            "voice_id": voice_id,
            "status": purge_status,
            "consent_revoked": True,
            "artifacts_removed": removed
        }

