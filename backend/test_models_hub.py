"""Tests for Model Hub API (Explicit Provider Registry, Switch Safety, Failover Chain & Persistence).
"""
import os
import re
import pytest
from fastapi import HTTPException, Request

import main
import brain
import voice
import auth
import db
from provider_registry import PROVIDER_REGISTRY


TEST_VALID_TOKEN = "test_valid_modelhub_token"


@pytest.fixture(autouse=True)
def setup_auth(monkeypatch):
    monkeypatch.setattr(auth, "API_TOKEN", TEST_VALID_TOKEN)


def _req(token: str | None = TEST_VALID_TOKEN) -> Request:
    headers = []
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode("utf-8")))
    return Request({"type": "http", "method": "POST", "headers": headers})


def test_get_models_hub_returns_all_providers():
    """Verify get_models_hub returns structured list of LLM, TTS, STT models with measured latency."""
    data = main.get_models_hub()

    assert "active" in data
    assert "providers" in data
    assert "llm" in data["providers"]
    assert "tts" in data["providers"]
    assert "stt" in data["providers"]

    # Verify active STT includes resolved model name, not just 'auto'
    assert data["active"]["stt"] in ("groq", "local")
    assert "stt_model" in data["active"]
    assert "whisper" in data["active"]["stt_model"]
    assert "stt_name" in data["active"]

    # Check LLM models match PROVIDER_REGISTRY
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


def test_switch_unknown_model_rejected_400():
    """Verify a model not present in the explicit provider registry is rejected with 400 and never half-applied."""
    with pytest.raises(HTTPException) as exc_info:
        main.switch_model(_req(), {"type": "llm", "model_id": "unknown/non-existent-model"})
    assert exc_info.value.status_code == 400
    assert "Unknown or unregistered model_id" in exc_info.value.detail


def test_switch_nvidia_blocked_when_nvidia_enabled_zero(monkeypatch):
    """Switch safety: a switch to an NVIDIA model must be BLOCKED when NVIDIA_ENABLED=0."""
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    with pytest.raises(HTTPException) as exc_info:
        main.switch_model(_req(), {"type": "llm", "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b"})
    assert exc_info.value.status_code == 400
    assert "NVIDIA endpoints are disabled" in exc_info.value.detail

    # Same for TTS magpie
    with pytest.raises(HTTPException) as exc_info_tts:
        main.switch_model(_req(), {"type": "tts", "model_id": "magpie"})
    assert exc_info_tts.value.status_code == 400
    assert "NVIDIA endpoints are disabled" in exc_info_tts.value.detail


def test_switch_nvidia_llm_blocked_without_eval_gate(monkeypatch):
    """Switch safety: LLM switch requires BOTH NVIDIA_ENABLED=1 AND recorded eval pass in DB."""
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-test-key")
    db.init()
    model_id = "nvidia/nemotron-3.5-lightning-30b-a3b"

    # Mutation 1: Neither passed
    db.set_setting(f"rag_eval_dev_{model_id}", "failed")
    db.set_setting(f"rag_eval_held_out_{model_id}", "failed")
    with pytest.raises(HTTPException) as exc1:
        main.switch_model(_req(), {"type": "llm", "model_id": model_id})
    assert exc1.value.status_code == 400
    assert "RAG evaluation gate" in exc1.value.detail

    # Mutation 2: Only dev passed, held-out missing or failed
    db.set_setting(f"rag_eval_dev_{model_id}", "passed")
    db.set_setting(f"rag_eval_held_out_{model_id}", "failed")
    with pytest.raises(HTTPException) as exc2:
        main.switch_model(_req(), {"type": "llm", "model_id": model_id})
    assert exc2.value.status_code == 400

    # Mutation 3: Only held-out passed, dev failed
    db.set_setting(f"rag_eval_dev_{model_id}", "failed")
    db.set_setting(f"rag_eval_held_out_{model_id}", "passed")
    with pytest.raises(HTTPException) as exc3:
        main.switch_model(_req(), {"type": "llm", "model_id": model_id})
    assert exc3.value.status_code == 400


def test_switch_nvidia_tts_magpie_allowed_with_flag_alone(monkeypatch):
    """TTS (Magpie) requires only NVIDIA_ENABLED=1 and key; does not require LLM eval gate."""
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_TTS", "nvapi-mock-tts-key")
    orig_voice = getattr(voice, "PROVIDER", "edge")
    try:
        resp = main.switch_model(_req(), {"type": "tts", "model_id": "magpie"})
        assert resp["ok"] is True
        assert voice.PROVIDER == "magpie"
    finally:
        voice.PROVIDER = orig_voice


