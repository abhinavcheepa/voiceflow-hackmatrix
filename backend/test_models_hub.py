"""Tests for Model Hub API (Vapi-style dynamic provider and model switching).
"""
import pytest
from fastapi.testclient import TestClient

import main
import brain
import voice

client = TestClient(main.app)


def test_get_models_hub_returns_all_providers():
    """Verify GET /api/models/hub returns structured list of LLM, TTS, STT models with latency and cost."""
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

    # Check Magpie and Edge are listed under TTS
    ttss = data["providers"]["tts"]
    assert any(m["id"] == "magpie" for m in ttss)
    assert any(m["id"] == "edge" for m in ttss)


def test_switch_model_llm():
    """Verify POST /api/models/switch switches active LLM model dynamically."""
    orig = brain.CHAT_MODEL
    try:
        resp = client.post("/api/models/switch", json={"type": "llm", "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert brain.CHAT_MODEL == "nvidia/nemotron-3.5-lightning-30b-a3b"
    finally:
        brain.CHAT_MODEL = orig


def test_switch_model_tts():
    """Verify POST /api/models/switch switches active TTS voice provider."""
    orig = getattr(voice, "PROVIDER", "edge")
    try:
        resp = client.post("/api/models/switch", json={"type": "tts", "model_id": "magpie"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert voice.PROVIDER == "magpie"
    finally:
        voice.PROVIDER = orig

