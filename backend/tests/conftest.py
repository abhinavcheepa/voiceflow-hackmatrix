"""Pytest configuration and strict test isolation fixtures.

Guarantees that NO test can ever open or modify the production database (voiceflow.db).
"""
import os
import sys
import tempfile
from pathlib import Path
import pytest

# Ensure backend directory is in sys.path
backend_dir = Path(__file__).resolve().parents[1]
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

PROD_DB_PATH = os.path.normpath(os.path.abspath(backend_dir / "voiceflow.db"))


def pytest_sessionstart(session):
    """Enforce test mode and block pytest from starting if DB_PATH points to production."""
    os.environ["VF_TEST_MODE"] = "1"
    os.environ["VF_OFFLINE"] = "1"  # Fast offline tests by default
    # auth.py defaults ENV to "production" (fail closed); tests explicitly opt into development mode here.
    os.environ.setdefault("ENV", "development")

    if sys.platform == "win32":
        import asyncio
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except Exception:
            pass

    for var in ("DB_PATH", "DATABASE_PATH"):
        val = os.environ.get(var)
        if val:
            resolved = os.path.normpath(os.path.abspath(val))
            if resolved == PROD_DB_PATH:
                raise pytest.UsageError(
                    f"\n[CRITICAL SAFETY GUARD] Refusing to start pytest!\n"
                    f"Environment variable {var}='{val}' resolves directly to live production database:\n"
                    f"  {PROD_DB_PATH}\n"
                    f"Tests must NEVER run against live database data."
                )

    # Set a safe temporary DB for module-level collection imports
    default_test_db = os.path.normpath(os.path.join(tempfile.gettempdir(), f"vf_pytest_default_{os.getpid()}.db"))
    os.environ["DB_PATH"] = default_test_db
    os.environ["DATABASE_PATH"] = default_test_db
    from app.core import db
    db.DB_PATH = default_test_db
    try:
        db.init()
    except Exception:
        pass


@pytest.fixture(scope="session", autouse=True)
def session_isolated_db(tmp_path_factory):
    """Session-wide isolated SQLite database for tests that do not configure their own tmp_path."""
    session_dir = tmp_path_factory.mktemp("session_voiceflow_db")
    test_db_path = str(session_dir / "voiceflow_session_test.db")

    os.environ["DB_PATH"] = test_db_path
    os.environ["DATABASE_PATH"] = test_db_path

    from app.core import db
    orig = db.DB_PATH, db.PLATFORM_DB_PATH, db._TENANTS_DIR
    # Logins and other businesses too: left in the temp folder, one run's files hid failures in the next.
    db.DB_PATH, db.PLATFORM_DB_PATH, db._TENANTS_DIR = (
        test_db_path, str(session_dir / "platform.db"), str(session_dir / "tenants"))
    db.init()
    db.init_platform()

    yield test_db_path

    db.DB_PATH, db.PLATFORM_DB_PATH, db._TENANTS_DIR = orig


@pytest.fixture(autouse=True)
def guard_no_prod_db_access():
    """Per-test guard asserting that DB_PATH never resolves to production voiceflow.db."""
    from app.core import db
    current_path = os.path.normpath(os.path.abspath(db.DB_PATH))
    if current_path == PROD_DB_PATH:
        raise RuntimeError(
            f"TEST ISOLATION VIOLATION: db.DB_PATH is pointing to production database '{PROD_DB_PATH}'!"
        )
    yield
    current_path_after = os.path.normpath(os.path.abspath(db.DB_PATH))
    if current_path_after == PROD_DB_PATH:
        raise RuntimeError(
            f"TEST ISOLATION VIOLATION: db.DB_PATH was left pointing to production database '{PROD_DB_PATH}' after test execution!"
        )


@pytest.fixture(autouse=True)
def isolate_auth_and_voice_state(monkeypatch):
    """Prevent module-level auth, .env API_TOKEN, outbound flags, or voice circuit-breaker mutations from leaking across tests."""
    from app.security import auth
    from app.security import outbound_http
    from app.calls import vapi
    from app.speech import voice

    orig_cb = voice.circuit_breaker
    voice.circuit_breaker = voice.TTSCircuitBreaker()
    vapi.outbound_rate_limiter.reset()
    orig_token = auth.API_TOKEN
    orig_env = auth.ENV
    orig_prod = auth.IS_PROD
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    for flag in ("ALLOW_EXTERNAL_STT", "ALLOW_EXTERNAL_LLM", "ALLOW_EXTERNAL_TTS", "ALLOW_EXTERNAL_TELEPHONY"):
        monkeypatch.delenv(flag, raising=False)
        monkeypatch.setattr(outbound_http, flag, False)
    # _current_provider() reads a 'voice_provider' override from the DB before the
    # VOICE_PROVIDER env default; test_models_hub (and the provider endpoints) persist
    # one into the shared session DB, so clear it so each test starts from the env default.
    # test_models_hub persists a 'voice_provider' override into the shared session DB;
    # _current_provider() reads it before the env default, so clear it between tests to
    # stop the provider leaking into later voice tests.
    from app.core import db
    try:
        db.set_setting("voice_provider", "")
    except Exception:
        pass
    yield
    voice.circuit_breaker = orig_cb
    vapi.outbound_rate_limiter.reset()
    auth.API_TOKEN = orig_token
    auth.ENV = orig_env
    auth.IS_PROD = orig_prod
