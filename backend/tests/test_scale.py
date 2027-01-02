"""No news lost, no half-done work, old addresses keep working, one answer per screen."""

import asyncio
import os

import pytest
from starlette.websockets import WebSocketDisconnect

from app.security import auth
from app.core import db
from app.core import events
from app.core import mailer
import main
from app.core import outbox
from app.core import push
from app.core import saga
from app.ai import tools
from app.security import webcall_gate
from test_security_layers import SHOP, _in, _login, site  # noqa: F401


@pytest.fixture
def rung(monkeypatch):
    """The owner's phone: what it was told."""
    said = []
    monkeypatch.setattr(push, "configured", lambda: True)
    monkeypatch.setattr(push, "notify", lambda title, body, data=None, tag="", must_arrive=False: said.append((title, body, tag)) or 1)
    return said


def _left(tenant=SHOP):
    with db.business(tenant):
        return [(c["tbl"], c["op"], c["tries"]) for c in db.pending_changes()]


# --- outbox and change list ---------------------------------------------

def test_a_booking_reaches_the_page_and_the_phone_even_after_a_crash(site, rung):
    with db.business(SHOP):
        db.add_booking("2 kg jalebi", name="Ramesh", phone="9812345670", when_text="kal 5 baje")
    assert ("bookings", "new", 0) in _left()  # the app stops here; the news waits in the database

    async def after_the_restart():
        page, stranger = events.connect_client(SHOP), events.connect_client("default")
        await outbox.deliver(SHOP)
        return page.get_nowait(), stranger.empty()

    message, stranger_heard_nothing = asyncio.run(after_the_restart())
    assert "data_change" in message and '"bookings"' in message and stranger_heard_nothing
    assert rung == [("Nayi booking", "Ramesh: 2 kg jalebi kal 5 baje", "booking-1")]
    assert _left() == []


def test_news_is_written_only_together_with_the_data(site):
    with db.business(SHOP), pytest.raises(ZeroDivisionError), db.connect() as conn:
        conn.execute("INSERT INTO bookings (item, channel, created_at) VALUES ('x', 'call', '2026')")
        1 / 0
    assert _left() == []


def test_a_phone_that_cannot_be_reached_is_tried_again_and_then_given_up(site, monkeypatch, rung):
    def dead(*a, **k): raise RuntimeError("no network")
    monkeypatch.setattr(push, "notify", dead)
    with db.business(SHOP):
        db.add_booking("1 kg barfi")
    left = [asyncio.run(outbox.deliver(SHOP)) for _ in range(outbox.MAX_TRIES)]
    assert left == [1, 1, 1, 1, 0] and _left() == []


def test_only_calls_from_customers_ring(site, rung):
    with db.business(SHOP):
        db.upsert_call("WEB-1", id="WEB-1", status="ended", phone="Web call", intent="Inquiry", outcome="Answered")
        db.upsert_call("TEL-1", id="TEL-1", status="active", phone="9812345670")
        asyncio.run(outbox.deliver(SHOP))
        assert rung == []
        db.upsert_call("TEL-1", status="ended", outcome="Answered")
        asyncio.run(outbox.deliver(SHOP))
        db.upsert_call("TEL-1", status="ended", name="Ramesh", intent="Inquiry", outcome="Booked")  # the summary, seconds later
        asyncio.run(outbox.deliver(SHOP))
    assert [r[0] for r in rung] == ["Call aaya tha"]


def test_reading_pages_changes_nothing(site):
    """Otherwise a page would refresh itself for ever: read, change, refresh, read."""
    mine = _in(_login(site))
    asyncio.run(outbox.deliver(SHOP))
    for route in main.app.routes:
        if "GET" in getattr(route, "methods", ()) and route.path.startswith("/api/") and "{" not in route.path and route.path != "/api/events":
            site.get(route.path, headers=mine)
    assert _left() == []


# --- all or nothing -----------------------------------------------------

