"""Customer Google login: token identity + account upsert/approve rules."""
import time
from app.core import db
from app.security import auth

CID = "client-123.apps.googleusercontent.com"


def _claims(**over):
    c = {"aud": CID, "iss": "https://accounts.google.com", "email_verified": "true",
         "exp": int(time.time()) + 600, "email": "Cust@Example.com", "name": "Cust"}
    c.update(over)
    return c


def test_identity_valid_lowercases_email():
    assert auth.google_customer_identity(_claims(), CID) == ("cust@example.com", "Cust")


def test_identity_rejects_wrong_aud():
    assert auth.google_customer_identity(_claims(aud="other"), CID) is None


def test_identity_rejects_unverified():
    assert auth.google_customer_identity(_claims(email_verified="false"), CID) is None


def test_identity_rejects_expired():
    assert auth.google_customer_identity(_claims(exp=int(time.time()) - 1), CID) is None


def test_identity_rejects_wrong_issuer():
    assert auth.google_customer_identity(_claims(iss="evil.com"), CID) is None


def test_identity_rejects_unconfigured():
    assert auth.google_customer_identity(_claims(), "") is None


def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db.init()


def test_login_creates_pending_needing_phone(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    a = db.customer_account_login("cust@example.com", "Cust")
    assert a["status"] == "pending" and a["phone"] is None


def test_login_sets_phone_while_pending(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    db.customer_account_login("cust@example.com", "Cust")
    a = db.customer_account_login("cust@example.com", "Cust", "9039521701")
    assert a["phone"] == db.normalize_phone("9039521701") and a["status"] == "pending"


def test_approve_requires_phone(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    a = db.customer_account_login("cust@example.com", "Cust")
    try:
        db.customer_account_set_status(a["id"], "approved")
        assert False, "approve without phone should raise"
    except ValueError:
        pass


def test_approve_then_phone_locked(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    db.customer_account_login("cust@example.com", "Cust", "9039521701")
    a = db.customer_account_login("cust@example.com", "Cust")  # re-login, no phone
    ok = db.customer_account_set_status(a["id"], "approved")
    assert ok["status"] == "approved" and ok["approved_at"]
    # A later login with a DIFFERENT phone must NOT overwrite an approved link.
    after = db.customer_account_login("cust@example.com", "Cust", "9900000000")
    assert after["phone"] == db.normalize_phone("9039521701")


def test_list_filters_by_status(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    db.customer_account_login("a@example.com", "A", "9039521701")
    db.customer_account_login("b@example.com", "B", "9039521702")
    db.customer_account_set_status(db.customer_accounts_list()[0]["id"], "approved")  # newest = b
    assert len(db.customer_accounts_list()) == 2
    assert len(db.customer_accounts_list("pending")) == 1
    assert len(db.customer_accounts_list("approved")) == 1
