"""CLI tool: synthesize speech from a trained IndicVoice checkpoint + reference audio."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

import soundfile as sf
import torch

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.infer.synthesizer import load_synthesizer_from_checkpoint  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Synthesize IndicVoice speech from checkpoint")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--text", required=True)
    parser.add_argument("--language", default="hi")
    parser.add_argument("--ref-audio", required=True)
    parser.add_argument("--ref-text", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--frontend-config", default="indic-tts/configs/frontend.yaml")
    parser.add_argument("--codec", default="mimi")
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--cfg-scale", type=float, default=2.0)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args(argv)

    synth = load_synthesizer_from_checkpoint(
        checkpoint_path=args.checkpoint,
        frontend_config_path=args.frontend_config,
        codec_name=args.codec,
        device=args.device,
    )
    wav = synth.generate(
        text=args.text,
        language=args.language,
        ref_audio=args.ref_audio,
        ref_text=args.ref_text,
        steps=args.steps,
        cfg_scale=args.cfg_scale,
        temperature=args.temperature,
        speed=args.speed,
    )
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_p), wav, synth.codec.sample_rate, subtype="PCM_16")
    print(f"Wrote {out_p} ({wav.size / synth.codec.sample_rate:.2f}s @ {synth.codec.sample_rate}Hz)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
