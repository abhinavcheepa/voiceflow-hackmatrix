"""Campaigns: the shop's agent rings the shop's own people, one after another, from the number bought for that shop.

The list comes from a PDF, a photo or typed text (people_in, read_file). main.py's phone_stream holds the talk and
saves it like every other phone call; this module only decides whom to ring next.
"""

import asyncio
import io
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import httpx

from app.shop import bill_paper
from app.core import db
from app.core import events
from app.core import load
from app.calls import phone_call
from app.security import upload_security
from app.ai import vision
from app.security import webcall_gate
from app.core import worker

log = logging.getLogger("voiceflow.campaigns")

MAX_PEOPLE = 300
MAX_PICTURES = 3  # pages of one scanned PDF; the photo model reads 100 a day for all shops together

# An Indian mobile or city number of ten digits, however it is grouped. Dates, amounts and account numbers are no match.
NUMBER = re.compile(r"(?<!\d)(?:\+?91[\s.-]{0,2}|0)?([6-9](?:[\s.-]{0,2}\d){9})(?!\d)")
_LABEL = r"(?:customer|cust|name|naam|mobile|mob|phone|ph|contact|number|no|नाम|मोबाइल|फोन|नंबर)"
_LABELS = re.compile(rf"^(?:{_LABEL}\b[\s.:]*)+(?=.*[:])|(?:\b{_LABEL}[\s.:]*)+$", re.I)
_EDGES = " \t.,:;|/()[]'\"*#+-–—0123456789"
_HINDI_DIGITS = {0x966 + i: str(i) for i in range(10)}


def _name(text: str) -> str:
    """The first cell that looks like a name: letters and no digits, unless there is nothing better."""
    cells = [c for c in re.split(r"\s{2,}|[,;|\t]", text) if any(ch.isalpha() for ch in c)]
    cell = next((c for c in cells if not re.search(r"\w\d|\d\w", c)), cells[0] if cells else "")
    return _LABELS.sub("", cell.strip(_EDGES)).strip(_EDGES)[:60]


def people_in(text: str) -> list[dict]:
    """Everybody with a phone number: [{name, phone}], in the order of the text and each number once."""
    found, above = {}, ""
    for line in text.translate(_HINDI_DIGITS).splitlines():
        end = 0
        matches = list(NUMBER.finditer(line))
        for i, match in enumerate(matches):
            before = line[end:match.start()]
            end = match.end()
            if i and not any(ch.isalpha() for ch in before):
                continue  # one person's second number
            behind = line[end:matches[i + 1].start() if i + 1 < len(matches) else None]
            behind = behind if re.fullmatch(r"[^\d₹]*", behind) else ""  # "Rs 450" is no name
            phone = "91" + re.sub(r"\D", "", match.group(1))
            found.setdefault(phone, {"name": _name(before) or _name(behind) or _name(above), "phone": phone})
        if line.strip():
            above = "" if matches else line
    return list(found.values())


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    pages = PdfReader(io.BytesIO(data)).pages
    if len(pages) > upload_security.MAX_PDF_PAGES:
        raise ValueError("too many pages")
    return "\n".join(page.extract_text(extraction_mode="layout") for page in pages)  # a table keeps its rows


def _pdf_pictures(data: bytes) -> list[bytes]:
    return [bill_paper._jpeg(page) for page in bill_paper.pdf_pages(data, 1600, MAX_PICTURES)]


def _picture(data: bytes) -> list[bytes]:
    return [bill_paper._jpeg(bill_paper._photo(data, 1600))]


async def read_file(data: bytes) -> list[dict]:
    """The people on a photo or in a PDF. Raises ValueError and the like for a file that is neither."""
    is_pdf = data.startswith(b"%PDF-")
    if is_pdf and (people := people_in(await load.slow(_pdf_text, data))):
        return people
    pictures = await load.slow(_pdf_pictures if is_pdf else _picture, data)  # a scan has no text inside
    return people_in("\n".join(await asyncio.gather(*(vision.read_phone_list(p) for p in pictures))))


# --- the calls ----------------------------------------------------------------

LINES = int(os.getenv("CAMPAIGN_LINES", "2"))  # for all shops together: Plivo gives this account five, customers ring in too

# 080 numbers are for service calls. TRAI allows offers only from 140 numbers, and a few complaints stop every shop's calls.
_OFFER = re.compile(r"(?<![a-z])(?:offers?|discounts?|sale|cashback|schemes?|coupons?|promo\w*|free gift|flat \d+|\d+ ?% ?off)(?![a-z])"
                    r"|ऑफर|ऑफ़र|छूट|डिस्काउंट|सेल(?!\w)|कैशबैक|स्कीम|कूपन", re.I)

# shortcut: both held in this one process, move to a shared store with a second server
_running: dict[str, asyncio.Task] = {}  # shop -> its campaign
_ringing: dict[tuple[str, str], dict] = {}  # (our number, theirs) -> the call, from dialling until it is over


def is_offer(text: str) -> bool:
    return bool(_OFFER.search(text))


def calling_hours() -> bool:
    return 9 <= (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).hour < 21


