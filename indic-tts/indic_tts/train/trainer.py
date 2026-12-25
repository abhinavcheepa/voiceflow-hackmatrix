"""IndicVoice Phase 4 training loop with precision:auto, EMA, 15m/val checkpoints & resume."""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from indic_tts.frontend.tokenizer import GraphemeTokenizer
from indic_tts.model.indic_voice import IndicVoiceModel

from .dataset import TokenizedTTSDataset, collate_tts_batch, make_language_balanced_sampler
from .ema import ModelEMA
from .losses import (
    apply_cfg_dropout,
    apply_full_codebook_mask,
    compute_masked_tts_loss,
)

_CKPT_STEP_RE = re.compile(r"^ckpt_step_(\d+)\.pt$")


@dataclass
class TrainConfig:
    """Validated Phase 4 training & runtime hyperparameters."""

    seed: int = 42
    precision: str = "auto"
    max_steps: int = 100000
    micro_batch_size: int = 8
    grad_accum_steps: int = 4
    learning_rate: float = 3.0e-4
    min_lr: float = 3.0e-5
    warmup_steps: int = 2000
    weight_decay: float = 0.05
    betas: Tuple[float, float] = (0.9, 0.95)
    grad_clip_norm: float = 1.0
    ema_decay: float = 0.999
    max_audio_seconds: float = 20.0
    min_prompt_seconds: float = 3.0
    max_prompt_seconds: float = 10.0
    cfg_text_drop_prob: float = 0.1
    cfg_prompt_drop_prob: float = 0.1
    codebook_weights: Optional[List[float]] = None
    duration_loss_weight: float = 0.1
    language_balance_alpha: float = 0.5
    val_every_steps: int = 1000
    sample_every_steps: int = 5000
    save_every_minutes: float = 15.0
    keep_last_n: int = 3
    smoke_steps: int = 50
    smoke_max_samples: int = 64
    num_workers: int = 0
    pin_memory: bool = False


def resolve_precision(
    precision: str,
    device: torch.device,
    bf16_supported: Optional[bool] = None,
) -> Tuple[Optional[torch.dtype], bool]:
    """Resolve runtime autocast dtype and GradScaler usage cleanly for CUDA T4/P100/L4 & CPU.

    - ``auto`` on CUDA: chooses ``bfloat16`` without GradScaler if hardware supports bf16,
      otherwise ``float16`` with ``GradScaler`` (for T4 / P100).
    - CPU: disables CUDA autocast and GradScaler cleanly.
    """
    mode = precision.strip().lower()
    if device.type != "cuda":
        return None, False

    if bf16_supported is None:
        bf16_supported = bool(torch.cuda.is_available() and torch.cuda.is_bf16_supported())

    if mode == "auto":
        return (torch.bfloat16, False) if bf16_supported else (torch.float16, True)
    if mode == "bf16":
        return torch.bfloat16, False
    if mode == "fp16":
        return torch.float16, True
    if mode == "fp32":
        return None, False
    raise ValueError(f"Unknown precision mode '{precision}'")


def find_latest_checkpoint(run_dir: str | Path) -> Optional[Path]:
    """Return newest checkpoint in ``run_dir`` prioritizing highest ``ckpt_step_*.pt``."""
    root = Path(run_dir)
    if not root.exists():
        return None

    numbered: List[Tuple[int, Path]] = []
    for p in root.iterdir():
        m = _CKPT_STEP_RE.match(p.name)
        if m and p.is_file():
            numbered.append((int(m.group(1)), p))
    if numbered:
        numbered.sort(key=lambda pair: pair[0], reverse=True)
        return numbered[0][1]

    latest = root / "latest.pt"
    return latest if latest.exists() else None


def prune_step_checkpoints(run_dir: Path, keep_last_n: int = 3) -> List[Path]:
    """Delete older ``ckpt_step_*.pt`` files beyond the newest ``keep_last_n``, leaving ``best.pt``."""
    if keep_last_n < 1:
        return []
    numbered: List[Tuple[int, Path]] = []
    for p in run_dir.iterdir():
        m = _CKPT_STEP_RE.match(p.name)
        if m and p.is_file():
            numbered.append((int(m.group(1)), p))
    numbered.sort(key=lambda pair: pair[0], reverse=True)
    removed: List[Path] = []
    for _step, path in numbered[keep_last_n:]:
        path.unlink(missing_ok=True)
        removed.append(path)
    return removed