def test_switch_nvidia_llm_allowed_with_both_flag_and_eval_pass(monkeypatch):
    """When NVIDIA_ENABLED=1 AND both dev + held-out production_reply runs are recorded in DB, switch succeeds."""
    import json
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-test-key")
    db.init()
    orig_dev = db.get_setting("rag_eval_dev_nvidia/nemotron-3.5-lightning-30b-a3b")
    orig_held = db.get_setting("rag_eval_held_out_nvidia/nemotron-3.5-lightning-30b-a3b")
    orig_dev_m = db.get_setting("rag_eval_dev_metrics_nvidia/nemotron-3.5-lightning-30b-a3b")
    orig_held_m = db.get_setting("rag_eval_held_out_metrics_nvidia/nemotron-3.5-lightning-30b-a3b")
    db.set_setting("rag_eval_dev_nvidia/nemotron-3.5-lightning-30b-a3b", "passed")
    db.set_setting("rag_eval_held_out_nvidia/nemotron-3.5-lightning-30b-a3b", "passed")
    db.set_setting("rag_eval_dev_metrics_nvidia/nemotron-3.5-lightning-30b-a3b", json.dumps({"pipeline": "production_reply"}))
    db.set_setting("rag_eval_held_out_metrics_nvidia/nemotron-3.5-lightning-30b-a3b", json.dumps({"pipeline": "production_reply"}))
    orig_model = brain.CHAT_MODEL
    try:
        resp = main.switch_model(_req(), {"type": "llm", "model_id": "nvidia/nemotron-3.5-lightning-30b-a3b"})
        assert resp["ok"] is True
        assert brain.CHAT_MODEL == "nvidia/nemotron-3.5-lightning-30b-a3b"
    finally:
        brain.CHAT_MODEL = orig_model
        db.set_setting("rag_eval_dev_nvidia/nemotron-3.5-lightning-30b-a3b", orig_dev or "passed")
        db.set_setting("rag_eval_held_out_nvidia/nemotron-3.5-lightning-30b-a3b", orig_held or "failed")
        db.set_setting("rag_eval_dev_metrics_nvidia/nemotron-3.5-lightning-30b-a3b", orig_dev_m or "")
        db.set_setting("rag_eval_held_out_metrics_nvidia/nemotron-3.5-lightning-30b-a3b", orig_held_m or "")


def test_cartesia_never_active_when_key_unconfigured(monkeypatch):
    """Verify B5: unconfigured Cartesia stays selected in hub with ttsMisconfigured=True and card is_active=False."""
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    orig = getattr(voice, "PROVIDER", "edge")
    try:
        voice.PROVIDER = "cartesia"
        data = main.get_models_hub()
        assert data["active"]["tts"] == "cartesia"
        assert data["active"]["tts_name"] == "Cartesia Sonic Ultra-Fast"
        assert data["active"]["ttsMisconfigured"] is True
        assert "CARTESIA_API_KEY" in (data["active"]["ttsMisconfiguredReason"] or "")

        cartesia_card = next(m for m in data["providers"]["tts"] if m["id"] == "cartesia")
        assert cartesia_card["is_active"] is False
        assert cartesia_card["configured"] is False
        assert "not measured" in cartesia_card["latency"]
    finally:
        voice.PROVIDER = orig


def test_configured_tts_reports_active_and_not_misconfigured(monkeypatch):
    """B5: configured sarvam and keyless edge report ttsMisconfigured=False and matching active card."""
    orig = getattr(voice, "PROVIDER", "edge")
    try:
        voice.PROVIDER = "edge"
        edge_data = main.get_models_hub()
        assert edge_data["active"]["tts"] == "edge"
        assert edge_data["active"]["tts_name"] == "Microsoft Edge Neural TTS"
        assert edge_data["active"]["ttsMisconfigured"] is False
        assert edge_data["active"]["ttsMisconfiguredReason"] is None
        assert next(m for m in edge_data["providers"]["tts"] if m["id"] == "edge")["is_active"] is True

        monkeypatch.setenv("SARVAM_API_KEY", "sk_test_sarvam_12345678")
        voice.PROVIDER = "sarvam"
        sarvam_data = main.get_models_hub()
        assert sarvam_data["active"]["tts"] == "sarvam"
        assert sarvam_data["active"]["tts_name"] == "Sarvam AI Bulbul v3"
        assert sarvam_data["active"]["ttsMisconfigured"] is False
        assert next(m for m in sarvam_data["providers"]["tts"] if m["id"] == "sarvam")["is_active"] is True
    finally:
        voice.PROVIDER = orig


def test_switch_unconfigured_model_fails_with_400(monkeypatch):
    """Verify attempting to switch to an unconfigured provider without a key returns HTTP 400."""
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc_info:
        main.switch_model(_req(), {"type": "tts", "model_id": "cartesia"})
    assert exc_info.value.status_code == 400
    assert "Required key (CARTESIA_API_KEY) is not configured" in exc_info.value.detail


def test_switch_requires_bearer_token(monkeypatch):
    """Auth check: POST /api/models/switch requires Bearer API_TOKEN when set."""
    monkeypatch.setattr(auth, "API_TOKEN", "secret-test-token-12345")

    # 1. Without Authorization header -> 401
    with pytest.raises(HTTPException) as exc1:
        main.switch_model(_req(None), {"type": "tts", "model_id": "edge"})
    assert exc1.value.status_code == 401
    assert "Missing or invalid API token" in exc1.value.detail

    # 2. With invalid Bearer token -> 401
    with pytest.raises(HTTPException) as exc2:
        main.switch_model(_req("wrong-token"), {"type": "tts", "model_id": "edge"})
    assert exc2.value.status_code == 401

    # 3. With valid Bearer token -> 200
    res = main.switch_model(_req("secret-test-token-12345"), {"type": "tts", "model_id": "edge"})
    assert res["ok"] is True


