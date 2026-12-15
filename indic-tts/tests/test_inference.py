"""Offline tests for Phase 5 iterative unmasking, sentence splitting, streaming & benchmarking."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import torch

INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT))
if str(INDIC_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT / "scripts"))

import bench_latency  # noqa: E402
import synth as synth_cli  # noqa: E402
from indic_tts.audio.codec import AudioCodec  # noqa: E402
from indic_tts.frontend.config import FrontendConfig  # noqa: E402
from indic_tts.frontend.tokenizer import GraphemeTokenizer  # noqa: E402
from indic_tts.infer import IndicVoiceSynthesizer, crossfade_chunks, split_sentences  # noqa: E402
from indic_tts.model import IndicVoiceModel, ModelConfig  # noqa: E402


class CountingFakeCodec(AudioCodec):
    """Fake 12.5 Hz K=8 codec tracking encode calls cleanly for streaming tests."""

    name = "fake_mimi"
    licence = "MIT"

    def __init__(self, codebook_size: int = 64) -> None:
        self._cb = codebook_size
        self.encode_calls = 0
        self.decode_calls = 0

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return 12.5

    @property
    def num_codebooks(self) -> int:
        return 8

    @property
    def codebook_size(self) -> int:
        return self._cb

    def encode(self, wav, sr: int) -> np.ndarray:
        self.encode_calls += 1
        n_frames = max(4, int(np.ceil(len(wav) / 1920.0)))
        return np.zeros((8, n_frames), dtype=np.int32)

    def decode(self, tokens) -> np.ndarray:
        self.decode_calls += 1
        t = self.validate_tokens(tokens)
        n_samples = t.shape[1] * 1920
        time_axis = np.arange(n_samples, dtype=np.float32) / 24000.0
        return (0.2 * np.sin(2.0 * np.pi * 240.0 * time_axis)).astype(np.float32)


def test_sentence_splitter_and_crossfade() -> None:
    text = "नमस्ते Dr. शर्मा। कुल बिल Rs. 250.50 हुआ है! क्या आप 10% छूट चाहते हैं? धन्यवाद॥"
    parts = split_sentences(text)
    assert len(parts) == 4
    assert "Dr. शर्मा।" in parts[0]
    assert "Rs. 250.50" in parts[1]

    c1 = np.full(4800, 0.25, dtype=np.float32)
    c2 = np.full(4800, -0.25, dtype=np.float32)
    joined = crossfade_chunks([c1, c2], crossfade_ms=20.0, sr=24000)
    # 20ms at 24kHz = 480 samples overlap -> total = 4800 + 4800 - 480
    assert joined.size == 9120
    assert float(np.max(np.abs(joined))) <= 0.3

    paused = crossfade_chunks([c1, c2], pause_ms=100.0, sr=24000)
    assert paused.size == 4800 + 4800 + 2400


def test_generate_and_streaming_single_ref_encode(tmp_path: Path) -> None:
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    m_cfg = ModelConfig(
        text_vocab_size=tok.vocab_size,
        num_codebooks=8,
        codebook_size=64,
        frame_rate_hz=12.5,
        d_model=64,
        n_layers=2,
        n_heads=4,
        d_ff=128,
        dropout=0.0,
        max_seq_len=256,
    )
    model = IndicVoiceModel(m_cfg)
    codec = CountingFakeCodec(codebook_size=64)
    synth = IndicVoiceSynthesizer(model=model, codec=codec, tokenizer=tok, frontend_config=fe_cfg, device=torch.device("cpu"))

    ref_wav = 0.25 * np.sin(2.0 * np.pi * 220.0 * (np.arange(3 * 24000, dtype=np.float32) / 24000.0))
    ref_path = tmp_path / "ref.wav"
    sf.write(str(ref_path), ref_wav, 24000, subtype="PCM_16")

    # 3 sentences should encode reference prompt ONCE and decode 3 chunks cleanly
    para = "पहला वाक्य पूरा हुआ। दूसरा वाक्य अब शुरू होता है! तीसरा वाक्य धन्यवाद?"
    streamed = list(
        synth.generate_stream(
            text=para,
            language="hi",
            ref_audio=ref_path,
            steps=8,
            cfg_scale=2.0,
            temperature=0.7,
            speed=1.0,
        )
    )
    assert len(streamed) == 3
    assert codec.encode_calls == 1
    assert codec.decode_calls == 3

    wav_1x = synth.generate("नमस्ते।", language="hi", ref_audio=ref_wav, steps=16, cfg_scale=2.0, temperature=0.0, speed=1.0)
    wav_2x = synth.generate("नमस्ते।", language="hi", ref_audio=ref_wav, steps=16, cfg_scale=1.0, temperature=0.7, speed=2.0)
    assert wav_1x.ndim == 1 and wav_1x.size > 0
    assert wav_2x.size <= wav_1x.size


def test_synth_and_bench_cli_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    m_cfg = ModelConfig(
        text_vocab_size=tok.vocab_size,
        num_codebooks=8,
        codebook_size=64,
        frame_rate_hz=12.5,
        d_model=64,
        n_layers=2,
        n_heads=4,
        d_ff=128,
        dropout=0.0,
        max_seq_len=256,
    )
    model = IndicVoiceModel(m_cfg)
    ckpt_path = tmp_path / "ckpt.pt"
    torch.save({"model_config": m_cfg.to_dict(), "model_state": model.state_dict()}, ckpt_path)

    ref_wav = 0.2 * np.sin(2.0 * np.pi * 220.0 * (np.arange(3 * 24000, dtype=np.float32) / 24000.0))
    ref_path = tmp_path / "ref.wav"
    sf.write(str(ref_path), ref_wav, 24000, subtype="PCM_16")

    fake_codec = CountingFakeCodec(codebook_size=64)
    monkeypatch.setattr("indic_tts.infer.synthesizer.build_codec", lambda *_a, **_kw: fake_codec)

    out_wav = tmp_path / "out.wav"
    rc1 = synth_cli.main(
        [
            "--checkpoint", str(ckpt_path),
            "--text", "आज कुल बिल ₹150 हुआ है।",
            "--language", "hi",
            "--ref-audio", str(ref_path),
            "--out", str(out_wav),
            "--steps", "8",
            "--device", "cpu",
        ]
    )
    assert rc1 == 0
    assert out_wav.exists()
    assert sf.info(str(out_wav)).samplerate == 24000

    bench_json = tmp_path / "bench.json"
    rc2 = bench_latency.main(
        [
            "--checkpoint", str(ckpt_path),
            "--codec", "dummy",
            "--steps", "8,16,24",
            "--out", str(bench_json),
            "--device", "cpu",
            "--smoke",
        ]
    )
    assert rc2 == 0
    report = json.loads(bench_json.read_text(encoding="utf-8"))
    assert [b["steps"] for b in report["benchmarks"]] == [8, 16, 24]
