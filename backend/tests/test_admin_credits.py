"""Credits, payments, a voice engine per shop, and the owner's signed way into the live admin panel."""

import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.security import admin_link
from app.shop import billing
from app.ai import brain
from app.core import db
from app.calls import live_call
import main
from app.speech import voice
from app.chat import whatsapp
from test_production_ready import BROWSER, HERE, TENANT, _as, site  # noqa: F401 (site is a fixture)

PUBLIC = {"Host": "shop.example.com", "X-Forwarded-For": "203.0.113.7"}


def _admin(site, method, path, **body):
    return site.request(method, f"/api/admin/{path}", json=body or None, headers={**_as("default"), **HERE})


def test_free_credits_go_first_then_bought_ones_and_a_new_month_starts_fresh(site):
    db.set_plans({"freeCredits": 10, "packs": []})
    db.change_credits(TENANT, {"add": 7})
    state = lambda: tuple(db.credits(TENANT)[k] for k in ("credits", "bought", "left"))
    assert state() == (0, 7, 17)
    db.record_usage_event(TENANT, "call", "Web call ki", 5)
    assert state() == (5, 7, 12)
    db.record_usage_event(TENANT, "minutes", "Call 3 minute chali", 8)  # 5 free ones left, 3 bought
    assert state() == (13, 4, 4)
    db.record_usage_event(TENANT, "feature", "Calls", 1)  # pages cost nothing, old rows of them neither
    assert state() == (13, 4, 4)
    db.record_usage_event(TENANT, "call", "Web call ki", 50)  # a long call may end below zero, never in debt
    assert state() == (63, 0, 0) and not db.has_credits(TENANT)
    with db._platform_connect() as conn:
        conn.execute("UPDATE usage_events SET ts = ?", ((datetime.now(timezone.utc) - timedelta(days=32)).isoformat(),))
    assert state() == (0, 0, 10)
    for seconds in (5, 60, 61, 200):  # the first minute was paid at the start
        main._charge_minutes(TENANT, seconds)
    assert state() == (20, 0, 0)
    db.record_usage_event("default", "call", "Web call ki", 10_000)
    assert db.has_credits("default") and db.credits("default")["limit"] is None


def test_a_shop_without_credits_cannot_spend_the_owners_money(site, monkeypatch):
    db.change_credits(TENANT, {"limit": 0})
    shop = _as(TENANT)
    for path, body in (("/api/web-call/ticket", {}), ("/api/voice/preview", {"text": "Namaste"})):
        r = site.post(path, headers=shop, json=body)
        assert (r.status_code, r.json()["detail"]) == (429, main.NO_CREDITS), path
    assert _admin(site, "PUT", f"users/{TENANT}/credits", limit=300).json()["left"] == 300
    async def speak(*a, **k):
        return b"mp3"
    monkeypatch.setattr(voice, "synthesize", speak)
    monkeypatch.setattr(main.webcall_gate.gate, "_ip_history_ticket", {})
    monkeypatch.setattr(main.webcall_gate, "DAILY_WEBCALL_MINUTES_BUDGET", 0.0)  # today's free minutes are gone
    ticket = lambda: site.post("/api/web-call/ticket", headers=shop).status_code
    assert ticket() == 200  # this shop has its own limit from the owner
    db.change_credits(TENANT, {"limit": None})
    assert ticket() == 402
    assert site.post("/api/voice/preview", headers=shop, json={"text": "a" * 301}).status_code == 200
    assert db.credits(TENANT)["credits"] == 2


@pytest.mark.anyio
async def test_whatsapp_answers_use_credits_and_stop_when_they_are_gone(site, monkeypatch):
    sent = []

    async def answer(*a, **k):
        return "Ji, dukaan 9 baje khulti hai."

    async def send(phone, text, *a, **k):
        sent.append(text)
        return {"ok": True}

    monkeypatch.setattr(brain, "reply", answer)
    monkeypatch.setattr(whatsapp, "send_text", send)
    with db.business(TENANT):
        db.add_to_allowlist("919999900086")
        db.change_credits(TENANT, {"limit": 1})
        await whatsapp.reply_to("919999900086", "Ravi", "Kab khulti hai?", False, "Hinglish")
        assert (len(sent), db.credits(TENANT)["credits"]) == (1, 1)
        await whatsapp.reply_to("919999900086", "Ravi", "Aur band?", False, "Hinglish")
        assert (len(sent), db.credits(TENANT)["credits"]) == (1, 1)


