"""Offline structural checks for Kaggle/Colab notebooks and kernel metadata."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
NOTEBOOKS_DIR = REPO_ROOT / "indic-tts" / "notebooks"

EXPECTED_NOTEBOOKS = [
    ("00_gpu_check", "00_gpu_check.ipynb"),
    ("01a_codec_bakeoff", "01a_codec_bakeoff.ipynb"),
    ("01_codec_encode", "01_codec_encode.ipynb"),
    ("02_train", "02_train.ipynb"),
    ("03_eval_bench", "03_eval_bench.ipynb"),
]


@pytest.mark.parametrize("slug,filename", EXPECTED_NOTEBOOKS)
def test_notebook_structure_secrets_and_env_detection(slug: str, filename: str) -> None:
    nb_path = NOTEBOOKS_DIR / filename
    assert nb_path.exists()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) >= 3

    cell1_src = "".join(nb["cells"][1]["source"])
    # Must support both Kaggle & Colab detection + secrets without printing tokens
    assert "/kaggle/working" in cell1_src
    assert "/kaggle/input" in cell1_src
    assert "/content" in cell1_src
    assert "UserSecretsClient" in cell1_src
    assert "google.colab" in cell1_src
    assert "feature/indic-tts-scratch" in cell1_src
    assert "requirements.txt" in cell1_src
    assert "print(_gh" not in cell1_src
    assert "print(_hf" not in cell1_src
    assert "kaggle.json" not in cell1_src

    all_src = "\n".join("".join(c["source"]) for c in nb["cells"])
    assert "ghp_" not in all_src
    assert "hf_" not in all_src

    meta_path = NOTEBOOKS_DIR / "kaggle" / slug / "kernel-metadata.json"
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["is_private"] == "true"
    assert meta["enable_gpu"] == "true"
    assert meta["enable_internet"] == "true"
    resolved_code = (meta_path.parent / meta["code_file"]).resolve()
    assert resolved_code == nb_path.resolve()

