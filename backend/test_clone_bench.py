"""Offline unit tests for Stage C1 + C1b voice-clone benchmark (no models, no network)."""
from __future__ import annotations

import csv
import io
import math
import re
import struct
import sys
import wave
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import clone_bench  # noqa: E402


def _make_wav_bytes(seconds: float = 2.0, sr: int = 16000, freq: float = 220.0) -> bytes:
    n = int(round(seconds * sr))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = [int(8000 * math.sin(2.0 * math.pi * freq * i / sr)) for i in range(n)]
        w.writeframes(struct.pack(f"<{n}h", *frames))
    return buf.getvalue()


def test_cosine_similarity_and_relative_similarity_maths():
    assert clone_bench.cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)
    assert clone_bench.cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert clone_bench.cosine_similarity([2.0, -4.0], [-2.0, 4.0]) == pytest.approx(-1.0)
    assert clone_bench.cosine_similarity([0.0, 0.0], [1.0, 2.0]) == 0.0
    with pytest.raises(ValueError):
        clone_bench.cosine_similarity([1.0, 2.0], [1.0])

    # Relative similarity scaling & clipping to [0, 1]
    assert clone_bench.compute_relative_similarity(0.60, upper=0.80, lower=0.20) == pytest.approx(2.0 / 3.0)
    assert clone_bench.compute_relative_similarity(0.95, upper=0.80, lower=0.20) == pytest.approx(1.0)
    assert clone_bench.compute_relative_similarity(0.05, upper=0.80, lower=0.20) == pytest.approx(0.0)
    assert clone_bench.compute_relative_similarity(0.50, upper=0.40, lower=0.40) is None
    assert clone_bench.compute_relative_similarity(0.50, upper=0.30, lower=0.50) is None
    assert clone_bench.compute_relative_similarity(0.50, upper=None, lower=0.20) is None


def test_wer_devanagari_hinglish_and_numerals_normalization():
    by_id = {row[0]: row for row in clone_bench.BENCHMARK_SENTENCES}
    assert len(by_id["hinglish"]) == 4
    hinglish_id, hinglish_lang, hinglish_speak, hinglish_ref = by_id["hinglish"]
    assert hinglish_speak == "Haan bhai, kal shaam ko milte hain clinic par."
    assert hinglish_ref == "हाँ भाई, कल शाम को मिलते हैं क्लिनिक पर।"
    assert clone_bench.compute_wer(hinglish_ref, "हाँ भाई कल शाम को मिलते हैं क्लिनिक पर") == 0.0
    w_hing, note_hing = clone_bench.score_stt_wer(hinglish_ref, "हाँ भाई कल शाम को मिलते हैं क्लिनिक पर", hinglish_id)
    assert w_hing == 0.0 and note_hing == "indicative"

    # Numerals 1500 / 15 00 / १५०० map to 'पंद्रह सौ' against wer_reference 'कुल बिल पंद्रह सौ रुपये हुआ है'
    num_id, _, num_speak, num_ref = by_id["hi_numbers"]
    assert num_speak == "कुल बिल 1500 रुपये हुआ है"
    assert num_ref == "कुल बिल पंद्रह सौ रुपये हुआ है"
    assert clone_bench.compute_wer(num_ref, "कुल बिल 1500 रुपये हुआ है।") == 0.0
    assert clone_bench.compute_wer(num_ref, "कुल बिल 15 00 रुपये हुआ है") == 0.0
    assert clone_bench.compute_wer(num_ref, "कुल बिल १५०० रुपये हुआ है") == 0.0
    w_num, note_num = clone_bench.score_stt_wer(num_ref, "कुल बिल 1500 रुपये हुआ है", num_id)
    assert w_num == 0.0 and note_num == "indicative"

    assert clone_bench.compute_wer("one two three four", "one two five four") == pytest.approx(0.25)


def test_stt_repetition_loop_detector():
    # 1-gram repeated 3x in a row
    assert clone_bench.has_stt_repetition_loop("नमस्ते अवाजा अवाजा अवाजा") is True
    # 2-gram repeated 3x in a row
    assert clone_bench.has_stt_repetition_loop("kal shaam kal shaam kal shaam") is True
    # 3-gram repeated 3x in a row
    assert clone_bench.has_stt_repetition_loop("aapka din shubh aapka din shubh aapka din shubh") is True
    # Non-looping normal sentence or only 2 repeats -> False
    assert clone_bench.has_stt_repetition_loop("haan bhai haan bhai milte hain") is False
    assert clone_bench.has_stt_repetition_loop("Hello welcome to VoiceFlow clinic") is False

    w, note = clone_bench.score_stt_wer("नमस्ते", "अवाजा अवाजा अवाजा", "hi")
    assert w == "unreliable" and note == "unreliable"