def test_owner_sets_limits_credits_prices_and_numbers(site):
    row = _admin(site, "PUT", f"users/{TENANT}/credits", limit=500, add=50).json()
    assert (row["limit"], row["customLimit"], row["bought"], row["left"]) == (500, True, 50, 550)
    row = _admin(site, "PUT", f"users/{TENANT}/credits", limit=None).json()
    assert (row["limit"], row["customLimit"], row["bought"]) == (200, False, 50)
    assert _admin(site, "PUT", f"users/{TENANT}/credits", limit=-1).status_code == 422
    assert _admin(site, "PUT", f"users/{TENANT}/credits").status_code == 422
    assert _admin(site, "PUT", "users/default/credits", limit=5).status_code == 422
    assert _admin(site, "PUT", "users/t_ffffffffffffffff/credits", add=5).status_code == 404
    plans = {"freeCredits": 40, "packs": [{"name": "Chhota", "inr": 99, "credits": 90}]}
    assert _admin(site, "PUT", "plans", **plans).json()["packs"] == plans["packs"]
    assert db.credits(TENANT)["limit"] == 40
    assert _admin(site, "PUT", "plans", freeCredits=40, packs=[{"name": "Muft", "inr": 0, "credits": 90}]).status_code == 422
    assert _admin(site, "PUT", f"phone-lines/{TENANT}", number="8022222222").status_code == 200  # had no number of its own
    assert _admin(site, "PUT", "phone-lines/t_ffffffffffffffff", number="8033333333").status_code == 404
    user = next(u for u in _admin(site, "GET", "overview?days=7").json()["users"] if u["id"] == TENANT)
    assert user["number"] == "918022222222"
    assert db.business_for_number("918022222222") == TENANT


