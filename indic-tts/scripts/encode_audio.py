"""Phase 3b: Resumable GPU/CPU neural audio codec dataset encoder & 50-shard verifier."""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import torch
import yaml

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.audio.codec import AudioCodec, build_codec  # noqa: E402
from indic_tts.audio.metrics import multi_res_stft_and_mel_distance  # noqa: E402
from indic_tts.audio.token_io import (  # noqa: E402
    load_shard_manifest_meta,
    load_token_array,
    save_shard_tokens_int16,
)
from indic_tts.data.audio_io import load_audio_mono_24k  # noqa: E402


def verify_random_shards(
    shard_entries: Sequence[Tuple[Path, List[Dict[str, Any]]]],
    out_root: Path,
    data_root: Path,
    codec: AudioCodec,
    verify_shards: int = 50,
    seed: int = 42,
) -> Dict[str, Any]:
    """Round-trip decode one utterance from up to `verify_shards` randomly chosen shards."""
    if not shard_entries:
        raise ValueError("No encoded shards available to verify")

    rng = random.Random(seed)
    n_check = min(verify_shards, len(shard_entries))
    chosen = rng.sample(list(shard_entries), k=n_check)

    checks: List[Dict[str, Any]] = []
    stft_losses: List[float] = []
    mel_losses: List[float] = []
    failures: List[str] = []

    for shard_npz, shard_rows in chosen:
        sample_row = rng.choice(shard_rows)
        tokens_path = sample_row["tokens_path"]
        arr = load_token_array(tokens_path, base_dir=out_root)
        if arr.dtype != np.int16:
            failures.append(f"{tokens_path}: expected int16, got {arr.dtype}")
            continue
        if arr.ndim != 2 or arr.shape[0] != codec.num_codebooks or arr.shape[1] != int(sample_row["n_frames"]):
            failures.append(
                f"{tokens_path}: shape mismatch {arr.shape} vs n_frames={sample_row['n_frames']}"
            )
            continue

        recon = codec.decode(arr.astype(np.int64))
        recon = np.asarray(recon, dtype=np.float32)
        if recon.size == 0 or not bool(np.isfinite(recon).all()):
            failures.append(f"{tokens_path}: non-finite or empty reconstruction")
            continue

        expected_dur = float(arr.shape[1]) / float(codec.frame_rate_hz)
        actual_dur = recon.size / float(codec.sample_rate)
        if abs(actual_dur - expected_dur) > 0.25:
            failures.append(
                f"{tokens_path}: decoded dur {actual_dur:.3f}s deviates from expected {expected_dur:.3f}s"
            )
            continue

        entry: Dict[str, Any] = {
            "shard": shard_npz.relative_to(out_root).as_posix(),
            "tokens_path": tokens_path,
            "n_frames": int(arr.shape[1]),
            "dtype": str(arr.dtype),
            "decoded_sec": round(actual_dur, 4),
        }

        wav_path = Path(sample_row["path"])
        if not wav_path.is_absolute():
            wav_path = (data_root / wav_path).resolve()
        if wav_path.exists():
            orig_wav = load_audio_mono_24k(wav_path, target_sr=codec.sample_rate)
            stft_l, mel_l1 = multi_res_stft_and_mel_distance(orig_wav, recon, sr=codec.sample_rate)
            entry["stft_loss"] = round(stft_l, 4)
            entry["mel_l1"] = round(mel_l1, 4)
            stft_losses.append(stft_l)
            mel_losses.append(mel_l1)

        checks.append(entry)

    report = {
        "shards_total": len(shard_entries),
        "shards_checked": n_check,
        "all_passed": len(failures) == 0 and len(checks) == n_check,
        "failures": failures,
        "mean_stft_loss": round(statistics.mean(stft_losses), 4) if stft_losses else None,
        "mean_mel_l1": round(statistics.mean(mel_losses), 4) if mel_losses else None,
        "samples": checks,
    }
    if not report["all_passed"]:
        raise RuntimeError(f"Round-trip decode check failed: {failures[:5]}")
    return report


