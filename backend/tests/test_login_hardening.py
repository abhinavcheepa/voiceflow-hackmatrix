"""Tests for F153 login hardening: Argon2id, rate limiting/lockout, cookie flags, CSRF, revocation, bootstrap."""

import time
import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.core import db
from app.core import mailer
import main


@pytest.fixture
def hardened_client(tmp_path, monkeypatch):
    test_db = str(tmp_path / "hardened.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setattr(auth, "ENV", "production")
    monkeypatch.setattr(auth, "IS_PROD", True)
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    auth.reset_login_rate_limits()
    db.init()
    db.init_platform()
    return TestClient(main.app)


def test_no_default_credential_and_first_owner_bootstrap(hardened_client):
    c = hardened_client
    st = c.get("/api/auth/bootstrap/status")
    assert st.status_code == 200
    assert st.json()["bootstrapped"] is False

    # No hardcoded default credential allowed
    for guess in ("admin", "password", "voiceflow", "123456", "default", "test-token-not-secret"):
        r = c.post("/api/auth/login", json={"passphrase": guess})
        assert r.status_code in (401, 429)
    auth.reset_login_rate_limits()

    # Too-short passphrase rejected
    bad = c.post("/api/auth/bootstrap", json={"username": "owner", "passphrase": "short"})
    assert bad.status_code == 400

    # Valid first-owner bootstrap
    ok = c.post("/api/auth/bootstrap", json={"username": "owner", "passphrase": "correct-horse-battery-staple"})
    assert ok.status_code == 201
    body = ok.json()
    assert body["bootstrapped"] is True
    assert body["authenticated"] is True
    assert body["csrfToken"]

    stored_hash = db.get_owner_password_hash("default")
    assert stored_hash is not None
    assert stored_hash.startswith("$argon2id$")

    # Second bootstrap attempt blocked with 409
    dup = c.post("/api/auth/bootstrap", json={"username": "owner", "passphrase": "another-long-passphrase-123"})
    assert dup.status_code == 409


def test_configured_owner_can_use_dashboard_session(hardened_client, monkeypatch):
    secret = "configured-pilot-owner-for-test"
    monkeypatch.setenv("API_TOKEN", secret)
    client = hardened_client
    # With an API_TOKEN configured, open bootstrap is blocked (owner provisioned out-of-band).
    assert client.post("/api/auth/bootstrap", json={"passphrase": "other-passphrase"}).status_code == 401
    # The configured API_TOKEN authenticates dashboard/API calls directly (Bearer, for tooling).
    assert client.get("/api/system/info", headers={"Authorization": "Bearer " + secret}).status_code == 200
    # A wrong token is rejected.
    assert client.get("/api/system/info", headers={"Authorization": "Bearer wrong-token"}).status_code == 401
    # Anonymous (no token, no cookie) is rejected.
    client.cookies.clear()
    assert client.get("/api/system/info").status_code == 401


def test_rate_limit_and_lockout_on_failed_logins(hardened_client, monkeypatch):
    c = hardened_client
    monkeypatch.setattr(auth, "LOGIN_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(auth, "LOGIN_LOCKOUT_SECONDS", 60)

    db.create_user("owner@test.local", "owner", auth.hash_passphrase("owner-secret-passphrase-99"), "default", verified=1)
    login = lambda pw: c.post("/api/auth/login", json={"identifier": "owner", "password": pw})

    assert login("wrong-1").status_code == 401
    assert login("wrong-2").status_code == 401
    locked = login("wrong-3")
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) >= 1

    # Even valid credentials are blocked while locked out
    still_locked = login("owner-secret-passphrase-99")
    assert still_locked.status_code == 429

    # Clearing/expiring lockout allows valid login
    auth.reset_login_rate_limits()
    ok = login("owner-secret-passphrase-99")
    assert ok.status_code == 200
    assert ok.json()["authenticated"] is True


def test_login_name_ignores_capitals_but_exact_spelling_wins(hardened_client):
    c = hardened_client
    login = lambda name, pw: c.post("/api/auth/login", json={"identifier": name, "password": pw})
    db.create_user("owner@test.local", "owner", auth.hash_passphrase("owner-pass-99"), "default", verified=1)
    for name in ("owner", "Owner", " OWNER ", "Owner@Test.local"):
        assert login(name, "owner-pass-99").json().get("tenantId") == "default", name
    assert db.username_exists("Owner")  # nobody can sign up as a lookalike

    # An older account that differs only in capitals keeps its own login.
    db.create_user("second@test.local", "OWNER", auth.hash_passphrase("second-pass-99"), "t_second", verified=1)
    assert login("OWNER", "second-pass-99").json()["tenantId"] == "t_second"
    assert login("owner", "owner-pass-99").json()["tenantId"] == "default"


def test_cookie_flags_secure_on_https(hardened_client):
    c = hardened_client
    r = c.post(
        "/api/auth/bootstrap",
        json={"username": "owner", "passphrase": "https-owner-passphrase-123"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert r.status_code == 201
    set_cookies = r.headers.get_list("set-cookie")
    sess_cookie = [h for h in set_cookies if h.startswith(f"{auth.SESSION_COOKIE_NAME}=")][0]
    csrf_cookie = [h for h in set_cookies if h.startswith(f"{auth.CSRF_COOKIE_NAME}=")][0]
    assert "HttpOnly" in sess_cookie
    assert "SameSite=lax" in sess_cookie or "samesite=lax" in sess_cookie.lower()
    assert "Secure" in sess_cookie
    assert "HttpOnly" not in csrf_cookie
    assert "Secure" in csrf_cookie


def test_csrf_protection_and_server_side_revocation(hardened_client):
    c = hardened_client
    boot = c.post("/api/auth/bootstrap", json={"username": "owner", "passphrase": "csrf-and-revocation-pass-1"})
    assert boot.status_code == 201
    sess_tok = boot.json()["sessionToken"]
    csrf_tok = boot.json()["csrfToken"]

    # Cookie-authenticated state-changing request without CSRF fails 403
    no_csrf = c.post("/api/agents", json={"name": "A", "prompt": "P", "greeting": "G"})
    assert no_csrf.status_code == 403

    # Wrong CSRF fails 403
    bad_csrf = c.post(
        "/api/agents",
        json={"name": "A", "prompt": "P", "greeting": "G"},
        headers={"X-CSRF-Token": "wrong-token"},
    )
    assert bad_csrf.status_code == 403

    # Valid CSRF succeeds
    ok = c.post(
        "/api/agents",
        json={"name": "Test Agent", "prompt": "Helpful", "greeting": "Hello"},
        headers={"X-CSRF-Token": csrf_tok},
    )
    assert ok.status_code == 200

    # Logout requires CSRF when cookie-authenticated, and revokes session server-side
    bad_logout = c.post("/api/auth/logout")
    assert bad_logout.status_code == 403

    good_logout = c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_tok})
    assert good_logout.status_code == 200

    # Replaying revoked session cookie or Bearer session token fails 401
    replay_cookie = c.get("/api/calls", cookies={auth.SESSION_COOKIE_NAME: sess_tok})
    assert replay_cookie.status_code == 401

    replay_bearer = c.get("/api/calls", headers={"Authorization": f"Bearer {sess_tok}"})
    assert replay_bearer.status_code == 401


def test_session_expiry_rejected(hardened_client, monkeypatch):
    c = hardened_client
    c.post("/api/auth/bootstrap", json={"passphrase": "expiry-test-passphrase-123"})
    c.cookies.clear()
    expired_tok, _csrf, _ttl = auth.issue_session("default", ttl_seconds=-10)
    r = c.get("/api/calls", headers={"Authorization": f"Bearer {expired_tok}"})
    assert r.status_code == 401


def test_env_unset_defaults_to_production_and_fails_closed(tmp_path, monkeypatch):
    """When ENV and API_TOKEN are unset, auth defaults to production and fails closed (401)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    backend_dir = Path(__file__).resolve().parents[1]
    sub_db = str(tmp_path / "unset_env.db")
    clean_env = {k: v for k, v in os.environ.items() if k not in ("ENV", "API_TOKEN")}
    clean_env["DB_PATH"] = sub_db
    clean_env["DATABASE_PATH"] = sub_db
    clean_env["VF_TEST_MODE"] = "1"
    clean_env["VF_OFFLINE"] = "1"

    script = (
        "import main; from app.security import auth; "
        "from fastapi.testclient import TestClient; "
        "assert auth.ENV == 'production', f'got {auth.ENV!r}'; "
        "assert auth.IS_PROD is True; "
        "assert auth._is_dev_open() is False; "
        "r = TestClient(main.app).get('/api/calls'); "
        "assert r.status_code in (401, 403), f'got {r.status_code}: {r.text}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(backend_dir),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"

    # Non-development values (e.g. staging / empty) must also fail closed when API_TOKEN is empty
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "staging.db"))
    monkeypatch.setattr(auth, "API_TOKEN", "")
    db.init()
    for non_dev in ("staging", "test", ""):
        monkeypatch.setattr(auth, "ENV", non_dev)
        monkeypatch.setattr(auth, "IS_PROD", False)
        r = TestClient(main.app).get("/api/calls")
        assert r.status_code == 401


def test_explicit_env_development_allows_open_mode(tmp_path, monkeypatch):
    """When ENV=development is explicitly set and API_TOKEN is empty, open mode still works."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "dev_open.db"))
    db.init()
    r = TestClient(main.app).get("/api/calls")
    assert r.status_code == 200



@pytest.fixture
def forgetful(hardened_client, monkeypatch):
    """A shop that forgot its password, and the mails sent to it."""
    sent = []
    monkeypatch.setattr(mailer, "otp_enabled", lambda: True)
    monkeypatch.setattr(mailer, "send_otp", lambda to, code, what="": sent.append((to, code)) or True)
    db.create_user("dukaan@example.com", "mithai", auth.hash_passphrase("purana-password-1"), "t_forgot", verified=1)
    return hardened_client, sent


def _reset(c, code, password="naya-password-22", who="mithai"):
    auth.reset_login_rate_limits()
    return c.post("/api/auth/reset", json={"identifier": who, "code": code, "password": password})


def test_a_forgotten_password_is_replaced_with_the_emailed_code(forgetful):
    c, sent = forgetful
    thief, _, _ = auth.issue_session("t_forgot")
    assert c.post("/api/auth/forgot", json={"identifier": "Mithai"}).json() == {"sentTo": "du***@example.com"}
    (to, code), = sent
    assert to == "dukaan@example.com"

    assert _reset(c, "abcdef").json()["detail"]["field"] == "code"
    assert _reset(c, code, "short").json()["detail"]["field"] == "password"
    assert c.post("/api/auth/verify-otp", json={"email": to, "code": code}).status_code == 400  # not a way round two-step login
    assert _reset(c, code).status_code == 200
    assert _reset(c, code, "teesra-password-3").status_code == 400  # one code, one use

    assert auth.verify_session_token(thief) is None
    login = lambda p: c.post("/api/auth/login", json={"identifier": "mithai", "password": p}).status_code
    assert (login("purana-password-1"), login("naya-password-22")) == (401, 200)


def test_a_reset_code_cannot_be_guessed_or_asked_for_endlessly(forgetful):
    c, sent = forgetful
    ask = lambda who="mithai": (auth.reset_login_rate_limits(), c.post("/api/auth/forgot", json={"identifier": who}))[1]
    assert ask("koi-nahi@example.com").status_code == 404 and not sent  # said plainly: nobody waits for a mail that never comes
    ask()
    for _ in range(5):
        assert _reset(c, "abcdef").status_code == 400
    assert _reset(c, sent[-1][1]).status_code == 400  # five wrong guesses use the code up
    assert [ask().status_code for _ in range(5)] == [200] * 4 + [429]
    assert len(sent) == main.RESET_CODES_PER_DAY

    db.store_email_otp("reset:dukaan@example.com", auth.hash_passphrase("123456"), int(time.time()) - 1)
    assert _reset(c, "123456").status_code == 400  # too old
