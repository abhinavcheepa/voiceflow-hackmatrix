"""Offline Phase 7 tests for VoiceFlow indicvoice backend integration."""

from __future__ import annotations

import asyncio
import io
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

import auth
import db
import indicvoice_client
import main
import provider_registry
import provider_router
import voice


def _dummy_wav_bytes(seconds: float = 2.5, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    samples = np.zeros(int(seconds * sr), dtype=np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def test_indicvoice_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INDIC_TTS_URL", raising=False)
    monkeypatch.delenv("INDIC_TTS_TOKEN", raising=False)
    monkeypatch.delenv("VOICE_PROVIDER", raising=False)
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "VOICE_PROVIDER", "edge")

    entry = provider_registry.PROVIDER_REGISTRY["indicvoice"]
    assert provider_registry.is_provider_configured(entry) is False

    # Even when URL + token are set, router keeps indicvoice off unless active/selected.
    monkeypatch.setenv("INDIC_TTS_URL", "http://indic-tts:8300")
    monkeypatch.setenv("INDIC_TTS_TOKEN", "test-tok")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    assert provider_registry.is_provider_configured(entry) is True
    cands, _ = provider_router.order("tts", "hi")
    assert "indicvoice" not in cands


def test_language_badges_and_experimental_opt_in(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("INDIC_TTS_URL", "http://indic-tts.local:8300")
    monkeypatch.setenv("INDIC_TTS_TOKEN", "tok-123")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_lang.db")
    db.init()
    indicvoice_client.set_experimental_enabled(False)

    async def _fake_get_langs(tenant_id: str = "default"):
        return {
            "model_status": "ready",
            "languages": [
                {"code": "hi", "name": "Hindi", "status": "stable"},
                {"code": "mr", "name": "Marathi", "status": "experimental"},
                {"code": "ta", "name": "Tamil", "status": "unavailable"},
            ],
        }

    monkeypatch.setattr(indicvoice_client, "get_languages", _fake_get_langs)

    assert asyncio.run(indicvoice_client.check_language_allowed("hi")) == "stable"
    with pytest.raises(indicvoice_client.IndicVoiceUnavailableError, match="unavailable"):
        asyncio.run(indicvoice_client.check_language_allowed("ta"))
    with pytest.raises(indicvoice_client.IndicVoiceUnavailableError, match="experimental"):
        asyncio.run(indicvoice_client.check_language_allowed("mr"))

    indicvoice_client.set_experimental_enabled(True)
    assert asyncio.run(indicvoice_client.check_language_allowed("mr")) == "experimental"
    indicvoice_client.set_experimental_enabled(False)


def test_unavailable_and_timeout_fallback_and_channel_steps(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_fb.db")
    db.init()
    monkeypatch.setenv("INDIC_TTS_URL", "http://indic-tts.local:8300")
    monkeypatch.setenv("INDIC_TTS_TOKEN", "tok-123")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setattr(voice, "PROVIDER", "indicvoice")
    monkeypatch.setattr(voice, "VOICE_PROVIDER", "")
    voice.circuit_breaker.record_success()

    fallback_calls: list[tuple[str, str]] = []

    async def _fake_edge(text, vid, locale, prosody=None):
        fallback_calls.append((locale, vid))
        return b"EDGE_FALLBACK_AUDIO"

    monkeypatch.setattr(voice, "_edge_speak", _fake_edge)
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)

    async def _raise_timeout(*args, **kwargs):
        raise indicvoice_client.IndicVoiceUnavailableError("IndicVoice timed out after 3.0s")

    monkeypatch.setattr(indicvoice_client, "synthesize", _raise_timeout)
    out = asyncio.run(voice.synthesize("Namaste", language="hi", as_voice="indic:default:v1", channel="call"))
    assert out == b"EDGE_FALLBACK_AUDIO"
    assert len(fallback_calls) == 1

    assert indicvoice_client.indic_tts_steps("call") == 8
    assert indicvoice_client.indic_tts_steps("whatsapp") == 16


def test_consent_failure_never_falls_back(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_consent.db")
    db.init()
    monkeypatch.setenv("INDIC_TTS_URL", "http://indic-tts.local:8300")
    monkeypatch.setenv("INDIC_TTS_TOKEN", "tok-123")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setattr(voice, "PROVIDER", "indicvoice")
    voice.circuit_breaker.record_success()

    fallback_called = False

    async def _fake_edge(*args, **kwargs):
        nonlocal fallback_called
        fallback_called = True
        return b"SHOULD_NOT_RUN"

    async def _raise_revoked(*args, **kwargs):
        raise indicvoice_client.IndicVoiceConsentError("Consent for this voice is revoked.", status_code=403)

    monkeypatch.setattr(voice, "_edge_speak", _fake_edge)
    monkeypatch.setattr(indicvoice_client, "synthesize", _raise_revoked)

    with pytest.raises(indicvoice_client.IndicVoiceConsentError, match="revoked"):
        asyncio.run(voice.synthesize("Namaste", language="hi", as_voice="indic:default:v1", channel="call"))
    assert fallback_called is False


def test_api_voices_languages_and_hub_routes(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_routes.db")
    db.init()
    monkeypatch.setenv("INDIC_TTS_URL", "http://indic-tts.local:8300")
    monkeypatch.setenv("INDIC_TTS_TOKEN", "tok-123")

    async def _fake_get_langs(tenant_id: str = "default"):
        return {
            "model_status": "unavailable",
            "experimental_enabled": False,
            "languages": [{"code": "hi", "name": "Hindi", "status": "unavailable"}],
        }

    monkeypatch.setattr(indicvoice_client, "get_languages", _fake_get_langs)

    # First verify GET /api/voices/languages fails closed under production auth when unauthenticated
    monkeypatch.setattr(auth, "ENV", "production")
    monkeypatch.setattr(auth, "IS_PROD", True)
    monkeypatch.setattr(auth, "API_TOKEN", "prod-secret-token")
    auth_hdr = {"Authorization": "Bearer prod-secret-token"}
    with TestClient(main.app) as client:
        assert client.get("/api/voices/languages").status_code == 401

        r_langs = client.get("/api/voices/languages", headers=auth_hdr)
        assert r_langs.status_code == 200
        assert r_langs.json()["languages"][0]["status"] == "unavailable"

        r_hub = client.get("/api/models/hub", headers=auth_hdr)
        assert r_hub.status_code == 200
        tts_ids = [item["id"] for item in r_hub.json()["providers"]["tts"]]
        assert "indicvoice" in tts_ids

        # Test challenge + enroll via mocked voice_core_client + local ASR
        r_ch = client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=auth_hdr)
        assert r_ch.status_code == 200
        ch = r_ch.json()

        monkeypatch.setattr(indicvoice_client, "_to_wav_16k_mono", lambda raw: (_dummy_wav_bytes(), 2.5))
        monkeypatch.setattr(indicvoice_client, "_verify_asr_sync", lambda wav, lang: ch["phrase"])

        enrolled_calls: list[dict] = []

        async def _fake_enroll(owner_id, name, sample_wav_bytes, consent_wav_bytes, consent_json_dict):
            enrolled_calls.append({"owner_id": owner_id, "name": name, "consent": consent_json_dict})
            return {"voice_id": "v_clone_1234", "name": name, "provider": "indicvoice", "status": "ready"}

        async def _fake_delete(voice_id):
            return {"voice_id": voice_id, "status": "purged", "consent_revoked": True}

        monkeypatch.setattr(indicvoice_client.voice_core_client, "enroll_indic_voice", _fake_enroll)
        monkeypatch.setattr(indicvoice_client.voice_core_client, "delete_voice", _fake_delete)

        r_enr = client.post(
            "/api/voice/indic/enroll",
            headers=auth_hdr,
            data={"name": "Clinic Hindi", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("consent.wav", _dummy_wav_bytes(), "audio/wav")},
        )
        assert r_enr.status_code == 201
        assert r_enr.json()["voice_id"] == "v_clone_1234"
        assert enrolled_calls[0]["consent"]["consent_verified"] is True

        r_del = client.delete("/api/voice/indic/v_clone_1234", headers=auth_hdr)
        assert r_del.status_code == 200
        assert r_del.json()["consent_revoked"] is True
