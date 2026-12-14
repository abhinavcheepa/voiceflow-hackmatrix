"""Tokenized TTS dataset with same-speaker cross-utterance prompt sampling & language balancing."""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import torch
from torch.utils.data import Dataset, WeightedRandomSampler

from indic_tts.audio.token_io import load_token_array
from indic_tts.frontend.tokenizer import GraphemeTokenizer


class TokenizedTTSDataset(Dataset):
    """Loads encoded ``int16[K, T]`` utterances and samples same-speaker prompts on the fly."""

    def __init__(
        self,
        manifest_path: str | Path,
        tokens_dir: str | Path,
        tokenizer: GraphemeTokenizer,
        frame_rate_hz: float = 12.5,
        min_prompt_sec: float = 3.0,
        max_prompt_sec: float = 10.0,
        max_audio_sec: float = 20.0,
        seed: int = 42,
        max_samples: Optional[int] = None,
    ) -> None:
        self.tokens_dir = Path(tokens_dir)
        self.tokenizer = tokenizer
        self.min_prompt_frames = max(4, int(round(min_prompt_sec * frame_rate_hz)))
        self.max_prompt_frames = max(self.min_prompt_frames, int(round(max_prompt_sec * frame_rate_hz)))
        self.max_target_frames = max(8, int(round(max_audio_sec * frame_rate_hz)))
        self.rng = random.Random(seed)

        raw_lines = [
            json.loads(ln)
            for ln in Path(manifest_path).read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        if max_samples is not None:
            raw_lines = raw_lines[: int(max_samples)]
        if not raw_lines:
            raise ValueError(f"Empty token manifest: {manifest_path}")

        self.rows: List[Dict[str, Any]] = raw_lines
        self.speaker_to_indices: Dict[str, List[int]] = defaultdict(list)
        self.lang_counts: Counter = Counter()

        for idx, row in enumerate(self.rows):
            spk = str(row.get("speaker_id") or f"spk_{idx}")
            lang = str(row.get("language") or "hi")
            self.speaker_to_indices[spk].append(idx)
            self.lang_counts[lang] += 1

    def __len__(self) -> int:
        return len(self.rows)

    def _random_prompt_crop(self, tokens: np.ndarray) -> np.ndarray:
        """Crop a random 3-10s prompt slice from ``tokens[K, T]``."""
        t_len = tokens.shape[1]
        if t_len <= self.min_prompt_frames:
            return tokens
        hi = min(t_len, self.max_prompt_frames)
        crop_len = self.rng.randint(self.min_prompt_frames, hi)
        max_start = max(0, t_len - crop_len)
        start = self.rng.randint(0, max_start) if max_start > 0 else 0
        return tokens[:, start : start + crop_len]

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        row = self.rows[idx]
        target = load_token_array(row["tokens_path"], base_dir=self.tokens_dir)
        target = np.asarray(target[:, : self.max_target_frames], dtype=np.int64)

        spk = str(row.get("speaker_id") or f"spk_{idx}")
        peers = [i for i in self.speaker_to_indices[spk] if i != idx]
        if peers:
            prompt_row = self.rows[self.rng.choice(peers)]
            prompt_full = load_token_array(prompt_row["tokens_path"], base_dir=self.tokens_dir)
            prompt = np.asarray(self._random_prompt_crop(prompt_full), dtype=np.int64)
        else:
            # Fallback for single-utterance speakers: split disjoint window if long enough.
            if target.shape[1] >= 2 * self.min_prompt_frames:
                split_pt = self.rng.randint(
                    self.min_prompt_frames,
                    min(self.max_prompt_frames, target.shape[1] - self.min_prompt_frames),
                )
                prompt = target[:, :split_pt].copy()
                target = target[:, split_pt:].copy()
            else:
                half = max(2, target.shape[1] // 3)
                prompt = target[:, :half].copy()

        lang = str(row.get("language") or "hi")
        text_ids = self.tokenizer.encode(
            str(row.get("text") or ""),
            language=lang,
            normalize=False,  # manifests from Phase 1/2 are already cleaned; keep exact fast lookup
            add_bos=False,
            add_eos=True,
            add_lang_token=True,
        )
        return {
            "text_ids": torch.tensor(text_ids, dtype=torch.long),
            "prompt_tokens": torch.from_numpy(prompt),
            "target_tokens": torch.from_numpy(target),
            "language": lang,
        }


def make_language_balanced_sampler(
    dataset: TokenizedTTSDataset,
    alpha: float = 0.5,
    seed: int = 42,
) -> WeightedRandomSampler:
    """Sample utterances with probability proportional to ``N_lang^(alpha - 1)``."""
    counts = dataset.lang_counts
    weights = []
    for row in dataset.rows:
        lang = str(row.get("language") or "hi")
        n_lang = max(1, counts[lang])
        weights.append(float(n_lang) ** (float(alpha) - 1.0))

    gen = torch.Generator()
    gen.manual_seed(seed)
    return WeightedRandomSampler(
        weights=torch.tensor(weights, dtype=torch.double),
        num_samples=len(dataset),
        replacement=True,
        generator=gen,
    )


def collate_tts_batch(
    batch: Sequence[Dict[str, Any]],
    text_pad_id: int = 0,
    audio_pad_id: int = 2049,
) -> Dict[str, Any]:
    """Pad variable-length text, prompt, and target sequences into uniform tensors."""
    b = len(batch)
    k = batch[0]["target_tokens"].shape[0]
    max_text = max(item["text_ids"].shape[0] for item in batch)
    max_prompt = max(item["prompt_tokens"].shape[1] for item in batch)
    max_target = max(item["target_tokens"].shape[1] for item in batch)

    text_ids = torch.full((b, max_text), text_pad_id, dtype=torch.long)
    text_mask = torch.zeros((b, max_text), dtype=torch.bool)
    prompt_tokens = torch.full((b, k, max_prompt), audio_pad_id, dtype=torch.long)
    prompt_mask = torch.zeros((b, max_prompt), dtype=torch.bool)
    target_tokens = torch.full((b, k, max_target), audio_pad_id, dtype=torch.long)
    target_mask = torch.zeros((b, max_target), dtype=torch.bool)
    true_frames = torch.zeros((b,), dtype=torch.float32)
    languages: List[str] = []

    for i, item in enumerate(batch):
        lt = item["text_ids"].shape[0]
        text_ids[i, :lt] = item["text_ids"]
        text_mask[i, :lt] = True

        lp = item["prompt_tokens"].shape[1]
        if lp > 0:
            prompt_tokens[i, :, :lp] = item["prompt_tokens"]
            prompt_mask[i, :lp] = True

        ly = item["target_tokens"].shape[1]
        target_tokens[i, :, :ly] = item["target_tokens"]
        target_mask[i, :ly] = True
        true_frames[i] = float(ly)
        languages.append(item["language"])

    return {
        "text_ids": text_ids,
        "text_mask": text_mask,
        "prompt_tokens": prompt_tokens,
        "prompt_mask": prompt_mask,
        "target_tokens": target_tokens,
        "target_mask": target_mask,
        "true_frames": true_frames,
        "languages": languages,
    }

