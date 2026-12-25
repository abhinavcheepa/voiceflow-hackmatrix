"""Config-driven Phase 1 dataset preparation, filtering, speaker-disjoint splitting, and stats."""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import yaml

from .audio_io import (
    compute_audio_metrics,
    load_audio_mono_24k,
    save_pcm16_wav,
    split_long_segment,
    trim_silence_vad,
)
from .text_filters import (
    ASRCallable,
    WhisperTranscriber,
    chars_per_second,
    is_target_script_valid,
    normalize_for_dedupe,
    normalize_text,
    resolve_transcript,
)


@dataclass(frozen=True)
class SourceSpec:
    """Approved corpus configuration."""

    key: str
    display_name: str
    licence: str
    quality_tier: str
    enabled: bool = True


@dataclass(frozen=True)
class LanguageSpec:
    """Per-language script and dataset mapping loaded purely from YAML config."""

    code: str
    name: str
    unicode_ranges: List[Tuple[int, int]]
    whisper_language: str
    indicvoices_config: str = ""
    common_voice_code: str = ""


@dataclass
class DataPipelineConfig:
    """Validated Phase 1 pipeline settings parsed from YAML."""

    seed: int
    active_languages: List[str]
    target_sample_rate: int
    channels: int
    sample_width_bytes: int
    peak_normalize_dbfs: float
    min_duration_sec: float
    max_duration_sec: float
    vad: Dict[str, float]
    filters: Dict[str, Any]
    asr_fallback: Dict[str, Any]
    splits: Dict[str, Any]
    approved_licences: Set[str]
    sources: Dict[str, SourceSpec] = field(default_factory=dict)
    language_specs: Dict[str, LanguageSpec] = field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: str | Path) -> "DataPipelineConfig":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        sources = {
            key: SourceSpec(
                key=key,
                display_name=str(val.get("display_name", key)),
                licence=str(val["licence"]),
                quality_tier=str(val["quality_tier"]),
                enabled=bool(val.get("enabled", True)),
            )
            for key, val in raw.get("sources", {}).items()
        }
        language_specs = {
            code: LanguageSpec(
                code=code,
                name=str(spec["name"]),
                unicode_ranges=[(int(r[0]), int(r[1])) for r in spec["unicode_ranges"]],
                whisper_language=str(spec.get("whisper_language", code)),
                indicvoices_config=str(spec.get("indicvoices_config", "")),
                common_voice_code=str(spec.get("common_voice_code", code)),
            )
            for code, spec in raw.get("language_specs", {}).items()
        }
        audio = raw["audio"]
        return cls(
            seed=int(raw.get("seed", 42)),
            active_languages=[str(lang) for lang in raw.get("active_languages", [])],
            target_sample_rate=int(audio.get("target_sample_rate", 24000)),
            channels=int(audio.get("channels", 1)),
            sample_width_bytes=int(audio.get("sample_width_bytes", 2)),
            peak_normalize_dbfs=float(audio.get("peak_normalize_dbfs", -1.0)),
            min_duration_sec=float(audio.get("min_duration_sec", 3.0)),
            max_duration_sec=float(audio.get("max_duration_sec", 20.0)),
            vad=dict(raw.get("vad", {})),
            filters=dict(raw.get("filters", {})),
            asr_fallback=dict(raw.get("asr_fallback", {})),
            splits=dict(raw.get("splits", {"train": 0.90, "val": 0.05, "test": 0.05})),
            approved_licences={str(x) for x in raw.get("approved_licences", [])},
            sources=sources,
            language_specs=language_specs,
        )


def validate_record_licence(
    record: Dict[str, Any],
    config: DataPipelineConfig,
) -> SourceSpec:
    """Fail closed if a source or licence is unapproved, copyleft (-SA), NC, or UNVERIFIED."""
    source_key = str(record.get("source", "")).strip()
    licence = str(record.get("licence", "")).strip()
    if source_key not in config.sources:
        raise ValueError(f"Unapproved or unknown source '{source_key}'")
    spec = config.sources[source_key]
    if not spec.enabled:
        raise ValueError(f"Disabled source '{source_key}' cannot be ingested")

    upper = licence.upper()
    if "UNVERIFIED" in upper or "-SA" in upper or "-NC" in upper:
        raise ValueError(f"Forbidden licence '{licence}' for source '{source_key}'")
    if licence not in config.approved_licences or licence != spec.licence:
        raise ValueError(
            f"Licence mismatch for source '{source_key}': got '{licence}', expected '{spec.licence}'"
        )
    return spec


