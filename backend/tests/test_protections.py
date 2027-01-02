"""Nothing secret in the logs, no strange website reading the API, no old message running twice."""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from app.core import db
from app.security import logsafe
import main
from app.calls import vapi
from app.chat import whatsapp
from test_security_layers import _in, _login, site  # noqa: F401

SENDER = "919812345670"


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "main.db"))
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    monkeypatch.setattr(db, "_TENANTS_DIR", str(tmp_path / "tenants"))
    db.init()
    db.init_platform()


# --- logs ---------------------------------------------------------------

@pytest.mark.parametrize("line, secret", [
    ("login password=gulab-jamun-77 failed", "gulab-jamun-77"),
    ('{"api_key": "sk_live_abcdef123456"}', "sk_live_abcdef123456"),
    ("Authorization: Bearer abc.def-ghi_jkl=", "abc.def-ghi_jkl"),
    ("GET /api/events?ticket=Zx81kQ-9 HTTP/1.1", "Zx81kQ-9"),
    ("GET /api/whatsapp/webhook?hub.verify_token=mera-token&hub.challenge=1", "mera-token"),
    ("WebSocket /api/phone/stream/AbC_123-xyz [accepted]", "AbC_123-xyz"),
    ("GET /api/contacts?q=%2B919812345670 200", "9812345670"),
    ("reply sent to 919812345670", "9812345670"),
    ("mail to ramesh.kumar@example.com bounced", "ramesh.kumar"),
    ("otp: 482913", "482913"),
])
def test_secrets_never_reach_a_log_line(line, secret):
    assert secret not in logsafe.clean(line)


@pytest.mark.parametrize("line", [
    "Uvicorn running on http://127.0.0.1:8000", "GET /api/calls?limit=50 200", "tokens used: 412 of 900", "backup 2026-12-29 done in 4.2 s",
    '{"id": "5f0c", "ms": 1734567890, "status": 200}', "call 7f3a9b1c-1234-4cde-9876543210ab ended",
])
def test_ordinary_lines_stay_readable(line):
    assert logsafe.clean(line) == line


def test_every_handler_is_covered_even_the_text_of_an_error(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "sk_abc123_secretvalue")
    try:
        raise ValueError("refused sk_abc123_secretvalue")
    except ValueError as e:
        record = logging.LogRecord("x", logging.ERROR, "", 0, "password=%s", ("hunter2hunter2",), (ValueError, e, e.__traceback__))
    text = logging.StreamHandler().format(record)
    assert "ValueError" in text and "secretvalue" not in text and "hunter2" not in text


# --- who may read the API -----------------------------------------------

def test_only_listed_websites_may_read_the_api():
    assert main._allowed_origins(None, production=True) == []
    assert main._allowed_origins(None, production=False) == ["http://localhost:5174", "http://127.0.0.1:5174"]
    assert main._allowed_origins("https://voiceguru.in/, *", production=True) == ["https://voiceguru.in"]
    r = TestClient(main.app).get("/api/plans", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


# --- a message runs once ------------------------------------------------

def test_a_recorded_webhook_cannot_be_used_again(data, monkeypatch):
    now = time.time()
    monkeypatch.setattr(db.time, "time", lambda: now)
    assert db.webhook_is_new("plivo", "n1")
    assert db.webhook_is_new("plivo", "n1")  # the sender's own retry a moment later
    now += 31
    assert not db.webhook_is_new("plivo", "n1")
    assert db.webhook_is_new("plivo", "n2")


def test_an_old_vapi_message_is_refused(data, monkeypatch):
    monkeypatch.setattr(vapi, "WEBHOOK_SECRET", "s" * 32)
    def send(kind, age):
        return TestClient(main.app).post("/api/vapi/webhook", headers={"X-Vapi-Secret": "s" * 32}, json={"message": {
            "type": kind, "timestamp": (time.time() - age) * 1000, "call": {"id": "c1"}, "status": "ended"}}).status_code
    assert [send("status-update", 5), send("status-update", 600)] == [200, 409]


def _meta(wa_id, age_hours=0, **more):
    sent = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    body = {"id": wa_id, "from": SENDER, "timestamp": str(int(sent.timestamp())), "type": "text", "text": {"body": "Dukaan khuli hai?"}, **more}
    return whatsapp.parse({"entry": [{"changes": [{"value": {"messages": [body]}}]}]})[0]


def test_a_whatsapp_message_is_answered_once_and_never_a_day_late(data, monkeypatch):
    answered, heard = [], []
    async def reply(*a, **k): answered.append(a)
    async def transcribe(*a, **k): heard.append(1); return "Dukaan khuli hai?"
    async def download(*a): return b"ogg"
    monkeypatch.setattr(whatsapp, "reply_to", reply)
    monkeypatch.setattr(whatsapp, "download_media", download)
    monkeypatch.setattr(whatsapp.brain, "transcribe", transcribe)
    monkeypatch.setattr(db, "may_auto_reply", lambda **k: db.AutoReplyDecision(True, "allowed"))
    voice_note = _meta("wamid.1", type="audio", audio={"id": "m1"})
    asyncio.run(whatsapp.handle(voice_note))
    asyncio.run(whatsapp.handle(voice_note))
    assert (len(answered), len(heard)) == (1, 1)
    asyncio.run(whatsapp.handle(_meta("wamid.2", age_hours=25)))
    assert len(answered) == 1
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2  # the late one is still kept


def test_impossible_input_gets_a_plain_answer_not_a_crash(site):
    """All found by the attack scan (security.yml)."""
    mine = _in(_login(site))
    assert site.get(f"/api/calls?limit={10 ** 30}", headers=mine).status_code == 422
    r = site.post("/api/evals", headers=mine, json={"name": "x", "rubric": "y", "turns": "z", "agent_id": 999999})
    assert r.status_code == 409 and "FOREIGN" not in r.text


@pytest.mark.parametrize("path", ["/api/auth/bootstrap", "/api/customer/login"])
def test_a_shop_id_with_strange_letters_is_refused(site, monkeypatch, path):
    """It goes into the login cookie, where a control character crashed the answer."""
    body = {"username": "owner", "passphrase": "a-long-enough-passphrase-1", "credential": "x", "tenant_id": "\x19\u00cf.b"}
    monkeypatch.setenv("API_TOKEN", "t" * 40)
    r = site.post(path, headers={"Authorization": "Bearer " + "t" * 40}, json=body)
    assert r.status_code == 422
