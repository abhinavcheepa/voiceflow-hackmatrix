"""Addendum T2b tests: legacy schema-v6 migration + backend/main.py caller isolation."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.ai import tone_adapter
from app.chat import whatsapp


def _create_legacy_v6_db(path: str) -> dict:
    """Create a schema v6 SQLite database WITHOUT tenant_id on conversations or contacts."""
    now = datetime.now(timezone.utc).isoformat()
    old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    base = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc)

    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE schema_version (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            description TEXT NOT NULL
        );
        CREATE TABLE conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            language TEXT NOT NULL DEFAULT 'Hindi',
            auto_reply INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id),
            sender TEXT NOT NULL CHECK (sender IN ('us', 'them', 'owner')),
            kind TEXT NOT NULL CHECK (kind IN ('text', 'voice')),
            body TEXT NOT NULL,
            seconds INTEGER,
            read INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            needs_reply INTEGER NOT NULL DEFAULT 0,
            wa_id TEXT UNIQUE,
            created_at TEXT NOT NULL,
            reply_status TEXT DEFAULT NULL,
            imported INTEGER NOT NULL DEFAULT 0,
            origin TEXT DEFAULT NULL
        );
        CREATE TABLE contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            phone TEXT NOT NULL UNIQUE,
            email TEXT,
            status TEXT NOT NULL DEFAULT 'New',
            notes TEXT,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL
        );
        CREATE TABLE contact_styles (
            tenant_id TEXT NOT NULL DEFAULT 'default',
            phone TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'pending',
            relationship TEXT NOT NULL DEFAULT 'unknown',
            formality TEXT NOT NULL DEFAULT 'neutral',
            address_form TEXT NOT NULL DEFAULT '',
            language_mix TEXT NOT NULL DEFAULT '',
            length_style TEXT NOT NULL DEFAULT 'short',
            emoji_habit TEXT NOT NULL DEFAULT 'none',
            slang_phrases TEXT NOT NULL DEFAULT '[]',
            style_summary TEXT NOT NULL DEFAULT '',
            example_phrases TEXT NOT NULL DEFAULT '[]',
            manual_override TEXT NOT NULL DEFAULT '',
            locked INTEGER NOT NULL DEFAULT 0,
            source_msg_count INTEGER NOT NULL DEFAULT 0,
            last_msg_id INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, phone)
        );
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE opt_outs (
            phone TEXT PRIMARY KEY,
            reason TEXT NOT NULL DEFAULT 'user_requested',
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO schema_version (version, applied_at, description) VALUES (6, ?, ?)",
        (now, "Legacy v6 without tenant_id on conversations/contacts"),
    )

    phone_main = "919876590001"
    phone_del_contact = "919876590002"
    phone_del_conv = "919876590003"
    phone_purge = "919876590004"

    conn.execute("INSERT INTO settings (key, value) VALUES ('auto_reply_allowlist', ?)", (phone_main,))

    for p, nm in (
        (phone_main, "Main Legacy"),
        (phone_del_contact, "Del Contact"),
        (phone_del_conv, "Del Conv"),
        (phone_purge, "Purge Target"),
    ):
        conn.execute(
            "INSERT INTO contacts (name, phone, created_at, last_seen_at) VALUES (?, ?, ?, ?)",
            (nm, p, now, now),
        )
        conn.execute(
            "INSERT INTO conversations (name, phone, language, auto_reply, updated_at) VALUES (?, ?, 'Hindi', 1, ?)",
            (nm, p, now),
        )

    conv_main_id = conn.execute("SELECT id FROM conversations WHERE phone = ?", (phone_main,)).fetchone()[0]
    for i in range(6):
        conn.execute(
            "INSERT INTO messages (conversation_id, sender, kind, body, read, failed, needs_reply, origin, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (conv_main_id, "owner", "text", f"haan bhai legacy text {i}", 1, 0, 0, "human_phone", (base + timedelta(minutes=i + 1)).isoformat()),
        )

    conv_del_id = conn.execute("SELECT id FROM conversations WHERE phone = ?", (phone_del_conv,)).fetchone()[0]
    conn.execute(
        "INSERT INTO messages (conversation_id, sender, kind, body, read, failed, needs_reply, origin, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (conv_del_id, "them", "text", "conv msg", 1, 0, 0, None, now),
    )

    conv_purge_id = conn.execute("SELECT id FROM conversations WHERE phone = ?", (phone_purge,)).fetchone()[0]
    conn.execute(
        "INSERT INTO messages (conversation_id, sender, kind, body, read, failed, needs_reply, reply_status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (conv_purge_id, "them", "text", "sensitive unallowed msg", 1, 0, 0, "skipped_not_allowed", old_ts),
    )

    contact_del_id = conn.execute("SELECT id FROM contacts WHERE phone = ?", (phone_del_contact,)).fetchone()[0]
    conn.commit()
    conn.close()
    return {
        "phone_main": phone_main,
        "phone_del_contact": phone_del_contact,
        "contact_del_id": contact_del_id,
        "conv_del_id": conv_del_id,
        "phone_purge": phone_purge,
    }


def test_legacy_v6_migration_and_all_tone_helpers(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setattr(auth, "API_TOKEN", "legacy-v6-token-32-chars-minimum")
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
    monkeypatch.setattr(brain, "CHAT_API_KEY", "legacy-test-key")
    tone_adapter.invalidate_style_cache()
    tone_adapter._PHONE_LOCKS.clear()

    legacy_path = str(tmp_path / "legacy_v6.db")
    ids = _create_legacy_v6_db(legacy_path)
    monkeypatch.setattr(db, "DB_PATH", legacy_path)

    # Run migrations
    db.init()

    with db.connect() as conn:
        ver = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        assert ver == 11
        conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
        contact_cols = {r[1] for r in conn.execute("PRAGMA table_info(contacts)")}
        assert "tenant_id" in conv_cols
        assert "tenant_id" in contact_cols

    # 1. purge_old_non_allowed_messages
    purged = db.purge_old_non_allowed_messages(days=30)
    assert purged >= 1

    # 2. fetch_owner_training_pairs
    items, cnt, _ = tone_adapter.fetch_owner_training_pairs(ids["phone_main"])
    assert cnt == 6 and len(items) == 6

    # 3. POST /api/whatsapp/styles/{phone}/refresh
    client = TestClient(main.app)
    headers = {"Authorization": "Bearer legacy-v6-token-32-chars-minimum"}

    async def fake_post(*args, **kwargs):
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"relationship":"friend","formality":"casual","style_summary":"Migrated ok."}'}}]})

    monkeypatch.setattr(brain, "_post", fake_post)
    r = client.post(f"/api/whatsapp/styles/{ids['phone_main']}/refresh", headers=headers)
    assert r.status_code == 200 and r.json()["ok"] is True

    # 4. opt_out, delete_contact, delete_conversation all succeed cleanly
    db.opt_out(ids["phone_main"])
    assert db.is_opted_out(ids["phone_main"]) is True
    assert tone_adapter.get_contact_style(ids["phone_main"]) is None

    db.delete_contact(ids["contact_del_id"])
    db.delete_conversation(ids["conv_del_id"])


def test_main_callers_global_switch_background_exception_isolation(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setattr(auth, "API_TOKEN", "caller-isolation-token-32-chars")
    monkeypatch.setattr(whatsapp, "PROVIDER", "web")
    monkeypatch.setenv("WA_BRIDGE_TOKEN", "caller-bridge-token")
    monkeypatch.setattr(whatsapp, "send_text", AsyncMock(return_value={"messages": [{"id": "wamid.call1"}]}))
    tone_adapter.invalidate_style_cache()
    tone_adapter._PHONE_LOCKS.clear()

    path = str(tmp_path / "callers.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init()

    client = TestClient(main.app)
    headers = {"Authorization": "Bearer caller-isolation-token-32-chars"}
    bridge_headers = {"X-Bridge-Token": "caller-bridge-token", "X-Tenant-Id": "default"}
    phone = "919876591001"
    db.add_to_allowlist(phone)

    seen_bg_calls = []

    async def trap_refresh(phones, tenant_id="default"):
        seen_bg_calls.append(list(phones))

    # 1. Global switch OFF -> whatsapp_send & history sync must NOT schedule maybe_refresh_for_phones
    with monkeypatch.context() as m:
        m.setattr(tone_adapter, "maybe_refresh_for_phones", trap_refresh)
        res_send_off = client.post("/api/whatsapp/send", json={"to": phone, "text": "hello"}, headers=headers)
        assert res_send_off.status_code == 200
        res_hist_off = client.post(
            "/api/whatsapp/web/history",
            json={"threads": [{"from": phone, "name": "Test", "messages": [{"id": "h1", "sender": "us", "type": "text", "text": "hi", "at": datetime.now(timezone.utc).isoformat()}]}]},
            headers=bridge_headers,
        )
        assert res_hist_off.status_code == 200
        assert seen_bg_calls == []

        # 2. Global switch ON -> runs in BackgroundTasks
        db.set_setting(tone_adapter.ADAPTIVE_TONE_SETTING, "on")
        res_send_on = client.post("/api/whatsapp/send", json={"to": phone, "text": "hello 2"}, headers=headers)
        assert res_send_on.status_code == 200
        res_hist_on = client.post(
            "/api/whatsapp/web/history",
            json={"threads": [{"from": phone, "name": "Test", "messages": [{"id": "h2", "sender": "us", "type": "text", "text": "hi2", "at": datetime.now(timezone.utc).isoformat()}]}]},
            headers=bridge_headers,
        )
        assert res_hist_on.status_code == 200
        assert len(seen_bg_calls) == 2

    # 3. Real maybe_refresh_for_phones swallows ToneBudgetError & arbitrary exceptions (logs class name only)
    async def boom(*a, **k):
        raise ValueError("sensitive failure details")

    monkeypatch.setattr(tone_adapter, "refresh_contact_style", boom)
    with caplog.at_level(logging.WARNING, logger="voiceflow.tone_adapter"):
        res_send_boom = client.post("/api/whatsapp/send", json={"to": phone, "text": "hello 3"}, headers=headers)
    assert res_send_boom.status_code == 200
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "ValueError" in logs
    assert "sensitive failure details" not in logs

    async def budget_hit(*a, **k):
        raise tone_adapter.ToneBudgetError("Daily cap exceeded")

    monkeypatch.setattr(tone_adapter, "refresh_contact_style", budget_hit)
    res_send_budget = client.post("/api/whatsapp/send", json={"to": phone, "text": "hello 4"}, headers=headers)
    assert res_send_budget.status_code == 200

    # 4. ONLY POST /api/whatsapp/styles/{phone}/refresh turns ToneBudgetError into HTTP 429
    for i in range(5):
        db.add_message(phone, "owner", "text", f"owner line {i}", origin="human_phone")
    res_429 = client.post(f"/api/whatsapp/styles/{phone}/refresh", headers=headers)
    assert res_429.status_code == 429
