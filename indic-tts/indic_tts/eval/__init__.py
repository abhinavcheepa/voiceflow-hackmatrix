"""Phase 6 held-out evaluation, cross-lingual benchmarking & MOS sheet generation."""

from .evaluator import evaluate_model, generate_mos_sheet_rows

__all__ = [
    "evaluate_model",
    "generate_mos_sheet_rows",
]

