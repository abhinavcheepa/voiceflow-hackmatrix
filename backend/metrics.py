"""Text & speech benchmark metrics: Word Error Rate (WER) and Character Error Rate (CER)."""
from __future__ import annotations

import re


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace."""
    cleaned = re.sub(r"[^\w\s\u0900-\u097F]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _levenshtein(seq_a: list[str] | str, seq_b: list[str] | str) -> int:
    n, m = len(seq_a), len(seq_b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        curr = [i] + [0] * m
        ai = seq_a[i - 1]
        for j in range(1, m + 1):
            cost = 0 if ai == seq_b[j - 1] else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[m]


def wer(reference: str, hypothesis: str) -> float:
    """Word Error Rate in [0.0, ...] (0.0 = exact word match)."""
    ref_words = normalize_text(reference).split()
    hyp_words = normalize_text(hypothesis).split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    return round(_levenshtein(ref_words, hyp_words) / len(ref_words), 4)


def cer(reference: str, hypothesis: str) -> float:
    """Character Error Rate in [0.0, ...] (0.0 = exact character match)."""
    ref_chars = normalize_text(reference)
    hyp_chars = normalize_text(hypothesis)
    if not ref_chars:
        return 0.0 if not hyp_chars else 1.0
    return round(_levenshtein(ref_chars, hyp_chars) / len(ref_chars), 4)