def compute_lr_multiplier(step: int, warmup_steps: int, max_steps: int, min_lr_ratio: float) -> float:
    """Linear warmup followed by cosine decay down to ``min_lr_ratio``."""
    if max_steps <= 0:
        return 1.0
    if warmup_steps > 0 and step < warmup_steps:
        return max(1e-6, float(step + 1) / float(warmup_steps))
    progress = min(1.0, max(0.0, float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))))
    cosine = 0.5 * (1.0 + math.cos(math.pi * progress))
    return min_lr_ratio + (1.0 - min_lr_ratio) * cosine


class _CosineLRSchedule:
    """Picklable LR lambda callable for LambdaLR."""

    def __init__(self, warmup_steps: int, max_steps: int, min_lr_ratio: float) -> None:
        self.warmup_steps = warmup_steps
        self.max_steps = max_steps
        self.min_lr_ratio = min_lr_ratio

    def __call__(self, step: int) -> float:
        return compute_lr_multiplier(step, self.warmup_steps, self.max_steps, self.min_lr_ratio)


def _create_tb_writer(log_dir: Path):
    try:
        from torch.utils.tensorboard import SummaryWriter

        return SummaryWriter(log_dir=str(log_dir))
    except Exception:
        return None


def _quick_greedy_unmask(
    model: IndicVoiceModel,
    text_ids: torch.Tensor,
    text_mask: torch.Tensor,
    prompt_tokens: torch.Tensor,
    prompt_mask: torch.Tensor,
    steps: int = 8,
    speed: float = 1.0,
) -> torch.Tensor:
    """Fast confidence-based iterative unmasking preview for fixed validation WAVs."""
    cfg = model.config
    pred_frames = model.predict_duration(text_ids, text_mask, prompt_tokens, prompt_mask, speed=speed)
    t_tgt = max(4, min(cfg.max_seq_len - text_ids.shape[1] - prompt_tokens.shape[-1], int(round(float(pred_frames[0].item())))))
    k = cfg.num_codebooks
    device = text_ids.device

    canvas = torch.full((1, k, t_tgt), cfg.mask_token_id, dtype=torch.long, device=device)
    target_mask = torch.ones((1, t_tgt), dtype=torch.bool, device=device)
    masked_pos = torch.ones((1, t_tgt), dtype=torch.bool, device=device)

    for s in range(steps):
        out = model(text_ids, text_mask, prompt_tokens, prompt_mask, canvas, target_mask)
        probs = torch.softmax(out["logits"][0], dim=-1)  # [K, T_tgt, V]
        max_probs, pred_ids = probs.max(dim=-1)  # [K, T_tgt]
        # Frame confidence = mean coarse-weighted probability across codebooks
        frame_conf = max_probs.mean(dim=0)  # [T_tgt]

        ratio_next = math.cos(((s + 1) / float(steps)) * math.pi * 0.5)
        n_keep = t_tgt if s == steps - 1 else max(1, t_tgt - int(round(ratio_next * t_tgt)))

        # Fill all currently masked tokens with predictions, then re-mask lowest-confidence ones if s < last
        canvas = torch.where(masked_pos.unsqueeze(1).expand_as(canvas), pred_ids.unsqueeze(0), canvas)
        if s < steps - 1 and n_keep < t_tgt:
            n_remask = t_tgt - n_keep
            low_idx = torch.topk(frame_conf, k=n_remask, largest=False).indices
            new_mask = torch.zeros((1, t_tgt), dtype=torch.bool, device=device)
            new_mask[0, low_idx] = True
            canvas.masked_fill_(new_mask.unsqueeze(1).expand_as(canvas), cfg.mask_token_id)
            masked_pos = new_mask
        else:
            break
    return canvas[0]


