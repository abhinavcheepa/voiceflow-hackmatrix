"""
Local OpenVoice v2 cloning pipeline with low-latency caching and audio persistence.
Model files live in backend/openvoice/checkpoints_v2/
Cloned voice profiles live in backend/clones/{id}.pt
Persisted generated audios live in backend/recordings/cloned/
"""
from __future__ import annotations

import io
import os
import re
import sys
import time
import shutil
import hashlib
import logging
from typing import Optional, Tuple, Dict
from pathlib import Path

logger = logging.getLogger("cloning")

# Persistent directory for cloned audios
CLONED_AUDIO_DIR = Path(os.getenv("CLONED_AUDIO_DIR") or (Path(__file__).resolve().parent / "recordings" / "cloned"))
CLONED_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

# In-memory target embedding cache: {clone_id: (target_se, timestamp)}
_target_cache: Dict[str, any] = {}
# In-memory audio response cache: {(clone_id, audio_hash): (mp3_bytes, audio_url)}
_audio_cache: Dict[Tuple[str, str], Tuple[bytes, str]] = {}
_MAX_AUDIO_CACHE = 100

last_result: Dict[str, any] = {"ok": None, "error": None, "elapsed_ms": None, "at": None}


def _record_result(ok: bool, error: str | None = None, elapsed_ms: int | None = None) -> None:
    last_result.update({
        "ok": ok,
        "error": error,
        "elapsed_ms": elapsed_ms,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })

_MODEL = None
_DEVICE = None
_EXTRACTOR = None
_CONVERTER = None
_CHECKPOINTS_DIR = Path(__file__).resolve().parent / "openvoice" / "checkpoints_v2"
_CLONES_DIR = Path(__file__).resolve().parent / "clones"
_CLONES_DIR.mkdir(parents=True, exist_ok=True)


def _init_models():
    global _MODEL, _DEVICE, _EXTRACTOR, _CONVERTER
    if _CONVERTER is not None:
        return

    import torch
    # Optimize CPU threads for real-time inference latency
    if not torch.cuda.is_available():
        try:
            torch.set_num_threads(min(4, os.cpu_count() or 4))
        except Exception:
            pass

    _DEVICE = "cuda:0" if torch.cuda.is_available() else "cpu"
    logger.info("Initializing OpenVoice v2 on %s", _DEVICE)

    try:
        from openvoice.api import ToneColorConverter

        ckpt = _CHECKPOINTS_DIR / "converter"
        config_path = ckpt / "config.json"
        model_path = ckpt / "checkpoint.pth"

        if not config_path.exists() or not model_path.exists():
            logger.warning("OpenVoice v2 checkpoints missing in %s", ckpt)
            return

        _CONVERTER = ToneColorConverter(str(config_path), device=_DEVICE)
        _CONVERTER.load_ckpt(str(model_path))
        try:
            from openvoice.se_extractor import get_se
            _EXTRACTOR = get_se
        except Exception:
            _EXTRACTOR = None
        logger.info("OpenVoice v2 ToneColorConverter loaded successfully on %s", _DEVICE)
    except Exception as e:
        logger.error("Failed to initialize OpenVoice v2: %s", e, exc_info=True)


def missing() -> str | None:
    """Returns None if cloning dependencies and model weights are ready, else reason string."""
    try:
        import torch  # noqa: F401
    except ImportError:
        return "torch is not installed"

    ckpt = _CHECKPOINTS_DIR / "converter" / "checkpoint.pth"
    if not ckpt.exists():
        return f"OpenVoice v2 checkpoint not found at {ckpt}"
    return None


def is_available() -> bool:
    return missing() is None


def _configure_pydub_ffmpeg() -> None:
    """Point pydub at bundled imageio-ffmpeg when ffmpeg isn't on PATH."""
    if shutil.which("ffmpeg"):
        return
    try:
        import recording
        from pydub import AudioSegment

        exe = recording.ffmpeg_exe()
        if exe:
            AudioSegment.converter = exe
    except Exception:
        pass


