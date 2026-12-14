"""Configuration for the IndicVoice FastAPI synthesis service."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ServiceConfig:
    """Runtime settings parsed strictly from environment variables."""

    token: str
    host: str = "0.0.0.0"
    port: int = 8300
    checkpoint_path: str = ""
    codec_name: str = "mimi"
    frontend_config_path: str = "indic-tts/configs/frontend.yaml"
    language_status_path: str = "indic-tts/data/eval/language_status.json"
    voice_core_url: str = "http://127.0.0.1:8200"
    voice_core_api_key: str = ""
    default_tenant: str = "default"
    max_text_chars: int = 1000
    max_body_bytes: int = 16384
    voice_rate_limit_per_hour: int = 120
    tenant_rate_limit_per_hour: int = 300
    max_concurrency: int = 1
    queue_timeout_sec: float = 2.0
    synth_timeout_sec: float = 15.0
    audit_log_path: str = "indic-tts/data/service_audit.jsonl"
    device: str = "cpu"

    @classmethod
    def from_env(cls) -> "ServiceConfig":
        repo_indic = Path(__file__).resolve().parents[1]
        return cls(
            token=os.getenv("INDIC_TTS_TOKEN", "").strip(),
            host=os.getenv("INDIC_TTS_HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=int(os.getenv("INDIC_TTS_PORT", "8300")),
            checkpoint_path=os.getenv("INDIC_TTS_CHECKPOINT", "").strip(),
            codec_name=os.getenv("INDIC_TTS_CODEC", "mimi").strip() or "mimi",
            frontend_config_path=os.getenv(
                "INDIC_TTS_FRONTEND_CONFIG",
                str(repo_indic / "configs" / "frontend.yaml"),
            ).strip(),
            language_status_path=os.getenv(
                "INDIC_TTS_LANGUAGE_STATUS",
                str(repo_indic / "data" / "eval" / "language_status.json"),
            ).strip(),
            voice_core_url=os.getenv("VOICE_CORE_URL", "http://127.0.0.1:8200").strip().rstrip("/"),
            voice_core_api_key=os.getenv("VOICE_CORE_API_KEY", "").strip(),
            default_tenant=os.getenv("INDIC_TTS_DEFAULT_TENANT", "default").strip() or "default",
            max_text_chars=max(1, int(os.getenv("INDIC_TTS_MAX_TEXT_CHARS", "1000"))),
            max_body_bytes=max(256, int(os.getenv("INDIC_TTS_MAX_BODY_BYTES", "16384"))),
            voice_rate_limit_per_hour=max(1, int(os.getenv("INDIC_TTS_RATE_LIMIT_VOICE", "120"))),
            tenant_rate_limit_per_hour=max(1, int(os.getenv("INDIC_TTS_RATE_LIMIT_TENANT", "300"))),
            max_concurrency=max(1, int(os.getenv("INDIC_TTS_MAX_CONCURRENCY", "1"))),
            queue_timeout_sec=max(0.05, float(os.getenv("INDIC_TTS_QUEUE_TIMEOUT_SEC", "2.0"))),
            synth_timeout_sec=max(0.05, float(os.getenv("INDIC_TTS_SYNTH_TIMEOUT_SEC", "15.0"))),
            audit_log_path=os.getenv(
                "INDIC_TTS_AUDIT_LOG",
                str(repo_indic / "data" / "service_audit.jsonl"),
            ).strip(),
            device=os.getenv("INDIC_TTS_DEVICE", "cpu").strip() or "cpu",
        )


def validate_service_config(cfg: ServiceConfig) -> None:
    """Fail closed if required internal service secret is missing."""
    if not cfg.token:
        raise RuntimeError(
            "INDIC_TTS_TOKEN must be set before starting the IndicVoice service."
        )

