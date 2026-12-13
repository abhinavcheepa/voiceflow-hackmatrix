"""Multilingual number, currency, date, time, percentage, and unit verbalization for hi/mr/ta/te."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .config import LanguageFrontendSpec

# ---------------------------------------------------------------------------
# Authentic 0-99 word lookup tables for Hindi & Marathi (handles all
# morphological stems cleanly: 19, 29, 39, 59, 69, 79, 89, etc.)
# ---------------------------------------------------------------------------

_HI_0_TO_99: Tuple[str, ...] = (
    "शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ",
    "दस", "ग्यारह", "बारह", "तेरह", "चौदह", "पंद्रह", "सोलह", "सत्रह", "अठारह", "उन्नीस",
    "बीस", "इक्कीस", "बाईस", "तेईस", "चौबीस", "पच्चीस", "छब्बीस", "सत्ताईस", "अट्ठाईस", "उन्तीस",
    "तीस", "इकतीस", "बत्तीस", "तैंतीस", "चौंतीस", "पैंतीस", "छत्तीस", "सैंतीस", "अड़तीस", "उनतालीस",
    "चालीस", "इकतालीस", "बयालीस", "तैंतालीस", "चवालीस", "पैंतालीस", "छियालीस", "सैंतालीस", "अड़तालीस", "उनचास",
    "पचास", "इक्यावन", "बावन", "तिरपन", "चौवन", "पचपन", "छप्पन", "सत्तावन", "अट्ठावन", "उनसठ",
    "साठ", "इकसठ", "बासठ", "तिरसठ", "चौंसठ", "पैंसठ", "छियासठ", "सड़सठ", "अड़सठ", "उनहत्तर",
    "सत्तर", "इकहत्तर", "बहत्तर", "तिहत्तर", "चौहत्तर", "पचहत्तर", "छिहत्तर", "सतहत्तर", "अठहत्तर", "उनासी",
    "अस्सी", "इक्यासी", "बयासी", "तिरासी", "चौरासी", "पचासी", "छियासी", "सत्तासी", "अट्ठासी", "नवासी",
    "नब्बे", "इक्यानवे", "बानवे", "तिरानवे", "चौरानवे", "पचानवे", "छियानवे", "सत्तानवे", "अट्ठानवे", "निन्यानवे",
)

_MR_0_TO_99: Tuple[str, ...] = (
    "शून्य", "एक", "दोन", "तीन", "चार", "पाच", "सहा", "सात", "आठ", "नऊ",
    "दहा", "अकरा", "बारा", "तेरा", "चौदा", "पंधरा", "सोळा", "सतरा", "अठरा", "एकोणीस",
    "वीस", "एकवीस", "बावीस", "तेवीस", "चोवीस", "पंचवीस", "सव्वीस", "सत्तावीस", "अठ्ठावीस", "एकोणतीस",
    "तीस", "एकतीस", "बत्तीस", "तेहतीस", "चौतीस", "पस्तीस", "छत्तीस", "सदतीस", "अडतीस", "एकोणचाळीस",
    "चाळीस", "एक्केचाळीस", "बेचाळीस", "त्रेचाळीस", "चव्वेचाळीस", "पंचेचाळीस", "सेहेचाळीस", "सत्तेचाळीस", "अठ्ठेचाळीस", "एकोणपन्नास",
    "पन्नास", "एक्कावन्न", "बावन्न", "त्रेपन्न", "चोपन्न", "पंचावन्न", "छप्पन्न", "सत्तावन्न", "अठ्ठावन्न", "एकोणसाठ",
    "साठ", "एकसष्ट", "बासष्ट", "त्रेसष्ट", "चौसष्ट", "पासष्ट", "सहासष्ट", "सदुसष्ट", "अडुसष्ट", "एकोणसत्तर",
    "सत्तर", "एक्काहत्तर", "बाहत्तर", "त्र्याहत्तर", "चौऱ्याहत्तर", "पंचाहत्तर", "शहात्तर", "सत्याहत्तर", "अठ्ठ्याहत्तर", "एकोणऐंशी",
    "ऐंशी", "एक्क्याऐंशी", "ब्याऐंशी", "त्र्याऐंशी", "चौऱ्याऐंशी", "पंच्याऐंशी", "शहाऐंशी", "सत्याऐंशी", "अठ्ठ्याऐंशी", "एकोणनव्वद",
    "नव्वद", "एक्क्याण्णव", "ब्याण्णव", "त्र्याण्णव", "चौऱ्याण्णव", "पंच्याण्णव", "शहाण्णव", "सत्याण्णव", "अठ्ठ्याण्णव", "नव्याण्णव",
)

# ---------------------------------------------------------------------------
# Tamil & Telugu systematic number composition (0-999 + Indian scales)
# ---------------------------------------------------------------------------

_TA_UNITS = (
    "பூஜ்ஜியம்", "ஒன்று", "இரண்டு", "மூன்று", "நான்கு",
    "ஐந்து", "ஆறு", "ஏழு", "எட்டு", "ஒன்பது",
)
_TA_TEENS = (
    "பத்து", "பதினொன்று", "பன்னிரண்டு", "பதின்மூன்று", "பதினான்கு",
    "பதினைந்து", "பதினாறு", "பதினேழு", "பதினெட்டு", "பத்தொன்பது",
)
_TA_TENS_ALONE = {
    2: "இருபது", 3: "முப்பது", 4: "நாற்பது", 5: "ஐம்பது",
    6: "அறுபது", 7: "எழுபது", 8: "எண்பது", 9: "தொண்ணூறு",
}
_TA_TENS_PREFIX = {
    2: "இருபத்து", 3: "முப்பத்து", 4: "நாற்பத்து", 5: "ஐம்பத்து",
    6: "அறுபத்து", 7: "எழுபத்து", 8: "எண்பத்து", 9: "தொண்ணூற்று",
}
_TA_HUNDREDS_ALONE = {
    1: "நூறு", 2: "இருநூறு", 3: "முந்நூறு", 4: "நானூறு", 5: "ஐந்நூறு",
    6: "அறுநூறு", 7: "எழுநூறு", 8: "எண்ணூறு", 9: "தொள்ளாயிரம்",
}
_TA_HUNDREDS_PREFIX = {
    1: "நூற்று", 2: "இருநூற்று", 3: "முந்நூற்று", 4: "நானூற்று", 5: "ஐந்நூற்று",
    6: "அறுநூற்று", 7: "எழுநூற்று", 8: "எண்ணூற்று", 9: "தொள்ளாயிரத்து",
}

_TE_UNITS = (
    "సున్నా", "ఒకటి", "రెండు", "మూడు", "నాలుగు",
    "ఐదు", "ఆరు", "ఏడు", "ఎనిమిది", "తొమ్మిది",
)
_TE_TEENS = (
    "పది", "పదకొండు", "పన్నెండు", "పదమూడు", "పద్నాలుగు",
    "పదిహేను", "పదహారు", "పదిహేడు", "పద్దెనిమిది", "పంతొమ్మిది",
)
_TE_TENS = {
    2: "ఇరవై", 3: "ముప్పై", 4: "నలభై", 5: "యాభై",
    6: "అరవై", 7: "డెబ్బై", 8: "ఎనభై", 9: "తొంభై",
}

_MONTHS: Dict[str, Tuple[str, ...]] = {
    "hi": ("जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"),
    "mr": ("जानेवारी", "फेब्रुवारी", "मार्च", "एप्रिल", "मे", "जून", "जुलै", "ऑगस्ट", "सप्टेंबर", "ऑक्टोबर", "नोव्हेंबर", "डिसेंबर"),
    "ta": ("ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"),
    "te": ("జనవరి", "ఫిబ్రవరి", "మార్చి", "ఏప్రిల్", "మే", "జూన్", "జులై", "ఆగస్టు", "సెప్టెంబర్", "అక్టోబర్", "నవంబర్", "డిసెంబర్"),
}

_SCALES: Dict[str, Dict[str, str]] = {
    "hi": {"hundred": "सौ", "thousand": "हजार", "lakh": "लाख", "crore": "करोड़", "minus": "माइनस"},
    "mr": {"hundred": "शंभर", "hundred_pfx": "शे", "thousand": "हजार", "lakh": "लाख", "crore": "कोटी", "minus": "उणे"},
    "ta": {"thousand": "ஆயிரம்", "thousand_pfx": "ஆயிரத்து", "lakh": "லட்சம்", "lakh_pfx": "லட்சத்து", "crore": "கோடி", "minus": "மைனஸ்"},
    "te": {"hundred": "వంద", "hundred_pfx": "వందల", "thousand": "వేయి", "thousand_pfx": "వేల", "lakh": "లక్ష", "lakh_pfx": "లక్షల", "crore": "కోటి", "crore_pfx": "కోట్ల", "minus": "మైనస్"},
}

# Pre-compiled entity regexes (ordered carefully so dates/times/currency match before standalone numbers).
_NUM_BODY = r"\d+(?:,\d+)*(?:\.\d+)?"
_DATE_RE = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b")
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*(AM|PM|am|pm)\b)?")
_CURRENCY_RE = re.compile(rf"(₹|Rs\.?|INR|\$)\s*({_NUM_BODY})", re.IGNORECASE)
_PERCENT_RE = re.compile(rf"({_NUM_BODY})\s*%")
_UNIT_RE = re.compile(
    rf"({_NUM_BODY})\s*(°C|hrs|hr|min|sec|kg|gm|mg|km|ml|cm|g|m|l|C)\b"
)
_NUMBER_RE = re.compile(rf"(?<![A-Za-z0-9_.])(-?{_NUM_BODY})(?![A-Za-z0-9_])")

_NATIVE_DIGIT_BASES = (0x0966, 0x0BE6, 0x0C66)  # Devanagari, Tamil, Telugu


def native_digits_to_ascii(text: str) -> str:
    """Convert Devanagari, Tamil, and Telugu numeral glyphs to ASCII digits 0-9."""
    if not text:
        return ""
    out: List[str] = []
    for ch in text:
        cp = ord(ch)
        mapped = ch
        for base in _NATIVE_DIGIT_BASES:
            if base <= cp <= base + 9:
                mapped = str(cp - base)
                break
        out.append(mapped)
    return "".join(out)


def _ta_under_1000(n: int) -> str:
    if n < 10:
        return _TA_UNITS[n]
    if n < 20:
        return _TA_TEENS[n - 10]
    if n < 100:
        tens, rem = divmod(n, 10)
        return _TA_TENS_ALONE[tens] if rem == 0 else f"{_TA_TENS_PREFIX[tens]} {_TA_UNITS[rem]}"
    hundreds, rem = divmod(n, 100)
    return _TA_HUNDREDS_ALONE[hundreds] if rem == 0 else f"{_TA_HUNDREDS_PREFIX[hundreds]} {_ta_under_1000(rem)}"


def _te_under_1000(n: int) -> str:
    if n < 10:
        return _TE_UNITS[n]
    if n < 20:
        return _TE_TEENS[n - 10]
    if n < 100:
        tens, rem = divmod(n, 10)
        return _TE_TENS[tens] if rem == 0 else f"{_TE_TENS[tens]} {_TE_UNITS[rem]}"
    hundreds, rem = divmod(n, 100)
    prefix = "వంద" if hundreds == 1 else f"{_TE_UNITS[hundreds]} వందలు"
    if rem == 0:
        return prefix
    pfx_join = "వందల" if hundreds == 1 else f"{_TE_UNITS[hundreds]} వందల"
    return f"{pfx_join} {_te_under_1000(rem)}"


def _under_1000(n: int, lang: str) -> str:
    if lang == "ta":
        return _ta_under_1000(n)
    if lang == "te":
        return _te_under_1000(n)
    table = _MR_0_TO_99 if lang == "mr" else _HI_0_TO_99
    if n < 100:
        return table[n]
    hundreds, rem = divmod(n, 100)
    if lang == "mr" and hundreds == 1 and rem == 0:
        return "शंभर"
    if lang == "mr":
        head = "एकशे" if hundreds == 1 else f"{table[hundreds]}शे"
        return head if rem == 0 else f"{head} {table[rem]}"
    head = f"{table[hundreds]} सौ"
    return head if rem == 0 else f"{head} {table[rem]}"


def int_to_words(n: int, lang: str) -> str:
    """Convert an integer to Indian-system words for hi, mr, ta, te (fallback digits for extra langs)."""
    if lang not in {"hi", "mr", "ta", "te"}:
        return " ".join(ch for ch in str(n))

    scales = _SCALES[lang]
    if n < 0:
        return f"{scales['minus']} {int_to_words(-n, lang)}"
    if n < 1000:
        return _under_1000(n, lang)

    crore, rem = divmod(n, 10_000_000)
    lakh, rem = divmod(rem, 100_000)
    thousand, rem = divmod(rem, 1_000)

    parts: List[str] = []
    if crore:
        if lang == "te":
            parts.append(f"{int_to_words(crore, lang)} {scales['crore_pfx'] if (lakh or thousand or rem) else scales['crore']}")
        elif lang == "ta" and crore == 1 and not (lakh or thousand or rem):
            parts.append("ஒரு கோடி")
        else:
            parts.append(f"{int_to_words(crore, lang)} {scales['crore']}")
    if lakh:
        if lang == "ta":
            word = scales["lakh_pfx"] if (thousand or rem) else scales["lakh"]
            parts.append(f"{'ஒரு ' if lakh == 1 else int_to_words(lakh, lang) + ' '}{word}")
        elif lang == "te":
            parts.append(f"{'ఒక' if lakh == 1 else int_to_words(lakh, lang)} {scales['lakh_pfx'] if (thousand or rem) else scales['lakh']}")
        else:
            parts.append(f"{_under_1000(lakh, lang)} {scales['lakh']}")
    if thousand:
        if lang == "ta":
            word = scales["thousand_pfx"] if rem else scales["thousand"]
            parts.append(f"{'' if thousand == 1 else int_to_words(thousand, lang) + ' '}{word}".strip())
        elif lang == "te":
            word = scales["thousand_pfx"] if rem else ("వేలు" if thousand > 1 else scales["thousand"])
            parts.append(f"{'ఒక' if thousand == 1 else _under_1000(thousand, lang)} {word}")
        else:
            parts.append(f"{_under_1000(thousand, lang)} {scales['thousand']}")
    if rem:
        parts.append(_under_1000(rem, lang))

    return " ".join(p for p in parts if p).strip()


def number_str_to_words(num_str: str, lang: str, decimal_word: str) -> str:
    """Expand an integer or decimal numeric string (stripping formatting commas)."""
    cleaned = num_str.replace(",", "").strip()
    if "." not in cleaned:
        return int_to_words(int(cleaned), lang)
    int_part, frac_part = cleaned.split(".", 1)
    int_val = int(int_part) if int_part and int_part != "-" else 0
    prefix = f"{_SCALES.get(lang, {}).get('minus', 'minus')} " if cleaned.startswith("-") and int_val == 0 else ""
    head = f"{prefix}{int_to_words(abs(int_val) if prefix else int_val, lang)}"
    frac_words = " ".join(int_to_words(int(d), lang) for d in frac_part if d.isdigit())
    return f"{head} {decimal_word} {frac_words}".strip()


def _expand_date(match: re.Match, lang: str, decimal_word: str) -> str:
    d_s, m_s, y_s = match.group(1), match.group(2), match.group(3)
    day, month, year = int(d_s), int(m_s), int(y_s)
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return match.group(0)
    if len(y_s) == 2:
        year += 2000 if year <= 50 else 1900
    months = _MONTHS.get(lang)
    if not months:
        return f"{int_to_words(day, lang)} {int_to_words(month, lang)} {int_to_words(year, lang)}"
    return f"{int_to_words(day, lang)} {months[month - 1]} {int_to_words(year, lang)}"


def _expand_time(match: re.Match, lang: str) -> str:
    hour = int(match.group(1))
    minute = int(match.group(2))
    period = (match.group(4) or "").upper()
    if hour > 24 or minute > 59:
        return match.group(0)

    h_w = int_to_words(hour, lang)
    m_w = int_to_words(minute, lang)
    if lang == "hi":
        base = f"{h_w} बजे" if minute == 0 else f"{h_w} बजकर {m_w} मिनट"
        sfx = " सुबह" if period == "AM" else (" शाम" if period == "PM" else "")
        return f"{base}{sfx}".strip()
    if lang == "mr":
        base = f"{h_w} वाजता" if minute == 0 else f"{h_w} वाजून {m_w} मिनिटे"
        sfx = " सकाळी" if period == "AM" else (" संध्याकाळी" if period == "PM" else "")
        return f"{base}{sfx}".strip()
    if lang == "ta":
        base = f"{h_w} மணி" if minute == 0 else f"{h_w} மணி {m_w} நிமிடம்"
        sfx = "காலை " if period == "AM" else ("மாலை " if period == "PM" else "")
        return f"{sfx}{base}".strip()
    if lang == "te":
        base = f"{h_w} గంటలకు" if minute == 0 else f"{h_w} గంటల {m_w} నిమిషాలు"
        sfx = "ఉదయం " if period == "AM" else ("సాయంత్రం " if period == "PM" else "")
        return f"{sfx}{base}".strip()
    return f"{h_w} {m_w}".strip()


def expand_text_entities(text: str, lang_spec: LanguageFrontendSpec) -> str:
    """Expand dates, times, currencies, percentages, units, and numbers in target language."""
    lang = lang_spec.code
    dec_w = lang_spec.decimal_word

    out = _DATE_RE.sub(lambda m: _expand_date(m, lang, dec_w), text)
    out = _TIME_RE.sub(lambda m: _expand_time(m, lang), out)

    def _sub_currency(m: re.Match) -> str:
        sym = m.group(1).strip().upper()
        val_str = m.group(2)
        is_one = val_str.replace(",", "") in {"1", "1.0", "1.00"}
        if lang == "ta" and is_one and sym != "$":
            # Tamil uses the adjectival numeral "ஒரு" before "ரூபாய்" rather than cardinal "ஒன்று".
            words = "ஒரு"
        else:
            words = number_str_to_words(val_str, lang, dec_w)
        if sym == "$":
            cur = lang_spec.currency.get("USD", "$")
        else:
            cur = lang_spec.currency.get("INR_SINGULAR" if is_one else "INR", "INR")
        return f"{words} {cur}".strip()

    out = _CURRENCY_RE.sub(_sub_currency, out)
    out = _PERCENT_RE.sub(
        lambda m: f"{number_str_to_words(m.group(1), lang, dec_w)} {lang_spec.percent_word}".strip(),
        out,
    )
    out = _UNIT_RE.sub(
        lambda m: (
            f"{number_str_to_words(m.group(1), lang, dec_w)} "
            f"{lang_spec.units.get(m.group(2), m.group(2))}"
        ).strip(),
        out,
    )
    out = _NUMBER_RE.sub(lambda m: number_str_to_words(m.group(1), lang, dec_w), out)
    return out
