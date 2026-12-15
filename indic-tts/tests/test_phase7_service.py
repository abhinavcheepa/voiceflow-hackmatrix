"""Offline Phase 7 tests for the indic-tts FastAPI service (no GPU, no network)."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
from fastapi.testclient import TestClient

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.consent import read_riff_info_tags  # noqa: E402
from indic_tts.infer.streaming import StreamChunk  # noqa: E402
from service.app import create_app, sign_tenant_assertion  # noqa: E402
from service.config import ServiceConfig  # noqa: E402
from service.consent_client import VerifiedVoiceRecord, VoiceConsentLookupError  # noqa: E402


class _FakeCodec:
    sample_rate = 24000


class _FakeSynthesizer:
    def __init__(self, delay_sec: float = 0.0) -> None:
        self.codec = _FakeCodec()
        self.delay_sec = delay_sec
        self.calls: List[Dict[str, Any]] = []

    def generate(
        self,
        text: str,
        language: str,
        ref_audio: Any,
        ref_text: Any = None,
        steps: int = 16,
        cfg_scale: float = 2.0,
        temperature: float = 0.7,
        speed: float = 1.0,
    ) -> np.ndarray:
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        self.calls.append({"text": text, "language": language, "steps": steps, "speed": speed})
        return np.zeros(4800, dtype=np.float32)

    def generate_stream(
        self,
        text: str,
        language: str,
        ref_audio: Any,
        ref_text: Any = None,
        steps: int = 16,
        cfg_scale: float = 2.0,
        temperature: float = 0.7,
        speed: float = 1.0,
    ):
        self.calls.append({"text": text, "language": language, "steps": steps, "stream": True})
        yield StreamChunk(
            index=0,
            text=text,
            audio=np.zeros(2400, dtype=np.float32),
            sample_rate=24000,
            synth_time_sec=0.01,
        )


@dataclass
class _VoiceEntry:
    tenant_id: str
    status: str
    consent_active: bool
    ref_wav_path: str


class _MockConsentClient:
    def __init__(self, entries: Dict[str, _VoiceEntry]) -> None:
        self.entries = entries
        self.provider_calls: List[Dict[str, Any]] = []

    async def verify_voice(self, voice_id: str, tenant_id: str) -> VerifiedVoiceRecord:
        item = self.entries.get(voice_id)
        if not item:
            raise VoiceConsentLookupError(404, "Voice not found.", kind="missing")
        if item.tenant_id != tenant_id:
            raise VoiceConsentLookupError(403, "Tenant mismatch for requested voice.", kind="tenant_mismatch")
        if item.status in ("revoked", "purged") or not item.consent_active:
            raise VoiceConsentLookupError(403, "Consent for this voice is missing or revoked.", kind="revoked")
        return VerifiedVoiceRecord(
            voice_id=voice_id,
            tenant_id=item.tenant_id,
            owner_id=item.tenant_id,
            status=item.status,
            consent_active=True,
            ref_audio_path=item.ref_wav_path,
        )

    async def record_provider_call(
        self,
        voice_id: str,
        latency_ms: int,
        input_units: int,
        success: bool,
        is_mock: bool = False,
    ) -> None:
        self.provider_calls.append(
            {
                "voice_id": voice_id,
                "latency_ms": latency_ms,
                "input_units": input_units,
                "success": success,
                "is_mock": is_mock,
            }
        )


def _write_dummy_wav(path: Path) -> str:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.zeros(4800, dtype=np.float32), 24000, subtype="PCM_16")
    return str(path)


def test_service_refuses_to_start_without_token(tmp_path: Path) -> None:
    cfg = ServiceConfig(
        token="",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(tmp_path / "missing_status.json"),
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    app = create_app(config=cfg, synthesizer=_FakeSynthesizer())
    with pytest.raises(RuntimeError, match="INDIC_TTS_TOKEN"):
        with TestClient(app):
            pass


def test_token_required_on_all_routes_except_healthz_and_constant_time_compare(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(json.dumps({"hi": {"status": "stable"}}), encoding="utf-8")
    cfg = ServiceConfig(
        token="constant-time-secret-token",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    app = create_app(config=cfg, synthesizer=_FakeSynthesizer())

    compare_calls: list[tuple[Any, Any]] = []
    orig_compare = hmac.compare_digest

    def _spy_compare(a, b):
        compare_calls.append((a, b))
        return orig_compare(a, b)

    monkeypatch.setattr("service.app.hmac.compare_digest", _spy_compare)

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/v1/languages").status_code == 401
        assert client.post("/v1/synthesize", json={"text": "hi", "language": "hi", "voice_id": "v1"}).status_code == 401
        assert client.post("/v1/synthesize/stream", json={"text": "hi", "language": "hi", "voice_id": "v1"}).status_code == 401

        assert client.get("/v1/languages", headers={"Authorization": "Bearer wrong-tok"}).status_code == 401
        assert client.get("/v1/languages", headers={"Authorization": "Bearer constant-time-secret-token"}).status_code == 200
        assert len(compare_calls) >= 2


def test_languages_unavailable_without_checkpoint_even_when_status_file_says_stable(tmp_path: Path) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(json.dumps({"hi": {"status": "stable", "wer": 0.1}}), encoding="utf-8")

    cfg = ServiceConfig(
        token="secret-tok",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    app = create_app(config=cfg, synthesizer=None)
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"status": "ok", "model_status": "unavailable"}
        resp = client.get("/v1/languages", headers={"Authorization": "Bearer secret-tok"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["model_status"] == "unavailable"
        assert all(item["status"] == "unavailable" for item in body["languages"])


def test_languages_reads_badges_when_model_ready(tmp_path: Path) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(
        json.dumps(
            {
                "hi": {"status": "stable", "wer": 0.12, "speaker_cosine": 0.78},
                "mr": {"status": "experimental", "wer": 0.28, "reasons": ["wer_high"]},
            }
        ),
        encoding="utf-8",
    )
    cfg = ServiceConfig(
        token="secret-tok",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    app = create_app(config=cfg, synthesizer=_FakeSynthesizer())
    with TestClient(app) as client:
        resp = client.get("/v1/languages", headers={"Authorization": "Bearer secret-tok"})
        assert resp.status_code == 200
        by_code = {x["code"]: x["status"] for x in resp.json()["languages"]}
        assert by_code == {"hi": "stable", "mr": "experimental", "ta": "unavailable", "te": "unavailable"}


def test_oversize_body_rejected_413(tmp_path: Path) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(json.dumps({"hi": {"status": "stable"}}), encoding="utf-8")
    cfg = ServiceConfig(
        token="tok-413",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        max_body_bytes=512,
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    app = create_app(config=cfg, synthesizer=_FakeSynthesizer())
    with TestClient(app) as client:
        resp = client.post(
            "/v1/synthesize",
            headers={"Authorization": "Bearer tok-413"},
            json={"text": "a" * 600, "language": "hi", "voice_id": "v1"},
        )
        assert resp.status_code == 413


def test_per_voice_and_per_tenant_rate_limits_429(tmp_path: Path) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(json.dumps({"hi": {"status": "stable"}}), encoding="utf-8")
    ref_wav = _write_dummy_wav(tmp_path / "ref.wav")
    consent_client = _MockConsentClient(
        {
            "v1": _VoiceEntry("default", "ready", True, ref_wav),
            "v2": _VoiceEntry("default", "ready", True, ref_wav),
        }
    )

    # 1. Per-voice limit (max 1/hr)
    cfg_voice = ServiceConfig(
        token="tok-rl",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        voice_rate_limit_per_hour=1,
        tenant_rate_limit_per_hour=10,
        audit_log_path=str(tmp_path / "audit1.jsonl"),
    )
    with TestClient(create_app(cfg_voice, _FakeSynthesizer(), consent_client)) as client:
        hdr = {"Authorization": "Bearer tok-rl"}
        assert client.post("/v1/synthesize", headers=hdr, json={"text": "ok", "language": "hi", "voice_id": "v1"}).status_code == 200
        r_v429 = client.post("/v1/synthesize", headers=hdr, json={"text": "ok", "language": "hi", "voice_id": "v1"})
        assert r_v429.status_code == 429
        assert "Retry-After" in r_v429.headers

    # 2. Per-tenant limit (max 2/hr across distinct voices)
    cfg_tenant = ServiceConfig(
        token="tok-rl",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        voice_rate_limit_per_hour=5,
        tenant_rate_limit_per_hour=2,
        audit_log_path=str(tmp_path / "audit2.jsonl"),
    )
    with TestClient(create_app(cfg_tenant, _FakeSynthesizer(), consent_client)) as client:
        hdr = {"Authorization": "Bearer tok-rl"}
        assert client.post("/v1/synthesize", headers=hdr, json={"text": "ok", "language": "hi", "voice_id": "v1"}).status_code == 200
        assert client.post("/v1/synthesize", headers=hdr, json={"text": "ok", "language": "hi", "voice_id": "v2"}).status_code == 200
        r_t429 = client.post("/v1/synthesize", headers=hdr, json={"text": "ok", "language": "hi", "voice_id": "v2"})
        assert r_t429.status_code == 429
        assert "Retry-After" in r_t429.headers


def test_security_limits_consent_tenant_and_redacted_logs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(json.dumps({"hi": {"status": "stable"}}), encoding="utf-8")
    ref_wav = _write_dummy_wav(tmp_path / "secret_other_tenant_dir" / "ref.wav")
    audit_path = tmp_path / "audit.jsonl"

    consent_client = _MockConsentClient(
        {
            "v_ok": _VoiceEntry("default", "ready", True, ref_wav),
            "v_revoked": _VoiceEntry("default", "revoked", False, ref_wav),
            "v_other": _VoiceEntry("tenant_b", "ready", True, ref_wav),
        }
    )
    cfg = ServiceConfig(
        token="super-secret-token-xyz",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        max_text_chars=1000,
        max_body_bytes=4096,
        voice_rate_limit_per_hour=10,
        tenant_rate_limit_per_hour=10,
        audit_log_path=str(audit_path),
    )
    app = create_app(config=cfg, synthesizer=_FakeSynthesizer(), consent_client=consent_client)
    headers = {"Authorization": "Bearer super-secret-token-xyz"}

    with caplog.at_level(logging.DEBUG, logger="indic_tts.service"):
        with TestClient(app) as client:
            # 1. Raw reference audio forbidden in request schema
            r_extra = client.post(
                "/v1/synthesize",
                headers=headers,
                json={"text": "नमस्ते", "language": "hi", "voice_id": "v_ok", "ref_audio": "AAAA"},
            )
            assert r_extra.status_code == 422

            # 2. Text > 1000 chars rejected
            r_long = client.post(
                "/v1/synthesize",
                headers=headers,
                json={"text": "अ" * 1001, "language": "hi", "voice_id": "v_ok"},
            )
            assert r_long.status_code == 422

            # 3. Spoofed X-Tenant-Id header ignored; tenant B voice blocked under default tenant
            r_tenant = client.post(
                "/v1/synthesize",
                headers={**headers, "X-Tenant-Id": "tenant_b"},
                json={"text": "नमस्ते", "language": "hi", "voice_id": "v_other"},
            )
            assert r_tenant.status_code == 403

            # 4. Missing and revoked consent blocked
            assert client.post(
                "/v1/synthesize",
                headers=headers,
                json={"text": "नमस्ते", "language": "hi", "voice_id": "v_missing"},
            ).status_code == 404
            assert client.post(
                "/v1/synthesize",
                headers=headers,
                json={"text": "नमस्ते", "language": "hi", "voice_id": "v_revoked"},
            ).status_code == 403

            # 5. Authorized synthesis succeeds with RIFF synthetic metadata tag
            secret_customer_phrase = "CONFIDENTIAL_CUSTOMER_OTP_9988"
            r_ok = client.post(
                "/v1/synthesize",
                headers=headers,
                json={"text": secret_customer_phrase, "language": "hi", "voice_id": "v_ok", "steps": 8},
            )
            assert r_ok.status_code == 200
            assert r_ok.headers.get("X-IndicVoice-Synthetic") == "true"
            out_wav = tmp_path / "out.wav"
            out_wav.write_bytes(r_ok.content)
            tags = read_riff_info_tags(out_wav)
            assert "synthetic_tts=true" in tags.get("ICMT", "")
            assert "voice_id=v_ok" in tags.get("ICMT", "")
            assert len(consent_client.provider_calls) == 1

            # 6. Streaming endpoint works cleanly
            r_stream = client.post(
                "/v1/synthesize/stream",
                headers=headers,
                json={"text": "नमस्ते", "language": "hi", "voice_id": "v_ok", "steps": 8},
            )
            assert r_stream.status_code == 200
            stream_line = json.loads(r_stream.text.strip().splitlines()[0])
            assert stream_line["synthetic_tts"] is True
            assert stream_line["wav_b64"]

            # 7. Signed tenant assertion works legitimately for tenant_b
            r_b = client.post(
                "/v1/synthesize",
                headers={
                    **headers,
                    "X-Indic-Tenant-Auth": sign_tenant_assertion("super-secret-token-xyz", "tenant_b"),
                },
                json={"text": "नमस्ते", "language": "hi", "voice_id": "v_other"},
            )
            assert r_b.status_code == 200

            # 8. Neither audit log nor Python logger records may contain token, customer text, or paths
            raw_audit = audit_path.read_text(encoding="utf-8")
            combined_logs = raw_audit + "\n" + caplog.text
            assert "super-secret-token-xyz" not in combined_logs
            assert secret_customer_phrase not in combined_logs
            assert "secret_other_tenant_dir" not in combined_logs


def test_queue_timeout_and_synth_timeout_return_503(tmp_path: Path) -> None:
    status_file = tmp_path / "language_status.json"
    status_file.write_text(json.dumps({"hi": {"status": "stable"}}), encoding="utf-8")
    ref_wav = _write_dummy_wav(tmp_path / "ref.wav")
    consent_client = _MockConsentClient({"v_ok": _VoiceEntry("default", "ready", True, ref_wav)})

    cfg_timeout = ServiceConfig(
        token="tok",
        frontend_config_path=str(_INDIC_ROOT / "configs" / "frontend.yaml"),
        language_status_path=str(status_file),
        queue_timeout_sec=0.05,
        synth_timeout_sec=0.05,
        audit_log_path=str(tmp_path / "audit.jsonl"),
    )
    slow_app = create_app(
        config=cfg_timeout,
        synthesizer=_FakeSynthesizer(delay_sec=0.25),
        consent_client=consent_client,
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(slow_app) as client:
        resp_synth = client.post(
            "/v1/synthesize",
            headers=headers,
            json={"text": "नमस्ते", "language": "hi", "voice_id": "v_ok"},
        )
        assert resp_synth.status_code == 503

    fast_app = create_app(
        config=cfg_timeout,
        synthesizer=_FakeSynthesizer(delay_sec=0.0),
        consent_client=consent_client,
    )
    with TestClient(fast_app) as client:
        fast_app.state.gpu_semaphore = asyncio.Semaphore(0)
        resp_q = client.post(
            "/v1/synthesize",
            headers=headers,
            json={"text": "नमस्ते", "language": "hi", "voice_id": "v_ok"},
        )
        assert resp_q.status_code == 503
        assert "Retry-After" in resp_q.headers
