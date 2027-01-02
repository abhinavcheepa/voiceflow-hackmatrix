"""VoiceGuru entry points against the VoiceStudio 0.5.8 HTTP contract."""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.speech import studio
from app.speech import voice


@pytest.fixture
def upstream(monkeypatch):
    def install(handler):
        monkeypatch.setattr(studio, "_client", lambda timeout: httpx.AsyncClient(
            base_url="http://studio.test", transport=httpx.MockTransport(handler)))
    return install


def test_workspace_auth_identity_and_frame_policy(monkeypatch, upstream):
    monkeypatch.setattr(auth, "API_TOKEN", "dashboard-test-key")
    monkeypatch.setenv("VOICESTUDIO_PUBLIC_URL", "https://studio.example")
    monkeypatch.setenv("VOICESTUDIO_API_KEY", "studio-test-key")

    def handler(req):
        if req.url.path == "/.well-known/voicestudio-speech":
            return httpx.Response(200, json={"protocol": "voicestudio.speech.v1", "service_version": "0.5.8"})
        assert req.url.path == "/"
        return httpx.Response(200, headers={"content-type": "text/html", "x-frame-options": "DENY"},
                              text='<html><div id="root"></div></html>')

    upstream(handler)
    client = TestClient(main.app)
    assert client.get("/api/studio/status").status_code == 401
    headers = {"Authorization": "Bearer dashboard-test-key"}
    result = client.get("/api/studio/status", headers=headers)
    assert result.status_code == 200
    assert result.json()["web"] and result.json()["online"]
    assert result.json()["workspaceUrl"] == "https://studio.example"
    assert not result.json()["embeddable"] and not result.json()["desktop"]
    assert "studio-test-key" not in result.text
    assert client.post("/api/studio/desktop", headers=headers).status_code == 403


def test_switch_rejects_other_service(monkeypatch, upstream):
    upstream(lambda req: httpx.Response(200, json={"object": "list", "data": []}))
    monkeypatch.setattr(auth, "API_TOKEN", "")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    before = db.get_setting("voice_provider")
    res = TestClient(main.app).post("/api/models/switch", json={"type": "tts", "model_id": studio.TTS})
    assert res.status_code == 503
    assert voice.PROVIDER == "edge" and db.get_setting("voice_provider") == before


def test_voice_profile_preview_and_transcription(monkeypatch, upstream):
    monkeypatch.setenv("VOICE_PROVIDER", studio.TTS)
    monkeypatch.setattr(voice, "PROVIDER", studio.TTS)
    monkeypatch.setattr(voice, "circuit_breaker", voice.TTSCircuitBreaker())
    monkeypatch.setattr(brain, "STT_PROVIDER", studio.ASR)
    old_profile = db.get_setting(voice.VOICE_ID_KEY)
    speech = b"ID3" + bytes(512)

    def handler(req):
        if req.url.path == "/v1/audio/voices":
            return httpx.Response(200, json={"voices": [
                {"voice_id": "ash", "name": "Ash", "type": "openai_alias"},
                {"voice_id": "sample", "name": "Sample", "type": "profile", "language": "en"}]})
        if req.url.path == "/v1/audio/speech":
            assert json.loads(req.content) == {"model": "tts-1", "voice": "sample", "language": "en",
                                               "response_format": "mp3", "input": "Sample phrase"}
            return httpx.Response(200, content=speech, headers={"content-type": "audio/mpeg"})
        assert req.url.path == "/v1/audio/transcriptions"
        assert b'filename="note.mp3"' in req.content and b"whisper-1" in req.content
        assert speech in req.content and b'form-data; name="language"' in req.content
        return httpx.Response(200, json={"text": "Sample phrase"})

    upstream(handler)
    assert [p["id"] for p in asyncio.run(voice.library())] == ["default", "sample"]
    voice.select("sample", "Sample")
    assert voice.profile()["voiceId"] == "sample"
    assert db.get_setting(voice.VOICE_ID_KEY) == old_profile
    assert asyncio.run(voice.synthesize("Sample phrase", "English")) == speech
    assert asyncio.run(brain.transcribe_detailed(speech, language="en")) == ("Sample phrase", "valid", "ok")


def test_service_error_cannot_be_played_as_audio(upstream):
    upstream(lambda req: httpx.Response(200, json={"text": "model is warming up"}))
    with pytest.raises(studio.StudioError, match="playable audio"):
        asyncio.run(studio.speak("Sample", "default", "en"))


def test_port_discovery_rejects_remote_record(tmp_path, monkeypatch):
    monkeypatch.delenv("VOICESTUDIO_URL", raising=False)
    monkeypatch.setenv("VOICESTUDIO_USER_DATA", str(tmp_path))
    record = tmp_path / "backend.json"
    record.write_text(json.dumps({"schema": 1, "url": "http://127.0.0.1:5182", "remote": False}))
    assert studio._service_url() == "http://127.0.0.1:5182"
    record.write_text(json.dumps({"schema": 1, "url": "http://example.org:5182", "remote": False}))
    assert studio._service_url() == "http://127.0.0.1:3900"
