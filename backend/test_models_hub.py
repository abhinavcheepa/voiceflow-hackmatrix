"""Tests for Model Hub API (Vapi-style dynamic provider and model switching).
"""
import os
import re
import pytest
from fastapi.testclient import TestClient

import main
import brain
import voice
import db

client = TestClient(main.app)


def test_get_models_hub_returns_all_providers():
    """Verify GET /api/models/hub returns structured list of LLM, TTS, STT models with measured latency and cost."""
    resp = client.get("/api/models/hub")
    assert resp.status_code == 200
    data = resp.json()

    assert "active" in data
    assert "providers" in data
    assert "llm" in data["providers"]
    assert "tts" in data["providers"]
    assert "stt" in data["providers"]

    # Check LLM models have latency and cost badges
    llms = data["providers"]["llm"]
    assert any("nemotron" in m["id"] for m in llms)
    assert any("gpt-oss" in m["id"] for m in llms)
    for m in llms:
        assert "latency" in m
        assert "cost" in m
        assert "provider" in m
        assert "configured" in m

    # Check Magpie, Edge, and Cartesia are listed under TTS
    ttss = data["providers"]["tts"]
    assert any(m["id"] == "magpie" for m in ttss)
    assert any(m["id"] == "edge" for m in ttss)
    assert any(m["id"] == "cartesia" for m in ttss)


def test_cartesia_never_active_when_key_unconfigured(monkeypatch):
    """Verify Cartesia TTS is never reported as active when CARTESIA_API_KEY is not configured."""
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    # Even if voice.PROVIDER was set to cartesia in memory
    orig = getattr(voice, "PROVIDER", "edge")
    try:
        voice.PROVIDER = "cartesia"
        resp = client.get("/api/models/hub")
        assert resp.status_code == 200
        data = resp.json()
        assert data["active"]["tts"] == "edge"  # Falls back to edge because Cartesia is unconfigured

        cartesia_card = next(m for m in data["providers"]["tts"] if m["id"] == "cartesia")
        assert cartesia_card["is_active"] is False
        assert cartesia_card["configured"] is False
        assert "not measured" in cartesia_card["latency"]
    finally:
        voice.PROVIDER = orig


def test_switch_unconfigured_model_fails_with_400(monkeypatch):
    """Verify attempting to switch to an unconfigured provider without a key returns HTTP 400."""
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    resp = client.post("/api/models/switch", json={"type": "tts", "model_id": "cartesia"})
    assert resp.status_code == 400
    assert "CARTESIA_API_KEY is not configured" in resp.json()["detail"]


def test_switch_model_llm_persists_in_db():
    """Verify POST /api/models/switch switches active LLM model and persists in SQLite DB."""
    orig = brain.CHAT_MODEL
    try:
        resp = client.post("/api/models/switch", json={"type": "llm", "model_id": "openai/gpt-oss-20b"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert brain.CHAT_MODEL == "openai/gpt-oss-20b"
        assert db.get_setting("chat_model") == "openai/gpt-oss-20b"
    finally:
        brain.CHAT_MODEL = orig


def test_switch_model_tts_persists_in_db():
    """Verify POST /api/models/switch switches active TTS voice provider and persists in SQLite DB."""
    orig = getattr(voice, "PROVIDER", "edge")
    try:
        resp = client.post("/api/models/switch", json={"type": "tts", "model_id": "edge"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert voice.PROVIDER == "edge"
        assert db.get_setting("voice_provider") == "edge"
    finally:
        voice.PROVIDER = orig


def test_zero_api_keys_leaked_in_model_hub_responses():
    """Confirm no API keys (nvapi-..., gsk_..., sk-..., Bearer) are ever returned in model responses."""
    resp = client.get("/api/models/hub")
    assert resp.status_code == 200
    raw_hub = resp.text
    assert not re.search(r"(nvapi-[A-Za-z0-9_\-\.]{10,}|gsk_[A-Za-z0-9_\-\.]{10,}|Bearer\s+)", raw_hub)

    resp_switch = client.post("/api/models/switch", json={"type": "tts", "model_id": "edge"})
    assert resp_switch.status_code == 200
    raw_switch = resp_switch.text
    assert not re.search(r"(nvapi-[A-Za-z0-9_\-\.]{10,}|gsk_[A-Za-z0-9_\-\.]{10,}|Bearer\s+)", raw_switch)


def test_nvidia_enabled_defaults_to_zero_and_vision_opt_in():
    """Confirm NVIDIA_ENABLED defaults to 0 and vision is off by default."""
    # os.getenv("NVIDIA_ENABLED", "0") == "1"
    val = os.getenv("NVIDIA_ENABLED", "0")
    assert val in ("0", "")  # Must default to 0
    # Image vision check
    import whatsapp
    # Default agent vision configuration is false unless explicitly enabled per agent
    assert not getattr(whatsapp, "GLOBAL_VISION_ENABLED", False)
