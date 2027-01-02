"""Speed, privacy between businesses, limits and backups."""

import asyncio
import gzip
import json
import logging
import os
import time

import httpx
import pytest
from starlette.testclient import TestClient

from app.security import auth
from app.core import db
from app.core import events
import main
from app.speech import recording
from app.security import request_guard
from app.speech import voice

TENANT = "t_00000000000000aa"


@pytest.fixture
def site(monkeypatch, tmp_path):
    """The main owner's workspace plus one other business, on empty databases."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "main.db"))
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    monkeypatch.setattr(db, "_TENANTS_DIR", str(tmp_path / "tenants"))
    db.init()
    db.init_platform()
    db.create_owner_credential("default", "x")
    db.create_user("shop@example.com", "shop", "x", TENANT, verified=1)
    db.ensure_tenant_db(TENANT)
    return TestClient(main.app)


def _as(tenant, **kw):
    return {"Authorization": f"Bearer {auth.issue_session(tenant, **kw)[0]}"}


def _chats(n, messages=3):
    with db.connect() as conn:
        for i in range(n):
            conn.execute("INSERT INTO conversations (id, name, phone, updated_at) VALUES (?, ?, ?, ?)",
                         (i + 1, f"Customer {i}", f"9198000{i:05d}", f"2026-01-01T00:{i:02d}:00+00:00"))
            for m in range(messages):
                conn.execute("INSERT INTO messages (conversation_id, sender, kind, body, read, created_at) VALUES (?,?,?,?,?,?)",
                             (i + 1, "us" if m == 1 else "them", "text", f"chat {i} line {m}", int(m == 0),
                              f"2026-01-01T00:00:{m:02d}+00:00"))


# --- speed --------------------------------------------------------------

def test_chat_list_costs_the_same_number_of_queries_for_any_number_of_chats(site, monkeypatch):
    statements, real = [], db._open

    def counting(*a, **k):
        conn = real(*a, **k)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(db, "_open", counting)
    counts = {}
    for full in (True, False):
        with db.connect() as conn:
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM conversations")
        for n in (2, 40):
            with db.connect() as conn:
                conn.execute("DELETE FROM messages")
                conn.execute("DELETE FROM conversations")
            _chats(n)
            statements.clear()
            assert len(db.get_conversations(summary=not full)) == n
            counts[full, n] = len(statements)
    assert counts[True, 2] == counts[True, 40] and counts[False, 2] == counts[False, 40]


def test_short_and_full_chat_lists_agree(site):
    _chats(3)
    with db.connect() as conn:
        conn.execute("INSERT INTO conversations (id, name, phone, updated_at) VALUES (9, 'Empty', '919800099999', '2025-01-01')")
        conn.execute("INSERT INTO opt_outs (phone, created_at) VALUES ('919800000001', '2026-01-01')")
    full, short = db.get_conversations(), db.get_conversations(summary=True)
    assert [m["text"] for m in full[0].pop("messages")] == ["chat 2 line 0", "chat 2 line 1", "chat 2 line 2"]
    for c in full[1:]:
        c.pop("messages")
    assert full == short
    assert [c["phone"][-5:] for c in short] == ["00002", "00001", "00000", "99999"]
    assert short[0]["last"] == "chat 2 line 2" and short[0]["unread"] == 1
    assert [c["isOptedOut"] for c in short] == [False, True, False, False]
    assert short[3]["last"] == "" and short[3]["lastInboundIso"] is None


def test_response_rate_counts_chats_with_a_sent_reply(site):
    _chats(4, messages=1)
    with db.connect() as conn:
        conn.execute("INSERT INTO messages (conversation_id, sender, kind, body, failed, created_at) VALUES (1,'us','text','ok',0,'2026-01-02')")
        conn.execute("INSERT INTO messages (conversation_id, sender, kind, body, failed, created_at) VALUES (2,'us','text','lost',1,'2026-01-02')")
    assert db.get_stats()["whatsappResponseRate"] == 25.0


def test_calls_and_contacts_search_the_whole_list_not_only_the_loaded_part(site):
    with db.connect() as conn:
        for i in range(60):
            conn.execute("INSERT INTO calls (id, name, phone, intent, outcome, started_at) VALUES (?,?,?,?,?,?)",
                         (f"c{i}", f"Caller {i}", f"98{i:08d}", "100% paneer" if i == 0 else "Hours",
                          "Booked" if i < 2 else "Answered", f"2026-01-01T00:{i:02d}:00+00:00"))
            conn.execute("INSERT INTO contacts (name, phone, status, created_at, last_seen_at) VALUES (?,?,?,?,?)",
                         (f"Person {i}", f"97{i:08d}", "Lost" if i == 0 else "New", "2026-01-01", f"2026-01-01T00:{i:02d}:00+00:00"))
    owner = _as("default")

    def names(path):
        return [r["name"] for r in site.get(path, headers=owner).json()]

    assert len(names("/api/calls?limit=51")) == 51 and names("/api/calls?limit=1") == ["Caller 59"]
    assert names("/api/calls?limit=5&q=PANEER") == names("/api/calls?limit=5&q=100%25") == ["Caller 0"]
    assert names("/api/calls?limit=5&outcome=Booked") == ["Caller 1", "Caller 0"]
    assert names("/api/calls?limit=5&outcome=Booked&q=caller 1") == ["Caller 1"]
    assert len(names("/api/contacts?limit=51")) == 51
    assert names("/api/contacts?limit=5&q=lost") == ["Person 0"]
    assert site.get("/api/calls?limit=-1", headers=owner).status_code == 422


@pytest.fixture
def webui(tmp_path, monkeypatch):
    folder = tmp_path / "ui"
    folder.mkdir()
    (folder / "app-1.js").write_text("plain")
    (folder / "app-1.js.br").write_bytes(b"small")
    (folder / "only.js").write_text("plain only")
    from fastapi import FastAPI
    app = FastAPI()
    app.mount("/assets", main.BuiltFiles(directory=folder))
    return TestClient(app)


def test_built_files_are_sent_small_and_kept_by_the_browser(webui):
    plain = webui.get("/assets/app-1.js", headers={"Accept-Encoding": "gzip"})
    assert plain.content == b"plain" and "content-encoding" not in plain.headers
    with webui.stream("GET", "/assets/app-1.js", headers={"Accept-Encoding": "gzip, br"}) as small:
        assert b"".join(small.iter_raw()) == b"small"
    assert small.headers["content-encoding"] == "br"
    assert small.headers["content-type"].split(";")[0] == plain.headers["content-type"].split(";")[0]
    for r in (plain, small):
        assert "immutable" in r.headers["cache-control"] and r.headers["vary"] == "Accept-Encoding"
    assert webui.get("/assets/only.js", headers={"Accept-Encoding": "br"}).text == "plain only"
    missing = webui.get("/assets/gone.js", headers={"Accept-Encoding": "br"})
    assert missing.status_code == 404 and "cache-control" not in missing.headers


def test_big_lists_are_compressed_but_logins_and_live_events_are_not(site, monkeypatch):
    _chats(40)
    owner = {**_as("default"), "Accept-Encoding": "gzip"}
    with site.stream("GET", "/api/conversations?summary=true", headers=owner) as r:
        raw = b"".join(r.iter_raw())
    assert r.headers["content-encoding"] == "gzip" and len(json.loads(gzip.decompress(raw))) == 40
    for path in ("/api/auth/session", "/api/events", "/api/calls/abc/recording", "/api/web-call/ticket"):
        assert not request_guard.GZIP.fullmatch(path)


# --- privacy between businesses -----------------------------------------

def test_live_events_stay_inside_the_business_they_belong_to(site):
    tickets = {t: site.post("/api/events/ticket", headers=_as(t)).json()["ticket"] for t in ("default", TENANT)}

    async def scenario():
        boxes = {t: events.connect_client(events.verify_and_consume_ticket(k)) for t, k in tickets.items()}
        try:
            tok = db.set_active_tenant(TENANT)
            events.broadcast("message_update", {"phone": "919800012345"})
            db.reset_active_tenant(tok)
            return {t: q.qsize() for t, q in boxes.items()}
        finally:
            for q in boxes.values():
                events._clients.pop(q, None)

    assert asyncio.run(scenario()) == {"default": 0, TENANT: 1}
    assert events.verify_and_consume_ticket(tickets["default"]) is None  # single use


@pytest.mark.parametrize("method,path,body", [
    ("post", "/api/models/switch", {"type": "tts", "model_id": "edge"}),
    ("put", "/api/models/routing", {"mode": "fastest"}),
    ("put", "/api/models/sarvam/key", {"value": "sk_test_12345678"}),
    ("post", "/api/models/sarvam/test", {}),
    ("post", "/api/models/benchmark", {}),
    ("get", "/api/models/hub", None),
    ("get", "/api/doctor", None),
    ("get", "/api/system/info", None),
    ("get", "/api/admin/overview", None),
    ("get", "/api/admin/engines", None),
    ("get", "/api/admin/live/overview", None),
    ("put", "/api/admin/plans", {"freeCredits": 9999, "packs": []}),
    ("put", f"/api/admin/users/{TENANT}/credits", {"add": 9999}),
    ("put", f"/api/admin/users/{TENANT}/engine", {}),
    ("post", "/api/voice/provider", {"provider": "edge"}),
    ("get", "/api/admin/latency", None),
    ("get", "/api/admin/users/default", None),
    ("post", "/api/vapi/sip-number", {"sip_uri": "sip:x@y"}),
])
def test_settings_shared_by_everyone_belong_to_the_main_owner(site, method, path, body):
    kw = {"json": body} if body is not None else {}
    # 403, not 401: the dashboard signs out on 401.
    assert getattr(site, method)(path, headers=_as(TENANT), **kw).status_code == 403


def test_main_owner_still_reaches_the_shared_settings(site):
    for path in ("/api/models/hub", "/api/system/info", "/api/admin/latency"):
        assert site.get(path, headers=_as("default")).status_code == 200
    assert site.get("/api/system/status", headers=_as("default")).json()["isMainOwner"] is True
    assert site.get("/api/system/status", headers=_as(TENANT)).json()["isMainOwner"] is False


def test_admin_panel_answers_only_on_this_computer(site):
    owner, public = _as("default"), {"Host": "shop.ngrok-free.dev", "X-Forwarded-For": "203.0.113.7"}
    for method, path in (("get", "/api/admin/overview"), ("get", "/api/admin/latency"), ("get", "/api/admin/phone-lines"),
                         ("get", f"/api/admin/users/{TENANT}"), ("put", f"/api/admin/phone-lines/{TENANT}")):
        call = lambda extra: getattr(site, method)(path, headers={**owner, **extra}, **({"json": {"number": ""}} if method == "put" else {})).status_code
        assert call({"Host": "localhost:8000"}) in (200, 409), path  # 409: this shop has no phone line yet
        assert call(public) == 404, path  # the right login, but over the public link
        assert call({**public, "Host": "localhost:8000"}) == 404, path
        assert call({**public, "X-Forwarded-For": "127.0.0.1"}) == 404, path
        assert call({**public, "Host": "localhost", "X-Forwarded-For": "127.0.0.1, 203.0.113.7"}) == 404, path
    assert site.get("/api/admin/overview", headers={"Host": "localhost:8000"}).status_code == 401  # still needs the login


def test_new_owner_password_works_and_leaves_shops_alone(site):
    from set_owner_password import set_password

    db.create_user("owner@example.com", "owner", auth.hash_passphrase("purana-password"), "default", verified=1)
    shop = db.get_user_by_login("shop")["password_hash"]
    with pytest.raises(SystemExit):
        set_password("chhota")
    assert set_password("naya-password-1") == "owner"
    login = lambda pw: site.post("/api/auth/login", json={"identifier": "owner", "password": pw}).status_code
    assert (login("naya-password-1"), login("purana-password")) == (200, 401)
    assert db.get_user_by_login("shop")["password_hash"] == shop


def test_a_customer_login_opens_only_the_customer_page(site):
    customer = _as("default", role="customer", phone="919800012345")
    assert site.get("/api/customer/me", headers=customer).status_code == 200
    for path in ("/api/stats", "/api/admin/overview", "/api/languages", "/api/agents"):
        assert site.get(path, headers=customer).status_code == 403
    assert site.post("/api/events/ticket", headers=customer).status_code == 403


# --- limits -------------------------------------------------------------

def test_one_visitor_cannot_flood_the_api_or_create_endless_accounts(site, monkeypatch):
    monkeypatch.setattr(request_guard, "PER_MINUTE", 3)
    monkeypatch.setattr(request_guard.time, "time", lambda: 6000.0)
    codes = [site.get("/api/auth/session", headers={"X-Forwarded-For": "9.9.9.9"}).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert site.get("/api/auth/session", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 200
    assert {site.get("/api/auth/session").status_code for _ in range(9)} == {200}  # this computer: the WhatsApp bridge


def test_signups_from_one_address_are_limited(site, monkeypatch):
    monkeypatch.setattr(main.mailer, "otp_enabled", lambda: False)
    monkeypatch.setattr(main, "SIGNUPS_PER_HOUR", 2)
    main._SIGNUPS.clear()

    def signup(i, ip="7.7.7.7"):
        site.cookies.clear()
        return site.post("/api/auth/signup", headers={"X-Forwarded-For": ip},
                         json={"email": f"u{i}@example.com", "username": f"user_{i}", "password": "long-enough"}).status_code

    assert [signup(1), signup(2), signup(3)] == [201, 201, 429]
    assert signup(4, "6.6.6.6") == 201
    assert db.email_exists("u3@example.com") is False


# --- seeing what is slow, and not losing data ----------------------------

def test_slow_and_failed_requests_are_logged_without_private_data(site, monkeypatch, caplog):
    request_guard.recent.clear()
    monkeypatch.setattr(request_guard, "SLOW_MS", 0)
    with caplog.at_level(logging.WARNING, logger="voiceflow.request"):
        r = site.get("/api/customer/overview?phone=919800012345", headers=_as("default"))
    line = json.loads(caplog.records[-1].message)
    assert line["id"] == r.headers["x-request-id"] and line["route"] == "/api/customer/overview"
    assert "919800012345" not in caplog.text


def test_speed_report_shows_the_slowest_visitors(site):
    request_guard.recent.clear()
    request_guard.recent.extend([("/api/calls", 10.0, 200)] * 90 + [("/api/calls", 900.0, 500)] * 10)
    calls = next(r for r in site.get("/api/admin/latency", headers=_as("default")).json()["routes"] if r["route"] == "/api/calls")
    assert calls == {"route": "/api/calls", "count": 100, "p50": 10, "p95": 900, "errors": 10}


def test_daily_backup_opens_and_old_ones_go(site, tmp_path):
    _chats(2)
    old = tmp_path / "backups"
    for day in range(1, 9):
        (old / f"2020-01-0{day}").mkdir(parents=True)
    (old / "my-own-copy").mkdir()
    folder = db.backup_all(keep=3)
    assert sorted(os.listdir(folder)) == sorted(["main.db", "platform.db", f"{TENANT}.db"])
    assert sorted(os.listdir(old)) == ["2020-01-07", "2020-01-08", os.path.basename(folder), "my-own-copy"]
    tok = db.set_active_db_path(os.path.join(folder, "main.db"))
    try:
        assert len(db.get_conversations()) == 2
    finally:
        db.reset_active_db_path(tok)
    stamp = os.path.getmtime(os.path.join(folder, "main.db"))
    time.sleep(0.05)
    assert db.backup_all(keep=3) == folder and os.path.getmtime(os.path.join(folder, "main.db")) == stamp


def test_hosted_site_makes_the_daily_backup(site, tmp_path, monkeypatch):
    naps = []

    async def nap(seconds):
        naps.append(seconds)
        if len(naps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(main.worker.asyncio, "sleep", nap)
    monkeypatch.setattr(main.worker.db, "backup_all", lambda real=db.backup_all: real() if naps else 1 / 0)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main.worker.backup_daily())  # the first try fails, the next one still comes
    assert [os.path.exists(tmp_path / "backups" / day / "main.db") for day in os.listdir(tmp_path / "backups")] == [True]


def test_an_almost_full_disk_stops_recordings_not_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "REC_DIR", str(tmp_path))
    monkeypatch.setattr(recording, "MIN_FREE_BYTES", 1 << 60)
    full = recording.Recorder("full")
    full.add("agent", b"sound", "mp3")
    assert full.count == 0 and full.finish() is None


@pytest.mark.parametrize("delete_chats", [False, True])
def test_whatsapp_logout_unlinks_and_only_deletes_chats_when_asked(site, monkeypatch, delete_chats):
    calls = []

    def bridge(request):
        calls.append((request.url.path, request.url.params.get("wipe"), request.headers["x-tenant-id"]))
        return httpx.Response(200, json={"ok": True, "wiped": True, "unlinked": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(main.whatsapp_web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(bridge), **kw))
    monkeypatch.setattr(main.whatsapp, "PROVIDER", "web")
    _chats(2)  # the main owner's, must stay
    with db.business(TENANT):
        _chats(3)
    r = site.post("/api/whatsapp/logout", headers=_as(TENANT), json={"delete_chats": delete_chats})
    assert r.json() == {"ok": True, "unlinked": True, "chats_deleted": 3 if delete_chats else 0}
    assert calls == [("/logout", "true", TENANT)]
    assert len(db.get_conversations()) == 2
    with db.business(TENANT), db.connect() as conn:
        left = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("conversations", "messages")]
    assert left == ([0, 0] if delete_chats else [3, 9])


def test_whatsapp_logout_that_fails_keeps_the_chats(site, monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(main.whatsapp_web.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(502)), **kw))
    monkeypatch.setattr(main.whatsapp, "PROVIDER", "web")
    _chats(2)
    assert site.post("/api/whatsapp/logout", headers=_as("default"), json={"delete_chats": True}).status_code == 502
    assert len(db.get_conversations()) == 2


def test_a_stranger_learns_nothing_about_the_setup(site):
    assert site.get("/health").json() == {"ok": True}
    assert set(site.get("/health/ready").json()) == {"ready", "worker", "db", "checks"}
    assert "self_check" in site.get("/health", headers=_as(TENANT)).json()


HERE, BROWSER = {"Host": "localhost:8000"}, "Mozilla/5.0 (Linux; Android 14) Chrome/130"


def _history(site, tenant=TENANT, rows=200):
    r = site.get(f"/api/admin/users/{tenant}?rows={rows}", headers={**_as("default"), **HERE})
    assert r.status_code == 200
    return r.json()


def test_what_a_shop_does_is_saved_while_the_admin_panel_is_closed(site):
    shop = _as(TENANT)
    db.create_user("new@example.com", "newshop", auth.hash_passphrase("sahi-password"), "t_00000000000000bb", verified=1)
    assert site.post("/api/stock", headers=shop, json={"name": "Rice", "quantity": 5}).status_code == 200
    assert site.post("/api/events/ticket", headers=shop).status_code == 200  # the page does this by itself
    assert site.post("/api/stock", headers=shop, json={}).status_code == 422  # did not happen
    for password in ("galat-password", "sahi-password"):
        site.post("/api/auth/login", json={"identifier": "newshop", "password": password})
    site.cookies.clear()  # the next requests come from the owner
    did = lambda tenant: [e["feature"] for e in _history(site, tenant)["events"]]
    assert did(TENANT) == ["Stock mein cheez jodi"]
    assert did("t_00000000000000bb") == ["Login kiya", "Login nahi hua: galat password"]
    assert db.admin_overview()["totals"]["credits"] == 0  # only calls and answers cost something


def test_every_action_has_a_readable_name():
    from app.core import activity

    routes = {(m, r.path) for r in main.app.routes for m in (getattr(r, "methods", None) or ()) if m not in ("GET", "HEAD", "OPTIONS")}
    unnamed = sorted((m, p) for m, p in routes if (activity.label(m, p) or "").startswith(m))
    assert not unnamed, "give these a name in activity.py, or list them as noise"


def test_admin_panel_shows_every_account_with_all_that_is_stored(site):
    db.create_user("quiet@example.com", "quiet", "x", "t_00000000000000cc", verified=0)
    with db.business(TENANT):
        _chats(2)
    for i in range(205):
        db.record_usage_event(TENANT, "feature", "Calls" if i % 5 else "Bills")
    overview = db.admin_overview()
    users = {u["name"]: u for u in overview["users"]}
    assert "@example.com" not in json.dumps(overview)
    assert overview["topPages"] == [{"page": "Calls", "n": 164}, {"page": "Bills", "n": 41}]
    assert users["shop"]["lastSeen"] and users["shop"]["lastPage"] == "Calls"
    assert users["quiet"]["lastSeen"] is None and users["quiet"]["joined"] and not users["quiet"]["verified"]
    first = _history(site)
    assert [(p["feature"], p["n"]) for p in first["pages"]] == [("Calls", 164), ("Bills", 41)]
    stored = {s["label"]: s["count"] for s in first["stored"]}
    assert (stored["WhatsApp chats"], stored["WhatsApp messages"], stored["Bills"]) == (2, 6, 0)
    assert (len(first["events"]), len(_history(site, rows=400)["events"])) == (200, 205)
    assert site.get("/api/admin/users/t_ffffffffffffffff", headers={**_as("default"), **HERE}).status_code == 404


def test_visitors_without_a_login_are_counted_once_a_day_and_not_identifiable(site):
    def visit(path, ip, agent=BROWSER, host="shop.ngrok-free.dev"):
        assert site.get(path, headers={"Host": host, "X-Forwarded-For": ip, "User-Agent": agent}).status_code == 200

    for path, ip in (("/", "203.0.113.7"), ("/", "203.0.113.7"), ("/app/calls", "203.0.113.7"), ("/", "203.0.113.8")):
        visit(path, ip)
    visit("/", "203.0.113.9", agent="curl/8")
    visit("/", "127.0.0.1", host="localhost:8000")  # the owner's own computer
    summary = db.admin_overview(7)
    assert summary["totals"]["visitorsToday"] == 2 and [d["visitors"] for d in summary["daily"]] == [0] * 6 + [2]
    assert sorted(e["feature"] for e in summary["recent"]) == ["Login page", "Website ka pehla page", "Website ka pehla page"]
    assert {e["page"]: e["n"] for e in summary["exits"]} == {"Login page": 1, "Website ka pehla page": 1}
    assert summary["sources"] == [{"source": "Seedha link", "n": 2}]
    assert [f["n"] for f in summary["funnel"]][:2] == [2, 1]
    assert all(u["name"] in ("shop", "Owner (you)") for u in summary["users"])
    with db._platform_connect() as conn:
        saved = " ".join(str(tuple(r)) for r in conn.execute("SELECT * FROM usage_events"))
    assert "203.0.113" not in saved


def test_many_logins_at_once_do_not_fill_the_memory(monkeypatch):
    """One Argon2 check takes 64 MB: 20 at once used 1.4 GB, more than a small server has."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    lock, running, most = threading.Lock(), 0, 0

    class Slow:
        def verify(self, *_):
            nonlocal running, most
            with lock:
                running += 1
                most = max(most, running)
            time.sleep(0.02)
            with lock:
                running -= 1
            return True

        hash = verify

    monkeypatch.setattr(auth, "_PASSWORD_HASHER", Slow())
    with ThreadPoolExecutor(12) as pool:
        checks = list(pool.map(lambda i: auth.verify_passphrase("x", "y") if i % 2 else auth.hash_passphrase("x"), range(12)))
    assert all(checks) and most <= 2


