import pytest
import os
import json
import sqlite3
from unittest.mock import AsyncMock, patch
from app.core import db
from app.chat import automation


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    test_db_path = str(tmp_path / "test_automation.db")
    monkeypatch.setattr(db, "DB_PATH", test_db_path)
    monkeypatch.setattr(automation, "connect", lambda: sqlite3.connect(test_db_path))
    automation.init_automation_tables()
    yield
    if os.path.exists(test_db_path):
        try:
            os.remove(test_db_path)
        except Exception:
            pass


@pytest.mark.anyio
async def test_emit_event_and_idempotency():
    payload = {"caller_phone": "+919999999999", "duration": 45}
    key = "idem_test_01"

    # 1. First emission
    evt1 = await automation.emit_event("telephony.call.ended", payload, idempotency_key=key)
    assert evt1.startswith("evt_")

    # 2. Duplicate emission with same idempotency key
    evt2 = await automation.emit_event("telephony.call.ended", payload, idempotency_key=key)
    assert evt2 == evt1

    # Verify event stored in DB
    with automation.connect() as conn:
        row = conn.execute("SELECT id, event_type, idempotency_key FROM events WHERE id = ?", (evt1,)).fetchone()
        assert row is not None
        assert row[1] == "telephony.call.ended"
        assert row[2] == key


@pytest.mark.anyio
async def test_rule_matching_and_dlq_routing():
    # Insert a rule: trigger on 'telephony.call.ended' when intent == 'enquiry'
    with automation.connect() as conn:
        conn.execute(
            """INSERT INTO automation_rules (id, name, trigger_event, conditions, actions, is_active, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (
                "rule_whatsapp_followup",
                "Send WhatsApp Follow-up",
                "telephony.call.ended",
                json.dumps([{"field": "intent", "value": "enquiry"}]),
                json.dumps([{"type": "send_whatsapp", "parameters": {"text": "Thank you for calling!"}}]),
                "2026-11-22T00:00:00"
            )
        )

    # Mock send_text to succeed
    with patch("app.chat.automation.whatsapp.send_text", new_callable=AsyncMock) as mock_send:
        # Event with intent='general' -> Should NOT match
        await automation.emit_event("telephony.call.ended", {"caller_phone": "+919999999999", "intent": "general"})
        mock_send.assert_not_called()

        # Event with intent='enquiry' -> SHOULD match and call send_text
        await automation.emit_event("telephony.call.ended", {"caller_phone": "+919999999999", "intent": "enquiry"})
        mock_send.assert_called_once_with("+919999999999", "Thank you for calling!")

    # Test DLQ on action failure
    with patch("app.chat.automation.whatsapp.send_text", side_effect=RuntimeError("Bridge connection down")):
        await automation.emit_event("telephony.call.ended", {"caller_phone": "+919999999999", "intent": "enquiry"})

        with automation.connect() as conn:
            dlq_rows = conn.execute("SELECT rule_id, error_message FROM automation_dlq").fetchall()
            assert len(dlq_rows) == 1
            assert dlq_rows[0][0] == "rule_whatsapp_followup"
            assert "Bridge connection down" in dlq_rows[0][1]

