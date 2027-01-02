"""Comprehensive fail-closed WhatsApp allowlist gate tests.

Validates that:
1. Non-allowed number gets ZERO sends in EVERY code path (direct, sweep, worker retry, worker follow-up, opt-out, resubscribe).
2. Empty allowlist = DEFAULT DENY = ZERO sends.
3. Every number format (+91, spaces, leading 0, 10-digit) normalizes in one place.
4. Group (@g.us), broadcast (@broadcast, status@broadcast), newsletter, and @lid are strictly denied.
5. Sweep after simulated restart marks non-allowed pending messages skipped_not_allowed with zero sends.
6. Opt-out/resubscribe to a non-allowed number sends no outgoing confirmation.
7. Toggle on/off round trip synchronizes allowlist and conversations atomically.
8. Allowlist persistence survives backend restart.
9. Decision log records every decision with masked phone and path.
"""

import pytest
from unittest.mock import AsyncMock, patch

from app.core import db
from app.chat import whatsapp
from app.core import worker


@pytest.fixture(autouse=True)
def clean_gate_state(monkeypatch, tmp_path):
    """Ensure clean isolated state for each test."""
    test_db = str(tmp_path / "test_gate.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    db.set_auto_reply_global(True)
    db.set_setting("automation_enabled", "on")
    monkeypatch.delenv("OWNER_PHONE", raising=False)
    monkeypatch.setenv("AUTO_REPLY_MODE", "allowlist")
    monkeypatch.setenv("TYPING_DELAY_MIN", "0")
    monkeypatch.setenv("TYPING_DELAY_MAX", "0")
    whatsapp.rate_limiter.reset()


@pytest.mark.anyio
async def test_non_allowed_zero_sends_across_all_paths():
    """A non-allowed number gets ZERO sends across all 6 auto-reply code paths."""
    allowed_phone = "919999900001"
    stranger = "919876543210"
    db.set_allowlist([allowed_phone])

    sent_messages = []

    async def fake_send_text(to, body):
        sent_messages.append(("text", to, body))
        return {"id": "mock_id"}

    async def fake_send_voice(to, audio):
        sent_messages.append(("voice", to, audio))
        return {"id": "mock_voice_id"}

    with patch("app.chat.whatsapp.send_text", side_effect=fake_send_text), \
         patch("app.chat.whatsapp.send_voice", side_effect=fake_send_voice), \
         patch("app.ai.brain.reply", new_callable=AsyncMock) as mock_brain:

        mock_brain.return_value = "Test response"

        # 1. Direct inbound webhook/bridge: whatsapp.handle
        sent_messages.clear()
        msg_inbound = {"from": stranger, "text": "Can I visit?", "type": "text", "id": "m1"}
        await whatsapp.handle(msg_inbound)
        assert len(sent_messages) == 0, "Direct inbound must NOT send reply to stranger"

        # Check message stored with needs_reply=0 and skipped_not_allowed
        with db.connect() as conn:
            row = conn.execute("SELECT needs_reply, reply_status FROM messages WHERE id=1").fetchone()
            assert row["needs_reply"] == 0
            assert row["reply_status"] == "skipped_not_allowed"

        # 2. Sweep: whatsapp.answer_pending with pending row
        sent_messages.clear()
        # Force a row with needs_reply=1 (e.g. simulated pre-fix state)
        mid = db.add_message(stranger, "them", "text", "Pending help", needs_reply=True)
        await whatsapp.answer_pending()
        assert len(sent_messages) == 0, "Sweep must NOT send reply to stranger"
        with db.connect() as conn:
            row_sweep = conn.execute("SELECT needs_reply, reply_status FROM messages WHERE id=?", (mid,)).fetchone()
            assert row_sweep["needs_reply"] == 0
            assert row_sweep["reply_status"] == "skipped_not_allowed"

        # 3. Worker retry_reply job
        sent_messages.clear()
        job_retry = {"id": 1, "job_type": "retry_reply", "payload": {"phone": stranger, "body": "retry"}}
        await worker._process_job(job_retry)
        assert len(sent_messages) == 0, "worker retry_reply must NOT send reply to stranger"

        # 4. Worker follow_up job
        sent_messages.clear()
        job_follow = {"id": 2, "job_type": "follow_up", "payload": {"phone": stranger, "text": "follow-up text"}}
        await worker._process_job(job_follow)
        assert len(sent_messages) == 0, "worker follow_up must NOT send message to stranger"

        # 5. Opt-out STOP message
        sent_messages.clear()
        msg_stop = {"from": stranger, "text": "STOP", "type": "text", "id": "m5"}
        await whatsapp.handle(msg_stop)
        assert len(sent_messages) == 0, "Opt-out STOP confirmation must NOT be sent to stranger"
        assert db.is_opted_out(stranger) is True

        # 6. Resubscribe START message
        sent_messages.clear()
        msg_start = {"from": stranger, "text": "START", "type": "text", "id": "m6"}
        await whatsapp.handle(msg_start)
        assert len(sent_messages) == 0, "Resubscribe START confirmation must NOT be sent to stranger"
        assert db.is_opted_out(stranger) is False


@pytest.mark.anyio
async def test_empty_allowlist_default_deny():
    """When allowlist is empty, default is DENY (nobody receives auto-replies)."""
    db.set_allowlist([])
    phone = "919999900001"

    sent = []
    async def fake_send(to, body):
        sent.append((to, body))
        return {"id": "1"}

    with patch("app.chat.whatsapp.send_text", side_effect=fake_send), \
         patch("app.ai.brain.reply", new_callable=AsyncMock):

        # Inbound
        await whatsapp.handle({"from": phone, "text": "Hello", "type": "text", "id": "e1"})
        assert len(sent) == 0

        # Sweep
        db.add_message(phone, "them", "text", "Help", needs_reply=True)
        await whatsapp.answer_pending()
        assert len(sent) == 0

        # Worker
        await worker._process_job({"id": 10, "job_type": "follow_up", "payload": {"phone": phone, "text": "Hi"}})
        assert len(sent) == 0


def test_number_formats_normalized():
    """All phone number variations normalize and match the single allowlist."""
    db.set_allowlist(["919876543210"])

    variants = [
        "+91 98765 43210",
        "09876543210",
        "9876543210",
        "+91-98765-43210",
        "919876543210",
    ]

    for v in variants:
        dec = db.may_auto_reply(phone=v)
        assert dec.allowed is True, f"Variant {v} must be allowed"

    # Different number is denied
    assert db.may_auto_reply(phone="919876543219").allowed is False


def test_groups_broadcasts_and_lid_denied():
    """Groups, broadcasts, newsletter, and unresolved @lid are strictly denied."""
    db.set_allowlist(["919876543210"])

    assert db.may_auto_reply(phone="12345-67890@g.us").allowed is False
    assert db.may_auto_reply(chat_id="12345-67890@g.us").allowed is False
    assert db.may_auto_reply(phone="919876543210", is_group=True).allowed is False
    assert db.may_auto_reply(phone="status@broadcast").allowed is False
    assert db.may_auto_reply(phone="news@newsletter").allowed is False
    assert db.may_auto_reply(phone="123456789012345@lid").allowed is False


@pytest.mark.anyio
async def test_sweep_after_simulated_restart_marks_skipped_not_allowed():
    """Simulated restart: existing pending messages for non-allowed numbers are marked skipped."""
    db.set_allowlist(["919999900001"])
    non_allowed_numbers = ["919876543210", "919876543211", "919876543212"]

    msg_ids = []
    for p in non_allowed_numbers:
        mid = db.add_message(p, "them", "text", f"Old message from {p}", needs_reply=True)
        msg_ids.append(mid)

    sent = []
    with patch("app.chat.whatsapp.send_text", side_effect=lambda to, body: sent.append((to, body))):
        await whatsapp.answer_pending()

    assert len(sent) == 0, "Sweep must not send any reply to non-allowed numbers"

    with db.connect() as conn:
        for mid in msg_ids:
            row = conn.execute("SELECT needs_reply, reply_status FROM messages WHERE id=?", (mid,)).fetchone()
            assert row["needs_reply"] == 0
            assert row["reply_status"] == "skipped_not_allowed"


def test_toggle_on_off_round_trip():
    """Per-chat toggle adds/removes phone from allowlist and sets auto_reply in one transaction."""
    phone = "919876543210"
    db.set_allowlist([])

    # Initially not allowed
    assert db.is_in_allowlist(phone) is False
    assert db.may_auto_reply(phone=phone).allowed is False

    # Turn ON
    res_on = db.set_auto_reply_for(phone, True)
    assert res_on["enabled"] is True
    assert db.is_in_allowlist(phone) is True
    assert phone in db.get_allowlist()
    assert db.may_auto_reply(phone=phone).allowed is True

    # Check conversation in DB
    with db.connect() as conn:
        ar = conn.execute("SELECT auto_reply FROM conversations WHERE phone=?", (phone,)).fetchone()[0]
        assert ar == 1

    # Turn OFF
    res_off = db.set_auto_reply_for(phone, False)
    assert res_off["enabled"] is False
    assert db.is_in_allowlist(phone) is False
    assert phone not in db.get_allowlist()
    assert db.may_auto_reply(phone=phone).allowed is False

    with db.connect() as conn:
        ar = conn.execute("SELECT auto_reply FROM conversations WHERE phone=?", (phone,)).fetchone()[0]
        assert ar == 0


def test_allowlist_survives_backend_restart(tmp_path):
    """Allowlist persists in database across simulated process restarts."""
    test_db = str(tmp_path / "restart_test.db")
    with patch.object(db, "DB_PATH", test_db):
        db.init()
        test_numbers = ["919876543210", "919123456789"]
        db.set_allowlist(test_numbers)
        assert db.get_allowlist() == test_numbers

    # Simulate fresh process opening the same DB file
    with patch.object(db, "DB_PATH", test_db):
        restored_allowlist = db.get_allowlist()
        assert restored_allowlist == test_numbers
        assert db.is_in_allowlist("919876543210") is True
        assert db.is_in_allowlist("919123456789") is True
        assert db.is_in_allowlist("919999999999") is False


@pytest.mark.anyio
async def test_decision_log_recorded():
    """Decision log stores masked phone, path, decision, and reason."""
    db.set_allowlist(["919999900001"])
    stranger = "919876543210"

    with patch("app.chat.whatsapp.send_text", new_callable=AsyncMock):
        await whatsapp.handle({"from": stranger, "text": "Hello stranger", "type": "text", "id": "d1"})

    decisions = db.get_recent_decisions(10)
    assert len(decisions) >= 1
    recent = decisions[0]
    assert recent["decision"] == "denied"
    assert recent["masked_phone"] == "91****3210"
    assert "not on allowlist" in recent["reason"]
    # Message body MUST NOT be present in decision log
    assert "Hello stranger" not in str(recent)


def test_retention_purge_redacts_old_non_allowed_messages():
    """Non-allowed message bodies older than retention threshold are purged."""
    from datetime import datetime, timezone, timedelta
    stranger = "919876543210"
    mid = db.add_message(stranger, "them", "text", "Secret sensitive text", needs_reply=False, reply_status="skipped_not_allowed")

    # Set created_at to 10 days ago
    old_time = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (old_time, mid))

    # Purge with default 7 days retention
    purged_count = db.purge_old_non_allowed_messages(days=7)
    assert purged_count == 1

    with db.connect() as conn:
        row = conn.execute("SELECT body FROM messages WHERE id = ?", (mid,)).fetchone()
        assert row["body"] == "[Purged: Retention policy]"


