"""SQLite storage for calls and WhatsApp conversations.

Plain sqlite3 — no ORM. One file on disk, one connection per request.
Swap the DSN for Postgres when there's a reason to; nothing here needs it yet.
"""

import json
import logging
import os
import shutil
import sqlite3
import time
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import TypedDict

log = logging.getLogger("voiceflow.db")


class PreparedDocument(TypedDict):
    filename: str
    chunks: list[str]
    embeddings: list[bytes] | None


_raw_db_path = os.getenv("DB_PATH") or os.getenv("DATABASE_PATH") or "voiceflow.db"
if not os.path.isabs(_raw_db_path):
    DB_PATH = os.path.normpath(os.path.join(os.path.dirname(__file__), _raw_db_path))
else:
    DB_PATH = _raw_db_path
if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

# At-rest encryption: when DB_ENCRYPTION_KEY (64 hex chars = 32 raw bytes) is set,
# open the DB with SQLCipher and unlock each connection with PRAGMA key. Unset = plain
# sqlite3, so tests and unencrypted installs keep working unchanged.
_DB_KEY = os.getenv("DB_ENCRYPTION_KEY", "").strip()
_ENCRYPTED = bool(_DB_KEY)
if _ENCRYPTED:
    if len(_DB_KEY) != 64 or any(c not in "0123456789abcdefABCDEF" for c in _DB_KEY):
        raise RuntimeError(
            "DB_ENCRYPTION_KEY must be 64 hex characters (32 bytes). "
            'Generate with: python -c "import secrets; print(secrets.token_hex(32))"'
        )
    import sqlcipher3.dbapi2 as _dbdriver
else:
    _dbdriver = sqlite3


def _open(path, **kwargs):
    """Open a DB connection, unlocking it with SQLCipher when encryption is on."""
    conn = _dbdriver.connect(path, **kwargs)
    if _ENCRYPTED:
        # Raw-key form (no KDF): key is already 32 random bytes as hex. Safe to
        # interpolate because it is validated hex above.
        conn.execute(f"PRAGMA key = \"x'{_DB_KEY}'\"")
    return conn


# --- Multi-tenant: each business gets its own DB file (physical isolation) ---
import re as _re
from contextvars import ContextVar as _ContextVar

# The DB file for the current request. Unset -> DB_PATH (startup, CLI, migration).
_active_db_path: "_ContextVar[str | None]" = _ContextVar("_active_db_path", default=None)


def current_db_path() -> str:
    return _active_db_path.get() or DB_PATH


def set_active_db_path(path):
    """Point this context (request) at a tenant's DB file. Returns a reset token."""
    return _active_db_path.set(path)


def reset_active_db_path(token) -> None:
    _active_db_path.reset(token)


# The tenant (business) for the current context. Outbound WhatsApp and the
# bridge read this to pick which business's worker/number to use. "default" is
# the owner. Set alongside the active DB path by the auth middleware, and around
# each inbound WhatsApp message so its reply goes out from the right number.
_active_tenant: "_ContextVar[str]" = _ContextVar("_active_tenant", default="default")


def current_tenant() -> str:
    return _active_tenant.get() or "default"


def set_active_tenant(tenant):
    return _active_tenant.set((str(tenant or "").strip()) or "default")


def reset_active_tenant(token) -> None:
    _active_tenant.reset(token)


@contextmanager
def business(tenant: str):
    """Run a block as this business, on its own database."""
    who = set_active_tenant(tenant)
    path = set_active_db_path(None if tenant == "default" else tenant_db_path(tenant))
    try:
        yield
    finally:
        reset_active_db_path(path)
        reset_active_tenant(who)


_TENANTS_DIR = os.path.join(os.path.dirname(DB_PATH) or ".", "tenants")


def tenant_db_path(tenant_id: str) -> str:
    """Path to a tenant's own DB file. tenant_id is sanitised to a safe filename."""
    safe = _re.sub(r"[^A-Za-z0-9_-]", "", (tenant_id or "").strip())
    if len(safe) < 3:
        raise ValueError("invalid tenant_id")
    os.makedirs(_TENANTS_DIR, exist_ok=True)
    return os.path.join(_TENANTS_DIR, f"{safe}.db")


def ensure_tenant_db(tenant_id: str) -> str:
    """Create + initialise a tenant's own DB file if missing; returns its path."""
    path = tenant_db_path(tenant_id)
    # init() runs connect()-based setup (e.g. foreign key checks); point those at this file too.
    tok = set_active_db_path(path)
    try:
        init(path)  # idempotent: CREATE TABLE IF NOT EXISTS + migrations
    finally:
        reset_active_db_path(tok)
    return path


def forget_new_business(tenant_id: str) -> None:
    """Undo a sign-up that could not be finished. Never for a business that already logged in once."""
    with _platform_connect() as conn:
        user = conn.execute("SELECT email FROM users WHERE tenant_id = ?", (tenant_id,)).fetchone()
        if conn.execute("SELECT 1 FROM auth_sessions WHERE tenant_id = ?", (tenant_id,)).fetchone():
            raise RuntimeError("this business is in use")
        if user:
            conn.execute("DELETE FROM email_otps WHERE email = ?", (user["email"],))
            conn.execute("DELETE FROM users WHERE tenant_id = ?", (tenant_id,))
    for end in ("", "-wal", "-shm"):
        try:
            os.remove(tenant_db_path(tenant_id) + end)
        except FileNotFoundError:
            pass


def tenant_ids() -> list[str]:
    """Every signed-up business that has its own workspace file."""
    if not os.path.isdir(_TENANTS_DIR):
        return []
    return sorted(f[:-3] for f in os.listdir(_TENANTS_DIR) if f.endswith(".db"))


def backups() -> list[str]:
    """The folders of the daily copies, oldest first."""
    root = os.path.join(os.path.dirname(DB_PATH) or ".", "backups")
    days = sorted(d for d in os.listdir(root) if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)) if os.path.isdir(root) else []
    return [os.path.join(root, d) for d in days]


def backup_all(keep: int = 7) -> str:
    """Copy every database into backups/<today>/ and keep the newest `keep` days. Returns the folder.

    Copies stay encrypted, so restoring them needs the same DB_ENCRYPTION_KEY.
    shortcut: same disk as the originals, copy the folder elsewhere once real customers depend on it.
    """
    root = os.path.join(os.path.dirname(DB_PATH) or ".", "backups")
    folder = os.path.join(root, datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    if os.path.isdir(folder):
        return folder
    partial = os.path.join(root, "partial")  # renamed only when complete
    shutil.rmtree(partial, ignore_errors=True)
    os.makedirs(partial)
    for path in [DB_PATH, PLATFORM_DB_PATH, _archive_path(), *(tenant_db_path(t) for t in tenant_ids())]:
        if not os.path.exists(path):
            continue
        copy = os.path.join(partial, os.path.basename(path))
        for source, statement, args in ((path, "VACUUM INTO ?", (copy,)), (copy, "PRAGMA quick_check", ())):
            conn = _open(source, timeout=30, isolation_level=None)
            try:
                result = conn.execute(statement, args).fetchone()
            finally:
                conn.close()
        if result[0] != "ok":
            raise RuntimeError(f"backup of {os.path.basename(path)} is damaged: {result[0]}")
    os.rename(partial, folder)
    for old in backups()[:-keep]:
        shutil.rmtree(old, ignore_errors=True)
    return folder


# --- Central platform DB: user accounts + auth sessions (shared across tenants) ---
PLATFORM_DB_PATH = os.path.join(os.path.dirname(DB_PATH) or ".", "platform.db")

_PLATFORM_SCHEMA = """
CREATE TABLE IF NOT EXISTS webhook_seen (
    id       TEXT PRIMARY KEY,
    first_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    tenant_id     TEXT NOT NULL UNIQUE,
    verified      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    jti        TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    csrf_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER,
    role       TEXT NOT NULL DEFAULT 'owner',
    phone      TEXT
);
CREATE TABLE IF NOT EXISTS two_step (
    tenant_id TEXT PRIMARY KEY,
    secret    TEXT NOT NULL,
    is_on     INTEGER NOT NULL DEFAULT 0,
    last_step INTEGER NOT NULL DEFAULT 0,
    recovery  TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS accounts (
    tenant_id     TEXT PRIMARY KEY,
    monthly_limit INTEGER,
    bought        INTEGER NOT NULL DEFAULT 0,
    engine        TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS payments (
    order_id   TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    inr        INTEGER NOT NULL,
    credits    INTEGER NOT NULL,
    payment_id TEXT,
    paid_at    TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS secrets (
    name       TEXT PRIMARY KEY,
    value_enc  BLOB NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_lines (
    tenant_id  TEXT PRIMARY KEY,
    own_number TEXT NOT NULL DEFAULT '',
    number     TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS email_otps (
    email      TEXT PRIMARY KEY,
    code_hash  TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS usage_events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    kind      TEXT NOT NULL,
    feature   TEXT NOT NULL,
    credits   INTEGER NOT NULL DEFAULT 1,
    ts        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_events_tenant_ts ON usage_events(tenant_id, ts);
-- The totals of usage_events per day in India, kept up to date by the two triggers, so credits and the
-- admin report never add up every event again. They stay when old events move to the archive.
CREATE TABLE IF NOT EXISTS usage_by_day (
    tenant_id TEXT NOT NULL,
    day       TEXT NOT NULL,
    kind      TEXT NOT NULL,
    n         INTEGER NOT NULL,
    credits   INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, day, kind)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_usage_by_day_day ON usage_by_day(day, kind);
CREATE TRIGGER IF NOT EXISTS usage_by_day_new AFTER INSERT ON usage_events BEGIN
    INSERT INTO usage_by_day VALUES (NEW.tenant_id, date(NEW.ts, '+330 minutes'), NEW.kind, 1, NEW.credits)
    ON CONFLICT (tenant_id, day, kind) DO UPDATE SET n = n + 1, credits = credits + excluded.credits;
END;
CREATE TRIGGER IF NOT EXISTS usage_by_day_moved AFTER UPDATE OF ts ON usage_events
WHEN date(OLD.ts, '+330 minutes') != date(NEW.ts, '+330 minutes') BEGIN
    UPDATE usage_by_day SET n = n - 1, credits = credits - OLD.credits
        WHERE tenant_id = OLD.tenant_id AND day = date(OLD.ts, '+330 minutes') AND kind = OLD.kind;
    INSERT INTO usage_by_day VALUES (NEW.tenant_id, date(NEW.ts, '+330 minutes'), NEW.kind, 1, NEW.credits)
    ON CONFLICT (tenant_id, day, kind) DO UPDATE SET n = n + 1, credits = credits + excluded.credits;
END;
"""
# Added after the first version of the table.
_PLATFORM_COLUMNS = {
    "auth_sessions": {"created_at": "INTEGER", "seen_at": "INTEGER", "device": "TEXT", "place": "TEXT"},
    "usage_events": {"device": "TEXT"},
}


@contextmanager
def _platform_connect():
    conn = _open(PLATFORM_DB_PATH, timeout=10)
    conn.row_factory = _dbdriver.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def webhook_is_new(sender: str, message_id: str, retry_seconds: int = 30) -> bool:
    """False when this signed message was already used. The sender's own quick retry of it still passes."""
    now, key = time.time(), f"{sender}:{message_id}"[:200]
    with _platform_connect() as conn:
        conn.execute("DELETE FROM webhook_seen WHERE first_at < ?", (now - 180 * 86400,))
        conn.execute("INSERT OR IGNORE INTO webhook_seen VALUES (?, ?)", (key, now))
        first = conn.execute("SELECT first_at FROM webhook_seen WHERE id = ?", (key,)).fetchone()[0]
    return now - first <= retry_seconds


def init_platform() -> None:
    """Create the central users + sessions tables (idempotent)."""
    conn = _open(PLATFORM_DB_PATH, timeout=10, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(_PLATFORM_SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        for table, columns in _PLATFORM_COLUMNS.items():
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for name in columns.keys() - have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {columns[name]}")
        if conn.execute("INSERT OR IGNORE INTO platform_settings VALUES ('usage_by_day', 'counted')").rowcount:
            conn.execute("DELETE FROM usage_by_day")  # what the triggers saw is counted again here
            conn.execute(f"INSERT INTO usage_by_day SELECT tenant_id, {_IST_DAY}, kind, COUNT(*), SUM(credits) "
                         "FROM usage_events GROUP BY 1, 2, 3")
        conn.execute("COMMIT")
    finally:
        conn.close()


def create_user(email: str, username: str, password_hash: str, tenant_id: str, verified: int = 0) -> bool:
    """Create a platform user. Returns False on any UNIQUE clash (email/username/tenant)."""
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _platform_connect() as conn:
            conn.execute(
                "INSERT INTO users (email, username, password_hash, tenant_id, verified, created_at) VALUES (?,?,?,?,?,?)",
                (email.strip().lower(), username.strip(), password_hash, tenant_id, int(verified), now),
            )
        return True
    except Exception:
        return False


def get_user_by_login(identifier: str) -> dict | None:
    """Look up a user by email OR username, ignoring capitals (phones type "Owner")."""
    ident = (identifier or "").strip()
    if not ident:
        return None
    with _platform_connect() as conn:
        row = conn.execute(
            # Two older accounts may differ only in capitals: the exact spelling wins.
            "SELECT * FROM users WHERE email = ? OR username = ? COLLATE NOCASE ORDER BY username = ? DESC",
            (ident.lower(), ident, ident),
        ).fetchone()
        return dict(row) if row else None


def get_user(tenant_id: str) -> dict | None:
    with _platform_connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE tenant_id = ?", (tenant_id,)).fetchone()
        return dict(row) if row else None


def set_password(tenant_id: str, password_hash: str) -> None:
    with _platform_connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE tenant_id = ?", (password_hash, tenant_id))


# --- Two-step login: a code from an app on the phone, after the password ---

def two_step(tenant_id: str) -> dict | None:
    with _platform_connect() as conn:
        row = conn.execute("SELECT * FROM two_step WHERE tenant_id = ?", (tenant_id,)).fetchone()
    return {**dict(row), "recovery": json.loads(row["recovery"])} if row else None


def two_step_begin(tenant_id: str, secret: str) -> None:
    """A new secret, not asked for at login until two_step_on. One already on is never replaced."""
    with _platform_connect() as conn:
        conn.execute("INSERT INTO two_step (tenant_id, secret) VALUES (?, ?) ON CONFLICT(tenant_id) "
                     "DO UPDATE SET secret = excluded.secret, last_step = 0 WHERE is_on = 0", (tenant_id, secret))


def two_step_on(tenant_id: str, recovery_hashes: list[str]) -> None:
    with _platform_connect() as conn:
        conn.execute("UPDATE two_step SET is_on = 1, recovery = ? WHERE tenant_id = ?", (json.dumps(recovery_hashes), tenant_id))


def two_step_off(tenant_id: str) -> bool:
    with _platform_connect() as conn:
        return bool(conn.execute("DELETE FROM two_step WHERE tenant_id = ?", (tenant_id,)).rowcount)


def two_step_use(tenant_id: str, step: int) -> bool:
    """Mark a code as used. False if it, or a newer one, was used before: a code works once."""
    with _platform_connect() as conn:
        return bool(conn.execute("UPDATE two_step SET last_step = ? WHERE tenant_id = ? AND last_step < ?",
                                 (step, tenant_id, step)).rowcount)


def two_step_use_recovery(tenant_id: str, code_hash: str) -> bool:
    with _platform_connect() as conn:
        conn.execute("BEGIN IMMEDIATE")  # two logins at once must not both use it
        row = conn.execute("SELECT recovery FROM two_step WHERE tenant_id = ?", (tenant_id,)).fetchone()
        left = json.loads(row["recovery"]) if row else []
        if code_hash not in left:
            return False
        left.remove(code_hash)
        conn.execute("UPDATE two_step SET recovery = ? WHERE tenant_id = ?", (json.dumps(left), tenant_id))
        return True


def email_exists(email: str) -> bool:
    with _platform_connect() as conn:
        return bool(conn.execute("SELECT 1 FROM users WHERE email = ?", (email.strip().lower(),)).fetchone())


def username_exists(username: str) -> bool:
    with _platform_connect() as conn:
        return bool(conn.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)).fetchone())


def set_user_verified(tenant_id: str) -> None:
    with _platform_connect() as conn:
        conn.execute("UPDATE users SET verified = 1 WHERE tenant_id = ?", (tenant_id,))


def tenant_exists(tenant_id: str) -> bool:
    """True for the owner ('default') or a real registered business. Used to
    reject inbound WhatsApp tagged with an unknown tenant (no silent fallback
    to the owner's DB)."""
    t = (tenant_id or "").strip()
    if not t:
        return False
    if t == "default":
        return True
    with _platform_connect() as conn:
        return conn.execute(
            "SELECT 1 FROM users WHERE tenant_id = ? LIMIT 1", (t,)
        ).fetchone() is not None


def _usage_day() -> str:
    """Today in IST (business is India-based); resets at IST midnight. No tzdata needed."""
    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date().isoformat()


def store_email_otp(email: str, code_hash: str, expires_at: int) -> None:
    """Store (replacing any previous) a pending signup OTP for this email."""
    email = email.strip().lower()
    with _platform_connect() as conn:
        conn.execute("DELETE FROM email_otps WHERE email = ?", (email,))
        conn.execute(
            "INSERT INTO email_otps (email, code_hash, expires_at, attempts) VALUES (?, ?, ?, 0)",
            (email, code_hash, int(expires_at)),
        )


def get_email_otp(email: str) -> dict | None:
    with _platform_connect() as conn:
        row = conn.execute("SELECT * FROM email_otps WHERE email = ?", (email.strip().lower(),)).fetchone()
        return dict(row) if row else None


def bump_email_otp_attempt(email: str) -> int:
    email = email.strip().lower()
    with _platform_connect() as conn:
        conn.execute("UPDATE email_otps SET attempts = attempts + 1 WHERE email = ?", (email,))
        row = conn.execute("SELECT attempts FROM email_otps WHERE email = ?", (email,)).fetchone()
        return row["attempts"] if row else 0


def delete_email_otp(email: str) -> None:
    with _platform_connect() as conn:
        conn.execute("DELETE FROM email_otps WHERE email = ?", (email.strip().lower(),))


def mark_user_verified_by_email(email: str) -> str | None:
    """Set verified=1 for the user with this email; return their tenant_id, or None."""
    email = email.strip().lower()
    with _platform_connect() as conn:
        row = conn.execute("SELECT tenant_id FROM users WHERE email = ?", (email,)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE users SET verified = 1 WHERE email = ?", (email,))
        return str(row["tenant_id"])


def phone_line(tenant_id: str) -> dict:
    """The shop's own number, and the number bought for it that its calls are forwarded to."""
    with _platform_connect() as conn:
        r = conn.execute("SELECT own_number, number FROM phone_lines WHERE tenant_id = ?", (tenant_id,)).fetchone()
    return {"ownNumber": r["own_number"], "number": r["number"] or ""} if r else {"ownNumber": "", "number": ""}


def phone_lines() -> list[dict]:
    with _platform_connect() as conn:
        names = _tenant_names(conn)
        rows = conn.execute("SELECT * FROM phone_lines ORDER BY number IS NOT NULL, rowid").fetchall()
    return [{"tenantId": r["tenant_id"], "name": names.get(r["tenant_id"], r["tenant_id"]),
             "ownNumber": r["own_number"], "number": r["number"] or ""} for r in rows]


def set_own_number(tenant_id: str, own_number: str) -> None:
    with _platform_connect() as conn:
        conn.execute("INSERT INTO phone_lines (tenant_id, own_number) VALUES (?, ?) "
                     "ON CONFLICT(tenant_id) DO UPDATE SET own_number = excluded.own_number", (tenant_id, own_number))


def assign_phone_number(tenant_id: str, number: str) -> None:
    """Give a shop the number bought for it; "" takes it back. ValueError if another shop has it."""
    with _platform_connect() as conn:
        taken = conn.execute("SELECT 1 FROM phone_lines WHERE number = ? AND tenant_id != ?",
                             (number, tenant_id)).fetchone()
        if taken:
            raise ValueError("Ye number pehle se kisi aur dukaan ke paas hai.")
        conn.execute("INSERT INTO phone_lines (tenant_id, number) VALUES (?, ?) "
                     "ON CONFLICT(tenant_id) DO UPDATE SET number = excluded.number", (tenant_id, number or None))


def business_for_number(number: str) -> str | None:
    """Whose calls arrive on this bought number."""
    with _platform_connect() as conn:
        r = conn.execute("SELECT tenant_id FROM phone_lines WHERE number = ?", (number,)).fetchone()
    return r["tenant_id"] if r else None


# --- Credits: what a shop may spend in a month (central DB, cross-tenant) ---
CREDITS_PER_MINUTE = 5  # of a call: listening, answers and voice together cost about Rs 2 a minute
CREDITS_PER_REPLY = 1
CHARGED_KINDS = ("call", "minutes", "reply", "voice")  # older rows of opened pages carry a 1 that costs nothing
_CHARGED = f"kind IN {CHARGED_KINDS}"
_IST_DAY = "date(ts, '+330 minutes')"
# Until the owner saves their own in the admin panel. Packs are shown to shops only once payments work.
DEFAULT_PLANS = {"freeCredits": 200, "packs": [
    {"name": "Starter", "inr": 299, "credits": 300},
    {"name": "Dukaan", "inr": 799, "credits": 900},
    {"name": "Business", "inr": 1999, "credits": 2500},
]}


def _ist_midnight(day: str) -> str:
    return datetime.fromisoformat(f"{day}T00:00:00+05:30").astimezone(timezone.utc).isoformat()


def _plans(conn) -> dict:
    row = conn.execute("SELECT value FROM platform_settings WHERE key = 'plans'").fetchone()
    return json.loads(row["value"]) if row else DEFAULT_PLANS


def plans() -> dict:
    with _platform_connect() as conn:
        return _plans(conn)


def set_plans(new: dict) -> None:
    with _platform_connect() as conn:
        conn.execute("INSERT INTO platform_settings (key, value) VALUES ('plans', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(new),))


def _account(tenant_id: str, row, used: int, free: int) -> dict:
    """Credits of one business. None = no limit: the main owner pays for the AI already."""
    if tenant_id == "default":
        return {"credits": used, "limit": None, "customLimit": False, "bought": 0, "left": None}
    own, bought = (row["monthly_limit"], row["bought"]) if row else (None, 0)
    limit = free if own is None else own
    return {"credits": used, "limit": limit, "customLimit": own is not None, "bought": bought,
            "left": max(0, limit - used) + bought}


def _credits(conn, tenant_id: str) -> dict:
    row = conn.execute("SELECT * FROM accounts WHERE tenant_id = ?", (tenant_id,)).fetchone()
    used = conn.execute(f"SELECT COALESCE(SUM(credits), 0) FROM usage_by_day WHERE tenant_id = ? AND day >= ? AND {_CHARGED}",
                        (tenant_id, _usage_day()[:8] + "01")).fetchone()[0]
    return _account(tenant_id, row, used, _plans(conn)["freeCredits"])


def credits(tenant_id: str) -> dict:
    with _platform_connect() as conn:
        return _credits(conn, tenant_id)


def has_credits(tenant_id: str) -> bool:
    return tenant_id == "default" or credits(tenant_id)["left"] > 0


def change_credits(tenant_id: str, change: dict) -> None:
    """{"limit": a month's free credits, None = everybody's} and/or {"add": bought credits, negative takes away}."""
    with _platform_connect() as conn:
        conn.execute("INSERT OR IGNORE INTO accounts (tenant_id) VALUES (?)", (tenant_id,))
        if "limit" in change:
            conn.execute("UPDATE accounts SET monthly_limit = ? WHERE tenant_id = ?", (change["limit"], tenant_id))
        if change.get("add"):
            conn.execute("UPDATE accounts SET bought = MAX(0, bought + ?) WHERE tenant_id = ?", (change["add"], tenant_id))


ENGINE_PARTS = ("llm", "tts", "stt")


def set_engine(tenant_id: str, engine: dict) -> None:
    """The models the owner picked for one business; "" = the fastest. Kept twice: with the business,
    where a call reads it, and centrally, so the admin panel need not open every business's database."""
    with business(tenant_id):
        for part in ENGINE_PARTS:
            set_setting(f"engine_{part}", engine[part])
    with _platform_connect() as conn:
        conn.execute("INSERT INTO accounts (tenant_id, engine) VALUES (?, ?) "
                     "ON CONFLICT(tenant_id) DO UPDATE SET engine = excluded.engine", (tenant_id, json.dumps(engine)))


def engine(part: str) -> str:
    """The model the owner picked for the active business; "" = the fastest."""
    try:
        return get_setting(f"engine_{part}")
    except _dbdriver.Error:  # asked before the database exists
        return ""


def add_order(order_id: str, tenant_id: str, inr: int, credits_: int) -> bool:
    """False if this order is already there, whoever made it."""
    with _platform_connect() as conn:
        return bool(conn.execute(
            "INSERT OR IGNORE INTO payments (order_id, tenant_id, inr, credits, created_at) VALUES (?, ?, ?, ?, ?)",
            (order_id, tenant_id, inr, credits_, datetime.now(timezone.utc).isoformat())).rowcount)


UPI = "upi-"  # an order paid by the owner's QR code: this and the payment's UTR number


def upi_claims() -> list[dict]:
    """QR payments that shops say they made and the owner has not looked for yet, oldest first."""
    with _platform_connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM payments WHERE paid_at IS NULL AND order_id LIKE ? ORDER BY created_at", (UPI + "%",))]


def drop_order(order_id: str) -> bool:
    """Forget an order no money came for, so its number can be entered again. A paid one stays."""
    with _platform_connect() as conn:
        return bool(conn.execute("DELETE FROM payments WHERE order_id = ? AND paid_at IS NULL", (order_id,)).rowcount)


def orders(tenant_id: str) -> list[dict]:
    with _platform_connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM payments WHERE tenant_id = ? ORDER BY created_at DESC LIMIT 100", (tenant_id,))]


def order_paid(order_id: str, payment_id: str) -> bool:
    """Give the credits of a paid order. False if they were given before: asking twice never pays twice."""
    with _platform_connect() as conn:
        first = conn.execute("UPDATE payments SET payment_id = ?, paid_at = ? WHERE order_id = ? AND paid_at IS NULL",
                             (payment_id, datetime.now(timezone.utc).isoformat(), order_id)).rowcount
        if first:
            conn.execute("INSERT INTO accounts (tenant_id, bought) SELECT tenant_id, credits FROM payments WHERE order_id = ? "
                         "ON CONFLICT(tenant_id) DO UPDATE SET bought = bought + excluded.bought", (order_id,))
        return bool(first)


# --- Usage tracking + admin rollup (central DB, cross-tenant) ------------

def record_usage_event(tenant_id: str, kind: str, feature: str, credits: int = 0, device: str = "") -> None:
    """Log one usage event for a business (keyed by its real tenant_id). Never raises: the user's work comes first."""
    tenant_id = (tenant_id or "default").strip() or "default"
    feature = ((feature or kind).strip()[:60]) or kind
    try:
        with _platform_connect() as conn:
            conn.execute(
                "INSERT INTO usage_events (tenant_id, kind, feature, credits, ts, device) VALUES (?,?,?,?,?,?)",
                (tenant_id, kind, feature, credits, datetime.now(timezone.utc).isoformat(), device),
            )
            if credits and kind in CHARGED_KINDS and tenant_id != "default":
                now = _credits(conn, tenant_id)  # this event is already in it
                if (over := now["credits"] - now["limit"]) > 0:  # the month's free ones are gone: use bought ones
                    conn.execute("UPDATE accounts SET bought = MAX(0, bought - ?) WHERE tenant_id = ?",
                                 (min(over, credits), tenant_id))
    except _dbdriver.Error as e:
        log.warning("usage event not saved: %s", e)


def books() -> list[str]:
    """Compare what two places say about the same thing in the last 7 days. Returns what does not agree."""
    now, wrong = datetime.now(timezone.utc), []
    first = (now + timedelta(minutes=330) - timedelta(days=6)).strftime("%Y-%m-%d")
    since = _ist_midnight(first)
    calls_since = max(since, "2026-12-26")  # calls were free before
    with _platform_connect() as conn:
        conn.execute("BEGIN")  # both lists as they are at one moment
        log_, counted = ({tuple(r) for r in conn.execute(ask, (start,))} for ask, start in (
            (f"SELECT tenant_id, {_IST_DAY}, kind, COUNT(*), SUM(credits) FROM usage_events WHERE ts >= ? GROUP BY 1, 2, 3", since),
            ("SELECT tenant_id, day, kind, n, credits FROM usage_by_day WHERE n > 0 AND day >= ?", first)))
        charged = {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(
            "SELECT tenant_id, kind, COUNT(*), SUM(credits) FROM usage_events WHERE kind IN ('call', 'minutes') AND ts >= ? GROUP BY 1, 2", (calls_since,))}
        shops = {r[0] for r in conn.execute("SELECT tenant_id FROM users WHERE tenant_id != 'default'")}
    if differ := len({row[:3] for row in log_ ^ counted}):
        wrong.append(f"Kharch ki list aur roz ka jod {differ} jagah alag hai")
    have = set(tenant_ids())
    if lost := len(shops - have):
        wrong.append(f"{lost} dukaan ka data file nahi mila")
    for shop in sorted(shops & have):
        with business(shop), connect() as conn:
            calls, minutes = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM((duration_sec + 59) / 60), 0) FROM calls WHERE status = 'ended' AND started_at >= ? "
                "AND (id LIKE 'WEB-%' OR id LIKE 'TEL-%')", (calls_since,)).fetchone()  # other calls run at Vapi, at its price
            bills = conn.execute("SELECT COUNT(*) FROM bills b WHERE EXISTS (SELECT 1 FROM bill_items WHERE bill_id = b.id) AND "
                                 "ABS(total - (SELECT SUM(amount) FROM bill_items WHERE bill_id = b.id)) > 0.01").fetchone()[0]
        (paid, first_minutes), (_, more) = charged.get((shop, "call"), (0, 0)), charged.get((shop, "minutes"), (0, 0))
        # A deleted call leaves more charges than calls: fine. A minute per call is lost or won by rounding.
        if calls > paid or (minutes - calls) * CREDITS_PER_MINUTE > first_minutes + more:
            wrong.append(f"{shop}: {calls} call ({minutes} minute), par credits {first_minutes + more} hi kate")
        if bills:
            wrong.append(f"{shop}: {bills} bill ka total uske saamaan se alag hai")
    return wrong


def activity_log(tenant_id: str, rows: int = 100) -> list[dict]:
    """Who did what in one business, newest first: logins, changes, and what the owner of the site changed."""
    with _platform_connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, kind, feature AS did, COALESCE(device, '') AS device, ts FROM usage_events "
            "WHERE tenant_id = ? AND kind IN ('action', 'account', 'admin') ORDER BY ts DESC LIMIT ?", (tenant_id, rows))]


