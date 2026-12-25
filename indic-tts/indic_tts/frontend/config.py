"""Configuration loader for IndicVoice Phase 2 text frontend."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

import yaml


@dataclass(frozen=True)
class LanguageFrontendSpec:
    """Language-specific normalization and vocabulary configuration loaded from YAML."""

    code: str
    name: str
    lang_token: str
    espeak_voice: str
    unicode_blocks: List[Tuple[int, int]]
    native_digits_zero_cp: int
    currency: Dict[str, str]
    percent_word: str
    decimal_word: str
    units: Dict[str, str]


@dataclass
class FrontendConfig:
    """Root config for text normalization, expansion, grapheme vocab, and optional phonemizer."""

    default_mode: str = "grapheme"
    use_indic_numerals_normalization: bool = True
    special_tokens: List[str] = field(default_factory=list)
    shared_punctuation: List[str] = field(default_factory=list)
    include_ascii_letters: bool = True
    include_ascii_digits: bool = False
    languages: Dict[str, LanguageFrontendSpec] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: str | Path) -> "FrontendConfig":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        languages: Dict[str, LanguageFrontendSpec] = {}
        for code, spec in raw.get("languages", {}).items():
            languages[str(code)] = LanguageFrontendSpec(
                code=str(code),
                name=str(spec["name"]),
                lang_token=str(spec.get("lang_token", f"<lang:{code}>")),
                espeak_voice=str(spec.get("espeak_voice", code)),
                unicode_blocks=[(int(r[0]), int(r[1])) for r in spec.get("unicode_blocks", [])],
                native_digits_zero_cp=int(spec.get("native_digits_zero_cp", 0)),
                currency={str(k): str(v) for k, v in spec.get("currency", {}).items()},
                percent_word=str(spec.get("percent_word", "%")),
                decimal_word=str(spec.get("decimal_word", ".")),
                units={str(k): str(v) for k, v in spec.get("units", {}).items()},
            )

        return cls(
            default_mode=str(raw.get("default_mode", "grapheme")),
            use_indic_numerals_normalization=bool(raw.get("use_indic_numerals_normalization", True)),
            special_tokens=[str(t) for t in raw.get("special_tokens", [])],
            shared_punctuation=[str(p) for p in raw.get("shared_punctuation", [])],
            include_ascii_letters=bool(raw.get("include_ascii_letters", True)),
            include_ascii_digits=bool(raw.get("include_ascii_digits", False)),
            languages=languages,
        )
