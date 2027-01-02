"""Tests for local backend OmniVoice strict auth, tenant isolation, and own-voice cloning."""
from __future__ import annotations

import io
import struct
import tempfile
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.speech import omnivoice_preview


def _make_sine_wav(seconds: float = 4.0, sr: int = 16000) -> bytes:
    import math
    n = int(seconds * sr)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = [int(8000 * math.sin(2 * math.pi * 220 * i / sr)) for i in range(n)]
        w.writeframes(struct.pack(f"<{n}h", *frames))
    return buf.getvalue()


@pytest.fixture
def omni_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setenv("API_TOKEN", "omni-test-token-32-chars-minimum")
    monkeypatch.setattr(auth, "API_TOKEN", "omni-test-token-32-chars-minimum")
    monkeypatch.setenv("OMNIVOICE_STORAGE_DIR", str(tmp_path / "omni_store"))
    monkeypatch.setattr(omnivoice_preview, "find_spec", lambda name: object() if name == "omnivoice" else None)
    db_path = str(tmp_path / "omni_test.db")
    monkeypatch.setattr(db, "DB_PATH", db_path)
    db.init()
    return TestClient(main.app)


@pytest.mark.parametrize("env_name", ["development", "test", "production"])
def test_omnivoice_requires_auth_in_all_envs(omni_client, monkeypatch, env_name):
    """F162: Removing the old 503 must never leave OmniVoice routes open in any env."""
    monkeypatch.setenv("ENV", env_name)
    monkeypatch.setattr(auth, "ENV", env_name)
    monkeypatch.setattr(auth, "IS_PROD", env_name == "production")
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")

    assert omni_client.get("/api/voice/omnivoice").status_code == 401
    assert omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "X", "language": "en"},
        files={"recording": ("a.wav", _make_sine_wav(), "audio/wav")},
    ).status_code == 401
    assert omni_client.post(
        "/api/voice/omnivoice/00000000-0000-0000-0000-000000000001/preview",
        json={"text": "hello", "language": "en"},
    ).status_code == 401
    assert omni_client.delete(
        "/api/voice/omnivoice/00000000-0000-0000-0000-000000000001"
    ).status_code == 401


def test_omnivoice_tenant_isolation_and_auth(omni_client, monkeypatch, tmp_path):
    # Real per-business sessions (not the shared API_TOKEN): require_strict_principal
    # resolves each to its own tenant, so OmniVoice storage stays isolated per business.
    db.ensure_tenant_db("tenant_a")
    db.ensure_tenant_db("tenant_b")
    headers_a = {"Authorization": f"Bearer {auth.issue_session('tenant_a')[0]}"}
    headers_b = {"Authorization": f"Bearer {auth.issue_session('tenant_b')[0]}"}

    r = omni_client.get("/api/voice/omnivoice", headers=headers_a)
    assert r.status_code == 200
    ws = r.json()
    assert ws["unavailable"] is None
    ch_id = ws["challenges"]["en"]
    phrase = ws["phrases"]["en"]

    monkeypatch.setattr(brain, "_transcribe_local", lambda wav, language=None: phrase)
    monkeypatch.setattr(omnivoice_preview, "_enroll_sync", lambda wav, ref, s, p: (s.write_bytes(wav), p.write_bytes(b"pt")))
    monkeypatch.setattr(omnivoice_preview, "_preview_sync", lambda p, text, lang: _make_sine_wav(1.5))

    res = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Owner", "language": "en", "challenge_id": ch_id},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers_a,
    )
    assert res.status_code == 201
    created = res.json()
    vid = created["id"]
    assert len(created["audio_hash"]) == 64
    assert created["consented_at"]

    # Reusing the same challenge_id must fail
    reuse = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Owner2", "language": "en", "challenge_id": ch_id},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers_a,
    )
    assert reuse.status_code == 422

    # Tenant B cannot preview or delete Tenant A's voice (404)
    assert omni_client.post(
        f"/api/voice/omnivoice/{vid}/preview",
        json={"text": "hello", "language": "en"},
        headers=headers_b,
    ).status_code == 404
    assert len(omni_client.get("/api/voice/omnivoice", headers=headers_b).json()["voices"]) == 0

    # Tenant A can preview, then revoke (403 on preview + deletes files), then purge
    assert omni_client.post(
        f"/api/voice/omnivoice/{vid}/preview",
        json={"text": "hello", "language": "en"},
        headers=headers_a,
    ).status_code == 200
    rev = omni_client.post(f"/api/voice/omnivoice/{vid}/revoke", headers=headers_a)
    assert rev.status_code == 200 and rev.json()["status"] == "revoked"
    assert omni_client.post(
        f"/api/voice/omnivoice/{vid}/preview",
        json={"text": "hello", "language": "en"},
        headers=headers_a,
    ).status_code == 403
    assert not (tmp_path / "omni_store" / "tenant_a" / f"{vid}.wav").exists()
    assert not (tmp_path / "omni_store" / "tenant_a" / f"{vid}.pt").exists()
    assert omni_client.delete(f"/api/voice/omnivoice/{vid}", headers=headers_a).json()["status"] == "purged"
    assert not (tmp_path / "omni_store" / "tenant_a" / f"{vid}.json").exists()


