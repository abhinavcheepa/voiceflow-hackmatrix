"""Phase 3a Neural Audio Codec Bake-Off (Hindi VAL + TEST utterances, zero product weights).

Evaluates SNAC 24 kHz, DAC 24 kHz, and Mimi 24 kHz across codebook counts on:
  - Tokens/sec & sequence length at 10 s and 20 s
  - Multi-resolution STFT loss & log-mel L1 distortion
  - Round-trip ASR WER (against ground-truth transcript)
  - Speaker similarity (original vs reconstructed cosine)
  - Encode / Decode RTF
  - Generates a 20-pair listening pack + human rating CSV under indic-tts/data/bakeoff/
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import soundfile as sf
import torch

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.audio.codec import AudioCodec, build_codec  # noqa: E402
from indic_tts.audio.metrics import (  # noqa: E402
    OpenSpeakerEmbedder,
    compute_wer,
    cosine_similarity,
    multi_res_stft_and_mel_distance,
)
from indic_tts.data.audio_io import load_audio_mono_24k, save_pcm16_wav  # noqa: E402
from indic_tts.data.text_filters import ASRCallable, WhisperTranscriber  # noqa: E402

DEFAULT_CODEC_SPECS = "snac:7,dac:4,dac:8,dac:32,mimi:4,mimi:8,mimi:32"


def parse_codec_specs(spec_str: str) -> List[Tuple[str, Optional[int]]]:
    """Parse comma-separated `name[:num_codebooks]` specs cleanly."""
    parsed: List[Tuple[str, Optional[int]]] = []
    for raw in spec_str.split(","):
        tok = raw.strip()
        if not tok:
            continue
        if ":" in tok:
            name, k_str = tok.split(":", 1)
            parsed.append((name.strip().lower(), int(k_str.strip())))
        else:
            parsed.append((tok.lower(), None))
    if not parsed:
        raise ValueError("No codec specs parsed")
    return parsed


def load_manifest_rows(manifest_paths: Iterable[str | Path]) -> List[Dict[str, Any]]:
    """Load JSONL manifest rows and resolve relative wav paths against manifest folder."""
    rows: List[Dict[str, Any]] = []
    for mp in manifest_paths:
        p = Path(mp)
        if not p.exists():
            raise FileNotFoundError(f"Manifest not found: {p}")
        base_dir = p.parent
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                row = json.loads(s)
                wav_p = Path(row["path"])
                if not wav_p.is_absolute():
                    wav_p = (base_dir / wav_p).resolve()
                row["resolved_audio_path"] = str(wav_p)
                rows.append(row)
    return rows


def sample_speaker_diverse_utterances(
    rows: Sequence[Dict[str, Any]],
    limit: int = 200,
    min_dur: float = 3.0,
    max_dur: float = 20.0,
    seed: int = 42,
) -> List[Dict[str, Any]]:
    """Select up to `limit` 3-20s Hindi utterances uniformly across speakers."""
    eligible = [
        r
        for r in rows
        if r.get("language", "hi") == "hi"
        and min_dur <= float(r.get("duration", 0.0)) <= max_dur
    ]
    by_spk: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in eligible:
        by_spk[str(r.get("speaker_id", "unknown"))].append(r)

    rng = random.Random(seed)
    speakers = sorted(by_spk.keys())
    rng.shuffle(speakers)
    for spk in speakers:
        rng.shuffle(by_spk[spk])

    selected: List[Dict[str, Any]] = []
    idx_map = {spk: 0 for spk in speakers}
    while len(selected) < limit and speakers:
        progressed = False
        for spk in speakers:
            pos = idx_map[spk]
            if pos < len(by_spk[spk]):
                selected.append(by_spk[spk][pos])
                idx_map[spk] = pos + 1
                progressed = True
                if len(selected) >= limit:
                    break
        if not progressed:
            break
    return selected


def _sync_device(device: str) -> None:
    if device.startswith("cuda") and torch.cuda.is_available():
        torch.cuda.synchronize()


def _format_report_markdown(results: List[Dict[str, Any]]) -> str:
    lines = [
        "# Phase 3a Codec Bake-Off Results (Hindi VAL + TEST)",
        "",
        "| Setting | Licence | K | Frame Hz | Tok/s | Len @10s | Len @20s | STFT Loss | Mel L1 | Recon WER | Spk Cosine | Enc RTF | Dec RTF |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        wer_str = f"{r['mean_wer']:.3f}" if r.get("mean_wer") is not None else "n/a"
        spk_str = f"{r['mean_spk_cosine']:.3f}" if r.get("mean_spk_cosine") is not None else "n/a"
        lines.append(
            f"| `{r['setting']}` | `{r['licence']}` | {r['num_codebooks']} | {r['frame_rate_hz']:.2f} | "
            f"{r['tokens_per_second']:.1f} | {r['seq_len_10s']} | {r['seq_len_20s']} | "
            f"{r['mean_stft_loss']:.3f} | {r['mean_mel_l1']:.3f} | {wer_str} | {spk_str} | "
            f"{r['median_encode_rtf']:.4f} | {r['median_decode_rtf']:.4f} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_codec_bakeoff(
    utterances: Sequence[Dict[str, Any]],
    codecs: Sequence[AudioCodec],
    out_dir: str | Path,
    listening_count: int = 20,
    asr_fn: Optional[ASRCallable] = None,
    speaker_fn: Optional[Callable[[np.ndarray, int], np.ndarray]] = None,
    device: str = "cpu",
    seed: int = 42,
) -> Dict[str, Any]:
    """Benchmark candidate codecs on utterances, save metrics + 20-pair listening pack."""
    if not utterances:
        raise ValueError("No eligible utterances supplied to run_codec_bakeoff")
    if not codecs:
        raise ValueError("No codec instances supplied to run_codec_bakeoff")

    out_root = Path(out_dir)
    pack_dir = out_root / "listening_pack"
    out_root.mkdir(parents=True, exist_ok=True)
    pack_dir.mkdir(parents=True, exist_ok=True)

    # Pre-load normalized waveforms once so timing measures pure codec compute.
    loaded_items: List[Tuple[Dict[str, Any], np.ndarray]] = []
    for row in utterances:
        wav = load_audio_mono_24k(row["resolved_audio_path"], target_sr=24000)
        if wav.size > 0:
            loaded_items.append((row, wav))

    listening_rows: List[List[str]] = []
    summaries: List[Dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        for codec in codecs:
            setting = f"{codec.name}_k{codec.num_codebooks}"
            setting_dir = pack_dir / setting
            setting_dir.mkdir(parents=True, exist_ok=True)

            stft_vals: List[float] = []
            mel_vals: List[float] = []
            wer_vals: List[float] = []
            spk_vals: List[float] = []
            enc_rtfs: List[float] = []
            dec_rtfs: List[float] = []

            for idx, (row, wav) in enumerate(loaded_items):
                dur_sec = max(1e-4, wav.size / float(codec.sample_rate))

                _sync_device(device)
                t0 = time.perf_counter()
                tokens = codec.encode(wav, codec.sample_rate)
                _sync_device(device)
                t_enc = max(1e-6, time.perf_counter() - t0)

                codec.validate_tokens(tokens)

                _sync_device(device)
                t1 = time.perf_counter()
                recon = codec.decode(tokens)
                _sync_device(device)
                t_dec = max(1e-6, time.perf_counter() - t1)

                recon = np.asarray(recon, dtype=np.float32)
                enc_rtfs.append(t_enc / dur_sec)
                dec_rtfs.append(t_dec / dur_sec)

                stft_l, mel_l1 = multi_res_stft_and_mel_distance(wav, recon, sr=codec.sample_rate)
                stft_vals.append(stft_l)
                mel_vals.append(mel_l1)

                if speaker_fn is not None:
                    emb_orig = speaker_fn(wav, codec.sample_rate)
                    emb_rec = speaker_fn(recon, codec.sample_rate)
                    spk_vals.append(cosine_similarity(emb_orig, emb_rec))

                if asr_fn is not None and row.get("text"):
                    rec_tmp = tmp_path / f"{setting}_{idx}.wav"
                    save_pcm16_wav(recon, rec_tmp, sr=codec.sample_rate)
                    hyp, _conf = asr_fn(str(rec_tmp), "hi")
                    wer_vals.append(compute_wer(str(row["text"]), hyp))

                if idx < listening_count:
                    orig_out = setting_dir / f"{idx:02d}_orig.wav"
                    recon_out = setting_dir / f"{idx:02d}_recon.wav"
                    save_pcm16_wav(wav, orig_out, sr=codec.sample_rate)
                    save_pcm16_wav(recon, recon_out, sr=codec.sample_rate)
                    listening_rows.append(
                        [
                            f"{setting}_{idx:02d}",
                            setting,
                            Path(str(row.get("path", f"utt_{idx}"))).stem,
                            str(row.get("speaker_id", "")),
                            f"{dur_sec:.2f}",
                            orig_out.relative_to(pack_dir).as_posix(),
                            recon_out.relative_to(pack_dir).as_posix(),
                            str(row.get("text", "")),
                            "",
                            "",
                            "",
                            "",
                        ]
                    )

            info = codec.info()
            seq_10s = int(round(10.0 * float(info["frame_rate_hz"])))
            seq_20s = int(round(20.0 * float(info["frame_rate_hz"])))
            summaries.append(
                {
                    "setting": setting,
                    "codec": info["name"],
                    "licence": info["licence"],
                    "layout_mode": info["layout_mode"],
                    "num_codebooks": info["num_codebooks"],
                    "codebook_size": info["codebook_size"],
                    "frame_rate_hz": info["frame_rate_hz"],
                    "tokens_per_second": info["tokens_per_second"],
                    "seq_len_10s": seq_10s,
                    "seq_len_20s": seq_20s,
                    "n_utterances": len(loaded_items),
                    "mean_stft_loss": round(statistics.mean(stft_vals), 4),
                    "mean_mel_l1": round(statistics.mean(mel_vals), 4),
                    "mean_wer": round(statistics.mean(wer_vals), 4) if wer_vals else None,
                    "mean_spk_cosine": round(statistics.mean(spk_vals), 4) if spk_vals else None,
                    "median_encode_rtf": round(statistics.median(enc_rtfs), 5),
                    "median_decode_rtf": round(statistics.median(dec_rtfs), 5),
                }
            )

    # Save CSV, JSON, Markdown report, and human MOS rating sheet.
    summary_csv = out_root / "bakeoff_summary.csv"
    fieldnames = list(summaries[0].keys())
    with summary_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(summaries)

    (out_root / "bakeoff_results.json").write_text(
        json.dumps({"seed": seed, "results": summaries}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_root / "bakeoff_report.md").write_text(
        _format_report_markdown(summaries),
        encoding="utf-8",
    )

    sheet_path = pack_dir / "listening_rating_sheet.csv"
    with sheet_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "pair_id",
                "codec_setting",
                "utterance_id",
                "speaker_id",
                "duration_sec",
                "orig_wav",
                "recon_wav",
                "transcript",
                "naturalness_1_to_5",
                "intelligibility_1_to_5",
                "speaker_match_1_to_5",
                "notes",
            ]
        )
        w.writerows(listening_rows)

    return {
        "n_utterances": len(loaded_items),
        "n_settings": len(summaries),
        "listening_pairs_written": len(listening_rows),
        "summary_csv": str(summary_csv),
        "report_md": str(out_root / "bakeoff_report.md"),
        "listening_sheet": str(sheet_path),
        "results": summaries,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 3a Neural Codec Bake-Off on Hindi val/test")
    parser.add_argument("--val-manifest", default="indic-tts/data/processed/hi/val.jsonl")
    parser.add_argument("--test-manifest", default="indic-tts/data/processed/hi/test.jsonl")
    parser.add_argument("--codecs", default=DEFAULT_CODEC_SPECS, help="Comma-separated codec[:K]")
    parser.add_argument("--out-dir", "--out_dir", dest="out_dir", default="indic-tts/data/bakeoff")
    parser.add_argument("--num-utterances", type=int, default=200)
    parser.add_argument("--listening-count", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--smoke", action="store_true", help="Quick 10-utterance smoke run")
    parser.add_argument("--no-asr", action="store_true")
    parser.add_argument("--no-spk", action="store_true")
    args = parser.parse_args(argv)

    limit = 10 if args.smoke else args.num_utterances
    listen_n = min(args.listening_count, limit)

    rows = load_manifest_rows([args.val_manifest, args.test_manifest])
    sampled = sample_speaker_diverse_utterances(rows, limit=limit, seed=args.seed)

    codec_objs = [
        build_codec(name, num_codebooks=k, device=args.device)
        for name, k in parse_codec_specs(args.codecs)
    ]

    asr_fn = None if args.no_asr else WhisperTranscriber(model_size="small", device=args.device if args.device.startswith("cuda") else "cpu")
    speaker_fn = None if args.no_spk else OpenSpeakerEmbedder(device=args.device)

    summary = run_codec_bakeoff(
        utterances=sampled,
        codecs=codec_objs,
        out_dir=args.out_dir,
        listening_count=listen_n,
        asr_fn=asr_fn,
        speaker_fn=speaker_fn,
        device=args.device,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