def test_trim_wav_trims_and_clamps(tmp_path):
    src = tmp_path / "src_10s.wav"
    src.write_bytes(_make_wav_bytes(seconds=10.0, sr=16000))

    out3 = tmp_path / "out_3s.wav"
    dur3 = clone_bench.trim_wav(src, out3, 3.0)
    assert dur3 == pytest.approx(3.0, abs=0.05)
    with wave.open(str(out3), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000)
        assert w.getnframes() == 48000

    out15 = tmp_path / "out_15s.wav"
    dur15 = clone_bench.trim_wav(src, out15, 15.0)
    assert dur15 == pytest.approx(10.0, abs=0.05)


def test_quick_arg_expansion_sentences_and_registry(tmp_path):
    parser = clone_bench.build_parser()
    args = parser.parse_args(["--ref-wav", "a.wav", "--ref-text", "hello", "--quick"])
    engines, steps, ref_secs, sentences = clone_bench.resolve_run_options(args)
    assert [e.name for e in engines] == ["omnivoice", "openvoice"]
    assert steps == [16]
    assert ref_secs == [6]
    assert [s[0] for s in sentences] == ["hi", "hinglish"]

    # Explicit --sentences subset
    args_sub = parser.parse_args(["--ref-wav", "a.wav", "--ref-text", "hello", "--sentences", "en,hi_numbers"])
    _, _, _, sub_sentences = clone_bench.resolve_run_options(args_sub)
    assert [s[0] for s in sub_sentences] == ["en", "hi_numbers"]

    assert clone_bench.find_step_plateau([(12, 0.72), (16, 0.81), (24, 0.815), (32, 0.818)]) == 16
    with pytest.raises(ValueError, match="Unknown engine"):
        clone_bench.get_engine_adapter("nonexistent_engine")
    with pytest.raises(ValueError, match="Unknown sentence id"):
        clone_bench.parse_sentences("hi,unknown_id")


