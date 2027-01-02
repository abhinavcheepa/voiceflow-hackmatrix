"""The robot that looks after the app: it opens the pages like a visitor, looks for work that is stuck, compares the
books and practises the rescue.

It repairs nothing, it tells: the admin panel (Speed), the log and the owner's phone. Every 10 minutes the pages, the
stuck work and the disk; once a day, on the new copy, the books and a practice of recover.py.
A dead server cannot tell that it is dead: .github/workflows/watch.yml looks from outside.
"""

import asyncio
import logging
import os
import shutil
import tempfile
import time
from datetime import datetime, timedelta, timezone

import httpx

from app.core import db
from app.core import load
from app.core import push
import recover

log = logging.getLogger("voiceflow.watch")

EVERY = 600  # seconds
LATE = timedelta(minutes=10)
MIN_FREE = 50 * 1024 * 1024
# What a stranger must get: the page with these words in it, or a closed door.
VISIT = (("/", 200, "VoiceGuru"), ("/app?login=1", 200, "VoiceGuru"), ("/pricing", 200, "VoiceGuru"), ("/health/ready", 200, '"db":true'),
         ("/api/stats", 401, ""), ("/api/v1/calls", 401, ""), ("/api/admin/overview", 401, ""))

_checks: dict[str, dict] = {}


def report() -> list[dict]:
    return list(_checks.values())


def all_good() -> bool:
    return all(c["ok"] for c in _checks.values())


def _tell_owner(name: str, problem: str) -> None:
    """Once a day for each problem, also when the app restarts in between."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with db.business("default"):
        if db.get_setting(f"watch_told:{name}") != today:
            db.set_setting(f"watch_told:{name}", today)
            push.notify("App ko dhyan chahiye", f"{name}: {problem}", {"url": "/app"}, tag=f"watch-{name}")


async def _check(name: str, look) -> None:
    """`look` returns (fine, what to say about it)."""
    try:
        ok, note = await look() if asyncio.iscoroutinefunction(look) else await load.slow(look)
    except Exception as e:  # noqa: BLE001 - a check that breaks is a finding too
        ok, note = False, f"jaanch nahi ho payi: {type(e).__name__}: {e}"[:200]
    _checks[name] = {"name": name, "ok": ok, "note": note, "at": time.time()}
    if not ok:
        log.error("%s: %s", name, note)
        try:
            await load.slow(_tell_owner, name, note)
        except Exception as e:  # noqa: BLE001
            log.warning("owner not told: %s", e)


async def _pages() -> tuple[bool, str]:
    import main  # it imports this module

    wrong, slowest = [], 0.0
    door = httpx.ASGITransport(main.app, raise_app_exceptions=False, client=("192.0.2.1", 0))  # a stranger's address
    async with httpx.AsyncClient(transport=door, base_url="http://robot", headers={"User-Agent": "VoiceGuru robot"}, timeout=20) as visitor:
        for path, status, words in VISIT:
            began = time.perf_counter()
            r = await visitor.get(path)
            slowest = max(slowest, time.perf_counter() - began)
            if r.status_code != status or words not in r.text:
                wrong.append(f"{path} ({r.status_code})")
    if wrong:
        return False, "ye sahi nahi khule: " + ", ".join(wrong)
    return slowest < 3, f"{len(VISIT)} pages dekhe, sabse slow {slowest * 1000:.0f} ms"


def _stuck() -> tuple[bool, str]:
    limit, late, oldest = (datetime.now(timezone.utc) - LATE).isoformat(), [], None
    for shop in ("default", *db.tenant_ids()):
        with db.business(shop):
            for what, since in db.oldest_waiting().items():
                if since < limit:
                    late.append(what)
                    oldest = min(oldest or since, since)
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    if claims := sum(o["created_at"] < day_ago for o in db.upi_claims()):
        return False, f"{claims} QR payment 1 din se aapke faisle ka intezaar kar rahe hain (admin panel)"
    if late:
        return False, f"{len(late)} kaam atke hain ({', '.join(sorted(set(late)))}), sabse purana {oldest[:16].replace('T', ' ')} UTC se"
    return True, "koi kaam atka nahi hai"


def _copies() -> tuple[bool, str]:
    home = os.path.dirname(db.DB_PATH) or "."
    copies, free = db.backups(), shutil.disk_usage(home).free
    if not copies or time.time() - os.path.getmtime(copies[-1]) > 26 * 3600:
        return False, "pichhle 26 ghante mein backup nahi bana"
    size = sum(f.stat().st_size for f in os.scandir(copies[-1]))
    return free > MIN_FREE + 2 * size, f"{len(copies)} din ke backup, disk mein {free // 1024 ** 2} MB khaali"


def _practice() -> tuple[bool, str]:
    newest, began = db.backups()[-1], time.perf_counter()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        found = recover.rebuild(newest, os.path.join(folder, "data"))
    return True, (f"{os.path.basename(newest)} ka backup {time.perf_counter() - began:.1f} second mein wapas khada hua: "
                  f"{found['shops']} dukaan, {found['calls']} call, {found['chats']} message, {found['bills']} bill")


def _books() -> tuple[bool, str]:
    wrong = db.books()
    return not wrong, "; ".join(wrong[:3]) or "7 din ka kharch, call aur bill sab match karte hain"


async def run_forever() -> None:
    await asyncio.sleep(60)  # the start itself is busy enough
    practised = None
    while True:
        await _check("Pages khul rahe hain", _pages)
        await _check("Atke hue kaam", _stuck)
        await _check("Backup aur disk", _copies)
        newest = (db.backups() or [None])[-1]
        if newest and newest != practised:
            practised = newest
            await _check("Backup se wapas laane ki practice", _practice)
            await _check("Hisaab ka milaan", _books)
        await asyncio.sleep(EVERY)
