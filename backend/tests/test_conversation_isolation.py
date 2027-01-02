"""Unit tests ensuring complete conversation isolation between distinct contacts."""
import pytest
from unittest.mock import AsyncMock, patch

from app.core import db
from app.chat import whatsapp


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_isolation.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    monkeypatch.setenv("TYPING_DELAY_MIN", "0")
    monkeypatch.setenv("TYPING_DELAY_MAX", "0")
    monkeypatch.setenv("AUTO_REPLY_MODE", "allowlist")
    whatsapp.rate_limiter.reset()
    return test_db


def test_contact_history_isolation():
    """Contact A and Contact B must have completely isolated message histories."""
    phone_a = "919000000001"
    phone_b = "919000000002"

    # Add messages for Contact A
    db.add_message(phone_a, "them", "text", "Secret info for Contact A")
    db.add_message(phone_a, "us", "text", "Acknowledged A")

    # Add messages for Contact B
    db.add_message(phone_b, "them", "text", "Secret info for Contact B")
    db.add_message(phone_b, "us", "text", "Acknowledged B")

    # Verify history for Contact A
    history_a = " ".join(db.messages_for(phone_a))
    assert "Secret info for Contact A" in history_a
    assert "Acknowledged A" in history_a
    assert "Secret info for Contact B" not in history_a
    assert "Acknowledged B" not in history_a

    # Verify history for Contact B
    history_b = " ".join(db.messages_for(phone_b))
    assert "Secret info for Contact B" in history_b
    assert "Acknowledged B" in history_b
    assert "Secret info for Contact A" not in history_b
    assert "Acknowledged A" not in history_b


@pytest.mark.anyio
async def test_auto_reply_context_isolation():
    """LLM reply generation for Contact A receives only Contact A's context."""
    phone_a = "919000000001"
    phone_b = "919000000002"
    db.set_allowlist([phone_a, phone_b])

    db.add_message(phone_a, "them", "text", "My order number is ORD-1111")
    db.add_message(phone_a, "us", "text", "Tracking ORD-1111")

    db.add_message(phone_b, "them", "text", "My order number is ORD-2222")

    with patch("app.ai.brain.reply", new_callable=AsyncMock) as mock_llm, \
         patch("app.chat.whatsapp.send_text", new_callable=AsyncMock) as mock_send, \
         patch("app.ai.rag.answer_query", return_value={"tier": "T1_FAQ_MATCH"}), \
         patch("app.ai.rag.rag_context_block", return_value=""):
        mock_llm.return_value = "Order status response"

        # Handle inbound message from Contact B
        await whatsapp.handle({
            "id": "wamid.ISOLATE_B",
            "from": phone_b,
            "type": "text",
            "text": "What is my order number?",
        })

        assert mock_llm.called
        call_phone = mock_llm.call_args[0][0]
        call_msg = mock_llm.call_args[0][1]

        # First argument to brain.reply must be phone_b
        assert call_phone == phone_b
        assert "What is my order number?" in call_msg


def test_idempotent_sweep_claim_isolation():
    """Atomic claim prevents duplicate processing across concurrent workers."""
    phone = "919000000001"
    db.set_allowlist([phone])

    msg_id = db.add_message(phone, "them", "text", "Test idempotency", needs_reply=True)
    assert msg_id is not None

    # First claim succeeds
    claimed_first = db.claim_pending_reply(msg_id)
    assert claimed_first is True

    # Second concurrent claim must fail
    claimed_second = db.claim_pending_reply(msg_id)
    assert claimed_second is False
