"""Offline unit tests for Phase 3a codec interface, SNAC packing, and bakeoff runner (no GPU/network)."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Tuple

import numpy as np
import pytest
import soundfile as sf
import torch

INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT))
if str(INDIC_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT / "scripts"))

import codec_bakeoff  # noqa: E402
import encode_audio  # noqa: E402
from indic_tts.audio.codec import (  # noqa: E402
    AudioCodec,
    DACCodecAdapter,
    MimiCodecAdapter,
    SNACCodecAdapter,
    build_codec,
    pack_snac_levels,
    unpack_snac_levels,
)
from indic_tts.audio.token_io import load_token_array  # noqa: E402


class FakeCodec(AudioCodec):
    """Deterministic fake RVQ codec reconstructing quantized waveform without weights/network."""

    licence = "MIT"

    def __init__(self, name: str = "fake", num_codebooks: int = 8, frame_rate_hz: float = 12.5) -> None:
        self.name = name
        self._k = num_codebooks
        self._fps = frame_rate_hz

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return self._fps

    @property
    def num_codebooks(self) -> int:
        return self._k

    @property
    def codebook_size(self) -> int:
        return 1024

    def encode(self, wav, sr: int) -> np.ndarray:
        hop = int(round(self.sample_rate / self._fps))
        n_frames = max(1, int(np.ceil(len(wav) / hop)))
        t_idx = np.arange(n_frames, dtype=np.int32)[None, :]
        k_idx = np.arange(self._k, dtype=np.int32)[:, None]
        tokens = (t_idx * 17 + k_idx * 31) % self.codebook_size
        return tokens.astype(np.int32)

    def decode(self, tokens) -> np.ndarray:
        validated = self.validate_tokens(tokens)
        hop = int(round(self.sample_rate / self._fps))
        n_samples = validated.shape[1] * hop
        t = np.arange(n_samples, dtype=np.float32) / float(self.sample_rate)
        # Reconstruct simple clean tone so STFT/mel & duration behave deterministically
        return (0.25 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)


def test_common_codec_interface_and_token_validation() -> None:
    codec = FakeCodec(num_codebooks=8, frame_rate_hz=12.5)
    assert codec.sample_rate == 24000
    assert codec.tokens_per_second == pytest.approx(100.0)

    wav = 0.25 * np.sin(2.0 * np.pi * 220.0 * (np.arange(48000, dtype=np.float32) / 24000.0))
    tokens = codec.encode(wav, sr=24000)
    assert tokens.shape == (8, 25)

    recon = codec.decode(tokens)
    assert recon.dtype == np.float32
    assert recon.ndim == 1
    assert recon.size == 48000

    # Wrong rank, wrong K, and out-of-range values must fail loudly
    with pytest.raises(ValueError):
        codec.validate_tokens(np.zeros((2, 4, 10), dtype=np.int32))
    with pytest.raises(ValueError):
        codec.validate_tokens(np.zeros((4, 10), dtype=np.int32))
    with pytest.raises(ValueError):
        bad = np.zeros((8, 10), dtype=np.int32)
        bad[0, 0] = 5000
        codec.validate_tokens(bad)


def test_unknown_codec_rejected() -> None:
    with pytest.raises(ValueError):
        build_codec("nonexistent_codec")


def test_snac_hierarchical_packing_both_layouts_lossless() -> None:
    t_c = 15
    c0 = torch.randint(0, 4096, (1, t_c))
    c1 = torch.randint(0, 4096, (1, 2 * t_c))
    c2 = torch.randint(0, 4096, (1, 4 * t_c))

    # grouped_12hz -> [7, T_c]
    packed_g = pack_snac_levels([c0, c1, c2], layout_mode="grouped_12hz")
    assert tuple(packed_g.shape) == (7, t_c)
    unpacked_g = unpack_snac_levels(packed_g, layout_mode="grouped_12hz")
    assert torch.equal(unpacked_g[0], c0)
    assert torch.equal(unpacked_g[1], c1)
    assert torch.equal(unpacked_g[2], c2)

    # upsampled_47hz -> [3, 4*T_c]
    packed_u = pack_snac_levels([c0, c1, c2], layout_mode="upsampled_47hz")
    assert tuple(packed_u.shape) == (3, 4 * t_c)
    unpacked_u = unpack_snac_levels(packed_u, layout_mode="upsampled_47hz")
    assert torch.equal(unpacked_u[0], c0)
    assert torch.equal(unpacked_u[1], c1)
    assert torch.equal(unpacked_u[2], c2)


def test_codec_adapters_work_with_stub_models() -> None:
    # SNAC stub
    class StubSNAC:
        def encode(self, x):
            n = x.shape[-1] // 2048
            return [torch.zeros((1, n), dtype=torch.long), torch.zeros((1, 2 * n), dtype=torch.long), torch.zeros((1, 4 * n), dtype=torch.long)]

        def decode(self, levels):
            return torch.zeros((1, 1, levels[0].shape[-1] * 2048))

    snac_c = SNACCodecAdapter(layout_mode="grouped_12hz", model=StubSNAC())
    tok_s = snac_c.encode(np.zeros(24000, dtype=np.float32), sr=24000)
    assert tok_s.shape[0] == 7
    assert snac_c.decode(tok_s).ndim == 1

    # DAC stub
    class StubQuant:
        def from_codes(self, t):
            return (torch.zeros((1, 32, t.shape[-1])),)

    class StubDAC:
        quantizer = StubQuant()

        def encode(self, x):
            t_frames = x.shape[-1] // 320
            return None, torch.zeros((1, 32, t_frames), dtype=torch.long), None, None, None

        def decode(self, z):
            return torch.zeros((1, 1, z.shape[-1] * 320))

    dac_c = DACCodecAdapter(num_codebooks=8, model=StubDAC())
    tok_d = dac_c.encode(np.zeros(24000, dtype=np.float32), sr=24000)
    assert tok_d.shape == (8, 75)
    assert dac_c.tokens_per_second == pytest.approx(600.0)
    assert dac_c.decode(tok_d).shape == (24000,)

    # Mimi stub
    class StubMimi:
        def encode(self, x, num_quantizers=8):
            t_frames = x.shape[-1] // 1920
            return (torch.zeros((1, num_quantizers, t_frames), dtype=torch.long),)

        def decode(self, t):
            return (torch.zeros((1, 1, t.shape[-1] * 1920)),)

    mimi_c = MimiCodecAdapter(num_codebooks=8, model=StubMimi())
    tok_m = mimi_c.encode(np.zeros(24000, dtype=np.float32), sr=24000)
    assert tok_m.shape[0] == 8
    assert mimi_c.tokens_per_second == pytest.approx(100.0)
    assert mimi_c.decode(tok_m).ndim == 1


def test_bakeoff_pipeline_generates_metrics_and_listening_pack(tmp_path: Path) -> None:
    wav_dir = tmp_path / "wavs"
    wav_dir.mkdir()
    rows = []
    t = np.arange(int(3.5 * 24000), dtype=np.float32) / 24000.0
    for i in range(6):
        wav_p = wav_dir / f"utt_{i}.wav"
        sf.write(str(wav_p), 0.25 * np.sin(2.0 * np.pi * (200 + i * 15) * t), 24000, subtype="PCM_16")
        rows.append(
            {
                "path": f"wavs/utt_{i}.wav",
                "resolved_audio_path": str(wav_p),
                "text": "आज मौसम बहुत अच्छा है",
                "language": "hi",
                "speaker_id": f"spk_{i % 3}",
                "duration": 3.5,
            }
        )

    sampled = codec_bakeoff.sample_speaker_diverse_utterances(rows, limit=4, seed=42)
    assert len(sampled) == 4
    assert len({r["speaker_id"] for r in sampled}) == 3

    out_dir = tmp_path / "bakeoff_out"
    res = codec_bakeoff.run_codec_bakeoff(
        utterances=sampled,
        codecs=[
            FakeCodec(name="fake_mimi", num_codebooks=8, frame_rate_hz=12.5),
            FakeCodec(name="fake_dac", num_codebooks=4, frame_rate_hz=75.0),
        ],
        out_dir=out_dir,
        listening_count=3,
        asr_fn=lambda _p, _l: ("आज मौसम बहुत अच्छा है", 0.95),
        speaker_fn=lambda wav, _sr: np.array([float(np.mean(np.abs(wav))), 1.0, 0.5]),
        device="cpu",
    )

    assert res["n_utterances"] == 4
    assert res["n_settings"] == 2
    assert res["listening_pairs_written"] == 6  # 3 per codec setting

    summary_rows = list(csv.DictReader((out_dir / "bakeoff_summary.csv").open("r", encoding="utf-8")))
    assert len(summary_rows) == 2
    assert summary_rows[0]["seq_len_10s"] == "125"
    assert float(summary_rows[0]["mean_wer"]) == pytest.approx(0.0)
    assert float(summary_rows[0]["mean_spk_cosine"]) > 0.99

    sheet_rows = list(csv.DictReader((out_dir / "listening_pack" / "listening_rating_sheet.csv").open("r", encoding="utf-8")))
    assert len(sheet_rows) == 6
    for sr in sheet_rows:
        assert (out_dir / "listening_pack" / sr["orig_wav"]).exists()
        assert (out_dir / "listening_pack" / sr["recon_wav"]).exists()


def _make_processed_fixture(root: Path, counts: dict[str, int]) -> Path:
    wav_dir = root / "wavs" / "hi"
    wav_dir.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(3.2 * 24000), dtype=np.float32) / 24000.0
    idx = 0
    for split, count in counts.items():
        rows = []
        for i in range(count):
            wav_p = wav_dir / f"{split}_{i}.wav"
            sf.write(str(wav_p), 0.25 * np.sin(2.0 * np.pi * (200 + idx * 10) * t), 24000, subtype="PCM_16")
            rows.append(
                {
                    "path": f"wavs/hi/{split}_{i}.wav",
                    "text": "आज मौसम बहुत अच्छा है।",
                    "language": "hi",
                    "speaker_id": f"spk_{idx % 4}",
                    "duration": 3.2,
                    "source": "indicvoices_r",
                    "licence": "CC-BY-4.0",
                    "quality_tier": "high",
                }
            )
            idx += 1
        (root / f"{split}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )
    return root


def test_encode_dataset_resumable_shards_int16_and_verify(tmp_path: Path) -> None:
    data_dir = _make_processed_fixture(tmp_path / "processed", {"train": 7, "val": 2, "test": 2})
    out_dir = tmp_path / "tokens"
    fake_mimi = FakeCodec(name="mimi", num_codebooks=8, frame_rate_hz=12.5)

    # First run: train splits into 3 shards (3+3+1), val=1, test=1 -> 5 shards total.
    res1 = encode_audio.encode_dataset(
        data_dir=data_dir,
        out_dir=out_dir,
        codec=fake_mimi,
        shard_size=3,
        resume="auto",
        verify_shards=50,
    )
    assert res1["shards_encoded"] == 5
    assert res1["shards_skipped"] == 0
    assert res1["shards_verified"] == 5
    assert res1["verify_passed"] is True
    assert (out_dir / "decode_verification.json").exists()
    assert (out_dir / "codec_meta.json").exists()

    for split_name, expected_n in (("train", 7), ("val", 2), ("test", 2)):
        lines = [
            json.loads(ln)
            for ln in (out_dir / f"{split_name}_tokens.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        assert len(lines) == expected_n
        for row in lines:
            assert "tokens_path" in row and "#" in row["tokens_path"]
            assert row["n_frames"] == 40  # 3.2s * 12.5 Hz
            assert row["codec"] == "mimi"
            assert row["num_codebooks"] == 8
            arr = load_token_array(row["tokens_path"], base_dir=out_dir)
            assert arr.dtype == np.int16
            assert arr.shape == (8, row["n_frames"])

    # Simulate interruption by deleting last train shard + marker, then resume.
    (out_dir / "shards" / "train" / "shard_00002.npz").unlink()
    (out_dir / "shards" / "train" / "shard_00002.done.json").unlink()
    res2 = encode_audio.encode_dataset(
        data_dir=data_dir,
        out_dir=out_dir,
        codec=fake_mimi,
        shard_size=3,
        resume="auto",
        verify_shards=50,
    )
    assert res2["shards_skipped"] == 4
    assert res2["shards_encoded"] == 1

    # Third run skips everything cleanly.
    res3 = encode_audio.encode_dataset(
        data_dir=data_dir,
        out_dir=out_dir,
        codec=fake_mimi,
        shard_size=3,
        resume="auto",
        verify_shards=50,
    )
    assert res3["shards_skipped"] == 5
    assert res3["shards_encoded"] == 0


def test_encode_audio_cli_smoke_with_locked_mimi_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = _make_processed_fixture(tmp_path / "processed", {"train": 14, "val": 3, "test": 3})
    out_dir = tmp_path / "tokens_cli"

    monkeypatch.setattr(
        encode_audio,
        "build_codec",
        lambda name, num_codebooks=None, device="cpu": FakeCodec(
            name=name,
            num_codebooks=int(num_codebooks or 8),
            frame_rate_hz=12.5,
        ),
    )

    rc = encode_audio.main(
        [
            "--config",
            str(INDIC_ROOT / "configs" / "codec_mimi_k8.yaml"),
            "--data-dir",
            str(data_dir),
            "--out-dir",
            str(out_dir),
            "--smoke",
            "--device",
            "cpu",
        ]
    )
    assert rc == 0
    # smoke_max_utterances=20 captures all 14 train + 3 val + 3 test
    assert (out_dir / "train_tokens.jsonl").exists()
    assert (out_dir / "decode_verification.json").exists()


