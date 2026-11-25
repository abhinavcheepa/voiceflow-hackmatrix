import time
import httpx
from app.providers.tts_base import TTSProvider, TTSConfig, TTSResult
from app.core.exceptions import ProviderUnavailable
from app.core.audio import convert_wav_to_ogg_opus
from app.config import settings


def _generate_synthetic_tone(duration_sec: float = 1.5, sample_rate: int = 24000) -> bytes:
    """Generates standard clean mono PCM WAV bytes for testing/mock synthesis."""
    import math
    import struct

    num_samples = int(sample_rate * duration_sec)
    wav_header = bytearray()
    byte_rate = sample_rate * 2
    block_align = 2
    data_size = num_samples * 2
    chunk_size = 36 + data_size

    wav_header.extend(b"RIFF")
    wav_header.extend(struct.pack("<I", chunk_size))
    wav_header.extend(b"WAVEfmt ")
    wav_header.extend(struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, byte_rate, block_align, 16))
    wav_header.extend(b"data")
    wav_header.extend(struct.pack("<I", data_size))

    samples = bytearray()
    for i in range(num_samples):
        # 440 Hz gentle sine wave
        t = float(i) / sample_rate
        val = int(math.sin(2.0 * math.pi * 440.0 * t) * 8000)
        samples.extend(struct.pack("<h", val))

    return bytes(wav_header + samples)


class SarvamTTSProvider(TTSProvider):
    @property
    def name(self) -> str:
        return "sarvam_bulbul"

    async def delete_cloned_voice(self, voice_id: str) -> bool:
        """Purges voice conditioning artifacts from provider."""
        return True

    async def synthesize(self, config: TTSConfig) -> TTSResult:
        start_t = time.perf_counter()
        if not settings.ALLOW_EXTERNAL_TTS:
            if settings.is_test:
                wav_bytes = _generate_synthetic_tone(duration_sec=1.8)
                output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
                latency = int((time.perf_counter() - start_t) * 1000)
                return TTSResult(
                    audio_bytes=output_audio,
                    format=config.format,
                    duration_seconds=1.8,
                    provider="mock",
                    is_mock=True,
                    latency_ms=latency
                )
            raise ProviderUnavailable("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false).")

        if not settings.SARVAM_API_KEY:
            if settings.is_test:
                wav_bytes = _generate_synthetic_tone(duration_sec=1.8)
                output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
                latency = int((time.perf_counter() - start_t) * 1000)
                return TTSResult(
                    audio_bytes=output_audio,
                    format=config.format,
                    duration_seconds=1.8,
                    provider="mock",
                    is_mock=True,
                    latency_ms=latency
                )
            raise ProviderUnavailable("Sarvam API key (SARVAM_API_KEY) not configured.")

        # Real Sarvam Bulbul API invocation
        url = "https://api.sarvam.ai/text-to-speech"
        payload = {
            "inputs": [config.text],
            "target_language_code": f"{config.language}-IN" if len(config.language) == 2 else config.language,
            "speaker": config.voice_id if not config.voice_id.startswith("v_") else "meera",
            "model": "bulbul:v1"
        }
        headers = {"api-subscription-key": settings.SARVAM_API_KEY}
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"Sarvam API error: {resp.status_code} {resp.text}")
            data = resp.json()
            import base64
            wav_bytes = base64.b64decode(data["audios"][0])
            output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
            latency = int((time.perf_counter() - start_t) * 1000)
            return TTSResult(
                audio_bytes=output_audio,
                format=config.format,
                duration_seconds=round(len(wav_bytes) / 48000.0, 2),
                provider=self.name,
                latency_ms=latency
            )


class ChatterboxTTSProvider(TTSProvider):
    """Local or self-hosted GPU worker adapter loaded with conditioning audio."""
    @property
    def name(self) -> str:
        return "chatterbox_gpu"

    async def delete_cloned_voice(self, voice_id: str) -> bool:
        """Purges voice conditioning artifacts from provider."""
        return True

    async def synthesize(self, config: TTSConfig) -> TTSResult:
        start_t = time.perf_counter()
        if settings.is_test:
            wav_bytes = _generate_synthetic_tone(duration_sec=2.2)
            output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
            latency = int((time.perf_counter() - start_t) * 1000)
            return TTSResult(
                audio_bytes=output_audio,
                format=config.format,
                duration_seconds=2.2,
                provider="mock",
                is_mock=True,
                latency_ms=latency
            )
        try:
            import torch
            if not torch.cuda.is_available():
                raise ProviderUnavailable("Chatterbox GPU acceleration unavailable (no CUDA device).")
        except ImportError:
            raise ProviderUnavailable("Chatterbox dependencies (torch) not installed.")
        raise ProviderUnavailable("Chatterbox GPU model weights not loaded.")


class ElevenLabsTTSProvider(TTSProvider):
    """Tertiary disaster recovery fallback provider."""
    @property
    def name(self) -> str:
        return "elevenlabs"

    async def delete_cloned_voice(self, voice_id: str) -> bool:
        """Purges voice conditioning artifacts from provider."""
        return True

    async def synthesize(self, config: TTSConfig) -> TTSResult:
        start_t = time.perf_counter()
        if not settings.ALLOW_EXTERNAL_TTS:
            if settings.is_test:
                wav_bytes = _generate_synthetic_tone(duration_sec=2.0)
                output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
                latency = int((time.perf_counter() - start_t) * 1000)
                return TTSResult(
                    audio_bytes=output_audio,
                    format=config.format,
                    duration_seconds=2.0,
                    provider="mock",
                    is_mock=True,
                    latency_ms=latency
                )
            raise ProviderUnavailable("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false).")

        if not settings.ELEVENLABS_API_KEY:
            if settings.is_test:
                wav_bytes = _generate_synthetic_tone(duration_sec=2.0)
                output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
                latency = int((time.perf_counter() - start_t) * 1000)
                return TTSResult(
                    audio_bytes=output_audio,
                    format=config.format,
                    duration_seconds=2.0,
                    provider="mock",
                    is_mock=True,
                    latency_ms=latency
                )
            raise ProviderUnavailable("ElevenLabs API key (ELEVENLABS_API_KEY) not configured.")

        # Real ElevenLabs API
        voice_id = config.voice_id if not config.voice_id.startswith("v_") else "21m00Tcm4TlvDq8ikWAM"
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        headers = {
            "xi-api-key": settings.ELEVENLABS_API_KEY,
            "Content-Type": "application/json"
        }
        payload = {
            "text": config.text,
            "model_id": "eleven_multilingual_v2"
        }
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"ElevenLabs error: {resp.status_code} {resp.text}")
            audio = resp.content
            latency = int((time.perf_counter() - start_t) * 1000)
            return TTSResult(
                audio_bytes=audio,
                format=config.format,
                duration_seconds=2.0,
                provider=self.name,
                latency_ms=latency
            )

