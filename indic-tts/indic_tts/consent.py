"""Phase 6 Voice Cloning Consent Store, Owner Safeguards, Audit Log & Synthetic Tagging.

Mirrors VoiceGuru's per-tenant consent store schema (`<storage_dir>/<tenant>/<voice_id>.json`
plus consent/reference WAVs and `audit_log.jsonl`) so Phase 7 integrates with zero impedance.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import struct
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

import numpy as np
import soundfile as sf

_BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if _BACKEND_DIR.is_dir() and str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.speech.consent_challenge import (  # noqa: E402
    _BASE_PHRASES,
    _CODE_LABEL,
    _DIGIT_WORDS,
    _SAFE_ID_RE,
    _TOKEN_DIGIT_MAP,
    ConsentChallengeConfig,
    ConsentChallengeStore,
    _normalize_phrase_tokens,
    _sanitize_scope,
    consent_phrase_matches,
)

from indic_tts.audio.metrics import cosine_similarity  # noqa: E402
from indic_tts.data.text_filters import ASRCallable  # noqa: E402


class ConsentError(PermissionError):
    """Base error for missing, invalid, mismatched, or revoked voice consent."""


class ConsentVerificationError(ConsentError):
    """Raised when consent ASR phrase match or speaker-verification check fails."""


class RateLimitExceededError(RuntimeError):
    """Raised when owner enrollment or synthesis exceeds configured rate limits."""


@dataclass(frozen=True)
class ConsentConfig(ConsentChallengeConfig):
    """Policy parameters for consent verification and operational safeguards."""

    max_enrolls_per_hour: int = 10
    max_synth_per_hour: int = 120


def apply_optional_watermark(wav: np.ndarray, sr: int = 24000) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Apply commercial-permissive acoustic watermark if available, else document TODO.

    TODO(watermark): No commercial-permissive (MIT/Apache-2.0) lightweight neural audio
    watermarking package is bundled yet (e.g. AudioSeal weights carry CC-BY-NC-4.0 and
    cannot enter production). When a commercial-safe watermarker is audited in
    indic-tts/DATA_LICENSES.md, hook it here before RIFF metadata tagging.
    """
    _ = sr
    return np.asarray(wav, dtype=np.float32), {
        "watermark_applied": False,
        "watermark_status": "TODO_requires_commercial_safe_audio_watermark",
    }


def _append_riff_info_tags(wav_bytes: bytes, tags: Dict[str, str]) -> bytes:
    """Append standard RIFF ``LIST/INFO`` chunk to PCM WAV without modifying audio samples."""
    if not wav_bytes.startswith(b"RIFF") or len(wav_bytes) < 12 or not tags:
        return wav_bytes

    subchunks = bytearray(b"INFO")
    for fourcc, val in tags.items():
        if len(fourcc) != 4:
            continue
        encoded = val.encode("utf-8") + b"\x00"
        if len(encoded) % 2 == 1:
            encoded += b"\x00"
        subchunks.extend(fourcc.encode("ascii"))
        subchunks.extend(struct.pack("<I", len(encoded)))
        subchunks.extend(encoded)

    list_chunk = b"LIST" + struct.pack("<I", len(subchunks)) + bytes(subchunks)
    if len(list_chunk) % 2 == 1:
        list_chunk += b"\x00"

    combined = bytearray(wav_bytes) + list_chunk
    # Update total RIFF payload size at bytes 4..8 (file length - 8)
    combined[4:8] = struct.pack("<I", len(combined) - 8)
    return bytes(combined)


def read_riff_info_tags(wav_path: str | Path) -> Dict[str, str]:
    """Parse ``LIST/INFO`` RIFF metadata subchunks from a WAV file cleanly."""
    data = Path(wav_path).read_bytes()
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return {}
    pos = 12
    tags: Dict[str, str] = {}
    while pos + 8 <= len(data):
        cid = data[pos : pos + 4].decode("ascii", errors="replace")
        csize = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        body_start = pos + 8
        body_end = body_start + csize
        if cid == "LIST" and data[body_start : body_start + 4] == b"INFO":
            inner = body_start + 4
            while inner + 8 <= body_end:
                key = data[inner : inner + 4].decode("ascii", errors="replace")
                slen = struct.unpack("<I", data[inner + 4 : inner + 8])[0]
                raw_val = data[inner + 8 : inner + 8 + slen]
                tags[key] = raw_val.rstrip(b"\x00").decode("utf-8", errors="replace")
                inner += 8 + slen + (slen % 2)
        pos = body_end + (csize % 2)
    return tags


