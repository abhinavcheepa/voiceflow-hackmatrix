"""Provider routing across TTS and STT backends (manual, fastest, balanced, accurate)."""
from __future__ import annotations

import json
import os
from typing import Any

from app.core import db
from app.speech import studio
from app.ai.provider_registry import PROVIDER_REGISTRY, is_provider_configured

VALID_MODES = ("manual", "fastest", "balanced", "accurate")
MIN_LATENCY_SAMPLES = 5

_INITIAL_ALLOW_EXTERNAL_STT: bool | None = None


def _stt_external_allowed() -> bool:
    global _INITIAL_ALLOW_EXTERNAL_STT
    from app.ai import brain

    if _INITIAL_ALLOW_EXTERNAL_STT is None:
        _INITIAL_ALLOW_EXTERNAL_STT = bool(brain.ALLOW_EXTERNAL_STT)
    if bool(brain.ALLOW_EXTERNAL_STT) != _INITIAL_ALLOW_EXTERNAL_STT:
        return bool(brain.ALLOW_EXTERNAL_STT)
    if "ALLOW_EXTERNAL_STT" in os.environ:
        return os.getenv("ALLOW_EXTERNAL_STT", "false").strip().lower() in ("true", "1", "yes")
    return bool(brain.ALLOW_EXTERNAL_STT)


def _tts_external_allowed() -> bool:
    from app.speech import voice

    return voice._allow_external_tts()


def routing_mode() -> str:
    """Read persisted routing mode (manual|fastest|balanced|accurate), default 'manual'."""
    try:
        raw = db.get_setting("routing_mode")
    except Exception:
        raw = None
    mode = (raw or os.getenv("ROUTING_MODE") or "manual").strip().lower()
    return mode if mode in VALID_MODES else "manual"


def set_routing_mode(mode: str) -> str:
    """Validate and persist routing mode."""
    clean = (mode or "").strip().lower()
    if clean not in VALID_MODES:
        raise ValueError(f"Invalid routing mode {mode!r}. Expected one of: {', '.join(VALID_MODES)}")
    db.set_setting("routing_mode", clean)
    return clean


def _norm_lang(language: str | None) -> str | None:
    if not language:
        return None
    from app.ai import brain
    from app.speech import voice

    iso = brain.to_iso_lang(language)
    if iso:
        return iso
    if language in voice.LANGUAGE_CODES:
        return voice.LANGUAGE_CODES[language]
    head = str(language).strip().lower().split("-")[0].split("_")[0]
    return head if len(head) == 2 and head.isalpha() else None


def _is_candidate_configured(kind: str, model_id: str, entry: dict[str, Any]) -> bool:
    from app.ai import brain

    if model_id in (studio.TTS, studio.ASR):
        return False
    if kind == "tts" and model_id == "indicvoice":
        return _selected_provider("tts") == "indicvoice" and is_provider_configured(entry)
    if kind == "stt" and model_id == "groq":
        return is_provider_configured(entry) or bool(brain._secret("GROQ_API_KEY", brain.GROQ_KEY))
    if kind == "stt" and model_id == "local":
        return is_provider_configured(entry) and brain._local_stt_available()
    return is_provider_configured(entry)


def _latest_benchmark_wer() -> dict[str, float]:
    """Return {provider_id: wer} from the latest stored benchmark results."""
    try:
        raw = db.get_setting("benchmark:latest")
    except Exception:
        return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    out: dict[str, float] = {}
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        if item.get("ok") is False:
            continue
        mid = item.get("id")
        val = item.get("wer")
        if mid and isinstance(val, (int, float)):
            out[mid] = float(val)
    return out


