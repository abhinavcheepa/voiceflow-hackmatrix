"""Unicode NFC normalization, script detection, cleaning, and full utterance verbalization."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict

from .config import FrontendConfig
from .numbers import expand_text_entities, native_digits_to_ascii

_ZERO_WIDTH_NOISE_RE = re.compile(r"[\u200b\ufeff\u00ad]")
_WS_RE = re.compile(r"\s+")
_PUNCT_SPACE_RE = re.compile(r"\s+([,।॥?!.;:])")

_CHAR_REPLACEMENTS = str.maketrans(
    {
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "—": "-",
        "–": "-",
        "…": ".",
        "\u00a0": " ",
    }
)


def clean_text(text: str) -> str:
    """Apply Unicode NFC normalization, standardize punctuation, and collapse whitespace."""
    if not text:
        return ""
    nfc = unicodedata.normalize("NFC", text)
    cleaned = _ZERO_WIDTH_NOISE_RE.sub("", nfc).translate(_CHAR_REPLACEMENTS)
    cleaned = "".join(
        ch
        for ch in cleaned
        if ch in {"\n", "\t"} or unicodedata.category(ch) not in {"Cc", "Cs", "Co"}
    )
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    return _PUNCT_SPACE_RE.sub(r"\1", cleaned)


def detect_script(text: str, config: FrontendConfig) -> Dict[str, Any]:
    """Detect script ratios against configured Unicode blocks and ASCII Latin letters."""
    norm = clean_text(text)
    counts: Dict[str, int] = {code: 0 for code in config.languages}
    latin_count = 0
    other_alpha = 0

    for ch in norm:
        cp = ord(ch)
        matched_any = False
        for code, spec in config.languages.items():
            if any(lo <= cp <= hi for lo, hi in spec.unicode_blocks):
                counts[code] += 1
                matched_any = True
        if matched_any:
            continue
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            latin_count += 1
        elif ch.isalpha():
            other_alpha += 1

    # Notice hi and mr share Devanagari; sum unique codepoint matches cleanly via per-script buckets.
    block_hits = max(counts.values()) if counts else 0
    total_alpha = max(1, block_hits + latin_count + other_alpha)
    ratios = {code: round(cnt / total_alpha, 4) for code, cnt in counts.items()}
    latin_ratio = round(latin_count / total_alpha, 4)

    dominant = "unknown"
    if block_hits > 0 and block_hits >= latin_count:
        best_code = max(counts, key=lambda k: counts[k])
        dominant = config.languages[best_code].name
    elif latin_count > 0:
        dominant = "Latin"

    return {
        "dominant": dominant,
        "language_script_ratios": ratios,
        "latin_ratio": latin_ratio,
        "has_mixed_english": latin_count > 0 and block_hits > 0,
    }


def normalize_utterance(text: str, language: str, config: FrontendConfig) -> str:
    """Full Phase 2 text normalization: NFC clean, native digits, entity expansion."""
    if language not in config.languages:
        raise ValueError(f"Unknown language '{language}' in frontend config")
    spec = config.languages[language]
    cleaned = clean_text(text)
    if not cleaned:
        return ""
    if config.use_indic_numerals_normalization:
        cleaned = native_digits_to_ascii(cleaned)
    expanded = expand_text_entities(cleaned, spec)
    return _PUNCT_SPACE_RE.sub(r"\1", _WS_RE.sub(" ", unicodedata.normalize("NFC", expanded))).strip()
