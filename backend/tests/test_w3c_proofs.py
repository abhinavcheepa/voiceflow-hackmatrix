import pytest
from unittest.mock import AsyncMock, patch
from app.core import db
from app.chat import whatsapp
from app.ai import brain
from app.calls import vapi
from app.security.outbound_http import check_outbound_url_policy


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_w3c.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    db.set_auto_reply_global(True)
    monkeypatch.setenv("AUTO_REPLY_MODE", "open")
    monkeypatch.setenv("ALLOW_EXTERNAL_STT", "false")
    monkeypatch.setenv("ALLOW_EXTERNAL_LLM", "false")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "false")
    monkeypatch.setenv("ALLOW_EXTERNAL_TELEPHONY", "false")


@pytest.mark.anyio
async def test_text_only_degraded_mode_when_tts_unavailable():
    """W3c Proof (F77): When TTS is unavailable/offline, WhatsApp auto-reply falls back
    to sending a text reply to the fake wa-bridge, and the caller is never dropped."""
    sender = "919876543210"
    db.set_allowlist([sender])
    sent_items = []

    async def fake_send_text(to, body):
        sent_items.append(("text", to, body))
        return {"id": "wa_text_receipt_001"}

    async def fake_send_voice(to, audio):
        sent_items.append(("voice", to, audio))
        return {"id": "wa_voice_receipt_001"}

    # Simulate voice note inbound message
    msg = {"from": sender, "audio": b"RIFFfakeaudio", "type": "audio", "id": "msg_in_01"}

    # Mock STT to return valid question, mock TTS to fail (simulating offline/disabled TTS)
    with patch("app.chat.whatsapp.send_text", side_effect=fake_send_text), \
         patch("app.chat.whatsapp.send_voice", side_effect=fake_send_voice), \
         patch("app.ai.brain.transcribe", new_callable=AsyncMock, return_value="dukaan kab khulegi?"), \
         patch("app.ai.brain.reply", new_callable=AsyncMock, return_value="Dukaan subah 10 baje khulegi."), \
         patch("app.speech.voice.synthesize", side_effect=RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false)")):

        await whatsapp.handle(msg)

        # Assert voice send was NOT called, text send WAS called with answer
        assert len(sent_items) == 1
        assert sent_items[0][0] == "text"
        assert sent_items[0][1] == sender
        assert sent_items[0][2] == "Dukaan subah 10 baje khulegi."

        # Verify database record reflects fallback
        with db.connect() as conn:
            row = conn.execute("SELECT body, kind, reply_status FROM messages WHERE sender='us'").fetchone()
            assert row["kind"] == "text"
            assert row["reply_status"] == "sent"
            assert "Dukaan subah 10 baje khulegi" in row["body"]


@pytest.mark.anyio
async def test_llm_degraded_mode_on_llm_failure():
    """W3c Proof (F78): When LLM is offline or unreachable, safe degraded canned reply
    is returned and owner notification is broadcast."""
    with patch("app.ai.brain._chat_once", side_effect=RuntimeError("All chat providers failed (connection refused)")):
        reply_text = await brain.reply("919876543210", "Dukaan ka time kya hai?")
        assert "automated assistant abhi maintenance mein hai" in reply_text
        assert "forward kar diya gaya hai" in reply_text


def test_outbound_http_central_policy_wrapper_blocks_external_requests():
    """W3c Proof (F78): All external HTTP calls are blocked when switches are OFF."""
    with pytest.raises(RuntimeError, match="blocked by policy \\(ALLOW_EXTERNAL_STT=false\\)"):
        check_outbound_url_policy("https://api.groq.com/openai/v1/audio/transcriptions", purpose="stt")

    with pytest.raises(RuntimeError, match="blocked by policy \\(ALLOW_EXTERNAL_LLM=false\\)"):
        check_outbound_url_policy("https://api.groq.com/openai/v1/chat/completions", purpose="llm")

    with pytest.raises(RuntimeError, match="blocked by policy \\(ALLOW_EXTERNAL_TTS=false\\)"):
        check_outbound_url_policy("https://api.elevenlabs.io/v1/text-to-speech", purpose="tts")

    with pytest.raises(RuntimeError, match="blocked by policy \\(ALLOW_EXTERNAL_TELEPHONY=false\\)"):
        check_outbound_url_policy("https://api.vapi.ai/call", purpose="telephony")

    # Local hosts are always allowed
    check_outbound_url_policy("http://127.0.0.1:8200/v1/stt", purpose="stt")
    check_outbound_url_policy("http://localhost:11434/v1/models", purpose="llm")
    check_outbound_url_policy("http://voice-core-api:8200/health", purpose="general")


@pytest.mark.anyio
async def test_vapi_external_telephony_switch_gate():
    """W3c Proof (F84): Vapi outbound call raises RuntimeError if ALLOW_EXTERNAL_TELEPHONY=false."""
    with patch.object(vapi, "ALLOW_EXTERNAL_TELEPHONY", False):
        with pytest.raises(RuntimeError, match="External telephony disabled by policy"):
            await vapi.create_call("+919876543210")
