"""The firewall, two-step login, the list of devices, and what keeps the app up when much happens at once."""

import asyncio
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from app.security import auth
from app.core import db
from app.security import egress
from app.core import events
from app.core import load
import main
from app.security import request_guard

SHOP, OTHER = "t_00000000000000aa", "t_00000000000000bb"
PASSWORD = "gulab-jamun-77"
STRANGER = {"X-Forwarded-For": "9.9.9.9"}
CHROME = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"
PHONE = "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36"


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "main.db"))
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    monkeypatch.setattr(db, "_TENANTS_DIR", str(tmp_path / "tenants"))
    db.init()
    db.init_platform()
    db.create_owner_credential("default", "x")
    for tenant, name in ((SHOP, "shop"), (OTHER, "other")):
        db.create_user(f"{name}@example.com", name, auth.hash_passphrase(PASSWORD), tenant, verified=1)
        db.ensure_tenant_db(tenant)
    auth.reset_login_rate_limits()
    request_guard._minute[:] = [0, request_guard.Counter()]
    request_guard.blocked.clear()
    return TestClient(main.app)


def _login(site, agent=CHROME, code="", password=PASSWORD, name="shop"):
    site.cookies.clear()
    r = site.post("/api/auth/login", json={"identifier": name, "password": password, "code": code}, headers={"User-Agent": agent})
    site.cookies.clear()
    return r


def _in(r):
    return {"Authorization": f"Bearer {r.json()['sessionToken']}"}


