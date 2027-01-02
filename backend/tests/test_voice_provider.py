"""Tests for S2 (strict VOICE_PROVIDER validation) and S3 (Sarvam TTS provider)."""
import importlib
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.speech import voice


def test_unknown_voice_provider_raises_on_reload(monkeypatch):
    """S2: Unknown VOICE_PROVIDER must fail loudly on reload instead of silently falling back to Cartesia."""
    monkeypatch.setenv("VOICE_PROVIDER", "nonsense_provider")
    try:
        with pytest.raises(RuntimeError, match="is not supported"):
            importlib.reload(voice)
    finally:
        monkeypatch.setenv("VOICE_PROVIDER", "edge")
        importlib.reload(voice)


@pytest.mark.anyio
async def test_unknown_voice_provider_raises_in_synthesize(monkeypatch):
    """S2: synthesize() rejects unsupported dynamic VOICE_PROVIDER without falling back."""
    monkeypatch.setenv("VOICE_PROVIDER", "nonsense_provider")
    with pytest.raises(RuntimeError, match="is not supported"):
        await voice.synthesize("Namaste", language="hi", as_voice="ritu")


@pytest.mark.anyio
async def test_sarvam_speak_success_timeout_and_auth_errors(monkeypatch):
    """S3: _sarvam_speak handles 200 MP3 decode, timeout retries, and 401/402 failures."""
    from app.security import outbound_http
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(outbound_http, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setenv("SARVAM_API_KEY", "sk_test_mock_key")
    voice.clear_phrase_cache()

    fake_mp3 = b"ID3SARVAM_MOCK_MP3"
    ok_resp = MagicMock(status_code=200, content=fake_mp3)

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=ok_resp)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("app.speech.voice.httpx.AsyncClient", return_value=mock_client):
        out = await voice._sarvam_speak("Namaste ji", "ritu", "hi")
    assert out == fake_mp3

    # Auth failure (401)
    voice.clear_phrase_cache()
    err_resp = MagicMock(status_code=401, text="Unauthorized key")
    mock_client.post = AsyncMock(return_value=err_resp)
    with patch("app.speech.voice.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(RuntimeError, match="HTTP 401"):
            await voice._sarvam_speak("Namaste error test", "ritu", "hi")

    # Timeout twice
    voice.clear_phrase_cache()
    mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
    with patch("app.speech.voice.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(RuntimeError, match="did not respond within"):
            await voice._sarvam_speak("Namaste timeout test", "ritu", "hi")

    # One bad moment (a dropped line, a busy server) must not cost the caller a sentence
    for hiccup in (httpx.ReadError("dropped"), MagicMock(status_code=503, text="busy")):
        voice.clear_phrase_cache()
        mock_client.post = AsyncMock(side_effect=[hiccup, ok_resp])
        with patch("app.speech.voice.httpx.AsyncClient", return_value=mock_client):
            assert await voice._sarvam_speak("Namaste phir se", "ritu", "hi") == fake_mp3