def test_pages_of_the_old_address_open_at_the_new_one_but_calls_stay(site):
    old = {"Host": "voiceflow-hackmatrix-production.up.railway.app"}
    for path in ("/", "/pricing", "/app/calls?day=1&x=a%20b"):
        r = site.get(path, headers=old, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (302, "https://voiceguruai.in" + path)
        assert site.get(path, headers={"Host": "voiceguru-ai.up.railway.app"}, follow_redirects=False).status_code == 200
    assert site.get("/health/ready", headers=old, follow_redirects=False).status_code == 200
    assert site.get("/icon-192.png", headers=old, follow_redirects=False).status_code == 200
    assert site.get("/api/nothing-here", headers=old, follow_redirects=False).status_code in (401, 404)
    assert site.post("/api/phone/answer", headers=old, follow_redirects=False).status_code == 403  # not signed by Plivo


def test_the_app_link_shows_a_stranger_the_website_first(site):
    def go(path, **head):
        r = site.get(path, headers={"Host": "voiceguruai.in", "X-Forwarded-For": "203.0.113.7", **head}, follow_redirects=False)
        return r.status_code, r.headers.get("location")

    assert go("/app") == go("/app/") == (302, "/")
    assert go("/app?utm_source=ig") == (302, "/?utm_source=ig")  # the campaign is still counted
    for path in ("/app?login=1", "/app?signup=1", "/app/calls"):  # the website's buttons, and a link from a notification
        assert go(path) == (200, None), path
    assert go("/app", Cookie=f"{auth.SESSION_COOKIE_NAME}={auth.issue_session('default')[0]}") == (200, None)
    assert go("/app", Cookie=f"{auth.SESSION_COOKIE_NAME}=made-up") == (302, "/")


@pytest.mark.parametrize("api_token", ["", "server-token"])  # the laptop has none, a hosted server must have one
def test_a_shop_is_never_told_to_sign_in_again_on_its_own_pages(site, monkeypatch, api_token):
    """The dashboard empties every page on a 401, so one wrong 401 hid a signed-in shop's agents."""
    monkeypatch.setattr(auth, "API_TOKEN", api_token)
    shop = _as(TENANT)
    for method, path, body in (
        ("get", "/api/business/profile", None), ("post", "/api/business/profile", {"business_name": "Asha Clinic"}),
        ("get", "/api/whatsapp/status", None), ("post", "/api/whatsapp/clear-error", None),
        ("post", "/api/whatsapp/allowlist", {"phone": "919800012345"}), ("delete", "/api/whatsapp/allowlist/919800012345", None),
        ("get", "/api/whatsapp/decisions", None), ("get", "/api/whatsapp/retention", None),
        ("put", "/api/whatsapp/retention", {"days": 30}), ("post", "/api/whatsapp/sync", {}), ("get", "/api/web-call/ticket", None),
    ):
        status = site.request(method, path, headers=shop, json=body).status_code
        assert status not in (401, 403), path
        assert site.request(method, path, json=body).status_code == 401 or path == "/api/web-call/ticket", path
    assert site.get("/api/business/profile", headers=shop).json()["business_name"] == "Asha Clinic"
    assert site.get("/api/business/profile", headers=_as("default")).json()["business_name"] != "Asha Clinic"


@pytest.mark.parametrize("api_token", ["", "server-token"])
def test_a_shop_cannot_make_itself_the_main_owner(site, monkeypatch, api_token):
    monkeypatch.setattr(auth, "API_TOKEN", api_token)
    claim = {"username": "shop", "passphrase": "long-enough-1", "tenant_id": "default"}
    r = site.post("/api/auth/bootstrap", headers=_as(TENANT), json=claim)
    assert r.status_code == 401 and "sessionToken" not in r.json()


def test_only_the_main_owner_sees_technical_messages(site, monkeypatch):
    """Shops and visitors were told to edit backend/.env, which only the server's owner can do."""
    async def broken(refresh=False):
        raise RuntimeError("External TTS disabled by policy (ALLOW_EXTERNAL_TTS=false).")
    monkeypatch.setattr(voice, "library", broken)
    seen = {who: site.get("/api/voice/library", headers=h) for who, h in (("shop", _as(TENANT)), ("owner", _as("default")))}
    visitor = site.post("/api/auth/google", json={"credential": "x"})
    assert [seen["shop"].status_code, visitor.status_code] == [503, 503]
    assert "ALLOW_EXTERNAL_TTS" in seen["owner"].json()["detail"]
    for r in (seen["shop"], visitor):
        assert r.json()["detail"] == main.PLAIN_ERROR
    # Messages written for the shop, and the ones the dashboard acts on, stay as they are.
    assert site.get("/api/agents").json()["detail"] == "Authentication required"
    assert site.post("/api/voice/preview", headers=_as(TENANT), json={"text": "a", "provider": "zzz"}).json()["detail"] == "Unknown TTS provider: 'zzz'"


def test_listening_to_a_voice_on_a_slow_line_says_what_is_wrong(site, monkeypatch):
    """The voice took longer than 10 s: that was a "500" with "TTS provider edge exceeded total budget"."""
    async def slow(*_, **__):
        raise TimeoutError("TTS provider edge exceeded total budget (10.0s)")
    monkeypatch.setattr(voice, "synthesize", slow)
    r = site.post("/api/voice/preview", headers=_as(TENANT), json={"text": "Namaste"})
    assert r.status_code == 503 and "internet" in r.json()["detail"]
    assert db.credits(TENANT)["credits"] == 0


def test_voice_providers_without_a_key_are_not_offered(site, monkeypatch):
    monkeypatch.setattr(voice, "_current_provider", lambda: "edge")  # the one in use is always listed
    monkeypatch.setattr(voice, "_cartesia_key", lambda: "")
    monkeypatch.setattr(voice, "_sarvam_key", lambda: "")
    offered = lambda: site.get("/api/voice/profile", headers=_as("default")).json()["providers"]
    assert "edge" in offered() and not {"cartesia", "sarvam"} & set(offered())
    assert "voicestudio" in offered()
    monkeypatch.setenv("LIGHT", "1")
    monkeypatch.setattr(voice, "_sarvam_key", lambda: "k")
    assert "sarvam" in offered() and "voicestudio" not in offered()


def test_a_crash_shows_a_shop_no_code_details(site, monkeypatch):
    def crash():
        raise KeyError("secret_column")
    monkeypatch.setattr(voice, "profile", crash)
    assert site.get("/api/voice/profile", headers=_as(TENANT)).json() == {"detail": main.PLAIN_ERROR}
    assert "KeyError" in site.get("/api/voice/profile", headers=_as("default")).json()["detail"]