def encode_dataset(
    data_dir: str | Path,
    out_dir: str | Path,
    codec: AudioCodec,
    shard_size: int = 500,
    splits: Sequence[str] = ("train", "val", "test"),
    resume: str = "auto",
    smoke: bool = False,
    smoke_max_per_split: int = 10,
    verify_shards: int = 50,
    seed: int = 42,
) -> Dict[str, Any]:
    """Encode split manifests into resumable int16 shards and verify round-trip decoding."""
    data_root = Path(data_dir)
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    shards_encoded = 0
    shards_skipped = 0
    split_counts: Dict[str, int] = {}
    all_shard_entries: List[Tuple[Path, List[Dict[str, Any]]]] = []

    effective_shard_size = min(shard_size, 5) if smoke else max(1, int(shard_size))

    for split_name in splits:
        in_manifest = data_root / f"{split_name}.jsonl"
        if not in_manifest.exists():
            continue

        raw_rows = [
            json.loads(line)
            for line in in_manifest.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if smoke:
            raw_rows = raw_rows[:smoke_max_per_split]

        split_out_rows: List[Dict[str, Any]] = []
        for shard_idx, start in enumerate(range(0, len(raw_rows), effective_shard_size)):
            chunk = raw_rows[start : start + effective_shard_size]
            shard_npz = out_root / "shards" / split_name / f"shard_{shard_idx:05d}.npz"

            cached_rows = load_shard_manifest_meta(shard_npz) if resume == "auto" else None
            if cached_rows is not None and len(cached_rows) == len(chunk):
                split_out_rows.extend(cached_rows)
                all_shard_entries.append((shard_npz, cached_rows))
                shards_skipped += 1
                continue

            tokens_by_key: Dict[str, np.ndarray] = {}
            chunk_rows_meta: List[Dict[str, Any]] = []

            for local_i, row in enumerate(chunk):
                wav_p = Path(row["path"])
                if not wav_p.is_absolute():
                    wav_p = (data_root / wav_p).resolve()

                wav = load_audio_mono_24k(wav_p, target_sr=codec.sample_rate)
                tokens = codec.encode(wav, codec.sample_rate)
                codec.validate_tokens(tokens)
                tokens_i16 = np.asarray(tokens, dtype=np.int16)

                utt_key = f"u_{start + local_i:07d}"
                tokens_by_key[utt_key] = tokens_i16

                rel_shard = shard_npz.relative_to(out_root).as_posix()
                enriched = dict(row)
                enriched["tokens_path"] = f"{rel_shard}#{utt_key}"
                enriched["n_frames"] = int(tokens_i16.shape[1])
                enriched["num_codebooks"] = int(codec.num_codebooks)
                enriched["codec"] = codec.name
                enriched["frame_rate_hz"] = float(codec.frame_rate_hz)
                chunk_rows_meta.append(enriched)

            save_shard_tokens_int16(shard_npz, tokens_by_key, chunk_rows_meta)
            split_out_rows.extend(chunk_rows_meta)
            all_shard_entries.append((shard_npz, chunk_rows_meta))
            shards_encoded += 1

        out_manifest = out_root / f"{split_name}_tokens.jsonl"
        with out_manifest.open("w", encoding="utf-8") as fh:
            for item in split_out_rows:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
        split_counts[split_name] = len(split_out_rows)

    verification = verify_random_shards(
        shard_entries=all_shard_entries,
        out_root=out_root,
        data_root=data_root,
        codec=codec,
        verify_shards=verify_shards,
        seed=seed,
    )
    verify_path = out_root / "decode_verification.json"
    verify_path.write_text(json.dumps(verification, indent=2, ensure_ascii=False), encoding="utf-8")

    # Persist lightweight codec metadata alongside encoded manifests for Phase 4 trainer verification.
    (out_root / "codec_meta.json").write_text(
        json.dumps(codec.info(), indent=2),
        encoding="utf-8",
    )

    elapsed = round(time.perf_counter() - t_start, 3)
    return {
        "codec": codec.info(),
        "splits": split_counts,
        "shards_encoded": shards_encoded,
        "shards_skipped": shards_skipped,
        "shards_verified": verification["shards_checked"],
        "verify_passed": verification["all_passed"],
        "verification_path": str(verify_path),
        "elapsed_sec": elapsed,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 3b resumable neural codec dataset encoder")
    parser.add_argument("--config", default="indic-tts/configs/codec_mimi_k8.yaml")
    parser.add_argument("--data-dir", "--data_dir", dest="data_dir", default="indic-tts/data/processed/hi")
    parser.add_argument("--out-dir", "--out_dir", dest="out_dir", default="indic-tts/data/tokens/hi")
    parser.add_argument("--shard-size", type=int, default=None)
    parser.add_argument("--splits", default="train,val,test")
    parser.add_argument("--resume", choices=["auto", "none"], default="auto")
    parser.add_argument("--verify-shards", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--smoke", action="store_true", help="Encode tiny subset (<=10 utts/split)")
    args = parser.parse_args(argv)

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    codec_cfg = cfg["codec"]
    enc_cfg = cfg.get("encoding", {})

    codec = build_codec(
        name=str(codec_cfg["name"]),
        num_codebooks=int(codec_cfg["num_codebooks"]),
        device=args.device,
    )
    shard_size = int(args.shard_size or enc_cfg.get("shard_size", 500))
    verify_shards = int(args.verify_shards or enc_cfg.get("verify_shards", 50))
    split_list = [s.strip() for s in args.splits.split(",") if s.strip()]

    summary = encode_dataset(
        data_dir=args.data_dir,
        out_dir=args.out_dir,
        codec=codec,
        shard_size=shard_size,
        splits=split_list,
        resume=args.resume,
        smoke=args.smoke,
        smoke_max_per_split=int(enc_cfg.get("smoke_max_utterances", 10)),
        verify_shards=verify_shards,
        seed=int(args.seed),
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
