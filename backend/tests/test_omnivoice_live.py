"""Mocked tests (no GPU) for Stage 5: OmniVoice live synthesis, WhatsApp voice replies, gated calls, and cleanup."""
from __future__ import annotations

import asyncio
import io
import json
import math
import struct
import wave
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.speech import cloning
from app.core import db
import main
from app.speech import omnivoice_preview
from app.speech import voice
from app.chat import whatsapp
from app.speech.voice_core_client import voice_core_client


def _make_wav(seconds: float = 0.4, sr: int = 24000) -> bytes:
    n = int(seconds * sr)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = [int(8000 * math.sin(2 * math.pi * 220 * i / sr)) for i in range(n)]
        w.writeframes(struct.pack(f"<{n}h", *frames))
    return buf.getvalue()


@pytest.fixture
def omni_live_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setenv("API_TOKEN", "omni-live-test-token-32-chars-min")
    monkeypatch.setattr(auth, "API_TOKEN", "omni-live-test-token-32-chars-min")
    monkeypatch.setenv("OMNIVOICE_STORAGE_DIR", str(tmp_path / "omni_store"))
    monkeypatch.setattr(omnivoice_preview, "find_spec", lambda name: object() if name == "omnivoice" else None)

    test_db = str(tmp_path / "omni_live.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    voice.circuit_breaker.reset()
    monkeypatch.setattr(whatsapp, "rate_limiter", whatsapp.WhatsAppRateLimiter())
    omnivoice_preview.last_result.update({"ok": None, "error": None, "elapsed_ms": None, "at": None})

    # The live tests authenticate with the shared API_TOKEN owner (resolves to the
    # default workspace), so the voice must live under the default tenant too.
    tenant = "default"
    vid = str(uuid4())
    folder = omnivoice_preview._private_dir(tenant)
    (folder / f"{vid}.wav").write_bytes(_make_wav())
    (folder / f"{vid}.pt").write_bytes(b"mock-prompt")
    (folder / f"{vid}.json").write_text(
        json.dumps({
            "id": vid,
            "name": "Owner Voice",
            "language": "hi",
            "backend": "local_cpu",
            "revoked_at": None,
        }),
        encoding="utf-8",
    )
    return {"tenant": tenant, "uuid": vid, "omni_id": f"omni:{tenant}:{vid}", "folder": folder}


@pytest.mark.anyio
async def test_whatsapp_omni_bypasses_voice_core_and_returns_mp3(omni_live_env, monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("TYPING_DELAY_MIN", "0")
    monkeypatch.setenv("TYPING_DELAY_MAX", "0")

    agent_row = db.save_agent(None, name="Priya", prompt="Helpful assistant", greeting="Namaste", language="Hindi", voice_id=omni_live_env["omni_id"], is_default=True)
    sender = "+919876500199"
    db.set_auto_reply_global(True)
    db.add_to_allowlist(sender)

    monkeypatch.setattr(db, "may_auto_reply", lambda phone: type("Dec", (), {"allowed": True, "reason": "ok"})())
    monkeypatch.setattr(brain, "reply", AsyncMock(return_value="Namaste, aapka order confirm hai."))
    monkeypatch.setattr(omnivoice_preview, "_preview_sync", lambda *a, **k: _make_wav())

    vc_called = False

    async def forbid_voice_core(*args, **kwargs):
        nonlocal vc_called
        vc_called = True
        raise AssertionError("voice_core_client.synthesize must be bypassed for omni: voice")

    monkeypatch.setattr(voice_core_client, "synthesize", forbid_voice_core)

    sent_audio = []

    async def fake_send_voice(to, audio_bytes):
        sent_audio.append(audio_bytes)
        return {"messages": [{"id": "wamid.123"}]}

    monkeypatch.setattr(whatsapp, "send_voice", fake_send_voice)

    assert agent_row["id"] >= 1
    await whatsapp.reply_to(sender, "Rohan", "mera status kya hai", is_voice=True, language="Hindi")

    assert vc_called is False
    assert len(sent_audio) == 1
    audio_out = sent_audio[0]
    assert len(audio_out) > 50
    # MP3 bytes must start with ID3 tag or MPEG sync frame (never raw RIFF WAV)
    assert not audio_out.startswith(b"RIFF")
    assert audio_out.startswith(b"ID3") or (audio_out[0] == 0xFF and (audio_out[1] & 0xE0) == 0xE0)


@pytest.mark.anyio
async def test_call_channel_with_live_calls_off_uses_base_voice_and_records_reason(omni_live_env, monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    db.set_setting("omni_live_calls", "0")

    omni_called = False

    async def trap_omni(*args, **kwargs):
        nonlocal omni_called
        omni_called = True
        return _make_wav()

    edge_vids = []

    async def fake_edge(text, vid, locale, prosody=None):
        edge_vids.append(vid)
        return b"BASE_EDGE_MP3"

    monkeypatch.setattr(omnivoice_preview, "synthesize_voice", trap_omni)
    monkeypatch.setattr(voice, "_edge_speak", fake_edge)

    out = await voice.synthesize("Namaste", language="Hindi", as_voice=omni_live_env["omni_id"], channel="call")
    assert out == b"BASE_EDGE_MP3"
    assert omni_called is False
    assert edge_vids == ["hi-IN-SwaraNeural"]
    assert "disabled" in (omnivoice_preview.last_result.get("error") or "").lower()
    assert voice.profile()["omniLastError"] == omnivoice_preview.last_result["error"]

    # Also verify /health includes omnivoice last_result
    token = main.auth.issue_session("default")[0]
    res = TestClient(main.app).get("/health", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["omnivoice"]["error"] == "omni disabled for live calls"


@pytest.mark.anyio
async def test_revoked_voice_falls_back_and_clears_saved_voice_and_agent(omni_live_env, monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("NVIDIA_ENABLED", "0")

    omni_id = omni_live_env["omni_id"]
    uid = omni_live_env["uuid"]
    voice.select(omni_id, "Owner Voice")
    agent_row = db.save_agent(None, name="AgentA", prompt="Sales", greeting="Hello", language="Hindi", voice_id=omni_id, is_default=True)
    assert voice.voice_id() == omni_id

    # Mark voice revoked in JSON
    meta_path = omni_live_env["folder"] / f"{uid}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["revoked_at"] = "2026-12-04T10:00:00+00:00"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    monkeypatch.setattr(voice, "_edge_speak", AsyncMock(return_value=b"FALLBACK_EDGE_MP3"))

    out = await voice.synthesize("Hello customer", language="Hindi", channel="whatsapp")
    assert out == b"FALLBACK_EDGE_MP3"
    assert db.get_setting(voice.VOICE_ID_KEY) == ""
    assert voice.voice_id() != omni_id
    assert db.get_agent(agent_row["id"])["voiceId"] == ""
    assert "revoked" in (voice.profile()["omniLastError"] or "").lower()


def test_mp3_strict_conversion_failure_raises():
    # Non-strict preserves existing WAV fallback behavior
    bad_bytes = b"NOT_A_VALID_WAV"
    assert cloning._wav_to_mp3(bad_bytes, strict=False) == bad_bytes
    # strict=True must raise RuntimeError instead of returning bad bytes under mp3 mime
    with pytest.raises(RuntimeError, match="MP3 conversion failed"):
        cloning._wav_to_mp3(bad_bytes, strict=True)


@pytest.mark.anyio
async def test_omnivoice_timeout_falls_back_with_reason(omni_live_env, monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setenv("OMNIVOICE_TIMEOUT_SECONDS", "0.05")

    async def slow_omni(*args, **kwargs):
        await asyncio.sleep(0.25)
        return _make_wav()

    monkeypatch.setattr(omnivoice_preview, "synthesize_voice", slow_omni)
    monkeypatch.setattr(voice, "_edge_speak", AsyncMock(return_value=b"TIMEOUT_FALLBACK_MP3"))

    out = await voice.synthesize("Namaste", language="Hindi", as_voice=omni_live_env["omni_id"], channel="whatsapp")
    assert out == b"TIMEOUT_FALLBACK_MP3"
    err = omnivoice_preview.last_result.get("error") or ""
    assert "timed out" in err.lower()
    assert voice.profile()["omniLastError"] == err


def test_select_rejects_revoked_and_missing_and_revoke_clears_and_benchmark(omni_live_env, monkeypatch):
    uid = omni_live_env["uuid"]
    omni_id = omni_live_env["omni_id"]
    headers = {"Authorization": "Bearer omni-live-test-token-32-chars-min"}
    client = TestClient(main.app)

    # Usable voice succeeds in select() and persists
    voice.select(omni_id, "Owner Voice")
    agent_row = db.save_agent(None, name="AgentB", prompt="Support", greeting="Hello", language="Hindi", voice_id=omni_id, is_default=True)

    # Benchmark route requires strict auth and records 3 sentences + median
    assert client.post(f"/api/voice/omnivoice/{uid}/benchmark").status_code == 401
    monkeypatch.setattr(omnivoice_preview, "_preview_sync", lambda *a, **k: _make_wav())
    bench = client.post(f"/api/voice/omnivoice/{uid}/benchmark", headers=headers)
    assert bench.status_code == 200, bench.text
    bdata = bench.json()
    assert len(bdata["samples_ms"]) == 3
    assert bdata["median_ms"] == sorted(bdata["samples_ms"])[1]
    assert db.get_setting(f"omni_latency_ms:{uid}") == str(bdata["median_ms"])

    # Revoke HTTP endpoint clears voice_id and agent.voice_id
    rev = client.post(f"/api/voice/omnivoice/{uid}/revoke", headers=headers)
    assert rev.status_code == 200
    assert db.get_setting(voice.VOICE_ID_KEY) == ""
    assert db.get_agent(agent_row["id"])["voiceId"] == ""

    # select() now rejects the revoked id (and POST /api/voice/select returns 400)
    with pytest.raises(ValueError, match="revoked"):
        voice.select(omni_id, "Owner Voice")

    r_sel = client.post(
        "/api/voice/select",
        json={"voice_id": omni_id, "name": "Owner Voice"},
        headers=headers,
    )
    assert r_sel.status_code == 400

    # Missing id also rejected
    with pytest.raises(ValueError, match="not found"):
        voice.select(f"omni:{omni_live_env['tenant']}:{uuid4()}", "Missing")


def test_omnivoice_busy_lock_fails_fast_without_starving_threads(omni_live_env):
    prompt_path = omni_live_env["folder"] / f"{omni_live_env['uuid']}.pt"
    assert omnivoice_preview._lock.acquire(blocking=False)
    try:
        with pytest.raises(omnivoice_preview.OmniVoiceError, match="busy") as exc_info:
            omnivoice_preview._preview_sync(prompt_path, "Namaste", "hi")
        assert exc_info.value.kind == "unavailable"
    finally:
        omnivoice_preview._lock.release()
