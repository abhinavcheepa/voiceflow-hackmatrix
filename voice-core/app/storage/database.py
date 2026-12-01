import os
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from app.config import settings


class Base(DeclarativeBase):
    pass


from sqlalchemy.pool import NullPool

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
    poolclass=NullPool if settings.is_test else None,
)

async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db():
    async with async_session() as session:
        yield session


def get_registered_tts_providers() -> set[str]:
    """Dynamically derives all registered TTS provider names from TTSRouter."""
    from app.providers.tts_router import TTSRouter
    router = TTSRouter()
    return {router.chatterbox.name, router.sarvam.name, router.elevenlabs.name}


REGISTERED_TTS_PROVIDERS = {"sarvam_bulbul", "elevenlabs", "chatterbox_gpu"}


async def validate_stock_mappings():
    """Validates that all active stock voice mappings correspond strictly to registered providers."""
    registered = get_registered_tts_providers()
    from app.storage.models import StockVoiceMapping
    from sqlalchemy import select
    async with async_session() as session:
        q = select(StockVoiceMapping).where(StockVoiceMapping.is_active == True)
        res = await session.execute(q)
        mappings = res.scalars().all()
        for m in mappings:
            if m.provider_name not in registered:
                raise ValueError(
                    f"Invalid stock voice mapping '{m.id}': provider '{m.provider_name}' is not in registered providers {registered}."
                )


async def init_db():
    if not settings.is_test:
        raise RuntimeError("init_db with create_all is strictly forbidden outside APP_ENV=test. Run 'alembic upgrade head' instead.")
    import app.storage.models  # noqa: F401
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    from app.storage.models import StockVoiceMapping
    from sqlalchemy import select
    async with async_session() as session:
        q = select(StockVoiceMapping).where(StockVoiceMapping.voice_id == "sarvam_default")
        res = await session.execute(q)
        if not res.scalars().first():
            m1 = StockVoiceMapping(
                id="sm_sarvam_default_sarvam",
                voice_id="sarvam_default",
                provider_name="sarvam_bulbul",
                provider_voice_id="meera",
                is_active=True
            )
            m2 = StockVoiceMapping(
                id="sm_sarvam_default_eleven",
                voice_id="sarvam_default",
                provider_name="elevenlabs",
                provider_voice_id="21m00Tcm4TlvDq8ikWAM",
                is_active=True
            )
            session.add(m1)
            session.add(m2)
            await session.commit()

    # Seed default test API key for test environment
    if settings.VOICE_CORE_API_KEY:
        from app.storage.models import TenantApiKey, Tenant
        from app.core.auth import hash_api_key
        async with async_session() as session:
            q_t = select(Tenant).where(Tenant.id == "test_tenant_01")
            res_t = await session.execute(q_t)
            if not res_t.scalars().first():
                t1 = Tenant(id="test_tenant_01", name="Default Test Tenant")
                session.add(t1)
                await session.commit()
            key_h = hash_api_key(settings.VOICE_CORE_API_KEY)
            q_k = select(TenantApiKey).where(
                (TenantApiKey.key_hash == key_h) | (TenantApiKey.id == "key_test_default")
            )
            res_k = await session.execute(q_k)
            existing_k = res_k.scalars().first()
            if not existing_k:
                k1 = TenantApiKey(
                    id="key_test_default",
                    tenant_id="test_tenant_01",
                    key_hash=key_h,
                    name="Test Default Key",
                    is_active=True
                )
                session.add(k1)
                await session.commit()
            elif existing_k.key_hash != key_h:
                existing_k.key_hash = key_h
                await session.commit()
    await validate_stock_mappings()