def _now(secret, steps=0):
    return auth._code_at(secret, int(time.time() // 30) + steps)


# --- firewall -----------------------------------------------------------

@pytest.mark.parametrize("path, status", [
    ("/.env", 404), ("/.git/config", 404), ("/wp-login.php", 404), ("/index.php", 404),
    ("/api/contacts?q=1'%20OR%20'1'='1", 400), ("/api/contacts?q=x%20UNION%20ALL%20SELECT%20password", 400),
    ("/api/contacts?q=%253Cscript%253Ealert(1)", 400), ("/pricing?next=javascript:alert(1)", 400),
    ("/api/calls?q=..%2f..%2fetc%2fpasswd", 400),
])
def test_attacks_in_the_address_are_stopped_before_the_app(site, path, status):
    assert site.get(path, headers=STRANGER).status_code == status
    assert sum(request_guard.blocked.values()) == 1


@pytest.mark.parametrize("path", [
    "/api/contacts?q=Union%20Bank", "/api/contacts?q=select%20cement", "/api/contacts?q=O'Brien%20or%20Sons", "/api/contacts?q=%3C500",
    "/api/bills", "/pricing", "/.well-known/assetlinks.json", "/api/contacts?q=%E0%A4%B0%E0%A4%BE%E0%A4%AE", "/api/calls?q=drop%20at%20home;%20call",
])
def test_ordinary_searches_pass_the_firewall(path):
    where, _, query = path.partition("?")
    assert request_guard.attack(where, query, CHROME) is None


def test_a_crowd_of_strangers_does_not_lock_out_people_who_are_logged_in(site, monkeypatch):
    mine = {**STRANGER, "Cookie": f"vf_session={auth.issue_session(SHOP)[0]}"}
    monkeypatch.setattr(request_guard, "ALL_PER_MINUTE", 2)
    codes = [site.get("/api/plans", headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code for i in range(4)]
    assert codes == [200, 200, 503, 503]
    assert site.get("/api/stats", headers=mine).status_code == 200
    forged = {**STRANGER, "Cookie": f"vf_session={SHOP}.{int(time.time()) + 999}.abc.{'0' * 64}"}
    assert site.get("/api/plans", headers=forged).status_code == 503
    assert site.get("/health", headers=STRANGER).status_code == 200  # the hosting service asks this one


def test_too_big_uploads_are_refused_with_or_without_a_stated_size(site, monkeypatch):
    monkeypatch.setattr(request_guard, "MAX_BODY", 1000)
    monkeypatch.setattr(request_guard, "MAX_TEXT", 1000)
    assert site.post("/api/auth/login", content=b"x" * 2000, headers=STRANGER).status_code == 413
    assert site.post("/api/kb", files={"file": b"x" * 2000}, headers=STRANGER).status_code == 413
    assert site.post("/api/auth/login", content=iter([b"x" * 600] * 3), headers=STRANGER).status_code >= 400
    assert request_guard._busy == 0


def test_only_our_own_code_can_run_on_a_page(site):
    policy = site.get("/health").headers["content-security-policy"]
    scripts = next(p for p in policy.split("; ") if p.startswith("script-src"))
    assert "unsafe" not in scripts and "*" not in scripts and "object-src 'none'" in policy and "wss://testserver" in policy
    assert "wss://voiceguruai.in" in policy  # behind Cloudflare the Host header names Railway
    assert "evil" not in site.get("/health", headers={"Host": "x; script-src evil"}).headers.get("content-security-policy", "")


# --- login --------------------------------------------------------------

def test_new_passwords_must_be_hard_to_guess():
    for bad in ("short1", "alllowercase", "1234567890", "password123", "Shop@2026", "a1a1a1a1a1", "admin@12345"):
        assert auth.password_problem(bad, "shop", "me"), bad
    for good in ("gulab-jamun-77", "Chai9samosa", "पानीपूरी1234", "correct horse battery staple"):
        assert auth.password_problem(good, "shop", "me") is None, good


def test_a_wrong_name_and_a_wrong_password_look_the_same(site, monkeypatch):
    checked = []
    real = auth.verify_passphrase
    monkeypatch.setattr(auth, "verify_passphrase", lambda p, h: checked.append(h) or real(p, h))
    a, b = _login(site, password="nope-nope-1"), _login(site, name="nobody", password="nope-nope-1")
    assert (a.status_code, a.json()) == (b.status_code, b.json()) and len(checked) == 2


def test_one_visitor_behind_the_proxy_cannot_lock_sign_up_for_everybody(site, monkeypatch):
    monkeypatch.setattr(main.mailer, "otp_enabled", lambda: False)
    body = {"email": "shop@example.com", "username": "someone", "password": PASSWORD}
    assert [site.post("/api/auth/signup", json=body, headers=STRANGER).status_code for _ in range(6)] == [409] * 5 + [429]
    fresh = {"email": "new@example.com", "username": "newshop", "password": PASSWORD}
    assert site.post("/api/auth/signup", json=fresh, headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 201


def test_two_step_login_from_start_to_a_lost_phone(site):
    me = _in(_login(site))
    assert site.post("/api/auth/two-step/begin", json={"password": "wrong-one-1"}, headers=me).status_code == 403
    begun = site.post("/api/auth/two-step/begin", json={"password": PASSWORD}, headers=me).json()
    assert begun["qr"].startswith("data:image/svg+xml") and _login(site).status_code == 200  # not on until confirmed
    assert site.post("/api/auth/two-step/confirm", json={"code": "000000x"}, headers=me).status_code == 400
    used = _now(begun["secret"])
    recovery = site.post("/api/auth/two-step/confirm", json={"code": used}, headers=me).json()["recovery"]
    assert len(set(recovery)) == 8

    asked = _login(site)
    assert asked.status_code == 403 and asked.json()["detail"]["needsCode"] and "sessionToken" not in asked.text
    assert _login(site, password="wrong-one-1", code=_now(begun["secret"], 1)).status_code == 401
    assert _login(site, code=used).status_code == 403  # used for the confirmation, a code works once
    assert _login(site, code=_now(begun["secret"], 1)).status_code == 200
    assert _login(site, code=recovery[0].upper()).status_code == 200
    assert _login(site, code=recovery[0]).status_code == 403
    assert site.get("/api/auth/security", headers=me).json()["recoveryLeft"] == 7
    assert [_login(site, code="111111").status_code for _ in range(5)][-1] == 429
    assert _login(site, code=recovery[1]).status_code == 429  # guessing is locked for the account, from any address
    auth.reset_login_rate_limits()

    owner = {"Authorization": f"Bearer {auth.issue_session('default')[0]}"}
    assert next(u for u in site.get("/api/admin/overview", headers=owner).json()["users"] if u["id"] == SHOP)["twoStep"]
    assert site.put(f"/api/admin/users/{SHOP}/two-step-off", headers=owner).json()["twoStep"] is False
    assert _login(site).status_code == 200


def test_codes_match_the_published_standard():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238, the SHA-1 table, last six digits
    assert [auth._code_at(secret, t // 30) for t in (59, 1111111109, 20000000000)] == ["287082", "081804", "353130"]


def test_google_login_of_the_owner_asks_for_the_code_too(site, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("OWNER_EMAILS", "me@example.com")
    monkeypatch.setattr(main, "_google_claims", lambda c: {"aud": "cid", "iss": "accounts.google.com", "email_verified": "true",
                                                           "email": "me@example.com", "exp": time.time() + 60})
    google = lambda code="": site.post("/api/auth/google", json={"credential": "x", "code": code})
    assert google().status_code == 200
    secret = auth.new_two_step("default")
    assert auth.two_step_confirm("default", _now(secret, -1))
    assert google().json()["detail"]["needsCode"] is True
    assert google(_now(secret)).status_code == 200


def test_the_owner_sees_every_device_and_can_throw_a_thief_out(site):
    me, thief, other = _in(_login(site)), _in(_login(site, PHONE)), _in(_login(site, name="other"))
    devices = site.get("/api/auth/security", headers=me).json()["devices"]
    assert sorted((d["device"], d["here"]) for d in devices) == [("Chrome, Android", False), ("Chrome, Windows", True)]
    stolen = next(d["id"] for d in devices if not d["here"])
    assert site.delete(f"/api/auth/devices/{stolen}", headers=other).status_code == 404  # another shop's device
    stream = events.connect_client(SHOP)
    assert site.delete(f"/api/auth/devices/{stolen}", headers=me).json() == {"loggedOut": 1}
    assert stream.get_nowait() is None  # its live page ends as well
    assert site.get("/api/stats", headers=thief).status_code == 401
    assert site.get("/api/stats", headers=me).status_code == 200

    again = _in(_login(site, PHONE))
    assert site.post("/api/auth/password", json={"current": PASSWORD, "new": "shop1234"}, headers=me).status_code == 400
    assert site.post("/api/auth/password", json={"current": PASSWORD, "new": "rasmalai+42"}, headers=me).json() == {"loggedOut": 1}
    assert site.get("/api/stats", headers=again).status_code == 401 and site.get("/api/stats", headers=me).status_code == 200
    assert _login(site).status_code == 401 and _login(site, password="rasmalai+42").status_code == 200
    assert site.get("/api/stats", headers=other).status_code == 200

    log = site.get("/api/auth/activity", headers=me).json()
    assert {"Password badla", "Ek device logout kiya", "Login kiya"} <= {row["did"] for row in log}
    assert {"Chrome, Windows", "Chrome, Android"} <= {row["device"] for row in log}
    assert "Password badla" not in str(site.get("/api/auth/activity", headers=other).json())


# --- outgoing connections ------------------------------------------------

def test_data_can_leave_only_to_known_services(monkeypatch):
    asked = []
    monkeypatch.setattr(egress, "_lookup", lambda host, *a, **k: asked.append(host) or [(socket.AF_INET, 1, 6, "", ("93.184.216.34", 443))])
    monkeypatch.setattr(socket, "getaddrinfo", egress._checked)
    monkeypatch.setenv("SOME_SERVICE_URL", "https://my.service.example:8443/v1")
    for host in ("api.sarvam.ai", "localhost", "127.0.0.1", "indic-tts", "my.service.example", "wns2-pn1p.notify.windows.com"):
        socket.getaddrinfo(host, 443)
    for host in ("evil.example", "sarvam.ai.evil.example", "notsarvam.ai"):
        with pytest.raises(socket.gaierror):
            socket.getaddrinfo(host, 443)
    assert "evil.example" not in asked and egress.refused["evil.example"] == 1


def test_every_service_named_in_the_code_is_on_the_list():
    import pathlib
    import re
    used = set()
    backend = pathlib.Path(main.__file__).parent
    for file in [*backend.glob("*.py"), *backend.glob("app/**/*.py")]:
        used |= set(re.findall(r"[\"'](?:https|wss)://([a-z0-9.-]+\.[a-z]+)", file.read_text(encoding="utf-8")))
    assert "api.sarvam.ai" in used and [h for h in used if not egress.allowed(h)] == []


# --- much at once --------------------------------------------------------

def test_a_hundred_people_asking_for_one_report_cost_two():
    made, start = [], threading.Barrier(30)

    def work():
        time.sleep(0.05)
        made.append(1)
        return len(made)

    def ask():
        start.wait()
        load.once("report", work)

    people = [threading.Thread(target=ask) for _ in range(30)]
    [p.start() for p in people], [p.join() for p in people]
    assert len(made) <= 3
    before = len(made)
    assert load.once("report", work) == before + 1  # never an old answer


def test_slow_work_does_not_hold_up_a_call():
    async def main_():
        pile = [asyncio.create_task(load.slow(time.sleep, 0.4)) for _ in range(12)]
        await asyncio.sleep(0.05)
        began = time.perf_counter()
        await asyncio.to_thread(lambda: None)
        took = time.perf_counter() - began
        await asyncio.gather(*pile)
        return took
    assert asyncio.run(main_()) < 0.3


def test_an_answer_for_a_waiting_customer_goes_before_older_jobs(site):
    for kind, minutes in (("follow_up", 30), ("reminder", 20), ("retry_reply", 1)):
        db.add_job(kind, {}, (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat())
    assert [db.claim_next_job()["job_type"] for _ in range(3)] == ["retry_reply", "reminder", "follow_up"]


def test_day_totals_agree_with_the_events_and_outlive_the_archive(site, tmp_path):
    db.record_usage_event(SHOP, "call", "Web call ki", 5)
    db.record_usage_event(SHOP, "call", "Web call ki", 5)
    db.record_usage_event("visitor:2020-01-01:x", "visit", "/")
    with db._platform_connect() as conn:
        assert tuple(conn.execute("SELECT n, credits FROM usage_by_day WHERE tenant_id = ?", (SHOP,)).fetchone()) == (2, 10)
        conn.execute("UPDATE usage_events SET ts = '2020-01-01T00:00:00+00:00'")
        assert tuple(conn.execute("SELECT day, n, credits FROM usage_by_day WHERE tenant_id = ? AND n > 0", (SHOP,)).fetchone()) == ("2020-01-01", 2, 10)
        # An older server without the totals: counted once from the events.
        conn.execute("DELETE FROM usage_by_day")
        conn.execute("DELETE FROM platform_settings WHERE key = 'usage_by_day'")
    db.init_platform()
    db.init_platform()
    dead = auth.issue_session(SHOP)[0].split(".")[2]
    with db._platform_connect() as conn:
        assert conn.execute("SELECT n FROM usage_by_day WHERE tenant_id = ?", (SHOP,)).fetchone()[0] == 2
        conn.execute("UPDATE auth_sessions SET revoked_at = 1 WHERE jti = ?", (dead,))
    live = _in(_login(site))
    assert db.archive_old() == 1 and db.archive_old() == 0
    with db._platform_connect() as conn:
        assert [r["kind"] for r in conn.execute("SELECT kind FROM usage_events WHERE ts < '2021'")] == ["call", "call"]  # a shop's own stay
    assert db.get_auth_session(dead) is None and site.get("/api/stats", headers=live).status_code == 200
    archive = db._open(str(tmp_path / "archive.db"))
    assert archive.execute("SELECT kind, feature FROM usage_events").fetchall() == [("visit", "/")]
    archive.close()


def test_a_database_from_before_this_version_is_upgraded(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "old.db"))
    with db._platform_connect() as conn:
        conn.execute("CREATE TABLE auth_sessions (jti TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, csrf_token TEXT NOT NULL, "
                     "expires_at INTEGER NOT NULL, revoked_at INTEGER, role TEXT NOT NULL DEFAULT 'owner', phone TEXT)")
        conn.execute("INSERT INTO auth_sessions (jti, tenant_id, csrf_token, expires_at) VALUES ('old', ?, 'c', ?)", (SHOP, int(time.time()) + 999))
    db.init_platform()
    assert db.get_auth_session("old")["device"] is None
    assert db.logins(SHOP, "old") == [{"id": 1, "device": "", "place": "", "since": None, "seen": None, "here": True}]


# --- many rows, other countries ------------------------------------------

def test_many_contacts_change_or_go_in_one_step(site):
    me, other = _in(_login(site)), _in(_login(site, name="other"))
    with db.business(SHOP):
        for i in range(5):
            db.touch_contact(f"91980001234{i}", f"C{i}")
    ids = [c["id"] for c in site.get("/api/contacts", headers=me).json()]
    assert site.post("/api/bulk", json={"what": "contacts", "action": "status", "ids": ids[:2], "status": "VIP"}, headers=me).json() == {"done": 2}
    assert len(site.get("/api/contacts?status=VIP", headers=me).json()) == 2
    site.post("/api/bulk", json={"what": "contacts", "action": "delete", "ids": ids}, headers=other)
    assert len(site.get("/api/contacts", headers=me).json()) == 5  # the other shop reached only its own rows
    assert site.post("/api/bulk", json={"what": "contacts", "action": "delete", "ids": ids[:4]}, headers=me).json() == {"done": 4}
    assert len(site.get("/api/contacts", headers=me).json()) == 1
    for bad in ({"what": "users"}, {"ids": []}, {"action": "status", "status": ""}):
        assert site.post("/api/bulk", json={"what": "contacts", "action": "delete", "ids": ids, **bad}, headers=me).status_code == 422


def test_amounts_follow_the_country_of_the_shop(site):
    me = _in(_login(site))
    with db.business(SHOP):
        assert db.money(1250) == "₹1250"
    assert site.post("/api/business/profile", json={"country": "XX"}, headers=me).status_code == 400
    assert site.post("/api/business/profile", json={"country": "AE"}, headers=me).json()["country"] == "AE"
    with db.business(SHOP):
        assert db.money(1250.5) == "AED 1,250.50"
    with db.business(OTHER):
        assert db.money(1250) == "₹1250"


def test_a_platform_file_from_the_first_version_still_opens(tmp_path, monkeypatch):
    """The laptop's file has an old table called usage_daily; a new one of that name stopped the start."""
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    with db._platform_connect() as conn:
        conn.executescript("""
            CREATE TABLE auth_sessions (jti TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, csrf_token TEXT NOT NULL,
                expires_at INTEGER NOT NULL, revoked_at INTEGER, role TEXT NOT NULL DEFAULT 'owner', phone TEXT);
            CREATE TABLE usage_daily (tenant_id TEXT NOT NULL, day TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (tenant_id, day));
            CREATE TABLE usage_events (id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL, kind TEXT NOT NULL,
                feature TEXT NOT NULL, credits INTEGER NOT NULL DEFAULT 1, ts TEXT NOT NULL);
            INSERT INTO usage_daily VALUES ('t_old', '2026-12-01', 3);
            INSERT INTO usage_events (tenant_id, kind, feature, credits, ts)
                VALUES ('t_old', 'call', 'web', 5, '2026-12-01T10:00:00+00:00');
        """)
    db.init_platform()
    db.init_platform()  # every later start
    with db._platform_connect() as conn:
        assert conn.execute("SELECT calls FROM usage_daily").fetchone()[0] == 3
        assert [tuple(r) for r in conn.execute("SELECT * FROM usage_by_day")] == [("t_old", "2026-12-01", "call", 1, 5)]


@pytest.mark.parametrize("host", ["shop.example/health?x=", "shop.example/health#", "shop.example/api/plans?x="])
def test_a_made_up_host_does_not_open_the_door(site, host):
    """An older Starlette read the address from the Host header, so /health there looked like an open page."""
    for path in ("/api/stats", "/api/agents", "/api/billing"):
        assert TestClient(main.app).get(path, headers={"host": host}).status_code in (400, 401)
