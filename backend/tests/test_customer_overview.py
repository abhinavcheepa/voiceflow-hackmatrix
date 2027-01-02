"""customer_overview aggregates a customer's chats, bills and bookings by phone."""
from app.core import db


def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db.init()


def test_customer_overview_aggregates(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    ph = "919812345678"
    db.touch_contact(ph, name="Ramesh")
    db.add_message(ph, "them", "text", "kal order ready?")
    b = db.create_bill(customer_name="Ramesh", customer_phone=ph)
    db.add_bill_item(b["id"], "Aata 10kg", 2, 300)
    db.finalize_bill(b["id"])
    draft = db.create_bill(customer_name="Ramesh", customer_phone=ph)  # draft -> excluded
    db.add_bill_item(draft["id"], "X", 1, 999)
    db.add_booking("10kg aata", phone=ph, when_text="kal")

    o = db.customer_overview(ph)
    assert o["known"] and o["name"] == "Ramesh"
    assert o["messageCount"] == 1
    assert o["lastMessage"]["text"] == "kal order ready?"
    assert o["billCount"] == 1                 # draft not counted
    assert o["totalBought"] == 600.0           # draft's 999 excluded
    assert [bk["item"] for bk in o["openBookings"]] == ["10kg aata"]


def test_customer_overview_unknown_phone(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    o = db.customer_overview("910000000000")
    assert o["known"] is False
    assert o["name"] == "Unknown"
    assert o["totalBought"] == 0
    assert o["openBookings"] == []
