"""The robot sees what is wrong, late work runs in every shop, and the rescue brings everything back."""

import asyncio
import os
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from app.core import db
import recover
from app.health import watch
from app.chat import whatsapp
from app.core import worker
from test_scale import rung  # noqa: F401
from test_security_layers import OTHER, SHOP, site  # noqa: F401


def _ago(**time):
    return (datetime.now(timezone.utc) - timedelta(**time)).isoformat()


@pytest.fixture(autouse=True)
def fresh():
    watch._checks.clear()


def test_the_robot_finds_all_pages_and_all_locked_doors(site):
    assert asyncio.run(watch._pages())[0]


def test_the_robot_sees_a_page_that_is_down_and_tells_the_owner_once_a_day(site, monkeypatch, rung):
    monkeypatch.setattr(watch, "VISIT", (("/no-such-page", 200, ""),))
    for _ in range(2):
        asyncio.run(watch._check("Pages", watch._pages))
    assert [r[1] for r in rung] == ["Pages: ye sahi nahi khule: /no-such-page (404)"]
    assert not watch.all_good() and site.get("/health/ready").json()["checks"] is False
    monkeypatch.setattr(watch, "VISIT", ())
    asyncio.run(watch._check("Pages", watch._pages))
    assert watch.all_good()


def test_a_reminder_of_any_shop_runs_and_a_very_late_one_does_not_ring(site, rung):
    with db.business(SHOP):
        db.add_job("reminder", {"text": "Booking #1"}, _ago(minutes=30))
        db.add_job("reminder", {"text": "old"}, _ago(days=3))
    assert watch._stuck() [0] is False

    async def one_round():
        task = asyncio.create_task(worker.run_forever())
        await asyncio.sleep(0.5)
        task.cancel()

    asyncio.run(one_round())
    assert [r[1] for r in rung] == ["Booking #1"] and watch._stuck()[0]


def test_a_forgotten_reply_of_any_shop_is_sent(site, monkeypatch):
    answered, naps = [], []

    async def answer():
        answered.append(db.current_tenant())
        if db.current_tenant() == SHOP:
            raise RuntimeError  # the next shop still gets its turn

    async def nap(seconds):
        naps.append(seconds)
        if len(naps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(whatsapp, "answer_pending", answer)
    monkeypatch.setattr(db, "pending_replies", lambda: ["a message"])
    monkeypatch.setattr(whatsapp.asyncio, "sleep", nap)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(whatsapp.sweep_forever())
    assert answered == ["default", SHOP, OTHER]


def test_the_books_agree_until_something_is_missing(site):
    def call(number, seconds):
        with db.business(SHOP):
            db.upsert_call(f"WEB-{number}", id=f"WEB-{number}", status="ended", phone="Web call", duration_sec=seconds)

    call(1, 130)
    db.record_usage_event(SHOP, "call", "Web call ki", 5)
    db.record_usage_event(SHOP, "minutes", "Call 3 minute chali", 10)
    assert watch._books()[0]
    call(2, 20)  # nobody paid for this one
    with db._platform_connect() as conn:
        conn.execute("UPDATE usage_by_day SET credits = credits + 7 WHERE kind = 'call'")
    os.remove(db.tenant_db_path(OTHER))
    told = " ".join(db.books())
    assert "roz ka jod 1 jagah" in told and "1 dukaan ka data file" in told and "2 call (4 minute)" in told


def test_the_rescue_brings_a_day_back_and_keeps_what_was_there(site, tmp_path, monkeypatch):
    with db.business(SHOP):
        db.add_booking("2 kg jalebi", name="Ramesh")
    day = os.path.basename(db.backup_all())
    assert watch._practice()[0]
    with db.business(SHOP):
        db.add_booking("wrong one")
    os.remove(db.PLATFORM_DB_PATH)  # the accident
    monkeypatch.setenv("RESTORE_DAY", day)
    recover.if_asked()
    with db.business(SHOP):
        assert [b["item"] for b in db.get_bookings()] == ["2 kg jalebi"]
        db.add_booking("after the rescue")
    recover.if_asked()  # the next restart, the variable still set
    with db.business(SHOP):
        assert len(db.get_bookings()) == 2
    assert db.get_user_by_login("shop")
    aside = next(d for d in os.listdir(tmp_path / "backups") if d.startswith("before-"))
    assert os.path.exists(tmp_path / "backups" / aside / "tenants" / f"{SHOP}.db")


def test_a_damaged_or_incomplete_copy_is_noticed_and_changes_nothing(site, monkeypatch):
    copy = db.backup_all()
    os.remove(os.path.join(copy, f"{OTHER}.db"))
    with pytest.raises(RuntimeError, match="1 files are not in this copy"):
        watch._practice()
    monkeypatch.setenv("RESTORE_DAY", os.path.basename(copy))
    recover.if_asked()
    assert os.path.exists(db.tenant_db_path(OTHER))
    shutil.copy(__file__, os.path.join(copy, f"{OTHER}.db"))
    with pytest.raises(Exception):
        watch._practice()


def test_an_old_copy_or_a_full_disk_is_noticed(site, monkeypatch):
    assert not watch._copies()[0]
    copy = db.backup_all()
    assert watch._copies()[0]
    monkeypatch.setattr(watch, "MIN_FREE", 1 << 60)
    assert not watch._copies()[0]
    monkeypatch.undo()
    os.utime(copy, (0, 0))
    assert not watch._copies()[0]
