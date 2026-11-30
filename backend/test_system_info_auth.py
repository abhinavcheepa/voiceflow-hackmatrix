"""test_system_info_auth.py

Tests for /api/system/info:
  1. 401 without Bearer token
  2. 200 with valid Bearer token
  3. Response contains only db filename (not absolute path)
  4. Response contains 'dirty' field (bool)
  5. Response contains 'instance' field

Uses a temporary SQLite DB — never touches backend/voiceflow.db.
"""

import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(__file__))

import auth  # noqa: E402
import db as db_module  # noqa: E402
import main as _main_mod  # noqa: E402

TOKEN = "test-token-system-info-123456789012"


@pytest.fixture()
def sysinfo_client(tmp_path, monkeypatch):
    test_db = str(tmp_path / "sysinfo.db")
    monkeypatch.setenv("DB_PATH", test_db)
    monkeypatch.setattr(db_module, "DB_PATH", test_db)
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setenv("OWNER_TOKEN", TOKEN)
    monkeypatch.setattr(auth, "API_TOKEN", TOKEN)
    db_module.init()
    return TestClient(_main_mod.app)


def test_system_info_requires_auth(sysinfo_client):
    """GET /api/system/info without a token must return 401."""
    r = sysinfo_client.get("/api/system/info")
    assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"


def test_system_info_returns_200_with_token(sysinfo_client):
    """GET /api/system/info with valid Bearer token returns 200."""
    r = sysinfo_client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"


def test_system_info_db_path_is_filename_only(sysinfo_client):
    """db_path must be just the filename, not an absolute path."""
    r = sysinfo_client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    data = r.json()
    db_path = data.get("db_path", "")
    assert db_path, "db_path must not be empty"
    assert "/" not in db_path and "\\" not in db_path, (
        f"db_path must be a filename only, got: {db_path!r}"
    )


def test_system_info_contains_dirty_field(sysinfo_client):
    """Response must include a boolean 'dirty' field."""
    r = sysinfo_client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    data = r.json()
    assert "dirty" in data, f"'dirty' field missing from response: {data}"
    assert isinstance(data["dirty"], bool), f"'dirty' must be bool, got {type(data['dirty'])}"


def test_system_info_contains_instance(sysinfo_client):
    """Response must include 'instance' field ('local' or 'docker')."""
    r = sysinfo_client.get("/api/system/info", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    data = r.json()
    assert "instance" in data, f"'instance' missing: {data}"
    assert data["instance"] in ("local", "docker"), f"unexpected instance: {data['instance']}"
