"""CLI entrypoint for Phase 4 IndicVoice training (`--smoke`, `--resume auto`, GPU/CPU)."""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import List, Optional

import numpy as np
import torch
import yaml

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.frontend.config import FrontendConfig  # noqa: E402
from indic_tts.frontend.tokenizer import GraphemeTokenizer  # noqa: E402
from indic_tts.model.indic_voice import IndicVoiceModel, ModelConfig  # noqa: E402
from indic_tts.train.dataset import TokenizedTTSDataset  # noqa: E402
from indic_tts.train.trainer import IndicVoiceTrainer, TrainConfig  # noqa: E402


def _set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Train IndicVoice masked discrete-diffusion model")
    parser.add_argument("--config", default="indic-tts/configs/small.yaml")
    parser.add_argument("--runtime-config", default="indic-tts/configs/gpu_16gb.yaml")
    parser.add_argument("--tokens-dir", default="indic-tts/data/tokens/hi")
    parser.add_argument("--run-dir", default="indic-tts/checkpoints/small_hi")
    parser.add_argument("--resume", choices=["auto", "none"], default="auto")
    parser.add_argument("--smoke", action="store_true", help="50-step tiny-subset smoke run (<10 min)")
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--skip-audio-samples", action="store_true")
    args = parser.parse_args(argv)

    raw_cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    rt_cfg = (
        yaml.safe_load(Path(args.runtime_config).read_text(encoding="utf-8"))
        if args.runtime_config and Path(args.runtime_config).exists()
        else {}
    )

    seed = int(raw_cfg.get("seed", rt_cfg.get("runtime", {}).get("seed", 42)))
    _set_seed(seed)

    frontend_path = Path(raw_cfg.get("frontend_config", "indic-tts/configs/frontend.yaml"))
    if not frontend_path.is_absolute() and not frontend_path.exists():
        frontend_path = (_INDIC_ROOT.parent / frontend_path).resolve()
    fe_cfg = FrontendConfig.from_yaml(frontend_path)
    tokenizer = GraphemeTokenizer.from_config(fe_cfg)

    model_cfg = ModelConfig.from_yaml(args.config, text_vocab_size=tokenizer.vocab_size)
    model = IndicVoiceModel(model_cfg)

    t_sec = raw_cfg.get("training", {})
    p_sec = raw_cfg.get("prompt", {})
    rt_mem = rt_cfg.get("memory_16gb", {})
    rt_run = rt_cfg.get("runtime", {})
    rt_ckpt = rt_cfg.get("checkpointing", {})
    rt_smoke = rt_cfg.get("smoke", {})

    train_cfg = TrainConfig(
        seed=seed,
        precision=str(t_sec.get("precision", rt_run.get("precision", "auto"))),
        max_steps=int(args.max_steps or t_sec.get("max_steps", 100000)),
        micro_batch_size=int(t_sec.get("micro_batch_size", rt_mem.get("micro_batch_size", 8))),
        grad_accum_steps=int(t_sec.get("grad_accum_steps", rt_mem.get("grad_accum_steps", 4))),
        learning_rate=float(t_sec.get("learning_rate", 3.0e-4)),
        min_lr=float(t_sec.get("min_lr", 3.0e-5)),
        warmup_steps=int(t_sec.get("warmup_steps", 2000)),
        weight_decay=float(t_sec.get("weight_decay", 0.05)),
        betas=tuple(float(x) for x in t_sec.get("betas", [0.9, 0.95])),  # type: ignore[arg-type]
        grad_clip_norm=float(t_sec.get("grad_clip_norm", 1.0)),
        ema_decay=float(t_sec.get("ema_decay", 0.999)),
        max_audio_seconds=float(t_sec.get("max_audio_seconds", rt_mem.get("max_audio_seconds", 20.0))),
        min_prompt_seconds=float(p_sec.get("min_seconds", 3.0)),
        max_prompt_seconds=float(p_sec.get("max_seconds", 10.0)),
        cfg_text_drop_prob=float(t_sec.get("cfg_text_drop_prob", 0.1)),
        cfg_prompt_drop_prob=float(t_sec.get("cfg_prompt_drop_prob", 0.1)),
        codebook_weights=t_sec.get("codebook_weights"),
        duration_loss_weight=float(t_sec.get("duration_loss_weight", 0.1)),
        language_balance_alpha=float(t_sec.get("language_balance_alpha", 0.5)),
        val_every_steps=int(rt_smoke.get("eval_every_steps", 25) if args.smoke else t_sec.get("val_every_steps", 1000)),
        sample_every_steps=int(t_sec.get("sample_every_steps", 5000)),
        save_every_minutes=float(t_sec.get("save_every_minutes", rt_ckpt.get("save_every_minutes", 15.0))),
        keep_last_n=int(t_sec.get("keep_last_n", rt_ckpt.get("keep_last_n", 3))),
        smoke_steps=int(t_sec.get("smoke_steps", rt_smoke.get("steps", 50))),
        smoke_max_samples=int(t_sec.get("smoke_max_samples", rt_smoke.get("max_samples", 64))),
        num_workers=int(rt_run.get("num_workers", 0)),
        pin_memory=bool(rt_run.get("pin_memory", False)) and args.device.startswith("cuda"),
    )

    tokens_root = Path(args.tokens_dir)
    max_samples = train_cfg.smoke_max_samples if args.smoke else None

    train_ds = TokenizedTTSDataset(
        manifest_path=tokens_root / "train_tokens.jsonl",
        tokens_dir=tokens_root,
        tokenizer=tokenizer,
        frame_rate_hz=model_cfg.frame_rate_hz,
        min_prompt_sec=train_cfg.min_prompt_seconds,
        max_prompt_sec=train_cfg.max_prompt_seconds,
        max_audio_sec=train_cfg.max_audio_seconds,
        seed=seed,
        max_samples=max_samples,
    )
    val_manifest = tokens_root / "val_tokens.jsonl"
    val_ds = (
        TokenizedTTSDataset(
            manifest_path=val_manifest,
            tokens_dir=tokens_root,
            tokenizer=tokenizer,
            frame_rate_hz=model_cfg.frame_rate_hz,
            min_prompt_sec=train_cfg.min_prompt_seconds,
            max_prompt_sec=train_cfg.max_prompt_seconds,
            max_audio_sec=train_cfg.max_audio_seconds,
            seed=seed,
            max_samples=16 if args.smoke else None,
        )
        if val_manifest.exists()
        else None
    )

    sample_decode_fn = None
    if not args.skip_audio_samples and not args.smoke:
        try:
            from indic_tts.audio.codec import build_codec

            codec_name = str(raw_cfg.get("codec", {}).get("name", "mimi"))
            codec = build_codec(codec_name, num_codebooks=model_cfg.num_codebooks, device=args.device)
            sample_decode_fn = codec.decode
        except Exception:
            sample_decode_fn = None

    resume_hint = (
        f"python indic-tts/scripts/train.py --config {args.config} --runtime-config {args.runtime_config} "
        f"--tokens-dir {args.tokens_dir} --run-dir {args.run_dir} --resume auto"
    )
    trainer = IndicVoiceTrainer(
        model=model,
        train_ds=train_ds,
        val_ds=val_ds,
        tokenizer=tokenizer,
        train_cfg=train_cfg,
        run_dir=args.run_dir,
        device=torch.device(args.device),
        resume_cmd_hint=resume_hint,
        sample_codec_decode_fn=sample_decode_fn,
        val_fixed_sentences=raw_cfg.get("val_fixed_sentences"),
    )

    print(
        f"IndicVoiceModel params={model.count_parameters():,} | device={args.device} | precision={train_cfg.precision}"
    )
    summary = trainer.train(smoke=args.smoke, resume=args.resume)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
