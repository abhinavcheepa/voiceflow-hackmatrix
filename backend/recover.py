"""The rescue: put the data of one day back. Copies are made daily into backups/<day>/ (db.backup_all).

On the laptop, with the app stopped:
    python recover.py                which days there are
    python recover.py 2026-12-28     puts that day back
On Railway: set the variable RESTORE_DAY=2026-12-28. The site restarts by itself and starts with that day's data,
once. Remove the variable afterwards.

What was there before is never deleted: it moves to backups/before-<time>/. Every day watch.py runs `rebuild`
into a temporary folder, so this is known to work before it is needed.
It needs the same DB_ENCRYPTION_KEY as on that day.
"""

import logging
import os
import socket
import sys
import tempfile
import time

from app.core import db
from app.core import saga

log = logging.getLogger("voiceflow.recover")


def rebuild(copy: str, to: str) -> dict:
    """Set up one day's copy in the folder `to`, bring it up to today's program and check it. Returns what is in it."""
    main_file, central = os.path.basename(db.DB_PATH), os.path.basename(db.PLATFORM_DB_PATH)
    os.makedirs(os.path.join(to, "tenants"))
    found = {"shops": 0, "calls": 0, "chats": 0, "bills": 0}
    shops = set()
    for name in sorted(os.listdir(copy)):
        is_shop = name.startswith("t_")
        path = os.path.join(to, "tenants" if is_shop else "", name)
        with open(os.path.join(copy, name), "rb") as old, open(path, "wb") as new:
            while part := old.read(1 << 20):
                new.write(part)
        if is_shop or name == main_file:
            db.init(path)
        conn = db._open(path)
        try:
            if (state := conn.execute("PRAGMA quick_check").fetchone()[0]) != "ok":
                raise RuntimeError(f"{name} is damaged: {state}")
            if name == central:
                shops = {r[0] for r in conn.execute("SELECT tenant_id FROM users WHERE tenant_id != 'default'")}
            elif is_shop or name == main_file:
                found["shops"] += is_shop
                for what, table in (("calls", "calls"), ("chats", "messages"), ("bills", "bills")):
                    found[what] += conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()
    missing = {main_file, central, *(f"{s}.db" for s in shops)} - set(os.listdir(copy))
    if missing:
        raise RuntimeError(f"{len(missing)} files are not in this copy: {', '.join(sorted(missing)[:3])}")
    return found


def put_back(day: str) -> dict:
    """Replace today's data by that day's. All files change or none does."""
    copy = next((folder for folder in db.backups() if os.path.basename(folder) == day), None)
    if not copy:
        raise SystemExit(f"No copy of {day}. There are: {', '.join(map(os.path.basename, db.backups())) or 'none'}")
    home = os.path.dirname(db.DB_PATH) or "."
    aside = os.path.join(os.path.dirname(copy), time.strftime("before-%Y-%m-%d-%H%M%S"))
    with tempfile.TemporaryDirectory(dir=home, prefix="recover-", ignore_cleanup_errors=True) as new:
        found = rebuild(copy, os.path.join(new, "data"))
        os.makedirs(os.path.join(aside, "tenants"))

        def move(old: str, to: str) -> None:
            os.replace(old, to)
            undo(lambda: os.replace(to, old))

        with saga.steps() as undo:
            for part in ("", "tenants"):  # with the -wal files: they belong to the old data only
                here = db._TENANTS_DIR if part else home
                names = [os.path.basename(p) for p in (db.DB_PATH, db.PLATFORM_DB_PATH, db._archive_path())]
                for name in os.listdir(here) if os.path.isdir(here) else ():
                    if name.endswith((".db", ".db-wal", ".db-shm")) and (part or name.split(".db")[0] + ".db" in names):
                        move(os.path.join(here, name), os.path.join(aside, part, name))
                os.makedirs(here, exist_ok=True)
                ready = os.path.join(new, "data", part)
                for name in os.listdir(ready):
                    if os.path.isfile(os.path.join(ready, name)):
                        move(os.path.join(ready, name), os.path.join(here, name))
    return found


def if_asked() -> None:
    """RESTORE_DAY on a server without a command line. Once: the next restarts keep the new data."""
    day = os.getenv("RESTORE_DAY", "").strip()
    done = os.path.join(os.path.dirname(db.DB_PATH) or ".", "backups", "restored.txt")
    if not day:
        if os.path.exists(done):
            os.remove(done)
        return
    if os.path.exists(done) and open(done).read() == day:
        return
    try:
        log.warning("data of %s put back: %s", day, put_back(day))
        with open(done, "w") as f:
            f.write(day)
    except (Exception, SystemExit) as e:  # noqa: BLE001 - better today's data than no site
        log.error("data of %s NOT put back, today's stays: %s", day, e)


if __name__ == "__main__":
    import main  # noqa: F401 - reads the settings, so that db knows its key and its files

    if len(sys.argv) < 2:
        print("\n".join(map(os.path.basename, db.backups())) or "No copies yet.")
        raise SystemExit
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", int(os.getenv("PORT", "8000")))) == 0:
            raise SystemExit("The app is running. Stop it first, then try again.")
    print("Done:", put_back(sys.argv[1]))
