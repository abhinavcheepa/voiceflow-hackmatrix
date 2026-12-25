import os
import sys
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(__file__))

import auth  # noqa: E402
import db as db_module  # noqa: E402
import main as main_mod  # noqa: E402

TOKEN = "test-pii-auth-token-32-chars-minimum!"
HEADERS_A = {"Authorization": f"Bearer {TOKEN}", "X-Tenant-ID": "tenant_a"}
HEADERS_B = {"Authorization": f"Bearer {TOKEN}", "X-Tenant-ID": "tenant_b"}


@pytest.fixture()
def pii_client(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setattr(auth, "API_TOKEN", TOKEN)
    db_module.init()
    with db_module.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO conversations (id, name, phone, tenant_id, updated_at) VALUES (901, 'Bob', '919800000001', 'tenant_a', '2026-11-29T00:00:00Z')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO contacts (id, name, phone, tenant_id, last_seen_at, created_at) VALUES (902, 'Bob', '919800000001', 'tenant_a', '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO bookings (id, phone, item, notes, tenant_id, created_at) VALUES (903, '919800000001', 'Demo', 'Demo', 'tenant_a', '2026-11-29T00:00:00Z')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO bills (id, bill_number, customer_name, total, tenant_id, created_at) VALUES (904, 'INV-904', 'Bob', 100.0, 'tenant_a', '2026-11-29T00:00:00Z')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO stock (id, name, tenant_id, created_at, updated_at) VALUES (905, 'Widget', 'tenant_a', '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO kb_docs (id, filename, tenant_id, created_at) VALUES (906, 'faq.txt', 'tenant_a', '2026-11-29T00:00:00Z')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO campaigns (id, name, tenant_id, created_at) VALUES (907, 'Spring', 'tenant_a', '2026-11-29T00:00:00Z')"
        )
    return TestClient(main_mod.app)


def test_pii_routes_require_credentials_401(pii_client):
    for method, path in (
        ("GET", "/api/conversations"),
        ("GET", "/api/conversations/901/messages"),
        ("GET", "/api/contacts"),
        ("GET", "/api/contacts/902"),
        ("GET", "/api/bookings"),
        ("DELETE", "/api/bookings/903"),
        ("GET", "/api/bills"),
        ("GET", "/api/bills/904"),
        ("GET", "/api/stock"),
        ("GET", "/api/stock/905/entries"),
        ("GET", "/api/kb"),
        ("DELETE", "/api/kb/906"),
        ("GET", "/api/campaigns"),
        ("GET", "/api/campaigns/907/targets"),
        ("GET", "/api/business/profile"),
        ("GET", "/api/whatsapp/auto-reply"),
    ):
        r = pii_client.request(method, path)
        assert r.status_code == 401, f"{method} {path} returned {r.status_code}"


def test_pii_routes_wrong_tenant_returns_404(pii_client):
    for method, path in (
        ("GET", "/api/conversations/901/messages"),
        ("DELETE", "/api/conversations/901"),
        ("GET", "/api/contacts/902"),
        ("DELETE", "/api/contacts/902"),
        ("DELETE", "/api/bookings/903"),
        ("GET", "/api/bills/904"),
        ("DELETE", "/api/bills/904"),
        ("GET", "/api/stock/905/entries"),
        ("DELETE", "/api/stock/905"),
        ("DELETE", "/api/kb/906"),
        ("GET", "/api/campaigns/907/targets"),
        ("DELETE", "/api/campaigns/907"),
    ):
        r = pii_client.request(method, path, headers=HEADERS_B)
        assert r.status_code == 404, f"Wrong tenant {method} {path} returned {r.status_code}"

    # Collection routes are scoped to tenant_b (do not leak tenant_a rows)
    assert all(row["id"] != 902 for row in pii_client.get("/api/contacts", headers=HEADERS_B).json())
    assert all(row["id"] != 904 for row in pii_client.get("/api/bills", headers=HEADERS_B).json())


def test_dashboard_login_cookie_session_and_logout(pii_client):
    # Bad credentials rejected
    assert pii_client.post("/api/auth/login", json={"identifier": "nobody", "password": "wrong"}).status_code == 401

    # A verified owner for tenant_a can log in with username + password
    db_module.create_user("owner-a@test.local", "owner_a", auth.hash_passphrase("owner-a-pass-123"), "tenant_a", verified=1)

    # Valid login issues HttpOnly cookie + session token
    r = pii_client.post("/api/auth/login", json={"identifier": "owner_a", "password": "owner-a-pass-123"})
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is True and body["expiresIn"] > 0
    assert "vf_session" in r.cookies

    # Cookie alone authenticates a subsequent PII call without an Authorization header
    assert pii_client.get("/api/contacts").status_code == 200

    # Logout requires CSRF token when cookie-authenticated and clears session
    assert pii_client.post("/api/auth/logout").status_code == 403
    assert pii_client.post("/api/auth/logout", headers={"X-CSRF-Token": body["csrfToken"]}).status_code == 200
    assert pii_client.get("/api/contacts").status_code == 401
