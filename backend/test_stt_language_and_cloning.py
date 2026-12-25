"""Tests for STT language constraint, doctor --cloning, WhatsApp web mode failure,
and WhatsApp trace logging.
"""
import io
import os
import sys
import logging
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

sys.path.insert(0, os.path.dirname(__file__))

import brain
import doctor
import db
import voice
import whatsapp


@pytest.mark.anyio
async def test_stt_groq_outlier_language_retries_with_fallback(monkeypatch):
    """When Groq detects an outlier language (e.g. Icelandic 'is' for 'Hello'),
    it retries with the effective fallback language ('en').
    """
    calls = []

    async def mock_post(client, url, headers=None, files=None, data=None, timeout=None):
        calls.append(dict(data))
        mock_resp = MagicMock()
        if len(calls) == 1:
            # First attempt: misdetected as Icelandic 'is'
            mock_resp.json.return_value = {
                "text": "Halló!",
                "language": "is",
                "duration": 0.8,
                "segments": [{"no_speech_prob": 0.05, "text": "Halló!"}],
            }
        else:
            # Second attempt: forced fallback to English
            mock_resp.json.return_value = {
                "text": "Hello!",
                "language": "en",
                "duration": 0.8,
                "segments": [{"no_speech_prob": 0.05, "text": "Hello!"}],
            }
        return mock_resp

    monkeypatch.setattr(brain, "_post", mock_post)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "stt_backend", lambda: "groq")
    monkeypatch.setattr(brain, "GROQ_KEY", "gsk_dummy_test_key")

    # Audio sample (WAV header)
    audio = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"

    result = await brain.transcribe(audio, "test.wav", fallback_language="en")
    assert result == "Hello!"
    assert len(calls) == 2
    assert "language" not in calls[0] or calls[0]["language"] is None
    assert calls[1]["language"] == "en"


@pytest.mark.anyio
async def test_hindi_taken_for_urdu_is_heard_again_as_hindi(monkeypatch):
    """Seen on a live line: about one Hindi question in eight came back in Urdu script and got no answer."""
    async def mock_post(client, url, headers=None, files=None, data=None, timeout=None):
        hindi = data.get("language") == "hi"
        text = "क्या मैं अपनी माँ को ला सकता हूँ?" if hindi else "کیا میں اپنی ماں کو لا سکتا ہوں"
        return MagicMock(json=lambda: {"text": text, "language": "hindi" if hindi else "urdu", "duration": 3.1,
                                       "segments": [{"text": text, "no_speech_prob": 0.01}]})

    monkeypatch.setattr(brain, "_post", mock_post)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "stt_backend", lambda: "groq")
    monkeypatch.setattr(brain, "GROQ_KEY", "gsk_dummy_test_key")
    heard = await brain.transcribe(b"RIFF" + b"\x00" * 40, "turn.wav", fallback_language="hi")
    assert heard == "क्या मैं अपनी माँ को ला सकता हूँ?"


@pytest.mark.anyio
async def test_stt_language_hindi_english_hinglish_hints(monkeypatch):
    """Bilingual Hindi/English/Hinglish hints are passed in STT prompt."""
    captured_prompts = []

    async def mock_post(client, url, headers=None, files=None, data=None, timeout=None):
        captured_prompts.append(data.get("prompt", ""))
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "text": "नमस्ते",
            "language": "hi",
            "duration": 2.5,
            "segments": [{"no_speech_prob": 0.01}],
        }
        return mock_resp

    monkeypatch.setattr(brain, "_post", mock_post)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "stt_backend", lambda: "groq")
    monkeypatch.setattr(brain, "GROQ_KEY", "gsk_dummy_test_key")

    audio = b"RIFF" + b"\x00" * 40
    res = await brain.transcribe(audio, "hindi.wav", vocab="Kanishk")
    assert "Hindi, English, Hinglish" in captured_prompts[0]
    assert "Kanishk" in captured_prompts[0]
    assert res == "नमस्ते"


