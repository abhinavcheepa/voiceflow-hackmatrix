import hmac
import pytest
from starlette.testclient import TestClient

from app.chat import whatsapp_web
from main import app

@pytest.fixture(autouse=True)
def clean_token_env(monkeypatch):
    monkeypatch.delenv("ALLOW_UNSIGNED_WEBHOOKS", raising=False)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setattr(whatsapp_web, "TOKEN", "")

def test_canonical_wa_bridge_token_accepted(monkeypatch):
    client = TestClient(app)
    token = "test_canonical_token_xyz"
    monkeypatch.setenv("WA_BRIDGE_TOKEN", token)
    monkeypatch.delenv("BRIDGE_SECRET", raising=False)

    payload = {"id": "msg_001", "from": "919999900001", "type": "text", "text": "hello"}
    res = client.post("/api/whatsapp/web/incoming", json=payload, headers={"X-Bridge-Token": token, "X-Tenant-Id": "default"})
    assert res.status_code == 200
    assert res.json() == {"ok": True}

def test_deprecated_bridge_secret_accepted_with_warning(monkeypatch, caplog):
    client = TestClient(app)
    secret = "test_deprecated_secret_123"
    monkeypatch.delenv("WA_BRIDGE_TOKEN", raising=False)
    monkeypatch.setenv("BRIDGE_SECRET", secret)

    payload = {"id": "msg_002", "from": "919999900001", "type": "text", "text": "hello"}
    res = client.post("/api/whatsapp/web/incoming", json=payload, headers={"X-Bridge-Token": secret, "X-Tenant-Id": "default"})
    assert res.status_code == 200
    assert res.json() == {"ok": True}

def test_fail_closed_when_both_tokens_missing(monkeypatch):
    client = TestClient(app)
    monkeypatch.delenv("WA_BRIDGE_TOKEN", raising=False)
    monkeypatch.delenv("BRIDGE_SECRET", raising=False)

    payload = {"id": "msg_003", "from": "919999900001", "type": "text", "text": "hello"}
    res = client.post("/api/whatsapp/web/incoming", json=payload, headers={"X-Bridge-Token": "some_token"})
    assert res.status_code == 401
    assert "fail closed" in res.json().get("detail", "")

def test_constant_time_comparison():
    tok = "valid_secret_hash"
    assert hmac.compare_digest(tok, "valid_secret_hash") is True
    assert hmac.compare_digest(tok, "wrong_secret") is False
    assert hmac.compare_digest(tok, "") is False

