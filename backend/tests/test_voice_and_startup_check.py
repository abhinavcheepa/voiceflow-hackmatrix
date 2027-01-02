import pytest
import os
from unittest.mock import patch
from starlette.testclient import TestClient
import main
from app.ai import brain
from app.speech import voice
from app.speech import recording


def test_stt_status_structure():
    """stt_status returns structured details of current transcription backend."""
    status = brain.stt_status()
    assert "status" in status
    assert status["backend"] in ("local", "groq")
    if status["backend"] == "local":
        assert "model" in status
        assert "compute" in status


def test_tts_status_structure():
    """tts_status returns structured details of current TTS provider."""
    status = voice.tts_status()
    assert "status" in status
    assert "provider" in status
    assert status["status"] in ("ok", "fail", "unknown")


def test_ffmpeg_status_structure():
    """ffmpeg_status reports whether ffmpeg executable is available."""
    status = recording.ffmpeg_status()
    assert "status" in status
    assert status["status"] in ("ok", "fail")
    if status["status"] == "ok":
        assert os.path.exists(status["path"])


def test_llm_status_structure():
    """llm_status reports whether chat LLM credentials are configured."""
    status = brain.llm_status()
    assert "status" in status
    assert status["status"] in ("ok", "fail")


@pytest.mark.anyio
async def test_startup_self_check_returns_all_components():
    """run_startup_self_check inspects STT, TTS, ffmpeg, LLM, and WhatsApp."""
    chk = await main.run_startup_self_check()
    assert "stt" in chk
    assert "tts" in chk
    assert "ffmpeg" in chk
    assert "llm" in chk
    assert "whatsapp" in chk


