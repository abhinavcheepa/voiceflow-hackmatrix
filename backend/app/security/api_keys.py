"""What is left on each company's key, and putting a new key in while shops go on working.

Only for the owner's admin panel. A new key is first tried at its company: if it does not work,
nothing changes. No key ever leaves this file in an answer, only its last four characters.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time

import httpx

from app.ai import brain
from app.core import db
from app.security import secrets_store
from app.speech import voice

WAIT = 15  # seconds for one company; the owner's laptop waits 25 for the live site
REMEMBER = 600  # the page asks every 30 s, the companies are asked this often

_checked: dict[str, tuple[tuple, float, dict]] = {}  # service -> the keys it was for, when, what came out


async def _ask(method: str, url: str, **kw) -> httpx.Response | None:
    """None: the company did not answer, which says nothing about the key."""
    try:
        return await asyncio.wait_for(brain.http().request(method, url, **kw), WAIT)
    except (httpx.HTTPError, asyncio.TimeoutError):
        return None


def _state(r: httpx.Response | None) -> str:
    if r is None or r.status_code >= 500:
        return "silent"
    return {401: "wrong", 403: "wrong", 402: "limit", 429: "limit"}.get(r.status_code, "ok")


def _chat(model: str) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": "1"}], "max_tokens": 1}


def _groq_models() -> list[str]:
    first = [brain.CHAT_MODEL] if brain.CHAT_BASE_URL == brain.GROQ_URL else []
    return list(dict.fromkeys([*first, brain.CHAT_FALLBACK_MODEL]))


def _groq_limits(key: str) -> list[dict]:
    """From the last answers. What is used comes back bit by bit, one answer every 14 minutes on the free plan."""
    limits = []
    for (whose, model), b in brain.budget.items():
        if whose == key:
            still = max(0.0, 1 - (time.time() - b["at"]) / b["full_in"]) if b["full_in"] else 0
            used = (b["total"] - b["left"]) * still
            limits.append({"what": model, "left": int(b["total"] - used + 1e-6), "total": b["total"], "fullIn": round(b["full_in"] * still)})
    return limits


async def _groq(key: str, fresh: bool) -> tuple[str, list[dict]]:
    models = _groq_models()
    head = {"Authorization": f"Bearer {key}"}
    if fresh or any((key, m) not in brain.budget for m in models):
        answers = await asyncio.gather(*(_ask("POST", f"{brain.GROQ_URL}/chat/completions", headers=head, json=_chat(m)) for m in models))
        for model, r in zip(models, answers):
            if r is not None:
                brain._note_budget(model, r)
    else:  # real answers told the limit already, and asking uses up one of the day's 100
        answers = [await _ask("GET", f"{brain.GROQ_URL}/models", headers=head)]
    states = [_state(r) for r in answers]
    # With one model used up the other one still answers.
    return next((s for s in ("wrong", "ok", "limit") if s in states), "silent"), []


async def _nvidia(key: str, fresh: bool) -> tuple[str, list[dict]]:
    base = (os.getenv("NVIDIA_BASE_URL") or "https://integrate.api.nvidia.com/v1").rstrip("/")
    model = os.getenv("NVIDIA_MODEL_LLM") or "nvidia/nemotron-3.5-super-vl-120b-a12b"
    return _state(await _ask("POST", f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=_chat(model))), []


async def _sarvam(key: str, fresh: bool) -> tuple[str, list[dict]]:
    """Sarvam tells nobody its balance, only (402) when it is empty."""
    return _state(await _ask("POST", f"{voice.SARVAM_URL}/v1/chat/completions", headers={"api-subscription-key": key},
                             json=_chat("sarvam-105b-conversations"))), []


def _plivo_url(account: str, rest: str = "") -> str:
    return f"https://api.plivo.com/v1/Account/{account}/{rest}"


async def _plivo(account: str, token: str, fresh: bool) -> tuple[str, list[dict]]:
    about, numbers = await asyncio.gather(*(_ask("GET", _plivo_url(account, rest), auth=(account, token)) for rest in ("", "Number/")))
    state = _state(about)
    if state != "ok" or about.status_code != 200:
        return ("wrong" if state == "ok" else state), []
    left = round(float(about.json().get("cash_credits") or 0), 2)
    rent = sum(float(n.get("monthly_rental_rate") or 0) for n in numbers.json().get("objects", [])) if numbers is not None and numbers.status_code == 200 else 0
    # Plivo names no currency; a rent of 2.50 for a number that costs Rs 200 a month says dollars.
    return ("ok" if left > 0 else "limit"), [{"what": "dollars", "left": left, "rent": rent}]


async def _brevo(key: str, fresh: bool) -> tuple[str, list[dict]]:
    head = {"api-key": key}
    about, send = await asyncio.gather(
        _ask("GET", "https://api.brevo.com/v3/account", headers=head),
        _ask("POST", "https://api.brevo.com/v3/smtp/email", headers=head, json={}))  # nothing in it, so nothing is sent
    plans = about.json().get("plan", []) if about is not None and about.status_code == 200 else []
    left = [int(p["credits"]) for p in plans if p.get("creditsType") == "sendLimit"]
    state = _state(send)
    return ("limit" if state == "ok" and left and max(left) <= 0 else state), [{"what": "emails", "left": n} for n in left]


async def _voices_missing(key: str) -> str:
    def cloned() -> set[str]:
        found = set()
        for shop in ("default", *db.tenant_ids()):
            with db.business(shop):
                found.add(voice._sarvam_clone_id(json.loads(db.get_setting(voice.SARVAM_CLONE_KEY) or "{}").get("id", "")))
        return found - {""}

    ours = await asyncio.to_thread(cloned)
    if not ours:
        return ""
    r = await _ask("GET", f"{voice.SARVAM_URL}/voices", headers={"api-subscription-key": key})
    there = {v.get("id") for v in r.json().get("data", {}).get("voices", [])} if r is not None and r.status_code == 200 else set()
    lost = len(ours - there)
    return lost and (f"Is Sarvam account mein {lost} dukaan ki cloned awaaz nahi hai. Ye key lagi to un dukaanon mein "
                     "taiyaar awaaz bolegi, aur awaaz dobara clone karni hogi.") or ""


async def _numbers_missing(account: str, token: str) -> str:
    ours = {line["number"] for line in db.phone_lines() if line["number"]}
    if not ours:
        return ""
    r = await _ask("GET", _plivo_url(account, "Number/"), auth=(account, token))
    there = {str(n.get("number")) for n in r.json().get("objects", [])} if r is not None and r.status_code == 200 else set()
    lost = len(ours - there)
    return lost and f"Is Plivo account mein users ko diye hue {lost} number nahi hain. Ye key lagi to un par call band ho jayegi." or ""


async def _sender_missing(key: str) -> str:
    r = await _ask("GET", "https://api.brevo.com/v3/senders", headers={"api-key": key})
    if r is None or r.status_code != 200:
        return ""  # a key that may only send cannot tell
    ours = os.getenv("BREVO_SENDER_EMAIL", "").strip().lower()
    if any(s.get("active") and s.get("email", "").lower() == ours for s in r.json().get("senders", [])):
        return ""
    return "Is Brevo account mein humara bhejne wala email verify nahi hai. Ye key lagi to naye users ko code nahi milega."


async def _nothing(*_) -> str:
    return ""


# service -> the settings it lives in, how to try it, what the shops would lose with another account
SERVICES = {
    "sarvam": (("SARVAM_API_KEY",), _sarvam, _voices_missing),
    "groq": (("GROQ_API_KEY",), _groq, _nothing),
    "nvidia1": (("NVIDIA_KEY_LLM_1",), _nvidia, _nothing),
    "nvidia2": (("NVIDIA_KEY_LLM_2",), _nvidia, _nothing),
    "plivo": (("PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN"), _plivo, _numbers_missing),
    "brevo": (("BREVO_API_KEY",), _brevo, _sender_missing),
}


async def look(service: str, fresh: bool = False) -> dict:
    names, check, _ = SERVICES[service]
    keys = tuple(secrets_store.get(name) for name in names)
    status = secrets_store.status(names[-1])
    row = {"id": service, "last4": status["last4"], "fromPanel": status["source"] == "ui"}
    if not all(keys):
        return {**row, "last4": None, "state": None, "limits": [], "at": None}
    old = _checked.get(service)
    if fresh or not old or old[0] != keys or time.time() - old[1] > REMEMBER:
        state, limits = await check(*keys, fresh)
        _checked[service] = old = (keys, time.time(), {"state": state, "limits": limits})
    row |= old[2] | {"at": old[1]}
    if service == "groq":  # its numbers move with every answer
        row["limits"] = _groq_limits(*keys)
        chat = [m["left"] for m in row["limits"] if m["what"] in _groq_models()]
        if chat and row["state"] in ("ok", "limit"):
            row["state"] = "ok" if any(chat) else "limit"
    return row


async def look_at_all(fresh: bool = False) -> list[dict]:
    return list(await asyncio.gather(*(look(service, fresh) for service in SERVICES)))


class Refused(Exception):
    """Why the old key stays, in the owner's words."""

    def __init__(self, code: int, why: str):
        super().__init__(why)
        self.code = code


