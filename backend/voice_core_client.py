import os
import logging
from typing import Optional, Dict, Any
import httpx

logger = logging.getLogger("voiceflow.voice_core_client")


class VoiceCoreClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        self.base_url = (base_url or os.getenv("VOICE_CORE_URL") or "http://127.0.0.1:8200").rstrip("/")
        # In production, VOICE_CORE_API_KEY must be a valid tenant key (vk_...) provisioned via CLI:
        # python -m app.cli create-tenant --name "Backend Tenant"
        self.api_key = api_key or os.getenv("VOICE_CORE_API_KEY") or "vc_test_secret_key_12345678901234567890"
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "X-Tenant-ID": "default",
        }

    async def transcribe(self, audio_bytes: bytes, language: str = "auto") -> Dict[str, Any]:
        """Call voice-core STT."""
        url = f"{self.base_url}/v1/stt"
        files = {"file": ("audio.ogg", audio_bytes, "audio/ogg")}
        data = {"language": language}
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, headers=self.headers, files=files, data=data)
            resp.raise_for_status()
            return resp.json()

    async def synthesize(self, text: str, voice_id: str, language: str = "hi", audio_format: str = "ogg_opus") -> Dict[str, Any]:
        """Call voice-core TTS."""
        url = f"{self.base_url}/v1/tts"
        payload = {
            "text": text,
            "voice_id": voice_id,
            "language": language,
            "format": audio_format,
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=self.headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    async def list_voices(self) -> Dict[str, Any]:
        """Fetch list of verified voices from voice-core."""
        url = f"{self.base_url}/v1/voices"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=self.headers)
            resp.raise_for_status()
            return resp.json()


voice_core_client = VoiceCoreClient()

