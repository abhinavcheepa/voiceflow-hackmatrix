"""Tests for Stage 3: provider_router, routing modes, fallback + default voice, silence preservation, and budgets."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
import main
from app.speech import provider_router
from app.speech import voice


@pytest.fixture
def router_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "router_test.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    voice.circuit_breaker.reset()
    return test_db


def test_order_per_mode_manual_fastest_accurate_balanced(router_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-sarvam")
    monkeypatch.setenv("CARTESIA_API_KEY", "sk-test-cartesia")
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")

    # Seed >=5 calls per provider: cartesia fastest (120ms), edge medium (300ms), sarvam slowest (600ms)
    for _ in range(5):
        db.record_provider_call("tts", "cartesia", True, 120, language="hi")
        db.record_provider_call("tts", "edge", True, 300, language="hi")
        db.record_provider_call("tts", "sarvam", True, 600, language="hi")

    # Seed benchmark WER: sarvam best (0.04), edge mid (0.12), cartesia worst (0.40)
    db.set_setting(
        "benchmark:latest",
        json.dumps({
            "ts": "2026-12-04T00:00:00Z",
            "results": [
                {"id": "sarvam", "ok": True, "wer": 0.04},
                {"id": "edge", "ok": True, "wer": 0.12},
                {"id": "cartesia", "ok": True, "wer": 0.40},
            ],
        }),
    )

    provider_router.set_routing_mode("manual")
    order, note = provider_router.order("tts", "hi")
    assert note == "manual"
    assert order[0] == "sarvam"
    assert set(order) == {"sarvam", "edge", "cartesia"}

    provider_router.set_routing_mode("fastest")
    order, note = provider_router.order("tts", "hi")
    assert note == "fastest"
    assert order == ["cartesia", "edge", "sarvam"]

    provider_router.set_routing_mode("accurate")
    order, note = provider_router.order("tts", "hi")
    assert note == "accurate"
    assert order == ["sarvam", "edge", "cartesia"]

    # Balanced:
    # edge: norm_lat = (300-120)/(600-120)=0.375, norm_wer=(0.12-0.04)/(0.40-0.04)=0.222 -> avg=0.299
    # cartesia: norm_lat=0.0, norm_wer=1.0 -> avg=0.5
    # sarvam: norm_lat=1.0, norm_wer=0.0 -> avg=0.5
    provider_router.set_routing_mode("balanced")
    order, note = provider_router.order("tts", "hi")
    assert note == "balanced"
    assert order[0] == "edge"


def test_language_filter_and_unconfigured_and_external_policy(router_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-sarvam")
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setattr(voice, "API_KEY", "")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")

    # Unconfigured providers (cartesia, magpie) excluded for Hindi
    order_hi, _ = provider_router.order("tts", "hi")
    assert set(order_hi) == {"edge", "sarvam"}

    # Bengali ('bn'): only edge supports bn in EDGE_BY_LANGUAGE; sarvam does not
    order_bn, _ = provider_router.order("tts", "bn")
    assert order_bn == ["edge"]

    # External policy disabled -> external TTS excluded
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "false")
    order_blocked, _ = provider_router.order("tts", "hi")
    assert order_blocked == []

    # STT external policy disabled -> groq excluded, local kept
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_123")
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", False)
    monkeypatch.setattr(brain, "_local_stt_available", lambda: True)
    stt_blocked, _ = provider_router.order("stt", "hi")
    assert stt_blocked == ["local"]

    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "stt_backend", lambda: "groq")
    stt_allowed, _ = provider_router.order("stt", "hi")
    assert stt_allowed == ["groq", "local", "sarvam-stt"]


def test_no_data_behaves_like_manual(router_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-sarvam")
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")

    # Seed only 4 samples (< 5 threshold)
    for _ in range(4):
        db.record_provider_call("tts", "sarvam", True, 100, language="hi")

    provider_router.set_routing_mode("fastest")
    order, note = provider_router.order("tts", "hi")
    assert note == "no data yet"
    assert order == ["edge", "sarvam"]

    # Accurate with no benchmark stored
    provider_router.set_routing_mode("accurate")
    order_acc, note_acc = provider_router.order("tts", "hi")
    assert note_acc == "no data yet"
    assert order_acc == ["edge", "sarvam"]


@pytest.mark.anyio
async def test_synthesize_falls_back_to_next_provider_with_its_default_voice(router_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-sarvam")
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setattr(voice, "voice_id", lambda: "hi-IN-SwaraNeural")

    seen_sarvam_vid = []

    async def fail_edge(text, vid, locale, prosody=None):
        raise RuntimeError("edge socket down")

    async def ok_sarvam(text, vid, locale, prosody=None):
        seen_sarvam_vid.append(vid)
        return b"SARVAM_MP3"

    monkeypatch.setattr(voice, "_edge_speak", fail_edge)
    monkeypatch.setattr(voice, "_sarvam_speak", ok_sarvam)

    out = await voice.synthesize("Namaste", language="Hindi")
    assert out == b"SARVAM_MP3"
    # Must pass Sarvam's own default voice ('ritu'), NEVER Edge's voice id
    assert seen_sarvam_vid == ["ritu"]
    assert voice.circuit_breaker.state == "CLOSED"
    assert len(voice.circuit_breaker.failure_times) == 0

    # Reverse direction: selected Sarvam ('ritu') fails -> falls back to Edge default ('hi-IN-SwaraNeural')
    seen_edge_vid = []
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")
    monkeypatch.setattr(voice, "voice_id", lambda: "ritu")

    async def fail_sarvam(text, vid, locale, prosody=None):
        raise RuntimeError("sarvam 503")

    async def ok_edge(text, vid, locale, prosody=None):
        seen_edge_vid.append(vid)
        return b"EDGE_MP3"

    monkeypatch.setattr(voice, "_sarvam_speak", fail_sarvam)
    monkeypatch.setattr(voice, "_edge_speak", ok_edge)

    out2 = await voice.synthesize("Namaste", language="Hindi")
    assert out2 == b"EDGE_MP3"
    assert seen_edge_vid == ["hi-IN-SwaraNeural"]


@pytest.mark.anyio
async def test_clone_voice_does_not_fall_back(router_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-sarvam")
    monkeypatch.setattr(voice, "voice_id", lambda: "clone:owner_01")

    sarvam_called = False

    async def fail_clone(*args, **kwargs):
        raise RuntimeError("clone error")

    async def trap_sarvam(*args, **kwargs):
        nonlocal sarvam_called
        sarvam_called = True
        return b"SHOULD_NOT_RUN"

    monkeypatch.setattr(voice, "_clone_speak", fail_clone)
    monkeypatch.setattr(voice, "_sarvam_speak", trap_sarvam)

    with pytest.raises(RuntimeError, match="clone error"):
        await voice.synthesize("Hello", language="Hindi")
    assert sarvam_called is False


@pytest.mark.anyio
async def test_stt_does_not_fall_back_on_silence_but_falls_back_on_error(router_db, monkeypatch):
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "STT_PROVIDER", "groq")
    monkeypatch.setattr(brain, "stt_backend", lambda: "groq")
    monkeypatch.setattr(brain, "GROQ_KEY", "gsk_test_123")
    monkeypatch.setattr(brain, "_local_stt_available", lambda: True)

    local_calls = 0

    def fake_local(*args, **kwargs):
        nonlocal local_calls
        local_calls += 1
        return "local fallback text"

    monkeypatch.setattr(brain, "_transcribe_local", fake_local)

    # 1. Valid 'silence' from groq must NOT trigger fallback to local
    monkeypatch.setattr(
        brain,
        "_transcribe_groq_detailed",
        AsyncMock(return_value=("", "silence", "all_segments_no_speech")),
    )
    txt, status, reason = await brain.transcribe_detailed(b"\x01" * 500, language="hi")
    assert txt == ""
    assert status == "silence"
    assert reason == "all_segments_no_speech"
    assert local_calls == 0

    # 2. Exception from groq DOES trigger fallback to local
    monkeypatch.setattr(
        brain,
        "_transcribe_groq_detailed",
        AsyncMock(side_effect=RuntimeError("groq timeout")),
    )
    txt2, status2, reason2 = await brain.transcribe_detailed(b"\x01" * 500, language="hi")
    assert txt2 == "local fallback text"
    assert status2 == "valid"
    assert reason2 == "ok"
    assert local_calls == 1


@pytest.mark.anyio
async def test_tts_and_stt_total_budget_respected(router_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-sarvam")
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setenv("TTS_TOTAL_BUDGET_SECONDS", "0.08")
    monkeypatch.setattr(voice, "voice_id", lambda: "hi-IN-SwaraNeural")

    sarvam_called = False

    async def slow_edge(text, vid, locale, prosody=None):
        await asyncio.sleep(0.25)
        return b"TOO_LATE"

    async def trap_sarvam(*args, **kwargs):
        nonlocal sarvam_called
        sarvam_called = True
        return b"SECOND"

    monkeypatch.setattr(voice, "_edge_speak", slow_edge)
    monkeypatch.setattr(voice, "_sarvam_speak", trap_sarvam)

    with pytest.raises(TimeoutError):
        await voice.synthesize("Namaste", language="Hindi")
    assert sarvam_called is False

    # STT budget check
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(brain, "STT_PROVIDER", "groq")
    monkeypatch.setattr(brain, "stt_backend", lambda: "groq")
    monkeypatch.setattr(brain, "GROQ_KEY", "gsk_test_123")
    monkeypatch.setattr(brain, "_local_stt_available", lambda: True)
    monkeypatch.setenv("STT_TOTAL_BUDGET_SECONDS", "0.08")

    local_called = False

    async def slow_groq(*args, **kwargs):
        await asyncio.sleep(0.25)
        return ("too late", "valid", "ok")

    def trap_local(*args, **kwargs):
        nonlocal local_called
        local_called = True
        return "second"

    monkeypatch.setattr(brain, "_transcribe_groq_detailed", slow_groq)
    monkeypatch.setattr(brain, "_transcribe_local", trap_local)

    with pytest.raises(TimeoutError):
        await brain.transcribe_detailed(b"\x01" * 500, language="hi")
    assert local_called is False


def test_routing_endpoints_and_hub_health(router_db, monkeypatch):
    monkeypatch.setattr(auth, "API_TOKEN", "test_routing_token")
    client = TestClient(main.app)
    headers = {"Authorization": "Bearer test_routing_token"}

    r_get = client.get("/api/models/routing", headers=headers)
    assert r_get.status_code == 200
    assert r_get.json()["mode"] == "manual"

    # Unauthenticated PUT rejected
    r_unauth = client.put("/api/models/routing", json={"mode": "fastest"})
    assert r_unauth.status_code in (401, 403)
    r_bad = client.put("/api/models/routing", headers=headers, json={"mode": "invalid_mode"})
    assert r_bad.status_code == 400

    r_put = client.put("/api/models/routing", headers=headers, json={"mode": "fastest"})
    assert r_put.status_code == 200
    assert r_put.json()["mode"] == "fastest"
    assert r_put.json()["note"] == "no data yet"

    r_hub = client.get("/api/models/hub", headers=headers)
    assert r_hub.status_code == 200
    assert r_hub.json()["routing"] == {"mode": "fastest", "note": "no data yet"}

    r_health = client.get("/health", headers=headers)
    assert r_health.status_code == 200
    assert r_health.json()["routing"] == {"mode": "fastest", "note": "no data yet"}