def test_run_benchmark_calibrated_html_unreliable_wer_and_privacy(tmp_path, capsys):
    ref_wav = tmp_path / "owner_ref.wav"
    ref_wav2 = tmp_path / "owner_ref2.wav"
    ref_wav.write_bytes(_make_wav_bytes(seconds=8.0, sr=16000))
    ref_wav2.write_bytes(_make_wav_bytes(seconds=5.0, sr=16000, freq=260.0))
    secret_ref_text = "PRIVATE_OWNER_SPOKEN_TEXT_NEVER_LOGGED"

    def fake_omni(ref_path, ref_text, sentence_text, lang, steps, state):
        assert ref_text == secret_ref_text
        return _make_wav_bytes(seconds=0.4, sr=24000, freq=200.0 + float(steps or 0))

    def fake_openvoice(ref_path, ref_text, sentence_text, lang, steps, state):
        assert steps is None
        return _make_wav_bytes(seconds=0.4, sr=24000, freq=180.0)

    adapters = [
        clone_bench.EngineAdapter("omnivoice", True, fake_omni),
        clone_bench.EngineAdapter("openvoice", False, fake_openvoice),
    ]

    # Mock speaker embeddings: ref=[1,0,0], ref2=[0.8,0.6,0]->upper=0.80, neg=[0.2,0.98,0]->lower=0.20
    def fake_embed(wav_path: Path) -> list[float]:
        name = wav_path.name
        if name.startswith("ref_"):
            return [1.0, 0.0, 0.0]
        if name.startswith("ref2_"):
            return [0.80, 0.60, 0.0]
        if name.startswith("neg_"):
            return [0.20, 0.98, 0.0]
        if "omnivoice_s16_" in name:
            return [0.74, 0.672, 0.0]  # cos~0.74 -> rel=(0.74-0.20)/0.60=0.90
        if "omnivoice_s12_" in name:
            return [0.56, 0.828, 0.0]  # cos~0.56 -> rel=0.60
        return [0.44, 0.898, 0.0]  # openvoice cos~0.44 -> rel=0.40

    def fake_stt(wav_bytes: bytes, lang: str) -> str:
        if lang == "hinglish":
            # STT loop hallucination on hinglish
            return "अवाजा अवाजा अवाजा अवाजा"
        if lang == "en":
            return "Hello welcome to VoiceFlow clinic your appointment is confirmed"
        return "कुल बिल 1500 रुपये हुआ है"

    def fake_neg_synth(text: str, lang: str) -> bytes:
        return _make_wav_bytes(seconds=0.4, sr=24000, freq=120.0)

    out_dir = tmp_path / "bench_out"
    run_dir, rows, summary = clone_bench.run_benchmark(
        ref_wav=ref_wav,
        ref_wav2=ref_wav2,
        ref_text=secret_ref_text,
        engines=adapters,
        steps_list=[12, 16],
        ref_seconds_list=[6],
        out_dir=out_dir,
        embed_fn=fake_embed,
        embed_backend_name="mock-ecapa",
        stt_fn=fake_stt,
        stt_backend_name="mock-whisper-small",
        neg_synth_fn=fake_neg_synth,
        timestamp="20261208_010000",
        grace_seconds=0.0,
    )

    assert len(rows) == 12
    # Sorted descending by relative_similarity
    rels = [r["relative_similarity"] for r in rows]
    assert rels == sorted(rels, reverse=True)
    assert all(0.0 <= rel <= 1.0 for rel in rels)

    # Hinglish rows must be marked unreliable and excluded from summary median WER
    hing_rows = [r for r in rows if r["sentence_id"] == "hinglish"]
    assert all(r["wer"] == "unreliable" for r in hing_rows)

    md_text = (run_dir / "results.md").read_text(encoding="utf-8")
    assert "indicative" in md_text
    assert "unreliable" in md_text

    # index.html checks: one <audio controls per row, sorted order, offline only (no http:// or https://)
    html_text = (run_dir / "index.html").read_text(encoding="utf-8")
    assert "http://" not in html_text and "https://" not in html_text
    srcs = re.findall(r'<audio controls[^>]*src="([^"]+)"', html_text)
    assert len(srcs) == len(rows)
    assert srcs == [r["wav_file"] for r in rows]

    with (run_dir / "results.csv").open(encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    assert "relative_similarity" in csv_rows[0]
    assert csv_rows[0]["wav_file"] == rows[0]["wav_file"]

    stdout = capsys.readouterr().out
    assert "proxy metric" in stdout.lower()
    assert "Estimated time" in stdout
    assert secret_ref_text not in stdout
    assert secret_ref_text not in html_text
    assert secret_ref_text not in md_text


def test_upper_le_lower_warning_and_blank_relative_similarity(tmp_path, capsys):
    ref_wav = tmp_path / "r1.wav"
    ref_wav2 = tmp_path / "r2.wav"
    neg_wav = tmp_path / "neg.wav"
    for p in (ref_wav, ref_wav2, neg_wav):
        p.write_bytes(_make_wav_bytes(seconds=2.0, sr=16000))

    def fake_embed(wav_path: Path) -> list[float]:
        name = wav_path.name
        if name.startswith("ref_"):
            return [1.0, 0.0]
        if name.startswith("ref2_"):
            return [0.3, 0.95]  # upper ~0.30
        if name.startswith("negative"):
            return [0.9, 0.43]  # lower ~0.90 > upper!
        return [0.8, 0.6]

    adapters = [
        clone_bench.EngineAdapter(
            "omnivoice",
            True,
            lambda *a: _make_wav_bytes(seconds=0.3, sr=24000),
        )
    ]
    run_dir, rows, _ = clone_bench.run_benchmark(
        ref_wav=ref_wav,
        ref_wav2=ref_wav2,
        negative_wav=neg_wav,
        ref_text="exact spoken words",
        engines=adapters,
        steps_list=[16],
        ref_seconds_list=[3],
        sentences=[clone_bench.BENCHMARK_SENTENCES[0]],
        out_dir=tmp_path / "out",
        embed_fn=fake_embed,
        embed_backend_name="mock-ecapa",
        stt_fn=lambda b, l: "नमस्ते वॉइसफ्लो क्लिनिक में आपका स्वागत है",
        stt_backend_name="mock-whisper-small",
        grace_seconds=0.0,
    )
    assert len(rows) == 1
    assert rows[0]["relative_similarity"] is None
    stdout = capsys.readouterr().out
    assert "WARNING: Calibration upper <= lower" in stdout
    with (run_dir / "results.csv").open(encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    assert csv_rows[0]["relative_similarity"] == ""