def test_doctor_whatsapp_web_mode_fails_offline_or_empty_allowlist(monkeypatch):
    """In WhatsApp web mode, bridge Offline or allowlist empty must be FAIL."""
    import urllib.request
    monkeypatch.setenv("WHATSAPP_PROVIDER", "web")
    monkeypatch.setenv("AUTO_REPLY_MODE", "allowlist")
    monkeypatch.setattr(db, "get_allowlist", lambda: [])
    # Guarantee bridge offline regardless of whether a local bridge is running
    def fake_urlopen(*args, **kwargs):
        raise urllib.error.URLError("connection refused")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    # Case 1: Bridge unreachable + empty allowlist -> FAIL
    res = doctor.check_whatsapp()
    assert res["status"] == "FAIL"
    assert "Start wa-bridge" in res["fix"]
    assert "allowlist" in res["fix"]


def test_doctor_cloning_deep_check():
    """check_cloning_deep returns structured verification of all cloning parts."""
    res = doctor.check_cloning_deep()
    assert res["name"] == "Voice Cloning (--cloning)"
    assert res["status"] in ("OK", "FAIL")
    assert "checkpoints_v2" in res["message"]
    assert "PyTorch" in res["message"]


@pytest.mark.anyio
async def test_whatsapp_trace_logs_emitted(caplog):
    """WhatsApp message handling emits structured [whatsapp:trace] log lines."""
    caplog.set_level(logging.INFO)

    import time
    msg = {
        "id": f"trace-test-{time.time()}",
        "from": "919876543210",
        "name": "Rohan",
        "type": "text",
        "text": "Hello, need appointment",
    }

    with patch("whatsapp.reply_to", new_callable=AsyncMock) as mock_reply:
        with patch("db.auto_reply_block", return_value=""):
            with patch("db.is_opted_out", return_value=False):
                with patch("db.auto_reply_global", return_value=True):
                    with patch("db.get_setting", return_value="on"):
                        await whatsapp.handle(msg)

    logs = [rec.message for rec in caplog.records if "[whatsapp:trace]" in rec.message]
    assert any("stored:" in l for l in logs)
    assert any("handle() decision:" in l for l in logs)


@pytest.mark.anyio
async def test_voice_logging_actual_voice_used(caplog, monkeypatch):
    """Synthesize logs the exact voice used on every turn."""
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setattr(voice, "circuit_breaker", voice.TTSCircuitBreaker())

    with patch("voice._edge_speak", new_callable=AsyncMock, return_value=b"fake-mp3"):
        await voice.synthesize("Namaste", language="Hindi", as_voice="hi-IN-SwaraNeural")

    logs = [rec.message for rec in caplog.records if "Reply synthesized using Edge voice" in rec.message]
    assert len(logs) >= 1
    assert "hi-IN-SwaraNeural" in logs[0]


def test_to_iso_lang_guards():
    """to_iso_lang returns None for unknown / unmapped strings, and 'hi' for Hinglish."""
    assert brain.to_iso_lang("unknown") is None
    assert brain.to_iso_lang("foobar") is None
    assert brain.to_iso_lang("Hinglish") == "hi"
    assert brain.to_iso_lang("hinglish") == "hi"
    assert brain.to_iso_lang("Hindi") == "hi"
    assert brain.to_iso_lang("English") == "en"
    assert brain.to_iso_lang(None) is None
    assert brain.to_iso_lang("") is None


@pytest.mark.anyio
async def test_hindi_audio_after_english_misdetection_still_sends_no_forced_en(monkeypatch):
    """Hindi audio after an English misdetection still sends no forced 'en' to STT."""
    import webcall

    stt_calls = []

    async def mock_transcribe(audio, filename, vocab="", language=None, fallback_language=None):
        stt_calls.append({"language": language, "fallback_language": fallback_language})
        brain.last_stt_status = "valid"
        return "नमस्ते मुझे डॉक्टर से मिलना है"

    monkeypatch.setattr(brain, "transcribe", mock_transcribe)

    ws = MagicMock()
    ws.send_json = AsyncMock()

    # Create session with unconstrained / default agent
    sess = webcall.Session()
    sess.agent = {"id": 1, "name": "Front desk"}
    sess.vocab = "VoiceGuru"

    # Turn 1: Short acoustic hallucination ("here.") misdetected as English
    sess.language = "English"  # simulate what happened in the bug

    # Turn 2: Caller speaks Hindi
    fake_audio = b"RIFF" + b"\x00" * 8000
    mock_respond = AsyncMock()
    monkeypatch.setattr(webcall, "respond", mock_respond)
    with patch.object(sess.recorder, "add"):
        await webcall.handle_turn(ws, sess, fake_audio)

    # Verification: STT transcribe must NOT have been called with language="en"!
    assert len(stt_calls) == 1
    assert stt_calls[0]["language"] is None, f"Expected language=None (auto), got {stt_calls[0]['language']}"


