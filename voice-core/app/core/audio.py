import asyncio
import io
import subprocess
from typing import Tuple


def convert_to_wav_16k_mono(audio_bytes: bytes, *, max_seconds: float | None = None) -> bytes:
    """Converts any input audio (ogg, mp3, webm, wav) to 16kHz mono 16-bit PCM WAV using ffmpeg."""
    if not audio_bytes or len(audio_bytes) == 0:
        raise ValueError("Audio input is empty (zero bytes).")

    cmd = [
        "ffmpeg",
        "-y",
        *(["-protocol_whitelist", "pipe"] if max_seconds is not None else []),
        "-i", "pipe:0",
        *(["-t", str(max_seconds)] if max_seconds is not None else []),
        "-ac", "1",
        "-ar", "16000",
        "-f", "wav",
        "pipe:1"
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        try:
            out, err = proc.communicate(input=audio_bytes, timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg conversion failed: {err.decode('utf-8', errors='ignore')[:200]}")
        return out
    except FileNotFoundError:
        # ffmpeg binary not installed on host, return original if valid wav header
        if len(audio_bytes) >= 44 and audio_bytes.startswith(b"RIFF"):
            return audio_bytes
        raise RuntimeError("ffmpeg binary not found and input is not valid WAV.")


def convert_wav_to_ogg_opus(wav_bytes: bytes) -> bytes:
    """Converts WAV to WhatsApp-compatible OGG Opus (mono, 24kHz or 16kHz)."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i", "pipe:0",
        "-c:a", "libopus",
        "-b:a", "32k",
        "-f", "ogg",
        "pipe:1"
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        out, _ = proc.communicate(input=wav_bytes, timeout=15)
        if proc.returncode == 0 and len(out) > 0:
            return out
        return wav_bytes
    except Exception:
        return wav_bytes

