"""Phase 2 config-driven text frontend for IndicVoice (hi, mr, ta, te)."""

from .config import FrontendConfig, LanguageFrontendSpec
from .normalize import clean_text, detect_script, normalize_utterance
from .numbers import expand_text_entities, int_to_words, native_digits_to_ascii, number_str_to_words
from .phonemizer import is_espeak_available, phonemize_espeak
from .tokenizer import GraphemeTokenizer

__all__ = [
    "FrontendConfig",
    "GraphemeTokenizer",
    "LanguageFrontendSpec",
    "clean_text",
    "detect_script",
    "expand_text_entities",
    "int_to_words",
    "is_espeak_available",
    "native_digits_to_ascii",
    "normalize_utterance",
    "number_str_to_words",
    "phonemize_espeak",
]
