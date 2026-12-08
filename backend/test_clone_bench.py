"""Offline unit tests for Stage C1 voice-clone benchmark (no models, no network)."""
from __future__ import annotations

import csv
import io
import math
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


def test_cosine_similarity_maths():
    assert clone_bench.cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)
    assert clone_bench.cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert clone_bench.cosine_similarity([2.0, -4.0], [-2.0, 4.0]) == pytest.approx(-1.0)
    assert clone_bench.cosine_similarity([0.0, 0.0], [1.0, 2.0]) == 0.0
    with pytest.raises(ValueError):
        clone_bench.cosine_similarity([1.0, 2.0], [1.0])


def test_wer_calculation_and_normalization():
    assert clone_bench.compute_wer("कुल बिल 1500 रुपये हुआ है", "कुल बिल १५०० रुपये हुआ है।") == 0.0
    assert clone_bench.compute_wer("Hello, welcome to VoiceFlow!", "hello welcome to voiceflow") == 0.0
    # 1 substitution out of 4 words -> 0.25 WER
    assert clone_bench.compute_wer("one two three four", "one two five four") == pytest.approx(0.25)
    # 1 deletion out of 4 words -> 0.25 WER
    assert clone_bench.compute_wer("one two three four", "one two four") == pytest.approx(0.25)


def test_trim_wav_trims_and_clamps(tmp_path):
    src = tmp_path / "src_10s.wav"
    src.write_bytes(_make_wav_bytes(seconds=10.0, sr=16000))

    out3 = tmp_path / "out_3s.wav"
    dur3 = clone_bench.trim_wav(src, out3, 3.0)
    assert dur3 == pytest.approx(3.0, abs=0.05)
    with wave.open(str(out3), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000)
        assert w.getnframes() == 48000

    out6 = tmp_path / "out_6s.wav"
    dur6 = clone_bench.trim_wav(src, out6, 6.0)
    assert dur6 == pytest.approx(6.0, abs=0.05)

    # Longer trim request clamps cleanly to source length
    out15 = tmp_path / "out_15s.wav"
    dur15 = clone_bench.trim_wav(src, out15, 15.0)
    assert dur15 == pytest.approx(10.0, abs=0.05)


def test_step_plateau_and_engine_registry():
    assert clone_bench.find_step_plateau([(12, 0.72), (16, 0.81), (24, 0.815), (32, 0.818)]) == 16
    assert clone_bench.find_step_plateau([(12, 0.70), (16, 0.76), (24, 0.83), (32, 0.832)]) == 24

    assert [a.name for a in clone_bench.parse_engines("omnivoice,openvoice")] == ["omnivoice", "openvoice"]
    assert clone_bench.get_engine_adapter("omnivoice").supports_steps is True
    assert clone_bench.get_engine_adapter("openvoice").supports_steps is False

    with pytest.raises(ValueError, match="Unknown engine"):
        clone_bench.get_engine_adapter("nonexistent_engine")
    with pytest.raises(ValueError, match="Unknown engine"):
        clone_bench.parse_engines("omnivoice,bad_engine")
    with pytest.raises(ValueError):
        clone_bench.parse_int_list("12,0,-1", label="--steps")


def test_run_benchmark_mocked_outputs_csv_md_wavs_and_privacy(tmp_path, monkeypatch, capsys):
    ref_wav = tmp_path / "owner_ref.wav"
    ref_wav.write_bytes(_make_wav_bytes(seconds=8.0, sr=16000))
    secret_ref_text = "PRIVATE_OWNER_SPOKEN_TEXT_NEVER_LOGGED"

    # Mock engine adapters in an isolated copy of ENGINE_ADAPTERS
    def fake_omni(ref_path, ref_text, sentence_text, lang, steps, state):
        assert ref_text == secret_ref_text
        state.setdefault("calls", []).append((steps, lang))
        return _make_wav_bytes(seconds=0.4, sr=24000, freq=200.0 + float(steps or 0))

    def fake_openvoice(ref_path, ref_text, sentence_text, lang, steps, state):
        assert steps is None
        return _make_wav_bytes(seconds=0.4, sr=24000, freq=180.0)

    adapters = [
        clone_bench.EngineAdapter("omnivoice", True, fake_omni),
        clone_bench.EngineAdapter("openvoice", False, fake_openvoice),
    ]

    # Mock speaker embedding: omnivoice step 16/24 closer to reference than step 12 or openvoice
    def fake_embed(wav_path: Path) -> list[float]:
        name = wav_path.name
        if name.startswith("ref_"):
            return [1.0, 0.0, 0.0]
        if "omnivoice_s12_" in name:
            return [0.75, 0.66, 0.0]  # ~0.75
        if "omnivoice_s16_" in name:
            return [0.92, 0.39, 0.0]  # ~0.92
        if "omnivoice_s24_" in name:
            return [0.923, 0.384, 0.0]  # ~0.923 (delta < 0.01 -> plateau at 16)
        return [0.65, 0.76, 0.0]  # openvoice ~0.65

    # Mock local STT returning exact match for hi_numbers, 1 typo on others
    def fake_stt(wav_bytes: bytes, lang: str) -> str:
        if lang == "en":
            return "Hello, welcome to VoiceFlow clinic. Your appointment is confirmed."
        if lang == "hi":
            return "कुल बिल 1500 रुपये हुआ है"
        return "Haan bhai kal shaam ko milte hain"

    out_dir = tmp_path / "bench_out"
    run_dir, rows, summary = clone_bench.run_benchmark(
        ref_wav=ref_wav,
        ref_text=secret_ref_text,
        engines=adapters,
        steps_list=[12, 16, 24],
        ref_seconds_list=[3, 6],
        out_dir=out_dir,
        embed_fn=fake_embed,
        embed_backend_name="mock-ecapa",
        stt_fn=fake_stt,
        stt_backend_name="mock-whisper-small",
        timestamp="20261207_010000",
    )

    assert run_dir == out_dir / "20261207_010000"
    # 2 ref_seconds * (3 omnivoice steps + 1 openvoice) * 4 sentences = 32 runs
    assert len(rows) == 32
    assert (run_dir / "omnivoice_s16_ref3s_hi_numbers.wav").is_file()
    assert (run_dir / "openvoice_default_ref6s_en.wav").is_file()

    # Rows sorted descending by similarity
    sims = [r["similarity"] for r in rows]
    assert sims == sorted(sims, reverse=True)

    csv_path = run_dir / "results.csv"
    md_path = run_dir / "results.md"
    assert csv_path.is_file() and md_path.is_file()

    with csv_path.open(encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    assert len(csv_rows) == 32
    csv_sims = [float(r["similarity"]) for r in csv_rows]
    assert csv_sims == sorted(csv_sims, reverse=True)

    md_text = md_path.read_text(encoding="utf-8")
    stdout = capsys.readouterr().out
    assert "mock-ecapa" in stdout
    assert "step=16" in stdout
    assert "proxy metric" in stdout.lower()
    assert "listen" in stdout.lower()
    # Reference text MUST NOT appear in stdout, CSV, or MD
    assert secret_ref_text not in stdout
    assert secret_ref_text not in csv_path.read_text(encoding="utf-8")
    assert secret_ref_text not in md_text