def test_toggle_endpoint_returns_unified_state_and_updates_allowlist(monkeypatch):
    """PUT /api/conversations/{phone}/auto-reply returns immediate server state and updates allowlist."""
    from starlette.testclient import TestClient
    from app.security import auth
    from main import app
    monkeypatch.setattr(auth, "API_TOKEN", "")
    client = TestClient(app)
    phone = "919876543210"

    # Turn ON
    res_on = client.put(f"/api/conversations/{phone}/auto-reply", json={"enabled": True})
    assert res_on.status_code == 200
    data_on = res_on.json()
    assert data_on["enabled"] is True
    assert phone in data_on["allowlist"]
    assert db.is_in_allowlist(phone) is True

    # Turn OFF
    res_off = client.put(f"/api/conversations/{phone}/auto-reply", json={"enabled": False})
    assert res_off.status_code == 200
    data_off = res_off.json()
    assert data_off["enabled"] is False
    assert phone not in data_off["allowlist"]
    assert db.is_in_allowlist(phone) is False


@pytest.mark.anyio
async def test_first_message_from_allowed_number_creates_row_with_auto_reply_1_and_replies():
    """First message from an allowed number with no prior conversation row creates it with auto_reply=1 and replies."""
    phone = "919876543210"
    db.set_allowlist([phone])

    # Ensure no conversation exists initially
    with db.connect() as conn:
        assert conn.execute("SELECT 1 FROM conversations WHERE phone = ?", (phone,)).fetchone() is None

    sent = []
    async def fake_send(to, body):
        sent.append((to, body))
        return {"id": "wamid.NEW_CONV_REPLY"}

    with patch("app.chat.whatsapp.send_text", side_effect=fake_send), \
         patch("app.ai.brain.reply", new_callable=AsyncMock) as mock_brain:
        mock_brain.return_value = "Namaste, how can I help you?"

        msg = {"from": phone, "text": "Hello, first time contacting!", "type": "text", "id": "m_first"}
        await whatsapp.handle(msg)

        # 1. Reply must be sent
        assert len(sent) == 1
        assert sent[0][0] == phone
        assert "Namaste" in sent[0][1]

    # 2. Conversation row must exist with auto_reply=1
    with db.connect() as conn:
        row = conn.execute("SELECT auto_reply FROM conversations WHERE phone = ?", (phone,)).fetchone()
        assert row is not None
        assert row["auto_reply"] == 1


