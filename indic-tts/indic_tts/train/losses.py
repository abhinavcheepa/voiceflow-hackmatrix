"""Cosine masking schedule, full-codebook masking, CFG dropout, and weighted CE loss."""

from __future__ import annotations

import math
from typing import Dict, Optional, Sequence, Tuple

import torch
import torch.nn.functional as F


def sample_cosine_mask_ratios(
    batch_size: int,
    device: torch.device,
    min_ratio: float = 0.05,
    generator: Optional[torch.Generator] = None,
) -> torch.Tensor:
    """Sample cosine masking ratios ``cos(u * pi / 2)`` for ``u ~ Uniform(0, 1)``."""
    u = torch.rand((batch_size,), device=device, generator=generator)
    return torch.cos(u * (math.pi * 0.5)).clamp(min=min_ratio, max=1.0)


def apply_full_codebook_mask(
    target_tokens: torch.Tensor,
    target_mask: torch.Tensor,
    mask_token_id: int,
    mask_ratios: Optional[torch.Tensor] = None,
    generator: Optional[torch.Generator] = None,
) -> Tuple[torch.Tensor, torch.Tensor]:
    """Randomly mask frame positions across ALL ``K`` codebooks simultaneously.

    Args:
        target_tokens: ``[B, K, T]`` clean discrete codebook tokens.
        target_mask: ``[B, T]`` boolean validity mask (``False`` on padding).
        mask_token_id: Token ID representing ``[MASK]`` in codebook embedding table.
        mask_ratios: Optional ``[B]`` float tensor in ``(0, 1]``.
    Returns:
        ``(masked_tokens [B, K, T], masked_bool [B, T])`` where ``masked_bool`` is
        ``True`` only at masked valid frames.
    """
    b, _k, t_len = target_tokens.shape
    device = target_tokens.device
    if mask_ratios is None:
        mask_ratios = sample_cosine_mask_ratios(b, device=device, generator=generator)

    # Sample uniform scores on valid positions and pick top-m frames per sequence cleanly.
    scores = torch.rand((b, t_len), device=device, generator=generator)
    scores = scores.masked_fill(~target_mask.bool(), 2.0)  # never pick padding

    masked_bool = torch.zeros((b, t_len), device=device, dtype=torch.bool)
    for i in range(b):
        n_valid = int(target_mask[i].sum().item())
        if n_valid <= 0:
            continue
        n_mask = max(1, min(n_valid, int(round(float(mask_ratios[i].item()) * n_valid))))
        idx = torch.topk(scores[i], k=n_mask, largest=False).indices
        masked_bool[i, idx] = True

    masked_tokens = target_tokens.clone()
    masked_tokens.masked_fill_(masked_bool.unsqueeze(1).expand_as(masked_tokens), int(mask_token_id))
    return masked_tokens, masked_bool


def apply_cfg_dropout(
    text_ids: torch.Tensor,
    text_mask: torch.Tensor,
    prompt_tokens: torch.Tensor,
    prompt_mask: torch.Tensor,
    unk_token_id: int,
    text_drop_prob: float = 0.1,
    prompt_drop_prob: float = 0.1,
    text_pad_id: int = 0,
    audio_pad_id: int = 2049,
) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Randomly drop text and/or acoustic prompt conditioning during training for CFG."""
    b = text_ids.shape[0]
    device = text_ids.device

    out_text = text_ids.clone()
    out_text_mask = text_mask.clone()
    out_prompt = prompt_tokens.clone()
    out_prompt_mask = prompt_mask.clone()

    if text_drop_prob > 0:
        drop_t = torch.rand((b,), device=device) < text_drop_prob
        if drop_t.any():
            # Replace dropped text sequences with a single <unk> carrier so attention stays well-formed.
            out_text[drop_t] = text_pad_id
            out_text[drop_t, 0] = unk_token_id
            out_text_mask[drop_t] = False
            out_text_mask[drop_t, 0] = True

    if prompt_drop_prob > 0 and prompt_tokens.shape[-1] > 0:
        drop_p = torch.rand((b,), device=device) < prompt_drop_prob
        if drop_p.any():
            out_prompt[drop_p] = audio_pad_id
            out_prompt_mask[drop_p] = False

    return out_text, out_text_mask, out_prompt, out_prompt_mask


def compute_masked_tts_loss(
    logits: torch.Tensor,
    clean_target_tokens: torch.Tensor,
    masked_bool: torch.Tensor,
    pred_frames: torch.Tensor,
    true_frames: torch.Tensor,
    codebook_weights: Optional[Sequence[float]] = None,
    duration_loss_weight: float = 0.1,
) -> Tuple[torch.Tensor, Dict[str, float]]:
    """Compute weighted cross-entropy on masked target frames + smooth-L1 duration loss."""
    b, k, t_len, vocab_sz = logits.shape
    mask_flat = masked_bool.view(-1)
    n_masked = int(mask_flat.sum().item())

    if codebook_weights is None:
        weights = [1.0] * k
    else:
        if len(codebook_weights) != k:
            raise ValueError(f"Expected {k} codebook weights, got {len(codebook_weights)}")
        weights = [float(w) for w in codebook_weights]
    norm_factor = sum(weights) if sum(weights) > 0 else 1.0

    ce_total = logits.new_zeros(())
    total_correct = 0
    coarse_correct = 0

    if n_masked > 0:
        for cb_idx in range(k):
            cb_logits = logits[:, cb_idx, :, :].reshape(b * t_len, vocab_sz)[mask_flat]
            cb_targets = clean_target_tokens[:, cb_idx, :].reshape(b * t_len)[mask_flat].long()
            cb_ce = F.cross_entropy(cb_logits, cb_targets)
            ce_total = ce_total + cb_ce * (weights[cb_idx] / norm_factor)

            preds = cb_logits.argmax(dim=-1)
            hits = int((preds == cb_targets).sum().item())
            total_correct += hits
            if cb_idx == 0:
                coarse_correct = hits

    dur_loss = F.smooth_l1_loss(pred_frames.float(), true_frames.float())
    total_loss = ce_total + float(duration_loss_weight) * dur_loss

    denom_all = max(1, n_masked * k)
    denom_coarse = max(1, n_masked)
    metrics = {
        "loss": float(total_loss.detach().item()),
        "ce_loss": float(ce_total.detach().item()),
        "dur_loss": float(dur_loss.detach().item()),
        "masked_acc": float(total_correct) / float(denom_all),
        "coarse_acc": float(coarse_correct) / float(denom_coarse),
        "n_masked_frames": n_masked,
    }
    return total_loss, metrics

