"""Ways somebody tried to break in, get a neighbour's data, freeze the site or spend the owner's money. None may work."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest

from app.security import auth
from app.ai import brain
from app.core import db
from app.core import events
from app.security import logsafe
import main
from app.ai import tone_adapter
from app.speech import voice
from app.calls import webcall
from test_must_fix_regressions import _web_turn
from test_security_layers import OTHER, SHOP, STRANGER, site  # noqa: F401

NO_LOGIN = {  # everything else under /api must ask for a login; each of these checks something of its own
    "/api/plans", "/api/events", "/api/vapi/webhook", "/api/phone/answer", "/api/phone/outgoing", "/api/phone/over",
    "/api/whatsapp/webhook", "/api/whatsapp/web/incoming", "/api/whatsapp/web/history", "/api/web-call/ticket",
    "/api/assistant/auth", "/api/assistant/status", "/api/auth/login", "/api/auth/signup", "/api/auth/verify-otp",
    "/api/auth/resend-otp", "/api/auth/forgot", "/api/auth/reset", "/api/auth/logout", "/api/auth/session",
    "/api/auth/bootstrap", "/api/auth/bootstrap/status", "/api/auth/google", "/api/auth/google/config", "/api/customer/login",
}


def _as(tenant, **kw):
    return {"Authorization": f"Bearer {auth.issue_session(tenant, **kw)[0]}"}


def _addresses():
    """Every address under /api with something put in for its {parts}."""
    for path, methods in main.app.openapi()["paths"].items():
        if path.startswith("/api/"):
            for method in methods:
                yield method.upper(), path, re.sub(r"\{\w*id\w*\}", "1", re.sub(r"\{(tenant|phone|service|voice_id|model_id)\}", "x", path))


def _seconds(work):
    started = time.perf_counter()
    work()
    return time.perf_counter() - started


# --- whose data ---------------------------------------------------------

def test_every_address_asks_for_a_login(site):
    opened = {path for method, path, url in _addresses()
              if path not in NO_LOGIN and site.request(method, url, headers=STRANGER).status_code not in (401, 403)}
    assert not opened


def test_a_customer_login_reaches_nothing_of_the_shop(site):
    customer = _as(SHOP, role="customer", phone="919800012345")
    opened = {path for method, path, url in _addresses() if path not in NO_LOGIN and path != "/api/customer/me"
              and site.request(method, url, headers=customer).status_code not in (401, 403)}
    assert not opened


def test_no_page_shows_one_shop_the_data_of_another(site):
    """The same ids exist in both shops. What the neighbour and the main owner typed may appear nowhere."""
    for tenant in ("default", OTHER):
        mark = f"SECRETOF{tenant[-2:].upper()}"
        with db.business(tenant):
            db.save_agent(None, name=mark, prompt=mark, greeting=mark, facts=mark, language="Hindi")
            db.add_message("919800012345", "them", "text", mark)
            db.add_booking(mark, name=mark, phone="919800012345")
            db.upsert_call(f"call-{mark}", status="ended", phone="919800012345", name=mark, transcript=mark)
            db.set_setting("business_name", mark)
        db.record_usage_event(tenant, "account", mark)
    seen = {path for method, path, url in _addresses() if method == "GET" and path != "/api/events"
            and "SECRETOF" in site.get(url, headers=_as(SHOP)).text}
    assert not seen


def test_a_shop_whose_file_cannot_be_opened_never_gets_the_main_owners(site, monkeypatch):
    db.add_booking("Sirf malik ka order", name="Malik")
    shop = _as(SHOP)
    monkeypatch.setattr(db, "tenant_db_path", lambda tenant: (_ for _ in ()).throw(OSError("disk full")))
    r = site.get("/api/bookings", headers=shop)
    assert r.status_code == 503 and "malik" not in r.text


def test_the_way_of_writing_learned_in_one_shop_stays_there(site, monkeypatch):
    monkeypatch.setattr(tone_adapter, "is_globally_enabled", lambda: True)
    monkeypatch.setattr(tone_adapter, "_get_contact_style_row",
                        lambda phone, tenant: {"status": "approved", "tone_summary": f"learned in {db.current_tenant()}"})
    monkeypatch.setattr(tone_adapter, "_build_style_block", lambda row: row["tone_summary"])
    tone_adapter.invalidate_style_cache()
    for tenant in (OTHER, SHOP):
        with db.business(tenant):
            assert tone_adapter.style_prompt_block("919800012345") == f"learned in {tenant}"


# --- guessing -----------------------------------------------------------

def _all_at_once(times, work):
    with ThreadPoolExecutor(times) as pool:
        return [f.result() for f in [pool.submit(work, i) for i in range(times)]]


def test_codes_guessed_all_at_once_get_no_extra_tries(site, monkeypatch):
    db.store_email_otp("shop@example.com", "the real one", int(time.time()) + 600)
    checked = []
    monkeypatch.setattr(auth, "verify_passphrase", lambda *a: bool(checked.append(a) or time.sleep(0.05)))
    _all_at_once(25, lambda i: site.post("/api/auth/verify-otp", json={"email": "shop@example.com", "code": f"{i:06d}"}))
    assert len(checked) <= 5


def test_passwords_guessed_all_at_once_get_no_extra_tries(site, monkeypatch):
    checked = []
    monkeypatch.setattr(auth, "verify_passphrase", lambda *a: bool(checked.append(a) or time.sleep(0.05)))
    _all_at_once(25, lambda i: site.post("/api/auth/login", json={"identifier": "shop", "password": f"guess-{i}"}))
    assert len(checked) <= auth.LOGIN_MAX_ATTEMPTS


def test_the_right_password_on_the_last_try_still_opens(site):
    from test_security_layers import PASSWORD
    for _ in range(auth.LOGIN_MAX_ATTEMPTS - 1):
        assert site.post("/api/auth/login", json={"identifier": "shop", "password": "wrong-one-1"}).status_code == 401
    assert site.post("/api/auth/login", json={"identifier": "shop", "password": PASSWORD}).status_code == 200


@pytest.mark.parametrize("method, path, headers", [
    ("get", "/api/bookings", {"Authorization": b"Bearer \xe9"}),
    ("get", "/api/calls/1/recording?sig=%C3%A9&exp=9999999999", {}),
    ("post", "/api/whatsapp/web/incoming", {"X-Bridge-Token": b"\xe9"}),
    ("post", "/api/vapi/webhook", {"X-Vapi-Secret": b"\xe9"}),
    ("get", "/api/events?ticket=%C3%A9", {}),
    ("get", "/api/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=%C3%A9", {}),
])
def test_strange_letters_in_a_key_are_a_wrong_key_not_a_crash(site, monkeypatch, method, path, headers):
    monkeypatch.setenv("API_TOKEN", "a-real-token")
    monkeypatch.setenv("WA_BRIDGE_TOKEN", "a-real-token")
    monkeypatch.setattr(main.vapi, "WEBHOOK_SECRET", "a-real-secret")
    monkeypatch.setattr(main.whatsapp, "VERIFY_TOKEN", "a-real-token")
    monkeypatch.setitem(events._tickets, "a-real-ticket", (time.time() + 60, SHOP))
    assert getattr(site, method)(path, headers=headers).status_code in (401, 403)


# --- freezing the site --------------------------------------------------

@pytest.mark.parametrize("path, field", [("signup", "email"), ("login", "identifier"), ("forgot", "identifier"), ("verify-otp", "email")])
def test_a_very_long_email_does_not_freeze_the_site(site, path, field):
    body = {field: "a@" + "." * 30_000 + "@", "username": "stranger", "password": "gulab-jamun-77"}
    assert _seconds(lambda: site.post(f"/api/auth/{path}", json=body)) < 1


@pytest.mark.parametrize("text", ["GET /" + "a" * 60_000, "GET /" + "a." * 30_000, "token" * 12_000, "password " * 7_000])
def test_a_very_long_address_does_not_freeze_the_log(text):
    assert _seconds(lambda: logsafe.clean(text)) < 1


def test_an_answer_of_empty_lines_does_not_freeze_the_calls(monkeypatch, site):
    assert _seconds(lambda: _web_turn(monkeypatch, webcall.Session(), "Ek lambi khaali kavita sunao na", [{"content": "\n" * 200}])) < 2


@pytest.mark.parametrize("text", ["a ", " ", ".", "1", "1,", "\n", "न", "_", "("])
def test_long_answers_are_cleaned_quickly(text):
    long = text * (4000 // len(text))
    assert _seconds(lambda: voice.speakable(brain.sanitize_output(long))) < 1


def test_only_files_may_be_big(site):
    assert site.post("/api/auth/login", content=b"[" * 3_000_000, headers={**STRANGER, "Content-Type": "application/json"}).status_code == 413


# --- the owner's money and network --------------------------------------

@pytest.mark.parametrize("path, body", [
    ("/api/calls/outbound", {"number": "+919800012345"}),
    ("/api/evals/1/run", None),
    ("/api/whatsapp/styles/919800012345/preview", {"message": "kab milega"}),
    ("/api/whatsapp/styles/919800012345/refresh", None),
    ("/api/voice/preview", {"text": "namaste"}),
])
def test_a_shop_without_credits_cannot_use_the_owners_paid_services(site, monkeypatch, path, body):
    used = AsyncMock(side_effect=RuntimeError("a paid service was asked"))
    for module, name in ((brain, "_chat_once"), (voice, "synthesize"), (main.vapi, "create_call")):
        monkeypatch.setattr(module, name, used)
    with db.business(SHOP):
        db.add_eval_case("Bhaav", None, "script", "Kitne ka hai?", "", 4, "Bhaav bataye")
    db.change_credits(SHOP, {"limit": 0})
    assert site.post(path, json=body, headers=_as(SHOP)).status_code == 429
    used.assert_not_called()


def test_one_button_cannot_make_hours_of_speech(site, monkeypatch):
    monkeypatch.setattr(voice, "synthesize", AsyncMock(return_value=b"mp3"))
    assert site.post("/api/voice/preview", json={"text": "a" * 100_000}, headers=_as(SHOP)).status_code == 400
    voice.synthesize.assert_not_called()


@pytest.mark.parametrize("address", ["http://127.0.0.1:8100/logout", "https://169.254.169.254/latest", "https://evil.example/x",
                                     "https://fcm.googleapis.com.evil.example/x", "http://fcm.googleapis.com/x"])
def test_notifications_go_only_to_the_browsers_own_services(site, address):
    assert site.post("/api/push/subscribe", json={"endpoint": address}, headers=_as(SHOP)).status_code == 400
    with db.business(SHOP):
        assert not db.get_push_subscriptions()


def test_real_browsers_can_still_subscribe(site):
    for host in ("fcm.googleapis.com", "updates.push.services.mozilla.com", "wns2-par02p.notify.windows.com", "web.push.apple.com"):
        assert site.post("/api/push/subscribe", json={"endpoint": f"https://{host}/send/abc"}, headers=_as(SHOP)).status_code == 200