def test_language_refusal_and_fallback_texts():
    """Refusal and fallback messages adapt to caller's language and script."""
    import webcall

    # 1. Hindi with Devanagari script query -> Devanagari Hindi text
    hi_dev_fallback = webcall.get_fallback_text("Hindi", heard="नमस्ते मुझे डॉक्टर से मिलना है")
    assert "परेशानी" in hi_dev_fallback
    assert "कोशिश करें" in hi_dev_fallback

    hi_dev_refusal = webcall.get_refusal_text("Hindi", heard="दांत का चार्ज क्या है?")
    assert "माफ़ कीजिए" in hi_dev_refusal
    assert "पुष्टि" in hi_dev_refusal

    # 2. Hinglish (Latin script) -> Latin script Hinglish
    hinglish_fallback = webcall.get_fallback_text("Hinglish", heard="Appointment chahiye tha")
    assert "takleef" in hinglish_fallback or "try karein" in hinglish_fallback

    hinglish_refusal = webcall.get_refusal_text("Hinglish", heard="Kya discount chal raha hai")
    assert "Maaf kijiye" in hinglish_refusal
    assert "confirm" in hinglish_refusal

    # 3. English query -> English text
    en_fallback = webcall.get_fallback_text("English", heard="Hello, can I speak to the doctor?")
    assert "difficulties" in en_fallback or "try again" in en_fallback

    en_refusal = webcall.get_refusal_text("English", heard="What is the discount rate?")
    assert "apologize" in en_refusal
    assert "confirm" in en_refusal


@pytest.mark.anyio
async def test_strict_single_language_agent_forces_stt_lang(monkeypatch):
    """Only agents explicitly flagged strict single-language force STT language; normal agents auto-detect."""
    import webcall

    stt_calls = []

    async def mock_transcribe(audio, filename, vocab="", language=None, fallback_language=None):
        stt_calls.append({"language": language})
        brain.last_stt_status = "valid"
        return "Doctor appointment"

    monkeypatch.setattr(brain, "transcribe", mock_transcribe)

    ws = MagicMock()
    ws.send_json = AsyncMock()
    fake_audio = b"RIFF" + b"\x00" * 4000
    monkeypatch.setattr(webcall, "respond", AsyncMock())

    # Case A: Default agent without strict_language -> STT language is None (auto-detect)
    sess_auto = webcall.Session()
    sess_auto.agent = {"id": 1, "name": "General Agent", "language": "Hindi"}
    with patch.object(sess_auto.recorder, "add"):
        await webcall.handle_turn(ws, sess_auto, fake_audio)
    assert stt_calls[-1]["language"] is None, "Non-strict agent must NOT force STT language"

    # Case B: Agent flagged strict_language=True -> STT language is forced ("hi")
    sess_strict = webcall.Session()
    sess_strict.agent = {"id": 2, "name": "Strict Hindi Agent", "language": "Hindi", "strict_language": True}
    with patch.object(sess_strict.recorder, "add"):
        await webcall.handle_turn(ws, sess_strict, fake_audio)
    assert stt_calls[-1]["language"] == "hi", "Strict language agent MUST force 2-letter ISO STT language"

    # Case C: Agent flagged strict_single_language=True with English -> STT language is forced ("en")
    sess_strict_en = webcall.Session()
    sess_strict_en.agent = {"id": 3, "name": "Strict English Agent", "language": "English", "strict_single_language": True}
    with patch.object(sess_strict_en.recorder, "add"):
        await webcall.handle_turn(ws, sess_strict_en, fake_audio)
    assert stt_calls[-1]["language"] == "en", "Strict English agent MUST force 'en'"


