"""Voice-clone quality benchmark harness (Stage C1 + C1b).

Compares voice-cloning engines (e.g. OmniVoice, OpenVoice) across step counts,
reference clip lengths, and fixed Hindi/Hinglish/English/numbers sentences.
Measures latency, calibrated speaker similarity (upper/lower bounds), safer
round-trip WER, and emits CSV, Markdown, and a local HTML listening page.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import html
import io
import math
import os
import re
import statistics
import sys
import tempfile
import time
import unicodedata
import uuid
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DEFAULT_OUT_DIR = BACKEND_DIR / "recordings" / "benchmark"

# 4-tuple: (sentence_id, language, text_to_speak, wer_reference)
BENCHMARK_SENTENCES: list[tuple[str, str, str, str]] = [
    (
        "hi",
        "hi",
        "नमस्ते, वॉइसफ़्लो क्लिनिक में आपका स्वागत है।",
        "नमस्ते, वॉइसफ़्लो क्लिनिक में आपका स्वागत है।",
    ),
    (
        "hinglish",
        "hinglish",
        "Haan bhai, kal shaam ko milte hain clinic par.",
        "हाँ भाई, कल शाम को मिलते हैं क्लिनिक पर।",
    ),
    (
        "en",
        "en",
        "Hello, welcome to VoiceFlow clinic. Your appointment is confirmed.",
        "Hello, welcome to VoiceFlow clinic. Your appointment is confirmed.",
    ),
    (
        "hi_numbers",
        "hi",
        "कुल बिल 1500 रुपये हुआ है",
        "कुल बिल पंद्रह सौ रुपये हुआ है",
    ),
]

INDICATIVE_WER_IDS = frozenset({"hinglish", "hi_numbers"})

PROXY_DISCLAIMER = (
    "NOTE: Speaker embedding cosine similarity (and relative_similarity) is ONLY an automated "
    "proxy metric — listen directly to the generated WAV files (open index.html locally) to judge "
    "voice likeness, accent, and naturalness."
)


@dataclass(frozen=True)
class EngineAdapter:
    name: str
    supports_steps: bool
    synthesize_fn: Callable[[Path, str, str, str, int | None, dict], bytes]
    cleanup_fn: Callable[[dict], None] | None = None


ENGINE_ADAPTERS: dict[str, EngineAdapter] = {}


def register_engine(
    name: str,
    *,
    supports_steps: bool = False,
    cleanup_fn: Callable[[dict], None] | None = None,
):
    """Register one adapter function per cloning engine for uniform benchmarking."""
    key = name.strip().lower()

    def _decorator(fn: Callable[[Path, str, str, str, int | None, dict], bytes]):
        ENGINE_ADAPTERS[key] = EngineAdapter(
            name=key,
            supports_steps=supports_steps,
            synthesize_fn=fn,
            cleanup_fn=cleanup_fn,
        )
        return fn

    return _decorator


def get_engine_adapter(name: str) -> EngineAdapter:
    key = (name or "").strip().lower()
    if key not in ENGINE_ADAPTERS:
        supported = ", ".join(sorted(ENGINE_ADAPTERS))
        raise ValueError(f"Unknown engine {name!r}. Supported engines: {supported}")
    return ENGINE_ADAPTERS[key]


def parse_engines(raw: str) -> list[EngineAdapter]:
    names = [part.strip().lower() for part in (raw or "").split(",") if part.strip()]
    if not names:
        raise ValueError("At least one engine must be specified.")
    seen: set[str] = set()
    adapters: list[EngineAdapter] = []
    for name in names:
        adapter = get_engine_adapter(name)
        if adapter.name not in seen:
            seen.add(adapter.name)
            adapters.append(adapter)
    return adapters


def parse_int_list(raw: str, *, label: str) -> list[int]:
    vals: list[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        val = int(part)
        if val <= 0:
            raise ValueError(f"{label} values must be positive integers, got {val}")
        vals.append(val)
    if not vals:
        raise ValueError(f"{label} list cannot be empty")
    return vals


def parse_sentences(
    raw: str | None,
    catalog: list[tuple[str, str, str, str]] = BENCHMARK_SENTENCES,
) -> list[tuple[str, str, str, str]]:
    if not raw or not raw.strip():
        return list(catalog)
    by_id = {row[0]: row for row in catalog}
    selected: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    for part in raw.split(","):
        sid = part.strip()
        if not sid:
            continue
        if sid not in by_id:
            raise ValueError(f"Unknown sentence id {sid!r}. Supported: {', '.join(by_id)}")
        if sid not in seen:
            seen.add(sid)
            selected.append(by_id[sid])
    if not selected:
        raise ValueError("--sentences cannot be empty")
    return selected


def resolve_run_options(args: argparse.Namespace) -> tuple[list[EngineAdapter], list[int], list[int], list[tuple[str, str, str, str]]]:
    engines = parse_engines(args.engines)
    if getattr(args, "quick", False):
        steps_list = [16]
        ref_seconds_list = [6]
        sentences = parse_sentences("hi,hinglish")
    else:
        steps_list = parse_int_list(args.steps, label="--steps")
        ref_seconds_list = parse_int_list(args.ref_seconds, label="--ref-seconds")
        sentences = parse_sentences(getattr(args, "sentences", ""))
    return engines, steps_list, ref_seconds_list, sentences


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two 1D vectors cleanly in [-1.0, 1.0]."""
    if len(vec_a) != len(vec_b) or not vec_a:
        raise ValueError("Vectors must be non-empty and of equal length.")
    dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(float(a) * float(a) for a in vec_a))
    norm_b = math.sqrt(sum(float(b) * float(b) for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_a * norm_b)))