def test_owner_picks_the_engine_of_one_shop_and_no_other(site, monkeypatch):
    monkeypatch.setattr(main, "is_provider_configured", lambda entry: entry["id"] != "cartesia")
    monkeypatch.setattr(main, "is_nvidia_enabled", lambda: True)
    for name in ("GROQ_API_KEY", "NVIDIA_KEY_LLM_1", "SARVAM_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(voice, "_sarvam_key", lambda: "test-key")
    choice = {"llm": "nvidia/nemotron-3.5-super-vl-120b-a12b", "tts": "edge", "stt": "groq"}
    before = brain.chat_providers()[0]["model"], brain.stt_backend(), voice._current_provider(), live_call.available()
    assert _admin(site, "PUT", f"users/{TENANT}/engine", **choice).json()["engine"] == choice
    now = lambda: (brain.chat_providers()[0]["model"], brain.stt_backend(), voice._current_provider(), live_call.available())
    with db.business(TENANT):
        assert now() == (*[choice[k] for k in ("llm", "stt", "tts")], False)
        assert voice.profile()["voiceId"] == "hi-IN-SwaraNeural"  # a voice that the new service has
    assert now() == before
    assert "providers" not in site.get("/api/voice/profile", headers=_as(TENANT)).json()
    for bad in ({"tts": "cartesia"}, {"llm": "edge"}, {"stt": "voicestudio-asr"}, {"tts": "magpie"}, {"llm": "nvidia/nemotron-3.5-lightning-30b-a3b"}, {"llm": "deepseek-ai/deepseek-v4.1-flash"}):
        assert _admin(site, "PUT", f"users/{TENANT}/engine", **bad).status_code in (400, 422), bad
    assert _admin(site, "PUT", f"users/{TENANT}/engine", llm="", tts="", stt="").json()["engine"] == dict.fromkeys(choice, "")
    engines = _admin(site, "GET", "engines").json()
    assert {e["id"]: e["ready"] for e in engines["tts"]}["cartesia"] is False
    shown = [e for part in engines.values() for e in part]
    assert {e["id"] for e in shown} == set(main.PROVIDER_REGISTRY)  # none left out: one that cannot be used says why
    assert all(e["why"] for e in shown if not e["ready"])
    assert "sarvam-105b-conversations" in [e["id"] for e in engines["llm"]]


@pytest.mark.anyio
async def test_shops_with_different_engines_see_their_own_voices(site, monkeypatch):
    async def voices(name):
        return [{"id": name}]
    monkeypatch.setattr(voice, "_library_cache", {})
    monkeypatch.setattr(voice, "_edge_library", lambda: voices("edge"))
    monkeypatch.setattr(voice, "_cartesia_library", lambda: voices("cartesia"))
    with db.business(TENANT):
        for name in ("edge", "cartesia", "edge"):
            db.set_engine(TENANT, {"llm": "", "tts": name, "stt": ""})
            assert [v["id"] for v in await voice.library() if v["id"] in ("edge", "cartesia")] == [name]


@pytest.fixture
def signed(site, monkeypatch, tmp_path):
    """The laptop's key on one side and only its public half on the other."""
    monkeypatch.setattr(admin_link, "KEY_FILE", str(tmp_path / ".admin_key"))
    monkeypatch.setattr(admin_link, "_seen", {})
    monkeypatch.setenv("ADMIN_PUBLIC_KEY", admin_link.public_key())

    def send(method, target, body=b"", **changed):
        head = {**PUBLIC, **admin_link.headers(method, target, body), "Content-Type": "application/json"}
        sent = {"method": method, "url": target, "content": body, "headers": head, **changed}
        sent["headers"] = {**head, **changed.get("headers", {})}
        return site.request(**sent)
    return send


def test_only_the_laptops_signature_opens_the_live_admin_panel(site, signed, monkeypatch):
    path, body = f"/api/admin/users/{TENANT}/credits", json.dumps({"add": 5}).encode()
    assert signed("GET", "/api/admin/overview?days=7").json()["days"] == 7
    assert signed("PUT", path, body).json()["bought"] == 5
    once = admin_link.headers("PUT", path, body)
    answers = [site.request("PUT", path, content=body, headers={**PUBLIC, **once, "Content-Type": "application/json"}).status_code
               for _ in range(2)]
    assert answers == [200, 401]  # a copied request does not work again
    for changed in ({"content": json.dumps({"add": 5000}).encode()}, {"url": path.replace(TENANT, "default")},
                    {"headers": {"X-Admin-Time": "1"}}, {"headers": {"X-Admin-Signature": "AAAA"}}, {"headers": {"X-Admin-Signature": ""}}):
        assert signed("PUT", path, body, **changed).status_code == 401, changed
    assert signed("GET", "/api/stats").status_code == 401  # the admin panel and nothing else
    assert site.get("/api/admin/overview", headers={**PUBLIC, **_as("default")}).status_code == 404  # the login is not enough
    late = admin_link.headers("GET", "/api/admin/overview")
    real = admin_link.time.time
    monkeypatch.setattr(admin_link.time, "time", lambda: real() + 61)
    assert site.get("/api/admin/overview", headers={**PUBLIC, **late}).status_code == 401
    monkeypatch.setattr(admin_link.time, "time", real)
    monkeypatch.setenv("ADMIN_PUBLIC_KEY", "")
    assert signed("GET", "/api/admin/overview").status_code == 401
    assert db.credits(TENANT)["bought"] == 10


def test_the_laptop_passes_the_live_panel_on_to_its_owner_only(site, signed, monkeypatch):
    asked, answer = [], (200, b'{"ok": 1}')
    monkeypatch.setattr(brain, "http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: asked.append(r) or httpx.Response(answer[0], content=answer[1]))))
    here = {**_as("default"), **HERE}
    monkeypatch.delenv("LIVE_ADMIN_URL", raising=False)  # the owner's laptop has one
    assert site.get("/api/admin/live/overview", headers=here).status_code == 503  # no address yet
    monkeypatch.setenv("LIVE_ADMIN_URL", "https://live.example.com/")
    assert site.get("/api/admin/live/overview?days=7", headers=here).json() == {"ok": 1}
    assert str(asked[0].url) == "https://live.example.com/api/admin/overview?days=7"
    assert "authorization" not in asked[0].headers and "cookie" not in asked[0].headers
    answer = (401, b"{}")
    assert site.get("/api/admin/live/overview", headers=here).status_code == 502  # 401 would sign the owner out
    assert site.get("/api/admin/live/overview", headers={**_as("default"), **PUBLIC}).status_code == 404
    assert len(asked) == 2


def test_only_our_cloudflare_worker_may_name_the_visitor(monkeypatch):
    from starlette.requests import HTTPConnection

    def ip(**head):
        headers = [(k.replace("_", "-").encode(), v.encode()) for k, v in {"x_forwarded_for": "203.0.113.7", **head}.items()]
        return main.webcall_gate.get_real_client_ip(HTTPConnection({"type": "http", "client": ("127.0.0.1", 1), "headers": headers}))

    assert ip(x_visitor_ip="198.51.100.1", x_edge_key="") == "203.0.113.7"  # no key set on this server
    monkeypatch.setenv("EDGE_KEY", "secret-text")
    assert ip(x_visitor_ip="198.51.100.1", x_edge_key="secret-text") == "198.51.100.1"
    assert ip(x_visitor_ip="198.51.100.1", x_edge_key="guess") == ip() == "203.0.113.7"


PACK = {"name": "Chhota", "inr": 99, "credits": 90}


@pytest.fixture
def razorpay(site, monkeypatch):
    """A pretend Razorpay with one order; `paid` is what it knows about the money."""
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_x")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "geheim")
    monkeypatch.setattr(billing, "_asked", {})
    db.set_plans({"freeCredits": 0, "packs": [PACK]})
    paid = []

    async def answer(method, path, **kw):
        if path == "/orders":
            return {"id": "order_1", "amount": kw["json"]["amount"]}
        if path.endswith("/capture"):
            paid[0]["status"] = "captured"
            return paid[0]
        assert path == "/orders/order_1/payments"
        return {"items": paid}

    monkeypatch.setattr(billing, "_razorpay", answer)
    return paid


def _confirm(site, who=TENANT, payment="pay_1", secret="geheim"):
    signature = hmac.new(secret.encode(), f"order_1|{payment}".encode(), hashlib.sha256).hexdigest()
    return site.post("/api/billing/confirm", headers=_as(who), json={
        "razorpay_order_id": "order_1", "razorpay_payment_id": payment, "razorpay_signature": signature})


def test_credits_come_once_and_only_after_the_money(site, razorpay):
    shop = _as(TENANT)
    pack = site.get("/api/plans").json()["packs"][0]
    assert pack == {"id": "99-90", **PACK}
    assert site.post("/api/billing/order", headers=shop, json={"pack": "1-9000"}).status_code == 409
    order = site.post("/api/billing/order", headers=shop, json={"pack": pack["id"]}).json()
    assert (order["orderId"], order["amount"], order["key"]) == ("order_1", 9900, "rzp_live_x")
    assert _confirm(site).status_code == 502  # signed, but Razorpay has no money for it
    razorpay.append({"id": "pay_1", "order_id": "order_1", "amount": 100, "currency": "INR", "status": "captured"})
    assert _confirm(site).status_code == 502 and db.credits(TENANT)["left"] == 0  # too little
    razorpay[0].update(amount=9900, status="authorized")
    assert _confirm(site, secret="falsch").status_code == 400
    assert _confirm(site, who="default").status_code == 400  # somebody else's order
    assert [_confirm(site).json()["left"] for _ in range(2)] == [90, 90]
    assert razorpay[0]["status"] == "captured"
    mine = site.get("/api/billing", headers=shop).json()
    assert [(h["inr"], h["credits"]) for h in mine["history"]] == [(99, 90)]
    db.create_user("owner@example.com", "owner", "x", "default", verified=1)
    overview = _admin(site, "GET", "overview").json()
    assert (overview["totals"]["users"], overview["totals"]["newUsers"], overview["daily"][-1]["signups"]) == (1, 1, 1)  # not the owner
    assert (overview["totals"]["paidInr"], overview["daily"][-1]["paidInr"], overview["funnel"][-1]["n"]) == (99, 99, 1)


def test_a_payment_whose_window_was_closed_still_gives_the_credits(site, razorpay):
    site.post("/api/billing/order", headers=_as(TENANT), json={"pack": "99-90"})
    razorpay.append({"id": "pay_1", "order_id": "order_1", "amount": 9900, "currency": "INR", "status": "captured"})
    assert site.get("/api/billing", headers=_as(TENANT)).json()["left"] == 90


def test_a_qr_payment_gives_credits_only_when_the_owner_found_the_money(site, monkeypatch):
    monkeypatch.delenv("RAZORPAY_KEY_ID", raising=False)
    shop, other = _as(TENANT), _as("t_ffffffffffffffff")
    claim = lambda utr, who=shop: site.post("/api/billing/upi", headers=who, json={"pack": "99-90", "utr": utr}).status_code
    plans = {"freeCredits": 0, "packs": [PACK]}
    _admin(site, "PUT", "plans", **plans)
    assert site.get("/api/plans").json()["packs"] == [] and claim("1" * 12) == 503  # nowhere to pay yet
    for wrong in ("dukaan", "a b@ybl", "x@ybl&am=1", "@ybl", "dukaan@ybl\n"):
        assert _admin(site, "PUT", "plans", **plans, upiId=wrong).status_code == 422, wrong
    saved = _admin(site, "PUT", "plans", **plans, upiId="dukaan-1@ybl", upiName="Ram & Sons").json()
    assert saved["upi"] and saved["upiQr"].startswith("data:image/svg+xml;base64,")
    assert "ybl" not in site.get("/api/plans").text  # only a shop that is buying sees where to pay
    pay = site.get("/api/billing/upi?pack=99-90", headers=shop).json()
    assert pay["link"] == "upi://pay?pa=dukaan-1@ybl&pn=Ram%20%26%20Sons&am=99.00&cu=INR&tn=VoiceGuru%20AI%20credits"
    assert site.get("/api/billing/upi?pack=1-9000", headers=shop).status_code == 409

    assert [claim(utr) for utr in ("12345", "1" * 13, "1" * 12)] == [422, 422, 200]
    assert (claim("1" * 12), claim("1" * 12, other)) == (409, 409)  # one payment counts once, for one shop
    assert (claim("2" * 12), claim("3" * 12), claim("4" * 12)) == (200, 200, 429)
    assert db.credits(TENANT)["left"] == 0 and len(site.get("/api/billing", headers=shop).json()["waiting"]) == 3
    judge = lambda utr, arrived: _admin(site, "PUT", f"payments/upi-{utr}", arrived=arrived).status_code
    assert site.put(f"/api/admin/payments/upi-{'1' * 12}", headers={**shop, **HERE}, json={"arrived": True}).status_code in (401, 403, 404)
    assert (judge("1" * 12, True), judge("1" * 12, True), judge("1" * 12, False)) == (200, 409, 409)
    assert (judge("2" * 12, False), claim("2" * 12)) == (200, 200)  # a mistyped number can be sent again
    db.add_order("order_9", TENANT, 99, 90)
    assert _admin(site, "PUT", "payments/order_9", arrived=True).status_code == 409  # Razorpay's word counts there
    mine, overview = site.get("/api/billing", headers=shop).json(), _admin(site, "GET", "overview").json()
    assert (mine["left"], len(mine["history"]), sorted(w["utr"][0] for w in mine["waiting"])) == (90, 1, ["2", "3"])
    assert (overview["totals"]["paidInr"], [c["utr"][0] for c in overview["claims"]]) == (99, ["3", "2"])

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_x")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "geheim")
    assert claim("5" * 12) == 503 and not site.get("/api/plans").json()["upi"]  # Razorpay has taken over


def test_test_keys_sell_nothing_on_the_public_site(site, monkeypatch):
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_x")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "geheim")
    monkeypatch.setenv("ENV", "development")
    assert billing.payments_on()
    monkeypatch.setenv("ENV", "production")
    plans = site.get("/api/plans").json()
    assert (plans["payments"], plans["packs"], plans["freeCredits"]) == (False, [], 200)
    assert site.post("/api/billing/order", headers=_as(TENANT), json={"pack": "299-300"}).status_code == 503


def test_public_pages_unknown_addresses_and_where_visitors_leave(site):
    if not os.path.isdir(os.path.join(main._WEBUI, "site")):
        pytest.skip("website not built")

    def visit(path, ip="203.0.113.7", **head):
        return site.get(path, headers={**PUBLIC, "X-Forwarded-For": ip, "User-Agent": BROWSER, **head})

    for path in ("/", "/pricing", "/how-it-works", "/privacy", "/terms", "/refunds", "/app?login=1", "/app/calls", "/me"):
        r = visit(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"], path
    for path in ("/kuch-bhi", "/404", "/admin", "/pricing/x", "/.env", "/site/../index.htm"):
        assert visit(path).status_code == 404, path
    assert visit("/", ip="203.0.113.8", Referer="https://www.google.com/").status_code == 200
    visit("/pricing", ip="203.0.113.8")
    visit("/", ip="203.0.113.9", Referer="https://voiceguruai.in/pricing")  # our own page is no source
    out = _admin(site, "GET", "overview?days=7").json()
    assert {e["page"]: e["n"] for e in out["exits"]} == {"Customer page": 1, "Pricing page": 1, "Website ka pehla page": 1}
    assert sorted((s["source"], s["n"]) for s in out["sources"]) == [("Seedha link", 1), ("google.com", 1)]
    headers = visit("/").headers
    assert headers["content-encoding"] == "gzip"
    assert headers["x-content-type-options"] == "nosniff" and "frame-ancestors" in headers["content-security-policy"]
