"""Offline unit & golden tests for Phase 2 multilingual text frontend (hi, mr, ta, te)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import unicodedata
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT))

from indic_tts.frontend import (  # noqa: E402
    FrontendConfig,
    GraphemeTokenizer,
    LanguageFrontendSpec,
    detect_script,
    normalize_utterance,
    phonemize_espeak,
)

FRONTEND_CFG_PATH = INDIC_ROOT / "configs" / "frontend.yaml"
GOLDEN_PATH = INDIC_ROOT / "tests" / "golden_frontend.json"


def _load_golden():
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def test_golden_dataset_has_at_least_30_sentences_per_language() -> None:
    golden = _load_golden()
    for lang in ("hi", "mr", "ta", "te"):
        assert lang in golden
        assert len(golden[lang]) >= 30, f"{lang} needs >= 30 golden sentences"


@pytest.mark.parametrize(
    "lang,case",
    [
        (lang, case)
        for lang, cases in json.loads(GOLDEN_PATH.read_text(encoding="utf-8")).items()
        for case in cases
    ],
)
def test_golden_normalization_and_roundtrip_tokenization(lang: str, case: dict) -> None:
    cfg = FrontendConfig.from_yaml(FRONTEND_CFG_PATH)
    tok = GraphemeTokenizer.from_config(cfg)

    actual = normalize_utterance(case["input"], language=lang, config=cfg)
    assert unicodedata.is_normalized("NFC", actual)
    # Zero ASCII/Indic digits should survive normalization after expansion.
    assert not any(ch.isdigit() for ch in actual), f"Unexpanded digit left in {case['id']}: {actual}"

    if not case.get("skip_strict_exact", False):
        assert actual == case["expected"], f"{case['id']} mismatch:\n got: {actual}\n exp: {case['expected']}"

    # Verify grapheme tokenizer encodes without <unk> and decodes cleanly back to normalized string.
    ids = tok.encode(case["input"], language=lang)
    assert ids[0] == tok.bos_id
    assert ids[1] == tok.token_to_id[f"<lang:{lang}>"]
    assert ids[-1] == tok.eos_id
    # Special tokens check + zero-OOV check
    assert tok.unk_id not in ids, f"<unk> encountered in {case['id']} ({actual})"
    assert tok.decode(ids) == actual

    script_info = detect_script(actual, cfg)
    assert script_info["has_mixed_english"] is bool(case["mixed_en"])


def test_vocab_built_solely_from_config_blocks_without_data_dir(tmp_path: Path) -> None:
    cfg = FrontendConfig.from_yaml(FRONTEND_CFG_PATH)
    tok = GraphemeTokenizer.from_config(cfg)

    assert tok.vocab_size > 350
    for lang in ("hi", "mr", "ta", "te"):
        assert f"<lang:{lang}>" in tok.token_to_id

    saved = tok.save(tmp_path / "vocab.json")
    reloaded = GraphemeTokenizer.load(saved, config=cfg)
    assert reloaded.tokens == tok.tokens
    assert reloaded.encode("नमस्ते 10!", "hi") == tok.encode("नमस्ते 10!", "hi")


def test_adding_new_language_via_config_only_works() -> None:
    cfg = copy.deepcopy(FrontendConfig.from_yaml(FRONTEND_CFG_PATH))
    cfg.languages["bn"] = LanguageFrontendSpec(
        code="bn",
        name="Bengali",
        lang_token="<lang:bn>",
        espeak_voice="bn",
        unicode_blocks=[(0x0980, 0x09FF)],
        native_digits_zero_cp=0x09E6,
        currency={"INR": "টাকা", "USD": "ডলার"},
        percent_word="শতাংশ",
        decimal_word="দশমিক",
        units={},
    )
    tok = GraphemeTokenizer.from_config(cfg)
    assert "<lang:bn>" in tok.token_to_id

    sample = "নমস্কার, কেমন আছেন?"
    ids = tok.encode(sample, language="bn")
    assert tok.unk_id not in ids
    assert tok.decode(ids) == sample


def test_optional_espeak_subprocess_path_and_missing_binary() -> None:
    cfg = FrontendConfig.from_yaml(FRONTEND_CFG_PATH)

    with patch("indic_tts.frontend.phonemizer.shutil.which", return_value=None):
        with pytest.raises(FileNotFoundError):
            phonemize_espeak("नमस्ते", "hi", cfg)

    fake_proc = MagicMock(spec=subprocess.CompletedProcess)
    fake_proc.stdout = "n ə m ə s t eː  d̪ ə s\n"

    with patch("indic_tts.frontend.phonemizer.shutil.which", return_value="/usr/bin/espeak-ng"):
        with patch("indic_tts.frontend.phonemizer.subprocess.run", return_value=fake_proc) as mock_run:
            ipa = phonemize_espeak("नमस्ते 10", "hi", cfg)

    assert ipa == "n ə m ə s t eː d̪ ə s"
    args, kwargs = mock_run.call_args
    assert args[0] == ["espeak-ng", "-q", "-vhi", "--ipa=3", "नमस्ते दस"]
    assert kwargs.get("shell", False) is False