def test_health_endpoint_exposes_self_check():
    """GET /health exposes ffmpeg availability and structured self_check."""
    client = TestClient(main.app)
    token = main.auth.issue_session("default")[0]
    res = client.get("/health", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    data = res.json()
    assert "ffmpeg" in data
    assert "self_check" in data
    assert "stt" in data["self_check"]
    assert "tts" in data["self_check"]
    assert "ffmpeg" in data["self_check"]
    assert "llm" in data["self_check"]


def test_whisper_model_env_configurable(monkeypatch):
    """WHISPER_MODEL and WHISPER_COMPUTE configure the model and compute type."""
    monkeypatch.setenv("WHISPER_MODEL", "base")
    monkeypatch.setenv("WHISPER_COMPUTE", "int8")
    status = brain.stt_status()
    if status["backend"] == "local":
        assert status["model"] == "base"
        assert status["compute"] == "int8"


@pytest.mark.anyio
async def test_edge_tts_failure_provides_clear_error_message(monkeypatch):
    """When edge_tts fails with connection error, synthesize raises clear error message."""
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    # Real keys in .env must not let another provider answer
    monkeypatch.setattr("app.speech.provider_router.order", lambda *a: (["edge"], "manual"))
    with patch("app.speech.voice._edge_speak", side_effect=RuntimeError("Edge TTS failed (no internet / speech.platform.bing.com unreachable)")):
        with pytest.raises(RuntimeError) as exc_info:
            await voice.synthesize("Hello")
        assert "no internet" in str(exc_info.value) or "unreachable" in str(exc_info.value)


@pytest.mark.anyio
async def test_edge_tts_attempts_fallback_voice_on_primary_failure(monkeypatch):
    """When primary voice fails, _edge_speak attempts fallback voice before giving up."""
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    calls = []

    class MockComm:
        def __init__(self, text, voice_id, rate="+0%", pitch="+0Hz", volume="+0%"):
            self.voice_id = voice_id
            calls.append(voice_id)

        async def stream(self):
            if len(calls) < 2:
                # Primary voice fails on attempt 1
                raise RuntimeError("Primary voice error")
            # Retry with same voice succeeds on attempt 2
            yield {"type": "audio", "data": b"fallback_audio_bytes"}

    monkeypatch.setattr("edge_tts.Communicate", MockComm)
    voice.clear_phrase_cache()
    # Call _edge_speak with primary hi-IN-SwaraNeural and locale hi
    res = await voice._edge_speak("Namaste", "hi-IN-SwaraNeural", "hi")
    assert res == b"fallback_audio_bytes"
    assert calls == ["hi-IN-SwaraNeural", "hi-IN-SwaraNeural"]




def test_mask_error_masks_sensitive_tokens():
    """mask_error prevents API keys and bearer tokens from leaking into logs or errors."""
    from app.calls import webcall
    err_str = "Error: Groq request failed with key gsk_abcdef1234567890 and Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    masked = webcall.mask_error(err_str)
    assert "gsk_abcdef1234567890" not in masked
    assert "gsk_***" in masked
    assert "Bearer ***" in masked


@pytest.mark.anyio
async def test_webcall_llm_failure_does_not_blame_mic(monkeypatch):
    """When LLM provider fails, webcall does NOT blame the caller's mic (sun nahi paayi)

    and instead emits a distinct server-issue message, masking any raw tokens in logs.
    """
    from unittest.mock import AsyncMock
    from app.calls import webcall

    mock_ws = AsyncMock()
    session = webcall.Session()

    spoken_texts = []
    async def mock_speak(ws, sess, text, *args, **kwargs):
        spoken_texts.append(text)

    monkeypatch.setattr(webcall, "speak", mock_speak)
    with patch("app.ai.brain.reply", side_effect=RuntimeError("Groq 500 server error: gsk_testsecret123456")):
        await webcall.respond(mock_ws, session, "kya haal hai")

    # Verify no mic blaming
    for spoken in spoken_texts:
        assert "sun nahi paayi" not in spoken
        assert "sun nahi paaya" not in spoken
        assert "takleef" in spoken

    # Verify error sent to client is generic (Fix B.1: browser never sees provider exception text)
    error_sent = False
    for call in mock_ws.send_json.call_args_list:
        payload = call[0][0]
        if payload.get("type") == "error":
            error_sent = True
            assert "gsk_testsecret123456" not in payload.get("text", "")
            assert "Groq 500" not in payload.get("text", "")
            assert payload.get("text") == "Abhi thodi takleef hai, thodi der mein try karein."
    assert error_sent


@pytest.mark.anyio
async def test_greeting_namaste_is_spoken(monkeypatch):
    """F175 regression: standalone 'Namaste' must not be stripped by emoji-class descriptions."""
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    from unittest.mock import AsyncMock
    clean, _, _ = voice.speech_text("Namaste")
    assert "namaste" in clean.lower()
    with patch("app.speech.voice._edge_speak", new_callable=AsyncMock, return_value=b"NAMASTE_MP3") as mock_edge:
        out = await voice.synthesize("Namaste", language="Hindi")
        assert out == b"NAMASTE_MP3"
        mock_edge.assert_called_once()


@pytest.mark.anyio
async def test_sarvam_tts_and_cloning_preserved(monkeypatch):
    """Sarvam Bulbul v3 synthesis works when configured, and clone: voices still route to _clone_speak."""
    from unittest.mock import AsyncMock
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "sk_test_dummy_key")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    voice.circuit_breaker.reset() if hasattr(voice.circuit_breaker, "reset") else None

    st = voice.tts_status()
    assert st["provider"] == "sarvam"
    assert st["status"] == "ok"
    assert st["voice"] == "ritu"

    with patch("app.speech.voice._sarvam_speak", new_callable=AsyncMock, return_value=b"SARVAM_MP3") as mock_sarvam:
        out = await voice.synthesize("Namaste, main madad kar sakti hoon.", language="Hindi")
        assert out == b"SARVAM_MP3"
        mock_sarvam.assert_called_once()

    with patch("app.speech.voice._clone_speak", new_callable=AsyncMock, return_value=b"CLONED_MP3") as mock_clone:
        out_c = await voice.synthesize("Meri aawaz.", language="Hindi", as_voice="clone:owner1")
        assert out_c == b"CLONED_MP3"
        mock_clone.assert_called_once()


@pytest.mark.anyio
async def test_assistant_speak_streams_sentences(monkeypatch):
    """My Assistant speak() streams audio per sentence so first audio plays immediately."""
    from unittest.mock import AsyncMock, MagicMock
    from app.calls import webcall
    monkeypatch.setattr(webcall, "voice", voice)

    mock_ws = MagicMock()
    mock_ws.send_json = AsyncMock()
    mock_ws.send_bytes = AsyncMock()

    session = MagicMock()
    session.id = "WEB-ASSIST-1"
    session.live = False
    session.assistant = True
    session.agent = {"name": "drishty"}
    session.voice_language = "Hindi"
    session._interrupted_turn = False
    session.recorder = MagicMock()

    with patch("app.speech.voice.synthesize", new_callable=AsyncMock, side_effect=[b"AUDIO1", b"AUDIO2"]) as mock_syn:
        await webcall.speak(mock_ws, session, "Bill ban gaya hai. WhatsApp par bhej diya.")
        assert mock_syn.call_count == 2
        assert mock_ws.send_bytes.call_count == 2

