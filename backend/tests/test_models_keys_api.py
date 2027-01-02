"""Security and API tests for ModelHub encrypted UI key management (Phase 2B K2/K5)."""
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest

from app.security import auth
from app.core import db
import main
from app.security import secrets_store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "keys_api.db"))
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    db.init_platform()
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode("utf-8"))
    secrets_store.clear_cache()
    main._KEY_WRITE_TIMESTAMPS.clear()
    db.init()
    token = "valid-admin-token-999"
    monkeypatch.setenv("API_TOKEN", token)
    monkeypatch.setattr(auth, "API_TOKEN", token)
    c = TestClient(main.app, headers={"Authorization": f"Bearer {token}"})
    yield c
    c.close()
    secrets_store.clear_cache()


def test_put_get_delete_provider_key_and_no_leak(client):
    raw_secret = "sk_sarvam_super_secret_xy99"
    r_put = client.put("/api/models/sarvam/key", json={"value": raw_secret})
    assert r_put.status_code == 200, r_put.text
    body = r_put.json()
    assert body["keyStatus"] == {"configured": True, "last4": "xy99", "source": "ui"}
    assert raw_secret not in r_put.text

    # Confirm GET /api/models/hub never leaks the full secret
    hub_res = client.get("/api/models/hub")
    assert hub_res.status_code == 200
    assert raw_secret not in hub_res.text
    sarvam_card = next(c for c in hub_res.json()["providers"]["tts"] if c["id"] == "sarvam")
    assert sarvam_card["configured"] is True
    assert sarvam_card["keyStatus"]["last4"] == "xy99"
    assert sarvam_card["keyStatus"]["source"] == "ui"

    # Delete reverts to env/unconfigured
    r_del = client.delete("/api/models/sarvam/key")
    assert r_del.status_code == 200
    assert r_del.json()["keyStatus"]["source"] in (None, "env")


def test_key_routes_reject_when_api_token_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "no_tok.db"))
    db.init()
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    with TestClient(main.app) as c:
        res = c.put("/api/models/sarvam/key", json={"value": "sk_test_12345678"})
        assert res.status_code == 403
        assert "API_TOKEN" in res.json()["detail"]


def test_unknown_and_keyless_providers_rejected(client):
    assert client.put("/api/models/does-not-exist/key", json={"value": "abc12345"}).status_code == 404
    assert client.put("/api/models/edge/key", json={"value": "abc12345"}).status_code == 400
    assert client.put("/api/models/local/key", json={"value": "abc12345"}).status_code == 400


def test_provider_live_test_endpoint_masks_errors(client, monkeypatch):
    secrets_store.set("SARVAM_API_KEY", "sk_live_secret_token_8888")
    with patch("app.speech.voice._sarvam_speak", side_effect=RuntimeError("Auth error with sk-abcde12345678")):
        r = client.post("/api/models/sarvam/test")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False
    assert "sk-abcde12345678" not in (data["error"] or "")

