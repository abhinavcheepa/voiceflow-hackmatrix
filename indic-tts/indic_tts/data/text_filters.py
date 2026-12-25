"""Text normalization, Unicode script validation (LangID heuristic), CPS, and open ASR fallback."""

from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple

_WHITESPACE_RE = re.compile(r"\s+")
ASRCallable = Callable[[str, str], Tuple[str, float]]


def normalize_text(text: str) -> str:
    """Apply Unicode NFC normalization and collapse redundant whitespace."""
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", unicodedata.normalize("NFC", text)).strip()


def normalize_for_dedupe(text: str) -> str:
    """Strip punctuation and normalize spacing/case for duplicate-utterance checks."""
    cleaned = normalize_text(text).casefold()
    kept = [ch for ch in cleaned if ch.isalnum() or ch.isspace()]
    return _WHITESPACE_RE.sub(" ", "".join(kept)).strip()


def chars_per_second(text: str, duration_sec: float) -> float:
    """Compute normalized character rate per second."""
    if duration_sec <= 0:
        return 0.0
    return len(normalize_text(text)) / float(duration_sec)


def _in_ranges(codepoint: int, ranges: Iterable[Tuple[int, int]]) -> bool:
    return any(lo <= codepoint <= hi for lo, hi in ranges)


def is_target_script_valid(
    text: str,
    unicode_ranges: List[Tuple[int, int]],
    min_target_ratio: float = 0.65,
    allow_latin_ratio: float = 0.25,
) -> Tuple[bool, str]:
    """Check whether alphabetic characters match the expected script block(s).

    Note: Numbers, whitespace, and punctuation are ignored so Indic utterances with
    amounts ("कुल बिल 1500 रुपये") pass cleanly. Languages sharing a script (e.g.
    Hindi and Marathi both use Devanagari) rely on corpus metadata for separation.
    """
    norm = normalize_text(text)
    if not norm:
        return False, "empty_text"

    target_chars = 0
    latin_chars = 0
    other_alpha_chars = 0

    for ch in norm:
        cp = ord(ch)
        if _in_ranges(cp, unicode_ranges):
            target_chars += 1
        elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            latin_chars += 1
        elif ch.isalpha():
            other_alpha_chars += 1

    total_alpha = target_chars + latin_chars + other_alpha_chars
    if total_alpha == 0:
        return False, "no_alphabetic_chars"

    target_ratio = target_chars / float(total_alpha)
    latin_ratio = latin_chars / float(total_alpha)

    if target_ratio < min_target_ratio:
        return False, f"script_mismatch(target={target_ratio:.2f})"
    if latin_ratio > allow_latin_ratio:
        return False, f"too_much_latin(latin={latin_ratio:.2f})"
    return True, "ok"


class WhisperTranscriber:
    """Lazy faster-whisper wrapper used ONLY to transcribe missing dataset transcripts."""

    def __init__(
        self,
        model_size: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        beam_size: int = 5,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.beam_size = beam_size
        self._model = None

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def __call__(self, audio_path: str | Path, language: str) -> Tuple[str, float]:
        model = self._load()
        segments, _info = model.transcribe(
            str(audio_path),
            language=language,
            beam_size=self.beam_size,
            vad_filter=False,
        )
        texts: List[str] = []
        weighted_conf = 0.0
        total_dur = 0.0
        for seg in segments:
            seg_text = seg.text.strip()
            if not seg_text:
                continue
            dur = max(0.05, float(seg.end) - float(seg.start))
            logprob = getattr(seg, "avg_logprob", -1.0)
            conf = min(1.0, max(0.0, math.exp(float(logprob))))
            texts.append(seg_text)
            weighted_conf += conf * dur
            total_dur += dur

        if not texts or total_dur <= 0:
            return "", 0.0
        return normalize_text(" ".join(texts)), weighted_conf / total_dur


def resolve_transcript(
    raw_text: Optional[str],
    audio_path: str | Path,
    language: str,
    asr_fn: Optional[ASRCallable],
    min_asr_confidence: float,
) -> Tuple[Optional[str], str]:
    """Return clean transcript or (None, drop_reason) using dataset text or open ASR."""
    cleaned = normalize_text(raw_text or "")
    if cleaned:
        return cleaned, "dataset_text"

    if asr_fn is None:
        return None, "missing_transcript"

    transcribed, confidence = asr_fn(str(audio_path), language)
    transcribed_clean = normalize_text(transcribed)
    if not transcribed_clean:
        return None, "asr_empty"
    if float(confidence) < float(min_asr_confidence):
        return None, "low_asr_confidence"
    return transcribed_clean, "asr_fallback"
