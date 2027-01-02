"""The owner's list of company keys: what is left of each, and a new key put in while shops go on working."""

import base64
import json
import os
import re

import httpx
import pytest
from cryptography.fernet import Fernet

from app.security import api_keys
from app.security import auth
from app.ai import brain
from app.core import db
from app.core import mailer
import main
from app.calls import phone_call
from app.security import secrets_store
from app.speech import voice
from test_admin_credits import PUBLIC, _admin, signed  # noqa: F401 (signed is a fixture)
from test_production_ready import HERE, TENANT, _as, site  # noqa: F401 (site is a fixture)

OLD = {"GROQ_API_KEY": "gsk-old-1111", "SARVAM_API_KEY": "srv-old-1111", "NVIDIA_KEY_LLM_1": "nv-old-1111",
       "PLIVO_AUTH_ID": "MA-old-1111", "PLIVO_AUTH_TOKEN": "pl-old-1111", "BREVO_API_KEY": "br-old-1111"}
NUMBER = "918064342116"


class Companies:
    """Pretend companies. `left` is what is left on a key: None is a key they do not know, "down" is no answer."""

    def __init__(self):
        self.left = {k: 40 for k in OLD.values()}
        self.voices, self.numbers, self.senders = {"svc-1"}, {NUMBER}, None
        self.asked = []

    def __call__(self, r: httpx.Request) -> httpx.Response:
        auth = r.headers.get("authorization", "")
        key = r.headers.get("api-subscription-key") or r.headers.get("api-key") or auth.removeprefix("Bearer ")
        if auth.startswith("Basic "):
            key = base64.b64decode(auth[6:]).decode().split(":")[1]
        self.asked.append((r.url.host, r.url.path, key))
        left = self.left.get(key)
        if left == "down":
            raise httpx.ConnectError("no answer")
        if left is None:
            return httpx.Response(401 if "groq" in r.url.host or "plivo" in r.url.host or "brevo" in r.url.host else 403, json={})
        return getattr(self, r.url.host.split(".")[1])(r, left)

    def groq(self, r, left):
        if r.method == "GET":
            return httpx.Response(200, json={"data": []})
        wait = f"{(100 - left) * 864 // 3600}h{(100 - left) * 864 % 3600 // 60}m{(100 - left) * 864 % 60}s"
        head = {"x-ratelimit-limit-requests": "100", "x-ratelimit-remaining-requests": str(left), "x-ratelimit-reset-requests": wait}
        return httpx.Response(200 if left else 429, headers=head | ({} if left else {"retry-after": "864"}),
                              json={"choices": [{"message": {"role": "assistant", "content": "ji"}}]})

    def sarvam(self, r, left):
        if r.url.path == "/voices":
            return httpx.Response(200, json={"status": "ok", "data": {"voices": [{"id": v} for v in self.voices], "total": len(self.voices)}})
        return httpx.Response(200 if left else 402, json={})

    def api(self, r, left):  # integrate.api.nvidia.com
        return httpx.Response(200 if left else 429, json={})

    def plivo(self, r, left):
        if r.url.path.endswith("/Number/"):
            return httpx.Response(200, json={"objects": [{"number": n, "monthly_rental_rate": "2.50000"} for n in self.numbers]})
        return httpx.Response(200, json={"cash_credits": f"{left}.432295"})

    def brevo(self, r, left):
        if r.method == "POST":
            return httpx.Response(400, json={"code": "missing_parameter"})
        if self.senders is None:
            return httpx.Response(403, json={"code": "permission_denied"})
        if r.url.path == "/v3/senders":
            return httpx.Response(200, json={"senders": [{"email": s, "active": True} for s in self.senders]})
        return httpx.Response(200, json={"plan": [{"type": "free", "creditsType": "sendLimit", "credits": left}]})


