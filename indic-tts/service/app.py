"""IndicVoice FastAPI Synthesis Service (Phase 7).

Security & lifecycle guarantees:
- Refuses startup without INDIC_TTS_TOKEN; constant-time token compare on all routes except /healthz.
- Tenant derived exclusively from the authenticated service token or backend-HMAC assertion, never raw X-Tenant-ID headers.
- Never accepts raw reference audio on /v1/synthesize; always resolves reference audio by voice_id via voice-core consent check.
- Enforces max body bytes, max text length, per-voice & per-tenant rate limits (429), and GPU concurrency + synthesis timeouts (503).
- Tags output PCM16 WAVs with RIFF synthetic metadata; redacts tokens, customer text, and audio paths from logs.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import soundfile as sf
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from indic_tts.consent import (
    RateLimitExceededError,
    _append_riff_info_tags,
    apply_optional_watermark,
)
from indic_tts.frontend.config import FrontendConfig

from .config import ServiceConfig, validate_service_config
from .consent_client import (
    VerifiedVoiceRecord,
    VoiceConsentLookupError,
    VoiceCoreConsentClient,
)

logger = logging.getLogger("indic_tts.service")

_LANG_NAMES_FALLBACK = {
    "hi": "Hindi",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
}


class SynthesizeRequest(BaseModel):
    """Strict synthesis payload; extra fields (like ref_audio) are forbidden."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1)
    language: str = Field(default="hi", min_length=2, max_length=16)
    voice_id: str = Field(..., min_length=1, max_length=128)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    steps: int = Field(default=16, ge=4, le=64)


class SlidingWindowLimiter:
    """Thread-safe 1-hour sliding window limiter matching Phase 6 ConsentManager."""

    def __init__(self, voice_limit: int = 120, tenant_limit: int = 300) -> None:
        self.voice_limit = int(voice_limit)
        self.tenant_limit = int(tenant_limit)
        self._lock = threading.Lock()
        self._voice_events: Dict[str, List[float]] = {}
        self._tenant_events: Dict[str, List[float]] = {}

    def check_and_consume(self, tenant_id: str, voice_id: str) -> None:
        now = time.time()
        cutoff = now - 3600.0
        with self._lock:
            t_key = tenant_id
            t_recent = [t for t in self._tenant_events.get(t_key, []) if t >= cutoff]
            if len(t_recent) >= self.tenant_limit:
                raise RateLimitExceededError(
                    f"Rate limit exceeded for tenant ({self.tenant_limit}/hour)"
                )
            v_key = f"{tenant_id}:{voice_id}"
            v_recent = [t for t in self._voice_events.get(v_key, []) if t >= cutoff]
            if len(v_recent) >= self.voice_limit:
                raise RateLimitExceededError(
                    f"Rate limit exceeded for voice ({self.voice_limit}/hour)"
                )
            t_recent.append(now)
            v_recent.append(now)
            self._tenant_events[t_key] = t_recent
            self._voice_events[v_key] = v_recent


def encode_tagged_wav_bytes(
    wav: np.ndarray,
    sr: int,
    voice_id: str,
    language: str,
    consent_verified: bool = True,
) -> bytes:
    """Apply optional watermark hook, write PCM16 WAV in-memory, and attach synthetic RIFF INFO tags."""
    watermarked, _wm_meta = apply_optional_watermark(np.asarray(wav, dtype=np.float32), sr=sr)
    buf = io.BytesIO()
    sf.write(buf, watermarked, int(sr), subtype="PCM_16", format="WAV")
    comment = (
        f"synthetic_tts=true;provider=IndicVoice;language={language};"
        f"voice_id={voice_id};consent_verified={str(consent_verified).lower()}"
    )
    return _append_riff_info_tags(
        buf.getvalue(),
        {"ISFT": "IndicVoice Synthetic TTS", "ICMT": comment},
    )


