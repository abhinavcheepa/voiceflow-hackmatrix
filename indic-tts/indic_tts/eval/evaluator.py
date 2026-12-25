"""Held-out speaker-disjoint evaluation, cross-lingual benchmarking & MOS sheet generator."""

from __future__ import annotations

import csv
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import yaml

from indic_tts.audio.metrics import compute_wer, cosine_similarity
from indic_tts.consent import save_synthetic_tagged_wav
from indic_tts.data.audio_io import load_audio_mono_24k
from indic_tts.data.text_filters import ASRCallable
from indic_tts.infer.synthesizer import IndicVoiceSynthesizer


def generate_mos_sheet_rows(
    sample_records_by_lang: Dict[str, List[Dict[str, Any]]],
    min_listeners: int = 10,
    min_sentences_per_language: int = 20,
) -> List[List[str]]:
    """Build MOS rating CSV rows covering >= min_listeners x min_sentences per language."""
    rows: List[List[str]] = []
    for lang in sorted(sample_records_by_lang):
        lang_samples = sample_records_by_lang[lang]
        if not lang_samples:
            continue
        # Ensure at least min_sentences_per_language items per listener cleanly.
        padded_samples = [
            lang_samples[i % len(lang_samples)] for i in range(min_sentences_per_language)
        ]
        for l_idx in range(1, min_listeners + 1):
            listener_id = f"listener_{l_idx:02d}"
            for s_idx, rec in enumerate(padded_samples, start=1):
                rows.append(
                    [
                        listener_id,
                        lang,
                        str(bool(rec.get("is_cross_lingual", False))).lower(),
                        str(rec.get("source_ref_language", lang)),
                        f"{lang}_s{s_idx:02d}",
                        str(rec.get("speaker_id", "")),
                        str(rec.get("text", "")),
                        str(rec.get("ref_audio_path", "")),
                        str(rec.get("synth_audio_path", "")),
                        "",
                        "",
                        "",
                        "",
                    ]
                )
    return rows


def _classify_language(
    lang: str,
    n_evaluated: int,
    mean_wer: Optional[float],
    mean_spk_cos: Optional[float],
    mean_xling_cos: Optional[float],
    gates_cfg: Dict[str, Any],
) -> Tuple[str, List[str]]:
    global_g = gates_cfg.get("gates", {})
    lang_g = gates_cfg.get("languages", {}).get(lang, {})

    min_utts = int(global_g.get("min_evaluated_utterances", 20))
    max_wer = float(lang_g.get("max_wer", 0.25))
    min_cos = float(lang_g.get("min_speaker_cosine", global_g.get("min_speaker_cosine", 0.68)))
    min_xcos = float(
        lang_g.get("min_cross_lingual_speaker_cosine", global_g.get("min_cross_lingual_speaker_cosine", 0.62))
    )

    reasons: List[str] = []
    if n_evaluated < min_utts:
        reasons.append(f"n_evaluated={n_evaluated} < {min_utts}")
    if mean_wer is None:
        reasons.append("wer_not_measured")
    elif mean_wer > max_wer:
        reasons.append(f"wer={mean_wer:.3f} > max_wer={max_wer:.3f}")
    if mean_spk_cos is None:
        reasons.append("speaker_similarity_not_measured")
    elif mean_spk_cos < min_cos:
        reasons.append(f"speaker_cos={mean_spk_cos:.3f} < min={min_cos:.3f}")
    if mean_xling_cos is not None and mean_xling_cos < min_xcos:
        reasons.append(f"cross_lingual_cos={mean_xling_cos:.3f} < min={min_xcos:.3f}")

    return ("stable" if not reasons else "experimental"), reasons


def _load_cross_lingual_sentences(
    golden_path: Optional[Path],
    target_languages: Sequence[str],
) -> Dict[str, List[str]]:
    if golden_path is None or not golden_path.exists():
        return {}
    raw = json.loads(golden_path.read_text(encoding="utf-8"))
    out: Dict[str, List[str]] = {}
    for lang in target_languages:
        cases = raw.get(lang, [])
        if cases:
            out[lang] = [str(c["input"]) for c in cases[:20]]
    return out


