"""Config-driven grapheme tokenizer built strictly from Unicode blocks and punctuation."""

from __future__ import annotations

import json
import string
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional

from .config import FrontendConfig
from .normalize import normalize_utterance


class GraphemeTokenizer:
    """Deterministic grapheme + <lang:XX> tokenizer requiring zero dataset files."""

    def __init__(self, tokens: List[str], config: Optional[FrontendConfig] = None) -> None:
        self.tokens: List[str] = list(tokens)
        self.token_to_id: Dict[str, int] = {tok: idx for idx, tok in enumerate(self.tokens)}
        self.id_to_token: Dict[int, str] = {idx: tok for idx, tok in enumerate(self.tokens)}
        self.config = config

        self.pad_id = self.token_to_id.get("<pad>", 0)
        self.bos_id = self.token_to_id.get("<bos>", 1)
        self.eos_id = self.token_to_id.get("<eos>", 2)
        self.unk_id = self.token_to_id.get("<unk>", 3)
        self.sep_id = self.token_to_id.get("<sep>", 4)

        self.special_token_set = {
            tok for tok in self.tokens if tok.startswith("<") and tok.endswith(">")
        }

    @classmethod
    def from_config(cls, config: FrontendConfig) -> "GraphemeTokenizer":
        """Build grapheme vocabulary deterministically from config Unicode blocks."""
        vocab: List[str] = []
        seen = set()

        def _add(tok: str) -> None:
            if tok not in seen:
                seen.add(tok)
                vocab.append(tok)

        for tok in config.special_tokens or ["<pad>", "<bos>", "<eos>", "<unk>", "<sep>"]:
            _add(tok)

        for lang_spec in config.languages.values():
            _add(lang_spec.lang_token)

        for punct in config.shared_punctuation:
            _add(punct)
        # Preserve Indic ZWNJ/ZWJ joiners used by legitimate script orthography (e.g. Telugu/Devanagari).
        _add("\u200c")
        _add("\u200d")

        if config.include_ascii_letters:
            for ch in string.ascii_uppercase + string.ascii_lowercase:
                _add(ch)

        if config.include_ascii_digits:
            for ch in string.digits:
                _add(ch)

        for lang_spec in config.languages.values():
            for lo, hi in lang_spec.unicode_blocks:
                for cp in range(lo, hi + 1):
                    ch = chr(cp)
                    cat = unicodedata.category(ch)
                    # Exclude unassigned, surrogate, private-use, and control codepoints.
                    if cat in {"Cn", "Cs", "Co", "Cc"}:
                        continue
                    _add(unicodedata.normalize("NFC", ch))

        return cls(vocab, config=config)

    @property
    def vocab_size(self) -> int:
        return len(self.tokens)

    def lang_token_for(self, language: str) -> str:
        if self.config and language in self.config.languages:
            return self.config.languages[language].lang_token
        return f"<lang:{language}>"

    def encode(
        self,
        text: str,
        language: str,
        normalize: bool = True,
        add_bos: bool = True,
        add_eos: bool = True,
        add_lang_token: bool = True,
    ) -> List[int]:
        """Normalize (optional) and encode text to vocabulary IDs."""
        prepared = text
        if normalize and self.config is not None:
            prepared = normalize_utterance(text, language=language, config=self.config)

        ids: List[int] = []
        if add_bos:
            ids.append(self.bos_id)
        if add_lang_token:
            lang_tok = self.lang_token_for(language)
            if lang_tok not in self.token_to_id:
                raise ValueError(f"Language token '{lang_tok}' not found in tokenizer vocabulary")
            ids.append(self.token_to_id[lang_tok])

        for ch in unicodedata.normalize("NFC", prepared):
            ids.append(self.token_to_id.get(ch, self.unk_id))

        if add_eos:
            ids.append(self.eos_id)
        return ids

    def decode(self, token_ids: List[int], skip_special: bool = True) -> str:
        """Decode vocabulary IDs back into text."""
        out: List[str] = []
        for idx in token_ids:
            tok = self.id_to_token.get(int(idx), "<unk>")
            if skip_special and tok in self.special_token_set:
                continue
            out.append(tok)
        return "".join(out)

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"tokens": self.tokens}, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path, config: Optional[FrontendConfig] = None) -> "GraphemeTokenizer":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(payload["tokens"], config=config)