def _candidates_for(kind: str, norm_lang: str | None) -> list[str]:
    ext_allowed = _tts_external_allowed() if kind == "tts" else _stt_external_allowed()
    out: list[str] = []
    for mid, entry in PROVIDER_REGISTRY.items():
        if entry.get("type") != kind:
            continue
        if not _is_candidate_configured(kind, mid, entry):
            continue
        is_external = entry.get("provider") not in ("local", "voicestudio")
        if is_external and not ext_allowed:
            continue
        langs = entry.get("languages")
        if norm_lang and langs and norm_lang not in langs:
            continue
        out.append(mid)
    return out


def _selected_provider(kind: str) -> str:
    if kind == "tts":
        from app.speech import voice

        return voice._current_provider()
    from app.ai import brain

    return brain.stt_backend()


def order(kind: str, language: str | None = None) -> tuple[list[str], str]:
    """Return ordered (provider_ids, note) for `kind` ('tts'|'stt') and optional `language`."""
    if kind not in ("tts", "stt"):
        raise ValueError(f"Unsupported routing kind: {kind!r}")

    mode = routing_mode()
    norm_lang = _norm_lang(language)
    candidates = _candidates_for(kind, norm_lang)
    selected = _selected_provider(kind)
    manual_order = (
        [selected] + [c for c in candidates if c != selected]
        if selected in candidates
        else list(candidates)
    )
    if not manual_order:
        return [], "manual" if mode == "manual" else "no data yet"
    if mode == "manual":
        return manual_order, "manual"

    manual_rank = {p: i for i, p in enumerate(manual_order)}
    stats = {}
    try:
        stats = db.provider_stats_summary(kind)
    except Exception:
        stats = {}
    wer_map = _latest_benchmark_wer()

    if mode == "fastest":
        rankable = [
            p for p in manual_order
            if (stats.get(p) or {}).get("n", 0) >= MIN_LATENCY_SAMPLES
            and (stats.get(p) or {}).get("median_ms") is not None
        ]
        if not rankable:
            return manual_order, "no data yet"
        rankable.sort(key=lambda p: (stats[p]["median_ms"], manual_rank[p]))
        rest = [p for p in manual_order if p not in rankable]
        return rankable + rest, "fastest"

    if mode == "accurate":
        rankable = [p for p in manual_order if p in wer_map]
        if not rankable:
            return manual_order, "no data yet"
        rankable.sort(key=lambda p: (wer_map[p], manual_rank[p]))
        rest = [p for p in manual_order if p not in rankable]
        return rankable + rest, "accurate"

    # mode == "balanced"
    rankable = [
        p for p in manual_order
        if (stats.get(p) or {}).get("n", 0) >= MIN_LATENCY_SAMPLES
        and (stats.get(p) or {}).get("median_ms") is not None
        and p in wer_map
    ]
    if not rankable:
        return manual_order, "no data yet"

    lats = [stats[p]["median_ms"] for p in rankable]
    wers = [wer_map[p] for p in rankable]
    lat_min, lat_max = min(lats), max(lats)
    wer_min, wer_max = min(wers), max(wers)

    def _score(p: str) -> float:
        norm_lat = 0.0 if lat_max == lat_min else (stats[p]["median_ms"] - lat_min) / (lat_max - lat_min)
        norm_wer = 0.0 if wer_max == wer_min else (wer_map[p] - wer_min) / (wer_max - wer_min)
        return 0.5 * norm_lat + 0.5 * norm_wer

    rankable.sort(key=lambda p: (_score(p), manual_rank[p]))
    rest = [p for p in manual_order if p not in rankable]
    return rankable + rest, "balanced"


def routing_summary() -> dict[str, str]:
    """Summary {mode, note} for /api/models/hub, /api/models/routing, and /health."""
    mode = routing_mode()
    if mode == "manual":
        return {"mode": mode, "note": "manual"}
    try:
        _, tts_note = order("tts", None)
    except Exception:
        tts_note = "no data yet"
    if tts_note != "no data yet":
        return {"mode": mode, "note": tts_note}
    try:
        _, stt_note = order("stt", None)
    except Exception:
        stt_note = "no data yet"
    return {"mode": mode, "note": stt_note}

