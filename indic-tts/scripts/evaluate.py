"""CLI entrypoint for Phase 6 held-out + cross-lingual evaluation & MOS sheet generation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

import torch

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.audio.metrics import OpenSpeakerEmbedder  # noqa: E402
from indic_tts.data.text_filters import WhisperTranscriber  # noqa: E402
from indic_tts.eval.evaluator import evaluate_model  # noqa: E402
from indic_tts.infer.synthesizer import load_synthesizer_from_checkpoint  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate IndicVoice on held-out split & gates")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--test-manifest", default="indic-tts/data/processed/hi/test.jsonl")
    parser.add_argument("--gates-config", default="indic-tts/configs/eval_gates.yaml")
    parser.add_argument("--frontend-config", default="indic-tts/configs/frontend.yaml")
    parser.add_argument("--golden-sentences", default="indic-tts/tests/golden_frontend.json")
    parser.add_argument("--languages", default="hi,mr,ta,te")
    parser.add_argument("--codec", default="mimi")
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--cfg-scale", type=float, default=2.0)
    parser.add_argument("--max-per-language", type=int, default=40)
    parser.add_argument("--out-dir", default="indic-tts/data/eval")
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--no-asr", action="store_true")
    parser.add_argument("--no-spk", action="store_true")
    args = parser.parse_args(argv)

    synth = load_synthesizer_from_checkpoint(
        checkpoint_path=args.checkpoint,
        frontend_config_path=args.frontend_config,
        codec_name=args.codec,
        device=args.device,
    )
    asr_fn = None if args.no_asr else WhisperTranscriber(
        model_size="small",
        device=args.device if args.device.startswith("cuda") else "cpu",
    )
    speaker_fn = None if args.no_spk else OpenSpeakerEmbedder(device=args.device)
    lang_list = [l.strip() for l in args.languages.split(",") if l.strip()]

    summary = evaluate_model(
        synthesizer=synth,
        test_manifest_path=args.test_manifest,
        gates_config_path=args.gates_config,
        out_dir=args.out_dir,
        languages=lang_list,
        asr_fn=asr_fn,
        speaker_fn=speaker_fn,
        golden_sentences_path=args.golden_sentences,
        steps=args.steps,
        cfg_scale=args.cfg_scale,
        max_per_language=args.max_per_language,
        smoke=args.smoke,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

