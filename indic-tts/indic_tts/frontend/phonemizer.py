"""Optional subprocess-only phoneme path via eSpeak NG (GPL-3.0 binary, never imported)."""

from __future__ import annotations

import shutil
import subprocess

from .config import FrontendConfig
from .normalize import normalize_utterance


def is_espeak_available(executable: str = "espeak-ng") -> bool:
    """Return True if espeak-ng CLI exists on PATH."""
    return shutil.which(executable) is not None


def phonemize_espeak(
    text: str,
    language: str,
    config: FrontendConfig,
    executable: str = "espeak-ng",
    timeout_sec: float = 5.0,
) -> str:
    """Run eSpeak NG as an isolated subprocess to produce IPA phonemes."""
    if language not in config.languages:
        raise ValueError(f"Unknown language '{language}' in frontend config")
    if not is_espeak_available(executable):
        raise FileNotFoundError(
            f"'{executable}' binary not found on PATH; use default grapheme mode or install espeak-ng"
        )

    normalized = normalize_utterance(text, language=language, config=config)
    if not normalized:
        return ""

    voice = config.languages[language].espeak_voice
    proc = subprocess.run(
        [executable, "-q", f"-v{voice}", "--ipa=3", normalized],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout_sec,
        check=True,
    )
    return " ".join(proc.stdout.strip().split())
