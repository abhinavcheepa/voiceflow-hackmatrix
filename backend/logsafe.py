"""Keeps passwords, keys, one-time tickets, phone numbers and emails out of every log line.

Wraps logging itself, so it also covers uvicorn's list of requests and the text of errors.
"""

import logging
import os
import re

HIDDEN = "***"
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSPHRASE|_PIN$|AUTH_ID", re.I)
_RULES = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), rf"\1 {HIDDEN}"),
    # password=..., "api_key": "...", ?ticket=..., hub.verify_token=...
    (re.compile(r"""(?ix)( (?:[\w.-]*(?:password|passphrase|passwd|secret|token|ticket|api[_-]?key|private[_-]?key|authorization|signature)
                          | (?<![a-z]) (?:otp|pin|sig|csrf)) ["']? \s* [=:] \s* ["']? ) (?!\*\*\*) [^\s"'&,;)}\]]{4,}"""), rf"\1{HIDDEN}"),
    (re.compile(r"(/phone/stream/)[\w-]+"), rf"\1{HIDDEN}"),
    (re.compile(r"\b(\w)[\w.+-]*@([\w-]+(?:\.[\w-]+)+)\b"), rf"\1{HIDDEN}@\2"),
    (re.compile(r"(?<![\w.:/-])(?:\+|%2B)?(91)?([6-9]\d)\d{5}(\d{3})(?![\w-])"), r"\1\2*****\3"),  # an Indian mobile number
]


def _secrets() -> list[str]:
    """The real values from the settings, longest first so that a part never hides the whole."""
    return sorted({v for k, v in os.environ.items() if _SECRET_NAME.search(k) and len(v) >= 8 and not v.isalpha()}, key=len, reverse=True)


def clean(text: str) -> str:
    for value in _secrets():
        text = text.replace(value, HIDDEN)
    for pattern, instead in _RULES:
        text = pattern.sub(instead, text)
    return text


_format = logging.Handler.format


def install() -> None:
    logging.Handler.format = lambda self, record: clean(_format(self, record))
