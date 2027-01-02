"""Passes every saved change on: to the open pages, and important news to the owner's phone.

The database writes the change down together with the data (db._watch_changes). It stays there until it was
passed on, so nothing is lost when the app stops in between: it goes out after the next start.
A crash right after sending may send one twice; the phone shows it once, because both carry the same tag.
"""

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone

from app.core import db
from app.core import events
from app.core import load
from app.core import push

log = logging.getLogger("voiceflow.outbox")

EVERY = 1.0  # seconds
MAX_TRIES = 5
STALE = timedelta(hours=2)  # news older than this no longer rings the phone, the pages show it anyway


def _message(change: dict) -> tuple | None:
    """Title, text, page and tag for the owner's phone; None if this change is not worth a ring."""
    table, op, row_id = change["tbl"], change["op"], change["row_id"]
    if (table, op) not in (("bookings", "new"), ("messages", "new"), ("messages", "live"), ("calls", "new"), ("calls", "ended")):
        return None
    row = db.change_news(table, row_id)
    if not row:
        return None
    known = row["name"] if row["name"] and row["name"] != "Unknown" else ""
    who = known or row["phone"] or "Customer"
    if table == "bookings":
        text = " ".join(filter(None, [row["item"], row["when_text"]]))
        return ("Customer aapse baat karna chahta hai" if row["escalated"] else "Nayi booking", f"{who}: {text}", "/app/bookings", f"booking-{row_id}")
    if table == "messages":
        return f"WhatsApp from {known or db.mask_phone(row['phone'])}", row["body"][:100], f"/app/whatsapp?phone={row['phone']}", f"wa-{row['phone']}"
    if row["status"] != "ended" or row_id.startswith("WEB-"):  # made in the browser, by the owner
        return None
    return "Call aaya tha", f"{who} ({row['outcome'] or 'Answered'})", "/app/calls", f"call-{row_id}"


def _ring(changes: list[dict]) -> tuple[list[int], list[int]]:
    """Ids that are finished, and ids to try again."""
    finished, again, rung = [], [], set()
    for change in changes:
        try:
            fresh = datetime.now(timezone.utc) - datetime.fromisoformat(change["at"]) < STALE
            if fresh and push.configured() and (news := _message(change)) and news[3] not in rung:
                title, text, url, tag = news
                push.notify(title, text, {"url": url}, tag=tag, must_arrive=True)
                rung.add(tag)
            finished.append(change["id"])
        except Exception as e:  # noqa: BLE001 - one bad row must not hold up the rest
            last_try = change["tries"] + 1 >= MAX_TRIES
            log.warning("%s %s not passed on (try %d): %s", change["tbl"], change["op"], change["tries"] + 1, e)
            (finished if last_try else again).append(change["id"])
    return finished, again


async def deliver(tenant: str) -> int:
    """Pass on what one shop has waiting. Returns how many are left for another try."""
    with db.business(tenant):
        if not os.path.exists(db.current_db_path()):  # a sign-up that was undone; opening it would make it again
            return 0
        changes = await load.slow(db.pending_changes)
        if not changes:
            return 0
        parts = {db.CHANGES_SHOWN_IN[c["tbl"]] for c in changes if c["tries"] == 0} - {None}
        if parts:
            events.broadcast("data_change", {"parts": sorted(parts)})
        finished, again = await load.slow(_ring, changes)
        await load.slow(db.changes_done, finished, again)  # saves, so the next round looks here again
        return len(again)


async def run_forever() -> None:
    db.just_changed.update([db.DB_PATH, *map(db.tenant_db_path, db.tenant_ids())])  # left over from before the last stop
    while True:
        now = set()
        while db.just_changed:
            now.add(db.just_changed.pop())
        for path in now:
            tenant = "default" if path == db.DB_PATH else os.path.splitext(os.path.basename(path))[0]
            try:
                if left := await deliver(tenant):
                    log.info("%d changes of %s wait for another try", left, tenant)
                    db.just_changed.discard(path)  # marked by our own note of the failed try
                    asyncio.get_running_loop().call_later(30, db.just_changed.add, path)
            except Exception as e:  # noqa: BLE001
                log.warning("changes of %s stay for the next change or start: %s", tenant, e)
        await asyncio.sleep(EVERY)
