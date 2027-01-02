"""Stage T5 tests: single-chat deep sync (/sync-chat bridge, rate limit, direct-only, refresh integration)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.ai import tone_adapter
from app.chat import whatsapp
from app.chat import whatsapp_web


@pytest.fixture
def sync_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setattr(auth, "API_TOKEN", "t5-sync-token-32-chars-minimum")
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
    monkeypatch.setattr(brain, "CHAT_API_KEY", "t5-chat-key")
    monkeypatch.setattr(whatsapp, "PROVIDER", "web")
    monkeypatch.setenv("WA_BRIDGE_TOKEN", "t5-bridge-token")
    tone_adapter.invalidate_style_cache()
    tone_adapter._PHONE_LOCKS.clear()

    path = str(tmp_path / "t5_sync.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init()
    return path


def test_bridge_sync_chat_route_and_whatsapp_web_client(sync_env, monkeypatch):
    # Verify wa-bridge/worker.js has /sync-chat with connected readiness check, direct check, and limit <= 40
    bridge_src = Path(__file__).resolve().parents[2] / "wa-bridge" / "worker.js"
    if bridge_src.exists():  # the CI image holds only backend/
        text = bridge_src.read_text(encoding="utf-8")
        assert 'app.post("/sync-chat"' in text
        assert 'state.status !== "connected"' in text
        assert "Math.min(40" in text
        assert "fetchMessages({ limit: msgLimit })" in text

    # Client rejects group/LID and clamps limit to 40
    with pytest.raises(ValueError):
        import asyncio
        asyncio.run(whatsapp_web.sync_chat("120363000@g.us", limit=40))

    captured = {}

    class DummyClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return httpx.Response(
                200,
                json={"threads": [{"from": "919876540055", "messages": []}]},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(whatsapp_web.httpx, "AsyncClient", DummyClient)
    import asyncio
    out = asyncio.run(whatsapp_web.sync_chat("919876540055", limit=999))
    assert out == [{"from": "919876540055", "messages": []}]
    assert captured["url"].endswith("/sync-chat")
    assert captured["headers"]["X-Bridge-Token"] == "t5-bridge-token"
    assert captured["json"] == {"phone": "919876540055", "limit": 40}


def test_refresh_deep_syncs_only_under_threshold_and_respects_hourly_rate_limit(sync_env, monkeypatch):
    client = TestClient(main.app)
    headers = {"Authorization": "Bearer t5-sync-token-32-chars-minimum"}
    phone_a = "919876540061"
    phone_b = "919876540062"
    db.add_to_allowlist(phone_a)
    db.add_to_allowlist(phone_b)

    # Reject groups directly
    assert client.post("/api/whatsapp/styles/120363999@g.us/refresh", headers=headers).status_code == 422

    base = datetime(2026, 12, 5, 16, 0, 0, tzinfo=timezone.utc)
    # Seed only 2 owner texts for phone_a (< 5)
    for i in range(2):
        db.add_message(phone_a, "owner", "text", f"haan bhai short {i}", at=(base + timedelta(minutes=i)).isoformat(), origin="human_phone")

    # Seed 5 owner texts already for phone_b (>= 5)
    for i in range(5):
        db.add_message(phone_b, "owner", "text", f"ji sir ready h {i}", at=(base + timedelta(minutes=i)).isoformat(), origin="human_phone")

    sync_calls = []

    async def fake_sync_chat(phone, limit=40):
        sync_calls.append((phone, limit))
        if phone == phone_a and len(sync_calls) == 1:
            return [{
                "from": phone_a,
                "name": "Ravi",
                "messages": [
                    {"id": f"deep_{i}", "sender": "us", "type": "text", "text": f"deep bhai msg {i}", "at": (base + timedelta(minutes=10 + i)).isoformat()}
                    for i in range(4)
                ],
            }]
        return []

    async def fake_llm(*args, **kwargs):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"relationship":"friend","formality":"casual","address_form":"bhai","style_summary":"Casual."}'}}]},
        )

    monkeypatch.setattr(whatsapp_web, "sync_chat", fake_sync_chat)
    monkeypatch.setattr(brain, "_post", fake_llm)

    # 1. phone_b has >= 5 msgs -> refresh NEVER calls deep sync_chat
    res_b = client.post(f"/api/whatsapp/styles/{phone_b}/refresh", headers=headers)
    assert res_b.status_code == 200 and res_b.json()["ok"] is True
    assert sync_calls == []

    # 2. phone_a has 2 msgs (< 5) -> refresh calls deep sync_chat (limit=40), imports 4 more (=6), then analyzes!
    res_a = client.post(f"/api/whatsapp/styles/{phone_a}/refresh", headers=headers)
    assert res_a.status_code == 200
    body_a = res_a.json()
    assert body_a["ok"] is True
    assert body_a["owner_message_count"] == 6
    assert body_a["deep_sync"]["synced"] is True
    assert body_a["deep_sync"]["messages"] == 4
    assert sync_calls == [(phone_a, 40)]

    # 3. Hourly rate limit: even if a contact falls back < 5 (say messages removed), 2nd sync within 1 hour is skipped
    phone_c = "919876540063"
    db.add_to_allowlist(phone_c)
    db.add_message(phone_c, "owner", "text", "only one msg", origin="human_phone")
    first_c = client.post(f"/api/whatsapp/styles/{phone_c}/refresh", headers=headers).json()
    assert first_c["ok"] is False
    assert first_c["deep_sync"]["synced"] is True
    assert len(sync_calls) == 2

    second_c = client.post(f"/api/whatsapp/styles/{phone_c}/refresh", headers=headers).json()
    assert second_c["ok"] is False
    assert second_c["deep_sync"] == {"synced": False, "reason": "rate_limited"}
    assert len(sync_calls) == 2  # bridge NOT called a second time within 1 hour
