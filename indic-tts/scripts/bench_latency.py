"""Phase 5 Latency Benchmark: measures RTF and Time-to-First-Audio (TTFA) at steps 8, 16, 24."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import torch

_INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(_INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(_INDIC_ROOT))

from indic_tts.audio.codec import AudioCodec, build_codec  # noqa: E402
from indic_tts.frontend.config import FrontendConfig  # noqa: E402
from indic_tts.frontend.tokenizer import GraphemeTokenizer  # noqa: E402
from indic_tts.infer.synthesizer import IndicVoiceSynthesizer, load_synthesizer_from_checkpoint  # noqa: E402
from indic_tts.model.indic_voice import IndicVoiceModel, ModelConfig  # noqa: E402

BENCH_TEXT_HI = (
    "नमस्ते, आपकी अपॉइंटमेंट कल सुबह दस बजे तय की गई है। कृपया समय पर क्लिनिक पधारें।"
)


class _DummyTimingCodec(AudioCodec):
    """Zero-download proxy codec ONLY for offline architecture-only timing runs."""

    name = "dummy_mimi_timing"
    licence = "MIT"

    def __init__(self, num_codebooks: int = 8, frame_rate_hz: float = 12.5, codebook_size: int = 2048) -> None:
        self._k = num_codebooks
        self._fps = frame_rate_hz
        self._cb = codebook_size

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return self._fps

    @property
    def num_codebooks(self) -> int:
        return self._k

    @property
    def codebook_size(self) -> int:
        return self._cb

    def encode(self, wav, sr: int) -> np.ndarray:
        n_frames = max(1, int(round(len(wav) / float(sr) * self._fps)))
        return np.zeros((self._k, n_frames), dtype=np.int32)

    def decode(self, tokens) -> np.ndarray:
        t = self.validate_tokens(tokens)
        n_samples = int(round((t.shape[1] / self._fps) * 24000))
        return np.zeros(n_samples, dtype=np.float32)


def benchmark_synthesizer(
    synth: IndicVoiceSynthesizer,
    steps_list: List[int],
    runs_per_setting: int = 3,
    text: str = BENCH_TEXT_HI,
    language: str = "hi",
    cfg_scale: float = 2.0,
    min_target_frames: int = 4,
) -> Dict[str, Any]:
    """Measure TTFA (sentence 1 end-to-end) and total RTF across unmask step counts."""
    ref_wav = 0.2 * np.sin(2.0 * np.pi * 220.0 * (np.arange(4 * 24000, dtype=np.float32) / 24000.0))

    # Warmup pass so CUDA kernels / allocator settle
    _ = synth.generate("नमस्ते।", language=language, ref_audio=ref_wav, steps=steps_list[0], cfg_scale=cfg_scale)

    results: List[Dict[str, Any]] = []
    dev_str = str(synth.device)
    is_cuda = dev_str.startswith("cuda") and torch.cuda.is_available()

    for steps in steps_list:
        ttfas_ms: List[float] = []
        rtfs: List[float] = []
        audio_secs: List[float] = []

        for _ in range(runs_per_setting):
            if is_cuda:
                torch.cuda.synchronize()
            t0 = time.perf_counter()
            chunks = []
            ttfa_sec: Optional[float] = None
            for chunk in synth.generate_stream(
                text=text,
                language=language,
                ref_audio=ref_wav,
                steps=steps,
                cfg_scale=cfg_scale,
                min_target_frames=min_target_frames,
            ):
                if is_cuda:
                    torch.cuda.synchronize()
                if ttfa_sec is None:
                    ttfa_sec = time.perf_counter() - t0
                chunks.append(chunk.audio)
            if is_cuda:
                torch.cuda.synchronize()
            total_sec = time.perf_counter() - t0
            total_audio_sec = sum(c.size for c in chunks) / float(synth.codec.sample_rate)
            ttfas_ms.append((ttfa_sec or total_sec) * 1000.0)
            rtfs.append(total_sec / max(1e-4, total_audio_sec))
            audio_secs.append(total_audio_sec)

        results.append(
            {
                "steps": int(steps),
                "cfg_scale": float(cfg_scale),
                "median_ttfa_ms": round(statistics.median(ttfas_ms), 2),
                "median_rtf": round(statistics.median(rtfs), 4),
                "median_audio_sec": round(statistics.median(audio_secs), 3),
                "meets_3s_budget": bool(statistics.median(ttfas_ms) <= 3000.0),
            }
        )

    gpu_name = torch.cuda.get_device_name(0) if is_cuda else "CPU"
    return {
        "device": dev_str,
        "hardware": gpu_name,
        "model_params": synth.model.count_parameters(),
        "codec": synth.codec.name,
        "runs_per_setting": runs_per_setting,
        "benchmarks": results,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark IndicVoice RTF and first-audio latency")
    parser.add_argument("--checkpoint", default=None, help="Trained checkpoint .pt path")
    parser.add_argument("--model-config", default="indic-tts/configs/small.yaml", help="Used if --checkpoint is omitted")
    parser.add_argument("--frontend-config", default="indic-tts/configs/frontend.yaml")
    parser.add_argument("--codec", default="mimi", help="mimi | dummy (offline timing only)")
    parser.add_argument("--steps", default="8,16,24")
    parser.add_argument("--cfg-scale", type=float, default=2.0)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", default="indic-tts/data/latency_bench.json")
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--smoke", action="store_true", help="1 run per setting cleanly")
    parser.add_argument("--min-target-frames", type=int, default=4, help="Floor target frames (e.g. 50=4s for untrained timing)")
    args = parser.parse_args(argv)

    steps_list = [int(s.strip()) for s in args.steps.split(",") if s.strip()]
    runs = 1 if args.smoke else int(args.runs)

    if args.checkpoint and Path(args.checkpoint).exists():
        codec_obj = _DummyTimingCodec() if args.codec == "dummy" else None
        synth = load_synthesizer_from_checkpoint(
            checkpoint_path=args.checkpoint,
            frontend_config_path=args.frontend_config,
            codec_name=args.codec if args.codec != "dummy" else "mimi",
            device=args.device,
            codec=codec_obj,
        )
    else:
        fe_cfg = FrontendConfig.from_yaml(args.frontend_config)
        tok = GraphemeTokenizer.from_config(fe_cfg)
        m_cfg = ModelConfig.from_yaml(args.model_config, text_vocab_size=tok.vocab_size)
        model = IndicVoiceModel(m_cfg)
        codec_obj = (
            _DummyTimingCodec(m_cfg.num_codebooks, m_cfg.frame_rate_hz, m_cfg.codebook_size)
            if args.codec == "dummy"
            else build_codec(args.codec, num_codebooks=m_cfg.num_codebooks, device=args.device)
        )
        synth = IndicVoiceSynthesizer(
            model=model,
            codec=codec_obj,
            tokenizer=tok,
            frontend_config=fe_cfg,
            device=torch.device(args.device),
        )

    payload = benchmark_synthesizer(
        synth=synth,
        steps_list=steps_list,
        runs_per_setting=runs,
        cfg_scale=args.cfg_scale,
        min_target_frames=int(args.min_target_frames),
    )
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
