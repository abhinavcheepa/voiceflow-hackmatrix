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

    async def list_voices(self, provider: Optional[str] = None) -> Dict[str, Any]:
        """Fetch list of verified voices from voice-core."""
        url = f"{self.base_url}/v1/voices"
        params = {"provider": provider} if provider else None
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=self.headers, params=params)
            resp.raise_for_status()
            return resp.json()

    async def get_voice(self, voice_id: str) -> Dict[str, Any]:
        """Fetch voice and consent verification status from voice-core."""
        url = f"{self.base_url}/v1/voices/{voice_id}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=self.headers)
            resp.raise_for_status()
            return resp.json()

    async def enroll_indic_voice(
        self,
        owner_id: str,
        name: str,
        sample_wav_bytes: bytes,
        consent_wav_bytes: bytes,
        consent_json_dict: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Persist a verified IndicVoice clone and consent record in voice-core."""
        import json as _json

        url = f"{self.base_url}/v1/voices"
        files = {
            "sample_audio": ("sample.wav", sample_wav_bytes, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav_bytes, "audio/wav"),
        }
        data = {
            "owner_id": owner_id,
            "name": name,
            "provider": "indicvoice",
            "consent_json": _json.dumps(consent_json_dict),
        }
        headers = dict(self.headers)
        svc_tok = os.getenv("VOICEFLOW_SERVICE_TOKEN", "").strip()
        if svc_tok:
            headers["X-VoiceFlow-Service-Token"] = svc_tok
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=headers, data=data, files=files)
            resp.raise_for_status()
            return resp.json()

    async def delete_voice(self, voice_id: str) -> Dict[str, Any]:
        """Revoke consent and purge assets for a voice in voice-core."""
        url = f"{self.base_url}/v1/voices/{voice_id}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.delete(url, headers=self.headers)
            resp.raise_for_status()
            return resp.json()


voice_core_client = VoiceCoreClient()

