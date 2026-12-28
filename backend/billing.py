"""Credits for shops, bought through Razorpay (UPI, cards, net banking).

The shop pays in Razorpay's own window, so card and UPI details never reach this server. Credits are
given only after Razorpay itself says the money of that order arrived, whatever the browser claims.
"""

import hashlib
import hmac
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Body, HTTPException

import brain
import db

log = logging.getLogger("voiceflow.billing")
router = APIRouter()
API = "https://api.razorpay.com/v1"
LATER = "Payment abhi nahi ho pa raha. Thodi der baad dobara koshish karein."
_asked: dict[str, float] = {}  # order -> when Razorpay was last asked about it


def _keys() -> tuple[str, str]:
    return os.getenv("RAZORPAY_KEY_ID", "").strip(), os.getenv("RAZORPAY_KEY_SECRET", "").strip()


def payments_on() -> bool:
    """Test keys accept pretend cards, so on the public site they would hand out free credits."""
    key, secret = _keys()
    return bool(key and secret) and not (key.startswith("rzp_test_") and os.getenv("ENV", "").lower() == "production")


def packs() -> list[dict]:
    return [{"id": f"{p['inr']}-{p['credits']}", **p} for p in db.plans()["packs"]] if payments_on() else []


def prices() -> dict:
    return {"perMinute": db.CREDITS_PER_MINUTE, "perReply": db.CREDITS_PER_REPLY, "payments": payments_on()}


async def _razorpay(method: str, path: str, **kw) -> dict:
    r = await brain.http().request(method, API + path, auth=_keys(), timeout=20, **kw)
    r.raise_for_status()
    return r.json()


async def _settle(order: dict) -> bool:
    """Give the credits if Razorpay has the money for this order; collect it first if it is only reserved.
    True once the money is here."""
    amount = {"amount": order["inr"] * 100, "currency": "INR"}
    for p in (await _razorpay("GET", f"/orders/{order['order_id']}/payments"))["items"]:
        if {k: p.get(k) for k in amount} != amount or p.get("order_id") != order["order_id"]:
            continue
        if p["status"] == "authorized":
            p = await _razorpay("POST", f"/payments/{p['id']}/capture", json=amount)
        if p["status"] == "captured":
            if db.order_paid(order["order_id"], p["id"]):
                db.record_usage_event(order["tenant_id"], "account", f"Rs {order['inr']} diye, {order['credits']} credits mile")
            return True
    return False


async def _settle_open(tenant: str) -> None:
    """Orders whose answer got lost (window closed, internet gone) are settled the next time the shop looks.

    shortcut: no webhook, so credits wait until the shop opens the app; add one if shops pay outside it."""
    since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    for order in db.orders(tenant):
        if order["paid_at"] or order["created_at"] < since or time.monotonic() - _asked.get(order["order_id"], -60) < 60:
            continue
        _asked[order["order_id"]] = time.monotonic()
        try:
            await _settle(order)
        except (httpx.HTTPError, KeyError) as e:
            log.warning("order %s not checked: %s", order["order_id"], type(e).__name__)


def _state(tenant: str) -> dict:
    mine, today = db.credits(tenant), datetime.fromisoformat(db._usage_day())
    return {
        **prices(), "packs": packs(), "limit": mine["limit"], "used": mine["credits"], "bought": mine["bought"],
        "left": mine["left"], "unlimited": mine["limit"] is None,
        "renews": (today.replace(day=1) + timedelta(days=32)).replace(day=1).date().isoformat(),
        "history": [{"inr": o["inr"], "credits": o["credits"], "ts": o["paid_at"]} for o in db.orders(tenant) if o["paid_at"]],
    }


@router.get("/api/plans")
def public_plans() -> dict:
    return {**prices(), "freeCredits": db.plans()["freeCredits"], "packs": packs()}


@router.get("/api/billing")
async def billing() -> dict:
    tenant = db.current_tenant()
    if payments_on():
        await _settle_open(tenant)
    return _state(tenant)


@router.post("/api/billing/order")
async def billing_order(pack: str = Body(..., embed=True)) -> dict:
    if not payments_on():
        raise HTTPException(503, LATER)
    chosen = next((p for p in packs() if p["id"] == pack), None)
    if not chosen:
        raise HTTPException(409, "Plan badal gaya hai. Page dobara kholein.")
    try:
        order = await _razorpay("POST", "/orders", json={"amount": chosen["inr"] * 100, "currency": "INR"})
    except httpx.HTTPError as e:
        log.warning("order not created: %s", getattr(getattr(e, "response", None), "text", type(e).__name__)[:300])
        raise HTTPException(502, LATER) from e
    db.add_order(order["id"], db.current_tenant(), chosen["inr"], chosen["credits"])
    return {"key": _keys()[0], "orderId": order["id"], "amount": order["amount"], "currency": "INR",
            "name": "VoiceGuru AI", "description": f"{chosen['name']}: {chosen['credits']} credits"}


@router.post("/api/billing/confirm")
async def billing_confirm(razorpay_order_id: str = Body(...), razorpay_payment_id: str = Body(...),
                          razorpay_signature: str = Body(...)) -> dict:
    tenant = db.current_tenant()
    order = next((o for o in db.orders(tenant) if o["order_id"] == razorpay_order_id), None)
    good = hmac.new(_keys()[1].encode(), f"{razorpay_order_id}|{razorpay_payment_id}".encode(), hashlib.sha256).hexdigest()
    if not order or not hmac.compare_digest(good, razorpay_signature):
        raise HTTPException(400, "Ye payment pehchana nahi gaya.")
    try:
        paid = await _settle(order)
    except httpx.HTTPError as e:
        log.warning("order %s not checked: %s", razorpay_order_id, type(e).__name__)
        paid = False
    if not paid:
        raise HTTPException(502, "Payment mil gaya to credits kuch minute mein apne aap aa jayenge.")
    return _state(tenant)