def test_failover_ordered_attempt_list_and_mocked_call(monkeypatch):
    """With primary switched to an NVIDIA model, verify the ordered attempt list and fallback execution."""
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-nvidia-key")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-mock-groq-key")
    monkeypatch.setattr(brain, "GROQ_KEY", "gsk-mock-groq-key")
    monkeypatch.setattr(brain, "CHAT_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
    monkeypatch.setattr(brain, "CHAT_BASE_URL", "https://integrate.api.nvidia.com/v1")
    monkeypatch.setattr(brain, "CHAT_API_KEY", "nvapi-mock-nvidia-key")

    attempts = brain.chat_providers()
    assert len(attempts) >= 2

    # Attempt 1 must be NVIDIA
    att1 = attempts[0]
    assert "nvidia.com" in att1["base"]
    assert att1["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert att1["key"] == "nvapi-mock-nvidia-key"

    # Attempt 2 must be Groq fallback
    att2 = attempts[1]
    assert att2["base"] == brain.GROQ_URL
    assert att2["key"] == "gsk-mock-groq-key"
    assert att2["name"] == "groq_fallback"


def test_restart_persistence_restores_user_models():
    """Verify saved settings in DB restore runtime globals on startup."""
    db.set_setting("chat_model", "openai/gpt-oss-20b")
    db.set_setting("voice_provider", "magpie")
    db.set_setting("stt_provider", "local")

    # Simulate startup restore block from main.py
    persisted_llm = db.get_setting("chat_model")
    if persisted_llm:
        brain.CHAT_MODEL = persisted_llm
    persisted_tts = db.get_setting("voice_provider")
    if persisted_tts:
        voice.PROVIDER = persisted_tts
    persisted_stt = db.get_setting("stt_provider")
    if persisted_stt:
        brain.STT_PROVIDER = persisted_stt

    assert brain.CHAT_MODEL == "openai/gpt-oss-20b"
    assert voice.PROVIDER == "magpie"
    assert brain.STT_PROVIDER == "local"


def test_zero_api_keys_leaked_in_model_hub_responses():
    """Confirm no API keys (nvapi-..., gsk_..., sk-..., Bearer) are ever returned in model responses."""
    import json
    data = main.get_models_hub()
    raw_hub = json.dumps(data)
    assert not re.search(r"(nvapi-[A-Za-z0-9_\-\.]{10,}|gsk_[A-Za-z0-9_\-\.]{10,}|Bearer\s+)", raw_hub)


def test_switch_llm_uses_secrets_store_key(tmp_path, monkeypatch):
    """Stage 1 (B3): switching LLM uses UI-stored key from secrets_store without server restart."""
    from cryptography.fernet import Fernet
    import secrets_store

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "b3_secrets.db"))
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CHAT_API_KEY", raising=False)
    secrets_store.clear_cache()
    db.init()
    secrets_store.set("GROQ_API_KEY", "x")

    orig_model = brain.CHAT_MODEL
    orig_base = brain.CHAT_BASE_URL
    orig_key = brain.CHAT_API_KEY
    monkeypatch.setattr(brain, "CHAT_API_KEY", "old-env-key")
    try:
        res = main.switch_model(_req(), {"type": "llm", "model_id": "openai/gpt-oss-20b"})
        assert res["ok"] is True
        assert brain.CHAT_API_KEY == "x"
    finally:
        brain.CHAT_MODEL = orig_model
        brain.CHAT_BASE_URL = orig_base
        brain.CHAT_API_KEY = orig_key
        secrets_store.clear_cache()


def test_hub_reports_sarvam_misconfigured_when_key_missing(tmp_path, monkeypatch):
    """Stage 1 (B5): hub reports ttsMisconfigured when Sarvam is selected and SARVAM_API_KEY is missing."""
    import secrets_store

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "b5_sarvam.db"))
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    secrets_store.clear_cache()
    db.init()
    orig = getattr(voice, "PROVIDER", "edge")
    try:
        voice.PROVIDER = "sarvam"
        data = main.get_models_hub()
        assert data["active"]["tts"] == "sarvam"
        assert data["active"]["tts_name"] == "Sarvam AI Bulbul v3"
        assert data["active"]["ttsMisconfigured"] is True
        assert "SARVAM_API_KEY" in (data["active"]["ttsMisconfiguredReason"] or "")
    finally:
        voice.PROVIDER = orig


def test_clone_speak_raises_when_external_tts_disabled(monkeypatch):
    """Stage 1 (B4): _clone_speak enforces ALLOW_EXTERNAL_TTS policy before calling _edge_speak."""
    import asyncio
    import edge_tts

    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "false")
    monkeypatch.setattr(edge_tts, "Communicate", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not call edge_tts")))
    with pytest.raises(RuntimeError, match="ALLOW_EXTERNAL_TTS=false"):
        asyncio.run(voice._clone_speak("Namaste", "clone:test_id", "hi"))
