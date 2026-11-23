import logging
import uuid
from typing import List, Tuple, Optional
from app.providers.tts_base import TTSProvider, TTSConfig, TTSResult
from app.core.exceptions import ProviderUnavailable, AllProvidersUnavailable
from app.providers.tts_providers import (
    ChatterboxTTSProvider,
    SarvamTTSProvider,
    ElevenLabsTTSProvider
)
from app.core.circuit_breaker import CircuitBreaker
from app.storage.database import async_session
from app.storage.models import ProviderCall

logger = logging.getLogger("voice_core.tts_router")


class TTSRouter:
    def __init__(self):
        self.chatterbox = ChatterboxTTSProvider()
        self.sarvam = SarvamTTSProvider()
        self.elevenlabs = ElevenLabsTTSProvider()

        self.breakers = {
            self.chatterbox.name: CircuitBreaker(self.chatterbox.name),
            self.sarvam.name: CircuitBreaker(self.sarvam.name),
            self.elevenlabs.name: CircuitBreaker(self.elevenlabs.name),
        }

    async def _log_call(
        self,
        tenant_id: str,
        provider_name: str,
        latency_ms: int,
        input_units: int,
        success: bool,
        error_code: str = None,
        is_mock: bool = False
    ):
        try:
            async with async_session() as session:
                call_record = ProviderCall(
                    id=f"call_{uuid.uuid4().hex[:12]}",
                    tenant_id=tenant_id,
                    call_type="tts",
                    provider_name="mock" if is_mock else provider_name,
                    latency_ms=latency_ms,
                    input_units=input_units,
                    cost_inr=0.0 if is_mock else (0.05 if "sarvam" in provider_name else (0.20 if "eleven" in provider_name else 0.0)),
                    success=success,
                    is_mock=is_mock,
                    error_code=error_code
                )
                session.add(call_record)
                await session.commit()
        except Exception as e:
            logger.warning(f"Failed to record provider telemetry: {e}")

    async def route_synthesis(
        self,
        config: TTSConfig,
        tenant_id: str = "default",
        allowed_providers: Optional[List[str]] = None,
        voice_map: Optional[dict[str, str]] = None,
    ) -> TTSResult:
        all_providers = [self.sarvam, self.chatterbox, self.elevenlabs]

        # Cloned voices and stock voices mapped to specific providers are strictly constrained:
        if allowed_providers is not None:
            norm_allowed = set()
            for p in allowed_providers:
                norm_allowed.add(p)
                if p == "chatterbox":
                    norm_allowed.add("chatterbox_gpu")
                if p == "chatterbox_gpu":
                    norm_allowed.add("chatterbox")
                if p == "sarvam":
                    norm_allowed.add("sarvam_bulbul")
                if p == "sarvam_bulbul":
                    norm_allowed.add("sarvam")
            chain = [p for p in all_providers if p.name in norm_allowed]
            if not chain:
                raise AllProvidersUnavailable(
                    f"No configured provider matches allowed provisioned providers: {allowed_providers}"
                )
        else:
            chain = [self.sarvam, self.chatterbox, self.elevenlabs]

        last_error = None
        for provider in chain:
            breaker = self.breakers[provider.name]
            if not breaker.can_attempt():
                logger.warning(f"Skipping [{provider.name}] due to OPEN circuit breaker.")
                continue

            # Dynamically resolve provider-specific voice_id at call time
            eff_voice_id = config.voice_id
            if voice_map:
                if provider.name in voice_map:
                    eff_voice_id = voice_map[provider.name]
                elif provider.name == "sarvam_bulbul" and "sarvam" in voice_map:
                    eff_voice_id = voice_map["sarvam"]
                elif provider.name == "sarvam" and "sarvam_bulbul" in voice_map:
                    eff_voice_id = voice_map["sarvam_bulbul"]
                elif provider.name == "chatterbox" and "chatterbox_gpu" in voice_map:
                    eff_voice_id = voice_map["chatterbox_gpu"]
                elif provider.name == "chatterbox_gpu" and "chatterbox" in voice_map:
                    eff_voice_id = voice_map["chatterbox"]
            prov_cfg = config if eff_voice_id == config.voice_id else config.model_copy(update={"voice_id": eff_voice_id})

            try:
                result = await provider.synthesize(prov_cfg)
                breaker.record_success()
                await self._log_call(
                    tenant_id=tenant_id,
                    provider_name=provider.name,
                    latency_ms=result.latency_ms,
                    input_units=len(config.text),
                    success=True,
                    is_mock=result.is_mock
                )
                return result
            except ProviderUnavailable as e:
                # Missing credentials or unconfigured provider -> try next without tripping breaker
                last_error = e
                logger.info(f"Provider [{provider.name}] unavailable: {e}. Trying next provider in fallback chain.")
                continue
            except Exception as e:
                breaker.record_failure()
                last_error = e
                logger.error(f"Provider [{provider.name}] failed: {e}. Falling back to next in chain.")
                await self._log_call(
                    tenant_id=tenant_id,
                    provider_name=provider.name,
                    latency_ms=0,
                    input_units=len(config.text),
                    success=False,
                    error_code=str(type(e).__name__),
                    is_mock=False
                )

        raise AllProvidersUnavailable(f"All TTS providers in fallback chain failed. Last error: {last_error}")

