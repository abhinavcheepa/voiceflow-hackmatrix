"""Audio I/O, resampling, VAD silence trimming, segmentation, and quality metrics."""

from __future__ import annotations

import hashlib
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


@dataclass(frozen=True)
class AudioStats:
    """Computed acoustic metrics for a normalized 24 kHz mono waveform."""

    duration_sec: float
    peak_abs: float
    clip_ratio: float
    estimated_snr_db: float
    sha256_pcm16: str


def _resolve_ffmpeg() -> str | None:
    """Return path to ffmpeg binary from PATH or imageio-ffmpeg if available."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def resample_audio(samples: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Resample 1D float32 audio array cleanly using polyphase filtering."""
    if orig_sr <= 0 or target_sr <= 0:
        raise ValueError(f"Sample rates must be positive, got {orig_sr} -> {target_sr}")
    if samples.size == 0 or orig_sr == target_sr:
        return samples.astype(np.float32, copy=False)
    divisor = math.gcd(orig_sr, target_sr)
    up = target_sr // divisor
    down = orig_sr // divisor
    resampled = resample_poly(samples.astype(np.float32, copy=False), up, down)
    return resampled.astype(np.float32, copy=False)


def load_audio_mono_24k(path: str | Path, target_sr: int = 24000) -> np.ndarray:
    """Load WAV/FLAC/OGG/MP3 audio, downmix to mono, and resample to target_sr."""
    audio_path = Path(path)
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    try:
        data, orig_sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        mono = np.mean(data, axis=1, dtype=np.float32)
        return resample_audio(mono, orig_sr, target_sr)
    except Exception as sf_exc:
        ffmpeg_bin = _resolve_ffmpeg()
        if not ffmpeg_bin:
            raise RuntimeError(
                f"Cannot decode {audio_path} with soundfile and no ffmpeg binary found"
            ) from sf_exc
        cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-ac",
            "1",
            "-ar",
            str(target_sr),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "pipe:1",
        ]
        proc = subprocess.run(cmd, capture_output=True, check=True)
        pcm = np.frombuffer(proc.stdout, dtype=np.int16)
        return (pcm.astype(np.float32) / 32768.0) if pcm.size else np.zeros(0, dtype=np.float32)


def _frame_rms_db(
    samples: np.ndarray, sr: int, frame_ms: int, hop_ms: int
) -> Tuple[np.ndarray, int, int]:
    """Compute per-frame RMS (linear and dBFS) using sliding windows."""
    frame_len = max(1, int(sr * frame_ms / 1000))
    hop_len = max(1, int(sr * hop_ms / 1000))
    if samples.size < frame_len:
        rms = float(np.sqrt(np.mean(np.square(samples), dtype=np.float64))) if samples.size else 0.0
        rms_arr = np.array([rms], dtype=np.float32)
        db_arr = 20.0 * np.log10(np.maximum(rms_arr, 1e-9))
        return db_arr, frame_len, hop_len

    num_frames = 1 + (samples.size - frame_len) // hop_len
    idx = np.arange(frame_len)[None, :] + (np.arange(num_frames) * hop_len)[:, None]
    frames = samples[idx]
    rms = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1)).astype(np.float32)
    db = 20.0 * np.log10(np.maximum(rms, 1e-9))
    return db, frame_len, hop_len


def trim_silence_vad(
    samples: np.ndarray,
    sr: int = 24000,
    frame_ms: int = 30,
    hop_ms: int = 10,
    energy_threshold_db: float = -38.0,
    abs_noise_floor_dbfs: float = -50.0,
    pad_ms: int = 120,
) -> np.ndarray:
    """Trim leading and trailing silence using a pure-NumPy energy VAD with edge padding."""
    if samples.size == 0:
        return samples.astype(np.float32, copy=False)

    frame_db, frame_len, hop_len = _frame_rms_db(samples, sr, frame_ms, hop_ms)
    peak_db = float(np.percentile(frame_db, 95))
    if peak_db < abs_noise_floor_dbfs:
        return np.zeros(0, dtype=np.float32)

    thresh_db = max(abs_noise_floor_dbfs, peak_db + energy_threshold_db)
    active = np.flatnonzero(frame_db >= thresh_db)
    if active.size == 0:
        return np.zeros(0, dtype=np.float32)

    pad_samples = max(0, int(sr * pad_ms / 1000))
    start_sample = max(0, int(active[0]) * hop_len - pad_samples)
    end_sample = min(samples.size, int(active[-1]) * hop_len + frame_len + pad_samples)
    return samples[start_sample:end_sample].astype(np.float32, copy=False)


