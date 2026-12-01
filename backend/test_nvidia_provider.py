"""Tests for Part N1: NVIDIA Provider Abstraction & Failover Layer.
Tests use mocks only: no network, no live keys.
"""
import asyncio
import os
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
import httpx

import brain


def test_nvidia_disabled_by_default(monkeypatch):
    """When NVIDIA_ENABLED=0 or unset, NVIDIA endpoints should not appear in chat_providers."""
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-primary-key")
    providers = brain.chat_providers()
    assert not any(p.get("is_nvidia") for p in providers)
    assert not any("nemotron" in p.get("model", "") for p in providers)


def test_nvidia_in_failover_chain_when_enabled(monkeypatch):
    """When NVIDIA_ENABLED=1, NVIDIA provider is added behind primary/secondary in chat_providers."""
    monkeypatch.delenv("VF_TEST_MODE", raising=False)
    monkeypatch.setattr(brain, "CHAT_BASE_URL", brain.GROQ_URL)
    monkeypatch.setattr(brain, "CHAT_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-key-1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_2", "nvapi-mock-key-2")
    monkeypatch.setenv("NVIDIA_MODEL_LLM", "nvidia/nemotron-3.5-lightning-30b-a3b")
    providers = brain.chat_providers()
    nvidia_providers = [p for p in providers if p.get("is_nvidia")]
    assert len(nvidia_providers) >= 1
    assert nvidia_providers[0]["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert "integrate.api.nvidia.com" in nvidia_providers[0]["base"]


def test_nvidia_key_missing_skipped(monkeypatch):
    """If NVIDIA_ENABLED=1 but keys are blank/missing, no invalid NVIDIA provider is attached."""
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "")
    monkeypatch.setenv("NVIDIA_KEY_LLM_2", "")
    providers = brain.chat_providers()
    nvidia_providers = [p for p in providers if p.get("is_nvidia")]
    assert len(nvidia_providers) == 0


def test_nvidia_voice_thinking_off_by_default():
    """For NVIDIA / Nemotron, thinking must be OFF by default for voice latency."""
    provider = {
        "base": "https://integrate.api.nvidia.com/v1",
        "key": "nvapi-test",
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "is_nvidia": True,
    }
    body = brain._chat_body(provider, [{"role": "user", "content": "hello"}], with_tools=False)
    template_kwargs = body.get("chat_template_kwargs", {})
    assert template_kwargs.get("enable_thinking") is False


import anyio

def test_failover_to_nvidia_when_primary_down(monkeypatch):
    """When primary provider fails with 500, failover to NVIDIA executes and succeeds."""
    async def _test():
        monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
        monkeypatch.delenv("VF_TEST_MODE", raising=False)
        monkeypatch.setenv("NVIDIA_ENABLED", "1")
        monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-key")
        monkeypatch.setenv("NVIDIA_MODEL_LLM", "nvidia/nemotron-3.5-lightning-30b-a3b")

        mock_resp_500 = MagicMock()
        mock_resp_500.status_code = 500
        mock_resp_500.text = "Internal Server Error"

        mock_resp_200 = MagicMock()
        mock_resp_200.status_code = 200
        mock_resp_200.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "Reply from Nemotron via NVIDIA"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}
        }
        mock_resp_200.headers = {}

        async def mock_post(url, *args, **kwargs):
            if "nvidia" in url or "integrate.api.nvidia.com" in url:
                return mock_resp_200
            return mock_resp_500

        with patch.object(brain.http(), "post", side_effect=mock_post):
            msg = await brain._chat_once([{"role": "user", "content": "hi"}], with_tools=False)
            assert msg["content"] == "Reply from Nemotron via NVIDIA"

    anyio.run(_test)


def test_nvidia_timeout_fails_over_to_next(monkeypatch):
    """If NVIDIA times out, the failover chain continues to the next provider."""
    async def _test():
        monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
        monkeypatch.delenv("VF_TEST_MODE", raising=False)
        monkeypatch.setenv("NVIDIA_ENABLED", "1")
        monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-mock-key-1")
        monkeypatch.setenv("FALLBACK_BASE_URL", "https://mock.fallback.com/v1")
        monkeypatch.setenv("FALLBACK_API_KEY", "fallback-key")
        monkeypatch.setenv("FALLBACK_MODEL", "mock-fallback-model")

        mock_resp_200 = MagicMock()
        mock_resp_200.status_code = 200
        mock_resp_200.json.return_value = {
            "choices": [{"message": {"role": "assistant", "content": "Reply from final fallback"}}],
            "usage": {}
        }
        mock_resp_200.headers = {}

        async def mock_post(url, *args, **kwargs):
            if "integrate.api.nvidia.com" in url:
                raise httpx.TimeoutException("NVIDIA timeout")
            if "mock.fallback.com" in url:
                return mock_resp_200
            # Primary fails
            m = MagicMock()
            m.status_code = 503
            m.text = "Service Unavailable"
            return m

        with patch.object(brain.http(), "post", side_effect=mock_post):
            msg = await brain._chat_once([{"role": "user", "content": "hi"}], with_tools=False)
            assert msg["content"] == "Reply from final fallback"

    anyio.run(_test)


def test_no_key_in_logs_on_failure(monkeypatch, caplog):
    """Ensure raw nvapi keys are never written to logs during rate-limits or failures."""
    async def _test():
        raw_key = "nvapi-SECRET-KEY-123456789"
        monkeypatch.setenv("NVIDIA_ENABLED", "1")
        monkeypatch.setenv("NVIDIA_KEY_LLM_1", raw_key)
        monkeypatch.setenv("CHAT_API_KEY", "")  # force skip primary

        mock_resp_429 = MagicMock()
        mock_resp_429.status_code = 429
        mock_resp_429.headers = {"Retry-After": "0.1"}
        mock_resp_429.json.return_value = {"error": {"message": f"Rate limit for {raw_key}"}}
        mock_resp_429.text = f"Rate limit for {raw_key}"

        with patch.object(brain.http(), "post", return_value=mock_resp_429):
            with pytest.raises(RuntimeError):
                await brain._chat_once([{"role": "user", "content": "hi"}], with_tools=False)

        log_text = caplog.text
        assert raw_key not in log_text, "Raw API key leaked into log output!"

    anyio.run(_test)
