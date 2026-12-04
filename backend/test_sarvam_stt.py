"""Tests for Stage 4: Sarvam STT provider (Saaras REST API, mocked httpx)."""
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

import auth
import brain
import db
import main
import secrets_store


@pytest.fixture
def sarvam_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "sarvam_stt_test.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    secrets_store.clear_cache()
    yield test_db
    secrets_store.clear_cache()


def _mock_http_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_sarvam_language_code_mapping():
    assert brain._sarvam_language_code("Hindi") == "hi-IN"
    assert brain._sarvam_language_code("Hinglish") == "hi-IN"
    assert brain._sarvam_language_code("hi") == "hi-IN"
    assert brain._sarvam_language_code("English") == "en-IN"
    assert brain._sarvam_language_code("en-US") == "en-IN"
    assert brain._sarvam_language_code("Tamil") == "ta-IN"
    assert brain._sarvam_language_code("Telugu") == "te-IN"
    assert brain._sarvam_language_code("Marathi") == "mr-IN"
    assert brain._sarvam_language_code("or") == "od-IN"
    assert brain._sarvam_language_code(None) == "unknown"


@pytest.mark.anyio
async def test_sarvam_stt_success_and_transcribe_detailed(sarvam_db, monkeypatch):
    secret = "sarvam_secret_key_xyz_999"
    monkeypatch.setenv("SARVAM_API_KEY", secret)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "STT_PROVIDER", "sarvam-stt")

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["header_key"] = request.headers.get("api-subscription-key")
        captured["body"] = request.read()
        return httpx.Response(
            200,
            json={
                "request_id": "req_123",
                "transcript": "Namaste mujhe appointment book karni hai",
                "language_code": "hi-IN",
                "language_probability": 0.99,
            },
        )

    client = _mock_http_client(handler)
    monkeypatch.setattr(brain, "http", lambda: client)

    # Pass vocab too — Sarvam ignores it cleanly without error
    text, status, reason = await brain.transcribe_detailed(
        b"\x1a\x45\xdf\xa3" + b"\x01" * 500,
        filename="voice.webm",
        vocab="Doctor appointment timings",
        language="Hindi",
    )
    await client.aclose()

    assert text == "Namaste mujhe appointment book karni hai"
    assert status == "valid"
    assert reason == "ok"
    assert captured["url"] == "https://api.sarvam.ai/speech-to-text"
    assert captured["header_key"] == secret
    assert b"saaras:v4" in captured["body"]
    assert b"hi-IN" in captured["body"]
    assert b"transcribe" in captured["body"]

    with db.connect() as conn:
        rows = conn.execute("SELECT kind, provider, ok FROM provider_stats").fetchall()
    assert len(rows) == 1
    assert rows[0]["kind"] == "stt"
    assert rows[0]["provider"] == "sarvam-stt"
    assert rows[0]["ok"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("status_code,expected_substr", [
    (401, "401"),
    (402, "402"),
    (429, "429"),
])
async def test_sarvam_stt_http_errors_mask_key(sarvam_db, monkeypatch, status_code, expected_substr):
    secret = "sarvam_super_secret_key_do_not_leak"
    monkeypatch.setenv("SARVAM_API_KEY", secret)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": f"Failed for key {secret}"})

    client = _mock_http_client(handler)
    monkeypatch.setattr(brain, "http", lambda: client)

    with pytest.raises(RuntimeError) as exc:
        await brain._transcribe_sarvam(b"OggS" + b"\x01" * 500, "note.ogg", language="Hindi")
    await client.aclose()

    msg = str(exc.value)
    assert expected_substr in msg
    assert secret not in msg
    assert "api-subscription-key" not in msg.lower()


@pytest.mark.anyio
async def test_sarvam_stt_timeout_and_policy_guard(sarvam_db, monkeypatch):
    secret = "sarvam_timeout_secret_1234"
    monkeypatch.setenv("SARVAM_API_KEY", secret)

    # Policy blocked
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", False)
    with pytest.raises(RuntimeError, match="ALLOW_EXTERNAL_STT=false"):
        await brain._transcribe_sarvam(b"RIFF" + b"\x01" * 500, "clip.wav", language="Hindi")

    # Timeout with external allowed
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    mock_client = MagicMock()
    mock_client.post = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
    monkeypatch.setattr(brain, "http", lambda: mock_client)

    with pytest.raises(RuntimeError, match="timed out") as exc:
        await brain._transcribe_sarvam(b"RIFF" + b"\x01" * 500, "clip.wav", language="Hindi")
    assert secret not in str(exc.value)


def test_sarvam_stt_in_hub_and_test_route_no_key_leak(sarvam_db, monkeypatch):
    secret = "sarvam_hub_route_secret_9876"
    monkeypatch.setenv("SARVAM_API_KEY", secret)
    monkeypatch.setattr(auth, "API_TOKEN", "sarvam-admin-tok")
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)

    headers = {"Authorization": "Bearer sarvam-admin-tok"}
    client = TestClient(main.app)

    hub = client.get("/api/models/hub", headers=headers).json()
    stt_cards = hub["providers"]["stt"]
    sarvam_card = next((c for c in stt_cards if c["id"] == "sarvam-stt"), None)
    assert sarvam_card is not None
    assert sarvam_card["keyEnv"] == "SARVAM_API_KEY"
    assert sarvam_card["model_name"] == "saaras:v4"
    assert sarvam_card["configured"] is True

    # Test route error must not leak SARVAM_API_KEY
    monkeypatch.setattr(
        brain,
        "_transcribe_sarvam",
        AsyncMock(side_effect=RuntimeError(f"Upstream rejected {secret}")),
    )
    r_test = client.post("/api/models/sarvam-stt/test", headers=headers)
    assert r_test.status_code == 200
    body = r_test.json()
    assert body["ok"] is False
    assert secret not in (body["error"] or "")

    # Test route success
    monkeypatch.setattr(brain, "_transcribe_sarvam", AsyncMock(return_value=""))
    r_ok = client.post("/api/models/sarvam-stt/test", headers=headers)
    assert r_ok.status_code == 200
    assert r_ok.json()["ok"] is True