def load_languages_payload(cfg: ServiceConfig, model_available: bool) -> Dict[str, Any]:
    """Build `/v1/languages` payload strictly from frontend.yaml + language_status.json."""
    try:
        fcfg = FrontendConfig.from_yaml(cfg.frontend_config_path)
        lang_names = {code: lang.name for code, lang in fcfg.languages.items()}
    except Exception:
        lang_names = dict(_LANG_NAMES_FALLBACK)

    status_map: Dict[str, Dict[str, Any]] = {}
    status_path = Path(cfg.language_status_path)
    if status_path.is_file():
        try:
            raw = json.loads(status_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                status_map = raw
        except Exception:
            status_map = {}

    items: List[Dict[str, Any]] = []
    for code, name in lang_names.items():
        entry = status_map.get(code) if isinstance(status_map.get(code), dict) else {}
        raw_status = str(entry.get("status", "")).strip().lower()
        if not model_available:
            final_status = "unavailable"
        elif raw_status in ("stable", "experimental"):
            final_status = raw_status
        else:
            final_status = "unavailable"

        items.append(
            {
                "code": code,
                "name": name,
                "status": final_status,
                "wer": entry.get("wer") if model_available else None,
                "speaker_cosine": entry.get("speaker_cosine") if model_available else None,
                "reasons": entry.get("reasons", []) if model_available else ["no_checkpoint"],
            }
        )

    return {
        "model_status": "ready" if model_available else "unavailable",
        "languages": items,
    }


def _decode_ref_input(rec: VerifiedVoiceRecord) -> Any:
    if rec.ref_audio_path:
        return rec.ref_audio_path
    if rec.ref_audio_bytes:
        wav, sr = sf.read(io.BytesIO(rec.ref_audio_bytes), dtype="float32")
        return np.asarray(wav, dtype=np.float32), int(sr)
    raise VoiceConsentLookupError(403, "Reference audio unavailable.", kind="revoked")


def sign_tenant_assertion(token: str, tenant_id: str) -> str:
    """Create HMAC-bound tenant assertion header signed with INDIC_TTS_TOKEN."""
    mac = hmac.new(token.encode("utf-8"), tenant_id.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{tenant_id}:{mac}"


def _resolve_authenticated_tenant(request: Request, cfg: ServiceConfig) -> str:
    """Verify INDIC_TTS_TOKEN (constant-time) and derive tenant from signed backend context ONLY.

    Untrusted client headers such as `X-Tenant-Id` or `X-Tenant-ID` are completely ignored.
    """
    auth_header = request.headers.get("authorization") or ""
    token_candidate = ""
    if auth_header.lower().startswith("bearer "):
        token_candidate = auth_header[7:].strip()
    if not token_candidate or not cfg.token or not hmac.compare_digest(token_candidate, cfg.token):
        raise HTTPException(status_code=401, detail="Invalid or missing service token.")

    signed_header = (request.headers.get("x-indic-tenant-auth") or "").strip()
    if signed_header and ":" in signed_header:
        t_part, sig_part = signed_header.split(":", 1)
        expected = hmac.new(cfg.token.encode("utf-8"), t_part.encode("utf-8"), hashlib.sha256).hexdigest()
        if t_part and hmac.compare_digest(sig_part, expected):
            return t_part
        raise HTTPException(status_code=403, detail="Invalid tenant signature.")

    return cfg.default_tenant


def _write_service_audit(
    cfg: ServiceConfig,
    event: str,
    tenant_id: str,
    voice_id: str,
    language: str,
    status: str,
    text_len: int = 0,
    latency_ms: int = 0,
    reason: str = "",
) -> None:
    """Write redacted audit event (no tokens, no customer text, no audio file paths)."""
    if not cfg.audit_log_path:
        return
    try:
        p = Path(cfg.audit_log_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "tenant_id": tenant_id,
            "voice_id": voice_id,
            "language": language,
            "status": status,
            "text_chars": int(text_len),
            "latency_ms": int(latency_ms),
            "reason": reason,
        }
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.debug("Audit write skipped: %s", exc.__class__.__name__)


def create_app(
    config: Optional[ServiceConfig] = None,
    synthesizer: Any = None,
    consent_client: Any = None,
) -> FastAPI:
    """Create configured IndicVoice FastAPI service."""
    cfg = config or ServiceConfig.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        validate_service_config(cfg)
        if application.state.synthesizer is None and cfg.checkpoint_path and Path(cfg.checkpoint_path).is_file():
            from indic_tts.infer.synthesizer import load_synthesizer_from_checkpoint

            application.state.synthesizer = load_synthesizer_from_checkpoint(
                checkpoint_path=cfg.checkpoint_path,
                frontend_config_path=cfg.frontend_config_path,
                codec_name=cfg.codec_name,
                device=cfg.device,
            )
        yield

    app = FastAPI(title="IndicVoice TTS Service", version="1.0.0", lifespan=lifespan)
    app.state.config = cfg
    app.state.synthesizer = synthesizer
    app.state.consent_client = consent_client or VoiceCoreConsentClient(
        base_url=cfg.voice_core_url,
        api_key=cfg.voice_core_api_key,
    )
    app.state.limiter = SlidingWindowLimiter(
        voice_limit=cfg.voice_rate_limit_per_hour,
        tenant_limit=cfg.tenant_rate_limit_per_hour,
    )
    app.state.gpu_semaphore = asyncio.Semaphore(cfg.max_concurrency)
    app.state.audit_lock = threading.Lock()

    async def require_auth_tenant(request: Request) -> str:
        return _resolve_authenticated_tenant(request, cfg)

    @app.middleware("http")
    async def limit_body_size(request: Request, call_next):
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > cfg.max_body_bytes:
            return Response(status_code=413, content="Request body exceeds maximum allowed size.")
        if request.method in ("POST", "PUT", "PATCH"):
            body = await request.body()
            if len(body) > cfg.max_body_bytes:
                return Response(status_code=413, content="Request body exceeds maximum allowed size.")
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        model_available = app.state.synthesizer is not None
        return {
            "status": "ok",
            "model_status": "ready" if model_available else "unavailable",
        }

    @app.get("/v1/languages")
    async def list_languages(_tenant: str = Depends(require_auth_tenant)):
        model_available = app.state.synthesizer is not None
        return load_languages_payload(cfg, model_available=model_available)

    async def _prepare_synthesis(payload: SynthesizeRequest, tenant_id: str) -> VerifiedVoiceRecord:
        clean_text = (payload.text or "").strip()
        if not clean_text:
            raise HTTPException(status_code=422, detail="Text must not be empty.")
        if len(clean_text) > cfg.max_text_chars:
            raise HTTPException(
                status_code=422,
                detail=f"Text exceeds maximum length of {cfg.max_text_chars} characters.",
            )

        if app.state.synthesizer is None:
            raise HTTPException(status_code=503, detail="IndicVoice model checkpoint is unavailable.")

        lang_payload = load_languages_payload(cfg, model_available=True)
        known_codes = {item["code"]: item["status"] for item in lang_payload["languages"]}
        if payload.language not in known_codes:
            raise HTTPException(status_code=422, detail=f"Unsupported language '{payload.language}'.")
        if known_codes[payload.language] == "unavailable":
            raise HTTPException(status_code=503, detail=f"Language '{payload.language}' is unavailable.")

        try:
            app.state.limiter.check_and_consume(tenant_id=tenant_id, voice_id=payload.voice_id)
        except RateLimitExceededError as exc:
            _write_service_audit(
                cfg, "synth_rate_limited", tenant_id, payload.voice_id, payload.language,
                status="denied", text_len=len(clean_text), reason="rate_limit",
            )
            raise HTTPException(
                status_code=429,
                detail=str(exc),
                headers={"Retry-After": "60"},
            ) from exc

        try:
            return await app.state.consent_client.verify_voice(
                voice_id=payload.voice_id,
                tenant_id=tenant_id,
            )
        except VoiceConsentLookupError as exc:
            _write_service_audit(
                cfg, "synth_consent_denied", tenant_id, payload.voice_id, payload.language,
                status="denied", text_len=len(clean_text), reason=exc.kind,
            )
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/v1/synthesize")
    async def synthesize(
        payload: SynthesizeRequest,
        tenant_id: str = Depends(require_auth_tenant),
    ):
        t0 = time.perf_counter()
        verified = await _prepare_synthesis(payload, tenant_id)
        ref_input = _decode_ref_input(verified)
        synth = app.state.synthesizer
        sem: asyncio.Semaphore = app.state.gpu_semaphore

        try:
            await asyncio.wait_for(sem.acquire(), timeout=cfg.queue_timeout_sec)
        except asyncio.TimeoutError as exc:
            _write_service_audit(
                cfg, "synth_queue_timeout", tenant_id, payload.voice_id, payload.language,
                status="error", text_len=len(payload.text), reason="queue_timeout",
            )
            raise HTTPException(
                status_code=503,
                detail="GPU synthesis queue timed out.",
                headers={"Retry-After": "2"},
            ) from exc

        success = False
        try:
            wav = await asyncio.wait_for(
                asyncio.to_thread(
                    synth.generate,
                    payload.text.strip(),
                    payload.language,
                    ref_input,
                    None,
                    payload.steps,
                    2.0,
                    0.7,
                    payload.speed,
                ),
                timeout=cfg.synth_timeout_sec,
            )
            sr = int(getattr(getattr(synth, "codec", None), "sample_rate", 24000))
            wav_bytes = encode_tagged_wav_bytes(
                wav=np.asarray(wav, dtype=np.float32),
                sr=sr,
                voice_id=payload.voice_id,
                language=payload.language,
                consent_verified=True,
            )
            success = True
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            _write_service_audit(
                cfg, "synth_ok", tenant_id, payload.voice_id, payload.language,
                status="ok", text_len=len(payload.text), latency_ms=elapsed_ms,
            )
            await app.state.consent_client.record_provider_call(
                voice_id=payload.voice_id,
                latency_ms=elapsed_ms,
                input_units=len(payload.text.strip()),
                success=True,
                is_mock=False,
            )
            return Response(
                content=wav_bytes,
                media_type="audio/wav",
                headers={"Cache-Control": "no-store", "X-IndicVoice-Synthetic": "true"},
            )
        except asyncio.TimeoutError as exc:
            _write_service_audit(
                cfg, "synth_timeout", tenant_id, payload.voice_id, payload.language,
                status="error", text_len=len(payload.text), reason="synth_timeout",
            )
            raise HTTPException(status_code=503, detail="Synthesis timed out.") from exc
        finally:
            sem.release()
            if not success:
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                await app.state.consent_client.record_provider_call(
                    voice_id=payload.voice_id,
                    latency_ms=elapsed_ms,
                    input_units=len(payload.text.strip()),
                    success=False,
                    is_mock=False,
                )

    @app.post("/v1/synthesize/stream")
    async def synthesize_stream(
        payload: SynthesizeRequest,
        tenant_id: str = Depends(require_auth_tenant),
    ):
        t0 = time.perf_counter()
        verified = await _prepare_synthesis(payload, tenant_id)
        ref_input = _decode_ref_input(verified)
        synth = app.state.synthesizer
        sem: asyncio.Semaphore = app.state.gpu_semaphore

        try:
            await asyncio.wait_for(sem.acquire(), timeout=cfg.queue_timeout_sec)
        except asyncio.TimeoutError as exc:
            raise HTTPException(
                status_code=503,
                detail="GPU synthesis queue timed out.",
                headers={"Retry-After": "2"},
            ) from exc

        try:
            chunks = await asyncio.wait_for(
                asyncio.to_thread(
                    lambda: list(
                        synth.generate_stream(
                            payload.text.strip(),
                            payload.language,
                            ref_input,
                            None,
                            payload.steps,
                            2.0,
                            0.7,
                            payload.speed,
                        )
                    )
                ),
                timeout=cfg.synth_timeout_sec,
            )
        except asyncio.TimeoutError as exc:
            sem.release()
            raise HTTPException(status_code=503, detail="Streaming synthesis timed out.") from exc
        except Exception:
            sem.release()
            raise

        sem.release()
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        _write_service_audit(
            cfg, "synth_stream_ok", tenant_id, payload.voice_id, payload.language,
            status="ok", text_len=len(payload.text), latency_ms=elapsed_ms,
        )
        await app.state.consent_client.record_provider_call(
            voice_id=payload.voice_id,
            latency_ms=elapsed_ms,
            input_units=len(payload.text.strip()),
            success=True,
            is_mock=False,
        )

        async def _iter_ndjson():
            for ch in chunks:
                wav_bytes = encode_tagged_wav_bytes(
                    wav=np.asarray(ch.audio, dtype=np.float32),
                    sr=int(ch.sample_rate),
                    voice_id=payload.voice_id,
                    language=payload.language,
                    consent_verified=True,
                )
                line = json.dumps(
                    {
                        "index": int(ch.index),
                        "sample_rate": int(ch.sample_rate),
                        "synth_time_sec": round(float(ch.synth_time_sec), 4),
                        "synthetic_tts": True,
                        "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
                    }
                )
                yield (line + "\n").encode("utf-8")

        return StreamingResponse(
            _iter_ndjson(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-IndicVoice-Synthetic": "true"},
        )

    return app


def get_app() -> FastAPI:
    return create_app()

