"""Tests for Part N2: NVIDIA Magpie Multilingual TTS Integration.
Mocks only: no network calls, no real keys.
"""
import anyio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from app.speech import voice


def test_magpie_language_mapping():
    """Verify BCP-47 normalization for Magpie TTS."""
    assert voice._to_magpie_locale("hi") == "hi-IN"
    assert voice._to_magpie_locale("hi-IN") == "hi-IN"
    assert voice._to_magpie_locale("en") == "en-US"
    assert voice._to_magpie_locale("en-US") == "en-US"


def test_magpie_synthesize_mock_success(monkeypatch):
    """Verify Magpie TTS synthesizes audio with valid headers and data payload."""
    async def _test():
        monkeypatch.setenv("NVIDIA_KEY_TTS", "nvapi-mock-tts-key")
        dummy_wav = b"RIFF" + b"\x00" * 100

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = dummy_wav

        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=mock_resp)

        with patch("app.speech.voice.httpx.AsyncClient") as mock_cls:
            mock_cls.return_value.__aenter__.return_value = mock_client
            audio = await voice._magpie_speak("Namaste, aapka swagat hai.", locale="hi-IN")
            assert audio == dummy_wav

            call_args = mock_client.post.call_args
            headers = call_args[1]["headers"]
            data = call_args[1]["data"]

            assert headers["Authorization"] == "Bearer nvapi-mock-tts-key"
            assert data["language"] == "hi-IN"
            assert data["sample_rate_hz"] == "44100"
            assert data["encoding"] == "LINEAR_PCM"

    anyio.run(_test)


def test_magpie_synthesize_error_handling(monkeypatch):
    """Verify Magpie TTS raises cleanly on HTTP 500 without crashing process."""
    async def _test():
        monkeypatch.setenv("NVIDIA_KEY_TTS", "nvapi-mock-tts-key")

        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"

        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=mock_resp)

        with patch("app.speech.voice.httpx.AsyncClient") as mock_cls:
            mock_cls.return_value.__aenter__.return_value = mock_client
            with pytest.raises(RuntimeError, match="Magpie TTS failed"):
                await voice._magpie_speak("Testing failure", locale="hi-IN")

    anyio.run(_test)


def test_magpie_fallback_when_edge_fails(monkeypatch):
    """When Edge TTS fails, Magpie TTS acts as resilient cloud fallback."""
    async def _test():
        monkeypatch.setenv("VOICE_PROVIDER", "edge")
        monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
        monkeypatch.setenv("NVIDIA_ENABLED", "1")
        monkeypatch.setenv("NVIDIA_KEY_TTS", "nvapi-mock-tts-key")
        dummy_wav = b"RIFF_MAGPIE_FALLBACK_AUDIO"

        with patch("app.speech.voice._edge_speak", side_effect=RuntimeError("Edge TTS connection dropped")), \
             patch("app.speech.voice._magpie_speak", new_callable=AsyncMock, return_value=dummy_wav) as mock_magpie:
            audio = await voice.synthesize("Hello, testing Magpie fallback", language="Hindi")
            assert audio == dummy_wav
            mock_magpie.assert_called_once()

    anyio.run(_test)
