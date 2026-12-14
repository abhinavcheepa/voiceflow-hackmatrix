"""Atomic int16 shard storage & loading utilities for Phase 3 discrete audio tokens."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np


def save_shard_tokens_int16(
    shard_npz_path: Path,
    tokens_by_key: Dict[str, np.ndarray],
    rows_meta: List[Dict[str, Any]],
) -> Path:
    """Atomically write a shard of ``int16[K, T]`` arrays and its completion marker."""
    shard_npz_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_npz = shard_npz_path.with_suffix(".tmp.npz")
    arrays: Dict[str, np.ndarray] = {}
    for key, arr in tokens_by_key.items():
        arr_i16 = np.asarray(arr, dtype=np.int16)
        if arr_i16.ndim != 2:
            raise ValueError(f"Expected 2D [K, T] token array for '{key}', got {arr_i16.shape}")
        arrays[key] = arr_i16

    with tmp_npz.open("wb") as fh:
        np.savez(fh, **arrays)
    os.replace(tmp_npz, shard_npz_path)

    done_path = shard_npz_path.with_suffix(".done.json")
    tmp_done = done_path.with_suffix(".tmp.done.json")
    tmp_done.write_text(json.dumps({"rows": rows_meta}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_done, done_path)
    return shard_npz_path


def load_shard_manifest_meta(shard_npz_path: Path) -> Optional[List[Dict[str, Any]]]:
    """Return saved row metadata if a shard is verified complete, else None."""
    done_path = shard_npz_path.with_suffix(".done.json")
    if not shard_npz_path.exists() or not done_path.exists():
        return None
    try:
        payload = json.loads(done_path.read_text(encoding="utf-8"))
        rows = payload.get("rows")
        return rows if isinstance(rows, list) else None
    except Exception:
        return None


def load_token_array(tokens_path: str | Path, base_dir: str | Path | None = None) -> np.ndarray:
    """Load a ``[K, T]`` token matrix from ``path/to/shard.npz#key`` or standalone ``.npy``."""
    raw = str(tokens_path)
    if "#" in raw:
        rel_file, key = raw.split("#", 1)
        file_path = Path(rel_file)
        if base_dir is not None and not file_path.is_absolute():
            file_path = Path(base_dir) / file_path
        with np.load(file_path, allow_pickle=False) as zf:
            if key not in zf:
                raise KeyError(f"Token key '{key}' not found in {file_path}")
            return zf[key]

    file_path = Path(raw)
    if base_dir is not None and not file_path.is_absolute():
        file_path = Path(base_dir) / file_path
    return np.load(file_path, allow_pickle=False)
