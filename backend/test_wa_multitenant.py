"""In-process test for per-business WhatsApp isolation (the collision fix).

Exercises the storage mechanism the inbound path relies on — no WhatsApp, no
LLM, no network: a message stored under tenant A's context lands in A's own DB
file and not B's, and an unknown/blank tenant is rejected by the validator.

Run: backend/venv/Scripts/python.exe test_wa_multitenant.py
"""
import os

_here = os.path.dirname(os.path.abspath(__file__))
for _line in open(os.path.join(_here, ".env"), encoding="utf-8"):
    _line = _line.strip()
    if "=" in _line and not _line.startswith("#"):
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k, _v)

import db

TA, TB = "t_mtaa01", "t_mtbb02"
PA, PB = "919900000001", "919900000002"


def _wipe(tenant):
    p = db.tenant_db_path(tenant)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(p + suffix)
        except FileNotFoundError:
            pass


def _convos(tenant):
    tok = db.set_active_db_path(db.tenant_db_path(tenant))
    try:
        return [c["phone"] for c in db.get_conversations()]
    finally:
        db.reset_active_db_path(tok)


def _store(tenant, phone, text):
    dtok = db.set_active_tenant(tenant)
    ptok = db.set_active_db_path(db.tenant_db_path(tenant))
    try:
        db.add_message(phone, "them", "text", text)
    finally:
        db.reset_active_db_path(ptok)
        db.reset_active_tenant(dtok)


def main():
    db.init_platform()
    _wipe(TA)
    _wipe(TB)
    db.ensure_tenant_db(TA)
    db.ensure_tenant_db(TB)

    _store(TA, PA, "hello-A")
    _store(TB, PB, "hello-B")

    a, b = _convos(TA), _convos(TB)
    assert any(PA in p for p in a), f"A missing its own msg: {a}"
    assert not any(PB in p for p in a), f"A leaked B's msg: {a}"
    assert any(PB in p for p in b), f"B missing its own msg: {b}"
    assert not any(PA in p for p in b), f"B leaked A's msg: {b}"

    # tenant validation used by the inbound endpoints
    assert db.tenant_exists("default") is True, "owner must be known"
    assert db.tenant_exists("") is False, "blank must be rejected"
    assert db.tenant_exists("zzz_nope_tenant") is False, "unknown must be rejected"

    _wipe(TA)
    _wipe(TB)
    print("phase4: per-business isolation + tenant validation OK")


if __name__ == "__main__":
    main()
