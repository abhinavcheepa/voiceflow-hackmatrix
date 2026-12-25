"""Offline unit tests & 100-sample overfit smoke test for Phase 4 model & training loop."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict

import numpy as np
import pytest
import torch
import yaml

INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT))
if str(INDIC_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT / "scripts"))

import train as train_cli  # noqa: E402
from indic_tts.audio.token_io import save_shard_tokens_int16  # noqa: E402
from indic_tts.frontend.config import FrontendConfig  # noqa: E402
from indic_tts.frontend.tokenizer import GraphemeTokenizer  # noqa: E402
from indic_tts.model import IndicVoiceModel, ModelConfig  # noqa: E402
from indic_tts.train import (  # noqa: E402
    IndicVoiceTrainer,
    TokenizedTTSDataset,
    TrainConfig,
    apply_cfg_dropout,
    apply_full_codebook_mask,
    compute_lr_multiplier,
    compute_masked_tts_loss,
    find_latest_checkpoint,
    make_language_balanced_sampler,
    prune_step_checkpoints,
    resolve_precision,
)


def test_small_yaml_model_parameter_count_and_shapes() -> None:
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    cfg = ModelConfig.from_yaml(INDIC_ROOT / "configs" / "small.yaml", text_vocab_size=tok.vocab_size)
    model = IndicVoiceModel(cfg)

    n_params = model.count_parameters()
    assert 85_000_000 <= n_params <= 115_000_000, f"Unexpected param count: {n_params:,}"

    # Verify tiny forward shape + speed scaling with a smaller test model to stay instant on CPU
    tiny_cfg = ModelConfig(
        text_vocab_size=tok.vocab_size,
        num_codebooks=8,
        codebook_size=64,
        frame_rate_hz=12.5,
        d_model=64,
        n_layers=2,
        n_heads=4,
        d_ff=128,
        max_seq_len=128,
    )
    tiny = IndicVoiceModel(tiny_cfg)
    text_ids = torch.randint(1, 50, (2, 10))
    text_mask = torch.ones((2, 10), dtype=torch.bool)
    prompt = torch.randint(0, 64, (2, 8, 12))
    prompt_mask = torch.ones((2, 12), dtype=torch.bool)
    target = torch.full((2, 8, 20), tiny_cfg.mask_token_id, dtype=torch.long)
    target_mask = torch.ones((2, 20), dtype=torch.bool)

    out_1x = tiny(text_ids, text_mask, prompt, prompt_mask, target, target_mask, speed=1.0)
    out_2x = tiny(text_ids, text_mask, prompt, prompt_mask, target, target_mask, speed=2.0)

    assert tuple(out_1x["logits"].shape) == (2, 8, 20, 64)
    assert tuple(out_1x["pred_frames"].shape) == (2,)
    assert torch.allclose(out_2x["pred_frames"] * 2.0, out_1x["pred_frames"], atol=1e-4)

    # Zero-length prompt (e.g. unconditional CFG branch) must work cleanly
    empty_p = torch.zeros((2, 8, 0), dtype=torch.long)
    empty_pm = torch.zeros((2, 0), dtype=torch.bool)
    out_noprompt = tiny(text_ids, text_mask, empty_p, empty_pm, target, target_mask)
    assert tuple(out_noprompt["logits"].shape) == (2, 8, 20, 64)


def test_full_codebook_mask_cfg_dropout_and_weighted_loss() -> None:
    target = torch.randint(0, 128, (3, 8, 16))
    t_mask = torch.ones((3, 16), dtype=torch.bool)
    t_mask[2, 10:] = False  # padded tail on item 2

    masked, masked_bool = apply_full_codebook_mask(
        target,
        t_mask,
        mask_token_id=128,
        mask_ratios=torch.tensor([0.5, 1.0, 0.4]),
    )
    # Every masked position must mask ALL 8 codebooks simultaneously, never padding
    assert not masked_bool[2, 10:].any()
    for b in range(3):
        m_idx = masked_bool[b]
        assert m_idx.any()
        assert (masked[b, :, m_idx] == 128).all()
        unmasked_valid = t_mask[b] & (~m_idx)
        if unmasked_valid.any():
            assert torch.equal(masked[b, :, unmasked_valid], target[b, :, unmasked_valid])

    # Weighted CE with higher weight on coarse c0 vs fine c7
    logits = torch.zeros((3, 8, 16, 128), requires_grad=True)
    pred_dur = torch.tensor([16.0, 16.0, 10.0], requires_grad=True)
    true_dur = torch.tensor([16.0, 16.0, 10.0])
    loss, metrics = compute_masked_tts_loss(
        logits,
        target,
        masked_bool,
        pred_dur,
        true_dur,
        codebook_weights=[2.0, 1.6, 1.3, 1.1, 1.0, 0.9, 0.85, 0.8],
        duration_loss_weight=0.1,
    )
    assert loss.item() > 0.0
    assert "ce_loss" in metrics and "masked_acc" in metrics
    loss.backward()

    # CFG dropout clears text with p=1.0 and prompt with p=1.0 deterministically
    text_ids = torch.randint(5, 50, (2, 6))
    text_mask = torch.ones((2, 6), dtype=torch.bool)
    prompt = torch.randint(0, 64, (2, 8, 5))
    prompt_mask = torch.ones((2, 5), dtype=torch.bool)
    dt, dtm, dp, dpm = apply_cfg_dropout(
        text_ids,
        text_mask,
        prompt,
        prompt_mask,
        unk_token_id=3,
        text_drop_prob=1.0,
        prompt_drop_prob=1.0,
    )
    assert (dt[:, 0] == 3).all()
    assert not dtm[:, 1:].any()
    assert not dpm.any()


def test_precision_resolution_and_checkpoint_pruning(tmp_path: Path) -> None:
    assert resolve_precision("auto", torch.device("cpu")) == (None, False)
    assert resolve_precision("auto", torch.device("cuda"), bf16_supported=False) == (torch.float16, True)
    assert resolve_precision("auto", torch.device("cuda"), bf16_supported=True) == (torch.bfloat16, False)

    # Create 5 fake step checkpoints + best.pt, prune keeping last 3
    for step in (10, 20, 30, 40, 50):
        (tmp_path / f"ckpt_step_{step:07d}.pt").write_bytes(b"ckpt")
    (tmp_path / "best.pt").write_bytes(b"best")

    removed = prune_step_checkpoints(tmp_path, keep_last_n=3)
    assert len(removed) == 2
    assert (tmp_path / "best.pt").exists()
    latest = find_latest_checkpoint(tmp_path)
    assert latest is not None and latest.name == "ckpt_step_0000050.pt"

    # LR warmup + cosine decay check
    assert compute_lr_multiplier(0, warmup_steps=100, max_steps=1000, min_lr_ratio=0.1) < 0.05
    assert compute_lr_multiplier(99, warmup_steps=100, max_steps=1000, min_lr_ratio=0.1) == pytest.approx(1.0)
    assert compute_lr_multiplier(1000, warmup_steps=100, max_steps=1000, min_lr_ratio=0.1) == pytest.approx(0.1)


def _create_tokenized_fixture(
    root: Path,
    n_train: int = 100,
    n_val: int = 8,
    codebook_size: int = 64,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(42)

    def _write_split(split_name: str, count: int, spk_prefix: str) -> None:
        toks_by_key: Dict[str, np.ndarray] = {}
        rows = []
        shard_rel = f"shards/{split_name}/shard_00000.npz"
        for i in range(count):
            lang = "hi" if i % 4 != 3 else "mr"
            spk = f"{spk_prefix}_{i % 5}"
            n_frames = 18 + (i % 5) * 2
            # Repeatable deterministic speaker/pattern tokens so tiny model can overfit rapidly!
            base = (np.arange(n_frames, dtype=np.int16)[None, :] + (i % 5) * 7 + np.arange(8)[:, None] * 3) % codebook_size
            key = f"u_{i:07d}"
            toks_by_key[key] = base.astype(np.int16)
            rows.append(
                {
                    "path": f"wavs/{lang}/utt_{i}.wav",
                    "text": "नमस्ते आज मौसम अच्छा है" if lang == "hi" else "नमस्कार आज हवामान छान आहे",
                    "language": lang,
                    "speaker_id": spk,
                    "duration": round(n_frames / 12.5, 3),
                    "source": "indicvoices_r",
                    "licence": "CC-BY-4.0",
                    "quality_tier": "high",
                    "tokens_path": f"{shard_rel}#{key}",
                    "n_frames": n_frames,
                    "num_codebooks": 8,
                    "codec": "mimi",
                    "frame_rate_hz": 12.5,
                }
            )
        save_shard_tokens_int16(root / shard_rel, toks_by_key, rows)
        (root / f"{split_name}_tokens.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )

    _write_split("train", n_train, "spk_tr")
    _write_split("val", n_val, "spk_va")
    return root


def test_dataset_cross_utterance_prompt_and_language_sampler(tmp_path: Path) -> None:
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    tokens_root = _create_tokenized_fixture(tmp_path / "tok", n_train=20, n_val=4, codebook_size=64)

    ds = TokenizedTTSDataset(
        tokens_root / "train_tokens.jsonl",
        tokens_root,
        tok,
        frame_rate_hz=12.5,
        min_prompt_sec=0.5,
        max_prompt_sec=1.0,
    )
    sample = ds[0]
    assert sample["prompt_tokens"].shape[0] == 8
    assert sample["target_tokens"].shape[0] == 8

    # Minority language 'mr' (5 rows) gets higher per-item sampling weight than majority 'hi' (15 rows)
    sampler = make_language_balanced_sampler(ds, alpha=0.5, seed=42)
    weights = list(sampler.weights)
    assert weights[3] > weights[0]  # item 3 is 'mr', item 0 is 'hi'


def test_overfit_100_samples_smoke_and_resume(tmp_path: Path) -> None:
    """Smoke test: overfit 100 deterministic samples on CPU in seconds and verify resume."""
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    tokens_root = _create_tokenized_fixture(tmp_path / "tok100", n_train=100, n_val=6, codebook_size=64)

    train_ds = TokenizedTTSDataset(
        tokens_root / "train_tokens.jsonl",
        tokens_root,
        tok,
        frame_rate_hz=12.5,
        min_prompt_sec=0.5,
        max_prompt_sec=1.0,
    )
    val_ds = TokenizedTTSDataset(
        tokens_root / "val_tokens.jsonl",
        tokens_root,
        tok,
        frame_rate_hz=12.5,
        min_prompt_sec=0.5,
        max_prompt_sec=1.0,
    )

    m_cfg = ModelConfig(
        text_vocab_size=tok.vocab_size,
        num_codebooks=8,
        codebook_size=64,
        frame_rate_hz=12.5,
        d_model=128,
        n_layers=2,
        n_heads=4,
        d_ff=256,
        dropout=0.0,
        max_seq_len=128,
    )
    model = IndicVoiceModel(m_cfg)

    t_cfg = TrainConfig(
        seed=42,
        precision="auto",
        max_steps=45,
        micro_batch_size=16,
        grad_accum_steps=1,
        learning_rate=3e-3,
        min_lr=1e-4,
        warmup_steps=5,
        cfg_text_drop_prob=0.0,
        cfg_prompt_drop_prob=0.0,
        val_every_steps=15,
        save_every_minutes=15.0,
        keep_last_n=3,
    )
    run_dir = tmp_path / "run"
    trainer = IndicVoiceTrainer(
        model=model,
        train_ds=train_ds,
        val_ds=val_ds,
        tokenizer=tok,
        train_cfg=t_cfg,
        run_dir=run_dir,
        device=torch.device("cpu"),
    )

    res1 = trainer.train(smoke=False, resume="none")
    assert res1["global_step"] == 45
    assert res1["first_loss"] is not None and res1["last_loss"] is not None
    assert res1["last_loss"] < res1["first_loss"], (
        f"Expected overfitting loss drop, got {res1['first_loss']:.4f} -> {res1['last_loss']:.4f}"
    )
    assert "masked_acc_hi" in res1["val_metrics"]
    assert "masked_acc_mr" in res1["val_metrics"]
    assert (run_dir / "best.pt").exists()
    assert (run_dir / "metrics.jsonl").exists()
    # Keep last 3 step checkpoints
    step_ckpts = list(run_dir.glob("ckpt_step_*.pt"))
    assert len(step_ckpts) <= 3

    # Verify --resume auto continues cleanly to step 55
    t_cfg2 = TrainConfig(
        seed=42,
        precision="auto",
        max_steps=55,
        micro_batch_size=16,
        grad_accum_steps=1,
        learning_rate=3e-3,
        min_lr=1e-4,
        warmup_steps=5,
        val_every_steps=20,
        keep_last_n=3,
    )
    trainer2 = IndicVoiceTrainer(
        model=IndicVoiceModel(m_cfg),
        train_ds=train_ds,
        val_ds=val_ds,
        tokenizer=tok,
        train_cfg=t_cfg2,
        run_dir=run_dir,
        device=torch.device("cpu"),
    )
    res2 = trainer2.train(smoke=False, resume="auto")
    assert res2["global_step"] == 55


def test_train_cli_smoke_flag_end_to_end(tmp_path: Path) -> None:
    tokens_root = _create_tokenized_fixture(tmp_path / "tok_cli", n_train=8, n_val=2, codebook_size=64)
    tiny_yaml = tmp_path / "tiny.yaml"
    tiny_yaml.write_text(
        yaml.safe_dump(
            {
                "seed": 42,
                "frontend_config": str(INDIC_ROOT / "configs" / "frontend.yaml"),
                "model": {"d_model": 64, "n_layers": 2, "n_heads": 4, "d_ff": 128, "dropout": 0.0, "max_seq_len": 128},
                "codec": {"name": "mimi", "num_codebooks": 8, "codebook_size": 64, "frame_rate_hz": 12.5},
                "prompt": {"min_seconds": 0.5, "max_seconds": 1.0},
                "training": {
                    "micro_batch_size": 4,
                    "grad_accum_steps": 1,
                    "learning_rate": 1e-3,
                    "min_lr": 1e-4,
                    "warmup_steps": 1,
                    "smoke_steps": 3,
                    "smoke_max_samples": 8,
                },
            }
        ),
        encoding="utf-8",
    )
    run_dir = tmp_path / "cli_run"
    rc = train_cli.main(
        [
            "--config",
            str(tiny_yaml),
            "--runtime-config",
            str(INDIC_ROOT / "configs" / "gpu_16gb.yaml"),
            "--tokens-dir",
            str(tokens_root),
            "--run-dir",
            str(run_dir),
            "--resume",
            "none",
            "--smoke",
            "--device",
            "cpu",
            "--skip-audio-samples",
        ]
    )
    assert rc == 0
    assert (run_dir / "latest.pt").exists()

