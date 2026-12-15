"""Single-source-of-truth consent and reference resolution via voice-core."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from uuid import UUID

import httpx

logger = logging.getLogger("indic_tts.service.consent")


class VoiceConsentLookupError(Exception):
    """Consent/ownership failure returned from voice-core (403/404)."""

    def __init__(self, status_code: int, detail: str, kind: str = "consent_denied") -> None:
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = detail
        self.kind = kind  # missing | revoked | tenant_mismatch | unavailable


@dataclass(frozen=True)
class VerifiedVoiceRecord:
    voice_id: str
    tenant_id: str
    owner_id: str
    status: str
    consent_active: bool
    ref_audio_path: Optional[str] = None
    ref_audio_bytes: Optional[bytes] = None


class VoiceCoreConsentClient:
    """Queries voice-core Postgres API as the sole source of truth for voice consent."""

    def __init__(self, base_url: str, api_key: str, timeout_sec: float = 5.0) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = (api_key or "").strip()
        self.timeout_sec = float(timeout_sec)

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        return {"Authorization": f"Bearer {self.api_key}"}

    async def verify_voice(self, voice_id: str, tenant_id: str) -> VerifiedVoiceRecord:
        """Verify consent status and tenant ownership in voice-core and fetch ref audio."""
        try:
            UUID(str(voice_id))
        except Exception:
            # voice-core uses both UUIDs and v_clone_* IDs; reject path traversal only.
            if not voice_id or "/" in voice_id or "\\" in voice_id or ".." in voice_id:
                raise VoiceConsentLookupError(400, "Invalid voice_id.", kind="invalid")

        if not self.base_url or not self.api_key:
            raise VoiceConsentLookupError(
                503,
                "voice-core connection is not configured for consent verification.",
                kind="unavailable",
            )

        url = f"{self.base_url}/v1/voices/{voice_id}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.RequestError as exc:
            logger.warning("voice-core consent lookup failed: %s", exc.__class__.__name__)
            raise VoiceConsentLookupError(503, "voice-core unavailable.", kind="unavailable") from exc

        if resp.status_code == 404:
            raise VoiceConsentLookupError(404, "Voice not found.", kind="missing")
        if resp.status_code == 403:
            raise VoiceConsentLookupError(403, "Tenant mismatch or voice forbidden.", kind="tenant_mismatch")
        if resp.status_code >= 400:
            raise VoiceConsentLookupError(503, "voice-core consent lookup error.", kind="unavailable")

        data = resp.json()
        record_tenant = str(data.get("tenant_id") or "")
        if record_tenant != tenant_id:
            raise VoiceConsentLookupError(403, "Tenant mismatch for requested voice.", kind="tenant_mismatch")

        status_val = str(data.get("status") or "").lower()
        consent_active = bool(data.get("consent_active"))
        if status_val in ("revoked", "purged", "purge_pending") or not consent_active:
            raise VoiceConsentLookupError(403, "Consent for this voice is missing or revoked.", kind="revoked")

        embedding_path = data.get("embedding_path")
        if embedding_path and Path(embedding_path).is_file():
            return VerifiedVoiceRecord(
                voice_id=voice_id,
                tenant_id=record_tenant,
                owner_id=str(data.get("owner_id") or record_tenant),
                status=status_val,
                consent_active=True,
                ref_audio_path=str(embedding_path),
            )

        audio_filename = data.get("audio_filename")
        if not audio_filename and embedding_path:
            audio_filename = Path(str(embedding_path)).name
        if not audio_filename:
            raise VoiceConsentLookupError(403, "Reference audio asset missing for consented voice.", kind="revoked")

        audio_url = f"{self.base_url}/v1/audio/{audio_filename}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                aresp = await client.get(audio_url, headers=self._headers())
        except httpx.RequestError as exc:
            logger.warning("voice-core audio fetch failed: %s", exc.__class__.__name__)
            raise VoiceConsentLookupError(503, "voice-core audio unavailable.", kind="unavailable") from exc

        if aresp.status_code >= 400 or not aresp.content:
            raise VoiceConsentLookupError(403, "Reference audio missing or unauthorized.", kind="revoked")

        return VerifiedVoiceRecord(
            voice_id=voice_id,
            tenant_id=record_tenant,
            owner_id=str(data.get("owner_id") or record_tenant),
            status=status_val,
            consent_active=True,
            ref_audio_bytes=aresp.content,
        )

    async def record_provider_call(
        self,
        voice_id: str,
        latency_ms: int,
        input_units: int,
        success: bool,
        is_mock: bool = False,
    ) -> None:
        """Record synthesis telemetry to voice-core provider_calls (best-effort)."""
        if not self.base_url or not self.api_key:
            return
        url = f"{self.base_url}/v1/voices/{voice_id}/provider-call"
        payload = {
            "call_type": "tts",
            "provider_name": "indicvoice",
            "latency_ms": max(0, int(latency_ms)),
            "input_units": max(0, int(input_units)),
            "cost_inr": 0.0,
            "success": bool(success),
            "is_mock": bool(is_mock),
        }
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                await client.post(url, headers=self._headers(), json=payload)
        except Exception as exc:
            logger.debug("provider_calls telemetry skipped: %s", exc.__class__.__name__)