def why_not(campaign: dict) -> str:
    """What stops this campaign now, in words for the shop owner, or ""."""
    shop = db.current_tenant()
    if not db.phone_line(shop)["number"]:
        return "Aapki dukaan ko abhi call karne wala number nahi mila hai. Number milte hi yahan se call jaayegi."
    if not phone_call.can_ring():
        return "Call karne ki line abhi chalu nahi hui hai. Chalu hote hi yahan se call jaayegi."
    if not campaign["purpose"] or not campaign["consent_at"]:
        return "Is purane campaign mein ye nahi likha ki agent ko kya baat karni hai. Naya campaign banaiye."
    if not calling_hours():
        return "Call subah 9 se raat 9 baje tak hi ja sakti hai. Us samay 'Call shuru karein' dabaiye."
    if not db.has_credits(shop):
        return "Credits khatam ho gaye hain. Credits lekar 'Call shuru karein' dabaiye."
    if not worker.automation_enabled():
        return "Automation band hai. Dashboard se chalu karke 'Call shuru karein' dabaiye."
    return ""


def busy() -> bool:
    """One call at a time for a shop, also while a stopped campaign finishes its last call."""
    return db.current_tenant() in _running


def start(campaign_id: int, base: str) -> None:
    """`base`: this app's public address, where Plivo asks what to do."""
    shop = db.current_tenant()
    db.set_campaign_status(campaign_id, "running")
    task = _running[shop] = asyncio.create_task(_run(shop, campaign_id, base))
    task.add_done_callback(lambda _: _running.pop(shop, None))


def ringing(form: dict) -> dict | None:
    """The call that a message from Plivo is about."""
    return _ringing.get((db.normalize_phone(form.get("From", "")), db.normalize_phone(form.get("To", ""))))


async def _run(shop: str, campaign_id: int, base: str) -> None:
    with db.business(shop):
        try:
            why = await _ring_all(shop, campaign_id, base)
        except Exception:  # noqa: BLE001
            log.exception("campaign %d of %s broke off", campaign_id, shop)
            why = "Kuch gadbad ho gayi. 'Call shuru karein' dabaiye, baaki logon ko call jaayegi."
            db.fail_interrupted_targets(why)
        if why:
            db.set_campaign_status(campaign_id, "paused", why)
        events.broadcast("status_change", {"campaign": campaign_id})


async def _ring_all(shop: str, campaign_id: int, base: str) -> str:
    """One person after another. Returns why it had to stop before the end, or ""."""
    refused = 0
    while (campaign := db.get_campaign(campaign_id)) and campaign["status"] == "running":
        if why := why_not(campaign):
            return why
        if len(_ringing) >= LINES or webcall_gate.gate.active_count >= webcall_gate.MAX_CONCURRENT_WEBCALLS - LINES:
            await asyncio.sleep(3)
            continue
        target = db.claim_next_target(campaign_id)
        if not target:
            db.set_campaign_status(campaign_id, "done")
            return ""
        if not db.may_call(target["phone"]):
            db.set_target_status(target["id"], "opted_out", error="Inhone call karne se mana kiya hai")
            continue
        events.broadcast("status_change", {"campaign": campaign_id})
        rang, why = await _call(shop, campaign, target, base)
        refused = 0 if rang else refused + 1
        if refused == 3:  # three wrong numbers in a row are more likely our fault than theirs
            why = "Teen number lagataar nahi lage. List dekh lijiye, phir 'Call shuru karein' dabaiye."
        if why:
            return why
        await asyncio.sleep(float(os.getenv("CAMPAIGN_GAP_SECONDS", "5")))
    return ""


async def _call(shop: str, campaign: dict, target: dict, base: str) -> tuple[bool, str]:
    """Rings one person and waits until that call is over: (did it ring, why nobody else can be rung now)."""
    number = db.phone_line(shop)["number"]
    call = {"tenant": shop, "target": target["id"], "agent_id": campaign["agent_id"], "caller": target["phone"],
            "over": asyncio.Event(), "answered": False, "outcome": "",
            "calling": {"name": target["name"] or "", "note": target["note"] or "", "purpose": campaign["purpose"],
                        "campaign": campaign["name"]}}
    _ringing[number, target["phone"]] = call
    try:
        try:
            status, text = await phone_call.ring(number, target["phone"], base)
        except httpx.HTTPError as e:
            status, text = 599, type(e).__name__
        if status >= 300:
            log.warning("campaign %d: Plivo refused with %d: %s", campaign["id"], status, re.sub(r"\d{6,}", "…", text[:300]))
            if status == 400 and not re.search(r"\bfrom\b|complian", text, re.I):
                db.set_target_status(target["id"], "failed", error="Ye number sahi nahi lagta")
                return False, ""
            # Refused before it rang: they may be called later. An answer that got lost: perhaps it did ring.
            db.set_target_status(target["id"], *(("pending",) if status < 500 else ("failed", "", "Call nahi lag paayi")))
            return False, "Phone company ne abhi call nahi lagayi. Thodi der baad 'Call shuru karein' dabaiye."
        longest = phone_call.RING_SECONDS + webcall_gate.MAX_WEBCALL_DURATION_SECONDS + 60
        try:
            await asyncio.wait_for(call["over"].wait(), longest)
        except asyncio.TimeoutError:
            log.warning("campaign %d: Plivo never said how a call ended", campaign["id"])
        if not call["answered"]:
            missed = call["outcome"] in ("busy", "no-answer", "timeout", "cancel")
            db.set_target_status(target["id"], "no_answer" if missed else "failed",
                                 error="Line busy thi" if call["outcome"] == "busy" else "" if missed else "Call nahi lag paayi")
        return True, ""
    finally:
        _ringing.pop((number, target["phone"]), None)