def _normalize_audio_to_wav(data: bytes) -> bytes:
    """Normalize input audio data (WebM, OGG, MP3, WAV) into standard 16kHz mono PCM WAV."""
    try:
        from pydub import AudioSegment
        _configure_pydub_ffmpeg()
        seg = AudioSegment.from_file(io.BytesIO(data))
        seg = seg.set_channels(1).set_frame_rate(16000)
        out = io.BytesIO()
        seg.export(out, format="wav")
        return out.getvalue()
    except Exception as e:
        logger.debug("Audio normalization fallback: %s", e)
        return data


def enroll(clips: list[bytes], owner_prefix: str = "") -> str:
    """Enrol one or more audio clips as a new cloned voice profile."""
    if not clips:
        raise ValueError("No audio clips provided for voice cloning")
    cid = owner_prefix + hashlib.sha256(b"".join(clips)).hexdigest()[:16]
    import tempfile
    tmp_paths: list[str] = []
    try:
        for c in clips:
            wav_bytes = _normalize_audio_to_wav(c)
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp_paths.append(tmp.name)
        enroll_samples(tmp_paths, cid)
    finally:
        for p in tmp_paths:
            try:
                os.remove(p)
            except OSError:
                pass
    return cid


_SAFE_CLONE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _path(clone_id: str) -> Path:
    """Safe resolution of a clone profile path.

    Validates clone_id format, resolves the final path, and ensures it stays
    strictly inside _CLONES_DIR. Raises ValueError on any traversal or invalid character.
    """
    if not isinstance(clone_id, str) or not _SAFE_CLONE_ID.match(clone_id):
        raise ValueError(f"Invalid clone ID: {clone_id!r}")

    base_dir = _CLONES_DIR.resolve()
    target = (base_dir / f"{clone_id}.pt").resolve()
    try:
        target.relative_to(base_dir)
    except ValueError:
        raise ValueError(f"Path traversal detected for clone ID: {clone_id!r}")

    return target


def enroll_sample(sample_path: str, clone_id: str) -> dict:
    """Extract speaker embedding from sample audio and save to disk + cache."""
    return enroll_samples([sample_path], clone_id)


def enroll_samples(sample_paths: list[str], clone_id: str) -> dict:
    """Extract speaker embedding from sample audios directly and save to disk + cache.

    Uses ToneColorConverter.extract_se directly on local audio files, running completely
    offline without Silero-VAD downloads or Whisper CUDA dependencies.
    """
    _init_models()
    if _CONVERTER is None:
        raise RuntimeError("OpenVoice v2 models not available")

    import torch
    out_pt = _path(clone_id)
    se = _CONVERTER.extract_se(sample_paths, se_save_path=str(out_pt))
    if not out_pt.exists():
        torch.save(se, str(out_pt))

    # Update in-memory target cache
    _target_cache[clone_id] = se
    logger.info("Saved clone profile %s -> %s", clone_id, out_pt)
    return {
        "id": clone_id,
        "path": str(out_pt),
        "size_bytes": out_pt.stat().st_size,
    }


def delete_clone(clone_id: str) -> bool:
    _target_cache.pop(clone_id, None)
    out_pt = _path(clone_id)
    if out_pt.exists():
        out_pt.unlink()
        return True
    return False


delete = delete_clone


def _get_target_se(clone_id: str):
    """Retrieve target speaker embedding from fast in-memory cache or disk."""
    if clone_id in _target_cache:
        return _target_cache[clone_id]

    import torch
    pt_path = _path(clone_id)
    if not pt_path.exists():
        raise FileNotFoundError(f"Clone profile not found: {clone_id}")

    se = torch.load(str(pt_path), map_location=_DEVICE, weights_only=True)  # never run code from a file
    _target_cache[clone_id] = se
    return se