REFUSED = {
    "wrong": (422, "Company ne ye key nahi maani. Poori key dobara copy karein. Purani key hi chal rahi hai."),
    "limit": (409, "Is key ki limit bhi khatam hai (ek account ki sab keys ki limit ek hi hoti hai). Purani key hi lagi hai."),
    "silent": (502, "Company ne abhi jawab nahi diya, isliye key nahi badli. Thodi der mein dobara karein."),
}


async def change(service: str, keys: list[str], anyway: bool = False) -> str:
    """Puts a new key in use. Returns what the shops would lose, if that needs the owner's yes first."""
    names, check, loses = SERVICES[service]
    keys = [k.strip() for k in keys]
    if len(keys) != len(names) or not all(re.fullmatch(r"[!-~]{8,300}", k) for k in keys):
        raise Refused(422, "Key poori nahi lagti. Company ke page se poori key copy karein, beech mein space na ho.")
    (state, limits), lost = await asyncio.gather(check(*keys, True), loses(*keys))
    if state != "ok":
        raise Refused(*REFUSED[state])
    if lost and not anyway:
        return lost
    secrets_store.set_together(dict(zip(names, keys)))
    if service == "sarvam":
        voice.circuit_breaker.reset()  # it may still hold back speech because of the old key
    _checked[service] = (tuple(keys), time.time(), {"state": state, "limits": limits})
    return ""
