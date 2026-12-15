"""Sentence segmentation and equal-power cross-fading for low-latency streaming TTS."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Sequence

import numpy as np

# Protect common honorific/currency abbreviations & decimals before splitting sentences.
_ABBREV_DOT_RE = re.compile(r"\b(Dr|Mr|Mrs|Ms|Prof|Rs|No|St|Sr|Jr|approx)\.", re.IGNORECASE)
_DECIMAL_DOT_RE = re.compile(r"(\d)\.(\d)")
_SENT_SPLIT_RE = re.compile(r"(?<=[।॥?!.])\s+|\n+")


@dataclass(frozen=True)
class StreamChunk:
    """One synthesized sentence emitted by the streaming generator."""

    index: int
    text: str
    audio: np.ndarray
    sample_rate: int
    synth_time_sec: float

    @property
    def audio_sec(self) -> float:
        return self.audio.size / float(self.sample_rate) if self.sample_rate > 0 else 0.0


def split_sentences(text: str, min_chars: int = 3) -> List[str]:
    """Split Devanagari/Tamil/Telugu/Latin text cleanly at sentence boundaries."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []

    sentinel = "\uE000"
    protected = _DECIMAL_DOT_RE.sub(rf"\1{sentinel}\2", cleaned)
    protected = _ABBREV_DOT_RE.sub(lambda m: m.group(1) + sentinel, protected)

    parts = [p.replace(sentinel, ".").strip() for p in _SENT_SPLIT_RE.split(protected) if p.strip()]
    if not parts:
        return [cleaned]

    merged: List[str] = []
    for part in parts:
        if merged and len(part) < min_chars:
            merged[-1] = f"{merged[-1]} {part}".strip()
        else:
            merged.append(part)
    return merged


def crossfade_chunks(
    chunks: Sequence[np.ndarray],
    crossfade_ms: float = 40.0,
    pause_ms: float = 0.0,
    sr: int = 24000,
) -> np.ndarray:
    """Concatenate 1D float32 audio chunks smoothly with raised-cosine cross-fades."""
    valid = [np.asarray(c, dtype=np.float32).ravel() for c in chunks if c is not None and len(c) > 0]
    if not valid:
        return np.zeros(0, dtype=np.float32)
    if len(valid) == 1:
        return valid[0]

    pause_samples = max(0, int(round(sr * pause_ms / 1000.0)))
    fade_samples = max(0, int(round(sr * crossfade_ms / 1000.0)))

    if pause_samples > 0:
        # With explicit inter-sentence silence, apply quick edge fade-out/in around the pause.
        taper = min(fade_samples, 240)
        pieces: List[np.ndarray] = []
        silence = np.zeros(pause_samples, dtype=np.float32)
        for idx, chunk in enumerate(valid):
            c = chunk.copy()
            if taper > 1 and c.size >= 2 * taper:
                ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(taper, dtype=np.float32) / float(taper)))
                c[:taper] *= ramp
                c[-taper:] *= ramp[::-1]
            pieces.append(c)
            if idx < len(valid) - 1:
                pieces.append(silence)
        return np.concatenate(pieces).astype(np.float32, copy=False)

    out = valid[0].copy()
    for nxt in valid[1:]:
        n_ov = min(fade_samples, out.size // 2, nxt.size // 2)
        if n_ov < 4:
            out = np.concatenate([out, nxt])
            continue
        theta = np.linspace(0.0, 0.5 * np.pi, num=n_ov, dtype=np.float32)
        fade_out = np.cos(theta)
        fade_in = np.sin(theta)
        overlap = out[-n_ov:] * fade_out + nxt[:n_ov] * fade_in
        out = np.concatenate([out[:-n_ov], overlap, nxt[n_ov:]])
    return out.astype(np.float32, copy=False)