@pytest.mark.parametrize("result,expected", [("", 422), ("I do not consent", 422), (None, 503)])
def test_enrollment_requires_local_consent(omni_client, monkeypatch, tmp_path, result, expected):
    def transcribe(audio, language):
        if result is None:
            raise RuntimeError("Recognizer offline")
        return result

    monkeypatch.setattr(brain, "_transcribe_local", transcribe)
    headers = {"Authorization": "Bearer omni-test-token-32-chars-minimum", "X-Tenant-ID": "tenant_a"}
    ch_id = omni_client.post("/api/voice/omnivoice/challenge", json={"language": "en"}, headers=headers).json()["challenge_id"]
    r = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "QA", "language": "en", "challenge_id": ch_id},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers,
    )
    assert r.status_code == expected
    assert not list((tmp_path / "omni_store").rglob("*.pt"))


def test_hindi_asr_nuqta_and_digit_normalization(omni_client, monkeypatch):
    """Whisper commonly emits 'आवाज'/'558' for 'आवाज़'/'पांच पांच आठ'; retry stays valid after 422."""
    headers = {"Authorization": "Bearer omni-test-token-32-chars-minimum", "X-Tenant-ID": "tenant_a"}
    ch = omni_client.post("/api/voice/omnivoice/challenge", json={"language": "hi"}, headers=headers).json()
    cid = ch["challenge_id"]
    phrase = ch["phrase"]
    # Build ASR variant replacing आवाज़->आवाज, परीक्षण->परिक्षण, and Hindi digit words->digits
    variant = phrase.replace("आवाज़", "आवाज").replace("परीक्षण", "परिक्षण")
    for w, d in zip(omnivoice_preview._DIGIT_WORDS_HI, "0123456789"):
        variant = variant.replace(w, d)

    monkeypatch.setattr(omnivoice_preview, "_enroll_sync", lambda wav, ref, s, p: (s.write_bytes(wav), p.write_bytes(b"pt")))

    # Wrong phrase -> 422, but challenge_id remains valid for retry
    monkeypatch.setattr(brain, "_transcribe_local", lambda wav, language=None: "गलत वाक्य 9 9 9")
    bad = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Abhinav", "language": "hi", "challenge_id": cid},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers,
    )
    assert bad.status_code == 422

    # Valid normalized ASR variant on retry -> 201
    monkeypatch.setattr(brain, "_transcribe_local", lambda wav, language=None: variant)
    ok = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Abhinav", "language": "hi", "challenge_id": cid},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers,
    )
    assert ok.status_code == 201, ok.text


def test_consent_binding_expired_replay_separate_ref_and_ratelimit(omni_client, monkeypatch):
    """F172: reject expired nonce, replayed nonce, separate reference audio, and challenge floods."""
    import time as _time
    omnivoice_preview._CHALLENGE_RATE.clear()
    headers_a = {"Authorization": "Bearer omni-test-token-32-chars-minimum", "X-Tenant-ID": "tenant_a"}
    ch = omni_client.post("/api/voice/omnivoice/challenge", json={"language": "en"}, headers=headers_a).json()
    cid = ch["challenge_id"]

    # Separate reference audio field must be rejected 422
    monkeypatch.setattr(brain, "_transcribe_local", lambda wav, language=None: ch["phrase"])
    sep = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Split", "language": "en", "challenge_id": cid},
        files={
            "recording": ("consent.wav", _make_sine_wav(), "audio/wav"),
            "ref_audio": ("other.wav", _make_sine_wav(), "audio/wav"),
        },
        headers=headers_a,
    )
    assert sep.status_code == 422

    # Expired challenge rejected 422
    omnivoice_preview._CHALLENGES[cid]["expires_at"] = int(_time.time()) - 5
    exp = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Expired", "language": "en", "challenge_id": cid},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers_a,
    )
    assert exp.status_code == 422

    # Rate-limit on challenge issuance -> 429
    monkeypatch.setattr(omnivoice_preview, "_CHALLENGE_MAX_ATTEMPTS", 3)
    omnivoice_preview._CHALLENGE_RATE.clear()
    for _ in range(3):
        assert omni_client.post("/api/voice/omnivoice/challenge", json={"language": "en"}, headers=headers_a).status_code == 200
    limited = omni_client.post("/api/voice/omnivoice/challenge", json={"language": "en"}, headers=headers_a)
    assert limited.status_code == 429
    omnivoice_preview._CHALLENGE_RATE.clear()