ARCHIVE_AFTER_DAYS = 100  # the admin report looks back 90


def _archive_path() -> str:
    return os.path.join(os.path.dirname(PLATFORM_DB_PATH) or ".", "archive.db")


def archive_old() -> int:
    """Move old website visits into archive.db and forget logins and codes that ended long ago. Returns the visits moved.

    Calls, chats, bills and contacts belong to the shops and are never touched here.
    """
    now = datetime.now(timezone.utc)
    old = "FROM main.usage_events WHERE kind IN ('visit', 'source') AND ts < ?"
    columns = "id, tenant_id, kind, feature, credits, ts, device"
    conn = _open(PLATFORM_DB_PATH, timeout=10, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("ATTACH DATABASE ? AS archive", (_archive_path(),))  # opens with the same key
        conn.execute("CREATE TABLE IF NOT EXISTS archive.usage_events (id INTEGER PRIMARY KEY, tenant_id TEXT, kind TEXT, "
                     "feature TEXT, credits INTEGER, ts TEXT, device TEXT)")
        before = (now - timedelta(days=ARCHIVE_AFTER_DAYS)).isoformat()
        # Copied and saved first, removed after: a power cut in between loses nothing.
        conn.execute(f"INSERT OR IGNORE INTO archive.usage_events ({columns}) SELECT {columns} {old}", (before,))
        moved = conn.execute(f"DELETE {old} AND id IN (SELECT id FROM archive.usage_events)", (before,)).rowcount
        conn.execute("DELETE FROM main.usage_by_day WHERE kind IN ('visit', 'source') AND day < date(?, '+330 minutes')", (before,))
        month_ago = int(now.timestamp()) - 30 * 86400
        conn.execute("DELETE FROM main.auth_sessions WHERE MIN(expires_at, COALESCE(revoked_at, expires_at)) < ?", (month_ago,))
        conn.execute("DELETE FROM main.email_otps WHERE expires_at < ?", (month_ago,))
        return moved
    finally:
        conn.close()


# shortcut: stops counting new visitors at this many a day, so a flood cannot fill the disk; raise it with real traffic
VISITORS_PER_DAY = 5000
INSIDE = "Login karke andar aaye"  # the last "page" of a visitor who did not turn back


def record_visit(visitor: str, page: str, source: str = "") -> None:
    """Log a page opened by someone who may have no login: one row per visitor, page and day, with the
    last time, so the newest row is where they left. `source` is where they came from. Never raises."""
    who, now = f"visitor:{_usage_day()}:{visitor}", datetime.now(timezone.utc).isoformat()
    try:
        with _platform_connect() as conn:
            known = [r["feature"] for r in conn.execute(
                "SELECT feature FROM usage_events WHERE tenant_id = ? AND kind = 'visit'", (who,))]
            if page in known:
                conn.execute("UPDATE usage_events SET ts = ? WHERE tenant_id = ? AND kind = 'visit' AND feature = ?",
                             (now, who, page))
                return
            if not known and _visitors(conn, f"visitor:{_usage_day()}:") >= VISITORS_PER_DAY:
                return
            rows = [(who, "visit", page, now)] + ([(who, "source", source, now)] if source and not known else [])
            conn.executemany("INSERT INTO usage_events (tenant_id, kind, feature, credits, ts) VALUES (?, ?, ?, 0, ?)", rows)
    except _dbdriver.Error as e:
        log.warning("visit not saved: %s", e)


def _visitors(conn, prefix: str) -> int:
    return conn.execute("SELECT COUNT(DISTINCT tenant_id) FROM usage_events WHERE tenant_id GLOB ?",
                        (prefix + "*",)).fetchone()[0]


def _tenant_names(conn) -> dict:
    names = {r["tenant_id"]: r["username"] for r in conn.execute("SELECT tenant_id, username FROM users")}
    names.setdefault("default", "Owner (you)")
    return names


def _daily(conn, days: int, tenant_id: str = "") -> list[dict]:
    """One row per day in India, oldest first, days without anything included."""
    today = datetime.fromisoformat(_usage_day())
    keys = ("visitors", "signups", "active", "calls", "replies", "credits", "paidInr")
    rows = {day: {"day": day, **dict.fromkeys(keys, 0)}
            for day in ((today - timedelta(days=i)).date().isoformat() for i in range(days - 1, -1, -1))}
    first = next(iter(rows))
    since = _ist_midnight(first)
    mine, who = (" AND tenant_id = ?", (tenant_id,)) if tenant_id else ("", ())

    def fill(sql: str, *args) -> None:
        for r in conn.execute(sql, args):
            if r["day"] in rows:
                rows[r["day"]].update({k: r[k] or 0 for k in r.keys() if k != "day"})

    fill("SELECT day, COUNT(DISTINCT NULLIF(tenant_id, 'default')) AS active, SUM(n * (kind = 'call')) AS calls, "
         f"SUM(n * (kind = 'reply')) AS replies, SUM(CASE WHEN {_CHARGED} THEN credits ELSE 0 END) AS credits "
         f"FROM usage_by_day WHERE kind NOT IN ('visit', 'source', 'admin') AND n > 0 AND day >= ?{mine} GROUP BY day", first, *who)
    fill(f"SELECT {_IST_DAY.replace('ts', 'paid_at')} AS day, SUM(inr) AS paidInr FROM payments "
         f"WHERE paid_at >= ?{mine} GROUP BY day", since, *who)
    if not tenant_id:
        fill("SELECT substr(tenant_id, 9, 10) AS day, COUNT(DISTINCT tenant_id) AS visitors FROM usage_by_day "
             "WHERE kind = 'visit' AND n > 0 AND day >= ? GROUP BY 1", first)
        fill(f"SELECT {_IST_DAY.replace('ts', 'created_at')} AS day, COUNT(*) AS signups FROM users "
             "WHERE created_at >= ? AND tenant_id != 'default' GROUP BY day", since)
    return list(rows.values())


def admin_overview(days: int = 30, recent_rows: int = 40) -> dict:
    """Everything the owner's admin panel shows: traffic, where people turn back, credits and money per business."""
    days = max(1, min(int(days or 30), 365))
    with _platform_connect() as conn:
        names, plan = _tenant_names(conn), _plans(conn)
        daily = _daily(conn, days)
        since, month = _ist_midnight(daily[0]["day"]), _usage_day()[:8] + "01"

        def rows(sql: str, *args) -> dict:
            return {r["tenant_id"]: r for r in conn.execute(sql, args)}

        def top(sql: str) -> list[dict]:
            return [dict(r) for r in conn.execute(sql, (since,))]

        people = rows("SELECT tenant_id, verified, created_at FROM users")
        seen = rows("SELECT tenant_id, MAX(ts) AS ts FROM usage_events WHERE kind NOT IN ('visit', 'source', 'admin') GROUP BY tenant_id")
        page = rows("SELECT tenant_id, feature, MAX(ts) FROM usage_events WHERE kind = 'feature' GROUP BY tenant_id")
        did = rows("SELECT tenant_id, SUM(n * (kind = 'call')) AS calls, SUM(n * (kind = 'reply')) AS replies FROM usage_by_day "
                   "WHERE kind IN ('call', 'reply') AND n > 0 AND day >= ? GROUP BY tenant_id", daily[0]["day"])
        used = rows(f"SELECT tenant_id, SUM(credits) AS n FROM usage_by_day WHERE {_CHARGED} AND day >= ? GROUP BY tenant_id", month)
        paid = rows("SELECT tenant_id, SUM(inr) AS inr FROM payments WHERE paid_at >= ? GROUP BY tenant_id", since)
        account = rows("SELECT * FROM accounts")
        numbers = rows("SELECT tenant_id, number FROM phone_lines WHERE number IS NOT NULL")
        locked = rows("SELECT tenant_id FROM two_step WHERE is_on = 1")
        opened = conn.execute("SELECT COUNT(DISTINCT tenant_id) FROM usage_events WHERE kind = 'visit' AND ts >= ? "
                              "AND feature IN ('Login page', 'App khola', ?)", (since, INSIDE)).fetchone()[0]
        exits = [dict(r) for r in conn.execute(
            "SELECT feature AS page, COUNT(*) AS n FROM (SELECT feature, MAX(ts) FROM usage_events "
            "WHERE kind = 'visit' AND ts >= ? GROUP BY tenant_id) WHERE feature != ? GROUP BY feature ORDER BY n DESC",
            (since, INSIDE))]
        sources = top("SELECT feature AS source, COUNT(*) AS n FROM usage_events WHERE kind = 'source' AND ts >= ? "
                      "GROUP BY feature ORDER BY n DESC LIMIT 15")
        pages = top("SELECT feature AS page, COUNT(*) AS n FROM usage_events WHERE kind = 'feature' AND ts >= ? "
                    "GROUP BY feature ORDER BY n DESC LIMIT 15")
        recent = conn.execute("SELECT tenant_id, kind, feature, credits, ts FROM usage_events WHERE kind != 'source' "
                              "ORDER BY ts DESC LIMIT ?", (recent_rows,)).fetchall()

    users = []
    for t in {"default": None, **people, **seen}:
        info, own = people.get(t), account.get(t)
        users.append({
            "id": t, "name": names.get(t, t), "joined": info["created_at"] if info else None,
            "verified": bool(info["verified"]) if info else True,
            "lastSeen": seen[t]["ts"] if t in seen else None, "lastPage": page[t]["feature"] if t in page else "",
            "calls": did[t]["calls"] if t in did else 0, "replies": did[t]["replies"] if t in did else 0,
            "paidInr": paid[t]["inr"] if t in paid else 0, "number": numbers[t]["number"] if t in numbers else "",
            "twoStep": t in locked,
            "engine": {**dict.fromkeys(ENGINE_PARTS, ""), **json.loads(own["engine"] if own else "{}")},
            **_account(t, own, used[t]["n"] if t in used else 0, plan["freeCredits"]),
        })
    users.sort(key=lambda u: (u["lastSeen"] or "", u["joined"] or ""), reverse=True)
    new = [t for t, r in people.items() if t != "default" and r["created_at"] >= since]
    total = lambda key: sum(d[key] for d in daily)
    return {
        "days": days, "daily": daily, "users": users, "exits": exits, "sources": sources, "topPages": pages,
        "totals": {"users": len(users) - 1, "newUsers": len(new),  # the owner is not a user
                   "activeUsers": sum(t != "default" and r["ts"] >= since for t, r in seen.items()),
                   "visitors": total("visitors"), "visitorsToday": daily[-1]["visitors"], "credits": total("credits"),
                   "calls": total("calls"), "replies": total("replies"), "paidInr": total("paidInr"), "payingUsers": len(paid)},
        "funnel": [{"label": label, "n": n} for label, n in (
            ("Website par aaye", total("visitors")), ("App ya login page khola", opened), ("Account banaya", len(new)),
            ("Email verify kiya", sum(bool(people[t]["verified"]) for t in new)),
            ("Call ya jawab chalaya", sum(t in did for t in new)), ("Paise diye", sum(t in paid for t in new)))],
        "recent": [{"name": "Visitor" if r["kind"] == "visit" else names.get(r["tenant_id"], r["tenant_id"]),
                    "feature": r["feature"], "credits": r["credits"], "ts": r["ts"]} for r in recent],
        "plans": plan,
    }


STORED = {
    "Calls": "calls", "WhatsApp chats": "conversations", "WhatsApp messages": "messages", "Contacts": "contacts",
    "Bookings": "bookings", "Bills": "bills", "Stock ki cheezein": "stock", "Agents": "agents",
    "Agent ki jaankari": "kb_docs", "Campaigns": "campaigns", "Awaaz ki files": "cloned_audios",
    "Seekhe hue jawab": "learned_answers",
}


def admin_user_history(tenant_id: str, rows: int = 200) -> dict | None:
    """One business for the owner's admin panel: pages opened, how much is stored, the newest events.

    Counts only: its email, and what its customers said or wrote, stay in the business's own login.
    """
    with _platform_connect() as conn:
        user = conn.execute("SELECT username, verified, created_at FROM users WHERE tenant_id = ?",
                            (tenant_id,)).fetchone()
        if not user and tenant_id != "default":
            return None
        pages = conn.execute("SELECT feature, COUNT(*) AS n FROM usage_events WHERE tenant_id = ? AND kind = 'feature' "
                             "GROUP BY feature ORDER BY n DESC", (tenant_id,)).fetchall()
        events = conn.execute("SELECT id, kind, feature, ts FROM usage_events WHERE tenant_id = ? "
                              "ORDER BY ts DESC LIMIT ?", (tenant_id, rows)).fetchall()
        paid = conn.execute("SELECT inr, credits, 'paid' AS status, paid_at AS ts FROM payments WHERE tenant_id = ? "
                            "AND paid_at IS NOT NULL ORDER BY paid_at DESC", (tenant_id,)).fetchall()
        daily = _daily(conn, 30, tenant_id)
    stored = []
    if tenant_id == "default" or os.path.exists(tenant_db_path(tenant_id)):
        with business(tenant_id), connect() as conn:
            stored = [{"label": label, "count": conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]}
                      for label, table in STORED.items()]
    return {
        "name": user["username"] if user else "Owner (you)",
        "verified": bool(user["verified"]) if user else True, "joined": user["created_at"] if user else None,
        "pages": [dict(r) for r in pages], "stored": stored, "events": [dict(r) for r in events],
        "daily": [{k: d[k] for k in ("day", "credits", "calls", "replies")} for d in daily],
        "payments": [dict(r) for r in paid],
    }


SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id             TEXT PRIMARY KEY,
    vapi_call_id   TEXT UNIQUE,
    name           TEXT NOT NULL DEFAULT 'Unknown',
    phone          TEXT NOT NULL,
    language       TEXT NOT NULL DEFAULT 'Hindi',
    intent         TEXT NOT NULL DEFAULT 'General enquiry',
    agent_id       INTEGER,
    duration_sec   INTEGER NOT NULL DEFAULT 0,
    outcome        TEXT NOT NULL DEFAULT 'Answered',
    status         TEXT NOT NULL DEFAULT 'ended',
    transcript     TEXT,
    recording_url  TEXT,
    tenant_id      TEXT NOT NULL DEFAULT 'default',
    started_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    phone      TEXT NOT NULL UNIQUE,
    language   TEXT NOT NULL DEFAULT 'Hindi',
    auto_reply INTEGER NOT NULL DEFAULT 1,
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    sender          TEXT NOT NULL CHECK (sender IN ('us', 'them', 'owner')),
    kind            TEXT NOT NULL CHECK (kind IN ('text', 'voice')),
    body            TEXT NOT NULL,
    seconds         INTEGER,
    read            INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    needs_reply     INTEGER NOT NULL DEFAULT 0,
    wa_id           TEXT UNIQUE,
    created_at      TEXT NOT NULL,
    reply_status    TEXT DEFAULT NULL,
    imported        INTEGER NOT NULL DEFAULT 0,
    origin          TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS contact_styles (
    tenant_id        TEXT NOT NULL DEFAULT 'default',
    phone            TEXT NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 1,
    status           TEXT NOT NULL DEFAULT 'pending',
    relationship     TEXT NOT NULL DEFAULT 'unknown',
    formality        TEXT NOT NULL DEFAULT 'neutral',
    address_form     TEXT NOT NULL DEFAULT '',
    language_mix     TEXT NOT NULL DEFAULT '',
    length_style     TEXT NOT NULL DEFAULT 'short',
    emoji_habit      TEXT NOT NULL DEFAULT 'none',
    slang_phrases    TEXT NOT NULL DEFAULT '[]',
    style_summary    TEXT NOT NULL DEFAULT '',
    example_phrases  TEXT NOT NULL DEFAULT '[]',
    manual_override  TEXT NOT NULL DEFAULT '',
    locked           INTEGER NOT NULL DEFAULT 0,
    source_msg_count INTEGER NOT NULL DEFAULT 0,
    last_msg_id      INTEGER NOT NULL DEFAULT 0,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (tenant_id, phone)
);


CREATE TABLE IF NOT EXISTS cloned_audios (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    clone_id    TEXT NOT NULL,
    text        TEXT NOT NULL,
    filename    TEXT NOT NULL,
    filepath    TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    prompt     TEXT NOT NULL,
    greeting   TEXT NOT NULL,
    language   TEXT NOT NULL DEFAULT 'Hindi',
    voice_id   TEXT,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT,
    phone        TEXT NOT NULL UNIQUE,
    email        TEXT,
    status       TEXT NOT NULL DEFAULT 'New',
    notes        TEXT,
    tenant_id    TEXT NOT NULL DEFAULT 'default',
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaigns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    agent_id   INTEGER REFERENCES agents(id),
    status     TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaign_targets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
    name        TEXT,
    phone       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    call_id     TEXT,
    error       TEXT
);

CREATE INDEX IF NOT EXISTS idx_targets_campaign ON campaign_targets(campaign_id, status);

CREATE TABLE IF NOT EXISTS opt_outs (
    phone       TEXT PRIMARY KEY,
    reason      TEXT NOT NULL DEFAULT 'user_requested',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_opt_outs_phone ON opt_outs(phone);
CREATE INDEX IF NOT EXISTS idx_contacts_seen    ON contacts(last_seen_at);

CREATE INDEX IF NOT EXISTS idx_calls_started  ON calls(started_at);
CREATE INDEX IF NOT EXISTS idx_msgs_conv      ON messages(conversation_id, created_at);

-- Knowledge base: uploaded reference files the agent answers from. agent_id
-- NULL means the document applies to every agent.
CREATE TABLE IF NOT EXISTS kb_docs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id   INTEGER,
    filename   TEXT NOT NULL,
    chunks     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_chunks (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id   INTEGER NOT NULL REFERENCES kb_docs(id) ON DELETE CASCADE,
    agent_id INTEGER,
    text     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_agent ON kb_chunks(agent_id);

-- Bookings the agent actually recorded mid-conversation via a tool call. This
-- is the difference between "we'll confirm shortly" and a real entry a human
-- can act on. status: new | confirmed | cancelled.
CREATE TABLE IF NOT EXISTS bookings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    phone      TEXT,
    name       TEXT,
    item       TEXT NOT NULL,
    when_text  TEXT,
    notes      TEXT,
    channel    TEXT NOT NULL DEFAULT 'call',
    status     TEXT NOT NULL DEFAULT 'new',
    escalated  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bookings_created ON bookings(created_at);

-- Adaptive learning: Q&A pairs the agent extracts from real conversations.
-- Owner approves before they influence future replies.
CREATE TABLE IF NOT EXISTS learned_answers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    INTEGER REFERENCES agents(id),
    question    TEXT NOT NULL,
    answer      TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'conversation',
    confidence  REAL NOT NULL DEFAULT 0.5,
    status      TEXT NOT NULL DEFAULT 'pending',
    use_count   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    approved_at TEXT
);
-- Evals: scripted or simulated test conversations run against an agent, each
-- judged against a rubric. Runs are dry — tools describe, never write.
CREATE TABLE IF NOT EXISTS eval_cases (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    agent_id   INTEGER REFERENCES agents(id),
    mode       TEXT NOT NULL DEFAULT 'script' CHECK (mode IN ('script', 'simulate')),
    turns      TEXT,              -- script: caller lines, one per line
    persona    TEXT,              -- simulate: who the AI caller is and what they want
    max_turns  INTEGER NOT NULL DEFAULT 4,
    rubric     TEXT NOT NULL,     -- what a pass looks like, judged by the model
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL REFERENCES eval_cases(id),
    passed     INTEGER NOT NULL,
    reason     TEXT,
    transcript TEXT,
    tools      TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eval_runs_case ON eval_runs(case_id, id);
CREATE INDEX IF NOT EXISTS idx_learned_agent  ON learned_answers(agent_id, status);
CREATE INDEX IF NOT EXISTS idx_learned_status ON learned_answers(status);

-- Stock inventory — items the business sells or tracks.
CREATE TABLE IF NOT EXISTS stock (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    INTEGER,
    name        TEXT NOT NULL,
    category    TEXT,
    quantity    REAL NOT NULL DEFAULT 0,
    unit        TEXT NOT NULL DEFAULT 'pcs',
    rate        REAL NOT NULL DEFAULT 0,
    gst_percent REAL NOT NULL DEFAULT 0,
    min_stock   REAL NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stock_name ON stock(name);

-- Every stock movement — in, out, or manual adjustment.
CREATE TABLE IF NOT EXISTS stock_entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id    INTEGER NOT NULL REFERENCES stock(id),
    entry_type  TEXT NOT NULL CHECK (entry_type IN ('in', 'out', 'adjust')),
    quantity    REAL NOT NULL,
    notes       TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stock_entries_stock ON stock_entries(stock_id);

-- Bills generated during voice conversations or manually.
CREATE TABLE IF NOT EXISTS bills (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_number     TEXT NOT NULL UNIQUE,
    customer_name   TEXT,
    customer_phone  TEXT,
    agent_id        INTEGER,
    channel         TEXT NOT NULL DEFAULT 'call',
    subtotal        REAL NOT NULL DEFAULT 0,
    gst_total       REAL NOT NULL DEFAULT 0,
    total           REAL NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'draft',
    notes           TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bills_created ON bills(created_at);

-- Line items on a bill.
CREATE TABLE IF NOT EXISTS bill_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id     INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    stock_id    INTEGER,
    item_name   TEXT NOT NULL,
    quantity    REAL NOT NULL DEFAULT 1,
    rate        REAL NOT NULL,
    gst_percent REAL NOT NULL DEFAULT 0,
    amount      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bill_items_bill ON bill_items(bill_id);

-- What the shop photographed or uploaded (bill_paper.py): its empty bill, on which new bills are written, and old bills.
CREATE TABLE IF NOT EXISTS bill_files (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('blank', 'old')),
    name        TEXT NOT NULL,
    mime        TEXT NOT NULL,
    data        BLOB NOT NULL,
    width       INTEGER NOT NULL,
    height      INTEGER NOT NULL,
    layout      TEXT,              -- blank only: JSON, where each thing is written
    created_at  TEXT NOT NULL
);

-- Web Push subscriptions — the browser sends its PushSubscription object.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint         TEXT PRIMARY KEY,
    subscription_json TEXT NOT NULL,
    created_at       TEXT NOT NULL
);

-- Scheduled / queued background jobs. Atomic claiming:
--   UPDATE ... WHERE status='pending' AND run_at<=now LIMIT 1
-- makes this safe even if two processes read the table at the same moment.
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type   TEXT NOT NULL,
    payload    TEXT NOT NULL DEFAULT '{}',
    status     TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','done','failed','skipped_not_allowed')),
    run_at     TEXT NOT NULL,
    claimed_at TEXT,
    finished_at TEXT,
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_pending ON scheduled_jobs(status, run_at);

CREATE TABLE IF NOT EXISTS auto_reply_decisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    phone        TEXT NOT NULL,
    masked_phone TEXT NOT NULL,
    path         TEXT NOT NULL,
    decision     TEXT NOT NULL,
    reason       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON auto_reply_decisions(created_at);

CREATE TABLE IF NOT EXISTS owner_credentials (
    tenant_id     TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    jti        TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    csrf_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_exp ON auth_sessions(expires_at);

CREATE TABLE IF NOT EXISTS secrets (
    name       TEXT PRIMARY KEY,
    value_enc  BLOB NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_stats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    provider   TEXT NOT NULL,
    language   TEXT NOT NULL DEFAULT '',
    ok         INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL,
    error      TEXT NOT NULL DEFAULT '',
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_provider_stats_kind ON provider_stats(kind, provider, ts);
"""

# Outcomes that count toward the success rate on the dashboard.
SUCCESS_OUTCOMES = ("Booked", "Lead captured", "Answered")


@contextmanager
def connect():
    if os.getenv("VF_TEST_MODE") == "1" or "PYTEST_CURRENT_TEST" in os.environ:
        prod_db = os.path.normpath(os.path.abspath(os.path.join(os.path.dirname(__file__), "voiceflow.db")))
        curr_db = os.path.normpath(os.path.abspath(current_db_path()))
        if curr_db == prod_db:
            raise RuntimeError(
                f"FATAL TEST SAFETY ERROR: Attempted connection to production database '{prod_db}'! "
                f"All tests MUST use an isolated temporary database."
            )
    conn = _open(current_db_path(), timeout=10)
    conn.row_factory = _dbdriver.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    try:
        yield conn
        conn.commit()
        if conn.total_changes:
            just_changed.add(current_db_path())
    finally:
        conn.close()


just_changed: set[str] = set()  # database files saved to since outbox.py last looked


def fmt_duration(seconds: int) -> str:
    return f"{seconds // 60}m {seconds % 60:02d}s"


# Columns added after the first release. CREATE TABLE IF NOT EXISTS won't add
# them to a database that already exists, so they're applied separately.
MIGRATIONS = [
    ("messages", "wa_id", "TEXT"),
    ("messages", "reply_status", "TEXT DEFAULT NULL"),
    ("calls", "agent_id", "INTEGER"),
    ("conversations", "auto_reply", "INTEGER NOT NULL DEFAULT 1"),
    ("messages", "needs_reply", "INTEGER NOT NULL DEFAULT 0"),
    # Hard business facts — prices, timings, address, catalogue — kept apart from
    # the persona so the prompt can say "quote ONLY from here", which is what
    # stops the agent inventing a price it was never given.
    ("agents", "facts", "TEXT"),
    # Post-call analysis (our own, not Vapi's): a one-line summary and a 0/1
    # success flag the model assigns after reading the transcript.
    ("calls", "summary", "TEXT"),
    ("calls", "success", "INTEGER"),
    # Semantic search: each chunk's embedding vector (float32 bytes). NULL for
    # chunks stored before embeddings were added — search falls back to BM25
    # for those, so nothing breaks during the transition.
    ("kb_chunks", "embedding", "BLOB"),
    # Web-call memory: a browser-held caller id links one person's calls.
    ("calls", "caller_key", "TEXT"),
    # Download link for the plain-text record (recording_url holds the audio).
    ("calls", "record_url", "TEXT"),
    # A WhatsApp thread the owner started through the assistant: which agent
    # answers it and what it is trying to achieve there.
    ("conversations", "agent_id", "INTEGER"),
    ("conversations", "goal", "TEXT"),
    ("scheduled_jobs", "attempts", "INTEGER NOT NULL DEFAULT 0"),
]


def check_foreign_keys_safe() -> list:
    """Run PRAGMA foreign_key_check at startup; log any violations without crashing."""
    try:
        with connect() as conn:
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                log.warning("Database foreign key integrity warning: %d violation(s) detected: %s",
                            len(violations), [tuple(v) for v in violations])
            return violations
    except Exception as e:
        log.warning("Could not run foreign_key_check: %s", e)
        return []


def _migrate(conn) -> None:
    # 1. Ensure schema_version table exists
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            description TEXT NOT NULL
        )
    """)

    # 2. Check current version
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    current_version = row[0] if row and row[0] is not None else 0

    now = datetime.now(timezone.utc).isoformat()

    # Baseline version 1: Legacy columns and unique wa_id index
    if current_version < 1:
        for table, column, coltype in MIGRATIONS:
            existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_msgs_wa_id ON messages(wa_id)")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (1, ?, ?)",
            (now, "Baseline schema with legacy columns and unique wa_id index")
        )
        current_version = 1

    # Version 2: High-performance lookup indexes
    if current_version < 2:
        # Calls indexes
        conn.execute("CREATE INDEX IF NOT EXISTS idx_calls_phone ON calls(phone)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_calls_started ON calls(started_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_calls_caller_key ON calls(caller_key)")

        # Messages indexes
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages(conversation_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_needs_reply ON messages(created_at) WHERE needs_reply = 1")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at)")

        # Contacts index
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_last_seen ON contacts(last_seen_at)")

        # Campaign targets index
        conn.execute("CREATE INDEX IF NOT EXISTS idx_campaign_targets_lookup ON campaign_targets(campaign_id, status)")

        # KB chunks index
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kb_chunks_agent_doc ON kb_chunks(agent_id, doc_id)")

        # Bills index
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bills_customer_phone ON bills(customer_phone)")

        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (2, ?, ?)",
            (now, "High-performance lookup indexes on calls, messages, contacts, campaigns, kb, bills")
        )
        current_version = 2

    if current_version < 3:
        # Step 3: Phone normalization unique indexes on contacts and conversations
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_contacts_phone_unique ON contacts(phone)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_phone_unique ON conversations(phone)")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (3, ?, ?)",
            (now, "Phone normalization unique indexes on contacts and conversations")
        )
        current_version = 3

    if current_version < 4:
        # Step 4: Ensure reply_status column exists in messages
        existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        if "reply_status" not in existing_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN reply_status TEXT DEFAULT NULL")

        # Ensure auto_reply_decisions table exists
        conn.execute("""
            CREATE TABLE IF NOT EXISTS auto_reply_decisions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                phone        TEXT NOT NULL,
                masked_phone TEXT NOT NULL,
                path         TEXT NOT NULL,
                decision     TEXT NOT NULL,
                reason       TEXT NOT NULL,
                created_at   TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_decisions_created ON auto_reply_decisions(created_at)")

        # Sync conversations.auto_reply with allowlist:
        # conversation.auto_reply = 1 ONLY for numbers in allowlist, 0 for all others.
        row = conn.execute("SELECT value FROM settings WHERE key = 'auto_reply_allowlist'").fetchone()
        raw_val = row[0] if row and row[0] else ""
        allowed_list = [p.strip() for p in raw_val.split(",") if p.strip()]
        norm_allowed = set()
        for p in allowed_list:
            n = normalize_phone(p)
            if n:
                norm_allowed.add(n)

        conn.execute("UPDATE conversations SET auto_reply = 0")
        if norm_allowed:
            placeholders = ",".join("?" for _ in norm_allowed)
            conn.execute(
                f"UPDATE conversations SET auto_reply = 1 WHERE phone IN ({placeholders})",
                list(norm_allowed)
            )

        # Clear needs_reply for any message from non-allowed numbers and mark skipped_not_allowed
        if norm_allowed:
            placeholders = ",".join("?" for _ in norm_allowed)
            conn.execute(
                f"""UPDATE messages SET needs_reply = 0, reply_status = 'skipped_not_allowed'
                    WHERE needs_reply = 1 AND conversation_id IN (
                        SELECT id FROM conversations WHERE phone NOT IN ({placeholders})
                    )""",
                list(norm_allowed)
            )
        else:
            conn.execute(
                "UPDATE messages SET needs_reply = 0, reply_status = 'skipped_not_allowed' WHERE needs_reply = 1"
            )

        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (4, ?, ?)",
            (now, "Sync conversations.auto_reply with allowlist and add reply_status / auto_reply_decisions")
        )
        current_version = 4

    if current_version < 5:
        existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        # The earliest inbox tables predate voice duration and delivery flags.
        for column, definition in (("seconds", "INTEGER"), ("read", "INTEGER NOT NULL DEFAULT 0"),
                                   ("failed", "INTEGER NOT NULL DEFAULT 0")):
            if column not in existing_cols:
                conn.execute(f"ALTER TABLE messages ADD COLUMN {column} {definition}")
        if "language" not in {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}:
            conn.execute("ALTER TABLE conversations ADD COLUMN language TEXT NOT NULL DEFAULT 'Hindi'")
        if "imported" not in existing_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN imported INTEGER NOT NULL DEFAULT 0")
        for tbl in ("calls", "cloned_audios", "conversations", "contacts", "bookings", "bills", "stock", "kb_docs", "campaigns", "agents"):
            if "tenant_id" not in {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")}:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'")

        # Widen CHECK constraint on messages table to permit 'owner'
        ddl_row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='messages'").fetchone()
        if ddl_row and "'owner'" not in (ddl_row[0] or ""):
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("""
                CREATE TABLE messages_v5 (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
                    sender          TEXT NOT NULL CHECK (sender IN ('us', 'them', 'owner')),
                    kind            TEXT NOT NULL CHECK (kind IN ('text', 'voice')),
                    body            TEXT NOT NULL,
                    seconds         INTEGER,
                    read            INTEGER NOT NULL DEFAULT 0,
                    failed          INTEGER NOT NULL DEFAULT 0,
                    needs_reply     INTEGER NOT NULL DEFAULT 0,
                    wa_id           TEXT UNIQUE,
                    created_at      TEXT NOT NULL,
                    reply_status    TEXT DEFAULT NULL,
                    imported        INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute("""
                INSERT INTO messages_v5 (id, conversation_id, sender, kind, body, seconds, read, failed, needs_reply, wa_id, created_at, reply_status, imported)
                SELECT id, conversation_id, sender, kind, body, seconds, read, failed, needs_reply, wa_id, created_at, reply_status, COALESCE(imported, 0)
                FROM messages
            """)
            conn.execute("DROP TABLE messages")
            conn.execute("ALTER TABLE messages_v5 RENAME TO messages")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_msgs_conv ON messages(conversation_id, created_at)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_msgs_wa_id ON messages(wa_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages(conversation_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_needs_reply ON messages(created_at) WHERE needs_reply = 1")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at)")
            conn.execute("PRAGMA foreign_keys=ON")

        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (5, ?, ?)",
            (now, "Widen messages sender CHECK to include 'owner' and add imported column")
        )
        current_version = 5

    if current_version < 6:
        existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        if "origin" not in existing_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN origin TEXT DEFAULT NULL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contact_styles (
                tenant_id        TEXT NOT NULL DEFAULT 'default',
                phone            TEXT NOT NULL,
                enabled          INTEGER NOT NULL DEFAULT 1,
                status           TEXT NOT NULL DEFAULT 'pending',
                relationship     TEXT NOT NULL DEFAULT 'unknown',
                formality        TEXT NOT NULL DEFAULT 'neutral',
                address_form     TEXT NOT NULL DEFAULT '',
                language_mix     TEXT NOT NULL DEFAULT '',
                length_style     TEXT NOT NULL DEFAULT 'short',
                emoji_habit      TEXT NOT NULL DEFAULT 'none',
                slang_phrases    TEXT NOT NULL DEFAULT '[]',
                style_summary    TEXT NOT NULL DEFAULT '',
                example_phrases  TEXT NOT NULL DEFAULT '[]',
                manual_override  TEXT NOT NULL DEFAULT '',
                locked           INTEGER NOT NULL DEFAULT 0,
                source_msg_count INTEGER NOT NULL DEFAULT 0,
                last_msg_id      INTEGER NOT NULL DEFAULT 0,
                updated_at       TEXT NOT NULL,
                PRIMARY KEY (tenant_id, phone)
            )
        """)
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (6, ?, ?)",
            (now, "Add messages.origin provenance column and tenant-scoped contact_styles table")
        )
        current_version = 6

    if current_version < 7:
        for tbl in ("conversations", "contacts"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")}
            if "tenant_id" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (7, ?, ?)",
            (now, "Ensure conversations and contacts have tenant_id column")
        )
        current_version = 7

    if current_version < 8:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(auth_sessions)")}
        if "role" not in cols:
            conn.execute("ALTER TABLE auth_sessions ADD COLUMN role TEXT NOT NULL DEFAULT 'owner'")
        if "phone" not in cols:
            conn.execute("ALTER TABLE auth_sessions ADD COLUMN phone TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS customer_accounts ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "tenant_id TEXT NOT NULL DEFAULT 'default', "
            "email TEXT NOT NULL, "
            "name TEXT NOT NULL DEFAULT '', "
            "phone TEXT, "
            "status TEXT NOT NULL DEFAULT 'pending', "
            "created_at TEXT NOT NULL, "
            "approved_at TEXT)"
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_customer_accounts_email ON customer_accounts(tenant_id, email)")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (8, ?, ?)",
            (now, "Customer accounts + session role/phone for customer Google login")
        )
        current_version = 8

    if current_version < 9:
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_unread ON messages(conversation_id) WHERE sender = 'them' AND read = 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_answered ON messages(conversation_id) WHERE sender = 'us' AND failed = 0")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (9, ?, ?)",
            (now, "Unread and answered indexes for the chat list and dashboard")
        )
        current_version = 9

    if current_version < 10:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(agents)")}
        if "answers_calls" not in cols:
            conn.execute("ALTER TABLE agents ADD COLUMN answers_calls INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (10, ?, ?)",
            (now, "Which agent answers phone calls")
        )
        current_version = 10

    if current_version < 11:
        for table, column, kind in (
            ("campaigns", "purpose", "TEXT"),      # what the agent should talk about
            ("campaigns", "consent_at", "TEXT"),   # when the owner said these people agreed to be called
            ("campaigns", "reason", "TEXT"),       # why it is paused, for the owner to read
            ("campaign_targets", "note", "TEXT"),  # something about this one person
            ("calls", "campaign", "TEXT"),         # the name of the campaign we made this call for
        ):
            if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        # Apart from opt_outs, which also stops WhatsApp, and kept when their campaign is deleted.
        conn.execute("CREATE TABLE IF NOT EXISTS no_calls (phone TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
        conn.execute(
            "INSERT INTO schema_version (version, applied_at, description) VALUES (11, ?, ?)",
            (now, "Campaign calls from the shop's own number")
        )
        current_version = 11


# Every saved change of these tables also writes a row to `changes`, inside the same transaction: either both
# are there or neither, so a crash loses no news. outbox.py passes the rows on and then deletes them.
# table -> the part of the API that shows it (None: the chat page has its own live events)
CHANGES_SHOWN_IN = {"bookings": "bookings", "bills": "bills", "stock": "stock", "contacts": "contacts", "campaigns": "campaigns",
                    "agents": "agents", "learned_answers": "learned", "calls": "calls", "messages": None}
_CHANGE_ROW = ("CREATE TRIGGER IF NOT EXISTS changes_{table}_{op} AFTER {event} ON {table} {when} BEGIN "
               "INSERT INTO changes (tbl, row_id, op, at) VALUES ('{table}', {side}.id, '{op}', strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')); END")


def _watch_changes(conn) -> None:
    """After _migrate: rebuilding a table there drops its triggers."""
    conn.execute("""CREATE TABLE IF NOT EXISTS changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tbl TEXT NOT NULL, row_id TEXT NOT NULL, op TEXT NOT NULL,
        at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0)""")
    came_in = "NEW.sender = 'them' AND NEW.imported = 0"
    for table in CHANGES_SHOWN_IN:
        if table == "messages":  # only what a customer writes is news for the phone
            events = [("new", "INSERT", f"WHEN {came_in}"), ("live", "UPDATE OF imported", f"WHEN {came_in} AND OLD.imported = 1")]
        else:
            events = [("new", "INSERT", ""), ("changed", "UPDATE", ""), ("gone", "DELETE", "")]
        if table == "calls":  # once per call; its summary changes the row again later
            events.append(("ended", "UPDATE OF status", "WHEN NEW.status = 'ended' AND OLD.status != 'ended'"))
        for op, event, when in events:
            conn.execute(_CHANGE_ROW.format(table=table, op=op, event=event, when=when, side="OLD" if op == "gone" else "NEW"))


def pending_changes(limit: int = 500) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM changes ORDER BY id LIMIT ?", (limit,))]


def changes_done(delivered: list[int], again: list[int] = ()) -> None:
    with connect() as conn:
        conn.executemany("DELETE FROM changes WHERE id = ?", [(i,) for i in delivered])
        conn.executemany("UPDATE changes SET tries = tries + 1 WHERE id = ?", [(i,) for i in again])


def change_news(table: str, row_id: str) -> dict | None:
    """What the owner's phone should say about this row."""
    ask = {
        "bookings": "SELECT name, phone, item, when_text, escalated FROM bookings WHERE id = ?",
        "calls": "SELECT name, phone, outcome, status FROM calls WHERE id = ?",
        "messages": "SELECT v.name, v.phone, m.body FROM messages m JOIN conversations v ON v.id = m.conversation_id WHERE m.id = ?",
    }[table]
    with connect() as conn:
        row = conn.execute(ask, (row_id,)).fetchone()
    return dict(row) if row else None


def init(path: str | None = None) -> None:
    # Use isolation_level=None with BEGIN IMMEDIATE to serialize concurrent startup
    raw_conn = _open(path or DB_PATH, timeout=10, isolation_level=None)
    raw_conn.execute("PRAGMA busy_timeout = 5000")
    raw_conn.execute("PRAGMA journal_mode = WAL")
    raw_conn.execute("PRAGMA synchronous = NORMAL")
    raw_conn.execute("PRAGMA foreign_keys = ON")
    raw_conn.executescript(SCHEMA)
    raw_conn.execute("BEGIN IMMEDIATE")
    try:
        _migrate(raw_conn)
        _watch_changes(raw_conn)
        raw_conn.execute("COMMIT")
    except Exception:
        raw_conn.execute("ROLLBACK")
        raise
    finally:
        raw_conn.close()

    check_foreign_keys_safe()
    if path is None:  # a signed-up business creates its own agents
        ensure_default_agent()


# A dict for the length of one answer on a live call. It looks at some twenty settings, and opening
# the encrypted file for each of them kept the caller waiting 0.1 s.
settings_read: "_ContextVar[dict | None]" = _ContextVar("settings_read", default=None)


def _settings_read() -> dict | None:
    seen = settings_read.get()
    if seen is not None and not seen:
        with connect() as conn:
            seen.update(conn.execute("SELECT key, value FROM settings").fetchall())
        seen[""] = ""  # read, even if there are none
    return seen


def get_setting(key: str, default: str = "") -> str:
    if (seen := _settings_read()) is not None:
        return seen.get(key, default)
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO settings (key, value) VALUES (?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (key, value),
        )
    if seen := settings_read.get():
        seen.clear()


# Money signs for the countries the shop can choose (webapp src/locale.js has the same list).
CURRENCY = {"IN": "₹", "NP": "NPR ", "BD": "৳", "LK": "LKR ", "PK": "PKR ", "AE": "AED ", "SA": "SAR ", "QA": "QAR ", "KW": "KWD ",
            "OM": "OMR ", "BH": "BHD ", "SG": "S$", "MY": "RM ", "GB": "£", "US": "$", "CA": "CA$", "AU": "A$"}


def money(amount: float) -> str:
    """An amount as the active shop's country writes it. Whole rupees at home, two decimals elsewhere."""
    country = get_setting("country") or "IN"
    return f"{CURRENCY.get(country, '₹')}{amount:{'.0f' if country == 'IN' else ',.2f'}}"


def business_identity() -> tuple[str, str, str]:
    """(business, owner, owner in Hindi) for the active workspace; "" when unknown.

    OWNER_NAME/BUSINESS_NAME in the environment describe the main owner only. A
    signed-up business falls back to its own username, never to those.
    """
    if (saved := _settings_read()) is None:
        with connect() as conn:
            saved = dict(conn.execute(
                "SELECT key, value FROM settings WHERE key IN ('business_name', 'owner_name', 'owner_name_hindi')"
            ).fetchall())
    business, owner, owner_hindi = (
        (saved.get(k) or "").strip() for k in ("business_name", "owner_name", "owner_name_hindi"))
    if current_db_path() == DB_PATH:
        business = business or os.getenv("BUSINESS_NAME", "").strip()
        if not owner:
            owner = os.getenv("OWNER_NAME", "").strip()
            owner_hindi = owner_hindi or os.getenv("OWNER_NAME_HINDI", "").strip()
    elif not owner:
        tenant = os.path.splitext(os.path.basename(current_db_path()))[0]
        with _platform_connect() as conn:
            user = conn.execute("SELECT username FROM users WHERE tenant_id = ?", (tenant,)).fetchone()
        owner = user[0].replace("_", " ") if user else ""
    return business, owner, owner_hindi


# --- reads --------------------------------------------------------------

def get_stats() -> dict:
    with connect() as conn:
        row = conn.execute(
            f"""SELECT COUNT(*) AS total,
                       COALESCE(AVG(duration_sec), 0) AS avg_sec,
                       COALESCE(AVG(outcome IN {SUCCESS_OUTCOMES}) * 100, 0) AS success
                FROM calls WHERE status = 'ended'"""
        ).fetchone()

        # A conversation counts as "responded" once we've sent at least one
        # message that actually went out — a logged failure is not a response.
        answered = conn.execute(
            """SELECT COUNT(*) FROM conversations c WHERE EXISTS (
                 SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.sender = 'us' AND m.failed = 0)"""
        ).fetchone()[0]
        total_convs = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]

    return {
        "totalCalls": row["total"],
        "avgDuration": fmt_duration(round(row["avg_sec"])),
        "successRate": round(row["success"], 1),
        "whatsappResponseRate": round(answered / total_convs * 100, 1) if total_convs else 0.0,
    }