@pytest.mark.anyio
async def test_purge_runs_on_startup_and_daily_worker(monkeypatch):
    """Purge function executes on main startup and daily worker tick."""
    from datetime import datetime, timezone, timedelta
    import main
    monkeypatch.setattr(main.auth, "API_TOKEN", "")

    # Create old skipped message
    stranger = "919876543210"
    mid = db.add_message(stranger, "them", "text", "Old sensitive content", needs_reply=False, reply_status="skipped_not_allowed")
    old_time = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (old_time, mid))

    # Verify startup purges it
    with patch("main.run_startup_self_check", new_callable=AsyncMock), \
         patch("app.ai.brain.preload_local_model"), \
         patch("app.chat.whatsapp.answer_pending", new_callable=AsyncMock), \
         patch("app.chat.whatsapp.sweep_forever", new_callable=AsyncMock), \
         patch("app.speech.voice.warm_up", new_callable=AsyncMock), \
         patch("app.core.worker.run_forever", new_callable=AsyncMock):
        await main.startup()

    with db.connect() as conn:
        row = conn.execute("SELECT body FROM messages WHERE id = ?", (mid,)).fetchone()
        assert row["body"] == "[Purged: Retention policy]"


def test_conversations_list_visibility_and_badges():
    """get_conversations returns ALL conversations (allowed or not) with correct status badges."""
    allowed_phone = "919876543210"
    stranger_phone = "919876543211"
    opted_phone = "919876543212"
    group_phone = "12345678-group@g.us"

    db.set_allowlist([allowed_phone])
    db.set_auto_reply_for(allowed_phone, True)

    db.add_message(stranger_phone, "them", "text", "Hi from stranger")
    db.add_message(opted_phone, "them", "text", "STOP")
    db.opt_out(opted_phone, "stop")
    db.add_message(group_phone, "them", "text", "Group announcement")

    convs = db.get_conversations()
    assert len(convs) >= 4, "ALL conversations must be visible in the list"

    conv_map = {c["phone"]: c for c in convs}
    assert conv_map[allowed_phone]["badge"] == "allowed"
    assert conv_map[stranger_phone]["badge"] == "not_allowed"
    assert conv_map[opted_phone]["badge"] == "opted_out"
    assert conv_map[group_phone]["badge"] == "group_denied"


