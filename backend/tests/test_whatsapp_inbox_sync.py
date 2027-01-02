from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.core import db
from app.core import events
from app.chat import whatsapp
from main import app


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "inbox.db"))
    db.init()
    monkeypatch.setattr(auth, "API_TOKEN", "owner-test-token")
    monkeypatch.setattr(whatsapp, "PROVIDER", "web")
    monkeypatch.setenv("WA_BRIDGE_TOKEN", "inbox-test-bridge-token")
    monkeypatch.setenv("AUTO_REPLY_MODE", "allowlist")
    return TestClient(app)


BRIDGE = {"X-Bridge-Token": "inbox-test-bridge-token", "X-Tenant-Id": "default"}
OWNER = {"Authorization": "Bearer owner-test-token"}
PHONE = "15550001111"


def entry(mid, text, ago=0, sender="them", kind="text"):
    return {"id": mid, "sender": sender, "type": kind, "text": text,
            "at": (datetime.now(timezone.utc) - timedelta(seconds=ago)).isoformat()}


def test_history_persists_without_replies_and_publishes_only_new_rows(inbox, monkeypatch):
    reply = AsyncMock()
    monkeypatch.setattr(whatsapp, "reply_to", reply)
    updates = []
    monkeypatch.setattr(events, "broadcast", lambda name, data: updates.append(name))
    rows = [entry("old", "private history", 9 * 86400), entry("mine", "Hi", 60, "us"),
            entry("voice", "Voice note", kind="audio")]
    threads = [{"from": PHONE, "name": "Friend", "messages": rows}]
    url = "/api/whatsapp/web/history"
    assert inbox.post(url, headers=OWNER, json={"threads": threads}).status_code == 401
    for count in (3, 0):
        response = inbox.post(url, headers=BRIDGE, json={"threads": threads})
        assert response.json() == {"threads": 1, "messages": count}
    assert updates == ["message_update"]
    reply.assert_not_awaited()
    assert db.pending_replies() == []
    summary = inbox.get("/api/conversations?summary=true", headers=OWNER).json()[0]
    assert summary["last"] == "🎤 Voice note"
    assert "messages" not in summary
    path = f"/api/conversations/{summary['id']}/messages"
    page = inbox.get(path, headers=OWNER, params={"limit": 2}).json()
    assert page["hasOlder"] and [m["from"] for m in page["messages"]] == ["owner", "them"]
    assert inbox.get(path, headers=OWNER).json()["messages"][0]["text"] == "[Purged: Retention policy]"


@pytest.mark.parametrize("history_first", [True, False])
def test_live_hi_and_backfill_share_one_row_and_one_reply(inbox, monkeypatch, history_first):
    db.set_auto_reply_global(True)
    db.set_allowlist([PHONE])
    reply = AsyncMock()
    monkeypatch.setattr(whatsapp, "reply_to", reply)
    row = entry("same-id", "hi")
    thread = {"from": PHONE, "name": "Friend", "messages": [row]}
    live = {**row, "from": PHONE, "name": "Friend"}
    if history_first:
        assert inbox.post("/api/whatsapp/web/history", headers=BRIDGE, json={"threads": [thread]}).json()["messages"] == 1
    for _ in range(2):
        assert inbox.post("/api/whatsapp/web/incoming", headers=BRIDGE, json=live).status_code == 200
    assert inbox.post("/api/whatsapp/web/history", headers=BRIDGE, json={"threads": [thread]}).json()["messages"] == 0
    reply.assert_awaited_once()
    messages = db.get_conversations()[0]["messages"]
    assert len(messages) == 1 and messages[0]["text"] == "hi"


def test_reconnected_chats_sort_by_message_time_and_device_echo_preserves_sent_reply(inbox):
    older = entry("old-chat", "old", 5 * 86400)
    mine = entry("outgoing-id", "hello", 20, "us")
    threads = [{"from": PHONE, "messages": [mine]}, {"from": "15550002222", "messages": [older]}]
    assert inbox.post("/api/whatsapp/web/history", headers=BRIDGE, json={"threads": threads}).json()["messages"] == 2
    assert db.add_message(PHONE, "us", "text", "hello", wa_id="outgoing-id", reply_status="sent")
    conversations = db.get_conversations()
    assert [c["phone"] for c in conversations] == [PHONE, "15550002222"]
    assert [m["from"] for m in conversations[0]["messages"]] == ["us"]


def test_backfill_matches_legacy_send_without_receipt_and_keeps_distinct_messages(inbox):
    sent = entry("old-receipt", "hello again", 120, "us")
    db.add_message(PHONE, "us", "text", sent["text"], at=sent["at"], reply_status="sent")
    repeated = entry("second-receipt", sent["text"], 60, "us")
    thread = {"from": PHONE, "messages": [sent, repeated]}
    assert inbox.post("/api/whatsapp/web/history", headers=BRIDGE, json={"threads": [thread]}).json()["messages"] == 1
    assert [m["from"] for m in db.get_conversations()[0]["messages"]] == ["us", "owner"]