def test_undo_runs_backwards_and_one_failing_undo_does_not_stop_the_rest():
    done = []
    with pytest.raises(ValueError), saga.steps() as undo:
        undo(lambda: done.append("file"))
        undo(lambda: 1 / 0)
        undo(lambda: done.append("user"))
        raise ValueError
    assert done == ["user", "file"]


def test_a_sign_up_whose_mail_fails_leaves_nothing_and_can_be_repeated(site, monkeypatch):
    form = {"email": "naya@example.com", "username": "naya_shop", "password": "gulab-jamun-77"}
    monkeypatch.setattr(mailer, "otp_enabled", lambda: True)
    monkeypatch.setattr(mailer, "send_otp", lambda *a: False)
    before = db.tenant_ids()
    assert site.post("/api/auth/signup", json=form).status_code == 502
    assert (db.tenant_ids(), db.email_exists(form["email"]), db.get_email_otp(form["email"])) == (before, False, None)
    monkeypatch.setattr(mailer, "send_otp", lambda *a: True)
    assert site.post("/api/auth/signup", json=form).status_code == 201


def test_a_business_in_use_is_never_removed(site):
    auth.issue_session(SHOP)
    with pytest.raises(RuntimeError):
        db.forget_new_business(SHOP)
    assert os.path.exists(db.tenant_db_path(SHOP))


def test_a_sale_and_its_stock_move_together(site):
    with db.business(SHOP):
        ghee = db.add_stock_item("Ghee", quantity=10, rate=600)["id"]
        bill = db.create_bill("Ramesh")["id"]
        db.add_bill_item(bill, "Ghee", 3, 600, stock_id=ghee)
        assert db.get_stock_item(ghee)["quantity"] == 7
        with pytest.raises(Exception):
            db.add_bill_item(bill, "Ghost", 1, 10, stock_id=999)
        assert [i["name"] for i in db.get_bill(bill)["items"]] == ["Ghee"]
        assert db.add_stock_entry(ghee, "in", 5)["newQuantity"] == 12


def test_a_bill_that_fails_half_way_is_not_kept(site, monkeypatch):
    def broken(*a, **k): raise RuntimeError
    monkeypatch.setattr(db, "add_bill_item", broken)
    with db.business(SHOP):
        with pytest.raises(RuntimeError):
            tools._create_bill({"customer_name": "Ramesh", "total": 500}, {})
        assert db.get_bills() == []


# --- versions, one answer per screen ------------------------------------

def test_the_versioned_address_is_the_same_door(site):
    mine = _in(_login(site))
    new, old = site.get("/api/v1/stats", headers=mine), site.get("/api/stats", headers=mine)
    assert new.json() == old.json() and new.headers["API-Version"] == "1"
    assert site.get("/api/v1/stats").status_code == 401
    assert site.get("/api/v1/contacts?q=1'%20OR%20'1'='1", headers=mine).status_code == 400  # the firewall sees it too
    assert site.get("/api/v2/stats", headers=mine).status_code == 404
    with pytest.raises(WebSocketDisconnect) as closed, site.websocket_connect("/api/v1/phone/stream/made-up"):
        pass
    assert closed.value.code == webcall_gate.WS_CLOSE_INVALID_TICKET  # a live call finds its way too


def test_the_first_screen_comes_in_one_answer_and_survives_a_broken_part(site, monkeypatch):
    mine = _in(_login(site))
    with db.business(SHOP):
        db.upsert_call("tel-0001", status="ended", phone="9812345670", intent="Phone call", outcome="Booked", duration_sec=65)
    wide, phone = (site.get(f"/api/screens/dashboard?view={v}", headers=mine).json() for v in ("web", "phone"))
    assert wide["stats"] == site.get("/api/stats", headers=mine).json() and wide["calls"][0]["duration"] == "1m 05s"
    assert "duration" not in phone["calls"][0] and wide["health"] is None
    def broken(): raise RuntimeError
    monkeypatch.setattr(db, "get_stats", broken)
    r = site.get("/api/screens/dashboard", headers=mine)
    assert r.status_code == 200 and r.json()["stats"] is None and r.json()["calls"]
