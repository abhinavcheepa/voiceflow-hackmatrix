# voice-core Data Model & Migration Strategy

## 1. Relational Entity-Relationship Diagram

```
┌────────────────────────┐
│        tenants         │
├────────────────────────┤
│ id (UUID, PK)          │◄──────────────────────┐
│ name (VARCHAR)         │                       │
│ created_at (TIMESTAMPTZ│                       │
└───────────┬────────────┘                       │
            │ 1:N                                │
            ▼                                    │
┌────────────────────────┐              ┌────────┴───────────────┐
│         voices         │              │      audit_events      │
├────────────────────────┤              ├────────────────────────┤
│ id (VARCHAR, PK)       │              │ id (UUID, PK)          │
│ tenant_id (UUID, FK)   │              │ tenant_id (UUID, FK)   │
│ name (VARCHAR)         │              │ actor_type (VARCHAR)   │
│ voice_type (ENUM)      │              │ event_type (VARCHAR)   │
│ status (ENUM)          │              │ payload (JSONB)        │
│ embedding_path (TEXT)  │              │ created_at (TIMESTAMPTZ│
└───────────┬────────────┘              └────────────────────────┘
            │ 1:1                                ▲
            ▼                                    │
┌────────────────────────┐                       │
│    voice_consents      │                       │
├────────────────────────┤                       │
│ id (UUID, PK)          │                       │
│ voice_id (VARCHAR, FK) │                       │
│ declaration_text (TEXT)│                       │
│ consent_audio_s3 (TEXT)│                       │
│ wer_score (FLOAT)      │                       │
│ verified_at (TIMESTAMPT│                       │
│ revoked_at (TIMESTAMPTZ│                       │
└────────────────────────┘                       │
                                                 │
┌────────────────────────┐              ┌────────┴───────────────┐
│      audio_assets      │              │       jobs_queue       │
├────────────────────────┤              ├────────────────────────┤
│ id (UUID, PK)          │              │ id (VARCHAR, PK)       │
│ tenant_id (UUID, FK)   │              │ tenant_id (UUID, FK)   │
│ storage_path (TEXT)    │              │ job_type (VARCHAR)     │
│ sha256_hash (VARCHAR)  │              │ status (VARCHAR)       │
│ watermarked (BOOLEAN)  │              │ error_detail (TEXT)    │
│ expires_at (TIMESTAMPTZ│              │ created_at (TIMESTAMPTZ│
└────────────────────────┘              └────────────────────────┘
```

---

## 2. Production PostgreSQL DDL Schema