class IndicVoiceTrainer:
    """Config-driven trainer with EMA, time/val checkpointing, auto-resume, and val synthesis."""

    def __init__(
        self,
        model: IndicVoiceModel,
        train_ds: TokenizedTTSDataset,
        val_ds: Optional[TokenizedTTSDataset],
        tokenizer: GraphemeTokenizer,
        train_cfg: TrainConfig,
        run_dir: str | Path,
        device: Optional[torch.device] = None,
        resume_cmd_hint: Optional[str] = None,
        sample_codec_decode_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
        val_fixed_sentences: Optional[Dict[str, List[str]]] = None,
    ) -> None:
        self.device = device or torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model = model.to(self.device)
        self.train_ds = train_ds
        self.val_ds = val_ds
        self.tokenizer = tokenizer
        self.cfg = train_cfg
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.resume_cmd_hint = resume_cmd_hint or (
            f"python indic-tts/scripts/train.py --run-dir {self.run_dir} --resume auto"
        )
        self.sample_codec_decode_fn = sample_codec_decode_fn
        self.val_fixed_sentences = val_fixed_sentences or {}

        self.autocast_dtype, use_scaler = resolve_precision(self.cfg.precision, self.device)
        self.scaler = torch.amp.GradScaler("cuda", enabled=use_scaler)
        self.ema = ModelEMA(self.model, decay=self.cfg.ema_decay)

        self.optimizer = torch.optim.AdamW(
            self.model.parameters(),
            lr=self.cfg.learning_rate,
            betas=tuple(self.cfg.betas),
            weight_decay=self.cfg.weight_decay,
        )
        min_ratio = self.cfg.min_lr / max(1e-12, self.cfg.learning_rate)
        self.scheduler = torch.optim.lr_scheduler.LambdaLR(
            self.optimizer,
            lr_lambda=_CosineLRSchedule(self.cfg.warmup_steps, self.cfg.max_steps, min_ratio),
        )

        self.global_step = 0
        self.best_val_loss = float("inf")
        self.tb_writer = _create_tb_writer(self.run_dir / "tb_logs")
        self.metrics_jsonl = self.run_dir / "metrics.jsonl"

    def _make_loader(self, ds: TokenizedTTSDataset, balanced: bool) -> DataLoader:
        sampler = (
            make_language_balanced_sampler(ds, alpha=self.cfg.language_balance_alpha, seed=self.cfg.seed)
            if balanced
            else None
        )
        collate_fn = partial(
            collate_tts_batch,
            text_pad_id=self.tokenizer.pad_id,
            audio_pad_id=self.model.config.pad_token_id,
        )
        return DataLoader(
            ds,
            batch_size=self.cfg.micro_batch_size,
            sampler=sampler,
            shuffle=False if sampler is not None else False,
            collate_fn=collate_fn,
            num_workers=self.cfg.num_workers,
            pin_memory=self.cfg.pin_memory,
        )

    def _log_scalars(self, tag: str, values: Dict[str, float], step: int) -> None:
        record = {"step": step, "split": tag, **{k: round(float(v), 6) for k, v in values.items()}}
        with self.metrics_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        if self.tb_writer is not None:
            for k, v in values.items():
                self.tb_writer.add_scalar(f"{tag}/{k}", float(v), step)
            self.tb_writer.flush()

    def save_checkpoint(self, is_best: bool = False) -> Path:
        """Atomically save checkpoint, prune old step files (keep last 3 + best), and print resume command."""
        ckpt_path = self.run_dir / f"ckpt_step_{self.global_step:07d}.pt"
        tmp_path = ckpt_path.with_suffix(".tmp.pt")
        payload = {
            "global_step": self.global_step,
            "best_val_loss": self.best_val_loss,
            "model_config": self.model.config.to_dict(),
            "model_state": self.model.state_dict(),
            "ema_state": self.ema.state_dict(),
            "optimizer_state": self.optimizer.state_dict(),
            "scheduler_state": self.scheduler.state_dict(),
            "scaler_state": self.scaler.state_dict() if self.scaler.is_enabled() else None,
        }
        torch.save(payload, tmp_path)
        os.replace(tmp_path, ckpt_path)

        latest_path = self.run_dir / "latest.pt"
        latest_tmp = latest_path.with_suffix(".tmp.pt")
        torch.save(payload, latest_tmp)
        os.replace(latest_tmp, latest_path)

        if is_best:
            best_path = self.run_dir / "best.pt"
            best_tmp = best_path.with_suffix(".tmp.pt")
            torch.save(payload, best_tmp)
            os.replace(best_tmp, best_path)

        prune_step_checkpoints(self.run_dir, keep_last_n=self.cfg.keep_last_n)
        return ckpt_path

    def load_checkpoint(self, ckpt_path: Path) -> int:
        """Restore training state from checkpoint and return resumed step."""
        payload = torch.load(ckpt_path, map_location=self.device, weights_only=False)
        self.model.load_state_dict(payload["model_state"])
        if payload.get("ema_state"):
            self.ema.load_state_dict(payload["ema_state"], device=self.device)
        if payload.get("optimizer_state"):
            self.optimizer.load_state_dict(payload["optimizer_state"])
        if payload.get("scheduler_state"):
            self.scheduler.load_state_dict(payload["scheduler_state"])
        if payload.get("scaler_state") and self.scaler.is_enabled():
            self.scaler.load_state_dict(payload["scaler_state"])
        self.global_step = int(payload.get("global_step", 0))
        self.best_val_loss = float(payload.get("best_val_loss", float("inf")))
        return self.global_step

    @torch.no_grad()
    def validate(self, max_batches: int = 25) -> Dict[str, float]:
        """Compute validation loss & per-language masked-token accuracy under EMA weights."""
        if self.val_ds is None:
            return {}
        loader = self._make_loader(self.val_ds, balanced=False)
        self.model.eval()
        total_loss = 0.0
        n_batches = 0
        lang_correct: Dict[str, int] = {}
        lang_total: Dict[str, int] = {}

        # Fixed deterministic seed during validation so mask comparison across checkpoints stays steady.
        val_gen = torch.Generator(device=self.device)
        val_gen.manual_seed(self.cfg.seed)

        with self.ema.apply_shadow(self.model):
            for b_idx, batch in enumerate(loader):
                if b_idx >= max_batches:
                    break
                text_ids = batch["text_ids"].to(self.device)
                text_mask = batch["text_mask"].to(self.device)
                prompt_tokens = batch["prompt_tokens"].to(self.device)
                prompt_mask = batch["prompt_mask"].to(self.device)
                clean_target = batch["target_tokens"].to(self.device)
                target_mask = batch["target_mask"].to(self.device)
                true_frames = batch["true_frames"].to(self.device)

                masked_target, masked_bool = apply_full_codebook_mask(
                    clean_target,
                    target_mask,
                    mask_token_id=self.model.config.mask_token_id,
                    generator=val_gen,
                )
                with torch.amp.autocast(
                    device_type=self.device.type,
                    dtype=self.autocast_dtype,
                    enabled=self.autocast_dtype is not None,
                ):
                    out = self.model(text_ids, text_mask, prompt_tokens, prompt_mask, masked_target, target_mask)
                    loss, _ = compute_masked_tts_loss(
                        out["logits"],
                        clean_target,
                        masked_bool,
                        out["pred_frames"],
                        true_frames,
                        codebook_weights=self.cfg.codebook_weights,
                        duration_loss_weight=self.cfg.duration_loss_weight,
                    )

                total_loss += float(loss.item())
                n_batches += 1

                preds = out["logits"].argmax(dim=-1)  # [B, K, T]
                for i, lang in enumerate(batch["languages"]):
                    m_i = masked_bool[i]
                    n_m = int(m_i.sum().item())
                    if n_m == 0:
                        continue
                    hits = int((preds[i, :, m_i] == clean_target[i, :, m_i]).sum().item())
                    lang_correct[lang] = lang_correct.get(lang, 0) + hits
                    lang_total[lang] = lang_total.get(lang, 0) + n_m * self.model.config.num_codebooks

        self.model.train()
        metrics: Dict[str, float] = {
            "val_loss": total_loss / max(1, n_batches),
        }
        all_hits = sum(lang_correct.values())
        all_tot = sum(lang_total.values())
        metrics["masked_acc_overall"] = all_hits / max(1, all_tot)
        for lang in sorted(lang_total):
            metrics[f"masked_acc_{lang}"] = lang_correct[lang] / max(1, lang_total[lang])
        return metrics

    @torch.no_grad()
    def synthesize_val_samples(self) -> List[Path]:
        """Generate up to 5 fixed sentences per language with fixed prompts and save WAVs."""
        if self.sample_codec_decode_fn is None or self.val_ds is None or not self.val_fixed_sentences:
            return []

        import soundfile as sf

        sample_dir = self.run_dir / "val_samples" / f"step_{self.global_step:07d}"
        sample_dir.mkdir(parents=True, exist_ok=True)
        saved: List[Path] = []

        # Pick first validation item per language cleanly as fixed reference prompt
        prompt_by_lang: Dict[str, torch.Tensor] = {}
        for idx, row in enumerate(self.val_ds.rows):
            lang = str(row.get("language") or "hi")
            if lang not in prompt_by_lang:
                prompt_by_lang[lang] = self.val_ds[idx]["prompt_tokens"].unsqueeze(0).to(self.device)

        self.model.eval()
        with self.ema.apply_shadow(self.model):
            for lang, sentences in self.val_fixed_sentences.items():
                if lang not in prompt_by_lang:
                    continue
                prompt_tok = prompt_by_lang[lang]
                prompt_mask = torch.ones((1, prompt_tok.shape[-1]), dtype=torch.bool, device=self.device)
                for s_idx, text in enumerate(sentences[:5]):
                    text_ids_list = self.tokenizer.encode(
                        text, language=lang, normalize=True, add_bos=False, add_eos=True, add_lang_token=True
                    )
                    text_ids = torch.tensor([text_ids_list], dtype=torch.long, device=self.device)
                    text_mask = torch.ones_like(text_ids, dtype=torch.bool)
                    codes = _quick_greedy_unmask(self.model, text_ids, text_mask, prompt_tok, prompt_mask, steps=8)
                    wav = self.sample_codec_decode_fn(codes.detach().cpu().numpy())
                    out_wav = sample_dir / f"{lang}_{s_idx:02d}.wav"
                    sf.write(str(out_wav), np.asarray(wav, dtype=np.float32), 24000, subtype="PCM_16")
                    saved.append(out_wav)
        self.model.train()
        return saved

    def train(self, smoke: bool = False, resume: str = "auto") -> Dict[str, Any]:
        """Run full or smoke training loop, saving time/val checkpoints and returning summary."""
        target_steps = min(self.cfg.max_steps, self.cfg.smoke_steps) if smoke else self.cfg.max_steps
        if resume == "auto":
            found = find_latest_checkpoint(self.run_dir)
            if found is not None:
                resumed_step = self.load_checkpoint(found)
                print(f"Resumed checkpoint {found} at global_step={resumed_step}")

        train_loader = self._make_loader(self.train_ds, balanced=True)
        data_iter = iter(train_loader)
        last_ckpt_time = time.monotonic()
        save_interval_sec = max(1.0, float(self.cfg.save_every_minutes) * 60.0)

        self.model.train()
        step_losses: List[float] = []
        last_val_metrics: Dict[str, float] = {}

        while self.global_step < target_steps:
            self.optimizer.zero_grad(set_to_none=True)
            accum_loss = 0.0
            accum_acc = 0.0

            for _ in range(self.cfg.grad_accum_steps):
                try:
                    batch = next(data_iter)
                except StopIteration:
                    data_iter = iter(train_loader)
                    batch = next(data_iter)

                text_ids = batch["text_ids"].to(self.device)
                text_mask = batch["text_mask"].to(self.device)
                prompt_tokens = batch["prompt_tokens"].to(self.device)
                prompt_mask = batch["prompt_mask"].to(self.device)
                clean_target = batch["target_tokens"].to(self.device)
                target_mask = batch["target_mask"].to(self.device)
                true_frames = batch["true_frames"].to(self.device)

                text_in, text_m_in, prompt_in, prompt_m_in = apply_cfg_dropout(
                    text_ids,
                    text_mask,
                    prompt_tokens,
                    prompt_mask,
                    unk_token_id=self.tokenizer.unk_id,
                    text_drop_prob=self.cfg.cfg_text_drop_prob,
                    prompt_drop_prob=self.cfg.cfg_prompt_drop_prob,
                    text_pad_id=self.tokenizer.pad_id,
                    audio_pad_id=self.model.config.pad_token_id,
                )
                masked_target, masked_bool = apply_full_codebook_mask(
                    clean_target,
                    target_mask,
                    mask_token_id=self.model.config.mask_token_id,
                )

                with torch.amp.autocast(
                    device_type=self.device.type,
                    dtype=self.autocast_dtype,
                    enabled=self.autocast_dtype is not None,
                ):
                    out = self.model(text_in, text_m_in, prompt_in, prompt_m_in, masked_target, target_mask)
                    loss, m = compute_masked_tts_loss(
                        out["logits"],
                        clean_target,
                        masked_bool,
                        out["pred_frames"],
                        true_frames,
                        codebook_weights=self.cfg.codebook_weights,
                        duration_loss_weight=self.cfg.duration_loss_weight,
                    )
                    scaled_loss = loss / float(self.cfg.grad_accum_steps)

                if self.scaler.is_enabled():
                    self.scaler.scale(scaled_loss).backward()
                else:
                    scaled_loss.backward()

                accum_loss += m["loss"] / float(self.cfg.grad_accum_steps)
                accum_acc += m["masked_acc"] / float(self.cfg.grad_accum_steps)

            if self.scaler.is_enabled():
                self.scaler.unscale_(self.optimizer)
            torch.nn.utils.clip_grad_norm_(self.model.parameters(), self.cfg.grad_clip_norm)

            if self.scaler.is_enabled():
                self.scaler.step(self.optimizer)
                self.scaler.update()
            else:
                self.optimizer.step()

            self.scheduler.step()
            self.ema.update(self.model)
            self.global_step += 1
            step_losses.append(accum_loss)

            lr_now = float(self.optimizer.param_groups[0]["lr"])
            if self.global_step % 10 == 0 or self.global_step == target_steps:
                self._log_scalars(
                    "train",
                    {"loss": accum_loss, "masked_acc": accum_acc, "lr": lr_now},
                    self.global_step,
                )

            did_val = False
            if self.cfg.val_every_steps > 0 and (self.global_step % self.cfg.val_every_steps == 0):
                last_val_metrics = self.validate()
                if last_val_metrics:
                    self._log_scalars("val", last_val_metrics, self.global_step)
                    is_best = last_val_metrics["val_loss"] < self.best_val_loss
                    if is_best:
                        self.best_val_loss = last_val_metrics["val_loss"]
                else:
                    is_best = False
                self.save_checkpoint(is_best=is_best)
                last_ckpt_time = time.monotonic()
                did_val = True

            if (not smoke) and self.cfg.sample_every_steps > 0 and (self.global_step % self.cfg.sample_every_steps == 0):
                self.synthesize_val_samples()

            if (not did_val) and ((time.monotonic() - last_ckpt_time) >= save_interval_sec):
                self.save_checkpoint(is_best=False)
                last_ckpt_time = time.monotonic()

        # Final save at loop completion
        final_val = self.validate() if self.val_ds is not None else {}
        if final_val:
            last_val_metrics = final_val
            self._log_scalars("val", final_val, self.global_step)
            is_best = final_val["val_loss"] < self.best_val_loss
            if is_best:
                self.best_val_loss = final_val["val_loss"]
        else:
            is_best = False
        final_ckpt = self.save_checkpoint(is_best=is_best)

        if self.tb_writer is not None:
            self.tb_writer.close()

        print(f"Saved checkpoint: {final_ckpt}")
        print(f"To continue training, run:\n  {self.resume_cmd_hint}")
        return {
            "global_step": self.global_step,
            "first_loss": step_losses[0] if step_losses else None,
            "last_loss": step_losses[-1] if step_losses else None,
            "best_val_loss": self.best_val_loss,
            "val_metrics": last_val_metrics,
            "final_checkpoint": str(final_ckpt),
        }

