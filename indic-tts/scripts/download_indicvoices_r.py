"""Resumable, license-verified downloader for AI4Bharat IndicVoices-R (CC-BY-4.0)."""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Set, Tuple

import yaml

REPO_ID = "ai4bharat/indicvoices_r"
EXPECTED_LICENCE = "CC-BY-4.0"


def parse_hf_card_licence(readme_text: str) -> str:
    """Extract license tag from Hugging Face dataset card YAML frontmatter."""
    stripped = readme_text.lstrip()
    if not stripped.startswith("---"):
        return ""
    parts = stripped.split("---", 2)
    if len(parts) < 3:
        return ""
    meta = yaml.safe_load(parts[1]) or {}
    lic = meta.get("license", "")
    if isinstance(lic, list):
        return ",".join(str(x) for x in lic)
    return str(lic).strip()


def verify_dataset_card_licence(readme_text: str) -> None:
    """Fail closed unless the dataset card declares CC-BY-4.0."""
    card_lic = parse_hf_card_licence(readme_text)
    normalized = card_lic.lower()
    if "cc-by-4.0" not in normalized or "sa" in normalized or "nc" in normalized:
        raise RuntimeError(
            f"Refusing download: expected '{EXPECTED_LICENCE}', dataset card declared '{card_lic or 'UNVERIFIED'}'"
        )


def _default_fetch_card(repo_id: str, token: Optional[str]) -> str:
    from huggingface_hub import hf_hub_download

    card_path = hf_hub_download(repo_id=repo_id, filename="README.md", repo_type="dataset", token=token)
    return Path(card_path).read_text(encoding="utf-8")


def _default_iter_parquet_rows(
    repo_id: str,
    hf_config_name: str,
    split: str,
    cache_dir: Path,
    token: Optional[str],
) -> Iterable[Dict[str, Any]]:
    import pyarrow.parquet as pq
    import soundfile as sf
    from huggingface_hub import HfApi, hf_hub_download

    api = HfApi(token=token)
    repo_files = api.list_repo_files(repo_id=repo_id, repo_type="dataset")
    prefix = f"{hf_config_name}/"
    parquet_files = sorted(
        f for f in repo_files if f.endswith(".parquet") and f.startswith(prefix) and split in Path(f).name
    )
    if not parquet_files:
        parquet_files = sorted(f for f in repo_files if f.endswith(".parquet") and hf_config_name.lower() in f.lower())
    if not parquet_files:
        raise FileNotFoundError(
            f"No parquet files found for subset '{hf_config_name}' ({split}) in {repo_id}"
        )

    for rel_file in parquet_files:
        local_pq = hf_hub_download(
            repo_id=repo_id,
            filename=rel_file,
            repo_type="dataset",
            cache_dir=str(cache_dir),
            token=token,
        )
        pf = pq.ParquetFile(local_pq)
        for batch in pf.iter_batches(batch_size=64):
            for row in batch.to_pylist():
                audio_obj = row.get("audio") or {}
                audio_bytes = audio_obj.get("bytes") if isinstance(audio_obj, dict) else None
                duration = float(row.get("duration") or 0.0)
                if duration <= 0.0 and audio_bytes:
                    info = sf.info(io.BytesIO(audio_bytes))
                    duration = float(info.duration)
                yield {
                    "id": str(row.get("id") or row.get("utterance_id") or row.get("audio_id") or ""),
                    "audio_bytes": audio_bytes,
                    "audio_ext": Path(audio_obj.get("path", "clip.wav")).suffix or ".wav"
                    if isinstance(audio_obj, dict)
                    else ".wav",
                    "text": str(row.get("text") or row.get("verbatim") or row.get("normalized") or ""),
                    "speaker_id": str(row.get("speaker_id") or row.get("spk_id") or ""),
                    "duration": duration,
                }


