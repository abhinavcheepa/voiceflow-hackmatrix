import uuid
from typing import Optional
from fastapi import APIRouter, HTTPException, Header, Request, status
from pydantic import BaseModel
from app.providers.tts_base import TTSConfig
from app.core.exceptions import AllProvidersUnavailable, ProviderUnavailable
from app.providers.tts_router import TTSRouter
from app.storage.blob import save_audio_file
from app.storage.database import async_session
from app.storage.models import Voice, VoiceConsent
from app.core.auth import get_current_tenant_id
from sqlalchemy import select

router = APIRouter(tags=["TTS"])
tts_router = TTSRouter()


class TTSRequestPayload(BaseModel):
    voice_id: str
    text: str
    language: Optional[str] = "hi"
    format: Optional[str] = "ogg_opus"  # ogg_opus, wav, mp3
    sample_rate: Optional[int] = 24000


class TTSResponsePayload(BaseModel):
    audio_url: str
    duration_seconds: float
    format: str
    provider: str
    latency_ms: int


@router.post("/tts", response_model=TTSResponsePayload)
async def synthesize(
    payload: TTSRequestPayload,
    request: Request,
):
    tenant_id = get_current_tenant_id(request)
    if not payload.text or len(payload.text.strip()) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text payload cannot be empty."
        )

    allowed_providers = None
    voice_map = None
    # Enforce consent gate via DB columns (voices.consent_id, status) rather than id string prefix
    async with async_session() as session:
        q = select(Voice).where(Voice.id == payload.voice_id, Voice.tenant_id == tenant_id)
        res = await session.execute(q)
        voice_record = res.scalars().first()

        # If it's a registered cloned voice, require valid consent_id and non-revoked status
        if voice_record:
            if voice_record.provider == "omnivoice":
                raise HTTPException(403, "This voice is available only through the non-commercial preview.")
            if voice_record.voice_type == "cloned":
                if not voice_record.consent_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Voice clone has no associated consent_id. Synthesis denied."
                    )
                if voice_record.status == "revoked":
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Consent for this voice clone was revoked. Synthesis denied."
                    )
                # Verify that the consent row actually exists and is active in voice_consents
                q_cst = select(VoiceConsent).where(
                    VoiceConsent.id == voice_record.consent_id,
                    VoiceConsent.revoked_at.is_(None)
                )
                res_cst = await session.execute(q_cst)
                consent_row = res_cst.scalars().first()
                if not consent_row:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Voice clone consent record missing or revoked. Synthesis denied."
                    )
                # Hard policy: A cloned voice may ONLY be synthesized by providers where it is provisioned!
                # Never fallback to another provider without explicit new consent.
                prov = "chatterbox_gpu" if voice_record.provider in ("chatterbox", "chatterbox_gpu") else voice_record.provider
                allowed_providers = [prov]
                voice_map = {prov: voice_record.id}
        else:
            # Stock voice: query stock_voice_mappings table
            from app.storage.models import StockVoiceMapping
            q_stock = select(StockVoiceMapping).where(
                StockVoiceMapping.voice_id == payload.voice_id,
                StockVoiceMapping.is_active == True
            )
            res_stock = await session.execute(q_stock)
            stock_maps = res_stock.scalars().all()
            if not stock_maps:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Voice ID '{payload.voice_id}' not found."
                )
            allowed_providers = [m.provider_name for m in stock_maps]
            voice_map = {m.provider_name: m.provider_voice_id for m in stock_maps}

    config = TTSConfig(
        voice_id=payload.voice_id,
        text=payload.text,
        language=payload.language or "hi",
        format=payload.format or "ogg_opus",
        sample_rate=payload.sample_rate or 24000
    )

    try:
        tts_result = await tts_router.route_synthesis(
            config,
            tenant_id=tenant_id,
            allowed_providers=allowed_providers,
            voice_map=voice_map
        )
    except (AllProvidersUnavailable, ProviderUnavailable) as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Speech synthesis service unavailable: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"TTS synthesis failure across all providers: {str(e)}"
        )

    # Persist the audio file
    file_id = f"tts_{uuid.uuid4().hex[:12]}"
    ext = "ogg" if config.format == "ogg_opus" else config.format
    file_path = save_audio_file(file_id, tts_result.audio_bytes, extension=ext)

    # Record AudioAsset in database for purge indexing
    from app.storage.models import AudioAsset
    async with async_session() as session:
        asset = AudioAsset(
            id=f"ast_{uuid.uuid4().hex[:8]}",
            tenant_id=tenant_id,
            voice_id=payload.voice_id,
            path=file_path,
            kind="cache_tts"
        )
        session.add(asset)
        await session.commit()

    # URL accessible via endpoint
    audio_url = f"/v1/audio/{file_id}.{ext}"

    return TTSResponsePayload(
        audio_url=audio_url,
        duration_seconds=tts_result.duration_seconds,
        format=tts_result.format,
        provider=tts_result.provider,
        latency_ms=tts_result.latency_ms
    )