def test_conversation_name_fallback_never_blank():
    """Conversations without a contact name fall back to Unknown (<phone>), never blank."""
    phone = "919876543210"
    db.add_message(phone, "them", "text", "Hello", name=None)

    convs = db.get_conversations()
    target = next(c for c in convs if c["phone"] == phone)
    assert target["name"] == f"Unknown ({phone})"
    assert target["rawName"] is None or target["rawName"] == ""


@pytest.mark.anyio
async def test_outbound_messages_stored_with_reply_status():
    """Every outbound reply (sent or throttled/failed) is stored with reply_status."""
    phone = "919876543210"
    db.set_allowlist([phone])
    db.set_auto_reply_for(phone, True)

    sent = []
    async def fake_send(to, body):
        sent.append((to, body))
        return {"id": "wamid.OUTBOUND_1"}

    with patch("app.chat.whatsapp.send_text", side_effect=fake_send), \
         patch("app.ai.brain.reply", new_callable=AsyncMock) as mock_brain:
        mock_brain.return_value = "Successful outbound reply"

        # 1. Normal reply -> reply_status='sent'
        await whatsapp.reply_to(phone, "Customer", "Inquiry", False, "English")
        assert len(sent) == 1

        with db.connect() as conn:
            row = conn.execute(
                """SELECT m.reply_status, m.failed FROM messages m 
                   JOIN conversations c ON m.conversation_id = c.id 
                   WHERE c.phone=? AND m.sender='us' ORDER BY m.id DESC LIMIT 1""",
                (phone,)
            ).fetchone()
            assert row["reply_status"] == "sent"
            assert row["failed"] == 0

        # 2. Rate limit throttled -> reply_status='failed', failed=1
        with patch("app.chat.whatsapp.rate_limiter.check", return_value="too many requests"):
            await whatsapp.reply_to(phone, "Customer", "Second inquiry", False, "English")

        with db.connect() as conn:
            row_failed = conn.execute(
                """SELECT m.reply_status, m.failed, m.body FROM messages m 
                   JOIN conversations c ON m.conversation_id = c.id 
                   WHERE c.phone=? AND m.sender='us' ORDER BY m.id DESC LIMIT 1""",
                (phone,)
            ).fetchone()
            assert row_failed["reply_status"] == "failed"
            assert row_failed["failed"] == 1
            assert "rate-limited" in row_failed["body"]


def test_system_info_endpoint(monkeypatch):
    """GET /api/system/info returns db_path, commit_hash, version, and live_allowlist_count."""
    from starlette.testclient import TestClient
    from app.security import auth
    from main import app
    monkeypatch.setattr(auth, "API_TOKEN", "")
    client = TestClient(app)

    db.set_allowlist(["919876543210"])
    res = client.get("/api/system/info")
    assert res.status_code == 200
    data = res.json()
    assert "db_path" in data
    assert "commit_hash" in data
    assert data["version"] == "1.0.0"
    assert data["live_allowlist_count"] == 1


