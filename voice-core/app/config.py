import os
from urllib.parse import urlparse
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_ENV: str = "production"
    LOG_LEVEL: str = "INFO"

    @property
    def is_test(self) -> bool:
        return self.APP_ENV == "test"

    HOST: str = "0.0.0.0"
    PORT: int = 8200

    # Production credentials and endpoints: NO insecure defaults in production.
    # Defaults are populated strictly in test mode via model_post_init.
    VOICE_CORE_API_KEY: Optional[str] = None
    VOICEFLOW_SERVICE_TOKEN: Optional[str] = None
    DATABASE_URL: Optional[str] = None
    REDIS_URL: Optional[str] = None

    S3_ENDPOINT: Optional[str] = None
    S3_ACCESS_KEY: Optional[str] = None
    S3_SECRET_KEY: Optional[str] = None
    S3_BUCKET: Optional[str] = None
    S3_SECURE: bool = False
    LOCAL_STORAGE_DIR: str = "./storage_data"

    # STT & TTS Settings
    STT_MODEL_SIZE: Optional[str] = None
    STT_DEVICE: Optional[str] = None
    STT_MAX_AUDIO_BYTES: int = 25 * 1024 * 1024  # 25MB

    # Provider Keys
    SARVAM_API_KEY: Optional[str] = None
    ELEVENLABS_API_KEY: Optional[str] = None

    # Feature Flags & External Leak Controls
    ENABLE_VOICE_CLONING_PROD: bool = False
    ENABLE_OMNIVOICE_PREVIEW: bool = False
    OMNIVOICE_MODEL: str = "k2-fsa/OmniVoice"
    OMNIVOICE_DEVICE: str = "cpu"
    ALLOW_EXTERNAL_STT: bool = False
    ALLOW_EXTERNAL_LLM: bool = False
    ALLOW_EXTERNAL_TTS: bool = False
    ALLOW_EXTERNAL_DATA_LEAK_ACK: bool = False

    model_config = SettingsConfigDict(
        env_file=".env.test" if os.getenv("APP_ENV", "production").lower() == "test" else ".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()


def validate_environment_safety(cfg: Settings):
    """Enforces safety guards for both test and production environments.
    
    In APP_ENV=test:
    - Network DB hostname must strictly be in {"localhost", "127.0.0.1", "postgres-test"}.
    - DB name must end with '_test' (or '_test.db' for sqlite).
    - Storage endpoint hostname must strictly be in {"localhost", "127.0.0.1", "minio-test"}.
    - S3 bucket name must end with '-test'.
    - Redis host must strictly be in {"localhost", "127.0.0.1", "redis-test"}.
    
    In APP_ENV=production:
    - Fail fast unless VOICE_CORE_API_KEY is explicitly set.
    - Reject repo default API key and any key under 32 chars or < 16 unique chars.
    - Reject SQLite and database names ending with '_test' or '_test.db'.
    - S3 credentials must be set and cannot be 'minioadmin'.
    - Bucket must be set and cannot end with '-test'.
    - REDIS_URL must be set and cannot point to 'redis-test'.
    - STT_MODEL_SIZE and STT_DEVICE must be explicitly set.
    """
    if cfg.is_test:
        db_url = cfg.DATABASE_URL or ""
        parsed_db = urlparse(db_url)
        hostname = (parsed_db.hostname or "").lower()
        allowed_db_hosts = {"localhost", "127.0.0.1", "postgres-test"}

        # Extract db name
        db_path = parsed_db.path.strip("/")
        db_name = db_path.split("/")[-1] if db_path else ""

        if parsed_db.scheme.startswith("sqlite"):
            is_valid_sqlite = (
                ":memory:" in db_url
                or db_name.endswith("_test.db")
                or db_name.endswith("_test")
            )
            if not is_valid_sqlite:
                raise RuntimeError(
                    f"SAFETY GUARD: Refusing to start in test mode (APP_ENV={cfg.APP_ENV}) with SQLite database '{db_name}'. DB name must end with '_test' or '_test.db'."
                )
        else:
            if hostname not in allowed_db_hosts:
                raise RuntimeError(
                    f"SAFETY GUARD: Refusing to start in test mode (APP_ENV={cfg.APP_ENV}) against disallowed DB host: '{hostname}'."
                )
            if not db_name.endswith("_test"):
                raise RuntimeError(
                    f"SAFETY GUARD: Refusing to start in test mode (APP_ENV={cfg.APP_ENV}) against database '{db_name}'. DB name must end with '_test'."
                )

        # Storage endpoint validation
        endpoint = cfg.S3_ENDPOINT or ""
        parsed_s3 = urlparse(endpoint)
        s3_host = (parsed_s3.hostname or "").lower()
        allowed_s3_hosts = {"localhost", "127.0.0.1", "minio-test"}

        if s3_host not in allowed_s3_hosts:
            raise RuntimeError(
                f"SAFETY GUARD: Refusing to start in test mode (APP_ENV={cfg.APP_ENV}) against disallowed storage host: '{s3_host}'. Must be in {allowed_s3_hosts}."
            )

        # Bucket name validation
        bucket = cfg.S3_BUCKET or ""
        if not bucket.endswith("-test"):
            raise RuntimeError(
                f"SAFETY GUARD: Refusing to start in test mode (APP_ENV={cfg.APP_ENV}) with bucket '{bucket}'. Bucket name must end with '-test'."
            )

        # Redis URL validation
        redis_url = cfg.REDIS_URL or ""
        parsed_redis = urlparse(redis_url)
        redis_host = (parsed_redis.hostname or "").lower()
        allowed_redis_hosts = {"localhost", "127.0.0.1", "redis-test"}
        if redis_host not in allowed_redis_hosts:
            raise RuntimeError(
                f"SAFETY GUARD: Refusing to start in test mode (APP_ENV={cfg.APP_ENV}) against disallowed Redis host: '{redis_host}'. Must be in {allowed_redis_hosts}."
            )
    else:
        # APP_ENV=production safety validations
        api_key = cfg.VOICE_CORE_API_KEY or ""
        if not api_key:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without VOICE_CORE_API_KEY explicitly set.")
        if api_key == "vc_test_secret_key_12345678901234567890":
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode with default repo test API key.")
        if len(api_key) < 32 or len(set(api_key)) < 16:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode with insecure API key. Must be at least 32 random characters.")

        db_url = cfg.DATABASE_URL or ""
        if not db_url:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without DATABASE_URL explicitly set.")
        parsed_db = urlparse(db_url)
        if parsed_db.scheme.startswith("sqlite"):
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode with SQLite database.")
        db_path = parsed_db.path.strip("/")
        db_name = db_path.split("/")[-1] if db_path else ""
        if db_name.endswith("_test") or db_name.endswith("_test.db"):
            raise RuntimeError(f"SAFETY GUARD: Refusing to start in production mode with test database name '{db_name}'.")

        s3_key = cfg.S3_ACCESS_KEY or ""
        s3_secret = cfg.S3_SECRET_KEY or ""
        if not s3_key or not s3_secret:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without S3 credentials explicitly set.")
        if s3_key == "minioadmin" or s3_secret == "minioadmin":
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode with default 'minioadmin' S3 credentials.")

        bucket = cfg.S3_BUCKET or ""
        if not bucket:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without S3_BUCKET explicitly set.")
        if bucket.endswith("-test"):
            raise RuntimeError(f"SAFETY GUARD: Refusing to start in production mode with test bucket name '{bucket}'.")

        redis_url = cfg.REDIS_URL or ""
        if not redis_url:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without REDIS_URL explicitly set.")
        parsed_redis = urlparse(redis_url)
        redis_host = (parsed_redis.hostname or "").lower()
        if redis_host == "redis-test" or "/redis-test" in redis_url:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode against test Redis service 'redis-test'.")

        if not cfg.STT_MODEL_SIZE:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without explicit STT_MODEL_SIZE.")
        if not cfg.STT_DEVICE:
            raise RuntimeError("SAFETY GUARD: Refusing to start in production mode without explicit STT_DEVICE.")

        if (cfg.ALLOW_EXTERNAL_STT or cfg.ALLOW_EXTERNAL_LLM or cfg.ALLOW_EXTERNAL_TTS) and not cfg.ALLOW_EXTERNAL_DATA_LEAK_ACK:
            raise RuntimeError(
                "SAFETY GUARD: Refusing to start in production mode with external data transmission enabled (ALLOW_EXTERNAL_STT, ALLOW_EXTERNAL_LLM, or ALLOW_EXTERNAL_TTS) without explicit acknowledgement via ALLOW_EXTERNAL_DATA_LEAK_ACK=true."
            )

        if cfg.ENABLE_OMNIVOICE_PREVIEW:
            raise RuntimeError(
                "SAFETY GUARD: Refusing to start in production mode with ENABLE_OMNIVOICE_PREVIEW=true (OmniVoice pretrained weights are CC-BY-NC non-commercial)."
            )



