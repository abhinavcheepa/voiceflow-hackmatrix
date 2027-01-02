"""Credits for shops, bought through Razorpay (UPI, cards, net banking) or, until its keys are here, by the owner's UPI QR.

The shop pays in Razorpay's own window, so card and UPI details never reach this server. Credits are
given only after Razorpay itself says the money of that order arrived, whatever the browser claims.
Nobody tells this server about QR money: the shop sends the payment's UTR number, the owner looks for it
in their own bank app and gives the credits in the admin panel.
"""

import base64
import hashlib
import hmac
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

import httpx
import qrcode
from fastapi import APIRouter, Body, HTTPException
from qrcode.image.svg import SvgPathImage

from app.ai import brain
from app.core import db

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


def upi_on() -> bool:
    return bool(db.plans().get("upiId")) and not payments_on()


def qr(text: str) -> str:
    """A QR code as a picture address for <img>."""
    svg = qrcode.make(text, image_factory=SvgPathImage).to_string().replace(b"<svg ", b'<svg shape-rendering="crispEdges" ', 1)
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode()


def upi_pay(inr: int) -> dict:
    """What a UPI app needs to pay the owner this much: as a link, and as a QR code to scan."""
    to = db.plans()
    link = "upi://pay?" + urlencode({"pa": to["upiId"], "pn": to["upiName"], "am": f"{inr}.00", "cu": "INR", "tn": "VoiceGuru AI credits"},
                                    quote_via=quote, safe="@")
    return {"upiId": to["upiId"], "name": to["upiName"], "link": link, "qr": qr(link)}


def packs() -> list[dict]:
    return [{"id": f"{p['inr']}-{p['credits']}", **p} for p in db.plans()["packs"]] if payments_on() or upi_on() else []


def _pack(pack_id: str) -> dict:
    chosen = next((p for p in packs() if p["id"] == pack_id), None)
    if not chosen:
        raise HTTPException(409, "Plan badal gaya hai. Page dobara kholein.")
    return chosen


def prices() -> dict:
    return {"perMinute": db.CREDITS_PER_MINUTE, "perReply": db.CREDITS_PER_REPLY, "payments": payments_on(), "upi": upi_on()}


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
            _give(order, p["id"])
            return True
    return False


def _give(order: dict, payment_id: str) -> bool:
    given = db.order_paid(order["order_id"], payment_id)
    if given:
        db.record_usage_event(order["tenant_id"], "account", f"Rs {order['inr']} diye, {order['credits']} credits mile")
    return given


def judge_upi(order_id: str, arrived: bool) -> None:
    """The owner looked for a QR payment in their bank app: it came, or it did not."""
    order = next((o for o in db.upi_claims() if o["order_id"] == order_id), None)
    utr = order_id.removeprefix(db.UPI)
    if not order or not (_give(order, utr) if arrived else db.drop_order(order_id)):
        raise HTTPException(409, "Is payment ka faisla pehle hi ho chuka hai.")
    if not arrived:
        db.record_usage_event(order["tenant_id"], "admin", f"Rs {order['inr']} ka payment nahi mila (UTR {utr})")


async def _settle_open(tenant: str) -> None:
    """Orders whose answer got lost (window closed, internet gone) are settled the next time the shop looks.

    shortcut: no webhook, so credits wait until the shop opens the app; add one if shops pay outside it."""
    since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    for order in db.orders(tenant):
        if order["paid_at"] or order["order_id"].startswith(db.UPI) or order["created_at"] < since or time.monotonic() - _asked.get(order["order_id"], -60) < 60:
            continue
        _asked[order["order_id"]] = time.monotonic()
        try:
            await _settle(order)
        except (httpx.HTTPError, KeyError) as e:
            log.warning("order %s not checked: %s", order["order_id"], type(e).__name__)


def _state(tenant: str) -> dict:
    mine, today, orders = db.credits(tenant), datetime.fromisoformat(db._usage_day()), db.orders(tenant)
    return {
        **prices(), "packs": packs(), "limit": mine["limit"], "used": mine["credits"], "bought": mine["bought"],
        "left": mine["left"], "unlimited": mine["limit"] is None,
        "renews": (today.replace(day=1) + timedelta(days=32)).replace(day=1).date().isoformat(),
        "history": [{"inr": o["inr"], "credits": o["credits"], "ts": o["paid_at"]} for o in orders if o["paid_at"]],
        "waiting": [{"inr": o["inr"], "credits": o["credits"], "utr": o["order_id"].removeprefix(db.UPI)}
                    for o in orders if not o["paid_at"] and o["order_id"].startswith(db.UPI)],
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
    chosen = _pack(pack)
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
    if not order or not hmac.compare_digest(good.encode(), razorpay_signature.encode()):
        raise HTTPException(400, "Ye payment pehchana nahi gaya.")
    try:
        paid = await _settle(order)
    except httpx.HTTPError as e:
        log.warning("order %s not checked: %s", razorpay_order_id, type(e).__name__)
        paid = False
    if not paid:
        raise HTTPException(502, "Payment mil gaya to credits kuch minute mein apne aap aa jayenge.")
    return _state(tenant)


@router.get("/api/billing/upi")
def billing_upi(pack: str) -> dict:
    if not upi_on():
        raise HTTPException(503, LATER)
    return upi_pay(_pack(pack)["inr"])


@router.post("/api/billing/upi")
def billing_upi_paid(pack: str = Body(...), utr: str = Body(..., pattern="^[0-9]{12}$")) -> dict:
    """The shop says it paid. One UTR number is one payment, so it counts once, whichever shop sends it."""
    if not upi_on():
        raise HTTPException(503, LATER)
    tenant, chosen = db.current_tenant(), _pack(pack)
    if len(_state(tenant)["waiting"]) >= 3:
        raise HTTPException(429, "Aapke 3 payment ki jaanch baaki hai. Uske baad agla batayein.")
    if not db.add_order(db.UPI + utr, tenant, chosen["inr"], chosen["credits"]):
        raise HTTPException(409, "Ye UTR number pehle hi bheja ja chuka hai.")
    return _state(tenant)