def download_indicvoices_r(
    language: str,
    config_path: str | Path,
    out_dir: str | Path,
    max_hours: float = 20.0,
    split: str = "train",
    token: Optional[str] = None,
    card_fetcher: Optional[Callable[[str, Optional[str]], str]] = None,
    row_iterator: Optional[Iterable[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Download/extract up to max_hours of IndicVoices-R audio + raw_manifest.jsonl resumably."""
    cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    lang_specs = cfg.get("language_specs", {})
    if language not in lang_specs:
        raise ValueError(f"Unsupported language '{language}' in {config_path}")
    hf_subset = str(lang_specs[language].get("indicvoices_config") or lang_specs[language]["name"])

    readme_text = (card_fetcher or _default_fetch_card)(REPO_ID, token)
    verify_dataset_card_licence(readme_text)

    out_root = Path(out_dir) / language
    clips_dir = out_root / "clips"
    hf_cache = out_root / "_hf_cache"
    clips_dir.mkdir(parents=True, exist_ok=True)
    hf_cache.mkdir(parents=True, exist_ok=True)

    state_path = out_root / "state.json"
    manifest_path = out_root / "raw_manifest.jsonl"

    seen_ids: Set[str] = set()
    total_sec = 0.0
    if state_path.exists():
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        seen_ids = set(saved.get("seen_ids", []))
        total_sec = float(saved.get("total_sec", 0.0))

    max_sec = float(max_hours) * 3600.0 if max_hours > 0 else float("inf")
    rows = (
        row_iterator
        if row_iterator is not None
        else _default_iter_parquet_rows(REPO_ID, hf_subset, split, hf_cache, token)
    )

    added = 0
    if total_sec < max_sec:
        with manifest_path.open("a", encoding="utf-8") as mf:
            for idx, item in enumerate(rows):
                if total_sec >= max_sec:
                    break
                sample_id = str(item.get("id") or f"ivr_{language}_{split}_{idx:07d}")
                if sample_id in seen_ids:
                    continue
                audio_bytes = item.get("audio_bytes")
                src_path = item.get("audio_path")
                ext = str(item.get("audio_ext") or ".wav")
                clip_rel = Path("clips") / f"{sample_id}{ext}"
                clip_abs = out_root / clip_rel

                if not clip_abs.exists():
                    if audio_bytes is not None:
                        clip_abs.write_bytes(audio_bytes)
                    elif src_path and Path(src_path).exists():
                        clip_abs.write_bytes(Path(src_path).read_bytes())
                    else:
                        continue

                dur = float(item.get("duration") or 0.0)
                if dur <= 0.0:
                    continue
                row_out = {
                    "id": sample_id,
                    "audio_path": clip_rel.as_posix(),
                    "text": str(item.get("text") or ""),
                    "language": language,
                    "speaker_id": str(item.get("speaker_id") or f"ivr_{sample_id}"),
                    "duration": round(dur, 4),
                    "source": "indicvoices_r",
                    "licence": EXPECTED_LICENCE,
                }
                mf.write(json.dumps(row_out, ensure_ascii=False) + "\n")
                seen_ids.add(sample_id)
                total_sec += dur
                added += 1

                if added % 100 == 0:
                    state_path.write_text(
                        json.dumps({"seen_ids": sorted(seen_ids), "total_sec": round(total_sec, 4)}),
                        encoding="utf-8",
                    )

    state_path.write_text(
        json.dumps({"seen_ids": sorted(seen_ids), "total_sec": round(total_sec, 4)}),
        encoding="utf-8",
    )
    return {
        "language": language,
        "added": added,
        "total_clips": len(seen_ids),
        "total_hours": round(total_sec / 3600.0, 4),
        "manifest_path": str(manifest_path),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Resumable IndicVoices-R downloader (CC-BY-4.0)")
    parser.add_argument("--language", required=True, help="Language code (e.g. hi)")
    parser.add_argument("--config", default="indic-tts/configs/data_hi.yaml")
    parser.add_argument("--out-dir", "--out_dir", dest="out_dir", default="indic-tts/data/raw/indicvoices_r")
    parser.add_argument("--max-hours", "--max_hours", dest="max_hours", type=float, default=20.0)
    parser.add_argument("--split", default="train")
    parser.add_argument("--hf-token", default=None, help="Optional HF token (else uses HF_TOKEN env / cached login)")
    args = parser.parse_args(argv)

    summary = download_indicvoices_r(
        language=args.language,
        config_path=args.config,
        out_dir=args.out_dir,
        max_hours=args.max_hours,
        split=args.split,
        token=args.hf_token,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
