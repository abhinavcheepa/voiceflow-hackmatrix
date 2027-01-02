"""Encrypted runtime secret store for provider API keys & model configs (Phase 2B K1).

Keys saved in the app (admin panel, Model Hub) are encrypted at rest with Fernet inside platform.db
(`secrets`). There is one set for every business, and it goes before `.env` at once, without a restart.
"""
from __future__ import annotations

import builtins
import logging
import os
import stat
import sys
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from app import BACKEND
from app.core import db
from app.ai.provider_registry import PROVIDER_REGISTRY

log = logging.getLogger("voiceflow.secrets")

_KEY_FILE = BACKEND / ".secrets_key"
_saved: dict[str, str] | None = None  # the keys saved in the app; None until they are read
_from_env: dict[str, str | None] = {}  # what the server was started with, for each key replaced since
_WARNED_BAD_KEY = False

# Where a module keeps its own copy of a key, taken when it was loaded.
_COPIES = (("app.ai.brain", "GROQ_KEY"), ("app.ai.brain", "CHAT_API_KEY"), ("app.ai.brain", "FALLBACK_API_KEY"), ("app.speech.voice", "API_KEY"))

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
        "PLIVO_AUTH_ID",
        "PLIVO_AUTH_TOKEN",
        "BREVO_API_KEY",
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


def _use(name: str, value: str | None) -> None:
    """From now on every reader finds `value`: most ask os.environ each time, a few modules keep a copy."""
    old = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    for module, copy in _COPIES:
        if old and getattr(sys.modules.get(module), copy, None) == old:
            setattr(sys.modules[module], copy, value or "")


def load() -> dict[str, str]:
    """The keys saved in the app, put in use the first time they are asked for."""
    global _saved, _WARNED_BAD_KEY
    if _saved is None:
        try:
            rows = db.secrets_all()
        except Exception:  # the tables are not made yet: look again next time
            return {}
        found = {}
        for name, enc in rows.items():
            try:
                found[name] = _fernet().decrypt(enc).decode("utf-8")
            except (InvalidToken, ValueError):
                if not _WARNED_BAD_KEY:
                    log.warning("Could not decrypt stored secret '%s' (SECRETS_KEY changed?); falling back to env.", name)
                    _WARNED_BAD_KEY = True
        for name, value in found.items():
            _from_env.setdefault(name, os.environ.get(name))
            _use(name, value)
        _saved = found
    return _saved


def clear_cache() -> None:
    """Back to how the server starts: the keys from its settings, the saved ones not read yet."""
    global _saved
    for name, value in _from_env.items():
        _use(name, value)
    _from_env.clear()
    _saved = None


def _validate_name(name: str) -> str:
    clean = (name or "").strip()
    if clean in _FORBIDDEN_NAMES or clean not in allowed_names():
        raise ValueError(f"Secret name {clean!r} is not permitted in the provider secret store")
    return clean


def get(name: str, default: str = "") -> str:
    """Return UI-stored value (decrypted) -> os.environ -> non-secret default -> `default`."""
    clean = (name or "").strip()
    if not clean or clean in _FORBIDDEN_NAMES:
        return os.getenv(clean, default).strip()

    if clean in non_secret_names():
        cfg = db.get_setting(f"provider_cfg:{clean}")
        if cfg:
            return cfg.strip()
        env_v = os.getenv(clean, "").strip()
        return env_v or _NON_SECRET_DEFAULTS.get(clean, default)

    return load().get(clean) or os.getenv(clean, "").strip() or default


def set_together(values: dict[str, str]) -> None:
    """Save keys that only work as a pair: all of them or, if that fails, none."""
    saved = load()
    values = {_validate_name(name): value.strip() for name, value in values.items()}
    db.secrets_set({name: _fernet().encrypt(value.encode("utf-8")) for name, value in values.items()})
    for name, value in values.items():
        saved[name] = value
        _from_env.setdefault(name, os.environ.get(name))
        _use(name, value)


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
    set_together({clean: val})


def delete(name: str) -> None:
    """Remove UI-saved value so resolution falls back to `.env`."""
    clean = _validate_name(name)
    if clean in non_secret_names():
        db.set_setting(f"provider_cfg:{clean}", "")
        return
    db.secret_delete(clean)
    if load().pop(clean, None) is not None:
        _use(clean, _from_env.pop(clean))


def status(name: str) -> dict:
    """Return `{configured, last4, source}` without ever exposing plaintext secrets."""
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

    if ui_val := load().get(clean):
        return {"configured": True, "last4": ui_val[-4:] if len(ui_val) >= 8 else None, "source": "ui"}

    env_val = os.getenv(clean, "").strip()
    if env_val:
        return {"configured": True, "last4": env_val[-4:] if len(env_val) >= 8 else None, "source": "env"}

    return {"configured": False, "last4": None, "source": None}
