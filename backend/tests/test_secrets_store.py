"""Tests for encrypted provider secret store (Phase 2B K1)."""
from cryptography.fernet import Fernet
import pytest

from app.core import db
from app.security import secrets_store


@pytest.fixture(autouse=True)
def isolated_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "secrets.db"))
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    db.init_platform()
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode("utf-8"))
    secrets_store.clear_cache()
    secrets_store._WARNED_BAD_KEY = False
    db.init()
    yield
    secrets_store.clear_cache()


def test_secret_roundtrip_encrypted_and_env_fallback(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "env_secret_9999")
    assert secrets_store.get("SARVAM_API_KEY") == "env_secret_9999"
    assert secrets_store.status("SARVAM_API_KEY")["source"] == "env"

    raw_secret = "sk_ui_live_abcd1234"
    secrets_store.set("SARVAM_API_KEY", raw_secret)
    assert secrets_store.get("SARVAM_API_KEY") == raw_secret

    # Verify DB row stores Fernet ciphertext and NEVER plaintext
    raw_blob = db.secrets_all()["SARVAM_API_KEY"]
    assert raw_secret.encode("utf-8") not in raw_blob
    assert b"abcd1234" not in raw_blob

    st = secrets_store.status("SARVAM_API_KEY")
    assert st == {"configured": True, "last4": "1234", "source": "ui"}
    assert raw_secret not in str(st)

    # Deleting falls back to env cleanly
    secrets_store.delete("SARVAM_API_KEY")
    assert secrets_store.get("SARVAM_API_KEY") == "env_secret_9999"
    assert secrets_store.status("SARVAM_API_KEY")["source"] == "env"


def test_whitelist_rejects_auth_tokens():
    for forbidden in ("API_TOKEN", "WA_BRIDGE_TOKEN", "ASSISTANT_PIN", "UNKNOWN_ENV_VAR"):
        with pytest.raises(ValueError, match="not permitted"):
            secrets_store.set(forbidden, "hacked_value")


def test_corrupt_or_rotated_secrets_key_falls_back_without_crashing(monkeypatch):
    secrets_store.set("GROQ_API_KEY", "gsk_ui_secret_5678")
    secrets_store.clear_cache()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_env_backup_4321")
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode("utf-8"))

    assert secrets_store.get("GROQ_API_KEY") == "gsk_env_backup_4321"
    st = secrets_store.status("GROQ_API_KEY")
    assert st["configured"] is True
    assert st["source"] == "env"
    assert st["last4"] == "4321"


def test_short_secret_hides_last4():
    secrets_store.set("CARTESIA_API_KEY", "short1")
    st = secrets_store.status("CARTESIA_API_KEY")
    assert st == {"configured": True, "last4": None, "source": "ui"}