@pytest.fixture
def companies(site, monkeypatch):
    world = Companies()
    monkeypatch.setattr(brain, "http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(world)))
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())
    for name, value in OLD.items():
        monkeypatch.setenv(name, value)
    for name in ("CHAT_API_KEY", "NVIDIA_KEY_LLM_2", "CHAT_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "shop@example.com")
    for name, value in {"GROQ_KEY": OLD["GROQ_API_KEY"], "CHAT_API_KEY": OLD["GROQ_API_KEY"], "CHAT_BASE_URL": brain.GROQ_URL,
                        "CHAT_MODEL": "openai/gpt-oss-20b", "CHAT_FALLBACK_MODEL": "openai/gpt-oss-120b",
                        "ALLOW_EXTERNAL_LLM": True, "budget": {}, "_spent_until": {}}.items():
        monkeypatch.setattr(brain, name, value)
    monkeypatch.setattr(api_keys, "_checked", {})
    monkeypatch.setattr(main, "_KEY_WRITE_TIMESTAMPS", {})
    secrets_store.clear_cache()
    yield world
    secrets_store.clear_cache()


def _rows(site, extra=""):
    r = _admin(site, "GET", f"keys{extra}")
    assert r.status_code == 200, r.text
    assert not [k for k in OLD.values() if k in r.text]
    return {row["id"]: row for row in r.json()["services"]}


def test_the_owner_sees_what_is_left_of_every_key(site, companies):
    companies.left[OLD["GROQ_API_KEY"]] = 59
    companies.left[OLD["SARVAM_API_KEY"]] = 0
    companies.left[OLD["NVIDIA_KEY_LLM_1"]] = None
    companies.left[OLD["BREVO_API_KEY"]] = "down"
    rows = _rows(site)
    assert {i: (r["last4"], r["state"]) for i, r in rows.items()} == {
        "sarvam": ("1111", "limit"), "groq": ("1111", "ok"), "nvidia1": ("1111", "wrong"), "nvidia2": (None, None),
        "plivo": ("1111", "ok"), "brevo": ("1111", "silent")}
    small, big = rows["groq"]["limits"]
    assert (small["what"], small["left"], small["total"]) == ("openai/gpt-oss-20b", 59, 100)
    assert big["what"] == "openai/gpt-oss-120b" and 35000 < small["fullIn"] <= 41 * 864
    assert rows["plivo"]["limits"] == [{"what": "dollars", "left": 40.43, "rent": 2.5}]
    companies.left[OLD["BREVO_API_KEY"]] = 271
    assert _rows(site, "?fresh=1")["brevo"]["limits"] == []  # this key may send, but not read its own account
    companies.senders = {"shop@example.com"}
    assert _rows(site, "?fresh=1")["brevo"]["limits"] == [{"what": "emails", "left": 271}]


def test_looking_again_costs_nothing_and_real_answers_tell_the_limit(site, companies):
    _rows(site)
    asked = len(companies.asked)
    _rows(site)
    assert len(companies.asked) == asked  # remembered for some minutes
    companies.asked.clear()
    api_keys._checked.clear()
    companies.left[OLD["GROQ_API_KEY"]] = 12
    assert [m["left"] for m in _rows(site)["groq"]["limits"]] == [40, 40]
    assert not [a for a in companies.asked if "groq" in a[0] and "chat" in a[1]]  # a question would use up one of the 100
    assert [m["left"] for m in _rows(site, "?fresh=1")["groq"]["limits"]] == [12, 12]


def test_the_free_limit_fills_up_again_while_nobody_asks(site, companies, monkeypatch):
    _rows(site)
    now = api_keys.time.time()
    monkeypatch.setattr(api_keys.time, "time", lambda: now + 30 * 864)
    assert _rows(site)["groq"]["limits"][0]["left"] == 70
    monkeypatch.setattr(api_keys.time, "time", lambda: now + 200 * 864)
    assert _rows(site)["groq"]["limits"][0]["left"] == 100


def test_a_new_key_is_used_at_once_by_every_shop_and_after_a_restart(site, companies):
    with db.business(TENANT):
        assert brain.chat_providers()[0]["key"] == OLD["GROQ_API_KEY"]
    new = {"groq": "gsk-new-2222", "sarvam": "srv-new-2222", "nvidia1": "nv-new-2222", "brevo": "br-new-2222"}
    companies.left |= {k: 90 for k in new.values()} | {"pl-new-2222": 25}
    for service, key in new.items():
        r = _admin(site, "PUT", f"keys/{service}", key=f"  {key}\n")
        assert r.status_code == 200 and r.json()["saved"] is True, (service, r.text)
        assert key not in r.text and r.json()["service"]["last4"] == "2222"
    assert _admin(site, "PUT", "keys/plivo", key="pl-new-2222", id="MA-new-2222").json()["saved"] is True

    def in_use():
        for shop in ("default", TENANT):
            with db.business(shop):
                nvidia = [p["key"] for p in brain.chat_providers() if p.get("is_nvidia")]
                assert brain.chat_providers()[0]["key"] == new["groq"], shop
                assert brain._stt_headers()["Authorization"].endswith(new["groq"])
                assert voice._sarvam_key() == new["sarvam"] and nvidia in ([], [new["nvidia1"]])
        assert phone_call.os.environ["PLIVO_AUTH_ID"] == "MA-new-2222"
        assert phone_call.os.environ["PLIVO_AUTH_TOKEN"] == "pl-new-2222"
        assert mailer.os.getenv("BREVO_API_KEY") == new["brevo"]

    in_use()
    secrets_store.clear_cache()  # a restart: the server starts with its old settings again
    assert phone_call.os.environ["PLIVO_AUTH_TOKEN"] == OLD["PLIVO_AUTH_TOKEN"]
    secrets_store.load()
    in_use()
    with db._platform_connect() as conn:
        saved = b"".join(bytes(r[0]) for r in conn.execute("SELECT value_enc FROM secrets"))
    assert b"2222" not in saved


def test_a_key_that_does_not_work_changes_nothing(site, companies):
    companies.left |= {"gsk-used-3333": 0, "gsk-down-3333": "down"}
    for key, code in (("gsk-wrong-3333", 422), ("gsk-used-3333", 409), ("gsk-down-3333", 502), ("short", 422), ("two words here", 422), ("", 422)):
        r = _admin(site, "PUT", "keys/groq", key=key)
        assert r.status_code == code and "3333" not in r.text, (key, r.text)
        assert brain.chat_providers()[0]["key"] == OLD["GROQ_API_KEY"]
    assert _admin(site, "PUT", "keys/plivo", key="pl-new-2222").status_code == 422  # its ID is missing
    assert _admin(site, "PUT", "keys/nobody", key="gsk-new-2222").status_code == 404
    assert secrets_store.status("GROQ_API_KEY")["source"] == "env"


def test_a_used_up_model_is_asked_first_again_with_the_new_key(site, companies):
    companies.left |= {OLD["GROQ_API_KEY"]: 0, "gsk-new-2222": 90}
    _rows(site, "?fresh=1")
    for model in ("openai/gpt-oss-20b", "openai/gpt-oss-120b"):
        brain._spent(model, httpx.Response(429, headers={"retry-after": "864"}, request=httpx.Request(
            "POST", "https://api.groq.com", headers={"Authorization": f"Bearer {OLD['GROQ_API_KEY']}"})))
    later = lambda: [p["model"] for p in brain.chat_providers() if brain._used_up(p)]
    assert later() == ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]
    assert _admin(site, "PUT", "keys/groq", key="gsk-new-2222").status_code == 200
    assert later() == [] and brain.chat_providers()[0]["model"] == "openai/gpt-oss-20b"
    for _ in range(5):
        voice.circuit_breaker.record_failure()
    companies.left["srv-new-2222"] = 1
    assert _admin(site, "PUT", "keys/sarvam", key="srv-new-2222").status_code == 200
    assert voice.circuit_breaker.can_attempt()


