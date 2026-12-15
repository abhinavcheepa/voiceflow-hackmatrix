"""Resumable importer/downloader for Mozilla Common Voice (CC0-1.0) speaker-variety tier."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Set

import soundfile as sf
import yaml

EXPECTED_LICENCE = "CC0-1.0"


def resumable_http_download(url: str, dest_path: Path, chunk_size: int = 1024 * 1024) -> Path:
    """Download an archive with HTTP Range resume support when partial bytes exist."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")
    existing_bytes = part_path.stat().st_size if part_path.exists() else 0

    headers = {}
    if existing_bytes > 0:
        headers["Range"] = f"bytes={existing_bytes}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        status = getattr(resp, "status", 200)
        mode = "ab" if status == 206 and existing_bytes > 0 else "wb"
        with part_path.open(mode) as fh:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                fh.write(chunk)
    part_path.replace(dest_path)
    return dest_path


def _measure_duration(audio_path: Path) -> float:
    try:
        return float(sf.info(str(audio_path)).duration)
    except Exception:
        # Fallback when MP3/OPUS decoding requires pydub/ffmpeg.
        from pydub import AudioSegment

        return float(len(AudioSegment.from_file(str(audio_path)))) / 1000.0


def prepare_common_voice_archive(
    language: str,
    config_path: str | Path,
    out_dir: str | Path,
    archive_path: Optional[str | Path] = None,
    url: Optional[str] = None,
    declared_licence: str = EXPECTED_LICENCE,
    max_hours: float = 10.0,
) -> Dict[str, Any]:
    """Extract validated.tsv clips from a Common Voice .tar.gz up to max_hours, resumably."""
    if declared_licence != EXPECTED_LICENCE:
        raise RuntimeError(
            f"Refusing Common Voice import: expected '{EXPECTED_LICENCE}', got '{declared_licence}'"
        )

    cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    lang_specs = cfg.get("language_specs", {})
    if language not in lang_specs:
        raise ValueError(f"Unsupported language '{language}' in {config_path}")

    out_root = Path(out_dir) / language
    extract_dir = out_root / "extracted"
    out_root.mkdir(parents=True, exist_ok=True)
    extract_dir.mkdir(parents=True, exist_ok=True)

    resolved_archive: Path
    if archive_path is not None:
        resolved_archive = Path(archive_path)
    elif url is not None:
        resolved_archive = out_root / f"cv_{language}.tar.gz"
        if not resolved_archive.exists():
            resumable_http_download(url, resolved_archive)
    else:
        raise ValueError("Provide either --archive (local .tar.gz from Mozilla Data Collective) or --url")

    if not resolved_archive.exists():
        raise FileNotFoundError(f"Common Voice archive not found: {resolved_archive}")

    state_path = out_root / "state.json"
    manifest_path = out_root / "raw_manifest.jsonl"
    seen_ids: Set[str] = set()
    total_sec = 0.0
    if state_path.exists():
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        seen_ids = set(saved.get("seen_ids", []))
        total_sec = float(saved.get("total_sec", 0.0))

    max_sec = float(max_hours) * 3600.0 if max_hours > 0 else float("inf")
    added = 0

    with tarfile.open(resolved_archive, "r:*") as tf:
        members = {m.name: m for m in tf.getmembers() if m.isfile()}
        tsv_member = next((m for name, m in members.items() if name.endswith("validated.tsv")), None)
        if tsv_member is None:
            raise FileNotFoundError(f"validated.tsv not found inside {resolved_archive}")

        tsv_parent = str(Path(tsv_member.name).parent)
        tsv_bytes = tf.extractfile(tsv_member)
        assert tsv_bytes is not None
        reader = csv.DictReader(
            (line.decode("utf-8", errors="replace") for line in tsv_bytes),
            delimiter="\t",
        )

        # Build quick lookup from basename -> TarInfo so nested prefix directories resolve cleanly.
        clip_lookup = {Path(name).name: m for name, m in members.items()}

        if total_sec < max_sec:
            with manifest_path.open("a", encoding="utf-8") as mf:
                for row in reader:
                    if total_sec >= max_sec:
                        break
                    rel_clip = (row.get("path") or "").strip()
                    if not rel_clip:
                        continue
                    clip_name = Path(rel_clip).name
                    sample_id = f"cv_{language}_{Path(clip_name).stem}"
                    if sample_id in seen_ids:
                        continue

                    candidate_full = (
                        f"{tsv_parent}/clips/{clip_name}" if tsv_parent != "." else f"clips/{clip_name}"
                    )
                    member = members.get(candidate_full) or clip_lookup.get(clip_name)
                    if member is None:
                        continue

                    target_clip = extract_dir / clip_name
                    if not target_clip.exists():
                        src_fh = tf.extractfile(member)
                        if src_fh is None:
                            continue
                        target_clip.write_bytes(src_fh.read())

                    dur = _measure_duration(target_clip)
                    if dur <= 0.0:
                        continue

                    out_row = {
                        "id": sample_id,
                        "audio_path": (Path("extracted") / clip_name).as_posix(),
                        "text": str(row.get("sentence") or ""),
                        "language": language,
                        "speaker_id": f"cv_{row.get('client_id') or sample_id}",
                        "duration": round(dur, 4),
                        "source": "common_voice",
                        "licence": EXPECTED_LICENCE,
                    }
                    mf.write(json.dumps(out_row, ensure_ascii=False) + "\n")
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
    parser = argparse.ArgumentParser(description="Resumable Common Voice extractor (CC0-1.0)")
    parser.add_argument("--language", required=True, help="Language code (e.g. hi)")
    parser.add_argument("--config", default="indic-tts/configs/data_hi.yaml")
    parser.add_argument("--out-dir", "--out_dir", dest="out_dir", default="indic-tts/data/raw/common_voice")
    parser.add_argument("--archive", default=None, help="Local .tar.gz path downloaded from Mozilla Data Collective")
    parser.add_argument("--url", default=None, help="Optional direct archive URL supporting HTTP Range resume")
    parser.add_argument("--max-hours", "--max_hours", dest="max_hours", type=float, default=10.0)
    args = parser.parse_args(argv)

    summary = prepare_common_voice_archive(
        language=args.language,
        config_path=args.config,
        out_dir=args.out_dir,
        archive_path=args.archive,
        url=args.url,
        max_hours=args.max_hours,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
