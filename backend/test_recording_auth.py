import os
import sys
import tempfile
from pathlib import Path
import pytest

sys.path.insert(0, os.path.dirname(__file__))

from fastapi.testclient import TestClient  # noqa: E402
import auth  # noqa: E402
import cloning  # noqa: E402
import db as db_module  # noqa: E402
import main as main_mod  # noqa: E402
import recording  # noqa: E402

TOKEN = "test-recording-auth-token-32-chars!"
HEADERS_A = {"Authorization": f"Bearer {TOKEN}", "X-Tenant-ID": "tenant_a"}
HEADERS_B = {"Authorization": f"Bearer {TOKEN}", "X-Tenant-ID": "tenant_b"}


@pytest.fixture()
def isolated_media(monkeypatch, tmp_path):
    rec_dir = tmp_path / "recordings"
    clone_dir = tmp_path / "clones"
    rec_dir.mkdir()
    clone_dir.mkdir()
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setattr(auth, "API_TOKEN", TOKEN)
    monkeypatch.setattr(recording, "REC_DIR", str(rec_dir))
    monkeypatch.setattr(cloning, "CLONED_AUDIO_DIR", clone_dir)

    db_module.init()
    # The owner here is the default business: its data lives in the default DB file,
    # tagged tenant_id='default' (what require_principal resolves every owner to).
    with db_module.connect() as conn:
        conn.execute("DELETE FROM calls WHERE id = 'CALL-T1'")
        conn.execute("DELETE FROM cloned_audios WHERE filename = 'sample_a.mp3'")
        conn.execute(
            """INSERT INTO calls (id, name, phone, language, intent, duration_sec, outcome, status, recording_url, record_url, tenant_id, started_at)
               VALUES ('CALL-T1', 'Alice', '919999900001', 'Hindi', 'Support', 12, 'Answered', 'ended',
                       '/api/calls/CALL-T1/recording', '/api/calls/CALL-T1/record.txt', 'default', '2026-11-29T00:00:00Z')"""
        )

    (rec_dir / "CALL-T1.mp3").write_bytes(b"ID3-TEST-MP3")
    (rec_dir / "CALL-T1.txt").write_text("Transcript for the owner", encoding="utf-8")
    (clone_dir / "sample_a.mp3").write_bytes(b"ID3-CLONE-MP3")
    db_module.save_cloned_audio("clone1", "hello", "sample_a.mp3", str(clone_dir / "sample_a.mp3"), 13, tenant_id="default")

    # A *different* business: a real non-default tenant session, so the middleware
    # routes its requests to tenant_b's own (empty) DB file. Bearer API_TOKEN would
    # collapse to the default workspace and defeat the isolation check.
    db_module.ensure_tenant_db("tenant_b")
    tok_b, _csrf_b, _ttl_b = auth.issue_session("tenant_b")
    HEADERS_B.clear(); HEADERS_B["Authorization"] = f"Bearer {tok_b}"
    return TestClient(main_mod.app)


def test_recording_routes_require_credentials_401(isolated_media):
    client = isolated_media
    for path in (
        "/api/calls",
        "/api/calls/CALL-T1",
        "/api/calls/CALL-T1/recording",
        "/api/calls/CALL-T1/record.txt",
        "/api/voice/cloned-audios",
        "/api/voice/cloned-audios/play/sample_a.mp3",
    ):
        r = client.get(path)
        assert r.status_code == 401, f"{path} returned {r.status_code}"


def test_wrong_tenant_returns_404(isolated_media):
    client = isolated_media
    assert client.get("/api/calls/CALL-T1", headers=HEADERS_B).status_code == 404
    assert client.get("/api/calls/CALL-T1/recording", headers=HEADERS_B).status_code == 404
    assert client.get("/api/calls/CALL-T1/record.txt", headers=HEADERS_B).status_code == 404
    assert client.get("/api/voice/cloned-audios/play/sample_a.mp3", headers=HEADERS_B).status_code == 404


def test_dashboard_signed_urls_work_and_reject_expired_or_tampered(isolated_media):
    client = isolated_media
    r = client.get("/api/calls", headers=HEADERS_A)
    assert r.status_code == 200
    # The session-wide test DB is shared, so other tests' calls may be present too;
    # only our seeded CALL-T1 matters here.
    items = [it for it in r.json() if it["id"] == "CALL-T1"]
    assert len(items) == 1
    rec_url = items[0]["recordingUrl"]
    txt_url = items[0]["recordUrl"]
    assert "sig=" in rec_url and "exp=" in rec_url

    assert client.get(rec_url).status_code == 200
    assert client.get(txt_url).status_code == 200

    clones = [c for c in client.get("/api/voice/cloned-audios", headers=HEADERS_A).json() if "sample_a.mp3" in c["playUrl"]]
    assert len(clones) == 1
    assert client.get(clones[0]["playUrl"]).status_code == 200

    tampered = rec_url[:-4] + "0000"
    assert client.get(tampered).status_code == 401

    expired = auth.sign_media_url("/api/calls/CALL-T1/recording", tenant_id="tenant_a", ttl_seconds=-10)
    assert client.get(expired).status_code == 401


def test_cloned_audio_path_traversal_rejected(isolated_media):
    client = isolated_media
    for bad in ("../voiceflow.db", "..%2fvoiceflow.db", "sub/sample_a.mp3", "..\\voiceflow.db"):
        r = client.get(f"/api/voice/cloned-audios/play/{bad}", headers=HEADERS_A)
        assert r.status_code in (400, 404, 405), f"Traversal {bad!r} returned {r.status_code}"


def test_webhooks_keep_existing_token_auth(isolated_media):
    client = isolated_media
    r_bridge = client.post("/api/whatsapp/web/incoming", json={"from": "123", "text": "hi"})
    assert r_bridge.status_code in (401, 403, 422, 503)
