"""Tests for WER / CER speech metrics (Phase 2 M5)."""
import metrics


def test_wer_identical_substitution_and_empty():
    assert metrics.wer("Namaste, aap kaise hain?", "namaste aap kaise hain") == 0.0
    assert metrics.wer("kal subah gyarah baje", "kal subah das baje") == 0.25
    assert metrics.wer("hello world", "") == 1.0
    assert metrics.wer("", "") == 0.0


def test_cer_matches_character_distance():
    assert metrics.cer("ritu", "ritu") == 0.0
    assert metrics.cer("abcd", "abce") == 0.25
    assert metrics.cer("", "x") == 1.0

