"""Tests for Stage 2: automatic TTS/STT provider stats recording, 7-day summary, and Hub liveLatency."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.ai import brain
from app.core import db
import main
from app.speech import voice
from app.ai.provider_registry import PROVIDER_REGISTRY


@pytest.fixture
def stats_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "provider_stats_test.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init()
    voice.circuit_breaker.reset()
    return test_db


@pytest.mark.anyio
async def test_tts_records_edge_success_failure_and_never_spoken_text(stats_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("NVIDIA_ENABLED", "0")
    monkeypatch.setattr(voice, "voice_id", lambda: "hi-IN-SwaraNeural")

    async def fake_edge_ok(text, vid, locale, prosody=None):
        return b"FAKE_MP3"

    monkeypatch.setattr(voice, "_edge_speak", fake_edge_ok)
    secret_phrase = "SecretCustomerOrder98765"
    out = await voice.synthesize(secret_phrase, language="Hindi")
    assert out == b"FAKE_MP3"

    async def fake_edge_fail(text, vid, locale, prosody=None):
        raise ConnectionError("sensitive failure details SecretCustomerOrder98765")

    monkeypatch.setattr(voice, "_edge_speak", fake_edge_fail)
    with pytest.raises(ConnectionError):
        await voice.synthesize(secret_phrase, language="Hindi")

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT kind, provider, language, ok, latency_ms, error FROM provider_stats ORDER BY id ASC"
        ).fetchall()

    assert len(rows) == 2
    assert rows[0]["kind"] == "tts"
    assert rows[0]["provider"] == "edge"
    assert rows[0]["ok"] == 1
    assert rows[0]["language"] == "hi"
    assert rows[0]["error"] == ""

    assert rows[1]["kind"] == "tts"
    assert rows[1]["provider"] == "edge"
    assert rows[1]["ok"] == 0
    assert rows[1]["error"] == "ConnectionError"

    # Spoken text and exception payload must NEVER appear anywhere in provider_stats
    for r in rows:
        for col in dict(r).values():
            assert secret_phrase not in str(col)
            assert "sensitive failure details" not in str(col)


@pytest.mark.anyio
async def test_tts_record_failure_never_breaks_synthesize(stats_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setattr(voice, "voice_id", lambda: "hi-IN-SwaraNeural")
    monkeypatch.setattr(voice, "_edge_speak", AsyncMock(return_value=b"AUDIO_OK"))

    def broken_record(*args, **kwargs):
        raise RuntimeError("db locked")

    monkeypatch.setattr(db, "record_provider_call", broken_record)
    out = await voice.synthesize("Namaste", language="Hindi")
    assert out == b"AUDIO_OK"


@pytest.mark.anyio
async def test_tts_skips_recording_on_empty_text_and_open_circuit_breaker(stats_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setattr(voice, "voice_id", lambda: "hi-IN-SwaraNeural")
    monkeypatch.setattr(voice, "_edge_speak", AsyncMock(return_value=b"AUDIO_OK"))

    # Empty / emoji-only early return must not write stats
    assert await voice.synthesize("😊👍", language="Hindi") == b""

    # Open circuit breaker must not write stats
    voice.circuit_breaker.state = "OPEN"
    voice.circuit_breaker.opened_at = 1e18
    with pytest.raises(RuntimeError, match="circuit breaker"):
        await voice.synthesize("Namaste", language="Hindi")
    voice.circuit_breaker.reset()

    with db.connect() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM provider_stats").fetchone()[0]
    assert cnt == 0


@pytest.mark.anyio
async def test_tts_clone_records_openvoice_provider(stats_db, monkeypatch):
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setattr(voice, "voice_id", lambda: "clone:owner_01")
    monkeypatch.setattr(voice, "_clone_speak", AsyncMock(return_value=b"CLONE_MP3"))

    out = await voice.synthesize("Aapka order confirm hai", language="Hindi")
    assert out == b"CLONE_MP3"

    with db.connect() as conn:
        rows = conn.execute("SELECT provider, ok FROM provider_stats").fetchall()
    assert len(rows) == 1
    assert rows[0]["provider"] == "openvoice"
    assert rows[0]["ok"] == 1


@pytest.mark.anyio
async def test_stt_records_local_success_failure_and_ignores_vad_gate(stats_db, monkeypatch):
    monkeypatch.setattr(brain, "STT_PROVIDER", "local")
    monkeypatch.setattr(brain, "stt_backend", lambda: "local")

    # 1. Rejected by VAD/RMS gate (< 400 bytes non-RIFF) -> NO row written
    _, status, _ = await brain.transcribe_detailed(b"\x01" * 100, language="hi")
    assert status == "silence"

    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM provider_stats").fetchone()[0] == 0

    # 2. Local transcriber succeeds -> ok=1, provider='local', no transcript stored
    transcript_secret = "MeraOrderNumber4321"
    monkeypatch.setattr(brain, "_transcribe_local", lambda *a, **k: transcript_secret)
    text, status, _ = await brain.transcribe_detailed(b"\x02" * 500, language="hi")
    assert text == transcript_secret
    assert status == "valid"

    # 3. Local transcriber raises -> ok=0, short error class recorded
    def fail_local(*args, **kwargs):
        raise ValueError("decode crash MeraOrderNumber4321")

    monkeypatch.setattr(brain, "_transcribe_local", fail_local)
    with pytest.raises(ValueError):
        await brain.transcribe_detailed(b"\x02" * 500, language="hi")

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT kind, provider, language, ok, error FROM provider_stats ORDER BY id ASC"
        ).fetchall()

    assert len(rows) == 2
    assert rows[0]["kind"] == "stt"
    assert rows[0]["provider"] == "local"
    assert rows[0]["ok"] == 1
    assert rows[0]["error"] == ""

    assert rows[1]["kind"] == "stt"
    assert rows[1]["provider"] == "local"
    assert rows[1]["ok"] == 0
    assert rows[1]["error"] == "ValueError"

    for r in rows:
        for col in dict(r).values():
            assert transcript_secret not in str(col)
            assert "decode crash" not in str(col)


@pytest.mark.anyio
async def test_stt_record_failure_never_breaks_transcribe(stats_db, monkeypatch):
    monkeypatch.setattr(brain, "STT_PROVIDER", "local")
    monkeypatch.setattr(brain, "stt_backend", lambda: "local")
    monkeypatch.setattr(brain, "_transcribe_local", lambda *a, **k: "haanji bilkul")
    monkeypatch.setattr(db, "record_provider_call", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stat err")))

    text, status, _ = await brain.transcribe_detailed(b"\x02" * 500, language="hi")
    assert text == "haanji bilkul"
    assert status == "valid"


def test_summary_percentiles_7day_prune_and_hub_live_latency(stats_db):
    old_ts = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO provider_stats (kind, provider, language, ok, latency_ms, error, ts) VALUES (?,?,?,?,?,?,?)",
            ("tts", "edge", "hi-IN", 1, 9999, "", old_ts),
        )

    for ms, ok in [(100, True), (200, True), (300, True), (400, True), (2000, False)]:
        db.record_provider_call("tts", "edge", ok, ms, language="hi-IN", error="" if ok else "TimeoutError")

    summary = db.provider_stats_summary("tts")
    edge_stats = summary["edge"]
    assert edge_stats["n"] == 5
    assert edge_stats["median_ms"] == 300
    assert edge_stats["p95_ms"] == 400 or edge_stats["p95_ms"] == 2000  # percentile in sorted list
    assert edge_stats["medianMs"] == edge_stats["median_ms"]
    assert edge_stats["p95Ms"] == edge_stats["p95_ms"]
    assert edge_stats["success_rate"] == 0.8
    assert edge_stats["successRate"] == 0.8

    # Old (>7 days) row must have been pruned
    with db.connect() as conn:
        old_left = conn.execute("SELECT COUNT(*) FROM provider_stats WHERE latency_ms = 9999").fetchone()[0]
    assert old_left == 0

    hub = main.get_models_hub()
    edge_card = next(c for c in hub["providers"]["tts"] if c["id"] == "edge")
    assert edge_card["latency"].startswith("indicative: ")
    assert edge_card["indicative"] is True
    assert "liveLatency" in edge_card
    assert "n=5" in edge_card["liveLatency"]
    assert "80% ok" in edge_card["liveLatency"]


def test_provider_registry_indicative_and_cost_wording():
    for entry in PROVIDER_REGISTRY.values():
        assert entry["latency"].startswith("indicative: "), f"{entry['id']} missing indicative prefix"
        assert entry["indicative"] is True, f"{entry['id']} missing indicative=True"
    assert PROVIDER_REGISTRY["edge"]["cost"] == "Unofficial free endpoint (no commercial licence guarantee)"
    assert PROVIDER_REGISTRY["cartesia"]["cost"] == "Paid (see cartesia.ai/pricing)"
    assert PROVIDER_REGISTRY["sarvam"]["cost"] == "Pay-as-you-go (see sarvam.ai/api-pricing)"