def test_an_account_without_the_shops_voices_or_numbers_asks_first(site, companies):
    companies.left |= {"srv-new-2222": 90, "pl-new-2222": 25, "br-new-2222": 5}
    with db.business(TENANT):
        db.set_setting(voice.SARVAM_CLONE_KEY, json.dumps({"id": "clone:svc-1", "name": "Asha", "gender": "female"}))
    db.assign_phone_number(TENANT, NUMBER)
    companies.voices, companies.numbers, companies.senders = {"svc-9"}, set(), {"other@example.com"}
    for service, body in (("sarvam", {"key": "srv-new-2222"}), ("plivo", {"key": "pl-new-2222", "id": "MA-new-2222"}), ("brevo", {"key": "br-new-2222"})):
        r = _admin(site, "PUT", f"keys/{service}", **body).json()
        assert r["saved"] is False and r["confirm"], service
        assert _rows(site)[service]["last4"] == "1111"
        assert _admin(site, "PUT", f"keys/{service}", **body, anyway=True).json()["saved"] is True, service
        assert _rows(site)[service]["last4"] == "2222"


def test_nobody_else_can_see_or_change_the_keys(site, companies, signed):
    companies.left["gsk-new-2222"] = 90
    for headers in ({}, _as(TENANT), {**_as("default"), **PUBLIC}, {**_as(TENANT), **PUBLIC}):
        assert site.get("/api/admin/keys", headers=headers).status_code in (401, 403, 404)
        assert site.put("/api/admin/keys/groq", headers=headers, json={"key": "gsk-new-2222"}).status_code in (401, 403, 404)
    assert not companies.asked and brain.chat_providers()[0]["key"] == OLD["GROQ_API_KEY"]
    body = json.dumps({"key": "gsk-new-2222"}).encode()  # from the owner's laptop, to the live site
    assert signed("GET", "/api/admin/keys").json()["services"][1]["last4"] == "1111"
    assert signed("PUT", "/api/admin/keys/groq", body).json()["service"]["last4"] == "2222"


