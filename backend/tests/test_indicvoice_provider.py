"""Offline Phase 7 tests for VoiceGuru indicvoice backend integration & upload hardening."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
import tempfile
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.speech import consent_challenge
from app.core import db
from app.speech import indicvoice_client
import main
from app.ai import provider_registry
from app.speech import provider_router
from app.speech import voice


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


def test_unavailable_language_and_timeout_fallback_and_channel_steps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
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

    # 1. Unavailable language -> falls back via real indicvoice_client.synthesize gate check
    async def _fake_get_langs(tenant_id: str = "default"):
        return {
            "model_status": "ready",
            "languages": [{"code": "ta", "name": "Tamil", "status": "unavailable"}],
        }

    monkeypatch.setattr(indicvoice_client, "get_languages", _fake_get_langs)
    out_unavail = asyncio.run(
        voice.synthesize("Vanakkam", language="ta", as_voice="indic:default:v1", channel="call")
    )
    assert out_unavail == b"EDGE_FALLBACK_AUDIO"
    assert len(fallback_calls) == 1

    # 2. Timeout -> falls back cleanly
    async def _raise_timeout(*args, **kwargs):
        raise indicvoice_client.IndicVoiceUnavailableError("IndicVoice timed out after 3.0s")

    monkeypatch.setattr(indicvoice_client, "synthesize", _raise_timeout)
    out = asyncio.run(voice.synthesize("Namaste", language="hi", as_voice="indic:default:v1", channel="call"))
    assert out == b"EDGE_FALLBACK_AUDIO"
    assert len(fallback_calls) == 2

    # 3. Channel steps: 8 for calls, 16 for WhatsApp voice notes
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
    indicvoice_client._CHALLENGE_RATE.clear()
    indicvoice_client._ENROLL_RATE.clear()

    async def _fake_get_langs(tenant_id: str = "default"):
        return {
            "model_status": "unavailable",
            "experimental_enabled": False,
            "languages": [{"code": "hi", "name": "Hindi", "status": "unavailable"}],
        }

    monkeypatch.setattr(indicvoice_client, "get_languages", _fake_get_langs)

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

        # Test challenge + enroll via real WAV decoding + mocked voice_core_client & ASR
        r_ch = client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=auth_hdr)
        assert r_ch.status_code == 200
        ch = r_ch.json()

        monkeypatch.setattr(indicvoice_client, "_verify_asr_sync", lambda wav, lang: ch["phrase"])
        monkeypatch.setattr(indicvoice_client, "_verify_speaker_embed_sync", lambda wav: [1.0, 0.0, 0.0, 0.0])

        enrolled_calls: list[dict] = []

        async def _fake_enroll(owner_id, name, sample_wav_bytes, consent_wav_bytes, consent_json_dict):
            enrolled_calls.append({"owner_id": owner_id, "name": name, "consent": consent_json_dict})
            return {"voice_id": "v_clone_1234", "name": name, "provider": "indicvoice", "status": "ready"}

        async def _fake_delete(voice_id):
            return {"voice_id": voice_id, "status": "purged", "consent_revoked": True}

        monkeypatch.setattr(indicvoice_client.voice_core_client, "enroll_indic_voice", _fake_enroll)
        monkeypatch.setattr(indicvoice_client.voice_core_client, "delete_voice", _fake_delete)

        async def _fake_get(voice_id):
            return {"voice_id": voice_id, "owner_id": "default"}

        monkeypatch.setattr(indicvoice_client.voice_core_client, "get_voice", _fake_get)

        r_enr = client.post(
            "/api/voice/indic/enroll",
            headers=auth_hdr,
            data={"name": "Clinic Hindi", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("../../evil/path/consent.wav", _dummy_wav_bytes(2.5), "audio/wav")},
        )
        assert r_enr.status_code == 201
        assert r_enr.json()["voice_id"] == "v_clone_1234"
        assert enrolled_calls[0]["consent"]["consent_verified"] is True

        r_del = client.delete("/api/voice/indic/v_clone_1234", headers=auth_hdr)
        assert r_del.status_code == 200
        assert r_del.json()["consent_revoked"] is True


def test_enroll_upload_security_limits_and_temp_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Enforce auth, max size, max duration, allowed formats, rate limits, and temp cleanup."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_upload_sec.db")
    db.init()
    monkeypatch.setattr(auth, "ENV", "production")
    monkeypatch.setattr(auth, "IS_PROD", True)
    monkeypatch.setattr(auth, "API_TOKEN", "prod-upload-secret")
    indicvoice_client._CHALLENGE_RATE.clear()
    indicvoice_client._ENROLL_RATE.clear()
    monkeypatch.setattr(indicvoice_client, "_CHALLENGE_RATE_MAX", 20)
    monkeypatch.setattr(indicvoice_client, "_ENROLL_RATE_MAX", 5)

    created_tmps: list[Path] = []
    scratch_parent = tmp_path / "upload_scratch"
    scratch_parent.mkdir(parents=True, exist_ok=True)
    orig_mkdtemp = tempfile.mkdtemp

    def _spy_mkdtemp(prefix: str = "tmp"):
        p = Path(orig_mkdtemp(prefix=prefix, dir=str(scratch_parent)))
        created_tmps.append(p)
        return str(p)

    monkeypatch.setattr(indicvoice_client.tempfile, "mkdtemp", _spy_mkdtemp)
    hdr = {"Authorization": "Bearer prod-upload-secret"}

    with TestClient(main.app) as client:
        # 1. Authentication required
        assert client.post("/api/voice/indic/challenge", json={"language": "hi"}).status_code == 401
        assert client.post(
            "/api/voice/indic/enroll",
            data={"name": "NoAuth", "language": "hi", "challenge_id": "bad"},
            files={"recording": ("ok.wav", _dummy_wav_bytes(2.5), "audio/wav")},
        ).status_code == 401

        ch = client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=hdr).json()

        # 2. Oversize upload rejected (> 4 MiB -> 413)
        too_big = b"RIFF" + b"\x00" * (indicvoice_client.LIMIT + 128)
        r_big = client.post(
            "/api/voice/indic/enroll",
            headers=hdr,
            data={"name": "TooBig", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("big.wav", too_big, "audio/wav")},
        )
        assert r_big.status_code == 413

        # 3. Over-duration consent clip rejected (> 30s -> 422)
        long_wav = _dummy_wav_bytes(31.0, sr=8000)
        r_long = client.post(
            "/api/voice/indic/enroll",
            headers=hdr,
            data={"name": "TooLong", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("long.wav", long_wav, "audio/wav")},
        )
        assert r_long.status_code == 422

        # 4. Disallowed extension (.html) rejected (422)
        r_ext = client.post(
            "/api/voice/indic/enroll",
            headers=hdr,
            data={"name": "BadExt", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("evil.html", b"<script>alert(1)</script>" * 10, "text/html")},
        )
        assert r_ext.status_code == 422

        # 5. Spoofed .wav containing garbage bytes fails safe library decode (422) and cleans temp dir
        r_corrupt = client.post(
            "/api/voice/indic/enroll",
            headers=hdr,
            data={"name": "CorruptWav", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("spoof.wav", b"NOT_A_REAL_AUDIO_STREAM_" * 20, "audio/wav")},
        )
        assert r_corrupt.status_code == 422

        # 6. Over-duration reference clip (> 30s -> 422) also rejected cleanly
        monkeypatch.setattr(indicvoice_client, "_verify_asr_sync", lambda wav, lang: ch["phrase"])
        monkeypatch.setattr(indicvoice_client, "_verify_speaker_embed_sync", lambda wav: [1.0, 0.0, 0.0, 0.0])
        r_long_ref = client.post(
            "/api/voice/indic/enroll",
            headers=hdr,
            data={"name": "LongRef", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={
                "recording": ("ok.wav", _dummy_wav_bytes(2.5), "audio/wav"),
                "ref_audio": ("ref_long.wav", long_wav, "audio/wav"),
            },
        )
        assert r_long_ref.status_code == 422

        # Assert every temp dir created during failing uploads was deleted cleanly
        assert created_tmps
        assert all(not p.exists() for p in created_tmps)

        # 7. Per-user rate limit on /enroll -> 429
        r_429 = client.post(
            "/api/voice/indic/enroll",
            headers=hdr,
            data={"name": "RateLimited", "language": "hi", "challenge_id": ch["challenge_id"]},
            files={"recording": ("ok.wav", _dummy_wav_bytes(2.5), "audio/wav")},
        )
        assert r_429.status_code == 429
        assert "Retry-After" in r_429.headers

        # 8. Per-user rate limit on /challenge -> 429
        monkeypatch.setattr(indicvoice_client, "_CHALLENGE_RATE_MAX", 2)
        indicvoice_client._CHALLENGE_RATE.clear()
        assert client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=hdr).status_code == 200
        assert client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=hdr).status_code == 200
        r_ch_429 = client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=hdr)
        assert r_ch_429.status_code == 429
        assert "Retry-After" in r_ch_429.headers


def test_enroll_fail_closed_missing_models_mismatch_expiry_wrong_otp(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Fail-closed enrollment tests (run identically inside offline production Docker image)."""
    import sys
    import time

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_fail_closed.db")
    db.init()
    monkeypatch.setattr(auth, "ENV", "production")
    monkeypatch.setattr(auth, "IS_PROD", True)
    monkeypatch.setattr(auth, "API_TOKEN", "prod-failclosed-secret")
    monkeypatch.setattr(indicvoice_client, "_CHALLENGE_MANAGER", None)
    monkeypatch.setattr(indicvoice_client, "_ASR_MODEL", None)
    monkeypatch.setattr(indicvoice_client, "_ASR_MODEL_KEY", None)
    monkeypatch.setattr(indicvoice_client, "_SPEAKER_ENCODER", None)
    monkeypatch.setattr(indicvoice_client, "_SPEAKER_BACKEND", None)
    indicvoice_client._CHALLENGE_RATE.clear()
    indicvoice_client._ENROLL_RATE.clear()
    monkeypatch.setattr(indicvoice_client, "_CHALLENGE_RATE_MAX", 50)
    monkeypatch.setattr(indicvoice_client, "_ENROLL_RATE_MAX", 50)

    voice_core_calls: list[dict] = []

    async def _fail_if_called(owner_id, name, sample_wav_bytes, consent_wav_bytes, consent_json_dict):
        voice_core_calls.append({"owner_id": owner_id, "consent": consent_json_dict})
        return {"voice_id": "should_never_exist"}

    monkeypatch.setattr(indicvoice_client.voice_core_client, "enroll_indic_voice", _fail_if_called)
    hdr = {"Authorization": "Bearer prod-failclosed-secret"}
    wav_bytes = _dummy_wav_bytes(2.5)

    with TestClient(main.app) as client:
        # (a1) Real unmocked models missing (or offline weights absent) -> fail closed with 503
        ch1 = client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=hdr).json()
        with monkeypatch.context() as mp:
            mp.setenv("WHISPER_MODEL", "nonexistent-offline-asr-model")
            mp.setitem(sys.modules, "resemblyzer", None)
            mp.setitem(sys.modules, "speechbrain", None)
            mp.setitem(sys.modules, "speechbrain.inference", None)
            mp.setitem(sys.modules, "speechbrain.inference.speaker", None)
            r_no_models = client.post(
                "/api/voice/indic/enroll",
                headers=hdr,
                data={"name": "NoModels", "language": "hi", "challenge_id": ch1["challenge_id"]},
                files={"recording": ("consent.wav", wav_bytes, "audio/wav")},
            )
        assert r_no_models.status_code == 503

        # (a2) ASR works, speaker verifier unavailable -> STILL fails closed with 503 (never skipped!)
        with monkeypatch.context() as mp:
            mp.setattr(indicvoice_client, "_verify_asr_sync", lambda wav, lang: ch1["phrase"])
            mp.setattr(indicvoice_client, "_SPEAKER_ENCODER", None)
            mp.setattr(indicvoice_client, "_SPEAKER_BACKEND", None)
            mp.setitem(sys.modules, "resemblyzer", None)
            mp.setitem(sys.modules, "speechbrain", None)
            mp.setitem(sys.modules, "speechbrain.inference", None)
            mp.setitem(sys.modules, "speechbrain.inference.speaker", None)
            r_no_spk = client.post(
                "/api/voice/indic/enroll",
                headers=hdr,
                data={"name": "NoSpeaker", "language": "hi", "challenge_id": ch1["challenge_id"]},
                files={"recording": ("consent.wav", wav_bytes, "audio/wav")},
            )
        assert r_no_spk.status_code == 503

        # (a3) Speaker works, real ASR unavailable -> fails closed with 503
        with monkeypatch.context() as mp:
            mp.setenv("WHISPER_MODEL", "nonexistent-offline-asr-model")
            mp.setattr(indicvoice_client, "_verify_speaker_embed_sync", lambda wav: [1.0, 0.0, 0.0])
            r_no_asr = client.post(
                "/api/voice/indic/enroll",
                headers=hdr,
                data={"name": "NoASR", "language": "hi", "challenge_id": ch1["challenge_id"]},
                files={"recording": ("consent.wav", wav_bytes, "audio/wav")},
            )
        assert r_no_asr.status_code == 503

        # (b) Phrase mismatch (wrong words even with exact trailing OTP digits) -> 422
        with monkeypatch.context() as mp:
            mp.setattr(indicvoice_client, "_verify_speaker_embed_sync", lambda wav: [1.0, 0.0, 0.0])
            digits_only = " ".join(ch1["phrase"].split()[-3:])
            mp.setattr(indicvoice_client, "_verify_asr_sync", lambda wav, lang: f"कुछ और वाक्य बोला कोड {digits_only}")
            r_phrase = client.post(
                "/api/voice/indic/enroll",
                headers=hdr,
                data={"name": "WrongPhrase", "language": "hi", "challenge_id": ch1["challenge_id"]},
                files={"recording": ("consent.wav", wav_bytes, "audio/wav")},
            )
        assert r_phrase.status_code == 422

        # (d) Wrong OTP digits (exact base consent words, different 3-digit OTP) -> 422
        base_phrase = consent_challenge._BASE_PHRASES["hi"]
        expected_tail = consent_challenge._get_tail_digits_text(ch1["phrase"]) if hasattr(consent_challenge, "_get_tail_digits_text") else ch1["phrase"].split()[-3:]
        wrong_digit_pair = "शून्य शून्य शून्य" if expected_tail != ["शून्य", "शून्य", "शून्य"] else "नौ नौ नौ"
        with monkeypatch.context() as mp:
            mp.setattr(indicvoice_client, "_verify_speaker_embed_sync", lambda wav: [1.0, 0.0, 0.0])
            mp.setattr(
                indicvoice_client,
                "_verify_asr_sync",
                lambda wav, lang: f"{base_phrase} कोड {wrong_digit_pair}",
            )
            r_otp = client.post(
                "/api/voice/indic/enroll",
                headers=hdr,
                data={"name": "WrongOTP", "language": "hi", "challenge_id": ch1["challenge_id"]},
                files={"recording": ("consent.wav", wav_bytes, "audio/wav")},
            )
        assert r_otp.status_code == 422

        # (c) Expired challenge -> 422
        ch_exp = client.post("/api/voice/indic/challenge", json={"language": "hi"}, headers=hdr).json()
        mgr = indicvoice_client._get_challenge_manager()
        with mgr._lock:
            mgr._challenges[ch_exp["challenge_id"]]["expires_at"] = time.time() - 5.0
        with monkeypatch.context() as mp:
            mp.setattr(indicvoice_client, "_verify_asr_sync", lambda wav, lang: ch_exp["phrase"])
            mp.setattr(indicvoice_client, "_verify_speaker_embed_sync", lambda wav: [1.0, 0.0, 0.0])
            r_exp = client.post(
                "/api/voice/indic/enroll",
                headers=hdr,
                data={"name": "Expired", "language": "hi", "challenge_id": ch_exp["challenge_id"]},
                files={"recording": ("consent.wav", wav_bytes, "audio/wav")},
            )
        assert r_exp.status_code == 422

    # Critical guarantee: nothing was ever sent to voice-core with consent_verified
    assert voice_core_calls == []


def test_single_source_consent_challenge_module() -> None:
    assert indicvoice_client.ConsentChallengeStore is consent_challenge.ConsentChallengeStore
    assert indicvoice_client.ConsentChallengeConfig is consent_challenge.ConsentChallengeConfig
    assert indicvoice_client.consent_phrase_matches is consent_challenge.consent_phrase_matches

    store = consent_challenge.ConsentChallengeStore(
        consent_challenge.ConsentChallengeConfig(challenge_ttl_seconds=600)
    )
    ch = store.issue_challenge(owner_id="u1", tenant="t1", language="hi")
    assert consent_challenge.consent_phrase_matches(ch["phrase"], ch["phrase"]) is True
    assert consent_challenge.consent_phrase_matches(
        f"{consent_challenge._BASE_PHRASES['hi']} कोड 9 9 9",
        f"{consent_challenge._BASE_PHRASES['hi']} कोड एक दो तीन",
    ) is False