def compute_relative_similarity(
    score: float | None,
    upper: float | None,
    lower: float | None,
) -> float | None:
    """Scale raw speaker similarity onto [0, 1] using calibrated lower/upper bounds."""
    if score is None or upper is None or lower is None:
        return None
    if upper <= lower:
        return None
    rel = (score - lower) / (upper - lower)
    return max(0.0, min(1.0, rel))


_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_RE_1500 = re.compile(r"(?<!\d)15\s*00(?!\d)")


def normalize_for_wer(text: str) -> list[str]:
    s = unicodedata.normalize("NFC", (text or "").casefold())
    s = s.replace("\u093c", "").replace("\u0901", "\u0902").translate(_DEVANAGARI_DIGITS)
    s = _RE_1500.sub(" पंद्रह सौ ", s)
    cleaned = "".join(" " if unicodedata.category(ch).startswith(("P", "S")) else ch for ch in s)
    return [tok for tok in cleaned.split() if tok]


def has_stt_repetition_loop(hypothesis: str, min_repeats: int = 3) -> bool:
    """Return True if hypothesis repeats any 1-, 2-, or 3-gram >= `min_repeats` times in a row."""
    tokens = normalize_for_wer(hypothesis)
    total = len(tokens)
    for n in (1, 2, 3):
        if total < n * min_repeats:
            continue
        for i in range(0, total - n * min_repeats + 1):
            gram = tokens[i : i + n]
            count = 1
            while i + (count + 1) * n <= total and tokens[i + count * n : i + (count + 1) * n] == gram:
                count += 1
                if count >= min_repeats:
                    return True
    return False


def compute_wer(reference: str, hypothesis: str) -> float:
    """Word Error Rate = (S + D + I) / max(len(ref_words), 1)."""
    ref_words = normalize_for_wer(reference)
    hyp_words = normalize_for_wer(hypothesis)
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    prev = list(range(len(hyp_words) + 1))
    for i, rw in enumerate(ref_words, 1):
        curr = [i]
        for j, hw in enumerate(hyp_words, 1):
            cost = 0 if rw == hw else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1] / float(len(ref_words))


def score_stt_wer(wer_reference: str, hypothesis: str, sentence_id: str) -> tuple[float | str, str]:
    """Compute WER against `wer_reference`, guarding against STT repetition loops.

    Returns (wer_value_or_'unreliable', note) where note is '', 'indicative', or 'unreliable'.
    """
    if has_stt_repetition_loop(hypothesis):
        return "unreliable", "unreliable"
    val = compute_wer(wer_reference, hypothesis)
    note = "indicative" if sentence_id in INDICATIVE_WER_IDS else ""
    return val, note


