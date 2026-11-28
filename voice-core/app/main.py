import logging
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings, validate_environment_safety
from app.core.logging import StructuredLoggingMiddleware
from app.core.auth import verify_api_key

# Configure root logger
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

logger = logging.getLogger("voice_core")


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_environment_safety(settings)
    logger.info("Initializing voice-core service...")
    from app.storage.blob import init_storage
    init_storage()
    # In production, schema migrations are executed via 'alembic upgrade head'.
    # create_all is restricted strictly to test environments.
    if settings.is_test:
        from app.storage.database import init_db
        await init_db()
    else:
        # Check that the running DB's alembic revision matches the repository head revision
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from alembic.migration import MigrationContext
        from app.storage.database import engine
        import os

        def _check_revision(connection):
            context = MigrationContext.configure(connection)
            current_rev = context.get_current_revision()
            base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            alembic_ini_path = os.path.join(base_dir, "alembic.ini")
            if not os.path.exists(alembic_ini_path):
                alembic_ini_path = "alembic.ini"
            alembic_cfg = Config(alembic_ini_path)
            script = ScriptDirectory.from_config(alembic_cfg)
            head_rev = script.get_current_head()
            if current_rev != head_rev:
                raise RuntimeError(
                    f"Database schema revision mismatch: DB is at {current_rev}, repo head is at {head_rev}. "
                    f"Run 'alembic upgrade head' before starting the service."
                )

        async with engine.connect() as conn:
            await conn.run_sync(_check_revision)

        # Validate stock mappings against registered provider set in production
        from app.storage.database import validate_stock_mappings
        await validate_stock_mappings()

        # Warm and preload local FasterWhisper STT model
        try:
            from app.api.v1.stt import whisper_provider
            logger.info("Preloading and warming STT model: %s on %s", settings.STT_MODEL_SIZE, settings.STT_DEVICE)
            whisper_provider._get_model()
            logger.info("STT model warmed successfully.")
        except Exception as stt_err:
            logger.warning("STT model warm-up warning (will load on first call): %s", stt_err)
    logger.info("voice-core service initialization complete.")
    yield
    logger.info("Shutting down voice-core service...")



def create_app() -> FastAPI:
    app = FastAPI(
        title="voice-core",
        description="Self-built voice microservice for VoiceFlow AI",
        version="1.0.0",
        lifespan=lifespan,
    )

    # Middleware
    app.add_middleware(StructuredLoggingMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Health Check (Public, probes database with SELECT 1, returns 503 if down)
    @app.get("/health", tags=["system"])
    async def health_check():
        from app.storage.database import async_session
        from sqlalchemy import text
        from fastapi.responses import JSONResponse
        try:
            async with async_session() as session:
                await session.execute(text("SELECT 1"))
            db_status = "connected"
        except Exception as e:
            logger.error("Health check DB probe failed: %s", e)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "DOWN",
                    "version": "1.0.0",
                    "app_env": settings.APP_ENV,
                    "database": "unhealthy",
                    "error": str(e)
                }
            )

        return {
            "status": "UP",
            "version": "1.0.0",
            "app_env": settings.APP_ENV,
            "database": db_status,
        }

    # Protected router includes
    from app.api.v1.stt import router as stt_router
    from app.api.v1.tts import router as tts_router
    from app.api.v1.voices import router as voices_router
    from app.api.v1.providers import router as providers_router
    from app.api.v1.tenants import router as tenants_router

    if settings.APP_ENV.lower() in {"development", "test"}:
        from app.api.v1.omnivoice import router as omnivoice_router

        app.include_router(
            omnivoice_router, prefix="/v1", dependencies=[Depends(verify_api_key)],
        )
    app.include_router(
        stt_router,
        prefix="/v1",
        dependencies=[Depends(verify_api_key)],
    )
    app.include_router(
        tts_router,
        prefix="/v1",
        dependencies=[Depends(verify_api_key)],
    )
    app.include_router(
        voices_router,
        prefix="/v1",
        dependencies=[Depends(verify_api_key)],
    )
    app.include_router(
        providers_router,
        prefix="/v1",
        dependencies=[Depends(verify_api_key)],
    )
    app.include_router(
        tenants_router,
        prefix="/v1",
        dependencies=[Depends(verify_api_key)],
    )

    # Secure Audio Asset Endpoint with Tenant Isolation and Path Traversal Protection
    @app.get("/v1/audio/{filename:path}", tags=["Audio"])
    async def get_audio_file(
        filename: str,
        request: Request,
        _token: str = Depends(verify_api_key),
    ):
        import os
        # Reject directory traversal attempts and dangerous characters
        if ".." in filename or "/" in filename or "\\" in filename or "\x00" in filename:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid audio filename: path traversal characters detected."
            )

        from app.core.auth import get_current_tenant_id
        from app.storage.database import async_session
        from app.storage.models import AudioAsset
        from sqlalchemy import select

        tenant_id = get_current_tenant_id(request)

        async with async_session() as session:
            # Match filename in path, strictly scoped by tenant_id
            q = select(AudioAsset).where(
                AudioAsset.tenant_id == tenant_id,
                AudioAsset.path.like(f"%{filename}")
            )
            res = await session.execute(q)
            asset = res.scalars().first()

        if not asset or not os.path.exists(asset.path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Audio file not found or unauthorized."
            )

        # Content-Type mapping
        media_type = "audio/ogg"
        if filename.endswith(".wav"):
            media_type = "audio/wav"
        elif filename.endswith(".mp3"):
            media_type = "audio/mpeg"

        return FileResponse(asset.path, media_type=media_type)

    return app


app = create_app()