def get_calls_by_hour() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT strftime('%H', started_at) AS hour, COUNT(*) AS calls
               FROM calls GROUP BY hour ORDER BY hour"""
        ).fetchall()
    return [{"hour": r["hour"], "calls": r["calls"]} for r in rows]


# Fixed colours so a language keeps the same swatch across renders.
LANG_COLORS = {
    "Hindi": "#7055dd",
    "English": "#40e5e1",
    "Hinglish": "#ff8a3d",
    "Marathi": "#3990df",
    "Tamil": "#ff5c7a",
}


def get_languages() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT language, COUNT(*) AS n FROM calls
               GROUP BY language ORDER BY n DESC"""
        ).fetchall()
    total = sum(r["n"] for r in rows) or 1
    return [
        {
            "name": r["language"],
            "share": round(r["n"] / total * 100),
            "color": LANG_COLORS.get(r["language"], "#8a96b2"),
        }
        for r in rows
    ]


def _row_to_call(r) -> dict:
    return {
        "id": r["id"],
        "name": r["name"],
        "phone": r["phone"],
        "language": r["language"],
        "intent": r["intent"],
        "duration": fmt_duration(r["duration_sec"]),
        "outcome": r["outcome"],
        "summary": (r["summary"] if "summary" in r.keys() else None) or "",
        "success": (r["success"] if "success" in r.keys() else None),
        "campaign": (r["campaign"] if "campaign" in r.keys() else None) or "",
        "recordingUrl": r["recording_url"],
        "recordUrl": r["record_url"],
        "time": _ago(r["started_at"]),
    }


def get_calls(limit: int = 50, tenant_id: str = "default", q: str = "", outcome: str = "") -> list[dict]:
    where, args = ["instr(lower(name || ' ' || phone || ' ' || intent || ' ' || language || ' ' || coalesce(campaign, '')), ?) > 0"], [q.strip().lower()]
    if outcome:
        where.append("outcome = ?")
        args.append(outcome)
    with connect() as conn:
        if "tenant_id" in {r[1] for r in conn.execute("PRAGMA table_info(calls)")}:
            where.append("tenant_id = ?")
            args.append(tenant_id)
        rows = conn.execute(
            f"SELECT * FROM calls WHERE {' AND '.join(where)} ORDER BY started_at DESC LIMIT ?", (*args, limit)
        ).fetchall()
    return [_row_to_call(r) for r in rows]


def get_call_by_id(call_id: str, tenant_id: str = "default") -> dict | None:
    with connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(calls)")}
        if "tenant_id" in cols:
            row = conn.execute(
                """SELECT * FROM calls WHERE id = ? AND tenant_id = ?""",
                (call_id, tenant_id),
            ).fetchone()
        else:
            row = conn.execute("""SELECT * FROM calls WHERE id = ?""", (call_id,)).fetchone()
    return _row_to_call(row) if row else None


_TENANT_TABLES = frozenset({
    "calls", "cloned_audios", "conversations", "contacts",
    "bookings", "bills", "stock", "kb_docs", "campaigns", "agents",
})


def check_tenant_row(table: str, row_id: int | str, tenant_id: str) -> bool:
    """Return False if row_id exists in `table` under a different tenant_id."""
    if table not in _TENANT_TABLES:
        raise ValueError(f"Unsupported table: {table}")
    with connect() as conn:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "tenant_id" not in cols:
            return True
        row = conn.execute(f"SELECT tenant_id FROM {table} WHERE id = ?", (row_id,)).fetchone()
        if row and row["tenant_id"] != tenant_id:
            return False
    return True


def filter_rows_by_tenant(table: str, items: list[dict], tenant_id: str) -> list[dict]:
    """Filter a list of dicts by tenant_id ownership in `table`."""
    if table not in _TENANT_TABLES or not items:
        return items
    with connect() as conn:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "tenant_id" not in cols:
            return items
        allowed = {
            str(r[0]) for r in conn.execute(f"SELECT id FROM {table} WHERE tenant_id = ?", (tenant_id,)).fetchall()
        }
    return [it for it in items if str(it.get("id")) in allowed]


def get_call_owner(call_id: str) -> str | None:
    with connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(calls)")}
        if "tenant_id" not in cols:
            return None
        row = conn.execute("""SELECT tenant_id FROM calls WHERE id = ?""", (call_id,)).fetchone()
        return row["tenant_id"] if row else None


def calls_with_words(limit: int = 300) -> list[dict]:
    """The latest phone and web calls with everything that was said; not the owner's own talks with the assistant."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM calls WHERE status = 'ended' AND intent != 'Assistant' ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [{**_row_to_call(r), "transcript": r["transcript"] or ""} for r in rows]


def past_calls_for(caller_key: str, limit: int = 3) -> list[dict]:
    """This caller's earlier calls that have a summary, newest first."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT name, summary, started_at FROM calls
               WHERE caller_key = ? AND summary IS NOT NULL AND summary != ''
               ORDER BY started_at DESC LIMIT ?""",
            (caller_key, limit),
        ).fetchall()
    return [{"name": r["name"], "summary": r["summary"], "time": _ago(r["started_at"])}
            for r in rows]


def _dashboard_message(m) -> dict:
    return {
        "id": m["id"], "from": m["sender"], "type": m["kind"], "text": m["body"],
        "seconds": m["seconds"], "failed": bool(m["failed"]),
        "replyStatus": m["reply_status"] or ("failed" if m["failed"] else ("sent" if m["sender"] == "us" else None)),
        "time": _clock(m["created_at"]), "isoTime": m["created_at"],
    }


def _drop_imported_bot_echoes(rows):
    """Hide the WhatsApp-history echo of the bot's own reply. A timing race can store
    the sent reply back from history as a separate 'imported' owner row that duplicates
    the 'ai' reply, so the dashboard shows the reply twice; this is display-only dedup
    (the echo row stays in the DB).
    shortcut: matches echo to reply by exact body within 10s, so a human sending the
    bot's exact text within 10s would also be hidden (harmless). Upgrade: dedup at store time."""
    ai = []
    for r in rows:
        if r["origin"] == "ai" and r["sender"] == "us" and r["body"]:
            try:
                ai.append((r["body"], _parse(r["created_at"])))
            except Exception:
                pass
    if not ai:
        return rows
    kept = []
    for r in rows:
        if r["reply_status"] == "imported" and r["sender"] == "owner" and r["body"]:
            try:
                when = _parse(r["created_at"])
                if any(b == r["body"] and abs((when - t).total_seconds()) <= 10 for b, t in ai):
                    continue  # echo of the bot's own reply — hide the duplicate
            except Exception:
                pass
        kept.append(r)
    return kept


def get_thread_messages(conversation_id: int, limit: int) -> dict:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (conversation_id, limit + 1),
        ).fetchall()
    rows = _drop_imported_bot_echoes(rows)
    return {"messages": [_dashboard_message(m) for m in reversed(rows[:limit])], "hasOlder": len(rows) > limit}


def get_conversations(summary: bool = False) -> list[dict]:
    allowlist = get_allowlist()
    with connect() as conn:
        convs = conn.execute(
            """SELECT c.*, l.kind, l.seconds, l.body,
                      (SELECT m.created_at FROM messages m WHERE m.conversation_id = c.id AND m.sender = 'them'
                        ORDER BY m.created_at DESC, m.id DESC LIMIT 1) AS last_inbound,
                      (SELECT COUNT(*) FROM messages m
                        WHERE m.conversation_id = c.id AND m.sender = 'them' AND m.read = 0) AS unread
               FROM conversations c
               LEFT JOIN messages l ON l.id = (SELECT m.id FROM messages m WHERE m.conversation_id = c.id
                                                ORDER BY m.created_at DESC, m.id DESC LIMIT 1)
               ORDER BY c.updated_at DESC, c.id DESC"""
        ).fetchall()
        opted_out = {r[0] for r in conn.execute("SELECT phone FROM opt_outs")}
        threads: dict[int, list[dict]] = {}
        if not summary:
            for m in conn.execute("SELECT * FROM messages ORDER BY created_at, id"):
                threads.setdefault(m["conversation_id"], []).append(_dashboard_message(m))
        out = []
        for c in convs:
            in_al = "@" not in c["phone"] and is_in_allowlist(c["phone"], allowlist)
            is_opted = normalize_phone(c["phone"]) in opted_out
            raw_phone = (c["phone"] or "").lower()
            is_grp = ("@g.us" in raw_phone or "-g.us" in raw_phone or "@broadcast" in raw_phone or raw_phone == "status@broadcast")

            if is_grp:
                badge = "group_denied"
            elif is_opted:
                badge = "opted_out"
            elif in_al and bool(c["auto_reply"]):
                badge = "allowed"
            else:
                badge = "not_allowed"

            raw_name = (c["name"] or "").strip()
            display_name = raw_name if (raw_name and raw_name != c["phone"]) else f"Unknown ({c['phone']})"

            out.append(
                {
                    "id": c["id"],
                    "name": display_name,
                    "rawName": c["name"] if c["name"] != c["phone"] else None,
                    "phone": c["phone"],
                    "language": c["language"],
                    "unread": c["unread"],
                    "autoReply": bool(c["auto_reply"]) and in_al,
                    "isAllowlisted": in_al,
                    "isOptedOut": is_opted,
                    "isGroup": is_grp,
                    "badge": badge,
                    "last": _preview(c if c["kind"] else None),
                    "time": _ago(c["updated_at"], short=True),
                    "lastInboundTime": _clock(c["last_inbound"]) if c["last_inbound"] else None,
                    "lastInboundIso": c["last_inbound"],
                    **({} if summary else {"messages": threads.get(c["id"], [])}),
                }
            )
    return out


# --- writes -------------------------------------------------------------

def upsert_call(vapi_call_id: str, **fields) -> None:
    """Insert or update a call keyed by its Vapi id.

    Updates run as a plain UPDATE rather than INSERT .. ON CONFLICT. SQLite
    builds the candidate INSERT row *before* the conflict clause can redirect
    it, so a partial update — a call ending, which carries no phone — died on
    `calls.phone NOT NULL`. Thrown from a WebSocket `finally`, that exception
    went nowhere, and every web call stayed 'active' with no duration and no
    transcript. The dashboard read zero calls for the same reason.
    """
    if "phone" in fields and fields["phone"]:
        fields["phone"] = normalize_phone(fields["phone"])
    with connect() as conn:
        known = conn.execute(
            "SELECT 1 FROM calls WHERE vapi_call_id = ?", (vapi_call_id,)
        ).fetchone()

        if known:
            # id is the primary key and started_at belongs to the insert — an
            # update that reset started_at would date every call to its end.
            changes = {c: v for c, v in fields.items() if c != "id"}
            if changes:
                conn.execute(
                    f"UPDATE calls SET {','.join(f'{c}=?' for c in changes)} "
                    "WHERE vapi_call_id = ?",
                    [*changes.values(), vapi_call_id],
                )
        else:
            fields.setdefault("started_at", datetime.now(timezone.utc).isoformat())
            fields.setdefault("id", f"CL-{vapi_call_id[:8]}")
            cols = ["vapi_call_id", *fields.keys()]
            conn.execute(
                f"INSERT INTO calls ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                [vapi_call_id, *fields.values()],
            )

    # The CRM fills itself from real activity rather than manual entry.
    if fields.get("phone"):
        touch_contact(fields["phone"], fields.get("name"))


