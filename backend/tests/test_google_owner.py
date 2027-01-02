"""google_owner_tenant: only an allowlisted, verified, correctly-scoped Google
ID token becomes an owner. (Token signature is verified upstream by Google.)"""
import time
from app.security import auth

CID = "client-123.apps.googleusercontent.com"
ALLOW = {"owner@shop.com"}


def _claims(**over):
    c = {"aud": CID, "iss": "https://accounts.google.com", "email": "owner@shop.com",
         "email_verified": "true", "exp": int(time.time()) + 600}
    c.update(over)
    return c


def test_valid_owner():
    assert auth.google_owner_tenant(_claims(), CID, ALLOW) == "default"


def test_email_case_insensitive():
    assert auth.google_owner_tenant(_claims(email="Owner@Shop.com"), CID, ALLOW) == "default"


def test_rejects_wrong_audience():
    assert auth.google_owner_tenant(_claims(aud="someone-else"), CID, ALLOW) is None


def test_rejects_unverified_email():
    assert auth.google_owner_tenant(_claims(email_verified="false"), CID, ALLOW) is None


def test_rejects_non_allowlisted():
    assert auth.google_owner_tenant(_claims(email="stranger@evil.com"), CID, ALLOW) is None


def test_rejects_expired():
    assert auth.google_owner_tenant(_claims(exp=int(time.time()) - 5), CID, ALLOW) is None


def test_rejects_wrong_issuer():
    assert auth.google_owner_tenant(_claims(iss="evil.com"), CID, ALLOW) is None


def test_rejects_when_unconfigured():
    assert auth.google_owner_tenant(_claims(), "", ALLOW) is None
    assert auth.google_owner_tenant(_claims(), CID, set()) is None
