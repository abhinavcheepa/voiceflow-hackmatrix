"""IndicVoice ~100M-parameter non-autoregressive masked discrete-diffusion Transformer."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F
import yaml

from .layers import RMSNorm, RotaryEmbedding, TransformerBlock


@dataclass
class ModelConfig:
    """Architecture hyperparameters loaded from ``indic-tts/configs/small.yaml``."""

    text_vocab_size: int = 512
    num_codebooks: int = 8
    codebook_size: int = 2048
    frame_rate_hz: float = 12.5
    d_model: int = 768
    n_layers: int = 12
    n_heads: int = 12
    d_ff: int = 1792
    dropout: float = 0.1
    max_seq_len: int = 1024
    rope_base: float = 10000.0
    tie_acoustic_weights: bool = False

    @property
    def mask_token_id(self) -> int:
        return self.codebook_size

    @property
    def pad_token_id(self) -> int:
        return self.codebook_size + 1

    @property
    def codebook_vocab_size(self) -> int:
        return self.codebook_size + 2  # [0..codebook_size-1] + MASK + PAD

    @classmethod
    def from_yaml(cls, path: str | Path, text_vocab_size: Optional[int] = None) -> "ModelConfig":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        m = raw.get("model", {})
        c = raw.get("codec", {})
        vocab_sz = int(text_vocab_size or m.get("text_vocab_size", 512))
        return cls(
            text_vocab_size=vocab_sz,
            num_codebooks=int(c.get("num_codebooks", 8)),
            codebook_size=int(c.get("codebook_size", 2048)),
            frame_rate_hz=float(c.get("frame_rate_hz", 12.5)),
            d_model=int(m.get("d_model", 768)),
            n_layers=int(m.get("n_layers", 12)),
            n_heads=int(m.get("n_heads", 12)),
            d_ff=int(m.get("d_ff", 1792)),
            dropout=float(m.get("dropout", 0.1)),
            max_seq_len=int(m.get("max_seq_len", 1024)),
            rope_base=float(m.get("rope_base", 10000.0)),
            tie_acoustic_weights=bool(m.get("tie_acoustic_weights", False)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text_vocab_size": self.text_vocab_size,
            "num_codebooks": self.num_codebooks,
            "codebook_size": self.codebook_size,
            "frame_rate_hz": self.frame_rate_hz,
            "d_model": self.d_model,
            "n_layers": self.n_layers,
            "n_heads": self.n_heads,
            "d_ff": self.d_ff,
            "dropout": self.dropout,
            "max_seq_len": self.max_seq_len,
            "rope_base": self.rope_base,
            "tie_acoustic_weights": self.tie_acoustic_weights,
        }


def compute_prompt_speaking_rate(
    prompt_tokens: torch.Tensor,
    prompt_mask: torch.Tensor,
    frame_rate_hz: float = 12.5,
) -> torch.Tensor:
    """Estimate acoustic transition rate (coarse-code changes/sec) without external alignment."""
    b, _k, t_p = prompt_tokens.shape
    if t_p < 2:
        return torch.full((b, 1), frame_rate_hz * 0.5, device=prompt_tokens.device, dtype=torch.float32)

    coarse = prompt_tokens[:, 0, :]  # [B, T_p]
    pair_valid = prompt_mask[:, 1:] & prompt_mask[:, :-1]
    diffs = (coarse[:, 1:] != coarse[:, :-1]).float() * pair_valid.float()
    valid_steps = pair_valid.float().sum(dim=1, keepdim=True).clamp(min=1.0)
    change_frac = diffs.sum(dim=1, keepdim=True) / valid_steps
    has_prompt = (prompt_mask.sum(dim=1, keepdim=True) >= 2).float()
    # Default neutral rate when prompt is absent (e.g. CFG unconditional drop)
    rate = change_frac * float(frame_rate_hz)
    return torch.where(has_prompt > 0, rate, torch.full_like(rate, float(frame_rate_hz) * 0.5))


class DurationPredictor(nn.Module):
    """Small leak-free duration head predicting target frames from text & prompt embeddings."""

    def __init__(self, d_model: int, hidden_dim: int = 256) -> None:
        super().__init__()
        self.text_conv = nn.Conv1d(d_model, d_model, kernel_size=3, padding=1)
        self.prompt_proj = nn.Linear(d_model, d_model)
        # Inputs: pooled text (d_model) + pooled prompt (d_model) + [log_text_len, prompt_rate, prompt_len_log]
        in_dim = d_model * 2 + 3
        self.net = nn.Sequential(
            nn.Linear(in_dim, hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, 1),
        )

    def forward(
        self,
        text_emb: torch.Tensor,
        text_mask: torch.Tensor,
        prompt_emb: torch.Tensor,
        prompt_mask: torch.Tensor,
        prompt_rate: torch.Tensor,
    ) -> torch.Tensor:
        """Return predicted frame counts ``[B]`` strictly > 0 (isolated from target tokens)."""
        t_mask_f = text_mask.float().unsqueeze(-1)
        conv_text = F.silu(self.text_conv(text_emb.transpose(1, 2)).transpose(1, 2))
        text_pool = (conv_text * t_mask_f).sum(dim=1) / t_mask_f.sum(dim=1).clamp(min=1.0)

        p_mask_f = prompt_mask.float().unsqueeze(-1)
        p_proj = F.silu(self.prompt_proj(prompt_emb))
        prompt_pool = (p_proj * p_mask_f).sum(dim=1) / p_mask_f.sum(dim=1).clamp(min=1.0)

        text_len_log = torch.log1p(text_mask.float().sum(dim=1, keepdim=True))
        prompt_len_log = torch.log1p(prompt_mask.float().sum(dim=1, keepdim=True))
        feats = torch.cat(
            [text_pool.float(), prompt_pool.float(), text_len_log, prompt_rate.float(), prompt_len_log],
            dim=-1,
        )
        # Predict softplus positive frames centered cleanly around realistic frame counts.
        return F.softplus(self.net(feats)).squeeze(-1).clamp(min=1.0)


class IndicVoiceModel(nn.Module):
    """Non-autoregressive bidirectional masked discrete-diffusion model for Indic TTS."""

    def __init__(self, config: ModelConfig) -> None:
        super().__init__()
        self.config = config
        d = config.d_model
        k = config.num_codebooks

        self.text_emb = nn.Embedding(config.text_vocab_size, d, padding_idx=0)
        self.segment_emb = nn.Embedding(3, d)  # 0=text, 1=ref_prompt, 2=target

        self.audio_embs = nn.ModuleList(
            [nn.Embedding(config.codebook_vocab_size, d) for _ in range(k)]
        )

        self.rope = RotaryEmbedding(d // config.n_heads, max_seq_len=config.max_seq_len, base=config.rope_base)
        self.blocks = nn.ModuleList(
            [TransformerBlock(d, config.n_heads, config.d_ff, dropout=config.dropout) for _ in range(config.n_layers)]
        )
        self.final_norm = RMSNorm(d)

        self.output_heads = nn.ModuleList(
            [nn.Linear(d, config.codebook_size, bias=False) for _ in range(k)]
        )
        if config.tie_acoustic_weights:
            for idx in range(k):
                self.output_heads[idx].weight = self.audio_embs[idx].weight[: config.codebook_size]

        self.duration_head = DurationPredictor(d)

    def embed_acoustic_tokens(self, tokens: torch.Tensor) -> torch.Tensor:
        """Sum ``K`` codebook embeddings at each frame ``[B, K, T] -> [B, T, d_model]``."""
        k = self.config.num_codebooks
        if tokens.shape[1] != k:
            raise ValueError(f"Expected K={k} codebooks, got shape {tuple(tokens.shape)}")
        acc = self.audio_embs[0](tokens[:, 0, :])
        for idx in range(1, k):
            acc = acc + self.audio_embs[idx](tokens[:, idx, :])
        return acc * (1.0 / math.sqrt(float(k)))

    def predict_duration(
        self,
        text_ids: torch.Tensor,
        text_mask: torch.Tensor,
        prompt_tokens: torch.Tensor,
        prompt_mask: torch.Tensor,
        speed: float = 1.0,
    ) -> torch.Tensor:
        """Predict target acoustic frame count scaled by caller `speed` factor."""
        text_e = self.text_emb(text_ids)
        if prompt_tokens.shape[-1] == 0:
            prompt_e = torch.zeros(
                (text_ids.shape[0], 0, self.config.d_model),
                device=text_ids.device,
                dtype=text_e.dtype,
            )
        else:
            prompt_e = self.embed_acoustic_tokens(prompt_tokens)
        rate = compute_prompt_speaking_rate(prompt_tokens, prompt_mask, self.config.frame_rate_hz)
        raw_frames = self.duration_head(text_e, text_mask, prompt_e, prompt_mask, rate)
        if speed <= 0:
            raise ValueError(f"speed must be positive, got {speed}")
        return raw_frames / float(speed)

    def forward(
        self,
        text_ids: torch.Tensor,
        text_mask: torch.Tensor,
        prompt_tokens: torch.Tensor,
        prompt_mask: torch.Tensor,
        target_tokens: torch.Tensor,
        target_mask: torch.Tensor,
        speed: float = 1.0,
    ) -> Dict[str, torch.Tensor]:
        """Forward pass over ``[text | ref_prompt | target]`` returning ``logits`` & ``pred_frames``.

        Args:
            text_ids: ``[B, L_text]`` (includes ``<lang:XX>`` + text tokens)
            text_mask: ``[B, L_text]`` bool
            prompt_tokens: ``[B, K, T_prompt]`` (never masked; ``T_prompt`` may be 0)
            prompt_mask: ``[B, T_prompt]`` bool
            target_tokens: ``[B, K, T_target]`` (masked positions hold ``config.mask_token_id``)
            target_mask: ``[B, T_target]`` bool
        Returns:
            ``logits`` of shape ``[B, K, T_target, codebook_size]`` and ``pred_frames`` ``[B]``.
        """
        device = text_ids.device
        b, l_text = text_ids.shape
        t_prompt = prompt_tokens.shape[-1]
        t_tgt = target_tokens.shape[-1]

        text_e = self.text_emb(text_ids) + self.segment_emb(torch.zeros((1,), device=device, dtype=torch.long))
        if t_prompt > 0:
            prompt_e = self.embed_acoustic_tokens(prompt_tokens) + self.segment_emb(
                torch.ones((1,), device=device, dtype=torch.long)
            )
        else:
            prompt_e = torch.zeros((b, 0, self.config.d_model), device=device, dtype=text_e.dtype)

        target_e = self.embed_acoustic_tokens(target_tokens) + self.segment_emb(
            torch.full((1,), 2, device=device, dtype=torch.long)
        )

        # Predict target duration cleanly from text + prompt without inspecting target sequence.
        prompt_rate = compute_prompt_speaking_rate(prompt_tokens, prompt_mask, self.config.frame_rate_hz)
        pred_frames = self.duration_head(text_e, text_mask, prompt_e, prompt_mask, prompt_rate) / float(speed)

        x = torch.cat([text_e, prompt_e, target_e], dim=1)
        valid_mask = torch.cat([text_mask.bool(), prompt_mask.bool(), target_mask.bool()], dim=1)

        total_len = x.shape[1]
        cos, sin = self.rope(total_len, device=device, dtype=x.dtype)
        for block in self.blocks:
            x = block(x, cos, sin, valid_mask=valid_mask)
        x = self.final_norm(x)

        target_hidden = x[:, l_text + t_prompt :, :]  # [B, T_target, d_model]
        logits = torch.stack([head(target_hidden) for head in self.output_heads], dim=1)  # [B, K, T_tgt, V]
        return {
            "logits": logits,
            "pred_frames": pred_frames,
        }

    def count_parameters(self, trainable_only: bool = False) -> int:
        params = (p for p in self.parameters() if (not trainable_only or p.requires_grad))
        return sum(p.numel() for p in params)