def test_no_shop_finds_a_key_at_any_address_or_changes_one(site, companies, monkeypatch):
    """Every address of the server, asked by a signed-in shop that sends a key of its own along."""
    async def silent(*_, **__):
        raise RuntimeError("no voice here")
    monkeypatch.setattr(voice, "synthesize", silent)
    monkeypatch.setattr(auth, "API_TOKEN", "server-token-0123456789")
    fill = {"service": "groq", "tenant": "default", "model_id": "sarvam"}
    keys = {k: os.environ[k] for k in OLD}
    hidden = [*OLD.values(), "server-token-0123456789", os.environ["SECRETS_KEY"]]
    body = {"key": "gsk-thief-9999", "value": "gsk-thief-9999", "id": "x", "anyway": True, "tenant_id": "default"}
    every = {(m, r.path) for r in main.app.routes for m in getattr(r, "methods", None) or ()}
    # The added parts (bills, billing, cloned voices) are not in that list.
    every |= {(m.upper(), path) for path, ways in main.app.openapi()["paths"].items() for m in ways}
    assert {("GET", "/api/bill-files"), ("GET", "/api/admin/keys"), ("PUT", "/api/models/{model_id}/key")} <= every
    for method, path in sorted(every):
        if method in ("HEAD", "OPTIONS") or path == "/api/events":
            continue  # /api/events never ends; it carries news of calls and chats
        url = re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: fill.get(m[1], "1"), path)
        r = site.request(method, url, headers={**PUBLIC, **_as(TENANT)}, json=None if method == "GET" else body, follow_redirects=False)
        assert not [h for h in hidden if h in r.text + str(r.headers)], (method, url)
        assert {k: os.environ[k] for k in OLD} == keys and not db.secrets_all(), (method, url)
        assert not re.search(r"/keys?(/|$)|^/api/admin", url) or url == "/api/push/vapid-key" or r.status_code in (403, 404), (method, url, r.status_code)


def test_even_the_main_owner_changes_a_key_only_at_the_laptop(site, companies, monkeypatch):
    """A stolen password alone must not be enough, and this older address asks no company first."""
    monkeypatch.setattr(auth, "API_TOKEN", "server-token-0123456789")
    for method in ("PUT", "DELETE"):
        r = site.request(method, "/api/models/sarvam/key", headers={**PUBLIC, **_as("default")}, json={"value": "srv-new-2222"})
        assert r.status_code == 404 and not db.secrets_all()
    assert site.put("/api/models/sarvam/key", headers={**HERE, **_as("default")}, json={"value": "srv-new-2222"}).status_code == 200
