"""Stage T1 tests: message provenance, bot-fingerprint exclusion, placeholders, lifecycle, and migration."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.ai import tools
from app.chat import whatsapp
from app.core import worker


@pytest.fixture
def prov_db(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setattr(auth, "API_TOKEN", "prov-test-token-32-chars-minimum")
    monkeypatch.setattr(whatsapp, "rate_limiter", whatsapp.WhatsAppRateLimiter())
    monkeypatch.setattr(whatsapp, "PROVIDER", "web")
    test_db = str(tmp_path / "provenance.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    return test_db


def test_migration_fresh_and_legacy_db_schema(tmp_path, monkeypatch):
    # 1. Fresh DB has messages.origin and contact_styles(tenant_id, phone) with status='pending'
    fresh_path = str(tmp_path / "fresh.db")
    monkeypatch.setattr(db, "DB_PATH", fresh_path)
    db.init()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        assert "origin" in cols
        cs_cols = {r[1]: r[4] for r in conn.execute("PRAGMA table_info(contact_styles)")}
        assert {"tenant_id", "phone", "enabled", "status", "example_phrases", "locked"} <= set(cs_cols)
        assert cs_cols["status"] == "'pending'"
        ver = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        assert ver >= 6

    # 2. Legacy DB (without origin or contact_styles) upgrades cleanly preserving data
    legacy_path = str(tmp_path / "legacy.db")
    raw = sqlite3.connect(legacy_path)
    raw.executescript(
        """
        CREATE TABLE conversations (id INTEGER PRIMARY KEY, name TEXT, phone TEXT UNIQUE, updated_at TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id INTEGER, sender TEXT, kind TEXT, body TEXT, created_at TEXT);
        CREATE TABLE agents (id INTEGER PRIMARY KEY, name TEXT, prompt TEXT, greeting TEXT, is_default INTEGER, created_at TEXT);
        INSERT INTO conversations (id, name, phone, updated_at) VALUES (1, 'Amit', '919876540001', '2026-12-01T10:00:00Z');
        INSERT INTO messages (id, conversation_id, sender, kind, body, created_at) VALUES (1, 1, 'them', 'text', 'Hello', '2026-12-01T10:00:00Z');
        INSERT INTO agents (id, name, prompt, greeting, is_default, created_at) VALUES (1, 'Bot', 'P', 'G', 1, '2026-12-01T10:00:00Z');
        """
    )
    raw.commit()
    raw.close()

    monkeypatch.setattr(db, "DB_PATH", legacy_path)
    db.init()
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        assert "origin" in cols
        assert conn.execute("SELECT origin FROM messages WHERE id = 1").fetchone()[0] is None
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='contact_styles'").fetchone()
        conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        contact_cols = {r[1] for r in conn.execute("PRAGMA table_info(contacts)")}
        assert "tenant_id" in conv_cols
        assert "tenant_id" in contact_cols


def test_bot_echo_with_and_without_wa_id_never_becomes_human_phone(prov_db):
    phone = "919876540002"
    db.add_to_allowlist(phone)
    now = datetime.now(timezone.utc)

    # Bot sent with wa_id
    db.add_message(phone, "us", "text", "Booking confirmed sir", at=now.isoformat(), wa_id="wamid.bot.1", origin="ai")
    # Bot sent without wa_id (legacy / missing receipt)
    db.add_message(phone, "us", "text", "Namaste! How can I help?", at=(now - timedelta(minutes=2)).isoformat(), origin="ai")

    # Bridge echoes:
    # 1) Same wa_id -> skipped cleanly
    # 2) Different wa_id, same normalized body (case + extra spaces) within +/- 5 min -> NOT human_phone
    # 3) Genuine owner typed message from phone -> MUST be human_phone
    threads = [{
        "from": phone,
        "name": "Rahul",
        "messages": [
            {"id": "wamid.bot.1", "sender": "us", "type": "text", "text": "Booking confirmed sir", "at": now.isoformat()},
            {"id": "bridge_diff_1", "sender": "us", "type": "text", "text": "  namaste!   how can i help? ", "at": (now - timedelta(minutes=1)).isoformat()},
            {"id": "bridge_real_owner", "sender": "us", "type": "text", "text": "haan bhai shaam ko milte h", "at": (now + timedelta(minutes=1)).isoformat()},
        ],
    }]

    count, touched = db.import_whatsapp_history_detailed(threads)
    assert count >= 1
    assert phone in touched

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT wa_id, sender, origin, body FROM messages ORDER BY id"
        ).fetchall()

    by_id = {r["wa_id"]: dict(r) for r in rows}
    assert by_id["wamid.bot.1"]["origin"] == "ai"
    assert by_id["wamid.bot.1"]["sender"] == "us"
    assert by_id["bridge_diff_1"]["origin"] != "human_phone"
    assert by_id["bridge_real_owner"]["sender"] == "owner"
    assert by_id["bridge_real_owner"]["origin"] == "human_phone"


def test_voice_reply_and_placeholders_not_training_text(prov_db):
    phone = "919876540003"
    db.add_to_allowlist(phone)
    now = datetime.now(timezone.utc)

    # Bot sends a voice reply storing spoken text under kind='voice'
    db.add_message(phone, "us", "voice", "Aapka order kal aayega", at=now.isoformat(), wa_id="wamid.voice.1", origin="ai")
    # Bridge history stores voice note with body='Voice note' and type='audio'
    db.import_whatsapp_history_detailed([{
        "from": phone,
        "name": "VoiceUser",
        "messages": [
            {"id": "bridge.voice.1", "sender": "us", "type": "audio", "text": "Voice note", "at": (now + timedelta(seconds=5)).isoformat()},
        ],
    }])

    assert db.is_training_text("Aapka order kal aayega", "voice") is False
    assert db.is_training_text("Voice note", "voice") is False
    assert db.is_training_text("Voice note", "text") is False
    assert db.is_training_text("[Voice note]", "text") is False
    assert db.is_training_text("[Purged: Retention policy]", "text") is False
    assert db.is_training_text("[auto-reply rate-limited: 10s]", "text") is False
    assert db.is_training_text("[Reply failed to send]", "text") is False
    assert db.is_training_text("   ", "text") is False
    assert db.is_training_text("haan bhai kal aata hoon", "text") is True


@pytest.mark.anyio
@pytest.mark.parametrize("writer", ["whatsapp", "tools", "worker", "main_dashboard"])
async def test_origin_set_by_every_writer(prov_db, monkeypatch, writer):
    phone = "919876540004"
    db.add_to_allowlist(phone)
    db.set_auto_reply_global(True)
    monkeypatch.setattr(whatsapp, "send_text", AsyncMock(return_value={"messages": [{"id": f"wamid.{writer}"}]}))
    monkeypatch.setattr(whatsapp, "configured", lambda: True)

    if writer == "whatsapp":
        monkeypatch.setenv("TYPING_DELAY_MIN", "0")
        monkeypatch.setenv("TYPING_DELAY_MAX", "0")
        monkeypatch.setattr(brain, "reply", AsyncMock(return_value="Bot WA reply"))
        await whatsapp.reply_to(phone, "Test", "Hi", is_voice=False, language="Hindi")
        expected_origin = "ai"
    elif writer == "tools":
        await tools._deliver(phone, "Tool WA message", {"_turn": 1}, name="Test")
        expected_origin = "ai"
    elif writer == "worker":
        job_id = worker.schedule("follow_up", {"phone": phone, "text": "Follow-up reminder"})
        job = {"id": job_id, "job_type": "follow_up", "payload": {"phone": phone, "text": "Follow-up reminder"}}
        await worker._process_job(job)
        expected_origin = "ai"
    else:
        client = TestClient(main.app)
        headers = {"Authorization": "Bearer prov-test-token-32-chars-minimum"}
        res = client.post("/api/whatsapp/send", json={"to": phone, "text": "Manual dashboard reply"}, headers=headers)
        assert res.status_code == 200
        expected_origin = "human_dashboard"

    with db.connect() as conn:
        row = conn.execute(
            "SELECT origin FROM messages ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row is not None
    assert row["origin"] == expected_origin


def test_opt_out_delete_and_purge_remove_contact_style_row(prov_db):
    def _insert_style(phone: str, tenant_id: str = "default"):
        with db.connect() as conn:
            conn.execute(
                """INSERT INTO contact_styles (tenant_id, phone, style_summary, updated_at)
                   VALUES (?, ?, 'Casual style', '2026-12-01T00:00:00Z')""",
                (tenant_id, db.normalize_phone(phone)),
            )

    def _style_exists(phone: str, tenant_id: str = "default") -> bool:
        with db.connect() as conn:
            r = conn.execute(
                "SELECT 1 FROM contact_styles WHERE tenant_id = ? AND phone = ?",
                (tenant_id, db.normalize_phone(phone)),
            ).fetchone()
            return bool(r)

    # 1. opt_out deletes derived tone row
    p1 = "919876540010"
    _insert_style(p1)
    assert _style_exists(p1) is True
    db.opt_out(p1)
    assert _style_exists(p1) is False

    # 2. delete_contact deletes derived tone row for that tenant only
    p2 = "919876540011"
    with db.connect() as conn:
        cid = conn.execute(
            "INSERT INTO contacts (name, phone, status, created_at, last_seen_at, tenant_id) VALUES ('P2', ?, 'New', '2026-12-01', '2026-12-01', 'tenant_a') RETURNING id",
            (p2,),
        ).fetchone()[0]
    _insert_style(p2, "tenant_a")
    _insert_style(p2, "tenant_b")
    db.delete_contact(cid)
    assert _style_exists(p2, "tenant_a") is False
    assert _style_exists(p2, "tenant_b") is True

    # 3. delete_conversation deletes derived tone row
    p3 = "919876540012"
    db.add_message(p3, "them", "text", "hi")
    _insert_style(p3, "default")
    with db.connect() as conn:
        conv_id = conn.execute("SELECT id FROM conversations WHERE phone = ?", (p3,)).fetchone()[0]
    db.delete_conversation(conv_id)
    assert _style_exists(p3, "default") is False

    # 4. purge_old_non_allowed_messages deletes derived tone row for purged non-allowed phone
    p4 = "919876540013"
    old_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    db.add_message(p4, "them", "text", "secret non allowed text", at=old_at, reply_status="skipped_not_allowed")
    _insert_style(p4, "default")
    purged = db.purge_old_non_allowed_messages(days=7)
    assert purged == 1
    assert _style_exists(p4, "default") is False