def pending_replies(max_age_minutes: int = 20) -> list[dict]:
    """Incoming messages that were accepted but never answered.

    A reply runs as an in-process background task, so a restart or crash between
    "message stored" and "reply sent" used to lose it silently — the customer
    just never heard back. These are picked up on the next startup.

    Age-capped on purpose: answering a message from yesterday is worse than not
    answering it.
    """
    since = (datetime.now(timezone.utc) - timedelta(minutes=max_age_minutes)).isoformat()
    with connect() as conn:
        rows = conn.execute(
            """SELECT m.id, m.body, m.kind, v.phone, v.name
               FROM messages m JOIN conversations v ON v.id = m.conversation_id
               WHERE m.needs_reply = 1 AND m.sender = 'them' AND m.created_at >= ?
               ORDER BY m.created_at""",
            (since,),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_needs_reply(message_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE messages SET needs_reply = 0 WHERE id = ?", (message_id,))


def claim_pending_reply(message_id: int) -> bool:
    """Atomically claim a pending reply to prevent duplicate sweep sends (ISSUE-13)."""
    with connect() as conn:
        cur = conn.execute("UPDATE messages SET needs_reply = 0 WHERE id = ? AND needs_reply = 1", (message_id,))
        return cur.rowcount > 0


def requeue_reply(message_id: int) -> None:
    """Give a claimed message back to the sweep — nothing was sent for it."""
    with connect() as conn:
        conn.execute("UPDATE messages SET needs_reply = 1 WHERE id = ?", (message_id,))


def get_history(phone: str, limit: int = 12) -> list[dict]:
    """Recent turns for one number, oldest first — fed to the LLM as context."""
    phone = normalize_phone(phone)
    with connect() as conn:
        rows = conn.execute(
            # failed = 0 matters: a failure leaves an "[auto-reply failed: …]"
            # note in the thread. Without this the model is handed its own error
            # text as something it said, and answers around it.
            """SELECT m.sender, m.body FROM messages m
               JOIN conversations c ON c.id = m.conversation_id
               WHERE c.phone = ? AND m.failed = 0
               ORDER BY m.created_at DESC LIMIT ?""",
            (phone, limit),
        ).fetchall()
    return [
        {"role": "assistant" if r["sender"] in ("us", "owner") else "user", "content": r["body"]}
        for r in reversed(rows)
    ]


def _upsert_conversation(conn, phone, name, language, at, auto_reply):
    stored_name = (name or "").strip() or phone
    return conn.execute(
        """INSERT INTO conversations (name, phone, language, updated_at, auto_reply) VALUES (?,?,?,?,?)
           ON CONFLICT(phone) DO UPDATE SET
               updated_at = MAX(conversations.updated_at, excluded.updated_at),
               name = CASE WHEN excluded.name != excluded.phone THEN excluded.name ELSE conversations.name END
           RETURNING id""",
        (stored_name, phone, language, at, int(auto_reply)),
    ).fetchone()[0]


def _normalize_fingerprint_body(text: str | None) -> str:
    return " ".join((text or "").strip().casefold().split())


def is_training_text(body: str | None, kind: str = "text") -> bool:
    """Return True only for real written text eligible for per-contact tone learning."""
    if (kind or "text").strip().lower() != "text":
        return False
    text = (body or "").strip()
    if not text:
        return False
    if text in ("Voice note", "[Voice note]", "[Purged: Retention policy]"):
        return False
    if text.startswith(("[auto-reply", "[Reply failed")):
        return False
    return True


def _matches_recent_bot_message(conn, conv_id: int, body: str, when_dt: datetime) -> bool:
    """True when a sender='us' row in this conversation matches normalized body within +/- 5 minutes."""
    norm = _normalize_fingerprint_body(body)
    if not norm:
        return False
    win_start = (when_dt - timedelta(minutes=5)).isoformat()
    win_end = (when_dt + timedelta(minutes=5)).isoformat()
    candidates = conn.execute(
        """SELECT body FROM messages
           WHERE conversation_id = ? AND sender = 'us'
             AND created_at >= ? AND created_at <= ?""",
        (conv_id, win_start, win_end),
    ).fetchall()
    return any(_normalize_fingerprint_body(r["body"]) == norm for r in candidates)


def import_whatsapp_history_detailed(threads: list[dict]) -> tuple[int, list[str]]:
    """Commit bridge history in batches and return (inserted_count, touched_direct_phones)."""
    import brain
    import hashlib

    cutoff = datetime.now(timezone.utc) - timedelta(days=get_retention_days())
    inserted = 0
    touched_direct_phones: list[str] = []
    with connect() as conn:
        for thread in threads:
            phone = normalize_phone(thread["from"])
            messages = thread["messages"]
            if not phone or not messages or "@broadcast" in thread["from"] or "@newsletter" in thread["from"]:
                continue
            direct = "@" not in phone
            allowed_number = direct and is_in_allowlist(phone) and not is_opted_out(phone, conn=conn)
            name = thread.get("name")
            rows = []
            for m in messages:
                when_dt = _parse(m["at"]).astimezone(timezone.utc)
                sender = "owner" if m["sender"] in ("us", "owner") else "them"
                kind = "voice" if m["type"] == "audio" else "text"
                body = m["text"] or ("Voice note" if kind == "voice" else "")
                # Older bridge versions omitted the ID for some LID messages.
                wa_id = m.get("id") or "history-" + hashlib.sha256(
                    repr((phone, sender, when_dt.isoformat(), kind, body)).encode()
                ).hexdigest()
                if not allowed_number and when_dt < cutoff:
                    body = "[Purged: Retention policy]"
                rows.append({
                    "sender": sender,
                    "kind": kind,
                    "body": body,
                    "wa_id": wa_id,
                    "at": when_dt.isoformat(),
                    "when_dt": when_dt,
                    "status": "imported" if allowed_number else "skipped_not_allowed",
                    "origin": None,
                })
            latest = max(rows, key=lambda row: row["at"])
            conv_id = _upsert_conversation(conn, phone, name, brain.detect_language(latest["body"]),
                                           latest["at"], allowed_number)
            for row in rows:
                row["conv"] = conv_id
            # Older app sends lacked receipts. Attach an ID only for a single
            # successful matching message in the same WhatsApp timestamp second.
            null_rows = conn.execute(
                """SELECT id, sender, kind, body, created_at
                   FROM messages
                   WHERE conversation_id = ? AND wa_id IS NULL AND failed = 0
                     AND body != '[Purged: Retention policy]'""",
                (conv_id,),
            ).fetchall()
            if null_rows:
                by_sig: dict[tuple[str, str, str, int], list[int]] = {}
                for nr in null_rows:
                    try:
                        nr_sec = int(_parse(nr["created_at"]).astimezone(timezone.utc).timestamp())
                    except Exception:
                        continue
                    norm_sender = "owner" if nr["sender"] in ("us", "owner") else "them"
                    sig = (norm_sender, nr["kind"], nr["body"], nr_sec)
                    by_sig.setdefault(sig, []).append(nr["id"])
                updates: list[tuple[str, int]] = []
                for row in rows:
                    try:
                        row_sec = int(_parse(row["at"]).astimezone(timezone.utc).timestamp())
                    except Exception:
                        continue
                    matches = by_sig.get((row["sender"], row["kind"], row["body"], row_sec), [])
                    if len(matches) == 1:
                        updates.append((row["wa_id"], matches[0]))
                if updates:
                    conn.executemany(
                        """UPDATE messages SET wa_id = ?
                           WHERE id = ? AND wa_id IS NULL
                             AND NOT EXISTS (SELECT 1 FROM messages WHERE wa_id = ?)""",
                        [(wa, mid, wa) for wa, mid in updates],
                    )

            # Determine positive provenance ('human_phone') ONLY for owner rows not matching any bot row
            for row in rows:
                if row["sender"] == "owner":
                    existing_wa = conn.execute(
                        "SELECT 1 FROM messages WHERE wa_id = ? LIMIT 1", (row["wa_id"],)
                    ).fetchone()
                    if existing_wa:
                        row["origin"] = None
                    elif _matches_recent_bot_message(conn, conv_id, row["body"], row["when_dt"]):
                        row["origin"] = "ai"
                    else:
                        row["origin"] = "human_phone"

            count = conn.executemany(
                """INSERT INTO messages (conversation_id, sender, kind, body, wa_id, created_at, reply_status, imported, read, origin)
                   VALUES (:conv,:sender,:kind,:body,:wa_id,:at,:status,1,1,:origin) ON CONFLICT(wa_id) DO NOTHING""", rows,
            ).rowcount
            if count and direct:
                _touch_contact(conn, phone, name, latest["at"])
                if any(r["origin"] == "human_phone" for r in rows) and phone not in touched_direct_phones:
                    touched_direct_phones.append(phone)
            inserted += count
    return inserted, touched_direct_phones


def import_whatsapp_history(threads: list[dict]) -> int:
    """Commit bridge history in batches. Only a live delivery may claim a reply."""
    inserted, _ = import_whatsapp_history_detailed(threads)
    return inserted


def has_live_message(wa_id: str) -> bool:
    """Whether this WhatsApp message already arrived live. One known only from the imported history has not."""
    with connect() as conn:
        return bool(conn.execute("SELECT 1 FROM messages WHERE wa_id = ? AND imported = 0", (wa_id,)).fetchone())


def add_message(phone: str, sender: str, kind: str, body: str, seconds: int | None = None,
                name: str | None = None, language: str = "Hindi", failed: bool = False,
                at: str | None = None, wa_id: str | None = None,
                needs_reply: bool = False, reply_status: str | None = None,
                imported: int = 0, origin: str | None = None) -> int | None:
    """Append a message.

    `at` preserves the original timestamp when importing history — without it
    every imported message would claim to be from right now. `wa_id` is
    WhatsApp's own message id, which makes re-running an import a no-op instead
    of duplicating the thread.
    """
    phone = normalize_phone(phone)
    now = (_parse(at).astimezone(timezone.utc) if at else datetime.now(timezone.utc)).isoformat()
    with connect() as conn:
        # Default auto_reply is 1 ONLY if the number is already on the allowlist
        initial_ar = 1 if (is_in_allowlist(phone) and not is_opted_out(phone, conn=conn)) else 0
        conv_id = _upsert_conversation(conn, phone, name, language, now, initial_ar)
        row = conn.execute(
            """INSERT OR IGNORE INTO messages
                   (conversation_id, sender, kind, body, seconds, failed, needs_reply,
                    wa_id, reply_status, imported, origin, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(wa_id) DO UPDATE SET
                   conversation_id = excluded.conversation_id, sender = excluded.sender, kind = excluded.kind,
                   body = excluded.body, seconds = excluded.seconds, needs_reply = excluded.needs_reply,
                   reply_status = excluded.reply_status, imported = 0, read = 0,
                   origin = COALESCE(excluded.origin, messages.origin)
               WHERE messages.imported = 1 AND excluded.imported = 0
               RETURNING id""",
            (conv_id, sender, kind, body, seconds, int(failed), int(needs_reply), wa_id, reply_status, int(imported), origin, now),
        ).fetchone()
        if row and "@" not in phone:
            _touch_contact(conn, phone, name, now)
    return row[0] if row else None


def mark_message_skipped_not_allowed(message_id: int) -> None:
    """Mark a pending reply as skipped because recipient is not allowed, clearing needs_reply."""
    with connect() as conn:
        conn.execute(
            "UPDATE messages SET needs_reply = 0, reply_status = 'skipped_not_allowed' WHERE id = ?",
            (message_id,),
        )


# --- auto-reply switches ------------------------------------------------

AUTO_REPLY_KEY = "auto_reply"
ALLOWLIST_KEY = "auto_reply_allowlist"


def mask_phone(phone: str | None) -> str:
    """Mask phone numbers for privacy (91****1234). Never exposes full number."""
    s = str(phone or "").strip()
    d = _digits(s)
    if len(d) >= 6:
        return d[:2] + "****" + d[-4:]
    if len(s) >= 6:
        return s[:2] + "****" + s[-4:]
    return "****"


class AutoReplyDecision:
    """Unified auto-reply gate decision.
    
    Acts as a boolean in boolean contexts (`if dec:`), unpacks as (allowed, reason),
    and exposes .allowed and .reason attributes.
    """
    def __init__(self, allowed: bool, reason: str):
        self.allowed = bool(allowed)
        self.reason = str(reason)

    def __bool__(self) -> bool:
        return self.allowed

    def __iter__(self):
        return iter((self.allowed, self.reason))

    def __getitem__(self, idx):
        return (self.allowed, self.reason)[idx]

    def __repr__(self) -> str:
        return f"AutoReplyDecision(allowed={self.allowed}, reason='{self.reason}')"


def _digits(s: str) -> str:
    # unicodedata.digit, not the char itself: speech-to-text may write a Hindi
    # number in Devanagari numerals (९८११...), which WhatsApp can't dial.
    import unicodedata

    return "".join(str(unicodedata.digit(ch)) for ch in s if ch.isdigit())


def get_allowlist() -> list[str]:
    raw = get_setting(ALLOWLIST_KEY, "")
    nums = [normalize_phone(p) for p in raw.split(",") if p.strip()]
    seen = set()
    res = []
    for n in nums:
        if n and n not in seen:
            seen.add(n)
            res.append(n)
    return res


def is_in_allowlist(phone: str, allowlist: list[str] | None = None) -> bool:
    """Check whether phone is on allowlist or matches owner exemption."""
    norm = normalize_phone(phone)
    if not norm:
        return False
    owner = normalize_phone(os.getenv("OWNER_PHONE", ""))
    if owner and (norm == owner or (len(owner) >= 10 and norm[-10:] == owner[-10:])):
        return True
    mode = os.getenv("AUTO_REPLY_MODE", "allowlist").strip().lower()
    allow = get_allowlist() if allowlist is None else allowlist
    if mode == "all":
        if not allow:
            return True
        tail = norm[-10:] if len(norm) >= 10 else norm
        return norm in allow or any((a[-10:] if len(a) >= 10 else a) == tail for a in allow)
    if not allow:
        return False
    tail = norm[-10:] if len(norm) >= 10 else norm
    return norm in allow or any((a[-10:] if len(a) >= 10 else a) == tail for a in allow)


def allowed(phone: str) -> bool:
    """Check whether phone is in allowlist."""
    return is_in_allowlist(phone)


def set_allowlist(numbers: list[str]) -> list[str]:
    """Single source of truth: write allowlist and synchronize conversations.auto_reply in one transaction."""
    cleaned = []
    seen = set()
    for p in numbers:
        norm = normalize_phone(p)
        if norm and norm not in seen:
            seen.add(norm)
            cleaned.append(norm)

    with connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ALLOWLIST_KEY, ",".join(cleaned)),
        )
        # Synchronize conversations.auto_reply in the exact same transaction
        if cleaned:
            tails = [(n[-10:] if len(n) >= 10 else n) for n in cleaned]
            conv_rows = conn.execute("SELECT id, phone FROM conversations").fetchall()
            for row in conv_rows:
                p = row["phone"]
                p_norm = normalize_phone(p)
                p_tail = p_norm[-10:] if len(p_norm) >= 10 else p_norm
                is_match = p_norm in cleaned or p_tail in tails
                conn.execute("UPDATE conversations SET auto_reply = ? WHERE id = ?", (int(is_match), row["id"]))
        else:
            conn.execute("UPDATE conversations SET auto_reply = 0")
    return cleaned


def add_to_allowlist(phone: str) -> list[str]:
    norm = normalize_phone(phone)
    current = get_allowlist()
    if norm and norm not in current:
        current.append(norm)
        set_allowlist(current)
    return current


def remove_from_allowlist(phone: str) -> list[str]:
    norm = normalize_phone(phone)
    current = [n for n in get_allowlist() if n != norm]
    set_allowlist(current)
    return current


def auto_reply_global() -> bool:
    """Master switch. Off means the agent answers nobody."""
    return get_setting(AUTO_REPLY_KEY, "on") == "on"


def set_auto_reply_global(enabled: bool) -> None:
    set_setting(AUTO_REPLY_KEY, "on" if enabled else "off")


def set_auto_reply_for(phone: str, enabled: bool) -> dict:
    """Per-thread toggle: synchronized atomically with the allowlist in one transaction.

    Single source of truth:
    - Enabling adds phone to allowlist and sets conversations.auto_reply = 1.
    - Disabling removes phone from allowlist and sets conversations.auto_reply = 0.
    """
    raw_phone = phone
    norm = normalize_phone(phone)
    if not norm:
        return {"phone": phone, "enabled": False, "allowlist": get_allowlist()}

    with connect() as conn:
        # Read current allowlist
        raw_al = conn.execute("SELECT value FROM settings WHERE key = ?", (ALLOWLIST_KEY,)).fetchone()
        al_str = raw_al[0] if raw_al else ""
        nums = [normalize_phone(p) for p in al_str.split(",") if p.strip()]
        seen = set()
        current_al = []
        for n in nums:
            if n and n not in seen:
                seen.add(n)
                current_al.append(n)

        tail = norm[-10:] if len(norm) >= 10 else norm
        now = datetime.now(timezone.utc).isoformat()
        if enabled:
            if not any(n == norm or (len(n) >= 10 and n[-10:] == tail) for n in current_al):
                current_al.append(norm)
            conn.execute(
                """INSERT INTO conversations (phone, name, language, updated_at, auto_reply)
                   VALUES (?, ?, 'Hindi', ?, 1)
                   ON CONFLICT(phone) DO UPDATE SET auto_reply = 1, updated_at = excluded.updated_at""",
                (norm, norm, now),
            )
        else:
            current_al = [n for n in current_al if n != norm and not (len(n) >= 10 and n[-10:] == tail)]
            conn.execute(
                """INSERT INTO conversations (phone, name, language, updated_at, auto_reply)
                   VALUES (?, ?, 'Hindi', ?, 0)
                   ON CONFLICT(phone) DO UPDATE SET auto_reply = 0, updated_at = excluded.updated_at""",
                (norm, norm, now),
            )

        new_val = ",".join(current_al)
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ALLOWLIST_KEY, new_val),
        )
    return {"phone": norm, "enabled": enabled, "allowlist": current_al}


def may_auto_reply(chat_id: str | None = None, phone: str | None = None, is_group: bool = False) -> AutoReplyDecision:
    """Central auto-reply permission gate (DEFAULT DENY). Checked at receive and send time.

    Rule: Reply ONLY if master ON and number is in allowlist.
    Groups, broadcasts, newsletters, status updates, and unresolved @lid are always DENIED.
    """
    if is_group:
        return AutoReplyDecision(False, "group message")

    raw = (phone or chat_id or "").strip().lower()
    if "@g.us" in raw or "-g.us" in raw:
        return AutoReplyDecision(False, "group message (@g.us)")
    if "@broadcast" in raw or raw == "status@broadcast":
        return AutoReplyDecision(False, "broadcast/status message")
    if "@newsletter" in raw:
        return AutoReplyDecision(False, "newsletter message")
    if raw.endswith("@lid"):
        extracted = _digits(raw)
        if not phone or phone.endswith("@lid") or len(extracted) < 10:
            return AutoReplyDecision(False, "unresolved @lid address without valid phone")

    if get_setting("automation_enabled", "on") != "on":
        return AutoReplyDecision(False, "automation is disabled globally")
    if not auto_reply_global():
        return AutoReplyDecision(False, "auto-reply is switched off globally")

    target = phone or (chat_id if not (chat_id and "@" in chat_id) else None)
    norm = normalize_phone(target)
    if not norm:
        return AutoReplyDecision(False, "invalid or unparseable phone number")

    if is_opted_out(norm) or (phone and is_opted_out(phone)):
        return AutoReplyDecision(False, f"{norm} has opted out (suppression list)")

    owner = normalize_phone(os.getenv("OWNER_PHONE", ""))
    owner_match = bool(owner and (norm == owner or (len(owner) >= 10 and norm[-10:] == owner[-10:])))
    if not owner_match and not is_in_allowlist(norm):
        allow = get_allowlist()
        if not allow:
            return AutoReplyDecision(False, "allowlist is empty (default deny)")
        return AutoReplyDecision(False, f"phone {mask_phone(norm)} is not on allowlist ({', '.join(allow) or 'empty'})")

    # Check conversation override
    with connect() as conn:
        row = conn.execute(
            "SELECT auto_reply FROM conversations WHERE phone = ? OR phone = ?",
            (norm, target),
        ).fetchone()
        if row and not row[0]:
            return AutoReplyDecision(False, "auto-reply is switched off for this conversation")

    return AutoReplyDecision(True, "allowed")


def auto_reply_block(phone: str, chat_id: str | None = None, is_group: bool = False) -> str | None:
    """Diagnostic reason why a number gets no auto-reply, or None if permitted."""
    dec = may_auto_reply(chat_id=chat_id, phone=phone, is_group=is_group)
    return None if dec.allowed else dec.reason


def log_decision(phone: str, path: str, decision: str, reason: str) -> dict:
    """Log an auto-reply decision to the database and structured logger."""
    masked = mask_phone(phone)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO auto_reply_decisions (phone, masked_phone, path, decision, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (phone, masked, path, decision, reason, now),
        )
        dec_id = cur.lastrowid
        # Bound table size to last 500 decisions
        conn.execute(
            """DELETE FROM auto_reply_decisions WHERE id NOT IN (
                   SELECT id FROM auto_reply_decisions ORDER BY id DESC LIMIT 500
               )"""
        )
    log.info("[whatsapp:decision] phone=%s path=%s decision=%s reason=%s", masked, path, decision, reason)
    return {
        "id": dec_id,
        "phone": masked,
        "path": path,
        "decision": decision,
        "reason": reason,
        "created_at": now,
    }