def _assign_speaker_splits(
    entries: List[Dict[str, Any]],
    splits_cfg: Dict[str, Any],
    seed: int,
) -> Dict[str, List[Dict[str, Any]]]:
    """Assign each speaker exclusively to train, val, or test per language."""
    val_ratio = float(splits_cfg.get("val", 0.05))
    test_ratio = float(splits_cfg.get("test", 0.05))

    by_lang: Dict[str, Dict[str, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for item in entries:
        by_lang[item["language"]][item["speaker_id"]].append(item)

    rng = random.Random(seed)
    split_rows: Dict[str, List[Dict[str, Any]]] = {"train": [], "val": [], "test": []}

    for lang in sorted(by_lang):
        speakers = sorted(by_lang[lang].keys())
        rng.shuffle(speakers)
        speaker_durs = {
            spk: sum(float(r["duration"]) for r in by_lang[lang][spk]) for spk in speakers
        }
        total_dur = sum(speaker_durs.values())
        target_test = total_dur * test_ratio
        target_val = total_dur * val_ratio

        test_dur = 0.0
        val_dur = 0.0
        assigned: Dict[str, str] = {}

        if len(speakers) >= 3:
            # Put smaller speakers first when guaranteeing >=1 val/test speaker cleanly.
            ordered_for_eval = sorted(speakers, key=lambda s: (speaker_durs[s], s))
            assigned[ordered_for_eval[0]] = "test"
            test_dur += speaker_durs[ordered_for_eval[0]]
            assigned[ordered_for_eval[1]] = "val"
            val_dur += speaker_durs[ordered_for_eval[1]]

        for spk in speakers:
            if spk in assigned:
                continue
            dur = speaker_durs[spk]
            if test_dur < target_test and (len(speakers) - len(assigned)) > 1:
                assigned[spk] = "test"
                test_dur += dur
            elif val_dur < target_val and (len(speakers) - len(assigned)) > 1:
                assigned[spk] = "val"
                val_dur += dur
            else:
                assigned[spk] = "train"

        for spk, split_name in assigned.items():
            split_rows[split_name].extend(by_lang[lang][spk])

    # Sanity check: speaker-disjoint guarantee.
    spk_sets = {name: {(r["language"], r["speaker_id"]) for r in rows} for name, rows in split_rows.items()}
    if (spk_sets["train"] & spk_sets["val"]) or (spk_sets["train"] & spk_sets["test"]) or (spk_sets["val"] & spk_sets["test"]):
        raise RuntimeError("Speaker-disjoint split invariant violated")
    return split_rows


def load_raw_records(inputs: Iterable[str | Path]) -> List[Dict[str, Any]]:
    """Load raw JSONL manifest rows, resolving relative audio paths against manifest parent."""
    records: List[Dict[str, Any]] = []
    for item in inputs:
        manifest_path = Path(item)
        if manifest_path.is_dir():
            manifest_path = manifest_path / "raw_manifest.jsonl"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Raw manifest not found: {manifest_path}")
        base_dir = manifest_path.parent
        with manifest_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                row = json.loads(stripped)
                audio_p = Path(row["audio_path"])
                if not audio_p.is_absolute():
                    row["audio_path"] = str((base_dir / audio_p).resolve())
                records.append(row)
    return records


def format_stats_markdown(
    split_rows: Dict[str, List[Dict[str, Any]]],
    drop_counts: Counter,
    active_languages: List[str],
) -> str:
    """Render human-readable dataset statistics Markdown table."""
    all_rows = [r for rows in split_rows.values() for r in rows]
    langs = sorted({r["language"] for r in all_rows} | set(active_languages))

    lines = [
        "# IndicVoice Dataset Statistics",
        "",
        "## Summary by Language",
        "",
        "| Language | Total Hours | Segments | Speakers | Train (h / spk) | Val (h / spk) | Test (h / spk) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for lang in langs:
        lang_rows = [r for r in all_rows if r["language"] == lang]
        tot_h = sum(r["duration"] for r in lang_rows) / 3600.0
        tot_spk = len({r["speaker_id"] for r in lang_rows})
        parts = []
        for split_name in ("train", "val", "test"):
            s_rows = [r for r in split_rows[split_name] if r["language"] == lang]
            s_h = sum(r["duration"] for r in s_rows) / 3600.0
            s_spk = len({r["speaker_id"] for r in s_rows})
            parts.append(f"{s_h:.3f}h / {s_spk}")
        lines.append(
            f"| `{lang}` | {tot_h:.3f} | {len(lang_rows)} | {tot_spk} | {parts[0]} | {parts[1]} | {parts[2]} |"
        )

    lines.extend([
        "",
        "## Breakdown by Source & Quality Tier",
        "",
        "| Language | Source | Licence | Quality Tier | Hours | Segments | Speakers |",
        "|---|---|---|---|---:|---:|---:|",
    ])
    grouped: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for row in all_rows:
        grouped[(row["language"], row["source"], row["licence"], row["quality_tier"])].append(row)
    for (lang, source, licence, tier), rows in sorted(grouped.items()):
        hrs = sum(r["duration"] for r in rows) / 3600.0
        spk_n = len({r["speaker_id"] for r in rows})
        lines.append(
            f"| `{lang}` | `{source}` | `{licence}` | `{tier}` | {hrs:.3f} | {len(rows)} | {spk_n} |"
        )

    lines.extend([
        "",
        "## Filter Drop Summary",
        "",
        "| Reason | Dropped Count |",
        "|---|---:|",
    ])
    if drop_counts:
        for reason, count in sorted(drop_counts.items()):
            lines.append(f"| `{reason}` | {count} |")
    else:
        lines.append("| `(none)` | 0 |")
    lines.append("")
    return "\n".join(lines)


def prepare_dataset(
    raw_records: Iterable[Dict[str, Any]],
    config: DataPipelineConfig,
    out_dir: str | Path,
    stats_out: Optional[str | Path] = None,
    asr_fn: Optional[ASRCallable] = None,
    languages_override: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run normalization, VAD trimming, segmentation, filtering, splitting, and stats output."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    tmp_asr_dir = out_root / "_tmp_asr"
    tmp_asr_dir.mkdir(parents=True, exist_ok=True)

    active_langs = set(languages_override or config.active_languages)
    if asr_fn is None and config.asr_fallback.get("enabled", False):
        asr_fn = WhisperTranscriber(
            model_size=str(config.asr_fallback.get("model_size", "small")),
            device=str(config.asr_fallback.get("device", "cpu")),
            compute_type=str(config.asr_fallback.get("compute_type", "int8")),
            beam_size=int(config.asr_fallback.get("beam_size", 5)),
        )

    seen_audio_hashes: Set[str] = set()
    seen_texts: Set[Tuple[str, str]] = set()
    drop_counts: Counter = Counter()
    accepted: List[Dict[str, Any]] = []

    filters = config.filters
    vad = config.vad

    for idx, rec in enumerate(raw_records):
        lang = str(rec.get("language", "")).strip()
        if lang not in active_langs:
            drop_counts["inactive_language"] += 1
            continue
        if lang not in config.language_specs:
            raise ValueError(f"Language '{lang}' missing from config.language_specs")
        lang_spec = config.language_specs[lang]

        # Enforce approved source + commercial licence strictly BEFORE touching audio.
        source_spec = validate_record_licence(rec, config)

        samples = load_audio_mono_24k(rec["audio_path"], target_sr=config.target_sample_rate)
        trimmed = trim_silence_vad(
            samples,
            sr=config.target_sample_rate,
            frame_ms=int(vad.get("frame_ms", 30)),
            hop_ms=int(vad.get("hop_ms", 10)),
            energy_threshold_db=float(vad.get("energy_threshold_db", -38.0)),
            abs_noise_floor_dbfs=float(vad.get("abs_noise_floor_dbfs", -50.0)),
            pad_ms=int(vad.get("pad_ms", 120)),
        )
        segments = split_long_segment(
            trimmed,
            sr=config.target_sample_rate,
            min_sec=config.min_duration_sec,
            max_sec=config.max_duration_sec,
            frame_ms=int(vad.get("frame_ms", 30)),
            hop_ms=int(vad.get("hop_ms", 10)),
            min_silence_split_ms=int(vad.get("min_silence_split_ms", 250)),
            energy_threshold_db=float(vad.get("energy_threshold_db", -38.0)),
            abs_noise_floor_dbfs=float(vad.get("abs_noise_floor_dbfs", -50.0)),
        )
        if not segments:
            drop_counts["duration_out_of_range"] += 1
            continue

        raw_text = normalize_text(str(rec.get("text") or ""))
        utt_prefix = str(rec.get("id") or f"utt_{idx:07d}")
        speaker_id = str(rec.get("speaker_id") or f"{source_spec.key}_{lang}_unknown")

        for seg_idx, (seg_audio, _start_s, _end_s) in enumerate(segments):
            stats = compute_audio_metrics(seg_audio, sr=config.target_sample_rate)
            if stats.clip_ratio > float(filters.get("max_clip_ratio", 0.002)) or stats.peak_abs > float(
                filters.get("max_peak_abs", 0.9999)
            ):
                drop_counts["clipping"] += 1
                continue
            if stats.estimated_snr_db < float(filters.get("min_snr_db", 12.0)):
                drop_counts["low_snr"] += 1
                continue

            if filters.get("dedupe_by_audio_sha256", True):
                if stats.sha256_pcm16 in seen_audio_hashes:
                    drop_counts["duplicate_audio"] += 1
                    continue

            # When >1 segments come from splitting a long clip, whole-clip text is unaligned,
            # so force per-chunk transcription via open ASR rather than duplicating full text.
            candidate_text = raw_text if len(segments) == 1 else ""
            if len(segments) > 1 and asr_fn is None:
                drop_counts["unaligned_split_without_asr"] += 1
                continue

            tmp_wav = tmp_asr_dir / f"{utt_prefix}_{seg_idx:03d}.wav"
            save_pcm16_wav(
                seg_audio,
                tmp_wav,
                sr=config.target_sample_rate,
                peak_normalize_dbfs=config.peak_normalize_dbfs,
            )

            resolved_text, text_reason = resolve_transcript(
                raw_text=candidate_text,
                audio_path=tmp_wav,
                language=lang_spec.whisper_language,
                asr_fn=asr_fn,
                min_asr_confidence=float(filters.get("min_asr_confidence", 0.70)),
            )
            if resolved_text is None:
                tmp_wav.unlink(missing_ok=True)
                drop_counts[text_reason] += 1
                continue

            cps = chars_per_second(resolved_text, stats.duration_sec)
            if cps < float(filters.get("min_chars_per_sec", 4.0)) or cps > float(
                filters.get("max_chars_per_sec", 28.0)
            ):
                tmp_wav.unlink(missing_ok=True)
                drop_counts["bad_chars_per_sec"] += 1
                continue

            script_ok, _script_reason = is_target_script_valid(
                resolved_text,
                unicode_ranges=lang_spec.unicode_ranges,
                min_target_ratio=float(filters.get("min_target_script_ratio", 0.65)),
                allow_latin_ratio=float(filters.get("allow_latin_ratio_for_indic", 0.25)),
            )
            if not script_ok:
                tmp_wav.unlink(missing_ok=True)
                drop_counts["script_mismatch"] += 1
                continue

            norm_key = (lang, normalize_for_dedupe(resolved_text))
            if filters.get("dedupe_by_normalized_text", True) and norm_key in seen_texts:
                tmp_wav.unlink(missing_ok=True)
                drop_counts["duplicate_text"] += 1
                continue

            final_rel = Path("wavs") / lang / source_spec.key / f"{utt_prefix}_{seg_idx:03d}.wav"
            final_abs = out_root / final_rel
            final_abs.parent.mkdir(parents=True, exist_ok=True)
            tmp_wav.replace(final_abs)

            seen_audio_hashes.add(stats.sha256_pcm16)
            seen_texts.add(norm_key)

            accepted.append(
                {
                    "path": final_rel.as_posix(),
                    "text": resolved_text,
                    "language": lang,
                    "speaker_id": speaker_id,
                    "duration": round(stats.duration_sec, 4),
                    "source": source_spec.key,
                    "licence": source_spec.licence,
                    "quality_tier": source_spec.quality_tier,
                }
            )

    # Clean up temporary ASR staging directory.
    try:
        tmp_asr_dir.rmdir()
    except OSError:
        pass

    split_rows = _assign_speaker_splits(accepted, config.splits, seed=config.seed)
    for split_name, rows in split_rows.items():
        manifest_out = out_root / f"{split_name}.jsonl"
        with manifest_out.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    stats_path = Path(stats_out) if stats_out else (out_root / "stats.md")
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_md = format_stats_markdown(split_rows, drop_counts, sorted(active_langs))
    stats_path.write_text(stats_md, encoding="utf-8")

    return {
        "accepted": len(accepted),
        "splits": {k: len(v) for k, v in split_rows.items()},
        "drop_counts": dict(drop_counts),
        "stats_path": str(stats_path),
    }