def split_long_segment(
    samples: np.ndarray,
    sr: int = 24000,
    min_sec: float = 3.0,
    max_sec: float = 20.0,
    frame_ms: int = 30,
    hop_ms: int = 10,
    min_silence_split_ms: int = 250,
    energy_threshold_db: float = -38.0,
    abs_noise_floor_dbfs: float = -50.0,
) -> List[Tuple[np.ndarray, float, float]]:
    """Split trimmed speech into segments in [min_sec, max_sec], cutting at quiet pauses."""
    total_dur = samples.size / float(sr)
    if total_dur < min_sec or samples.size == 0:
        return []
    if total_dur <= max_sec:
        return [(samples, 0.0, total_dur)]

    frame_db, _, hop_len = _frame_rms_db(samples, sr, frame_ms, hop_ms)
    peak_db = float(np.percentile(frame_db, 95))
    silence_thresh_db = max(abs_noise_floor_dbfs, peak_db + energy_threshold_db)
    win_frames = max(1, int(min_silence_split_ms / max(1, hop_ms)))

    # Rolling mean dBFS helps pick natural multi-frame pauses over instantaneous zero crossings.
    kernel = np.ones(win_frames, dtype=np.float32) / float(win_frames)
    smooth_db = np.convolve(frame_db, kernel, mode="same") if frame_db.size >= win_frames else frame_db

    min_samples = int(round(min_sec * sr))
    max_samples = int(round(max_sec * sr))
    segments: List[Tuple[np.ndarray, float, float]] = []

    cursor = 0
    while cursor < samples.size:
        remaining = samples.size - cursor
        if remaining < min_samples:
            break
        if remaining <= max_samples:
            chunk = samples[cursor:]
            segments.append((chunk, cursor / float(sr), samples.size / float(sr)))
            break

        # Search window: prefer cuts in the back half of [min_sec, max_sec] where pauses fall.
        lo_sample = cursor + min_samples
        hi_sample = min(samples.size - min_samples, cursor + max_samples)
        if hi_sample <= lo_sample:
            split_sample = min(samples.size, cursor + max_samples)
        else:
            lo_frame = min(smooth_db.size - 1, lo_sample // hop_len)
            hi_frame = min(smooth_db.size - 1, max(lo_frame + 1, hi_sample // hop_len))
            window = smooth_db[lo_frame : hi_frame + 1]
            quiet_rel = np.flatnonzero(window < silence_thresh_db)
            if quiet_rel.size > 0:
                best_rel = int(quiet_rel[-1])
            else:
                best_rel = int(np.argmin(window))
            split_sample = min(cursor + max_samples, max(lo_sample, (lo_frame + best_rel) * hop_len))

        chunk = samples[cursor:split_sample]
        if chunk.size >= min_samples:
            segments.append((chunk, cursor / float(sr), split_sample / float(sr)))
        cursor = split_sample

    return segments


def compute_audio_metrics(samples: np.ndarray, sr: int = 24000) -> AudioStats:
    """Measure duration, clipping ratio, estimated SNR (dB), and quantized PCM16 hash."""
    if samples.size == 0:
        empty_hash = hashlib.sha256(b"").hexdigest()
        return AudioStats(0.0, 0.0, 1.0, 0.0, empty_hash)

    duration_sec = samples.size / float(sr)
    abs_samples = np.abs(samples)
    peak_abs = float(np.max(abs_samples))
    clip_ratio = float(np.mean(abs_samples >= 0.999))

    frame_len = max(1, int(sr * 0.02))
    hop_len = max(1, int(sr * 0.01))
    if samples.size >= frame_len:
        num_frames = 1 + (samples.size - frame_len) // hop_len
        idx = np.arange(frame_len)[None, :] + (np.arange(num_frames) * hop_len)[:, None]
        rms_vals = np.sqrt(np.mean(np.square(samples[idx], dtype=np.float64), axis=1))
    else:
        rms_vals = np.array([float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))])

    speech_rms = float(np.percentile(rms_vals, 90))
    noise_rms = max(float(np.percentile(rms_vals, 5)), 1e-5)
    estimated_snr_db = float(20.0 * math.log10(max(speech_rms, 1e-9) / noise_rms))

    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = np.round(clipped * 32767.0).astype("<i2")
    sha256_pcm16 = hashlib.sha256(pcm16.tobytes()).hexdigest()

    return AudioStats(
        duration_sec=duration_sec,
        peak_abs=peak_abs,
        clip_ratio=clip_ratio,
        estimated_snr_db=estimated_snr_db,
        sha256_pcm16=sha256_pcm16,
    )


def save_pcm16_wav(
    samples: np.ndarray,
    out_path: str | Path,
    sr: int = 24000,
    peak_normalize_dbfs: float = -1.0,
) -> Path:
    """Save mono float32 waveform as 16-bit signed PCM WAV, clamping gentle overshoot."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    audio = samples.astype(np.float32, copy=True)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    ceiling = 10.0 ** (peak_normalize_dbfs / 20.0)
    if peak > 1.0:
        # Only scale down if resampling introduced >0 dBFS overshoot; never boost quiet noise.
        audio *= ceiling / peak
    audio = np.clip(audio, -1.0, 1.0)
    sf.write(str(target), audio, sr, subtype="PCM_16", format="WAV")
    return target