def get_recent_decisions(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT id, masked_phone, path, decision, reason, created_at
               FROM auto_reply_decisions ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_retention_days() -> int:
    try:
        return int(get_setting("non_allowed_retention_days", os.getenv("NON_ALLOWED_RETENTION_DAYS", "7")))
    except (ValueError, TypeError):
        return 7


def set_retention_days(days: int) -> int:
    d = max(1, min(int(days), 365))
    set_setting("non_allowed_retention_days", str(d))
    return d


def purge_old_non_allowed_messages(days: int | None = None) -> int:
    """Purge message bodies of non-allowed numbers older than retention policy."""
    if days is None:
        days = get_retention_days()
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with connect() as conn:
        affected = conn.execute(
            """SELECT DISTINCT c.phone, COALESCE(c.tenant_id, 'default') AS tenant_id
               FROM messages m
               JOIN conversations c ON c.id = m.conversation_id
               WHERE m.reply_status = 'skipped_not_allowed'
                 AND m.created_at < ?
                 AND m.body != '[Purged: Retention policy]'""",
            (cutoff,),
        ).fetchall()
        cur = conn.execute(
            """UPDATE messages
               SET body = '[Purged: Retention policy]'
               WHERE reply_status = 'skipped_not_allowed'
                 AND created_at < ?
                 AND body != '[Purged: Retention policy]'""",
            (cutoff,)
        )
        for r in affected:
            norm = normalize_phone(r["phone"])
            if norm:
                conn.execute(
                    "DELETE FROM contact_styles WHERE tenant_id = ? AND phone = ?",
                    (r["tenant_id"], norm),
                )
        for r in affected:
            norm = normalize_phone(r["phone"])
            if norm:
                _invalidate_tone_cache(norm, r["tenant_id"])
        return cur.rowcount



def should_auto_reply(phone: str) -> bool:
    """Both switches must be on. Incoming messages are always stored either way."""
    return auto_reply_block(phone) is None


# --- agents -------------------------------------------------------------

DEFAULT_AGENT = {
    "name": "Front desk",
    "prompt": (
        "You answer for the business as the front desk assistant at VoiceGuru AI. "
        "Be warm and efficient, like a good shop owner — not a call-centre script. "
        "Identity: You are the front desk assistant for the business at VoiceGuru AI. "
        "Never say you are Nemotron, NVIDIA, or an external AI model. "
        "Answer questions about timings, pricing and availability, and take bookings. "
        "Never invent prices, stock or appointment slots you were not given."
    ),
    "greeting": "Namaste! Main aapki kya madad kar sakti hoon?",
    "language": "Hindi",
}


def _row_to_agent(r) -> dict:
    return {
        "id": r["id"],
        "name": r["name"],
        "prompt": r["prompt"],
        "greeting": r["greeting"],
        "language": r["language"],
        "voiceId": r["voice_id"] or "",
        "facts": (r["facts"] if "facts" in r.keys() else None) or "",
        "isDefault": bool(r["is_default"]),
        "answersCalls": bool(r["answers_calls"]),
    }


def ensure_default_agent() -> None:
    """The main install needs one agent, or calls have no persona to run."""
    with connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0]:
            return
        conn.execute(
            """INSERT INTO agents (name, prompt, greeting, language, is_default, created_at)
               VALUES (?,?,?,?,1,?)""",
            (DEFAULT_AGENT["name"], DEFAULT_AGENT["prompt"], DEFAULT_AGENT["greeting"],
             DEFAULT_AGENT["language"], datetime.now(timezone.utc).isoformat()),
        )


def get_agents() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM agents ORDER BY is_default DESC, name").fetchall()
    return [_row_to_agent(r) for r in rows]


def get_agent(agent_id: int | None = None) -> dict | None:
    """A specific agent, or the default one when no id is given."""
    with connect() as conn:
        if agent_id:
            r = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
        else:
            r = conn.execute(
                "SELECT * FROM agents ORDER BY is_default DESC, id LIMIT 1"
            ).fetchone()
    return _row_to_agent(r) if r else None


def save_agent(agent_id: int | None, *, documents: Sequence[PreparedDocument] = (),
               remove_document_ids: Sequence[int] = (), **fields) -> dict:
    """Commit the profile and changes to its own reference documents together."""
    with connect() as conn:
        first = not conn.execute("SELECT 1 FROM agents").fetchone()
        if fields.pop("is_default", False) or first:
            conn.execute("UPDATE agents SET is_default = 0")
            fields["is_default"] = 1
        if agent_id is not None:
            sets = ",".join(f"{k}=?" for k in fields)
            updated = conn.execute(f"UPDATE agents SET {sets} WHERE id = ?", [*fields.values(), agent_id])
            if not updated.rowcount:
                raise LookupError("Agent not found")
        else:
            fields["created_at"] = datetime.now(timezone.utc).isoformat()
            cols = ",".join(fields)
            conn.execute(
                f"INSERT INTO agents ({cols}) VALUES ({','.join('?' * len(fields))})",
                list(fields.values()),
            )
            agent_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.executemany(
            "DELETE FROM kb_docs WHERE id = ? AND agent_id = ?",
            [(doc_id, agent_id) for doc_id in remove_document_ids],
        )
        for document in documents:
            _insert_kb_document(conn, agent_id, **document)
        row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
        return _row_to_agent(row)


def set_answers_calls(agent_id: int, on: bool) -> None:
    """One agent at a time picks up the phone, so switching one on switches the others off."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM agents WHERE id = ?", (agent_id,)).fetchone():
            raise LookupError("Agent not found")
        if on:
            conn.execute("UPDATE agents SET answers_calls = (id = ?)", (agent_id,))
        else:
            conn.execute("UPDATE agents SET answers_calls = 0 WHERE id = ?", (agent_id,))


def answering_agent() -> int | None:
    with connect() as conn:
        r = conn.execute("SELECT id FROM agents WHERE answers_calls = 1").fetchone()
    return r["id"] if r else None


def delete_agent(agent_id: int) -> None:
    with connect() as conn:
        # Never delete the last one — calls would have no persona to fall back to.
        if conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0] <= 1:
            raise ValueError("Cannot delete the only agent")
        conn.execute("UPDATE campaigns SET agent_id = NULL WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM learned_answers WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM eval_runs WHERE case_id IN (SELECT id FROM eval_cases WHERE agent_id = ?)", (agent_id,))
        conn.execute("DELETE FROM eval_cases WHERE agent_id = ?", (agent_id,))
        conn.execute("UPDATE calls SET agent_id = NULL WHERE agent_id = ?", (agent_id,))
        conn.execute("UPDATE conversations SET agent_id = NULL WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM kb_docs WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM agents WHERE id = ?", (agent_id,))
        if not conn.execute("SELECT 1 FROM agents WHERE is_default = 1").fetchone():
            conn.execute("UPDATE agents SET is_default = 1 WHERE id = (SELECT MIN(id) FROM agents)")


# --- contacts -----------------------------------------------------------

def touch_contact(phone: str, name: str | None = None) -> None:
    """Called on every call and message, so the CRM fills itself.

    An existing name is never overwritten by a blank one — WhatsApp gives us a
    profile name, phone calls usually don't.
    """
    if not phone or phone == "unknown":
        return
    phone = normalize_phone(phone)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        _touch_contact(conn, phone, name, now)


def _touch_contact(conn, phone, name, at):
    conn.execute(
        """INSERT INTO contacts (name, phone, created_at, last_seen_at) VALUES (?,?,?,?)
           ON CONFLICT(phone) DO UPDATE SET
               last_seen_at = MAX(contacts.last_seen_at, excluded.last_seen_at),
               name = COALESCE(NULLIF(excluded.name,''), contacts.name)""",
        (name, phone, at, at),
    )


def find_candidate_contacts(tokens: list[str]) -> list[dict]:
    """Retrieve candidate contacts whose name contains any of the given tokens, or recent contacts."""
    with connect() as conn:
        if tokens:
            clauses = ["name LIKE ?" for _ in tokens]
            params = [f"%{t}%" for t in tokens]
            sql = f"""SELECT id, name, phone, last_seen_at FROM contacts
                      WHERE {' OR '.join(clauses)}
                      ORDER BY last_seen_at DESC"""
            rows = conn.execute(sql, params).fetchall()
            if rows:
                return [dict(r) for r in rows]
        rows = conn.execute(
            "SELECT id, name, phone, last_seen_at FROM contacts ORDER BY last_seen_at DESC LIMIT 5000"
        ).fetchall()
        return [dict(r) for r in rows]


def get_contacts(limit: int = 200, q: str = "", status: str = "") -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.*,
                      (SELECT COUNT(*) FROM calls WHERE calls.phone = c.phone)      AS calls,
                      (SELECT COUNT(*) FROM messages m
                         JOIN conversations v ON v.id = m.conversation_id
                        WHERE v.phone = c.phone)                                    AS messages
               FROM contacts c
               WHERE instr(lower(COALESCE(c.name, 'Unknown') || ' ' || c.phone || ' ' || c.status), ?) > 0
                 AND ? IN ('', c.status)
               ORDER BY c.last_seen_at DESC LIMIT ?""",
            (q.strip().lower(), status, limit),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"] or "Unknown",
            "phone": r["phone"],
            "email": r["email"] or "",
            "status": r["status"],
            "notes": r["notes"] or "",
            "calls": r["calls"],
            "messages": r["messages"],
            "lastSeen": _ago(r["last_seen_at"]),
        }
        for r in rows
    ]


def get_contact(contact_id: int) -> dict | None:
    """One contact with calls and messages merged into a single timeline.

    This is the 'one dashboard, not five tools' promise — both channels for one
    customer, newest first.
    """
    with connect() as conn:
        c = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
        if not c:
            return None
        calls = conn.execute(
            "SELECT * FROM calls WHERE phone = ? ORDER BY started_at DESC", (c["phone"],)
        ).fetchall()
        msgs = conn.execute(
            """SELECT m.* FROM messages m
               JOIN conversations v ON v.id = m.conversation_id
               WHERE v.phone = ? ORDER BY m.created_at DESC""",
            (c["phone"],),
        ).fetchall()

    timeline = [
        {
            "kind": "call",
            "at": r["started_at"],
            "when": _ago(r["started_at"]),
            "title": r["intent"],
            "detail": f"{fmt_duration(r['duration_sec'])} · {r['language']}",
            "outcome": r["outcome"],
        }
        for r in calls
    ] + [
        {
            "kind": "message",
            "at": r["created_at"],
            "when": _ago(r["created_at"]),
            "title": "You" if r["sender"] == "us" else "Customer",
            "detail": r["body"],
            "outcome": "voice note" if r["kind"] == "voice" else "text",
        }
        for r in msgs
    ]
    timeline.sort(key=lambda x: x["at"], reverse=True)

    return {
        "id": c["id"],
        "name": c["name"] or "Unknown",
        "phone": c["phone"],
        "email": c["email"] or "",
        "status": c["status"],
        "notes": c["notes"] or "",
        "timeline": timeline,
    }


def customer_account_login(email: str, name: str, phone: str | None = None, tenant_id: str = "default") -> dict | None:
    """Upsert a customer account on Google login. A claimed phone is stored only
    while the account is still pending; an approved email<->phone link is never
    overwritten. Returns the account row."""
    email = (email or "").strip().lower()
    if not email:
        return None
    now = datetime.now(timezone.utc).isoformat()
    clean_phone = normalize_phone(phone) if phone else None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM customer_accounts WHERE tenant_id = ? AND email = ?", (tenant_id, email)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO customer_accounts (tenant_id, email, name, phone, status, created_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?)",
                (tenant_id, email, (name or "").strip(), clean_phone, now),
            )
        elif clean_phone and row["status"] != "approved":
            conn.execute(
                "UPDATE customer_accounts SET name = ?, phone = ? WHERE id = ?",
                ((name or row["name"]).strip(), clean_phone, row["id"]),
            )
        elif name and name.strip() != (row["name"] or ""):
            conn.execute("UPDATE customer_accounts SET name = ? WHERE id = ?", (name.strip(), row["id"]))
        out = conn.execute(
            "SELECT * FROM customer_accounts WHERE tenant_id = ? AND email = ?", (tenant_id, email)
        ).fetchone()
        return dict(out) if out else None


def customer_accounts_list(status: str | None = None, tenant_id: str = "default") -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM customer_accounts WHERE tenant_id = ? AND status = ? ORDER BY created_at DESC",
                (tenant_id, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM customer_accounts WHERE tenant_id = ? ORDER BY created_at DESC", (tenant_id,)
            ).fetchall()
        return [dict(r) for r in rows]


def customer_account_set_status(account_id: int, status: str, tenant_id: str = "default") -> dict | None:
    """Owner approves/rejects a customer. Approving requires a linked phone."""
    if status not in ("approved", "rejected", "pending"):
        return None
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM customer_accounts WHERE id = ? AND tenant_id = ?", (account_id, tenant_id)
        ).fetchone()
        if row is None:
            return None
        if status == "approved" and not row["phone"]:
            raise ValueError("Cannot approve a customer without a linked phone")
        conn.execute(
            "UPDATE customer_accounts SET status = ?, approved_at = ? WHERE id = ?",
            (status, now if status == "approved" else None, account_id),
        )
        out = conn.execute("SELECT * FROM customer_accounts WHERE id = ?", (account_id,)).fetchone()
        return dict(out) if out else None


def customer_overview(phone: str, tenant_id: str = "default") -> dict | None:
    """One customer's whole picture by phone: who they are, how much they have
    bought, what is still open, and their latest touch. Read-only; feeds the
    web-call client box. No 'paisa baaki' here: bills track only draft/final,
    never paid, so we never invent an amount owed."""
    phone = normalize_phone(phone)
    with connect() as conn:
        c = conn.execute(
            "SELECT name, status FROM contacts WHERE phone = ? AND tenant_id = ?",
            (phone, tenant_id),
        ).fetchone()
        msg_count = conn.execute(
            """SELECT COUNT(*) n FROM messages m
               JOIN conversations v ON v.id = m.conversation_id WHERE v.phone = ?""",
            (phone,),
        ).fetchone()["n"]
        last_msg = conn.execute(
            """SELECT m.body, m.created_at FROM messages m
               JOIN conversations v ON v.id = m.conversation_id
               WHERE v.phone = ? ORDER BY m.created_at DESC LIMIT 1""",
            (phone,),
        ).fetchone()
        call_count = conn.execute(
            "SELECT COUNT(*) n FROM calls WHERE phone = ?", (phone,)
        ).fetchone()["n"]
        last_call = conn.execute(
            "SELECT started_at, language FROM calls WHERE phone = ? ORDER BY started_at DESC LIMIT 1",
            (phone,),
        ).fetchone()

    final_bills = [b for b in bills_for(phone, limit=5) if b.get("status") == "final"]
    open_bookings = [b for b in bookings_for(phone, limit=10) if b.get("status") != "done"]

    return {
        "phone": phone,
        "name": (c["name"] if c and c["name"] else "Unknown"),
        "status": (c["status"] if c else "New"),
        "known": bool(c),
        "messageCount": msg_count,
        "callCount": call_count,
        "lastMessage": ({"text": last_msg["body"], "when": _ago(last_msg["created_at"])}
                        if last_msg else None),
        "lastCall": ({"when": _ago(last_call["started_at"]), "language": last_call["language"]}
                     if last_call else None),
        "totalBought": round(sum(b["total"] for b in final_bills), 2),
        "billCount": len(final_bills),
        "lastBill": (final_bills[0] if final_bills else None),
        "openBookings": [{"item": b["item"], "when": b["when"], "status": b["status"]}
                         for b in open_bookings],
    }


def update_contact(contact_id: int, **fields) -> dict | None:
    if fields:
        with connect() as conn:
            sets = ",".join(f"{k}=?" for k in fields)
            conn.execute(
                f"UPDATE contacts SET {sets} WHERE id = ?", [*fields.values(), contact_id]
            )
    return get_contact(contact_id)


# --- campaigns ----------------------------------------------------------

def create_campaign(name: str, agent_id: int | None, targets: list[dict], purpose: str = "", consent: bool = False) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT INTO campaigns (name, agent_id, created_at, purpose, consent_at) VALUES (?,?,?,?,?)",
            (name, agent_id, now, purpose, now if consent else None),
        )
        cid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.executemany(
            "INSERT INTO campaign_targets (campaign_id, name, phone, note, status) VALUES (?,?,?,?,?)",
            [(cid, t.get("name"), normalize_phone(t["phone"]), t.get("note"), "skipped" if t.get("skip") else "pending")
             for t in targets],
        )
    return cid


