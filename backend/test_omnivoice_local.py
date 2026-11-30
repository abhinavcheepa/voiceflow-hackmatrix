"""Tests for local backend OmniVoice cloning & multilingual accent previews."""
from __future__ import annotations

import io
import os
import struct
import tempfile
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import auth
import brain
import db
import main
import omnivoice_preview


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
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    monkeypatch.setenv("OMNIVOICE_STORAGE_DIR", str(tmp_path / "omni_store"))
    db_path = str(tmp_path / "omni_test.db")
    monkeypatch.setattr(db, "DB_PATH", db_path)
    db.init()
    return TestClient(main.app)


def test_workspace_open_in_dev_without_api_token(omni_client):
    r = omni_client.get("/api/voice/omnivoice")
    assert r.status_code == 200
    body = r.json()
    assert body["unavailable"] is None
    assert "hi" in body["phrases"]
    assert "en" in body["phrases"]
    assert len(body["preview_languages"]) >= 600
    assert body["voices"] == []


def test_omnivoice_blocked_in_production(omni_client, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setattr(auth, "ENV", "production")
    monkeypatch.setattr(auth, "IS_PROD", True)
    r = omni_client.get("/api/voice/omnivoice")
    # In production without API_TOKEN, middleware returns 401; with token, unavailable is non-empty
    assert r.status_code in (200, 401)
    if r.status_code == 200:
        assert r.json()["unavailable"]


@pytest.mark.parametrize("result,expected", [("", 422), ("I do not consent", 422), (None, 503)])
def test_enrollment_requires_local_consent(omni_client, monkeypatch, tmp_path, result, expected):
    def transcribe(audio, language):
        if result is None:
            raise RuntimeError("Recognizer offline")
        return result

    monkeypatch.setattr(brain, "_transcribe_local", transcribe)
    r = omni_client.post("/api/voice/omnivoice", data={"name": "QA", "language": "en"},
                         files={"recording": ("consent.wav", _make_sine_wav(), "audio/wav")})
    assert r.status_code == expected
    assert not list((tmp_path / "omni_store").rglob("*.pt"))


def test_real_omnivoice_cloning_and_multilingual_accents(tmp_path, monkeypatch):
    local_model = Path(tempfile.gettempdir()) / "voiceflow-omni-qa-model"
    if not (local_model / "model.safetensors").is_file():
        pytest.skip("Local OmniVoice checkpoint not present in TEMP")

    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    monkeypatch.setenv("OMNIVOICE_STORAGE_DIR", str(tmp_path / "omni_real"))
    monkeypatch.setenv("OMNIVOICE_MODEL", str(local_model))

    # Generate a real spoken English reference WAV using edge-tts if available, else skip
    edge_tts = pytest.importorskip("edge_tts")
    import asyncio

    ref_mp3 = tmp_path / "ref_en.mp3"

    async def _tts():
        comm = edge_tts.Communicate(omnivoice_preview.PHRASES["en"], "en-IN-NeerjaNeural")
        await comm.save(str(ref_mp3))

    try:
        asyncio.run(_tts())
    except Exception as exc:
        pytest.skip(f"Edge TTS unavailable offline: {exc}")

    # Stub STT to return exact consent phrase (network may be offline in tests)
    def _fake_transcribe(wav_bytes, language=None):
        return omnivoice_preview.PHRASES["en"]

    monkeypatch.setattr(brain, "_transcribe_local", _fake_transcribe)

    client = TestClient(main.app)
    en_bytes = ref_mp3.read_bytes()
    res = client.post(
        "/api/voice/omnivoice",
        data={"name": "Neerja Clone", "language": "en"},
        files={"recording": ("consent.mp3", en_bytes, "audio/mpeg")},
        headers={"X-Tenant-ID": "tenant_a"},
    )
    assert res.status_code == 201, res.text
    voice_id = res.json()["id"]

    # Tenant isolation: tenant_b cannot preview tenant_a's voice
    iso = client.post(
        f"/api/voice/omnivoice/{voice_id}/preview",
        json={"text": "Hello from VoiceFlow", "language": "en"},
        headers={"X-Tenant-ID": "tenant_b"},
    )
    assert iso.status_code == 404

    # Preview in multiple languages/accents (English, Hindi, Marathi, Tamil)
    samples = [
        ("en", "Hello! Welcome to VoiceFlow clinic, how may I assist you today?"),
        ("hi", "नमस्ते! वॉयसफ्लो क्लिनिक में आपका स्वागत है, मैं आपकी क्या मदद कर सकती हूँ?"),
        ("mr", "नमस्कार! व्हॉइसफ्लो क्लिनिकमध्ये तुमचे स्वागत आहे."),
        ("ta", "வணக்கம்! வாய்ஸ்ஃப்ளோ கிளினிக்கிற்கு வரவேற்கிறோம்."),
    ]
    for lang, text in samples:
        p = client.post(
            f"/api/voice/omnivoice/{voice_id}/preview",
            json={"text": text, "language": lang},
            headers={"X-Tenant-ID": "tenant_a"},
        )
        assert p.status_code == 200, f"{lang} failed: {p.text}"
        assert p.headers["content-type"].startswith("audio/wav")
        with wave.open(io.BytesIO(p.content)) as w:
            assert w.getnchannels() == 1
            assert w.getsampwidth() == 2
            sr = w.getframerate()
            frames = w.readframes(w.getnframes())
            duration = len(frames) / (2 * sr)
            assert duration >= 1.0, f"{lang} audio too short: {duration}s"
            pcm = struct.unpack(f"<{len(frames)//2}h", frames)
            rms = (sum(x * x for x in pcm) / len(pcm)) ** 0.5
            assert rms > 200, f"{lang} audio nearly silent: rms={rms}"

    # Delete purges files
    d = client.delete(f"/api/voice/omnivoice/{voice_id}", headers={"X-Tenant-ID": "tenant_a"})
    assert d.status_code == 200
    assert d.json()["status"] == "purged"