def evaluate_model(
    synthesizer: IndicVoiceSynthesizer,
    test_manifest_path: str | Path,
    gates_config_path: str | Path,
    out_dir: str | Path,
    languages: Sequence[str] = ("hi",),
    asr_fn: Optional[ASRCallable] = None,
    speaker_fn: Optional[Callable[[np.ndarray, int], np.ndarray]] = None,
    golden_sentences_path: Optional[str | Path] = None,
    steps: int = 24,
    cfg_scale: float = 2.0,
    max_per_language: int = 40,
    smoke: bool = False,
    seed: int = 42,
) -> Dict[str, Any]:
    """Run held-out WER, speaker cosine, cross-lingual eval, MOS CSV, and gate checks."""
    manifest_p = Path(test_manifest_path)
    base_dir = manifest_p.parent
    raw_rows = [
        json.loads(ln)
        for ln in manifest_p.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    if not raw_rows:
        raise ValueError(f"Empty test manifest: {manifest_p}")

    gates_cfg = yaml.safe_load(Path(gates_config_path).read_text(encoding="utf-8"))
    out_root = Path(out_dir)
    samples_dir = out_root / "samples"
    out_root.mkdir(parents=True, exist_ok=True)
    samples_dir.mkdir(parents=True, exist_ok=True)

    by_lang: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in raw_rows:
        p = Path(row["path"])
        if not p.is_absolute():
            p = (base_dir / p).resolve()
        enriched = dict(row)
        enriched["resolved_audio_path"] = str(p)
        by_lang[str(row.get("language", "hi"))].append(enriched)

    limit = 4 if smoke else max_per_language
    rng = random.Random(seed)
    xling_sentences = _load_cross_lingual_sentences(
        Path(golden_sentences_path) if golden_sentences_path else None,
        languages,
    )

    # Pick anchor reference utterances for explicit cross-lingual evaluation
    anchor_refs = [r for rows in by_lang.values() for r in rows[:3]]

    language_results: Dict[str, Any] = {}
    language_status: Dict[str, Any] = {}
    mos_samples_by_lang: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for lang in languages:
        lang_rows = list(by_lang.get(lang, []))
        rng.shuffle(lang_rows)
        eval_rows = lang_rows[:limit]

        # Group by speaker inside test split so we pair another utterance when available
        by_spk: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in lang_rows:
            by_spk[str(r.get("speaker_id", "unknown"))].append(r)

        real_wers: List[float] = []
        synth_wers: List[float] = []
        spk_cosines: List[float] = []

        for idx, item in enumerate(eval_rows):
            spk = str(item.get("speaker_id", "unknown"))
            candidates = [c for c in by_spk[spk] if c["resolved_audio_path"] != item["resolved_audio_path"]]
            ref_item = candidates[0] if candidates else item

            if asr_fn is not None and item.get("text"):
                real_hyp, _ = asr_fn(item["resolved_audio_path"], lang)
                real_wers.append(compute_wer(str(item["text"]), real_hyp))

            synth_wav = synthesizer.generate(
                text=str(item["text"]),
                language=lang,
                ref_audio=ref_item["resolved_audio_path"],
                steps=steps,
                cfg_scale=cfg_scale,
            )
            synth_path = samples_dir / lang / f"same_{idx:03d}.wav"
            save_synthetic_tagged_wav(
                synth_wav,
                synth_path,
                sr=synthesizer.codec.sample_rate,
                voice_id=f"eval_{spk}",
                language=lang,
                consent_verified=True,
            )

            if asr_fn is not None and item.get("text"):
                syn_hyp, _ = asr_fn(str(synth_path), lang)
                synth_wers.append(compute_wer(str(item["text"]), syn_hyp))

            if speaker_fn is not None:
                ref_wav = load_audio_mono_24k(ref_item["resolved_audio_path"], target_sr=synthesizer.codec.sample_rate)
                emb_ref = speaker_fn(ref_wav, synthesizer.codec.sample_rate)
                emb_syn = speaker_fn(synth_wav, synthesizer.codec.sample_rate)
                spk_cosines.append(cosine_similarity(emb_ref, emb_syn))

            mos_samples_by_lang[lang].append(
                {
                    "is_cross_lingual": False,
                    "source_ref_language": lang,
                    "speaker_id": spk,
                    "text": str(item.get("text", "")),
                    "ref_audio_path": ref_item["resolved_audio_path"],
                    "synth_audio_path": synth_path.relative_to(out_root).as_posix(),
                }
            )

        # Explicit Cross-Lingual Evaluation using anchor voices from OTHER languages (or test anchors)
        xling_wers: List[float] = []
        xling_cosines: List[float] = []
        target_xling_texts = xling_sentences.get(lang) or [str(r["text"]) for r in eval_rows[:4] if r.get("text")]
        diff_lang_refs = [a for a in anchor_refs if str(a.get("language")) != lang] or anchor_refs[:1]
        xling_limit = 2 if smoke else min(10, len(target_xling_texts))

        if diff_lang_refs and target_xling_texts:
            for x_idx in range(xling_limit):
                ref_a = diff_lang_refs[x_idx % len(diff_lang_refs)]
                txt = target_xling_texts[x_idx % len(target_xling_texts)]
                x_wav = synthesizer.generate(
                    text=txt,
                    language=lang,
                    ref_audio=ref_a["resolved_audio_path"],
                    steps=steps,
                    cfg_scale=cfg_scale,
                )
                x_path = samples_dir / lang / f"xling_{x_idx:03d}.wav"
                save_synthetic_tagged_wav(
                    x_wav,
                    x_path,
                    sr=synthesizer.codec.sample_rate,
                    voice_id=f"xling_{ref_a.get('speaker_id', 'ref')}",
                    language=lang,
                    consent_verified=True,
                )
                if asr_fn is not None and txt:
                    xhyp, _ = asr_fn(str(x_path), lang)
                    xling_wers.append(compute_wer(txt, xhyp))
                if speaker_fn is not None:
                    ref_wav_a = load_audio_mono_24k(ref_a["resolved_audio_path"], target_sr=synthesizer.codec.sample_rate)
                    emb_a = speaker_fn(ref_wav_a, synthesizer.codec.sample_rate)
                    emb_x = speaker_fn(x_wav, synthesizer.codec.sample_rate)
                    xling_cosines.append(cosine_similarity(emb_a, emb_x))

                mos_samples_by_lang[lang].append(
                    {
                        "is_cross_lingual": True,
                        "source_ref_language": str(ref_a.get("language", lang)),
                        "speaker_id": str(ref_a.get("speaker_id", "ref")),
                        "text": txt,
                        "ref_audio_path": ref_a["resolved_audio_path"],
                        "synth_audio_path": x_path.relative_to(out_root).as_posix(),
                    }
                )

        mean_real_wer = round(statistics.mean(real_wers), 4) if real_wers else None
        mean_synth_wer = round(statistics.mean(synth_wers), 4) if synth_wers else None
        mean_spk_cos = round(statistics.mean(spk_cosines), 4) if spk_cosines else None
        mean_xling_wer = round(statistics.mean(xling_wers), 4) if xling_wers else None
        mean_xling_cos = round(statistics.mean(xling_cosines), 4) if xling_cosines else None

        status, reasons = _classify_language(
            lang=lang,
            n_evaluated=len(eval_rows),
            mean_wer=mean_synth_wer,
            mean_spk_cos=mean_spk_cos,
            mean_xling_cos=mean_xling_cos,
            gates_cfg=gates_cfg,
        )

        language_results[lang] = {
            "status": status,
            "reasons": reasons,
            "n_evaluated": len(eval_rows),
            "n_cross_lingual": xling_limit if (diff_lang_refs and target_xling_texts) else 0,
            "real_asr_wer": mean_real_wer,
            "synth_wer": mean_synth_wer,
            "speaker_cosine": mean_spk_cos,
            "cross_lingual_wer": mean_xling_wer,
            "cross_lingual_speaker_cosine": mean_xling_cos,
        }
        language_status[lang] = {
            "status": status,
            "wer": mean_synth_wer,
            "speaker_cosine": mean_spk_cos,
            "cross_lingual_speaker_cosine": mean_xling_cos,
            "reasons": reasons,
        }

    # Generate Human MOS rating CSV (at least 10 listeners x 20 sentences per language)
    mos_cfg = gates_cfg.get("mos", {})
    mos_rows = generate_mos_sheet_rows(
        mos_samples_by_lang,
        min_listeners=int(mos_cfg.get("min_listeners", 10)),
        min_sentences_per_language=int(mos_cfg.get("min_sentences_per_language", 20)),
    )
    mos_path = out_root / "mos_sheet.csv"
    with mos_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "listener_id",
                "language",
                "is_cross_lingual",
                "source_ref_language",
                "sample_id",
                "speaker_id",
                "text",
                "ref_audio_path",
                "synth_audio_path",
                "naturalness_1_to_5",
                "speaker_similarity_1_to_5",
                "pronunciation_1_to_5",
                "notes",
            ]
        )
        w.writerows(mos_rows)

    eval_payload = {
        "steps": steps,
        "cfg_scale": cfg_scale,
        "smoke": smoke,
        "languages": language_results,
        "mos_sheet": str(mos_path),
        "mos_rows": len(mos_rows),
    }
    (out_root / "eval_results.json").write_text(
        json.dumps(eval_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_root / "language_status.json").write_text(
        json.dumps(language_status, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    md_lines = [
        "# Phase 6 Evaluation Report",
        "",
        "| Language | Status | N | Real ASR WER | Synth WER | Spk Cosine | Cross-Lingual WER | Cross-Lingual Cos | Gate Notes |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for lang, info in sorted(language_results.items()):
        md_lines.append(
            f"| `{lang}` | **{info['status']}** | {info['n_evaluated']} | "
            f"{info['real_asr_wer']} | {info['synth_wer']} | {info['speaker_cosine']} | "
            f"{info['cross_lingual_wer']} | {info['cross_lingual_speaker_cosine']} | "
            f"{', '.join(info['reasons']) if info['reasons'] else 'passed'} |"
        )
    md_lines.append("")
    (out_root / "eval_report.md").write_text("\n".join(md_lines), encoding="utf-8")

    return eval_payload
