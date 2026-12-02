"""Encrypted runtime secret store for provider API keys & model configs (Phase 2B K1).

Keys stored via the ModelHub UI are encrypted at rest with Fernet inside SQLite (`secrets`)
and override `.env` at call time without requiring a server restart.
"""
from __future__ import annotations

import builtins
import logging
import os
import stat
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

import db
from provider_registry import PROVIDER_REGISTRY

log = logging.getLogger("voiceflow.secrets")

_KEY_FILE = Path(__file__).resolve().parent / ".secrets_key"
_CACHE: dict[str, str] = {}
_WARNED_BAD_KEY = False

_FORBIDDEN_NAMES = frozenset({
    "API_TOKEN",
    "WA_BRIDGE_TOKEN",
    "BRIDGE_SECRET",
    "ASSISTANT_PIN",
    "WHATSAPP_APP_SECRET",
    "VAPI_WEBHOOK_SECRET",
    "SECRETS_KEY",
})

_NON_SECRET_DEFAULTS = {
    "SARVAM_SPEAKER": "ritu",
    "SARVAM_TTS_MODEL": "bulbul:v3",
    "GROQ_STT_MODEL": "whisper-large-v3-turbo",
}


def allowed_names() -> builtins.set[str]:
    """Only provider keys/config fields declared in PROVIDER_REGISTRY may be stored here."""
    names = {
        "SARVAM_API_KEY",
        "CARTESIA_API_KEY",
        "GROQ_API_KEY",
        "CHAT_API_KEY",
        "NVIDIA_KEY_LLM_1",
        "NVIDIA_KEY_LLM_2",
        "NVIDIA_KEY_TTS",
        "NVIDIA_KEY_STT",
        "NVIDIA_KEY_VISION",
        "NVIDIA_API_KEY",
        "VOICESTUDIO_API_KEY",
        "SARVAM_SPEAKER",
        "SARVAM_TTS_MODEL",
        "GROQ_STT_MODEL",
    }
    for entry in PROVIDER_REGISTRY.values():
        k = entry.get("key_env")
        if k:
            names.add(k)
    return names - _FORBIDDEN_NAMES


def non_secret_names() -> builtins.set[str]:
    return builtins.set(_NON_SECRET_DEFAULTS.keys())


def _resolve_fernet_key() -> bytes:
    env_key = os.getenv("SECRETS_KEY", "").strip()
    if env_key:
        return env_key.encode("utf-8")
    if _KEY_FILE.exists():
        raw = _KEY_FILE.read_text(encoding="utf-8").strip()
        if raw:
            return raw.encode("utf-8")
    new_key = Fernet.generate_key()
    _KEY_FILE.write_text(new_key.decode("utf-8"), encoding="utf-8")
    try:
        os.chmod(_KEY_FILE, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    log.warning("SECRETS_KEY was unset; generated local encryption key at %s (keep private).", _KEY_FILE)
    return new_key


def _fernet() -> Fernet:
    return Fernet(_resolve_fernet_key())


def clear_cache() -> None:
    _CACHE.clear()


def _validate_name(name: str) -> str:
    clean = (name or "").strip()
    if clean in _FORBIDDEN_NAMES or clean not in allowed_names():
        raise ValueError(f"Secret name {clean!r} is not permitted in the provider secret store")
    return clean


def get(name: str, default: str = "") -> str:
    """Return UI-stored value (decrypted) -> os.environ -> non-secret default -> `default`."""
    global _WARNED_BAD_KEY
    clean = (name or "").strip()
    if not clean or clean in _FORBIDDEN_NAMES:
        return os.getenv(clean, default).strip()

    if clean in non_secret_names():
        cfg = db.get_setting(f"provider_cfg:{clean}")
        if cfg:
            return cfg.strip()
        env_v = os.getenv(clean, "").strip()
        return env_v or _NON_SECRET_DEFAULTS.get(clean, default)

    if clean in _CACHE:
        return _CACHE[clean]

    try:
        enc = db.secret_get(clean)
    except Exception:
        enc = None

    if enc is not None:
        try:
            val = _fernet().decrypt(enc).decode("utf-8").strip()
            _CACHE[clean] = val
            return val
        except (InvalidToken, ValueError, Exception):
            if not _WARNED_BAD_KEY:
                log.warning("Could not decrypt stored secret '%s' (SECRETS_KEY changed?); falling back to env.", clean)
                _WARNED_BAD_KEY = True

    env_val = os.getenv(clean, "").strip()
    return env_val or default


def set(name: str, value: Optional[str]) -> None:
    """Encrypt and save `value` in SQLite (or delete if blank)."""
    clean = _validate_name(name)
    val = (value or "").strip()
    if not val:
        delete(clean)
        return
    if clean in non_secret_names():
        db.set_setting(f"provider_cfg:{clean}", val)
        return
    token = _fernet().encrypt(val.encode("utf-8"))
    db.secret_set(clean, token)
    _CACHE[clean] = val


def delete(name: str) -> None:
    """Remove UI-saved value so resolution falls back to `.env`."""
    clean = _validate_name(name)
    _CACHE.pop(clean, None)
    if clean in non_secret_names():
        db.set_setting(f"provider_cfg:{clean}", "")
        return
    db.secret_delete(clean)


def status(name: str) -> dict:
    """Return `{configured, last4, source}` without ever exposing plaintext secrets."""
    global _WARNED_BAD_KEY
    clean = (name or "").strip()
    if not clean or clean in _FORBIDDEN_NAMES or clean not in allowed_names():
        return {"configured": False, "last4": None, "source": None}

    if clean in non_secret_names():
        cfg = db.get_setting(f"provider_cfg:{clean}")
        if cfg:
            return {"configured": True, "last4": None, "source": "ui", "value": cfg.strip()}
        env_v = os.getenv(clean, "").strip()
        if env_v:
            return {"configured": True, "last4": None, "source": "env", "value": env_v}
        return {"configured": False, "last4": None, "source": None, "value": _NON_SECRET_DEFAULTS.get(clean, "")}

    ui_val: str | None = None
    try:
        enc = db.secret_get(clean)
    except Exception:
        enc = None
    if enc is not None:
        try:
            ui_val = _fernet().decrypt(enc).decode("utf-8").strip()
        except (InvalidToken, ValueError, Exception):
            if not _WARNED_BAD_KEY:
                log.warning("Could not decrypt stored secret '%s'; falling back to env.", clean)
                _WARNED_BAD_KEY = True

    if ui_val:
        return {"configured": True, "last4": ui_val[-4:] if len(ui_val) >= 8 else None, "source": "ui"}

    env_val = os.getenv(clean, "").strip()
    if env_val:
        return {"configured": True, "last4": env_val[-4:] if len(env_val) >= 8 else None, "source": "env"}

    return {"configured": False, "last4": None, "source": None}