def trim_wav(src_path: Path, dst_path: Path, max_seconds: float) -> float:
    """Trim a WAV (or ffmpeg-decodable audio) file to at most `max_seconds` mono PCM WAV."""
    if max_seconds <= 0:
        raise ValueError("max_seconds must be > 0")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with wave.open(str(src_path), "rb") as r:
            ch = r.getnchannels()
            sw = r.getsampwidth()
            sr = r.getframerate()
            total_frames = r.getnframes()
            keep_frames = min(total_frames, int(round(max_seconds * sr)))
            raw_frames = r.readframes(keep_frames)
        if ch == 1 and sw == 2:
            with wave.open(str(dst_path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(raw_frames)
            return keep_frames / float(sr)
    except wave.Error:
        pass

    import omnivoice_preview

    wav_24k, sec = omnivoice_preview._convert_to_wav_16k_mono(
        src_path.read_bytes(), max_seconds=float(max_seconds), sample_rate=24000
    )
    dst_path.write_bytes(wav_24k)
    return sec


@register_engine("omnivoice", supports_steps=True)
def _run_omnivoice(
    ref_wav_path: Path,
    ref_text: str,
    sentence_text: str,
    language: str,
    steps: int | None,
    state: dict,
) -> bytes:
    import soundfile

    import omnivoice_preview

    engine = state.get("engine")
    if engine is None:
        engine = omnivoice_preview._engine()
        state["engine"] = engine

    cache_key = str(ref_wav_path)
    prompts = state.setdefault("prompts", {})
    prompt = prompts.get(cache_key)
    if prompt is None:
        prompt = engine.create_voice_clone_prompt(
            ref_audio=str(ref_wav_path),
            ref_text=ref_text,
            preprocess_prompt=True,
        )
        prompts[cache_key] = prompt

    gen_lang = None if language == "hinglish" else language
    kwargs: dict = {
        "text": sentence_text,
        "language": gen_lang,
        "voice_clone_prompt": prompt,
        "normalize_text": False,
    }
    if steps is not None:
        kwargs["num_step"] = int(steps)
    audio = engine.generate(**kwargs)[0]
    if not len(audio):
        raise RuntimeError("OmniVoice returned empty audio")
    out = io.BytesIO()
    soundfile.write(out, audio, engine.sampling_rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


def _cleanup_openvoice(state: dict) -> None:
    import cloning

    for cid in state.get("clone_ids", {}).values():
        try:
            cloning.delete_clone(cid)
        except Exception:
            pass


@register_engine("openvoice", supports_steps=False, cleanup_fn=_cleanup_openvoice)
def _run_openvoice(
    ref_wav_path: Path,
    ref_text: str,
    sentence_text: str,
    language: str,
    steps: int | None,
    state: dict,
) -> bytes:
    _ = (ref_text, steps)
    import cloning
    import omnivoice_preview
    import voice

    if reason := cloning.missing():
        raise RuntimeError(f"OpenVoice unavailable: {reason}")
    if not voice._allow_external_tts():
        raise RuntimeError("OpenVoice requires ALLOW_EXTERNAL_TTS=true for Edge base speech")

    cache_key = str(ref_wav_path)
    clone_ids = state.setdefault("clone_ids", {})
    clone_id = clone_ids.get(cache_key)
    if clone_id is None:
        clone_id = f"bench_{uuid.uuid4().hex[:12]}"
        cloning.enroll_sample(str(ref_wav_path), clone_id)
        clone_ids[cache_key] = clone_id

    locale = "en" if language == "en" else "hi"
    base_vid = voice.EDGE_BY_LANGUAGE.get(locale, voice.EDGE_BY_LANGUAGE["hi"])
    base_audio = asyncio.run(voice._edge_speak(sentence_text, base_vid, locale))
    converted_mp3 = cloning.convert(
        base_audio, clone_id, tau=0.20, text=sentence_text, save_to_db=False
    )
    wav_24k, _ = omnivoice_preview._convert_to_wav_16k_mono(
        converted_mp3, max_seconds=60.0, sample_rate=24000
    )
    return wav_24k


def default_negative_synthesizer(sentence_text: str, language: str) -> bytes:
    """Synthesize negative-speaker baseline audio using the existing Edge/Sarvam base TTS."""
    import omnivoice_preview
    import voice

    locale = "en" if language == "en" else "hi"
    provider = voice._current_provider() or "edge"
    if provider in ("none", "disabled", "text-only", ""):
        provider = "edge"
    base_vid = voice._default_voice_for(provider, locale)
    audio_bytes = asyncio.run(
        voice._speak_with(provider, sentence_text, base_vid, locale, allow_fallback=True)
    )
    wav_24k, _ = omnivoice_preview._convert_to_wav_16k_mono(
        audio_bytes, max_seconds=60.0, sample_rate=24000
    )
    return wav_24k


def create_ecapa_embedder():
    """Load SpeechBrain ECAPA-TDNN speaker embedding extractor on CPU."""
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from speechbrain.inference.speaker import EncoderClassifier
    from speechbrain.utils.fetching import LocalStrategy

    cache_dir = os.path.join(tempfile.gettempdir(), "vf_speechbrain_ecapa")
    clf = EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=cache_dir,
        run_opts={"device": "cpu"},
        local_strategy=LocalStrategy.COPY,
    )

    def _embed(wav_path: Path) -> list[float]:
        import soundfile
        import torch
        import torchaudio

        samples, sr = soundfile.read(str(wav_path), dtype="float32", always_2d=True)
        mono = torch.from_numpy(samples.mean(axis=1)).unsqueeze(0)
        if sr != 16000:
            mono = torchaudio.functional.resample(mono, orig_freq=sr, new_freq=16000)
        with torch.no_grad():
            emb = clf.encode_batch(mono)
        return emb.squeeze().cpu().tolist()

    return "speechbrain ECAPA-TDNN (speechbrain/spkrec-ecapa-voxceleb)", _embed


def create_whisper_small_stt():
    """Create local Whisper 'small' transcriber (uses brain.transcribe only if ALLOW_EXTERNAL_STT)."""
    allow_ext = os.getenv("ALLOW_EXTERNAL_STT", "false").strip().lower() in ("true", "1", "yes")
    if allow_ext:
        import brain

        def _ext_stt(wav_bytes: bytes, language: str) -> str:
            lang_hint = "en" if language == "en" else "hi"
            return asyncio.run(brain.transcribe(wav_bytes, filename="bench.wav", language=lang_hint))

        return "external STT via brain.transcribe (ALLOW_EXTERNAL_STT=true)", _ext_stt

    from faster_whisper import WhisperModel

    model = WhisperModel("small", device="cpu", compute_type="int8")

    def _local_small_stt(wav_bytes: bytes, language: str) -> str:
        lang_hint = "en" if language == "en" else "hi"
        segs, _ = model.transcribe(
            io.BytesIO(wav_bytes),
            beam_size=5,
            temperature=0.0,
            language=lang_hint,
            vad_filter=False,
        )
        return " ".join(s.text.strip() for s in segs if getattr(s, "text", "").strip()).strip()

    return "local faster-whisper small (no external calls)", _local_small_stt


def find_step_plateau(step_similarities: list[tuple[int, float]], min_delta: float = 0.01) -> int | None:
    """Return the earliest step count after which similarity improves by < `min_delta`."""
    if not step_similarities:
        return None
    ordered = sorted(step_similarities, key=lambda x: x[0])
    best_step, best_sim = ordered[0]
    for step, sim in ordered[1:]:
        if (sim - best_sim) >= min_delta:
            best_step = step
            best_sim = sim
    return best_step


def estimate_remaining_seconds(
    remaining_tasks: list[tuple[str, int | None]],
    measured_by_engine: dict[str, list[float]],
) -> float:
    """Estimate remaining seconds from already-measured latencies or fixed heuristic guesses."""
    total = 0.0
    for eng_name, step in remaining_tasks:
        samples = measured_by_engine.get(eng_name)
        if samples:
            total += statistics.mean(samples)
        elif eng_name == "omnivoice":
            s = float(step or 16)
            total += 45.0 * (s / 16.0)
        else:
            total += 3.0
    return total


def _fmt_duration(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    mins, rem = divmod(secs, 60)
    if mins >= 60:
        hrs, mins = divmod(mins, 60)
        return f"{hrs}h {mins:02d}m {rem:02d}s"
    if mins > 0:
        return f"{mins}m {rem:02d}s"
    return f"{rem}s"


def _sort_rows(rows: list[dict]) -> list[dict]:
    def _sort_key(r: dict):
        rel = r.get("relative_similarity")
        sim = r.get("similarity")
        return (
            rel is not None,
            rel if rel is not None else -999.0,
            sim is not None,
            sim if sim is not None else -999.0,
        )

    return sorted(rows, key=_sort_key, reverse=True)


def _format_wer_cell(r: dict, *, include_note: bool = False) -> str:
    w = r.get("wer")
    note = r.get("wer_note") or ""
    if w is None or w == "":
        return "-"
    if w == "unreliable":
        return "unreliable"
    val_str = f"{float(w):.4f}"
    if include_note and note:
        return f"{val_str} ({note})"
    return val_str


def write_results_csv(rows: list[dict], path: Path) -> None:
    fieldnames = [
        "engine",
        "steps",
        "ref_seconds",
        "sentence_id",
        "sentence",
        "similarity",
        "relative_similarity",
        "wer",
        "wer_note",
        "latency_s",
        "wav_file",
        "error",
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            rel = r.get("relative_similarity")
            w = r.get("wer")
            if w is None:
                wer_str = ""
            elif w == "unreliable":
                wer_str = "unreliable"
            else:
                wer_str = f"{float(w):.4f}"
            writer.writerow({
                "engine": r["engine"],
                "steps": "" if r["steps"] is None else r["steps"],
                "ref_seconds": r["ref_seconds"],
                "sentence_id": r["sentence_id"],
                "sentence": r["sentence"],
                "similarity": "" if r["similarity"] is None else f"{r['similarity']:.4f}",
                "relative_similarity": "" if rel is None else f"{rel:.4f}",
                "wer": wer_str,
                "wer_note": r.get("wer_note") or "",
                "latency_s": "" if r["latency_s"] is None else f"{r['latency_s']:.3f}",
                "wav_file": r["wav_file"],
                "error": r["error"] or "",
            })


def write_results_md(rows: list[dict], summary_lines: list[str], path: Path) -> None:
    lines = [
        "# Voice Clone Quality Benchmark Results",
        "",
        "| Engine | Steps | Ref (s) | Sentence ID | Relative Similarity | Similarity | WER | Latency (s) | WAV | Error |",
        "|---|---:|---:|---|---:|---:|---:|---:|---|---|",
    ]
    for r in rows:
        steps_s = "-" if r["steps"] is None else str(r["steps"])
        rel = r.get("relative_similarity")
        rel_s = "-" if rel is None else f"{rel:.4f}"
        sim_s = "-" if r["similarity"] is None else f"{r['similarity']:.4f}"
        wer_s = _format_wer_cell(r, include_note=True)
        lat_s = "-" if r["latency_s"] is None else f"{r['latency_s']:.2f}"
        lines.append(
            f"| {r['engine']} | {steps_s} | {r['ref_seconds']} | {r['sentence_id']} | "
            f"{rel_s} | {sim_s} | {wer_s} | {lat_s} | `{r['wav_file']}` | {r['error'] or ''} |"
        )
    lines.extend(["", "## Summary", ""])
    lines.extend(f"- {ln}" for ln in summary_lines)
    lines.extend(["", f"> {PROXY_DISCLAIMER}", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def write_listening_html(
    rows: list[dict],
    summary_lines: list[str],
    path: Path,
    *,
    upper: float | None = None,
    lower: float | None = None,
) -> None:
    """Write a pure local offline index.html listening page sorted by relative_similarity."""
    row_html: list[str] = []
    for r in rows:
        wav_file = r.get("wav_file") or ""
        steps_s = "-" if r["steps"] is None else str(r["steps"])
        rel = r.get("relative_similarity")
        rel_s = "-" if rel is None else f"{rel:.4f}"
        sim_s = "-" if r["similarity"] is None else f"{r['similarity']:.4f}"
        wer_s = _format_wer_cell(r, include_note=True)
        lat_s = "-" if r["latency_s"] is None else f"{r['latency_s']:.2f}s"
        if wav_file:
            player_html = (
                f'<audio controls preload="none" src="{html.escape(wav_file, quote=True)}"></audio>'
            )
        else:
            player_html = f'<span class="err">{html.escape(r.get("error") or "failed")}</span>'
        row_html.append(
            "<tr>"
            f"<td>{html.escape(str(r['engine']))}</td>"
            f"<td>{html.escape(steps_s)}</td>"
            f"<td>{html.escape(str(r['ref_seconds']))}s</td>"
            f"<td>{html.escape(str(r['sentence_id']))}</td>"
            f"<td>{html.escape(lat_s)}</td>"
            f"<td><strong>{html.escape(rel_s)}</strong> <small>({html.escape(sim_s)})</small></td>"
            f"<td>{html.escape(wer_s)}</td>"
            f"<td>{player_html}</td>"
            "</tr>"
        )

    cal_info = (
        f"upper={upper:.4f}" if upper is not None else "upper=N/A"
    ) + ", " + (f"lower={lower:.4f}" if lower is not None else "lower=N/A")

    summary_items = "".join(f"<li>{html.escape(ln)}</li>" for ln in summary_lines)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>VoiceFlow Clone Benchmark Listening Page</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px; color: #111827; background: #f8fafc; }}
  h1 {{ margin: 0 0 6px 0; font-size: 20px; }}
  .note {{ background: #fef3c7; border: 1px solid #f59e0b; padding: 10px 12px; border-radius: 6px; margin: 12px 0; font-size: 13px; }}
  .cal {{ color: #475569; font-size: 13px; margin-bottom: 12px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; vertical-align: middle; }}
  th {{ background: #eff6ff; color: #1e3a8a; }}
  tr:nth-child(even) td {{ background: #f8fafc; }}
  audio {{ width: 240px; height: 32px; }}
  .err {{ color: #b91c1c; font-size: 12px; }}
</style>
</head>
<body>
  <h1>VoiceFlow Voice-Clone Quality Benchmark</h1>
  <div class="cal">Calibration: {html.escape(cal_info)}</div>
  <div class="note">{html.escape(PROXY_DISCLAIMER)}</div>
  <ul>{summary_items}</ul>
  <table>
    <thead>
      <tr>
        <th>Engine</th>
        <th>Steps</th>
        <th>Ref (s)</th>
        <th>Sentence</th>
        <th>Latency</th>
        <th>Rel Similarity (Raw)</th>
        <th>WER</th>
        <th>Audio</th>
      </tr>
    </thead>
    <tbody>
      {"".join(row_html)}
    </tbody>
  </table>
</body>
</html>
"""
    path.write_text(doc, encoding="utf-8")


def run_benchmark(
    *,
    ref_wav: Path,
    ref_text: str,
    engines: list[EngineAdapter],
    steps_list: list[int],
    ref_seconds_list: list[int],
    out_dir: Path = DEFAULT_OUT_DIR,
    ref_wav2: Path | None = None,
    negative_wav: Path | None = None,
    embed_fn: Callable[[Path], list[float]] | None = None,
    embed_backend_name: str | None = None,
    stt_fn: Callable[[bytes, str], str] | None = None,
    stt_backend_name: str | None = None,
    neg_synth_fn: Callable[[str, str], bytes] | None = None,
    sentences: list[tuple[str, str, str, str]] = BENCHMARK_SENTENCES,
    timestamp: str | None = None,
    grace_seconds: float = 5.0,
) -> tuple[Path, list[dict], list[str]]:
    if not ref_wav.is_file():
        raise FileNotFoundError(f"Reference WAV not found: {ref_wav}")
    if not (ref_text or "").strip():
        raise ValueError("--ref-text must contain the exact words spoken in --ref-wav")
    if ref_wav2 is not None and not ref_wav2.is_file():
        raise FileNotFoundError(f"Second reference WAV not found: {ref_wav2}")
    if negative_wav is not None and not negative_wav.is_file():
        raise FileNotFoundError(f"Negative WAV not found: {negative_wav}")

    if embed_fn is None:
        embed_backend_name, embed_fn = create_ecapa_embedder()
    else:
        embed_backend_name = embed_backend_name or "custom"
    if stt_fn is None:
        stt_backend_name, stt_fn = create_whisper_small_stt()
    else:
        stt_backend_name = stt_backend_name or "custom"

    print(f"Speaker similarity backend: {embed_backend_name}", flush=True)
    print(f"STT WER backend: {stt_backend_name}", flush=True)

    # Plan task list up front for accurate pre-run and live ETA reporting
    planned_tasks: list[tuple[str, int | None]] = []
    for adapter in engines:
        step_iter: list[int | None] = list(steps_list) if adapter.supports_steps else [None]
        for _ in ref_seconds_list:
            for step in step_iter:
                for _ in sentences:
                    planned_tasks.append((adapter.name, step))

    initial_eta = estimate_remaining_seconds(planned_tasks, {})
    print(
        f"Planned {len(planned_tasks)} syntheses. Estimated time (initial heuristic): "
        f"~{_fmt_duration(initial_eta)}.",
        flush=True,
    )
    if grace_seconds > 0:
        print(f"Starting in {int(round(grace_seconds))}s — press Ctrl+C to abort...", flush=True)
        time.sleep(grace_seconds)

    ts = timestamp or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = out_dir / ts
    run_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    measured_latencies: dict[str, list[float]] = {}
    upper: float | None = None
    lower: float | None = None

    with tempfile.TemporaryDirectory() as trim_tmp:
        trim_dir = Path(trim_tmp)
        trimmed_refs: dict[int, Path] = {}
        ref_embeddings: dict[int, list[float]] = {}
        for sec in ref_seconds_list:
            trimmed_path = trim_dir / f"ref_{sec}s.wav"
            trim_wav(ref_wav, trimmed_path, float(sec))
            trimmed_refs[sec] = trimmed_path
            ref_embeddings[sec] = embed_fn(trimmed_path)

        # Calibration: upper = cosine(ref, ref2)
        if ref_wav2 is not None:
            ref2_prepared = trim_dir / "ref2_full.wav"
            trim_wav(ref_wav2, ref2_prepared, 60.0)
            ref2_emb = embed_fn(ref2_prepared)
            upper = statistics.mean(
                cosine_similarity(ref_emb, ref2_emb) for ref_emb in ref_embeddings.values()
            )
            print(f"Calibration upper bound (cosine ref vs ref2): {upper:.4f}", flush=True)
        else:
            print("Calibration upper bound: N/A (--ref-wav2 not provided)", flush=True)

        # Calibration: lower = mean cosine(ref, negative clips)
        neg_embs: list[list[float]] = []
        if negative_wav is not None:
            neg_prepared = trim_dir / "negative.wav"
            trim_wav(negative_wav, neg_prepared, 60.0)
            neg_embs.append(embed_fn(neg_prepared))
        else:
            synth_neg = neg_synth_fn or default_negative_synthesizer
            for sid, lang, text_to_speak, _ in sentences:
                try:
                    neg_wav_bytes = synth_neg(text_to_speak, lang)
                    neg_p = trim_dir / f"neg_base_{sid}.wav"
                    neg_p.write_bytes(neg_wav_bytes)
                    neg_embs.append(embed_fn(neg_p))
                except Exception as exc:
                    print(
                        f"Calibration negative synthesis skipped for {sid}: {type(exc).__name__}",
                        flush=True,
                    )

        if neg_embs:
            neg_scores = [
                cosine_similarity(ref_emb, neg_emb)
                for ref_emb in ref_embeddings.values()
                for neg_emb in neg_embs
            ]
            lower = statistics.mean(neg_scores)
            print(f"Calibration lower bound (mean cosine ref vs negative): {lower:.4f}", flush=True)
        else:
            print("Calibration lower bound: N/A (no negative clips available)", flush=True)

        calibration_valid = upper is not None and lower is not None and upper > lower
        if upper is not None and lower is not None and upper <= lower:
            print(
                f"WARNING: Calibration upper <= lower ({upper:.4f} <= {lower:.4f}); "
                "leaving relative_similarity blank.",
                flush=True,
            )

        task_cursor = 0
        for adapter in engines:
            engine_state: dict = {}
            step_iter = list(steps_list) if adapter.supports_steps else [None]
            try:
                for sec in ref_seconds_list:
                    trimmed_ref = trimmed_refs[sec]
                    ref_emb = ref_embeddings[sec]
                    for step in step_iter:
                        step_tag = f"s{step}" if step is not None else "default"
                        for sid, lang, text_to_speak, wer_ref in sentences:
                            task_cursor += 1
                            wav_name = f"{adapter.name}_{step_tag}_ref{sec}s_{sid}.wav"
                            wav_out_path = run_dir / wav_name
                            t0 = time.perf_counter()
                            error_msg = ""
                            sim: float | None = None
                            rel_sim: float | None = None
                            wer_val: float | str | None = None
                            wer_note = ""
                            lat: float | None = None
                            try:
                                wav_bytes = adapter.synthesize_fn(
                                    trimmed_ref, ref_text, text_to_speak, lang, step, engine_state
                                )
                                lat = time.perf_counter() - t0
                                measured_latencies.setdefault(adapter.name, []).append(lat)
                                wav_out_path.write_bytes(wav_bytes)
                                gen_emb = embed_fn(wav_out_path)
                                sim = cosine_similarity(ref_emb, gen_emb)
                                if calibration_valid:
                                    rel_sim = compute_relative_similarity(sim, upper, lower)
                                hyp = stt_fn(wav_bytes, lang)
                                wer_val, wer_note = score_stt_wer(wer_ref, hyp, sid)
                            except Exception as exc:
                                lat = time.perf_counter() - t0
                                error_msg = f"{type(exc).__name__}: {exc}"
                                wav_name = ""

                            rem_eta = estimate_remaining_seconds(
                                planned_tasks[task_cursor:], measured_latencies
                            )
                            wer_disp = (
                                "unreliable"
                                if wer_val == "unreliable"
                                else (f"{wer_val:.4f}" if wer_val is not None else "ERR")
                            )
                            print(
                                f"[{adapter.name} steps={step or '-'} ref={sec}s {sid}] "
                                f"sim={f'{sim:.4f}' if sim is not None else 'ERR'} "
                                f"rel={f'{rel_sim:.4f}' if rel_sim is not None else '-'} "
                                f"wer={wer_disp} lat={lat:.2f}s eta_rem=~{_fmt_duration(rem_eta)} {error_msg}",
                                flush=True,
                            )
                            rows.append({
                                "engine": adapter.name,
                                "steps": step,
                                "ref_seconds": sec,
                                "sentence_id": sid,
                                "sentence": text_to_speak,
                                "similarity": sim,
                                "relative_similarity": rel_sim,
                                "wer": wer_val,
                                "wer_note": wer_note,
                                "latency_s": lat,
                                "wav_file": wav_name,
                                "error": error_msg,
                            })
            finally:
                if adapter.cleanup_fn is not None:
                    adapter.cleanup_fn(engine_state)

    sorted_rows = _sort_rows(rows)
    summary_lines: list[str] = [
        "Calibration: "
        + (f"upper={upper:.4f}" if upper is not None else "upper=N/A")
        + ", "
        + (f"lower={lower:.4f}" if lower is not None else "lower=N/A")
    ]
    for adapter in engines:
        erows = [r for r in sorted_rows if r["engine"] == adapter.name and r["similarity"] is not None]
        if not erows:
            summary_lines.append(f"{adapter.name}: no successful samples (see errors in results.csv)")
            continue
        best = erows[0]
        med_lat = statistics.median(r["latency_s"] for r in erows if r["latency_s"] is not None)
        reliable_wers = [
            float(r["wer"])
            for r in erows
            if isinstance(r.get("wer"), (int, float))
        ]
        med_wer_s = f"{statistics.median(reliable_wers):.4f}" if reliable_wers else "N/A"
        rel_s = f", rel={best['relative_similarity']:.4f}" if best.get("relative_similarity") is not None else ""
        summary_lines.append(
            f"{adapter.name}: best similarity={best['similarity']:.4f}{rel_s} "
            f"(steps={best['steps'] if best['steps'] is not None else '-'}, ref={best['ref_seconds']}s, sentence={best['sentence_id']}); "
            f"median latency={med_lat:.2f}s; median reliable WER={med_wer_s}"
        )
        if adapter.supports_steps:
            by_step: dict[int, list[float]] = {}
            for r in erows:
                if r["steps"] is not None:
                    by_step.setdefault(int(r["steps"]), []).append(float(r["similarity"]))
            step_means = [(st, sum(vals) / len(vals)) for st, vals in sorted(by_step.items())]
            plateau = find_step_plateau(step_means)
            if plateau is not None:
                summary_lines.append(
                    f"{adapter.name}: similarity stops improving meaningfully after step={plateau} "
                    f"(delta < 0.01; mean by step: "
                    + ", ".join(f"{st}:{m:.4f}" for st, m in step_means)
                    + ")"
                )

    write_results_csv(sorted_rows, run_dir / "results.csv")
    write_results_md(sorted_rows, summary_lines, run_dir / "results.md")
    write_listening_html(sorted_rows, summary_lines, run_dir / "index.html", upper=upper, lower=lower)

    print("\n=== Benchmark Summary ===", flush=True)
    for ln in summary_lines:
        print(f"- {ln}", flush=True)
    print(f"Artifacts saved to: {run_dir} (open index.html to listen)", flush=True)
    print(PROXY_DISCLAIMER, flush=True)

    return run_dir, sorted_rows, summary_lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VoiceFlow voice-clone quality benchmark (calibrated similarity, safer WER, listening page)."
    )
    parser.add_argument("--ref-wav", required=True, help="Path to your own reference voice WAV/audio.")
    parser.add_argument(
        "--ref-text",
        required=True,
        help="Exact words spoken in the reference clip (written by you, NOT ASR output).",
    )
    parser.add_argument(
        "--ref-wav2",
        default=None,
        help="Optional second REAL recording of the same speaker for upper-bound calibration.",
    )
    parser.add_argument(
        "--negative-wav",
        default=None,
        help="Optional recording of a different speaker for lower-bound calibration (defaults to base TTS).",
    )
    parser.add_argument(
        "--engines",
        default="omnivoice,openvoice",
        help="Comma-separated engine adapters (default: omnivoice,openvoice).",
    )
    parser.add_argument(
        "--steps",
        default="12,16,24,32",
        help="Comma-separated step counts for OmniVoice (default: 12,16,24,32).",
    )
    parser.add_argument(
        "--ref-seconds",
        default="3,6,10",
        help="Comma-separated reference trim lengths in seconds (default: 3,6,10).",
    )
    parser.add_argument(
        "--sentences",
        default="",
        help="Comma-separated sentence IDs to run (default: all: hi,hinglish,en,hi_numbers).",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Shortcut for --steps 16 --ref-seconds 6 --sentences hi,hinglish.",
    )
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help="Base output directory for timestamped WAVs + CSV + MD + index.html.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    adapters, steps_list, ref_seconds_list, sentences = resolve_run_options(args)
    run_benchmark(
        ref_wav=Path(args.ref_wav),
        ref_text=args.ref_text,
        engines=adapters,
        steps_list=steps_list,
        ref_seconds_list=ref_seconds_list,
        out_dir=Path(args.out_dir),
        ref_wav2=Path(args.ref_wav2) if args.ref_wav2 else None,
        negative_wav=Path(args.negative_wav) if args.negative_wav else None,
        sentences=sentences,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