def convert(
    base_audio_bytes: bytes,
    clone_id: str,
    tau: float = 0.20,
    text: str = "",
    save_to_db: bool = True
) -> bytes:
    """
    Apply speaker color conversion to base TTS audio and persistently save the result.
    Optimized for low latency:
    - In-memory target embedding caching
    - In-memory audio response caching
    - Lower TAU (0.20) for crisp phonetics & un-muffled pronunciation
    - Saves output MP3 to recordings/cloned/ and records in SQLite DB.
    """
    _init_models()
    if _CONVERTER is None:
        logger.warning("ToneColorConverter unavailable, returning base audio")
        _record_result(False, "ToneColorConverter unavailable")
        return base_audio_bytes

    # Check audio cache for identical base audio + clone_id
    audio_hash = hashlib.md5(base_audio_bytes, usedforsecurity=False).hexdigest()
    cache_key = (clone_id, audio_hash)
    if cache_key in _audio_cache:
        cached_bytes, _ = _audio_cache[cache_key]
        _record_result(True, None, 0)
        return cached_bytes

    t0 = time.time()
    import tempfile
    import torch
    import soundfile as sf
    import numpy as np

    tmp_in = None
    tmp_out = None
    tmp_base_se = None

    try:
        target_se = _get_target_se(clone_id)

        # Temporary file for base audio input
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f_in:
            f_in.write(base_audio_bytes)
            tmp_in = f_in.name

        tmp_out = tmp_in + ".converted.wav"
        tmp_base_se = tmp_in + ".se.pt"

        # Extract base audio speaker embedding directly (offline, no network or whisper-cuda dependency)
        base_se = _CONVERTER.extract_se([tmp_in])

        # Convert tone color (tau=0.20 balances speaker timbre without distorting phonemes)
        _CONVERTER.convert(
            audio_src_path=tmp_in,
            src_se=base_se,
            tgt_se=target_se,
            output_path=tmp_out,
            tau=tau,
        )

        # Load converted audio and normalize peak levels to prevent clipping
        data, samplerate = sf.read(tmp_out)
        max_val = np.max(np.abs(data))
        if max_val > 0.01:
            data = data / max_val * 0.95

        # Encode to MP3 via soundfile or pydub
        out_buf = io.BytesIO()
        sf.write(out_buf, data, samplerate, format="WAV")
        wav_bytes = out_buf.getvalue()

        # Convert WAV bytes to MP3
        final_mp3_bytes = _wav_to_mp3(wav_bytes)

        elapsed_ms = int((time.time() - t0) * 1000)
        logger.info("Voice conversion done: clone=%s, size=%d, elapsed=%dms", clone_id, len(final_mp3_bytes), elapsed_ms)

        # Save cloned audio to persistent storage & DB
        filename = f"clone_{clone_id}_{int(time.time())}_{audio_hash[:8]}.mp3"
        dest_path = CLONED_AUDIO_DIR / filename
        with open(dest_path, "wb") as f_save:
            f_save.write(final_mp3_bytes)

        if save_to_db:
            try:
                import db
                db.save_cloned_audio(
                    clone_id=clone_id,
                    text=text[:300] if text else "",
                    filename=filename,
                    filepath=str(dest_path),
                    size_bytes=len(final_mp3_bytes)
                )
            except Exception as dbe:
                logger.error("Failed to log cloned audio in DB: %s", dbe)

        # Cache result
        if len(_audio_cache) >= _MAX_AUDIO_CACHE:
            _audio_cache.pop(next(iter(_audio_cache)))
        _audio_cache[cache_key] = (final_mp3_bytes, f"/api/voice/cloned-audios/play/{filename}")
        _record_result(True, None, elapsed_ms)

        return final_mp3_bytes

    except Exception as e:
        logger.error("Voice conversion error: %s", e, exc_info=True)
        _record_result(False, f"{type(e).__name__}: {e}"[:200])
        return base_audio_bytes
    finally:
        for p in [tmp_in, tmp_out, tmp_base_se]:
            if p and os.path.exists(p):
                try:
                    os.unlink(p)
                except Exception:
                    pass


def _wav_to_mp3(wav_bytes: bytes, strict: bool = False) -> bytes:
    """Convert WAV bytes to MP3 bytes using pydub, raising on failure when strict=True."""
    try:
        from pydub import AudioSegment
        _configure_pydub_ffmpeg()
        seg = AudioSegment.from_wav(io.BytesIO(wav_bytes))
        mp3_io = io.BytesIO()
        seg.export(mp3_io, format="mp3", bitrate="128k")
        out = mp3_io.getvalue()
        if not out:
            raise RuntimeError("Empty MP3 output from pydub")
        return out
    except Exception as e:
        logger.debug("pydub mp3 export fallback: %s", e)
        if strict:
            raise RuntimeError(f"WAV to MP3 conversion failed: {e}") from e
        return wav_bytes


def warm():
    """Pre-warm models on server startup."""
    try:
        _init_models()
    except Exception as e:
        logger.debug("Warmup error: %s", e)
