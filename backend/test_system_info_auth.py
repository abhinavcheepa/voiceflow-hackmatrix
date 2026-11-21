"""
test_system_info_auth.py

Tests for /api/system/info:
  1. 401 without Bearer token
  2. 200 with valid Bearer token
  3. Response contains only db filename (not absolute path)
  4. Response contains 'dirty' field (bool)
  5. Response contains 'instance' field

Uses a temporary SQLite DB — never touches backend/voiceflow.db.

Run:
    cd backend && python -m pytest test_system_info_auth.py -v
    # or:
    cd backend && python test_system_info_auth.py
"""

import os
import sys
import tempfile

# ── Isolate from live DB ──────────────────────────────────────────────────────
_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["DB_PATH"] = _tmp.name
os.environ.setdefault("API_TOKEN", "test-token-system-info-123456789012")
os.environ.setdefault("OWNER_TOKEN", os.environ["API_TOKEN"])

# ── Bootstrap the app ────────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(__file__))

from fastapi.testclient import TestClient

import db as db_module  # noqa: E402
import main as _main_mod  # noqa: E402

# Initialise the schema in the temp DB so endpoints that query settings/agents work
with db_module.connect() as _conn:
    _conn.executescript(db_module.SCHEMA)

client = TestClient(_main_mod.app)
TOKEN = os.environ["API_TOKEN"]


# ─────────────────────────────────────────────────────────────────────────────

def test_system_info_requires_auth():
    """GET /api/system/info without a token must return 401."""
    r = client.get("/api/system/info")
    assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"
    print("PASS: 401 without token")


def test_system_info_returns_200_with_token():
    """GET /api/system/info with valid Bearer token returns 200."""
    r = client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
    print("PASS: 200 with valid token")


def test_system_info_db_path_is_filename_only():
    """db_path must be just the filename, not an absolute path."""
    r = client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    data = r.json()
    db_path = data.get("db_path", "")
    assert db_path, "db_path must not be empty"
    # Must not contain path separators (would reveal host filesystem layout)
    assert "/" not in db_path and "\\" not in db_path, (
        f"db_path must be a filename only, got: {db_path!r}"
    )
    print(f"PASS: db_path is filename only: {db_path!r}")


def test_system_info_contains_dirty_field():
    """Response must include a boolean 'dirty' field."""
    r = client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    data = r.json()
    assert "dirty" in data, f"'dirty' field missing from response: {data}"
    assert isinstance(data["dirty"], bool), f"'dirty' must be bool, got {type(data['dirty'])}"
    print(f"PASS: dirty field present and is bool: {data['dirty']}")


def test_system_info_contains_instance():
    """Response must include 'instance' field ('local' or 'docker')."""
    r = client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    data = r.json()
    assert "instance" in data, f"'instance' missing: {data}"
    assert data["instance"] in ("local", "docker"), f"unexpected instance: {data['instance']}"
    print(f"PASS: instance={data['instance']!r}")


if __name__ == "__main__":
    tests = [
        test_system_info_requires_auth,
        test_system_info_returns_200_with_token,
        test_system_info_db_path_is_filename_only,
        test_system_info_contains_dirty_field,
        test_system_info_contains_instance,
    ]
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as e:
            print(f"FAIL: {t.__name__}: {e}")
            failed += 1
    print(f"\n[test_system_info_auth] {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)