def test_kaggle_gpu_pipeline_routing_and_hinglish(omni_client, monkeypatch, tmp_path):
    """When ALLOW_EXTERNAL_OMNIVOICE_KAGGLE=true in dev, enroll/preview/delete route to Kaggle GPU worker."""
    monkeypatch.setenv("ALLOW_EXTERNAL_OMNIVOICE_KAGGLE", "true")
    monkeypatch.setenv("OMNIVOICE_KAGGLE_URL", "https://kaggle-tunnel.example")
    monkeypatch.setenv("OMNIVOICE_KAGGLE_TOKEN", "kaggle-secret-token")

    headers = {"Authorization": "Bearer omni-test-token-32-chars-minimum", "X-Tenant-ID": "tenant_a"}
    ws = omni_client.get("/api/voice/omnivoice", headers=headers).json()
    assert ws["mode"] == "kaggle_gpu"
    assert "hinglish" in ws["preview_languages"]

    calls = []
    import httpx

    async def fake_request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/enroll"):
            return httpx.Response(200, json={"status": "enrolled"})
        if url.endswith("/preview"):
            return httpx.Response(200, content=_make_sine_wav(1.5, sr=24000))
        return httpx.Response(200, json={"status": "purged"})

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    monkeypatch.setattr(brain, "_transcribe_local", lambda wav, language=None: ws["phrases"]["en"])

    res = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Kaggle Voice", "language": "en", "challenge_id": ws["challenges"]["en"]},
        files={"recording": ("consent.wav", _make_sine_wav(4.0, sr=16000), "audio/wav")},
        headers=headers,
    )
    assert res.status_code == 201, res.text
    vid = res.json()["id"]
    assert calls[0][0] == "POST" and calls[0][1] == "https://kaggle-tunnel.example/enroll"
    assert calls[0][2]["headers"]["X-OmniVoice-Token"] == "kaggle-secret-token"

    p = omni_client.post(
        f"/api/voice/omnivoice/{vid}/preview",
        json={"text": "Bhaiya kal shaam tak bhej dena", "language": "hinglish"},
        headers=headers,
    )
    assert p.status_code == 200
    assert calls[1][2]["json"]["language"] is None

    assert omni_client.delete(f"/api/voice/omnivoice/{vid}", headers=headers).status_code == 200
    assert calls[2][0] == "DELETE" and calls[2][1].endswith(f"/voices/{vid}")


def test_real_omnivoice_cloning_and_multilingual_accents(tmp_path, monkeypatch):
    local_model = Path(tempfile.gettempdir()) / "voiceflow-omni-qa-model"
    if not (local_model / "model.safetensors").is_file():
        pytest.skip("Local OmniVoice checkpoint not present in TEMP")

    own_dir = Path(__file__).resolve().parent / "data" / "own_voice"
    sample_wav = own_dir / "sample.wav"
    transcript_file = own_dir / "transcript.txt"
    consent_file = own_dir / "consent.txt"
    if not (sample_wav.is_file() and transcript_file.is_file() and consent_file.is_file()):
        pytest.skip("Place your own recorded sample.wav, transcript.txt, and consent.txt in backend/tests/data/own_voice/")

    transcript = transcript_file.read_text(encoding="utf-8").strip()
    consent = consent_file.read_text(encoding="utf-8").strip()
    assert transcript and consent

    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setenv("API_TOKEN", "own-voice-test-token-32chars-min")
    monkeypatch.setattr(auth, "API_TOKEN", "own-voice-test-token-32chars-min")
    monkeypatch.setenv("OMNIVOICE_STORAGE_DIR", str(tmp_path / "omni_real"))
    monkeypatch.setenv("OMNIVOICE_MODEL", str(local_model))
    monkeypatch.setattr(brain, "_transcribe_local", lambda wav_bytes, language=None: omnivoice_preview.PHRASES["en"])

    client = TestClient(main.app)
    headers_a = {"Authorization": "Bearer own-voice-test-token-32chars-min", "X-Tenant-ID": "tenant_a"}
    headers_b = {"Authorization": "Bearer own-voice-test-token-32chars-min", "X-Tenant-ID": "tenant_b"}

    res = client.post(
        "/api/voice/omnivoice",
        data={"name": "Own Voice", "language": "en"},
        files={"recording": ("sample.wav", sample_wav.read_bytes(), "audio/wav")},
        headers=headers_a,
    )
    assert res.status_code == 201, res.text
    voice_id = res.json()["id"]

    iso = client.post(
        f"/api/voice/omnivoice/{voice_id}/preview",
        json={"text": "Hello from VoiceGuru", "language": "en"},
        headers=headers_b,
    )
    assert iso.status_code == 404

    samples = [
        ("en", "Hello! Welcome to VoiceGuru clinic, how may I assist you today?"),
        ("hi", "नमस्ते! वॉयसगुरु क्लिनिक में आपका स्वागत है, मैं आपकी क्या मदद कर सकती हूँ?"),
        ("mr", "नमस्कार! व्हॉइसफ्लो क्लिनिकमध्ये तुमचे स्वागत आहे."),
        ("ta", "வணக்கம்! வாய்ஸ்ஃப்ளோ கிளினிக்கிற்கு வரவேற்கிறோம்."),
    ]
    for lang, text in samples:
        p = client.post(
            f"/api/voice/omnivoice/{voice_id}/preview",
            json={"text": text, "language": lang},
            headers=headers_a,
        )
        assert p.status_code == 200, f"{lang} failed: {p.text}"
        with wave.open(io.BytesIO(p.content)) as w:
            assert (w.getnchannels(), w.getsampwidth()) == (1, 2)
            frames = w.readframes(w.getnframes())
            assert len(frames) / (2 * w.getframerate()) >= 1.0
            pcm = struct.unpack(f"<{len(frames)//2}h", frames)
            assert (sum(x * x for x in pcm) / len(pcm)) ** 0.5 > 200

    assert client.delete(f"/api/voice/omnivoice/{voice_id}", headers=headers_a).json()["status"] == "purged"


