"""Single-source-of-truth spoken consent challenge, OTP generation, and phrase matching.

Stdlib-only module shared directly by both `backend` (production API + Docker image)
and `indic-tts` (`indic_tts.consent`), eliminating duplicated security logic.
"""

from __future__ import annotations

import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Tuple
from uuid import uuid4
import re

DEFAULT_CHALLENGE_TTL_SECONDS = 600

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

_BASE_PHRASES: Dict[str, str] = {
    "hi": "यह मेरी आवाज़ है और मैं इस आवाज़ क्लोनिंग की अनुमति देता हूँ",
    "mr": "हा माझा आवाज आहे आणि मी या आवाज वापरास संमती देतो",
    "ta": "இது என் குரல் மற்றும் இந்த குரல் பயன்பாட்டிற்கு நான் அனுமதி அளிக்கிறேன்",
    "te": "ఇది నా గొంతు మరియు ఈ వాయిస్ క్లోనింగ్ కోసం నా అనుమతి ఇస్తున్నాను",
    "en": "This is my voice and I authorize using it for IndicVoice synthesis",
}

_DIGIT_WORDS: Dict[str, Tuple[str, ...]] = {
    "hi": ("शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ"),
    "mr": ("शून्य", "एक", "दोन", "तीन", "चार", "पाच", "सहा", "सात", "आठ", "नऊ"),
    "ta": ("பூஜ்ஜியம்", "ஒன்று", "இரண்டு", "மூன்று", "நான்கு", "ஐந்து", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது"),
    "te": ("సున్నా", "ఒకటి", "రెండు", "మూడు", "నాలుగు", "ఐదు", "ఆరు", "ఏడు", "ఎనిమిది", "తొమ్మిది"),
    "en": ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"),
}

_CODE_LABEL: Dict[str, str] = {
    "hi": "कोड",
    "mr": "कोड",
    "ta": "குறியீடு",
    "te": "కోడ్",
    "en": "code",
}

_TOKEN_DIGIT_MAP: Dict[str, str] = {
    **{w: str(i) for words in _DIGIT_WORDS.values() for i, w in enumerate(words)},
    **{str(i): str(i) for i in range(10)},
    "पांच": "5",
}


@dataclass(frozen=True)
class ConsentChallengeConfig:
    """Challenge expiry and verification threshold parameters."""

    challenge_ttl_seconds: int = DEFAULT_CHALLENGE_TTL_SECONDS
    min_asr_token_overlap: float = 0.60
    min_speaker_cosine: float = 0.70


def _sanitize_scope(value: str, label: str = "scope") -> str:
    clean = (value or "").strip()
    if not _SAFE_ID_RE.match(clean):
        raise ValueError(f"Invalid {label}: {value!r}")
    return clean


def _normalize_phrase_tokens(text: str) -> List[str]:
    nfc = unicodedata.normalize("NFC", (text or "").casefold())
    nfc = nfc.replace("\u093c", "").replace("\u0901", "\u0902")
    cleaned = "".join(" " if unicodedata.category(ch).startswith(("P", "S")) else ch for ch in nfc)
    tokens: List[str] = []
    for tok in cleaned.split():
        mapped = _TOKEN_DIGIT_MAP.get(tok, tok)
        if mapped.isdigit() and len(mapped) > 1:
            tokens.extend(list(mapped))
        else:
            tokens.append(mapped)
    return tokens


def consent_phrase_matches(transcript: str, expected_phrase: str, min_overlap: float = 0.60) -> bool:
    """Verify spoken transcript contains expected consent words and exact OTP digits."""
    got = _normalize_phrase_tokens(transcript)
    exp = _normalize_phrase_tokens(expected_phrase)
    if not got or not exp:
        return False

    exp_digits = [t for t in exp if t.isdigit() and len(t) == 1]
    got_digits = [t for t in got if t.isdigit() and len(t) == 1]
    if exp_digits and got_digits[-len(exp_digits) :] != exp_digits and got_digits != exp_digits:
        return False

    code_words = set(_CODE_LABEL.values())
    exp_words = [t for t in exp if not t.isdigit() and t not in code_words]
    got_set = set(got)
    if not exp_words:
        return True
    overlap = sum(1 for w in exp_words if w in got_set) / float(len(exp_words))
    return overlap >= float(min_overlap)


class ConsentChallengeStore:
    """Thread-safe ephemeral store for spoken consent phrases + random 3-digit OTPs."""

    def __init__(self, config: Optional[ConsentChallengeConfig] = None) -> None:
        self.config = config or ConsentChallengeConfig()
        self._lock = threading.Lock()
        self._challenges: Dict[str, Dict[str, Any]] = {}

    def issue_challenge(self, owner_id: str, tenant: str = "default", language: str = "hi") -> Dict[str, Any]:
        """Generate a random spoken consent phrase + 3-digit OTP unique to this request."""
        _sanitize_scope(owner_id, "owner_id")
        lang = language if language in _BASE_PHRASES else "en"
        digits = [secrets.randbelow(10) for _ in range(3)]
        digit_words = " ".join(_DIGIT_WORDS[lang][d] for d in digits)
        phrase = f"{_BASE_PHRASES[lang]} {_CODE_LABEL[lang]} {digit_words}"
        cid = str(uuid4())
        now = time.time()
        rec = {
            "challenge_id": cid,
            "owner_id": owner_id,
            "tenant": tenant,
            "language": lang,
            "phrase": phrase,
            "digits": digits,
            "expires_at": now + float(self.config.challenge_ttl_seconds),
        }
        with self._lock:
            expired = [k for k, v in self._challenges.items() if float(v["expires_at"]) < now]
            for k in expired:
                self._challenges.pop(k, None)
            self._challenges[cid] = rec
        return dict(rec)

    def validate_challenge(
        self,
        challenge_id: str,
        owner_id: str,
        tenant: str,
        language: str,
        *,
        now: Optional[float] = None,
    ) -> Tuple[Literal["ok", "invalid", "expired"], Optional[Dict[str, Any]]]:
        """Validate ownership, tenant, language, and expiry; purge expired entries."""
        ts = time.time() if now is None else float(now)
        with self._lock:
            challenge = self._challenges.get(challenge_id)
            if (
                not challenge
                or challenge["owner_id"] != owner_id
                or challenge["tenant"] != tenant
                or challenge["language"] != language
            ):
                return "invalid", None
            if ts > float(challenge["expires_at"]):
                self._challenges.pop(challenge_id, None)
                return "expired", None
            return "ok", dict(challenge)

    def consume_challenge(self, challenge_id: str) -> None:
        with self._lock:
            self._challenges.pop(challenge_id, None)

