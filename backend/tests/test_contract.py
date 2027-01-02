"""An app or a page from yesterday must keep working with today's server, and yesterday's server with today's database.

contract.txt lists every address, table and column ever released. Lines are only added, never removed:
    python -m tests.test_contract     adds what is new
Change the database in two releases: first add the new column (with a default) and fill both, later stop using the old one.
"""

import os
import sys

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contract.txt")


def _addresses() -> set[str]:
    import main

    found = set()
    for route in main.app.routes:
        for method in getattr(route, "methods", None) or (["WS"] if type(route).__name__ == "APIWebSocketRoute" else []):
            if route.path.startswith(("/api", "/health")) and method not in ("HEAD", "OPTIONS"):
                found.add(f"{method} {route.path}")
    return found


def _columns(folder: str) -> dict[str, bool]:
    """Every column of a new database -> may an older server, which does not know it, leave it out?"""
    from app.core import db

    db.DB_PATH, db.PLATFORM_DB_PATH, db._TENANTS_DIR = (os.path.join(folder, n) for n in ("main.db", "platform.db", "tenants"))
    db.init()
    db.init_platform()
    found = {}
    for name, path in (("shop", db.DB_PATH), ("central", db.PLATFORM_DB_PATH)):
        conn = db._open(path)
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall():
            for _, column, _, needed, default, key in conn.execute(f"PRAGMA table_info({table})").fetchall():
                found[f"{name} {table}.{column}"] = not needed or default is not None or bool(key)
        conn.close()
    return found


def _released() -> set[str]:
    with open(FILE, encoding="utf-8") as f:
        return set(f.read().splitlines())


def test_nothing_an_older_app_uses_has_disappeared():
    assert not sorted(line for line in _released() if " /" in line and line not in _addresses())


def test_an_older_server_can_work_with_this_database(monkeypatch, tmp_path):
    from app.core import db

    for name in ("DB_PATH", "PLATFORM_DB_PATH", "_TENANTS_DIR"):
        monkeypatch.setattr(db, name, getattr(db, name))  # put back afterwards
    now, released = _columns(str(tmp_path)), _released()
    assert not sorted(line for line in released if " /" not in line and line not in now)
    old_tables = {line.split(".")[0] for line in released if "." in line}
    assert not sorted(c for c, optional in now.items() if c not in released and c.split(".")[0] in old_tables and not optional)


def test_the_list_is_complete():
    assert not sorted(_addresses() - _released()), "run: python -m tests.test_contract"


if __name__ == "__main__":
    import tempfile

    os.environ["VF_TEST_MODE"] = "1"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        lines = _addresses() | set(_columns(folder))
    if os.path.exists(FILE):
        lines |= _released()
    with open(FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(sorted(lines)) + "\n")
    print(len(lines), "lines", file=sys.stderr)