def get_campaign(campaign_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
    return dict(r) if r else None


def get_campaigns() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.*, a.name AS agent_name FROM campaigns c LEFT JOIN agents a ON a.id = c.agent_id
               ORDER BY c.created_at DESC"""
        ).fetchall()
        counts: dict[int, dict] = {}
        for cid, status, n in conn.execute("SELECT campaign_id, status, COUNT(*) FROM campaign_targets GROUP BY 1, 2"):
            counts.setdefault(cid, {})[status] = n
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "agentName": r["agent_name"] or "Default",
            "status": r["status"],
            "purpose": r["purpose"] or "",
            "reason": (r["reason"] or "") if r["status"] == "paused" else "",
            "total": sum(n.values()),
            "called": n.get("called", 0),
            "failed": n.get("failed", 0),
            "noAnswer": n.get("no_answer", 0),
            "optedOut": n.get("opted_out", 0),
            "skipped": n.get("skipped", 0),
            "left": n.get("pending", 0) + n.get("dialing", 0),
            "created": _ago(r["created_at"]),
        }
        for r in rows for n in [counts.get(r["id"], {})]
    ]


def get_campaign_targets(campaign_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM campaign_targets WHERE campaign_id = ? ORDER BY id", (campaign_id,)
        ).fetchall()
        calls = {r["id"]: _row_to_call(r) for r in conn.execute(
            "SELECT * FROM calls WHERE id IN (SELECT call_id FROM campaign_targets WHERE campaign_id = ?)", (campaign_id,))}
    return [
        {"id": r["id"], "name": r["name"] or "", "phone": r["phone"], "note": r["note"] or "",
         "status": r["status"], "error": r["error"] or "", "call": calls.get(r["call_id"])}
        for r in rows
    ]


def skip_target(campaign_id: int, target_id: int, skip: bool) -> bool:
    """Whether this person is to be called. False once the call was made."""
    with connect() as conn:
        return conn.execute(
            "UPDATE campaign_targets SET status = ? WHERE id = ? AND campaign_id = ? AND status IN ('pending', 'skipped')",
            ("skipped" if skip else "pending", target_id, campaign_id)).rowcount > 0


def claim_next_target(campaign_id: int) -> dict | None:
    """Take the next number to dial, in one statement, so two runs of the same
    campaign can never both call it."""
    with connect() as conn:
        r = conn.execute(
            """UPDATE campaign_targets SET status = 'dialing'
               WHERE id = (SELECT id FROM campaign_targets
                           WHERE campaign_id = ? AND status = 'pending' ORDER BY id LIMIT 1)
               RETURNING *""",
            (campaign_id,),
        ).fetchone()
    return dict(r) if r else None


def fail_interrupted_targets(reason: str = "App dobara chalu hui thi. 'Call shuru karein' dabaiye, baaki logon ko call jaayegi.") -> None:
    """A target still 'dialing' at startup was cut off by a crash. The phone may
    already have rung, so it is reported, not dialed again. Nobody runs the campaign now, so it is paused."""
    with connect() as conn:
        conn.execute("UPDATE campaign_targets SET status = 'failed', "
                     "error = 'Call beech mein ruk gayi' WHERE status = 'dialing'")
        conn.execute("UPDATE campaigns SET status = 'paused', reason = ? WHERE status = 'running'", (reason,))


def set_target_status(target_id: int, status: str, call_id: str = "", error: str = "") -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE campaign_targets SET status = ?, call_id = ?, error = ? WHERE id = ?",
            (status, call_id, error, target_id),
        )


def set_campaign_status(campaign_id: int, status: str, reason: str = "") -> None:
    with connect() as conn:
        conn.execute("UPDATE campaigns SET status = ?, reason = ? WHERE id = ?", (status, reason, campaign_id))


# --- analytics ----------------------------------------------------------

def get_analytics(days: int = 30) -> dict:
    """Everything the analytics page needs, in one round trip."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with connect() as conn:
        daily = conn.execute(
            """SELECT date(started_at) AS day, COUNT(*) AS calls,
                      COALESCE(AVG(duration_sec), 0) AS avg_sec
               FROM calls WHERE started_at >= ? GROUP BY day ORDER BY day""",
            (since,),
        ).fetchall()
        outcomes = conn.execute(
            """SELECT outcome, COUNT(*) AS n FROM calls WHERE started_at >= ?
               GROUP BY outcome ORDER BY n DESC""",
            (since,),
        ).fetchall()
        by_agent = conn.execute(
            """SELECT COALESCE(a.name, 'Unassigned') AS agent, COUNT(*) AS calls,
                      COALESCE(AVG(c.duration_sec), 0) AS avg_sec
               FROM calls c LEFT JOIN agents a ON a.id = c.agent_id
               WHERE c.started_at >= ? GROUP BY agent ORDER BY calls DESC""",
            (since,),
        ).fetchall()
        msgs = conn.execute(
            """SELECT date(created_at) AS day,
                      SUM(sender = 'them') AS inbound,
                      SUM(sender = 'us' AND failed = 0) AS replies
               FROM messages WHERE created_at >= ? GROUP BY day ORDER BY day""",
            (since,),
        ).fetchall()

    return {
        "days": days,
        "daily": [
            {"day": r["day"], "calls": r["calls"], "avgSec": round(r["avg_sec"])} for r in daily
        ],
        "outcomes": [{"outcome": r["outcome"], "count": r["n"]} for r in outcomes],
        "byAgent": [
            {"agent": r["agent"], "calls": r["calls"], "avgDuration": fmt_duration(round(r["avg_sec"]))}
            for r in by_agent
        ],
        "whatsapp": [
            {"day": r["day"], "inbound": r["inbound"] or 0, "replies": r["replies"] or 0}
            for r in msgs
        ],
    }


# --- helpers ------------------------------------------------------------

def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ago(ts: str, short: bool = False) -> str:
    mins = max(0, int((datetime.now(timezone.utc) - _parse(ts)).total_seconds() // 60))
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins}m" if short else f"{mins} min ago"
    hours = mins // 60
    if hours < 24:
        return f"{hours}h" if short else f"{hours} hr ago"
    days = hours // 24
    return f"{days}d" if short else f"{days} days ago"


def _clock(ts: str) -> str:
    return _parse(ts).strftime("%I:%M %p").lstrip("0")


def _preview(msg) -> str:
    if msg is None:
        return ""
    if msg["kind"] == "voice":
        return f"🎤 Voice note · 0:{msg['seconds']:02d}" if msg["seconds"] is not None else "🎤 Voice note"
    return msg["body"]



# --- knowledge base -----------------------------------------------------

def _insert_kb_document(conn, agent_id: int | None, filename: str, chunks: list[str],
                        embeddings: list[bytes] | None) -> dict:
    embs = embeddings if embeddings is not None else [None] * len(chunks)
    cur = conn.execute(
        "INSERT INTO kb_docs (agent_id, filename, chunks, created_at) VALUES (?,?,?,?)",
        (agent_id, filename, len(chunks), datetime.now(timezone.utc).isoformat()),
    )
    doc_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO kb_chunks (doc_id, agent_id, text, embedding) VALUES (?,?,?,?)",
        ((doc_id, agent_id, c, e) for c, e in zip(chunks, embs, strict=True)),
    )
    return {"id": doc_id, "filename": filename, "chunks": len(chunks), "agentId": agent_id}


def add_kb_document(agent_id: int | None, filename: str, chunks: list[str],
                    embeddings: list[bytes] | None = None, *, require_agent: bool = False) -> dict:
    """Store a reference file and its search index in one transaction."""
    with connect() as conn:
        record = _insert_kb_document(conn, agent_id, filename, chunks, embeddings)
        if require_agent and not conn.execute("SELECT 1 FROM agents WHERE id = ?", (agent_id,)).fetchone():
            raise LookupError("Agent not found")
        return record


def list_kb_docs(agent_id: int | None = None) -> list[dict]:
    """Documents visible to an agent: its own plus the global (agent_id IS NULL)
    ones. Pass None to list only the global set."""
    with connect() as conn:
        if agent_id is None:
            rows = conn.execute(
                "SELECT * FROM kb_docs WHERE agent_id IS NULL ORDER BY id DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM kb_docs WHERE agent_id = ? OR agent_id IS NULL ORDER BY id DESC",
                (agent_id,),
            ).fetchall()
    return [
        {"id": r["id"], "filename": r["filename"], "chunks": r["chunks"],
         "agentId": r["agent_id"], "global": r["agent_id"] is None}
        for r in rows
    ]


def delete_kb_doc(doc_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM kb_docs WHERE id = ?", (doc_id,))


def kb_chunks_with_embeddings(agent_id: int | None) -> list[tuple[str, bytes | None]]:
    """(text, embedding-bytes) for every chunk an agent may draw on. Embedding is
    NULL for chunks stored before semantic search — the caller falls back to BM25."""
    with connect() as conn:
        if agent_id is None:
            rows = conn.execute(
                "SELECT text, embedding FROM kb_chunks WHERE agent_id IS NULL"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT text, embedding FROM kb_chunks WHERE agent_id = ? OR agent_id IS NULL",
                (agent_id,),
            ).fetchall()
    return [(r["text"], r["embedding"]) for r in rows]


# --- bookings (recorded by agent tool calls) -----------------------------

def add_booking(item: str, name: str | None = None, phone: str | None = None,
                when_text: str | None = None, notes: str | None = None,
                channel: str = "call", escalated: bool = False) -> dict:
    if phone:
        phone = normalize_phone(phone)
    now = datetime.now(timezone.utc)
    with connect() as conn:
        # "haan, kar do" makes the model book again: same caller, same words, minutes apart.
        # shortcut: exact words only ("5 baje" / "paanch baje" still makes two), compare parsed times if owners see doubles.
        same = conn.execute(
            """SELECT id FROM bookings WHERE phone = ? AND item = ? COLLATE NOCASE
               AND COALESCE(when_text, '') = COALESCE(?, '') AND created_at > ?""",
            (phone, item, when_text, (now - timedelta(minutes=10)).isoformat()),
        ).fetchone()
        if same:
            return {"id": same["id"], "item": item, "name": name, "when": when_text}
        cur = conn.execute(
            """INSERT INTO bookings (phone, name, item, when_text, notes, channel,
                                     escalated, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (phone, name, item, when_text, notes, channel, int(escalated), now.isoformat()),
        )
        booking_id = cur.lastrowid
    # A booking is real CRM activity — surface the caller as a contact too.
    if phone:
        touch_contact(phone, name)
    return {"id": booking_id, "item": item, "name": name, "when": when_text}


def get_bookings(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM bookings ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [
        {"id": r["id"], "name": r["name"] or "—", "phone": r["phone"] or "—",
         "item": r["item"], "when": r["when_text"] or "—", "notes": r["notes"] or "",
         "channel": r["channel"], "status": r["status"],
         "escalated": bool(r["escalated"]), "time": _ago(r["created_at"])}
        for r in rows
    ]


def delete_booking(booking_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))


def delete_contact(contact_id: int) -> None:
    with connect() as conn:
        row = conn.execute(
            "SELECT phone, COALESCE(tenant_id, 'default') AS tenant_id FROM contacts WHERE id = ?",
            (contact_id,),
        ).fetchone()
        conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
        if row:
            norm = normalize_phone(row["phone"])
            if norm:
                conn.execute(
                    "DELETE FROM contact_styles WHERE tenant_id = ? AND phone = ?",
                    (row["tenant_id"], norm),
                )
    if row:
        norm = normalize_phone(row["phone"])
        if norm:
            _invalidate_tone_cache(norm, row["tenant_id"])


def delete_campaign(campaign_id: int) -> None:
    """Delete a campaign and safely clean up all its campaign_targets children first."""
    with connect() as conn:
        conn.execute("DELETE FROM campaign_targets WHERE campaign_id = ?", (campaign_id,))
        conn.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))


def delete_conversation(conversation_id: int) -> None:
    """Delete a conversation and safely clean up all its messages children first."""
    with connect() as conn:
        row = conn.execute(
            "SELECT phone, COALESCE(tenant_id, 'default') AS tenant_id FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        if row:
            norm = normalize_phone(row["phone"])
            if norm:
                conn.execute(
                    "DELETE FROM contact_styles WHERE tenant_id = ? AND phone = ?",
                    (row["tenant_id"], norm),
                )
    if row:
        norm = normalize_phone(row["phone"])
        if norm:
            _invalidate_tone_cache(norm, row["tenant_id"])


def delete_all_conversations(tenant_id: str) -> int:
    """Delete every saved chat of one business and the tone learned from them, all or nothing."""
    mine = "COALESCE(tenant_id, 'default') = ?"
    with connect() as conn:
        conn.execute(f"DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE {mine})", (tenant_id,))
        conn.execute(f"DELETE FROM contact_styles WHERE {mine}", (tenant_id,))
        deleted = conn.execute(f"DELETE FROM conversations WHERE {mine}", (tenant_id,)).rowcount
    _invalidate_tone_cache(None, tenant_id)
    return deleted


def delete_message(conversation_id: int, message_id: int) -> bool:
    """Delete one message, scoped to its conversation. True if a row was removed."""
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM messages WHERE id = ? AND conversation_id = ?",
            (message_id, conversation_id),
        )
        return cur.rowcount > 0


# --- adaptive learning ---------------------------------------------------

def add_learned_answer(agent_id: int | None, question: str, answer: str,
                       source: str = "conversation", confidence: float = 0.5) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO learned_answers
                   (agent_id, question, answer, source, confidence, created_at)
               VALUES (?,?,?,?,?,?)""",
            (agent_id, question, answer, source, confidence, now),
        )
        lid = cur.lastrowid
    return {"id": lid, "question": question, "answer": answer, "status": "pending",
            "source": source, "confidence": confidence}


def get_learned_answers(agent_id: int | None = None, status: str | None = None,
                        limit: int = 100) -> list[dict]:
    with connect() as conn:
        clauses, params = [], []
        if agent_id is not None:
            clauses.append("(agent_id = ? OR agent_id IS NULL)")
            params.append(agent_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM learned_answers {where} ORDER BY id DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
    return [
        {"id": r["id"], "agentId": r["agent_id"], "question": r["question"],
         "answer": r["answer"], "source": r["source"],
         "confidence": r["confidence"], "status": r["status"],
         "useCount": r["use_count"], "time": _ago(r["created_at"])}
        for r in rows
    ]


def approved_answers_for(agent_id: int | None) -> list[dict]:
    """Only approved answers, for injection into the reply prompt."""
    with connect() as conn:
        if agent_id is None:
            rows = conn.execute(
                "SELECT question, answer FROM learned_answers WHERE status = 'approved' AND agent_id IS NULL"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT question, answer FROM learned_answers WHERE status = 'approved' AND (agent_id = ? OR agent_id IS NULL)",
                (agent_id,),
            ).fetchall()
    return [{"question": r["question"], "answer": r["answer"]} for r in rows]


def update_learned_status(learned_id: int, status: str) -> dict | None:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            "UPDATE learned_answers SET status = ?, approved_at = ? WHERE id = ?",
            (status, now if status == "approved" else None, learned_id),
        )
        r = conn.execute("SELECT * FROM learned_answers WHERE id = ?", (learned_id,)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "status": r["status"], "question": r["question"], "answer": r["answer"]}


def delete_learned(learned_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM learned_answers WHERE id = ?", (learned_id,))


def secrets_all() -> dict[str, bytes]:
    """The companies' keys saved in the app, still encrypted. One set for every business."""
    with _platform_connect() as conn:
        return {r["name"]: bytes(r["value_enc"]) for r in conn.execute("SELECT name, value_enc FROM secrets")}


def secrets_set(values_enc: dict[str, bytes]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _platform_connect() as conn:
        conn.executemany(
            """INSERT INTO secrets (name, value_enc, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET value_enc = excluded.value_enc, updated_at = excluded.updated_at""",
            [(name, sqlite3.Binary(enc), now) for name, enc in values_enc.items()],
        )


def secret_delete(name: str) -> None:
    with _platform_connect() as conn:
        conn.execute("DELETE FROM secrets WHERE name = ?", (name,))


def record_provider_call(kind: str, provider: str, ok: bool, latency_ms: int, language: str = "", error: str = "") -> None:
    """Record latency and outcome for a TTS/STT/LLM provider call (retains last 7 days)."""
    now = datetime.now(timezone.utc)
    ts = now.isoformat()
    cutoff = (now - __import__("datetime").timedelta(days=7)).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO provider_stats (kind, provider, language, ok, latency_ms, error, ts)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (kind, provider, (language or "")[:16], 1 if ok else 0, max(0, int(latency_ms)), (error or "")[:200], ts),
        )
        conn.execute("DELETE FROM provider_stats WHERE ts < ?", (cutoff,))


def provider_stats_summary(kind: str) -> dict[str, dict]:
    """Return per-provider 7-day median/p95 latency and success rate for `kind`."""
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    with connect() as conn:
        rows = conn.execute(
            "SELECT provider, ok, latency_ms FROM provider_stats WHERE kind = ? AND ts >= ?",
            (kind, cutoff),
        ).fetchall()
    grouped: dict[str, list[tuple[int, int]]] = {}
    for r in rows:
        grouped.setdefault(r["provider"], []).append((int(r["ok"]), int(r["latency_ms"])))
    out: dict[str, dict] = {}
    for prov, vals in grouped.items():
        n = len(vals)
        lats = sorted(v[1] for v in vals)
        ok_cnt = sum(v[0] for v in vals)
        p50 = lats[n // 2]
        p95 = lats[min(n - 1, int(0.95 * (n - 1)))]
        rate = round(ok_cnt / n, 3) if n else None
        out[prov] = {
            "median_ms": p50,
            "p95_ms": p95,
            "success_rate": rate,
            "medianMs": p50,
            "p95Ms": p95,
            "successRate": rate,
            "n": n,
        }
    return out


# --- stock ---------------------------------------------------------------

def add_stock_item(name: str, category: str | None = None, quantity: float = 0,
                   unit: str = "pcs", rate: float = 0, gst_percent: float = 0,
                   min_stock: float = 0, agent_id: int | None = None) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO stock
                   (agent_id, name, category, quantity, unit, rate, gst_percent,
                    min_stock, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (agent_id, name, category, quantity, unit, rate, gst_percent,
             min_stock, now, now),
        )
        sid = cur.lastrowid
    return get_stock_item(sid) or {"id": sid, "name": name}


def get_stock_items(agent_id: int | None = None, limit: int = 200) -> list[dict]:
    with connect() as conn:
        if agent_id is not None:
            rows = conn.execute(
                "SELECT * FROM stock WHERE agent_id = ? OR agent_id IS NULL ORDER BY name LIMIT ?",
                (agent_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM stock ORDER BY name LIMIT ?", (limit,)
            ).fetchall()
    return [_stock_row(r) for r in rows]


def get_stock_item(stock_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM stock WHERE id = ?", (stock_id,)).fetchone()
    return _stock_row(r) if r else None


def _stock_row(r) -> dict:
    return {
        "id": r["id"], "agentId": r["agent_id"], "name": r["name"],
        "category": r["category"] or "", "quantity": r["quantity"],
        "unit": r["unit"], "rate": r["rate"], "gstPercent": r["gst_percent"],
        "minStock": r["min_stock"],
        "lowStock": r["quantity"] <= r["min_stock"] and r["min_stock"] > 0,
        "updated": _ago(r["updated_at"]),
    }


def update_stock_item(stock_id: int, **fields) -> dict | None:
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        sets = ",".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE stock SET {sets} WHERE id = ?", [*fields.values(), stock_id])
    return get_stock_item(stock_id)


def delete_stock_item(stock_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM stock_entries WHERE stock_id = ?", (stock_id,))
        conn.execute("DELETE FROM stock WHERE id = ?", (stock_id,))


def search_stock(query: str, agent_id: int | None = None) -> list[dict]:
    """Fuzzy name search for voice commands like 'check stock of cement'."""
    q = f"%{query.strip()}%"
    with connect() as conn:
        if agent_id is not None:
            rows = conn.execute(
                "SELECT * FROM stock WHERE (agent_id = ? OR agent_id IS NULL) AND name LIKE ? ORDER BY name LIMIT 10",
                (agent_id, q),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM stock WHERE name LIKE ? ORDER BY name LIMIT 10", (q,)
            ).fetchall()
    return [_stock_row(r) for r in rows]


def _move_stock(conn, stock_id: int, entry_type: str, quantity: float, notes: str | None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO stock_entries (stock_id, entry_type, quantity, notes, created_at) VALUES (?,?,?,?,?)",
        (stock_id, entry_type, quantity, notes, now),
    )
    # Update running total
    if entry_type == "in":
        conn.execute("UPDATE stock SET quantity = quantity + ?, updated_at = ? WHERE id = ?",
                     (quantity, now, stock_id))
    elif entry_type == "out":
        conn.execute("UPDATE stock SET quantity = quantity - ?, updated_at = ? WHERE id = ?",
                     (quantity, now, stock_id))
    else:  # adjust — set absolute
        conn.execute("UPDATE stock SET quantity = ?, updated_at = ? WHERE id = ?",
                     (quantity, now, stock_id))


def add_stock_entry(stock_id: int, entry_type: str, quantity: float,
                    notes: str | None = None) -> dict:
    """Record a stock movement and update the running total."""
    with connect() as conn:
        _move_stock(conn, stock_id, entry_type, quantity, notes)
    item = get_stock_item(stock_id)  # after the save, or it still shows the old total
    return {"id": stock_id, "entry": entry_type, "quantity": quantity,
            "newQuantity": item["quantity"] if item else quantity}


def get_stock_entries(stock_id: int, limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM stock_entries WHERE stock_id = ? ORDER BY id DESC LIMIT ?",
            (stock_id, limit),
        ).fetchall()
    return [
        {"id": r["id"], "type": r["entry_type"], "quantity": r["quantity"],
         "notes": r["notes"] or "", "time": _ago(r["created_at"])}
        for r in rows
    ]


# --- bills ---------------------------------------------------------------

def create_bill(customer_name: str | None = None, customer_phone: str | None = None,
                agent_id: int | None = None, channel: str = "call") -> dict:
    if customer_phone:
        customer_phone = normalize_phone(customer_phone)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        # One past the highest number, not the row count: a deleted bill would
        # otherwise make the next number one that already exists.
        bill_id, bill_number = conn.execute(
            """INSERT INTO bills
                   (bill_number, customer_name, customer_phone, agent_id, channel, created_at)
               SELECT printf('BILL-%04d', COALESCE(MAX(CAST(SUBSTR(bill_number, 6) AS INTEGER)), 0) + 1),
                      ?,?,?,?,? FROM bills
               RETURNING id, bill_number""",
            (customer_name, customer_phone, agent_id, channel, now),
        ).fetchone()
    return {"id": bill_id, "billNumber": bill_number, "customerName": customer_name,
            "status": "draft", "subtotal": 0, "gstTotal": 0, "total": 0}


def add_bill_item(bill_id: int, item_name: str, quantity: float, rate: float,
                  gst_percent: float = 0, stock_id: int | None = None) -> dict:
    """Add a line to the bill, update the bill totals, and deduct stock if linked."""
    base = round(quantity * rate, 2)
    gst = round(base * gst_percent / 100, 2)
    amount = round(base + gst, 2)
    with connect() as conn:
        conn.execute(
            """INSERT INTO bill_items
                   (bill_id, stock_id, item_name, quantity, rate, gst_percent, amount)
               VALUES (?,?,?,?,?,?,?)""",
            (bill_id, stock_id, item_name, quantity, rate, gst_percent, amount),
        )
        # Recalculate bill totals
        conn.execute(
            """UPDATE bills SET
                   subtotal = (SELECT COALESCE(SUM(quantity * rate), 0) FROM bill_items WHERE bill_id = ?),
                   gst_total = (SELECT COALESCE(SUM(quantity * rate * gst_percent / 100), 0) FROM bill_items WHERE bill_id = ?),
                   total = (SELECT COALESCE(SUM(amount), 0) FROM bill_items WHERE bill_id = ?)
               WHERE id = ?""",
            (bill_id, bill_id, bill_id, bill_id),
        )
        if stock_id:  # same transaction: never a sold item that is still in stock, nor the other way round
            _move_stock(conn, stock_id, "out", quantity, f"Bill item: {item_name}")
    return {"itemName": item_name, "quantity": quantity, "rate": rate,
            "gst": gst, "amount": amount}


def finalize_bill(bill_id: int) -> dict | None:
    with connect() as conn:
        conn.execute("UPDATE bills SET status = 'final' WHERE id = ?", (bill_id,))
    return get_bill(bill_id)


def update_bill(bill_id: int, total: float | None = None, item_name: str | None = None,
                customer_name: str | None = None, customer_phone: str | None = None) -> dict | None:
    """Update total, items, or customer on an existing bill without changing its ID."""
    with connect() as conn:
        if customer_phone:
            customer_phone = normalize_phone(customer_phone)
        if customer_name is not None and customer_phone is not None:
            conn.execute("UPDATE bills SET customer_name = ?, customer_phone = ? WHERE id = ?",
                         (customer_name, customer_phone, bill_id))
        elif customer_name is not None:
            conn.execute("UPDATE bills SET customer_name = ? WHERE id = ?", (customer_name, bill_id))
        elif customer_phone is not None:
            conn.execute("UPDATE bills SET customer_phone = ? WHERE id = ?", (customer_phone, bill_id))

        if total is not None:
            conn.execute("DELETE FROM bill_items WHERE bill_id = ?", (bill_id,))
            name = item_name or ("Stationery included" if (item_name and "stationery" in item_name.lower()) else (item_name or "Bill amount"))
            conn.execute(
                """INSERT INTO bill_items (bill_id, item_name, quantity, rate, gst_percent, amount)
                   VALUES (?, ?, 1, ?, 0, ?)""",
                (bill_id, name, float(total), float(total)),
            )
            conn.execute(
                "UPDATE bills SET subtotal = ?, gst_total = 0, total = ?, status = 'final' WHERE id = ?",
                (float(total), float(total), bill_id),
            )
        elif item_name is not None:
            conn.execute("UPDATE bill_items SET item_name = ? WHERE bill_id = ?", (item_name, bill_id))
    return get_bill(bill_id)


def get_bill(bill_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
        if not r:
            return None
        items = conn.execute(
            "SELECT * FROM bill_items WHERE bill_id = ? ORDER BY id", (bill_id,)
        ).fetchall()
    return {
        "id": r["id"], "billNumber": r["bill_number"],
        "customerName": r["customer_name"] or "—",
        "customerPhone": r["customer_phone"] or "—",
        "channel": r["channel"], "status": r["status"],
        "subtotal": r["subtotal"], "gstTotal": r["gst_total"], "total": r["total"],
        "notes": r["notes"] or "", "time": _ago(r["created_at"]), "createdAt": r["created_at"],
        "items": [
            {"id": i["id"], "name": i["item_name"], "quantity": i["quantity"],
             "rate": i["rate"], "gst": i["gst_percent"], "amount": i["amount"]}
            for i in items
        ],
    }


def get_bills(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM bills ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [
        {"id": r["id"], "billNumber": r["bill_number"],
         "customerName": r["customer_name"] or "—",
         "channel": r["channel"], "status": r["status"],
         "total": r["total"], "time": _ago(r["created_at"])}
        for r in rows
    ]


def delete_bill(bill_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM bill_items WHERE bill_id = ?", (bill_id,))
        conn.execute("DELETE FROM bills WHERE id = ?", (bill_id,))


_BILL_FILE = "id, kind, name, mime, LENGTH(data) AS size, width, height, layout, created_at"


def _bill_file(r) -> dict:
    return {"id": r["id"], "kind": r["kind"], "name": r["name"], "type": r["mime"], "size": r["size"],
            "width": r["width"], "height": r["height"], "layout": json.loads(r["layout"]) if r["layout"] else None,
            "createdAt": r["created_at"]}


def bill_files() -> list[dict]:
    with connect() as conn:
        return [_bill_file(r) for r in conn.execute(f"SELECT {_BILL_FILE} FROM bill_files ORDER BY id DESC")]


def add_bill_file(kind: str, name: str, room: int, mime: str, data: bytes, width: int, height: int, layout: dict | None) -> dict | None:
    """Keep one file; a new empty bill takes the place of the last one. None when the shop has used its `room` in bytes."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        used = conn.execute("SELECT COALESCE(SUM(LENGTH(data)), 0) FROM bill_files WHERE ? = 'old' OR kind = 'old'", (kind,)).fetchone()[0]
        if used + len(data) > room:
            return None
        if kind == "blank":
            conn.execute("DELETE FROM bill_files WHERE kind = 'blank'")
        r = conn.execute("INSERT INTO bill_files (kind, name, mime, data, width, height, layout, created_at) VALUES (?,?,?,?,?,?,?,?) "
                         f"RETURNING {_BILL_FILE}",
                         (kind, name, mime, data, width, height, json.dumps(layout) if layout else None,
                          datetime.now(timezone.utc).isoformat())).fetchone()
        return _bill_file(r)


def bill_file(file_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute("SELECT mime, data FROM bill_files WHERE id = ?", (file_id,)).fetchone()
    return dict(r) if r else None


def set_bill_layout(file_id: int, layout: str) -> bool:
    with connect() as conn:
        return conn.execute("UPDATE bill_files SET layout = ? WHERE id = ? AND kind = 'blank'", (layout, file_id)).rowcount == 1


def delete_bill_file(file_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM bill_files WHERE id = ?", (file_id,))


def get_active_bill(channel: str = "call") -> dict | None:
    """The most recent draft bill on this channel — for continuing a bill mid-conversation."""
    with connect() as conn:
        r = conn.execute(
            "SELECT id FROM bills WHERE status = 'draft' AND channel = ? ORDER BY id DESC LIMIT 1",
            (channel,),
        ).fetchone()
    return get_bill(r["id"]) if r else None


# --- caller-scoped lookups for the agent's search tool --------------------
# Always filtered by the caller's own number: the agent may look up THIS
# customer's past bookings, bills and messages, never another customer's.

def bookings_for(phone: str, limit: int = 10) -> list[dict]:
    phone = normalize_phone(phone)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM bookings WHERE phone = ? ORDER BY id DESC LIMIT ?",
            (phone, limit),
        ).fetchall()
    return [{"id": r["id"], "item": r["item"], "when": r["when_text"] or "",
             "status": r["status"], "escalated": bool(r["escalated"]),
             "time": _ago(r["created_at"])} for r in rows]


def bills_for(phone: str, limit: int = 10) -> list[dict]:
    phone = normalize_phone(phone)
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM bills WHERE customer_phone = ? ORDER BY id DESC LIMIT ?",
            (phone, limit),
        ).fetchall()
    return [b for r in rows if (b := get_bill(r["id"]))]


def messages_for(phone: str, limit: int = 300) -> list[str]:
    """This number's whole thread (beyond the short prompt window), newest first."""
    phone = normalize_phone(phone)
    with connect() as conn:
        rows = conn.execute(
            """SELECT m.sender, m.body, m.created_at FROM messages m
               JOIN conversations c ON c.id = m.conversation_id
               WHERE c.phone = ? AND m.failed = 0
               ORDER BY m.created_at DESC LIMIT ?""",
            (phone, limit),
        ).fetchall()
    return [f"[{_ago(r['created_at'])}] {'Customer' if r['sender'] == 'them' else 'Us'}: {r['body']}"
            for r in rows]


# --- evals ----------------------------------------------------------------

def add_eval_case(name: str, agent_id: int | None, mode: str, turns: str, persona: str,
                  max_turns: int, rubric: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO eval_cases (name, agent_id, mode, turns, persona, max_turns,
                                       rubric, created_at) VALUES (?,?,?,?,?,?,?,?)""",
            (name, agent_id, mode, turns, persona, max_turns, rubric,
             datetime.now(timezone.utc).isoformat()),
        )
        return cur.lastrowid


def _eval_run_row(r) -> dict:
    import json

    return {"id": r["id"], "passed": bool(r["passed"]), "reason": r["reason"] or "",
            "transcript": r["transcript"] or "", "tools": json.loads(r["tools"] or "[]"),
            "time": _ago(r["created_at"])}


def get_eval_case(case_id: int) -> dict | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM eval_cases WHERE id = ?", (case_id,)).fetchone()
    return dict(r) if r else None


def get_eval_cases() -> list[dict]:
    with connect() as conn:
        cases = conn.execute("SELECT * FROM eval_cases ORDER BY id DESC").fetchall()
        out = []
        for c in cases:
            last = conn.execute(
                "SELECT * FROM eval_runs WHERE case_id = ? ORDER BY id DESC LIMIT 1", (c["id"],)
            ).fetchone()
            out.append({
                "id": c["id"], "name": c["name"], "agentId": c["agent_id"], "mode": c["mode"],
                "turns": c["turns"] or "", "persona": c["persona"] or "",
                "maxTurns": c["max_turns"], "rubric": c["rubric"],
                "lastRun": _eval_run_row(last) if last else None,
            })
    return out


def add_eval_run(case_id: int, passed: bool, reason: str, transcript: str,
                 tools: list[dict]) -> dict:
    import json

    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO eval_runs (case_id, passed, reason, transcript, tools, created_at)
               VALUES (?,?,?,?,?,?)""",
            (case_id, int(passed), reason, transcript, json.dumps(tools, ensure_ascii=False),
             datetime.now(timezone.utc).isoformat()),
        )
        r = conn.execute("SELECT * FROM eval_runs WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _eval_run_row(r)


def delete_eval_case(case_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM eval_runs WHERE case_id = ?", (case_id,))
        conn.execute("DELETE FROM eval_cases WHERE id = ?", (case_id,))


# --- owner-started WhatsApp threads ---------------------------------------

def normalize_phone(raw: str) -> str:
    """Spoken/typed number -> the digits WhatsApp uses ("98123 45678" -> 919812345678).

    Incoming messages arrive keyed as country code + number, so an outgoing
    thread must use the same form or the reply lands in a different thread.
    """
    if not raw:
        return ""
    raw_str = raw.strip()
    if "@g.us" in raw_str or "@broadcast" in raw_str or "@lid" in raw_str or raw_str == "status@broadcast":
        return raw_str
    d = _digits(raw)
    if not d:
        return raw.strip()
    if d.startswith("0091"):
        d = d[2:]
    elif d.startswith("091") and len(d) == 13:
        d = d[1:]
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    if len(d) == 10:
        d = "91" + d
    return d


def assign_conversation(phone: str, agent_id: int | None, goal: str, name: str | None = None) -> None:
    """Hand a WhatsApp thread to an agent with a goal, and make sure it will
    actually auto-reply there — an allowlist or a per-thread "off" would
    otherwise silently stop the agent the owner just asked to talk."""
    phone = normalize_phone(phone)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO conversations (name, phone, updated_at) VALUES (?,?,?)
               ON CONFLICT(phone) DO NOTHING""",
            (name or phone, phone, now),
        )
        conn.execute(
            "UPDATE conversations SET agent_id = ?, goal = ?, auto_reply = 1 WHERE phone = ?",
            (agent_id, goal or None, phone),
        )
# Outbound-by-name does NOT add to allowlist


def conversation_brief(phone: str) -> dict:
    """The agent and goal the owner set for this thread, if any."""
    phone = normalize_phone(phone)
    with connect() as conn:
        r = conn.execute(
            "SELECT agent_id, goal FROM conversations WHERE phone = ?", (phone,)
        ).fetchone()
    return {"agent_id": r["agent_id"], "goal": r["goal"]} if r else {"agent_id": None, "goal": None}


def set_thread_auto_reply(phone: str, enabled: bool) -> None:
    """Per-number auto-reply, creating the thread if this number never wrote yet
    (set_auto_reply_for only touches existing threads)."""
    phone = normalize_phone(phone)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO conversations (name, phone, updated_at) VALUES (?,?,?)
               ON CONFLICT(phone) DO NOTHING""",
            (phone, phone, now),
        )
        conn.execute("UPDATE conversations SET auto_reply = ? WHERE phone = ?", (int(enabled), phone))

# --- push subscriptions ---------------------------------------------------

def upsert_push_subscription(endpoint: str, subscription_json: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO push_subscriptions (endpoint, subscription_json, created_at)
               VALUES (?,?,?) ON CONFLICT(endpoint) DO UPDATE SET subscription_json = excluded.subscription_json""",
            (endpoint, subscription_json, now),
        )


def delete_push_subscription(endpoint: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))


def get_push_subscriptions() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT endpoint, subscription_json FROM push_subscriptions").fetchall()
    return [dict(r) for r in rows]


# --- scheduled jobs -------------------------------------------------------

def add_job(job_type: str, payload: dict, run_at: str) -> int:
    import json
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO scheduled_jobs (job_type, payload, run_at, created_at)
               VALUES (?,?,?,?)""",
            (job_type, json.dumps(payload), run_at, now),
        )
        return cur.lastrowid


def claim_next_job() -> dict | None:
    """Atomically claim one pending job whose run_at has passed.

    A customer still waiting for an answer goes first, then reminders, then the rest.
    Uses UPDATE ... WHERE status='pending' and verifies rowcount == 1 — only one
    caller gets the row even if multiple processes/workers race on the same table.
    """
    import json
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        row = conn.execute(
            """SELECT id FROM scheduled_jobs
               WHERE status = 'pending' AND run_at <= ?
               ORDER BY CASE job_type WHEN 'retry_reply' THEN 0 WHEN 'reminder' THEN 1 ELSE 2 END, run_at LIMIT 1""",
            (now,),
        ).fetchone()
        if not row:
            return None
        cur = conn.execute(
            """UPDATE scheduled_jobs
               SET status = 'running', claimed_at = ?, attempts = attempts + 1
               WHERE id = ? AND status = 'pending'""",
            (now, row["id"]),
        )
        if cur.rowcount != 1:
            return None  # another worker claimed it, safe concurrency guard
        job = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (row["id"],)).fetchone()
    if not job or job["status"] != "running":
        return None
    result = dict(job)
    result["payload"] = json.loads(result["payload"])
    return result


def oldest_waiting() -> dict[str, str]:
    """What this shop still waits for although it should be done, and since when."""
    now = datetime.now(timezone.utc)
    asks = {"phone par khabar": ("SELECT MIN(at) FROM changes WHERE at <= ?", now)}
    if get_setting("automation_enabled", "on") == "on":  # switched off by the shop: nothing is late
        asks["reminder"] = ("SELECT MIN(run_at) FROM scheduled_jobs WHERE status IN ('pending', 'running') AND run_at <= ?", now)
        if auto_reply_global():
            asks["WhatsApp ka jawab"] = ("SELECT MIN(created_at) FROM messages WHERE needs_reply = 1 AND sender = 'them' AND created_at >= ?",
                                         now - timedelta(days=1))
    with connect() as conn:
        found = {what: conn.execute(ask, (when.isoformat(),)).fetchone()[0] for what, (ask, when) in asks.items()}
    return {what: since for what, since in found.items() if since}


def recover_stuck_jobs(max_attempts: int = 3, timeout_minutes: int = 5) -> int:
    """Crash recovery: jobs stuck in 'running' for >5 minutes go back to 'pending'.

    If attempts >= max_attempts, they are marked as 'failed' with an error message.
    """
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=timeout_minutes)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """UPDATE scheduled_jobs
               SET status = 'failed', finished_at = ?, error = 'Max retry attempts exceeded (worker timed out)'
               WHERE status = 'running' AND claimed_at <= ? AND attempts >= ?""",
            (now, cutoff, max_attempts),
        )
        cur = conn.execute(
            """UPDATE scheduled_jobs
               SET status = 'pending', claimed_at = NULL
               WHERE status = 'running' AND claimed_at <= ?""",
            (cutoff,),
        )
        return cur.rowcount


def complete_job(job_id: int, status: str, error: str | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            "UPDATE scheduled_jobs SET status = ?, finished_at = ?, error = ? WHERE id = ?",
            (status, now, error, job_id),
        )


def get_pending_jobs_count() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE status = 'pending'").fetchone()[0]


def get_recent_jobs(limit: int = 20) -> list[dict]:
    import json
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d["payload"])
        except Exception:
            pass
        out.append(d)
    return out


# ── Cloned Audios ────────────────────────────────────────────────────────

def save_cloned_audio(
    clone_id: str,
    text: str,
    filename: str,
    filepath: str,
    size_bytes: int = 0,
    tenant_id: str = "default",
) -> int:
    with connect() as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(cloned_audios)")}
        if "tenant_id" not in cols:
            db.execute("ALTER TABLE cloned_audios ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'")
        cur = db.execute(
            """INSERT INTO cloned_audios (clone_id, text, filename, filepath, size_bytes, tenant_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (clone_id, text, filename, filepath, size_bytes, tenant_id, datetime.now(timezone.utc).isoformat()),
        )
        return cur.lastrowid


def list_cloned_audios(limit: int = 50, tenant_id: str = "default") -> list[dict]:
    with connect() as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(cloned_audios)")}
        if "tenant_id" in cols:
            rows = db.execute(
                """SELECT id, clone_id, text, filename, filepath, size_bytes, created_at
                   FROM cloned_audios WHERE tenant_id = ? ORDER BY id DESC LIMIT ?""",
                (tenant_id, limit),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT id, clone_id, text, filename, filepath, size_bytes, created_at
                   FROM cloned_audios ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_cloned_audio_owner(filename: str) -> str | None:
    with connect() as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(cloned_audios)")}
        if "tenant_id" not in cols:
            return None
        row = db.execute(
            """SELECT tenant_id FROM cloned_audios WHERE filename = ?""", (filename,)
        ).fetchone()
        return row["tenant_id"] if row else None


def delete_cloned_audio(audio_id: int, tenant_id: str = "default") -> str | None:
    with connect() as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(cloned_audios)")}
        if "tenant_id" in cols:
            row = db.execute(
                """SELECT filepath FROM cloned_audios WHERE id = ? AND tenant_id = ?""",
                (audio_id, tenant_id),
            ).fetchone()
            if not row:
                return None
            db.execute("""DELETE FROM cloned_audios WHERE id = ? AND tenant_id = ?""", (audio_id, tenant_id))
        else:
            row = db.execute("""SELECT filepath FROM cloned_audios WHERE id = ?""", (audio_id,)).fetchone()
            if not row:
                return None
            db.execute("""DELETE FROM cloned_audios WHERE id = ?""", (audio_id,))
        return row["filepath"]


# --- opt-out / suppression list (ISSUE-15) -------------------------------

def opt_out(phone: str, reason: str = "user_requested", tenant_id: str | None = None) -> None:
    """Add phone to suppression list, disable auto_reply, and remove derived tone data."""
    norm = normalize_phone(phone)
    if not norm:
        return
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO opt_outs (phone, reason, created_at) VALUES (?, ?, ?)",
            (norm, reason, now)
        )
        conn.execute(
            "UPDATE conversations SET auto_reply = 0 WHERE phone = ?", (norm,)
        )
        if tenant_id is not None:
            clean_tenant = (tenant_id or "default").strip() or "default"
            conn.execute(
                "DELETE FROM contact_styles WHERE tenant_id = ? AND phone = ?",
                (clean_tenant, norm),
            )
        else:
            conn.execute("DELETE FROM contact_styles WHERE phone = ?", (norm,))
    _invalidate_tone_cache(norm, tenant_id)


def opt_in(phone: str) -> None:
    """Remove phone from suppression list and re-enable auto_reply."""
    norm = normalize_phone(phone)
    if not norm:
        return
    with connect() as conn:
        conn.execute("DELETE FROM opt_outs WHERE phone = ?", (norm,))
        conn.execute("UPDATE conversations SET auto_reply = 1 WHERE phone = ?", (norm,))


def is_opted_out(phone: str, conn: sqlite3.Connection | None = None) -> bool:
    """Check if phone is in suppression list."""
    norm = normalize_phone(phone)
    if not norm:
        return False
    if conn is not None:
        row = conn.execute("SELECT 1 FROM opt_outs WHERE phone = ?", (norm,)).fetchone()
        return bool(row)
    with connect() as conn:
        row = conn.execute("SELECT 1 FROM opt_outs WHERE phone = ?", (norm,)).fetchone()
        return bool(row)


def no_more_calls(phone: str) -> None:
    """This person told our agent not to ring again. Their WhatsApp goes on."""
    with connect() as conn:
        conn.execute("INSERT OR IGNORE INTO no_calls (phone, created_at) VALUES (?, ?)",
                     (normalize_phone(phone), datetime.now(timezone.utc).isoformat()))


def may_call(phone: str) -> bool:
    phone = normalize_phone(phone)
    with connect() as conn:
        return not is_opted_out(phone, conn) and not conn.execute(
            "SELECT 1 FROM no_calls WHERE phone = ?", (phone,)).fetchone()


def get_opt_outs() -> list[dict]:
    """Return list of all opted-out entries."""
    with connect() as conn:
        rows = conn.execute("SELECT phone, reason, created_at FROM opt_outs ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def has_owner_credential(tenant_id: str = "default") -> bool:
    """Return True if an owner passphrase hash has been bootstrapped for tenant_id."""
    clean_tenant = (tenant_id or "default").strip() or "default"
    with business("default"), connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM owner_credentials WHERE tenant_id = ?", (clean_tenant,)
        ).fetchone()
        return bool(row)


def has_any_owner_credential() -> bool:
    """True once any owner passphrase exists, whatever tenant it belongs to."""
    with business("default"), connect() as conn:
        return bool(conn.execute("SELECT 1 FROM owner_credentials LIMIT 1").fetchone())


def get_owner_password_hash(tenant_id: str = "default") -> str | None:
    """Return the stored Argon2id hash for tenant_id, or None if not bootstrapped."""
    clean_tenant = (tenant_id or "default").strip() or "default"
    with business("default"), connect() as conn:
        row = conn.execute(
            "SELECT password_hash FROM owner_credentials WHERE tenant_id = ?",
            (clean_tenant,),
        ).fetchone()
        return str(row["password_hash"]) if row else None


def create_owner_credential(tenant_id: str, password_hash: str) -> bool:
    """Atomically store the first-owner credential hash. Returns False if already set."""
    clean_tenant = (tenant_id or "default").strip() or "default"
    now = datetime.now(timezone.utc).isoformat()
    with business("default"), connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO owner_credentials (tenant_id, password_hash, created_at) VALUES (?, ?, ?)",
            (clean_tenant, password_hash, now),
        )
        return cur.rowcount == 1


def store_auth_session(jti: str, tenant_id: str, csrf_token: str, expires_at: int, role: str = "owner", phone: str | None = None,
                       device: str = "", place: str = "") -> None:
    """Persist a server-side session record for expiry and revocation checks."""
    clean_tenant = (tenant_id or "default").strip() or "default"
    with _platform_connect() as conn:
        conn.execute(
            "INSERT INTO auth_sessions (jti, tenant_id, csrf_token, expires_at, revoked_at, role, phone, created_at, seen_at, device, place) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, unixepoch(), unixepoch(), ?, ?)",
            (jti, clean_tenant, csrf_token, int(expires_at), (role or "owner"), phone, device, place),
        )


def get_auth_session(jti: str) -> dict | None:
    """Fetch a server-side session record by jti."""
    with _platform_connect() as conn:
        row = conn.execute(
            "SELECT jti, tenant_id, csrf_token, expires_at, revoked_at, role, phone, seen_at, device FROM auth_sessions WHERE jti = ?",
            (jti,),
        ).fetchone()
        return dict(row) if row else None


def touch_auth_session(jti: str) -> None:
    with _platform_connect() as conn:
        conn.execute("UPDATE auth_sessions SET seen_at = unixepoch() WHERE jti = ?", (jti,))


def logins(tenant_id: str, here: str) -> list[dict]:
    """The devices logged in to one business now, last used first. `here` is the session that asks."""
    with _platform_connect() as conn:
        rows = conn.execute(
            "SELECT rowid AS id, jti, device, place, created_at, seen_at FROM auth_sessions WHERE tenant_id = ? AND role = 'owner' "
            "AND revoked_at IS NULL AND expires_at > unixepoch() ORDER BY seen_at DESC, rowid DESC LIMIT 50", (tenant_id,)).fetchall()
    return [{"id": r["id"], "device": r["device"] or "", "place": r["place"] or "", "since": r["created_at"],
             "seen": r["seen_at"], "here": r["jti"] == here} for r in rows]


def revoke_logins(tenant_id: str, keep: str, only: int | None = None) -> int:
    """Log out one device of this business, or without `only` every one but `keep`. Returns how many."""
    with _platform_connect() as conn:
        return conn.execute(
            "UPDATE auth_sessions SET revoked_at = unixepoch() WHERE tenant_id = ? AND role = 'owner' AND revoked_at IS NULL "
            "AND expires_at > unixepoch() AND (rowid = ? OR (? IS NULL AND jti != ?))", (tenant_id, only, only, keep)).rowcount


def revoke_auth_session(jti: str) -> None:
    """Mark a session revoked server-side so replay fails."""
    import time as _time
    with _platform_connect() as conn:
        conn.execute(
            "UPDATE auth_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE jti = ?",
            (int(_time.time()), jti),
        )


def _invalidate_tone_cache(phone: str | None = None, tenant_id: str | None = None) -> None:
    import sys
    mod = sys.modules.get("tone_adapter")
    if mod is not None and hasattr(mod, "invalidate_style_cache"):
        mod.invalidate_style_cache(phone, tenant_id)


def delete_contact_style(phone: str, tenant_id: str | None = "default") -> bool:
    """Remove derived per-contact tone data for `phone` (scoped to `tenant_id`, or all tenants if None)."""
    norm = normalize_phone(phone)
    if not norm:
        return False
    with connect() as conn:
        if tenant_id is None:
            cur = conn.execute("DELETE FROM contact_styles WHERE phone = ?", (norm,))
        else:
            clean_tenant = (tenant_id or "default").strip() or "default"
            cur = conn.execute(
                "DELETE FROM contact_styles WHERE tenant_id = ? AND phone = ?",
                (clean_tenant, norm),
            )
    _invalidate_tone_cache(norm, tenant_id)
    return cur.rowcount > 0
