"""Exponential Moving Average (EMA) parameter wrapper for stable validation & inference."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Dict, Optional

import torch
import torch.nn as nn


class ModelEMA:
    """Tracks exponential moving average of trainable floating-point parameters."""

    def __init__(self, model: nn.Module, decay: float = 0.999) -> None:
        self.decay = float(decay)
        self.shadow: Dict[str, torch.Tensor] = {}
        self.backup: Dict[str, torch.Tensor] = {}
        for name, param in model.named_parameters():
            if param.requires_grad and param.is_floating_point():
                self.shadow[name] = param.detach().clone()

    @torch.no_grad()
    def update(self, model: nn.Module) -> None:
        one_minus = 1.0 - self.decay
        for name, param in model.named_parameters():
            if name in self.shadow:
                self.shadow[name].mul_(self.decay).add_(param.detach(), alpha=one_minus)

    @contextmanager
    def apply_shadow(self, model: nn.Module):
        """Temporarily swap EMA weights onto `model` for validation or synthesis."""
        self.backup = {}
        with torch.no_grad():
            for name, param in model.named_parameters():
                if name in self.shadow:
                    self.backup[name] = param.detach().clone()
                    param.copy_(self.shadow[name])
        try:
            yield
        finally:
            with torch.no_grad():
                for name, param in model.named_parameters():
                    if name in self.backup:
                        param.copy_(self.backup[name])
            self.backup = {}

    def state_dict(self) -> Dict[str, object]:
        return {
            "decay": self.decay,
            "shadow": {k: v.cpu() for k, v in self.shadow.items()},
        }

    def load_state_dict(self, state: Dict[str, object], device: Optional[torch.device] = None) -> None:
        self.decay = float(state.get("decay", self.decay))
        loaded = state.get("shadow", {})
        for k, v in loaded.items():
            if k in self.shadow:
                tgt_dev = device or self.shadow[k].device
                self.shadow[k] = v.to(tgt_dev).clone()