def save_synthetic_tagged_wav(
    wav: np.ndarray,
    out_path: str | Path,
    sr: int = 24000,
    voice_id: str = "",
    language: str = "hi",
    consent_verified: bool = True,
) -> Dict[str, Any]:
    """Apply optional watermark hook, write PCM16 WAV, and embed synthetic RIFF metadata tags."""
    watermarked, wm_meta = apply_optional_watermark(wav, sr=sr)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(target), watermarked, sr, subtype="PCM_16", format="WAV")

    comment = (
        f"synthetic_tts=true;provider=IndicVoice;language={language};"
        f"voice_id={voice_id};consent_verified={str(consent_verified).lower()}"
    )
    tagged_bytes = _append_riff_info_tags(
        target.read_bytes(),
        {"ISFT": "IndicVoice Synthetic TTS", "ICMT": comment},
    )
    target.write_bytes(tagged_bytes)
    return {
        "synthetic_tts": True,
        "provider": "IndicVoice",
        "language": language,
        "voice_id": voice_id,
        "consent_verified": consent_verified,
        "path": str(target),
        **wm_meta,
    }


class ConsentManager:
    """Manages consent challenges, ASR + speaker verification, owner-only ACL, audit log & rate limits."""

    def __init__(
        self,
        storage_dir: str | Path,
        config: Optional[ConsentConfig] = None,
    ) -> None:
        self.storage_dir = Path(storage_dir).resolve()
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.config = config or ConsentConfig()
        self._challenge_store = ConsentChallengeStore(self.config)
        self._lock = self._challenge_store._lock
        self._challenges = self._challenge_store._challenges
        self._enroll_events: Dict[str, List[float]] = {}
        self._use_events: Dict[str, List[float]] = {}

    def _tenant_dir(self, tenant: str) -> Path:
        safe_t = _sanitize_scope(tenant, "tenant")
        target = (self.storage_dir / safe_t).resolve()
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _audit(
        self,
        tenant: str,
        event: str,
        actor_id: str,
        voice_id: str = "",
        language: str = "",
        status: str = "ok",
        reason: str = "",
    ) -> None:
        log_path = self._tenant_dir(tenant) / "audit_log.jsonl"
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "tenant": tenant,
            "actor_id": actor_id,
            "voice_id": voice_id,
            "language": language,
            "status": status,
            "reason": reason,
        }
        with self._lock:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _check_rate_limit(self, store: Dict[str, List[float]], key: str, limit: int, label: str) -> None:
        now = time.time()
        cutoff = now - 3600.0
        with self._lock:
            recent = [t for t in store.get(key, []) if t >= cutoff]
            if len(recent) >= limit:
                raise RateLimitExceededError(
                    f"Rate limit exceeded for {label} ({limit}/hour)"
                )
            recent.append(now)
            store[key] = recent

    def issue_challenge(self, owner_id: str, tenant: str = "default", language: str = "hi") -> Dict[str, Any]:
        """Generate a random spoken consent phrase + 3-digit OTP unique to this request."""
        rec = self._challenge_store.issue_challenge(owner_id=owner_id, tenant=tenant, language=language)
        self._audit(tenant, "challenge_issued", actor_id=owner_id, language=rec["language"])
        return rec

    def enroll_voice(
        self,
        owner_id: str,
        name: str,
        language: str,
        challenge_id: str,
        consent_audio_path: str | Path,
        asr_fn: ASRCallable,
        speaker_fn: Callable[[np.ndarray, int], np.ndarray],
        ref_audio_path: Optional[str | Path] = None,
        tenant: str = "default",
    ) -> Dict[str, Any]:
        """Verify spoken consent via ASR + same-speaker similarity, then store consent & ref WAVs."""
        _sanitize_scope(owner_id, "owner_id")
        self._check_rate_limit(
            self._enroll_events, f"{tenant}:{owner_id}", self.config.max_enrolls_per_hour, "voice_enroll"
        )

        status, challenge = self._challenge_store.validate_challenge(
            challenge_id=challenge_id,
            owner_id=owner_id,
            tenant=tenant,
            language=language,
        )
        now = time.time()
        if status == "invalid" or challenge is None:
            self._audit(tenant, "voice_enroll_rejected", owner_id, language=language, status="denied", reason="invalid_challenge")
            raise ConsentVerificationError("Invalid or mismatched consent challenge")
        if status == "expired":
            self._audit(tenant, "voice_enroll_rejected", owner_id, language=language, status="denied", reason="expired_challenge")
            raise ConsentVerificationError("Consent challenge expired")

        consent_src = Path(consent_audio_path)
        ref_src = Path(ref_audio_path) if ref_audio_path is not None else consent_src
        if not consent_src.exists() or not ref_src.exists():
            raise FileNotFoundError("Consent and reference audio files must exist")

        # 1. ASR check that spoken recording matches server-issued random phrase
        transcript, _asr_conf = asr_fn(str(consent_src), language)
        if not consent_phrase_matches(transcript, challenge["phrase"], min_overlap=self.config.min_asr_token_overlap):
            self._audit(tenant, "voice_enroll_rejected", owner_id, language=language, status="denied", reason="asr_phrase_mismatch")
            raise ConsentVerificationError(
                f"Consent recording did not match issued phrase (heard: {transcript!r})"
            )

        # 2. Speaker verification check that consent speaker == reference speaker
        c_wav, c_sr = sf.read(str(consent_src), dtype="float32")
        r_wav, r_sr = sf.read(str(ref_src), dtype="float32")
        emb_c = speaker_fn(np.asarray(c_wav, dtype=np.float32), int(c_sr))
        emb_r = speaker_fn(np.asarray(r_wav, dtype=np.float32), int(r_sr))
        spk_cos = cosine_similarity(emb_c, emb_r)
        if spk_cos < self.config.min_speaker_cosine:
            self._audit(tenant, "voice_enroll_rejected", owner_id, language=language, status="denied", reason="speaker_mismatch")
            raise ConsentVerificationError(
                f"Speaker mismatch between consent and reference audio (cosine={spk_cos:.3f} < {self.config.min_speaker_cosine:.2f})"
            )

        voice_id = str(uuid4())
        t_dir = self._tenant_dir(tenant)
        stored_consent = t_dir / f"{voice_id}_consent.wav"
        stored_ref = t_dir / f"{voice_id}_ref.wav"
        meta_path = t_dir / f"{voice_id}.json"

        sf.write(str(stored_consent), np.asarray(c_wav, dtype=np.float32), int(c_sr), subtype="PCM_16")
        sf.write(str(stored_ref), np.asarray(r_wav, dtype=np.float32), int(r_sr), subtype="PCM_16")

        audio_hash = hashlib.sha256(stored_ref.read_bytes()).hexdigest()
        consented_at = datetime.now(timezone.utc).isoformat()
        record = {
            "id": voice_id,
            "owner_id": owner_id,
            "tenant": tenant,
            "name": name.strip() or voice_id,
            "language": language,
            "provider": "indicvoice",
            "consent_phrase": challenge["phrase"],
            "consent_asr_text": transcript,
            "consent_audio_path": stored_consent.name,
            "ref_audio_path": stored_ref.name,
            "audio_hash": audio_hash,
            "speaker_cosine": round(float(spk_cos), 4),
            "consented_at": consented_at,
            "revoked_at": None,
            "created_at": int(now),
        }
        meta_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

        self._challenge_store.consume_challenge(challenge_id)
        self._audit(tenant, "voice_enrolled", owner_id, voice_id=voice_id, language=language)
        return record

    def require_voice_access(
        self,
        voice_id: str,
        actor_id: str,
        tenant: str = "default",
        target_language: str = "hi",
        consume_quota: bool = True,
    ) -> Dict[str, Any]:
        """Enforce stored consent, non-revocation, owner-only ACL, and usage rate limit."""
        t_dir = self._tenant_dir(tenant)
        meta_path = t_dir / f"{voice_id}.json"
        if not meta_path.is_file():
            self._audit(tenant, "voice_use_denied", actor_id, voice_id=voice_id, language=target_language, status="denied", reason="no_consent_record")
            raise ConsentError("Voice cloning/synthesis rejected: no stored consent record found")

        record = json.loads(meta_path.read_text(encoding="utf-8"))
        if record.get("revoked_at"):
            self._audit(tenant, "voice_use_denied", actor_id, voice_id=voice_id, language=target_language, status="denied", reason="revoked")
            raise ConsentError("Voice cloning rejected: consent has been revoked")

        if actor_id != record.get("owner_id"):
            self._audit(tenant, "voice_use_denied", actor_id, voice_id=voice_id, language=target_language, status="denied", reason="not_owner")
            raise ConsentError("Only the account owner can use this consented voice")

        consent_wav = t_dir / str(record.get("consent_audio_path", ""))
        ref_wav = t_dir / str(record.get("ref_audio_path", ""))
        if not consent_wav.is_file() or not ref_wav.is_file():
            self._audit(tenant, "voice_use_denied", actor_id, voice_id=voice_id, language=target_language, status="denied", reason="missing_consent_audio")
            raise ConsentError("Stored consent/reference audio is missing")

        if consume_quota:
            self._check_rate_limit(
                self._use_events, f"{tenant}:{actor_id}", self.config.max_synth_per_hour, "voice_synth"
            )
            self._audit(tenant, "voice_used", actor_id, voice_id=voice_id, language=target_language)

        enriched = dict(record)
        enriched["resolved_ref_audio_path"] = str(ref_wav)
        return enriched

    def revoke_voice(self, voice_id: str, actor_id: str, tenant: str = "default") -> Dict[str, Any]:
        """Owner-only revocation marking ``revoked_at`` and deleting audio files."""
        record = self.require_voice_access(voice_id, actor_id, tenant=tenant, consume_quota=False)
        t_dir = self._tenant_dir(tenant)
        record["revoked_at"] = datetime.now(timezone.utc).isoformat()
        (t_dir / f"{voice_id}_consent.wav").unlink(missing_ok=True)
        (t_dir / f"{voice_id}_ref.wav").unlink(missing_ok=True)
        (t_dir / f"{voice_id}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        self._audit(tenant, "voice_revoked", actor_id, voice_id=voice_id, language=record.get("language", ""))
        return record