def test_hindi_compound_digits_and_multilingual_external_stt_fallback(omni_client, monkeypatch):
    """Compound Hindi digits decode cleanly; external multilingual STT works with local fallback."""
    assert omnivoice_preview._consent_matches(
        "यह मेरी आवाज है और इस परीक्षण के लिए मेरी अनुमति है कोड चारसातएक",
        "यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है कोड चार सात एक",
    ) is True
    assert omnivoice_preview._consent_matches(
        "यह मेरी आवाज है मेरी आनुमति है कोड छे पांचतीन",
        "यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है कोड छह पांच तीन",
    ) is True
    # Garbled non-matching digits must still be rejected
    assert omnivoice_preview._consent_matches(
        "यह मेरी आवाज है आवाज है मेरी आनुमति है कोड ज है पाजतीन",
        "यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है कोड चार सात एक",
    ) is False

    headers = {"Authorization": "Bearer omni-test-token-32-chars-minimum", "X-Tenant-ID": "tenant_a"}
    ch = omni_client.post("/api/voice/omnivoice/challenge", json={"language": "hi"}, headers=headers).json()
    monkeypatch.setattr(omnivoice_preview, "_enroll_sync", lambda wav, ref, s, p: (s.write_bytes(wav), p.write_bytes(b"pt")))

    # When brain._transcribe_local is NOT patched and ALLOW_EXTERNAL_STT=True, use brain.transcribe_detailed
    monkeypatch.setattr(brain, "_allow_external_stt_runtime", lambda: True)
    seen_calls = []

    async def fake_transcribe_detailed(audio, filename="consent.wav", vocab="", language=None, fallback_language=None):
        seen_calls.append((filename, language, vocab))
        return ch["phrase"], "valid", "ok"

    monkeypatch.setattr(brain, "transcribe_detailed", fake_transcribe_detailed)
    r = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Sarvam Consent", "language": "hi", "challenge_id": ch["challenge_id"]},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    assert len(seen_calls) == 1
    assert seen_calls[0][1] == "hi"
    assert "कोड" in seen_calls[0][2]

    # New challenge: if external STT fails, fall back cleanly to local _transcribe_consent_local
    ch2 = omni_client.post("/api/voice/omnivoice/challenge", json={"language": "en"}, headers=headers).json()

    async def failing_external(*a, **kw):
        raise RuntimeError("upstream STT down")

    monkeypatch.setattr(brain, "transcribe_detailed", failing_external)
    monkeypatch.setattr(
        omnivoice_preview,
        "_transcribe_consent_local",
        lambda wav, lang: ch2["phrase"],
    )
    r2 = omni_client.post(
        "/api/voice/omnivoice",
        data={"name": "Fallback Consent", "language": "en", "challenge_id": ch2["challenge_id"]},
        files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")},
        headers=headers,
    )
    assert r2.status_code == 201, r2.text

    # Ready OmniVoice clones appear in GET /api/voice/library for the owning tenant only
    from app.speech import voice as _voice
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")
    monkeypatch.setattr(_voice, "PROVIDER", "sarvam")
    lib_resp = omni_client.get("/api/voice/library", headers=headers)
    assert lib_resp.status_code == 200, lib_resp.text
    ids_a = {item["id"] for item in lib_resp.json()}
    # This test authenticates with the shared API_TOKEN owner, which resolves to the
    # default workspace; cross-tenant isolation is covered by the session-based test above.
    assert any(i.startswith("omni:default:") for i in ids_a)
    assert not any(i.startswith("omni:tenant_b:") for i in ids_a)
