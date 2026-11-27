import datetime
from sqlalchemy import (
    Column,
    String,
    Boolean,
    Float,
    Integer,
    DateTime,
    Text,
)
from app.storage.database import Base
from app.storage import calling  # register inbound calling tables for Alembic


class Voice(Base):
    __tablename__ = "voices"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), nullable=False, default="default")
    owner_id = Column(String(64), nullable=False)
    name = Column(String(255), nullable=False)
    voice_type = Column(String(32), nullable=False, default="cloned")
    status = Column(String(32), nullable=False, default="ready")
    provider = Column(String(32), nullable=False, default="chatterbox")
    sample_rate = Column(Integer, default=24000)
    embedding_path = Column(Text, nullable=True)
    consent_id = Column(String(64), nullable=True)  # Enforced consent reference column
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class VoiceConsent(Base):
    __tablename__ = "voice_consents"

    id = Column(String(64), primary_key=True)
    voice_id = Column(String(64), nullable=False, unique=True)
    tenant_id = Column(String(64), nullable=False, default="default")
    owner_id = Column(String(64), nullable=False)
    phrase_text = Column(Text, nullable=False)
    phrase_audio_path = Column(Text, nullable=False)
    audio_hash = Column(String(64), nullable=False)
    wer_score = Column(Float, default=0.0)
    accepted_at = Column(DateTime, default=datetime.datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)


class DeletionRecord(Base):
    __tablename__ = "deletion_records"

    id = Column(String(64), primary_key=True)
    voice_id = Column(String(64), nullable=False)
    owner_id = Column(String(64), nullable=False)
    tenant_id = Column(String(64), nullable=False)
    deleted_at = Column(DateTime, default=datetime.datetime.utcnow)
    artifacts_removed = Column(Text, nullable=False)


class ProviderCall(Base):
    __tablename__ = "provider_calls"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), nullable=False, default="default")
    call_type = Column(String(32), nullable=False)  # stt, tts, clone
    provider_name = Column(String(64), nullable=False)
    latency_ms = Column(Integer, nullable=False)
    input_units = Column(Integer, default=0)
    cost_inr = Column(Float, default=0.0)
    success = Column(Boolean, nullable=False, default=True)
    is_mock = Column(Boolean, nullable=False, default=False)
    error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class StockVoiceMapping(Base):
    __tablename__ = "stock_voice_mappings"

    id = Column(String(64), primary_key=True)
    voice_id = Column(String(64), nullable=False, index=True)
    provider_name = Column(String(64), nullable=False)
    provider_voice_id = Column(String(64), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)


class AudioAsset(Base):
    __tablename__ = "audio_assets"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), nullable=False, default="default")
    voice_id = Column(String(64), nullable=True, index=True)
    path = Column(Text, nullable=False)
    kind = Column(String(32), nullable=False)  # 'sample', 'consent', 'cache_tts'
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(String(64), primary_key=True)
    name = Column(String(128), nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class TenantApiKey(Base):
    __tablename__ = "tenant_api_keys"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), nullable=False, index=True)
    key_hash = Column(String(64), nullable=False, unique=True, index=True)
    name = Column(String(128), nullable=False, default="Default Key")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)




