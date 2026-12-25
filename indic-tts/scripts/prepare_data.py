"""CLI entrypoint: run the config-driven Phase 1 dataset preparation pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

# Ensure `indic_tts` is importable when running `python indic-tts/scripts/prepare_data.py` directly.
_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.data.pipeline import DataPipelineConfig, load_raw_records, prepare_dataset


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare normalized 24kHz IndicVoice dataset splits")
    parser.add_argument("--config", default="indic-tts/configs/data_hi.yaml")
    parser.add_argument(
        "--inputs",
        nargs="+",
        required=True,
        help="One or more raw directories (containing raw_manifest.jsonl) or JSONL manifest files",
    )
    parser.add_argument("--out-dir", "--out_dir", dest="out_dir", default="indic-tts/data/processed/hi")
    parser.add_argument("--stats-out", "--stats_out", dest="stats_out", default="indic-tts/data/stats.md")
    parser.add_argument(
        "--languages",
        nargs="*",
        default=None,
        help="Optional override subset of active_languages in YAML",
    )
    parser.add_argument(
        "--no-asr",
        action="store_true",
        help="Disable open ASR fallback (drop clips missing dataset transcripts instead of running Whisper)",
    )
    args = parser.parse_args(argv)

    cfg = DataPipelineConfig.from_yaml(args.config)
    if args.no_asr:
        cfg.asr_fallback["enabled"] = False
    raw_records = load_raw_records(args.inputs)
    summary = prepare_dataset(
        raw_records=raw_records,
        config=cfg,
        out_dir=args.out_dir,
        stats_out=args.stats_out,
        languages_override=args.languages,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