```sql
-- Enable necessary extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- Enum Types
CREATE TYPE voice_type_enum AS ENUM ('library', 'cloned');
CREATE TYPE voice_status_enum AS ENUM ('pending', 'processing', 'ready', 'failed', 'revoked');
CREATE TYPE job_status_enum AS ENUM ('queued', 'processing', 'completed', 'failed');
CREATE TYPE provider_call_type_enum AS ENUM ('stt', 'tts', 'clone');

-- 1. Tenants Table
CREATE TABLE IF NOT EXISTS tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    slug VARCHAR(100) UNIQUE NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 2. Voices Table
CREATE TABLE IF NOT EXISTS voices (
    id VARCHAR(64) PRIMARY KEY, -- e.g. 'v_clone_99a81e'
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    voice_type voice_type_enum NOT NULL DEFAULT 'cloned',
    status voice_status_enum NOT NULL DEFAULT 'pending',
    target_language VARCHAR(10) NOT NULL DEFAULT 'hi-IN',
    embedding_s3_uri TEXT,       -- S3 URI for .safetensors / .pt vector
    speaker_gender VARCHAR(10) DEFAULT 'unspecified',
    sample_rate INT NOT NULL DEFAULT 24000,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_voices_tenant ON voices(tenant_id, status);

-- 3. Voice Consents (Strict Non-Repudiation for Indian DPDP Act)
CREATE TABLE IF NOT EXISTS voice_consents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    voice_id VARCHAR(64) NOT NULL UNIQUE REFERENCES voices(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    declaration_text TEXT NOT NULL,
    spoken_audio_s3_uri TEXT NOT NULL,
    stt_transcript_text TEXT NOT NULL,
    wer_score DOUBLE PRECISION NOT NULL,  -- Word Error Rate check vs declaration
    speaker_match_score DOUBLE PRECISION NOT NULL, -- Acoustic similarity to sample
    verified_at TIMESTAMPTZ,
    ip_address INET,
    user_agent TEXT,
    revoked_at TIMESTAMPTZ,
    revocation_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_consents_voice ON voice_consents(voice_id);
CREATE INDEX idx_consents_tenant ON voice_consents(tenant_id);

-- 4. Audio Assets (Stored Media, Temporary Notes, Watermark Verification)
CREATE TABLE IF NOT EXISTS audio_assets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    asset_type VARCHAR(50) NOT NULL, -- 'whatsapp_voice_note', 'call_recording', 'tts_output', 'consent_audio'
    storage_s3_uri TEXT NOT NULL,
    mime_type VARCHAR(50) NOT NULL,
    duration_seconds DOUBLE PRECISION,
    sha256_hash VARCHAR(64) NOT NULL,
    watermarked BOOLEAN NOT NULL DEFAULT FALSE,
    watermark_payload TEXT,
    retention_days INT NOT NULL DEFAULT 30,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_audio_assets_tenant ON audio_assets(tenant_id, expires_at);
CREATE INDEX idx_audio_assets_hash ON audio_assets(sha256_hash);

-- 5. Jobs Queue Table (Persistent Status & Polling)
CREATE TABLE IF NOT EXISTS jobs (
    id VARCHAR(64) PRIMARY KEY, -- e.g. 'job_cln_01JAX89'
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    job_type VARCHAR(50) NOT NULL, -- 'voice_clone', 'batch_transcribe'
    status job_status_enum NOT NULL DEFAULT 'queued',
    progress_percent INT NOT NULL DEFAULT 0,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    result JSONB,
    error_detail TEXT,
    idempotency_key VARCHAR(128) UNIQUE,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_jobs_status ON jobs(status, created_at);
CREATE INDEX idx_jobs_tenant ON jobs(tenant_id);

-- 6. Provider Calls (Telemetry, SLA Tracking, and Cost Accounting)
CREATE TABLE IF NOT EXISTS provider_calls (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    call_type provider_call_type_enum NOT NULL,
    provider_name VARCHAR(50) NOT NULL, -- 'faster-whisper', 'sarvam_bulbul', 'elevenlabs'
    latency_ms INT NOT NULL,
    input_units INT NOT NULL, -- character count for TTS, seconds for STT
    cost_inr DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    success BOOLEAN NOT NULL,
    error_code VARCHAR(100),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_provider_calls_metrics ON provider_calls(provider_name, call_type, created_at);

-- 7. Audit Events (Non-repudiable Activity Log)
CREATE TABLE IF NOT EXISTS audit_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    actor_type VARCHAR(50) NOT NULL, -- 'tenant_owner', 'system_worker', 'api_key'
    actor_id VARCHAR(100) NOT NULL,
    event_type VARCHAR(100) NOT NULL, -- 'voice.created', 'consent.granted', 'consent.revoked', 'voice.purged'
    resource_id VARCHAR(100) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    ip_address INET,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_audit_events_tenant ON audit_events(tenant_id, created_at);
```

---

## 3. Alembic Migration Strategy

To transition from the current development SQLite (`backend/voiceflow.db`) to the production PostgreSQL schema:

### Phase 1: Dual-Write Compatibility & DB Abstraction
1. Create `backend/alembic/` configuration targeting PostgreSQL DSN.
2. Maintain table mapping:
   - Existing `conversations` and `messages` remain in VoiceFlow DB.
   - `voices`, `voice_consents`, `audio_assets`, and `provider_calls` are managed inside `voice-core`.
3. Provide an Alembic migration script `0001_voice_core_baseline.py` applying the DDL above.

### Phase 2: Offline Data Backfill
1. Query legacy `cloned_audios` and `settings` (where `key LIKE 'voice_%'`) from SQLite.
2. For each legacy local clone in `backend/clones/*.pt`:
   - Generate a valid `tenants` record.
   - Insert matching `voices` row with `status='ready'`.
   - Create a provisional `voice_consents` record flagged as `legacy_unverified` with administrative audit log.
3. Validate row counts and foreign key integrity.

