"""One test per must-fix finding of the 2026-12 audit."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.ai import tools
from app.speech import voice
from app.calls import webcall
from app.chat import whatsapp

PASS = "correct-horse-battery-staple"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "must_fix.db"))
    db.init()


def test_phone_booking_is_saved():
    msg = {"call": {"customer": {"number": "+919000000077"}},
           "toolCallList": [{"id": "t1", "function": {
               "name": "book_appointment", "arguments": '{"name": "Asha", "slot": "kal 5 baje"}'}}]}
    [out] = main._run_tools(msg)
    assert out["toolCallId"] == "t1" and "saved" in out["result"]
    [row] = db.get_bookings()
    assert (row["name"], row["when"], row["phone"]) == ("Asha", "kal 5 baje", "919000000077")


def _stream_client(*turns):
    """Fake provider: each turn is a list of streamed deltas."""
    responses = []
    for deltas in turns:
        async def lines(deltas=deltas):
            for d in deltas:
                yield "data: " + json.dumps({"choices": [{"delta": d}]})
            yield "data: [DONE]"
        r = MagicMock(status_code=200)
        r.aiter_lines = lines
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=r)
        cm.__aexit__ = AsyncMock(return_value=False)
        responses.append(cm)
    client = MagicMock()
    client.stream.side_effect = responses
    return client


def _call(name, *fragments):
    return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": name, "arguments": fragments[0]}}]},
            *({"tool_calls": [{"index": 0, "function": {"arguments": f}}]} for f in fragments[1:])]


def _web_turn(monkeypatch, session, heard, *turns):
    client = _stream_client(*turns)
    monkeypatch.setattr(brain, "http", lambda: client)
    monkeypatch.setattr(brain, "chat_providers", lambda: [{"base": "http://x", "key": "k", "model": "m"}])
    monkeypatch.setattr(voice, "synthesize", AsyncMock(return_value=b""))
    ws = AsyncMock()
    asyncio.run(webcall.respond(ws, session, heard))
    return [c.args[0] for c in ws.send_json.await_args_list], client


def test_web_caller_can_book(monkeypatch):
    sent, client = _web_turn(
        monkeypatch, webcall.Session(), "Study table kal ke liye book kar do",
        _call("book_appointment", '{"item": "study', ' table", "when": "kal"}'),
        [{"content": "Ho gaya, note kar liya."}])
    [row] = db.get_bookings()
    assert (row["item"], row["when"]) == ("study table", "kal")
    assert sent[-1]["type"] == "agent" and "note kar liya" in sent[-1]["text"]
    offered = {t["function"]["name"] for t in client.stream.call_args_list[0].kwargs["json"]["tools"]}
    assert "book_appointment" in offered and not offered & tools.OWNER_ONLY


def test_repeated_tool_call_books_once(monkeypatch):
    book = _call("book_appointment", '{"item": "chair"}')
    _web_turn(monkeypatch, webcall.Session(), "Chair book kar do please", book, book,
              [{"content": "Chair note kar li hai."}])
    assert len(db.get_bookings()) == 1


def test_same_booking_said_twice_is_saved_once():
    first = db.add_booking("Haircut", phone="9190000 00001", when_text="kal 5 baje")
    assert db.add_booking("haircut", phone="919000000001", when_text="kal 5 baje")["id"] == first["id"]
    db.add_booking("haircut", phone="919000000001", when_text="kal 6 baje")
    db.add_booking("haircut", phone="919000000002", when_text="kal 5 baje")
    db.add_booking("haircut", when_text="kal 5 baje")
    db.add_booking("haircut", when_text="kal 5 baje")  # no number: may be two people
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 5
        conn.execute("UPDATE bookings SET created_at = '2026-01-01T00:00:00+00:00'")
    assert db.add_booking("haircut", phone="919000000001", when_text="kal 5 baje")["id"] != first["id"]


@pytest.mark.parametrize("state, result", [
    ({"status": "offline"}, "ok"),  # bridge is up, this account never linked a WhatsApp
    ({"status": "offline", "error": "connection refused"}, "fail"),
])
def test_unlinked_whatsapp_is_not_a_dead_bridge(monkeypatch, state, result):
    from app.chat import whatsapp_web
    monkeypatch.setattr(whatsapp, "PROVIDER", "web")
    monkeypatch.setattr(whatsapp_web, "status", AsyncMock(return_value=state))
    assert asyncio.run(main.run_startup_self_check())["whatsapp"]["status"] == result


def test_silent_model_still_gets_a_spoken_line(monkeypatch):
    sent, _ = _web_turn(monkeypatch, webcall.Session(), "Chair book kar do please",
                        _call("book_appointment", '{"item": "chair"}'), [{"content": ""}])
    assert sent[-1]["type"] == "agent" and sent[-1]["text"]


def test_web_caller_is_transferred(monkeypatch):
    billing = db.save_agent(None, name="Billing", prompt="Bills.", greeting="Billing desk here.", language="Hindi")
    session = webcall.Session()
    sent, _ = _web_turn(monkeypatch, session, "Billing team se baat karni hai",
                        _call("transfer_to_agent", '{"agent_name": "Billing"}'),
                        [{"content": "Main aapko Billing se jod rahi hoon."}])
    assert session.agent["id"] == billing["id"]
    assert {"type": "handoff", "agent": "Billing"} in sent


def test_identity_answer_is_remembered_once(monkeypatch):
    monkeypatch.setattr(voice, "synthesize", AsyncMock(return_value=b""))
    session = webcall.Session()
    asyncio.run(webcall.respond(AsyncMock(), session, "Who are you?"))
    assert [m["role"] for m in session.history] == ["user", "assistant"]


@pytest.mark.parametrize("name,args", [
    ("create_bill", {"customer_name": "X"}),
    ("add_bill_item", {"item_name": "Cement", "quantity": 1, "rate": 1}),
    ("finalize_bill", {}),
    ("add_stock_entry", {"item_name": "Cement", "quantity": 50, "entry_type": "in"}),
])
def test_customer_cannot_change_bills_or_stock(name, args):
    assert "not available" in tools.run(name, args, {"channel": "call"})
    assert name not in {t["function"]["name"] for t in tools.schemas({"channel": "call"})}
    assert name in {t["function"]["name"] for t in tools.schemas({"owner": True})}
    assert db.get_bills() == [] and db.get_stock_items() == []


def test_negative_bill_quantity_is_refused():
    ctx = {"owner": True, "channel": "assistant"}
    tools.run("create_bill", {"customer_name": "Ravi"}, ctx)
    assert "greater than 0" in tools.run("add_bill_item", {"item_name": "Cement", "quantity": -5, "rate": 1000}, ctx)
    assert db.get_bills()[0]["total"] == 0


def test_bill_number_survives_a_deleted_bill():
    first, second = db.create_bill("A"), db.create_bill("B")
    db.delete_bill(first["id"])
    third = db.create_bill("C")
    assert (second["billNumber"], third["billNumber"]) == ("BILL-0002", "BILL-0003")


def test_campaign_target_is_claimed_once():
    cid = db.create_campaign("c", None, [{"name": None, "phone": f"+9190000000{i:02d}"} for i in range(20)])
    with ThreadPoolExecutor(8) as pool:
        got = [t["id"] for t in pool.map(lambda _: db.claim_next_target(cid), range(30)) if t]
    assert len(got) == len(set(got)) == 20
    db.fail_interrupted_targets()
    assert {t["status"] for t in db.get_campaign_targets(cid)} == {"failed"}


def test_rate_limited_reply_is_sent_by_the_sweep(monkeypatch):
    phone = "919000000088"
    db.set_allowlist([phone])
    db.set_auto_reply_for(phone, True)
    db.set_setting("auto_reply_enabled", "on")
    monkeypatch.setenv("TYPING_DELAY_MAX", "0")
    send = AsyncMock(return_value={})
    monkeypatch.setattr(whatsapp, "send_text", send)
    monkeypatch.setattr(brain, "reply", AsyncMock(return_value="Ji haan."))
    limiter = whatsapp.WhatsAppRateLimiter()
    monkeypatch.setattr(whatsapp, "rate_limiter", limiter)
    mid = db.add_message(phone, "them", "text", "Dusra sawal", needs_reply=True)

    monkeypatch.setattr(limiter, "check", lambda _: "cooldown")
    asyncio.run(whatsapp.answer_pending())
    assert send.await_count == 0 and [r["id"] for r in db.pending_replies()] == [mid]

    monkeypatch.setattr(limiter, "check", lambda _: None)
    asyncio.run(whatsapp.answer_pending())
    asyncio.run(whatsapp.answer_pending())
    assert send.await_count == 1 and db.pending_replies() == []


def test_owner_passphrase_closes_dev_mode():
    owner, stranger = TestClient(main.app), TestClient(main.app)
    assert stranger.get("/api/bills").status_code == 200  # development, no owner yet
    assert owner.post("/api/auth/bootstrap", json={"username": "owner", "passphrase": PASS}).status_code == 201
    assert stranger.post("/api/auth/bootstrap", json={"passphrase": PASS, "tenant_id": "evil"}).status_code == 401
    assert not db.has_owner_credential("evil")
    for path in ("/api/bills", "/api/analytics", "/api/events"):
        assert stranger.get(path).status_code == 401, path
    assert owner.get("/api/bills").status_code == 200
    assert auth._no_login_needed() is False
