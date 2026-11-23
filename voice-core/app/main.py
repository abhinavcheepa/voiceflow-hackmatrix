import logging
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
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
        # Validate stock mappings against registered provider set in production
        from app.storage.database import validate_stock_mappings
        await validate_stock_mappings()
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

    return app


app = create_app()

