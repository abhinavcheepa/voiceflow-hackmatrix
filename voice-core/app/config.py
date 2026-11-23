from urllib.parse import urlparse
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    APP_ENV: str = "production"
    LOG_LEVEL: str = "INFO"

    @property
    def is_test(self) -> bool:
        return self.APP_ENV == "test"

    HOST: str = "0.0.0.0"
    PORT: int = 8200
    VOICE_CORE_API_KEY: str = "vc_test_secret_key_12345678901234567890"

    # Database (default for tests ends with _test.db)
    DATABASE_URL: str = "sqlite+aiosqlite:///./voice_core_test.db"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # S3 / MinIO
    S3_ENDPOINT: Optional[str] = "http://localhost:9000"
    S3_ACCESS_KEY: Optional[str] = "minioadmin"
    S3_SECRET_KEY: Optional[str] = "minioadmin"
    S3_BUCKET: str = "voiceflow-assets-test"
    S3_SECURE: bool = False
    LOCAL_STORAGE_DIR: str = "./storage_data"

    # STT & TTS Settings
    STT_MODEL_SIZE: str = "tiny"
    STT_DEVICE: str = "cpu"
    STT_MAX_AUDIO_BYTES: int = 25 * 1024 * 1024  # 25MB

    # Provider Keys
    SARVAM_API_KEY: Optional[str] = None
    ELEVENLABS_API_KEY: Optional[str] = None


settings = Settings()


def validate_environment_safety(cfg: Settings):
    """Enforces safety guard: APP_ENV=test is strictly forbidden from connecting to production databases or storage.
    
    Hardened rules:
    - No substring matching on hostnames.
    - Network DB hostname must strictly be in {"localhost", "127.0.0.1", "postgres-test"}.
    - DB name must end with '_test' (or '_test.db' for sqlite).
    - Storage endpoint hostname must strictly be in {"localhost", "127.0.0.1", "minio-test"}.
    - S3 bucket name must end with '-test'.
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



