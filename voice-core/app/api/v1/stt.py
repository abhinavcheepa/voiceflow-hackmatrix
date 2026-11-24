import httpx
import uuid
from typing import Optional
from fastapi import APIRouter, File, UploadFile, Form, Header, Request, HTTPException, status
from pydantic import BaseModel
from app.core.audio import convert_to_wav_16k_mono
from app.core.exceptions import ProviderUnavailable
from app.providers.stt_whisper import FasterWhisperSTTProvider
from app.storage.database import async_session
from app.storage.models import ProviderCall
from app.config import settings
from app.core.auth import get_current_tenant_id

router = APIRouter(tags=["STT"])
stt_provider = FasterWhisperSTTProvider()


class STTURLRequest(BaseModel):
    audio_url: str
    language: Optional[str] = "auto"
    prompt: Optional[str] = None


@router.post("/stt")
async def transcribe(
    request: Request,
    file: Optional[UploadFile] = File(None),
    audio_url: Optional[str] = Form(None),
    language: Optional[str] = Form("auto"),
    prompt: Optional[str] = Form(None),
):
    tenant_id = get_current_tenant_id(request)
    audio_bytes: bytes = b""

    if file:
        audio_bytes = await file.read()
    elif audio_url:
        # Validate SSRF: Only allow http/https
        if not audio_url.startswith(("http://", "https://")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid audio_url protocol. Must be http or https."
            )
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(audio_url)
                if resp.status_code != 200:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Failed to fetch audio from URL: status {resp.status_code}"
                    )
                audio_bytes = resp.content
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Network error downloading audio_url: {str(e)}"
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either 'file' or 'audio_url' must be provided."
        )

    # Size limit validation
    if len(audio_bytes) > settings.STT_MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Audio payload exceeds maximum size limit of {settings.STT_MAX_AUDIO_BYTES} bytes."
        )

    if len(audio_bytes) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty audio data provided."
        )

    # Convert to 16kHz mono PCM WAV via ffmpeg
    wav_16k = convert_to_wav_16k_mono(audio_bytes)

    # Transcribe via faster-whisper adapter
    try:
        result = await stt_provider.transcribe(wav_16k, language=language, prompt=prompt)
    except ProviderUnavailable as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Speech-to-text service unavailable: {str(e)}"
        )

    # Telemetry logging to provider_calls
    try:
        async with async_session() as session:
            call_rec = ProviderCall(
                id=f"call_{uuid.uuid4().hex[:12]}",
                tenant_id=tenant_id,
                call_type="stt",
                provider_name="mock" if result.is_mock else result.provider,
                latency_ms=result.latency_ms,
                input_units=int(result.duration_seconds),
                cost_inr=0.0,
                success=True,
                is_mock=result.is_mock
            )
            session.add(call_rec)
            await session.commit()
    except Exception:
        pass

    return result

