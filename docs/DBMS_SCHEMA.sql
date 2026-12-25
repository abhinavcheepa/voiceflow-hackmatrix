-- =============================================================================
-- VoiceGuru AI — Complete DBMS Relational Schema (All 50 Tables)
-- Verified against:
--   Part A: backend/db.py (Schema v7) + backend/automation.py (32 Tables, SQLite WAL)
--   Part B: voice-core/app/storage/models.py + calling.py (18 Tables, PostgreSQL/SQLite)
-- =============================================================================

-- =============================================================================
-- PART A: MAIN APPLICATION DATABASE (backend/voiceflow.db — 32 Tables)
-- =============================================================================
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- -----------------------------------------------------------------------------
-- Domain 1: Schema Versioning, Auth, Encrypted Secrets & Global Configuration
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS owner_credentials (
    tenant_id     TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    jti        TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    csrf_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_exp ON auth_sessions(expires_at);

CREATE TABLE IF NOT EXISTS secrets (
    name       TEXT PRIMARY KEY,
    value_enc  BLOB NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- -----------------------------------------------------------------------------
-- Domain 2: AI Agents, Knowledge Base & Adaptive Q&A Learning
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agents (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    prompt     TEXT NOT NULL,
    greeting   TEXT NOT NULL,
    language   TEXT NOT NULL DEFAULT 'Hindi',
    voice_id   TEXT DEFAULT NULL,
    facts      TEXT DEFAULT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_docs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id   INTEGER DEFAULT NULL,
    filename   TEXT NOT NULL,
    chunks     INTEGER NOT NULL DEFAULT 0,
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_chunks (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id    INTEGER NOT NULL REFERENCES kb_docs(id) ON DELETE CASCADE,
    agent_id  INTEGER DEFAULT NULL,
    text      TEXT NOT NULL,
    embedding BLOB DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_agent ON kb_chunks(agent_id);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_agent_doc ON kb_chunks(agent_id, doc_id);

CREATE TABLE IF NOT EXISTS learned_answers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    INTEGER REFERENCES agents(id),
    question    TEXT NOT NULL,
    answer      TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'conversation',
    confidence  REAL NOT NULL DEFAULT 0.5,
    status      TEXT NOT NULL DEFAULT 'pending',
    use_count   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    approved_at TEXT DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_learned_agent  ON learned_answers(agent_id, status);
CREATE INDEX IF NOT EXISTS idx_learned_status ON learned_answers(status);

-- -----------------------------------------------------------------------------
-- Domain 3: Contacts, Opt-Outs, WhatsApp Threads & Per-Contact Adaptive Tone
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contacts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT DEFAULT NULL,
    phone        TEXT NOT NULL UNIQUE,
    email        TEXT DEFAULT NULL,
    status       TEXT NOT NULL DEFAULT 'New',
    notes        TEXT DEFAULT NULL,
    tenant_id    TEXT NOT NULL DEFAULT 'default',
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contacts_seen      ON contacts(last_seen_at);
CREATE INDEX IF NOT EXISTS idx_contacts_last_seen ON contacts(last_seen_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_contacts_phone_unique ON contacts(phone);

CREATE TABLE IF NOT EXISTS opt_outs (
    phone      TEXT PRIMARY KEY,
    reason     TEXT NOT NULL DEFAULT 'user_requested',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_opt_outs_phone ON opt_outs(phone);

CREATE TABLE IF NOT EXISTS conversations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    phone      TEXT NOT NULL UNIQUE,
    language   TEXT NOT NULL DEFAULT 'Hindi',
    auto_reply INTEGER NOT NULL DEFAULT 1,
    agent_id   INTEGER DEFAULT NULL,
    goal       TEXT DEFAULT NULL,
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_phone_unique ON conversations(phone);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    sender          TEXT NOT NULL CHECK (sender IN ('us', 'them', 'owner')),
    kind            TEXT NOT NULL CHECK (kind IN ('text', 'voice')),
    body            TEXT NOT NULL,
    seconds         INTEGER DEFAULT NULL,
    read            INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    needs_reply     INTEGER NOT NULL DEFAULT 0,
    wa_id           TEXT UNIQUE,
    created_at      TEXT NOT NULL,
    reply_status    TEXT DEFAULT NULL,
    imported        INTEGER NOT NULL DEFAULT 0,
    origin          TEXT DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_msgs_conv           ON messages(conversation_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_msgs_wa_id   ON messages(wa_id);
CREATE INDEX IF NOT EXISTS idx_messages_conv_id    ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_messages_needs_reply ON messages(created_at) WHERE needs_reply = 1;
CREATE INDEX IF NOT EXISTS idx_messages_created    ON messages(created_at);

CREATE TABLE IF NOT EXISTS contact_styles (
    tenant_id        TEXT NOT NULL DEFAULT 'default',
    phone            TEXT NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 1,
    status           TEXT NOT NULL DEFAULT 'pending',
    relationship     TEXT NOT NULL DEFAULT 'unknown',
    formality        TEXT NOT NULL DEFAULT 'neutral',
    address_form     TEXT NOT NULL DEFAULT '',
    language_mix     TEXT NOT NULL DEFAULT '',
    length_style     TEXT NOT NULL DEFAULT 'short',
    emoji_habit      TEXT NOT NULL DEFAULT 'none',
    slang_phrases    TEXT NOT NULL DEFAULT '[]',
    style_summary    TEXT NOT NULL DEFAULT '',
    example_phrases  TEXT NOT NULL DEFAULT '[]',
    manual_override  TEXT NOT NULL DEFAULT '',
    locked           INTEGER NOT NULL DEFAULT 0,
    source_msg_count INTEGER NOT NULL DEFAULT 0,
    last_msg_id      INTEGER NOT NULL DEFAULT 0,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (tenant_id, phone)
);

CREATE TABLE IF NOT EXISTS auto_reply_decisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    phone        TEXT NOT NULL,
    masked_phone TEXT NOT NULL,
    path         TEXT NOT NULL,
    decision     TEXT NOT NULL,
    reason       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON auto_reply_decisions(created_at);

-- -----------------------------------------------------------------------------
-- Domain 4: Voice Calls, Cloned Audios & Provider Telemetry
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS calls (
    id            TEXT PRIMARY KEY,
    vapi_call_id  TEXT UNIQUE,
    caller_key    TEXT DEFAULT NULL,
    name          TEXT NOT NULL DEFAULT 'Unknown',
    phone         TEXT NOT NULL,
    language      TEXT NOT NULL DEFAULT 'Hindi',
    intent        TEXT NOT NULL DEFAULT 'General enquiry',
    agent_id      INTEGER DEFAULT NULL,
    duration_sec  INTEGER NOT NULL DEFAULT 0,
    outcome       TEXT NOT NULL DEFAULT 'Answered',
    status        TEXT NOT NULL DEFAULT 'ended',
    transcript    TEXT DEFAULT NULL,
    recording_url TEXT DEFAULT NULL,
    record_url    TEXT DEFAULT NULL,
    summary       TEXT DEFAULT NULL,
    success       INTEGER DEFAULT NULL,
    tenant_id     TEXT NOT NULL DEFAULT 'default',
    started_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calls_started    ON calls(started_at);
CREATE INDEX IF NOT EXISTS idx_calls_phone      ON calls(phone);
CREATE INDEX IF NOT EXISTS idx_calls_caller_key ON calls(caller_key);

CREATE TABLE IF NOT EXISTS cloned_audios (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    clone_id   TEXT NOT NULL,
    text       TEXT NOT NULL,
    filename   TEXT NOT NULL,
    filepath   TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_stats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    provider   TEXT NOT NULL,
    language   TEXT NOT NULL DEFAULT '',
    ok         INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL,
    error      TEXT NOT NULL DEFAULT '',
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_provider_stats_kind ON provider_stats(kind, provider, ts);

-- -----------------------------------------------------------------------------
-- Domain 5: Outbound Campaigns
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS campaigns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    agent_id   INTEGER REFERENCES agents(id),
    status     TEXT NOT NULL DEFAULT 'draft',
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaign_targets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
    name        TEXT DEFAULT NULL,
    phone       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    call_id     TEXT DEFAULT NULL,
    error       TEXT DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_targets_campaign        ON campaign_targets(campaign_id, status);
CREATE INDEX IF NOT EXISTS idx_campaign_targets_lookup ON campaign_targets(campaign_id, status);

-- -----------------------------------------------------------------------------
-- Domain 6: Business Operations (Bookings, Stock Inventory & Billing)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bookings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    phone      TEXT DEFAULT NULL,
    name       TEXT DEFAULT NULL,
    item       TEXT NOT NULL,
    when_text  TEXT DEFAULT NULL,
    notes      TEXT DEFAULT NULL,
    channel    TEXT NOT NULL DEFAULT 'call',
    status     TEXT NOT NULL DEFAULT 'new',
    escalated  INTEGER NOT NULL DEFAULT 0,
    tenant_id  TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bookings_created ON bookings(created_at);

CREATE TABLE IF NOT EXISTS stock (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    INTEGER DEFAULT NULL,
    name        TEXT NOT NULL,
    category    TEXT DEFAULT NULL,
    quantity    REAL NOT NULL DEFAULT 0,
    unit        TEXT NOT NULL DEFAULT 'pcs',
    rate        REAL NOT NULL DEFAULT 0,
    gst_percent REAL NOT NULL DEFAULT 0,
    min_stock   REAL NOT NULL DEFAULT 0,
    tenant_id   TEXT NOT NULL DEFAULT 'default',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stock_name ON stock(name);

CREATE TABLE IF NOT EXISTS stock_entries (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id   INTEGER NOT NULL REFERENCES stock(id),
    entry_type TEXT NOT NULL CHECK (entry_type IN ('in', 'out', 'adjust')),
    quantity   REAL NOT NULL,
    notes      TEXT DEFAULT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stock_entries_stock ON stock_entries(stock_id);

CREATE TABLE IF NOT EXISTS bills (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_number    TEXT NOT NULL UNIQUE,
    customer_name  TEXT DEFAULT NULL,
    customer_phone TEXT DEFAULT NULL,
    agent_id       INTEGER DEFAULT NULL,
    channel        TEXT NOT NULL DEFAULT 'call',
    subtotal       REAL NOT NULL DEFAULT 0,
    gst_total      REAL NOT NULL DEFAULT 0,
    total          REAL NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'draft',
    notes          TEXT DEFAULT NULL,
    tenant_id      TEXT NOT NULL DEFAULT 'default',
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bills_created        ON bills(created_at);
CREATE INDEX IF NOT EXISTS idx_bills_customer_phone ON bills(customer_phone);

CREATE TABLE IF NOT EXISTS bill_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id     INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    stock_id    INTEGER DEFAULT NULL,
    item_name   TEXT NOT NULL,
    quantity    REAL NOT NULL DEFAULT 1,
    rate        REAL NOT NULL,
    gst_percent REAL NOT NULL DEFAULT 0,
    amount      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bill_items_bill ON bill_items(bill_id);

-- -----------------------------------------------------------------------------
-- Domain 7: Evals, Web Push Subscriptions & Scheduled Worker Queue
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS eval_cases (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    agent_id   INTEGER REFERENCES agents(id),
    mode       TEXT NOT NULL DEFAULT 'script' CHECK (mode IN ('script', 'simulate')),
    turns      TEXT DEFAULT NULL,
    persona    TEXT DEFAULT NULL,
    max_turns  INTEGER NOT NULL DEFAULT 4,
    rubric     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    INTEGER NOT NULL REFERENCES eval_cases(id),
    passed     INTEGER NOT NULL,
    reason     TEXT DEFAULT NULL,
    transcript TEXT DEFAULT NULL,
    tools      TEXT DEFAULT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eval_runs_case ON eval_runs(case_id, id);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint          TEXT PRIMARY KEY,
    subscription_json TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type    TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT '{}',
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','done','failed','skipped_not_allowed')),
    run_at      TEXT NOT NULL,
    claimed_at  TEXT DEFAULT NULL,
    finished_at TEXT DEFAULT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT DEFAULT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_pending ON scheduled_jobs(status, run_at);

-- -----------------------------------------------------------------------------
-- Domain 8: Event Automation Engine & Dead-Letter Queue (backend/automation.py)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS events (
    id              TEXT PRIMARY KEY,
    event_type      TEXT NOT NULL,
    payload         TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_rules (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    trigger_event TEXT NOT NULL,
    conditions    TEXT NOT NULL,
    actions       TEXT NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_dlq (
    id            TEXT PRIMARY KEY,
    event_id      TEXT NOT NULL,
    rule_id       TEXT NOT NULL,
    error_message TEXT NOT NULL,
    retry_count   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);


-- =============================================================================
-- PART B: VOICE-CORE MICROSERVICE DATABASE (18 Tables — SQLAlchemy / Alembic)
-- Note: Target engine supports PostgreSQL / SQLite via SQLAlchemy DDL.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Domain 9: Tenants, API Keys, Voice Clones, Consents & Provider Calls
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenants (
    id         VARCHAR(64) PRIMARY KEY,
    name       VARCHAR(128) NOT NULL,
    created_at DATETIME
);

CREATE TABLE IF NOT EXISTS tenant_api_keys (
    id         VARCHAR(64) PRIMARY KEY,
    tenant_id  VARCHAR(64) NOT NULL,
    key_hash   VARCHAR(64) NOT NULL UNIQUE,
    name       VARCHAR(128) NOT NULL DEFAULT 'Default Key',
    is_active  BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME,
    revoked_at DATETIME DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS ix_tenant_api_keys_tenant ON tenant_api_keys(tenant_id);

CREATE TABLE IF NOT EXISTS voices (
    id             VARCHAR(64) PRIMARY KEY,
    tenant_id      VARCHAR(64) NOT NULL DEFAULT 'default',
    owner_id       VARCHAR(64) NOT NULL,
    name           VARCHAR(255) NOT NULL,
    voice_type     VARCHAR(32) NOT NULL DEFAULT 'cloned',
    status         VARCHAR(32) NOT NULL DEFAULT 'ready',
    provider       VARCHAR(32) NOT NULL DEFAULT 'chatterbox',
    sample_rate    INTEGER DEFAULT 24000,
    embedding_path TEXT DEFAULT NULL,
    consent_id     VARCHAR(64) DEFAULT NULL,
    created_at     DATETIME
);

CREATE TABLE IF NOT EXISTS voice_consents (
    id                VARCHAR(64) PRIMARY KEY,
    voice_id          VARCHAR(64) NOT NULL UNIQUE,
    tenant_id         VARCHAR(64) NOT NULL DEFAULT 'default',
    owner_id          VARCHAR(64) NOT NULL,
    phrase_text       TEXT NOT NULL,
    phrase_audio_path TEXT NOT NULL,
    audio_hash        VARCHAR(64) NOT NULL,
    wer_score         FLOAT DEFAULT 0.0,
    accepted_at       DATETIME,
    revoked_at        DATETIME DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS deletion_records (
    id                VARCHAR(64) PRIMARY KEY,
    voice_id          VARCHAR(64) NOT NULL,
    owner_id          VARCHAR(64) NOT NULL,
    tenant_id         VARCHAR(64) NOT NULL,
    deleted_at        DATETIME,
    artifacts_removed TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_calls (
    id            VARCHAR(64) PRIMARY KEY,
    tenant_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    call_type     VARCHAR(32) NOT NULL,
    provider_name VARCHAR(64) NOT NULL,
    latency_ms    INTEGER NOT NULL,
    input_units   INTEGER DEFAULT 0,
    cost_inr      FLOAT DEFAULT 0.0,
    success       BOOLEAN NOT NULL DEFAULT 1,
    is_mock       BOOLEAN NOT NULL DEFAULT 0,
    error_code    VARCHAR(64) DEFAULT NULL,
    created_at    DATETIME
);

CREATE TABLE IF NOT EXISTS stock_voice_mappings (
    id                VARCHAR(64) PRIMARY KEY,
    voice_id          VARCHAR(64) NOT NULL,
    provider_name     VARCHAR(64) NOT NULL,
    provider_voice_id VARCHAR(64) NOT NULL,
    is_active         BOOLEAN NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_stock_voice_mappings_voice ON stock_voice_mappings(voice_id);

CREATE TABLE IF NOT EXISTS audio_assets (
    id         VARCHAR(64) PRIMARY KEY,
    tenant_id  VARCHAR(64) NOT NULL DEFAULT 'default',
    voice_id   VARCHAR(64) DEFAULT NULL,
    path       TEXT NOT NULL,
    kind       VARCHAR(32) NOT NULL,
    created_at DATETIME
);
CREATE INDEX IF NOT EXISTS ix_audio_assets_voice ON audio_assets(voice_id);

-- -----------------------------------------------------------------------------
-- Domain 10: Tenant-Scoped Inbound Calling, Governance, Sessions & Orders
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS phone_numbers (
    id                   VARCHAR(64) PRIMARY KEY,
    tenant_id            VARCHAR(64) NOT NULL REFERENCES tenants(id),
    e164                 VARCHAR(16) NOT NULL UNIQUE,
    provider             VARCHAR(32) NOT NULL,
    provider_ref         VARCHAR(128) DEFAULT NULL,
    status               VARCHAR(16) NOT NULL,
    agent_id             VARCHAR(64) NOT NULL,
    handoff_number       VARCHAR(16) DEFAULT NULL,
    business_hours       TEXT NOT NULL,
    challenge_hash       VARCHAR(64) DEFAULT NULL,
    challenge_expires_at DATETIME DEFAULT NULL,
    claim_expires_at     DATETIME DEFAULT NULL,
    created_at           DATETIME NOT NULL,
    activated_at         DATETIME DEFAULT NULL,
    last_verified_at     DATETIME DEFAULT NULL,
    last_heard_at        DATETIME DEFAULT NULL,
    error_code           VARCHAR(64) DEFAULT NULL,
    UNIQUE (tenant_id, id),
    CONSTRAINT ck_phone_status CHECK (status IN ('pending','verifying','active','disabled','failed'))
);

CREATE TABLE IF NOT EXISTS telephony_credentials (
    id           VARCHAR(64) PRIMARY KEY,
    tenant_id    VARCHAR(64) NOT NULL REFERENCES tenants(id),
    provider_ref VARCHAR(128) NOT NULL UNIQUE,
    ciphertext   BLOB NOT NULL,
    created_at   DATETIME NOT NULL,
    active       BOOLEAN NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_telephony_credentials_tenant ON telephony_credentials(tenant_id);

CREATE TABLE IF NOT EXISTS calling_policy (
    tenant_id         VARCHAR(64) PRIMARY KEY REFERENCES tenants(id),
    recording_enabled BOOLEAN NOT NULL DEFAULT 0,
    retention_days    INTEGER NOT NULL DEFAULT 7,
    max_concurrent    INTEGER NOT NULL DEFAULT 2,
    max_duration_s    INTEGER NOT NULL DEFAULT 300,
    daily_minute_cap  INTEGER NOT NULL DEFAULT 60,
    disclosure_text   TEXT DEFAULT NULL,
    CONSTRAINT ck_calling_policy_limits CHECK (
        retention_days BETWEEN 0 AND 365
        AND max_concurrent > 0
        AND max_duration_s > 0
        AND daily_minute_cap > 0
    )
);

CREATE TABLE IF NOT EXISTS call_sessions (
    id                VARCHAR(64) PRIMARY KEY,
    tenant_id         VARCHAR(64) NOT NULL REFERENCES tenants(id),
    number_id         VARCHAR(64) NOT NULL,
    provider_call_id  VARCHAR(128) NOT NULL,
    caller_masked     VARCHAR(24) DEFAULT NULL,
    caller_hash       VARCHAR(64) DEFAULT NULL,
    started_at        DATETIME NOT NULL,
    ended_at          DATETIME DEFAULT NULL,
    deadline_at       DATETIME NOT NULL,
    duration_s        INTEGER DEFAULT NULL,
    outcome           VARCHAR(16) DEFAULT NULL,
    disclosure_played BOOLEAN NOT NULL DEFAULT 0,
    recording_consent BOOLEAN NOT NULL DEFAULT 0,
    est_cost          NUMERIC(16,4) DEFAULT NULL,
    error_code        VARCHAR(64) DEFAULT NULL,
    FOREIGN KEY (tenant_id, number_id) REFERENCES phone_numbers(tenant_id, id),
    UNIQUE (tenant_id, provider_call_id),
    UNIQUE (tenant_id, id),
    CONSTRAINT ck_call_outcome CHECK (outcome IN ('answered','handoff','failed','abandoned'))
);
CREATE INDEX IF NOT EXISTS ix_call_sessions_tenant_started ON call_sessions(tenant_id, started_at);

CREATE TABLE IF NOT EXISTS call_events (
    id         VARCHAR(64) PRIMARY KEY,
    tenant_id  VARCHAR(64) NOT NULL REFERENCES tenants(id),
    call_id    VARCHAR(64) NOT NULL,
    kind       VARCHAR(48) NOT NULL,
    payload    TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    FOREIGN KEY (tenant_id, call_id) REFERENCES call_sessions(tenant_id, id),
    UNIQUE (tenant_id, call_id, id)
);
CREATE INDEX IF NOT EXISTS ix_call_events_timeline ON call_events(tenant_id, call_id, created_at);

CREATE TABLE IF NOT EXISTS usage_meter (
    tenant_id       VARCHAR(64) NOT NULL REFERENCES tenants(id),
    usage_day       DATE NOT NULL,
    seconds         INTEGER NOT NULL DEFAULT 0,
    completed_calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, usage_day),
    CONSTRAINT ck_usage_nonnegative CHECK (seconds >= 0 AND completed_calls >= 0)
);

CREATE TABLE IF NOT EXISTS disclosure_log (
    id           VARCHAR(64) PRIMARY KEY,
    tenant_id    VARCHAR(64) NOT NULL REFERENCES tenants(id),
    call_id      VARCHAR(64) NOT NULL,
    text_version VARCHAR(64) NOT NULL,
    played_at    DATETIME NOT NULL,
    consent      BOOLEAN NOT NULL,
    FOREIGN KEY (tenant_id, call_id) REFERENCES call_sessions(tenant_id, id),
    UNIQUE (tenant_id, call_id)
);

CREATE TABLE IF NOT EXISTS orders_draft (
    id              VARCHAR(64) PRIMARY KEY,
    tenant_id       VARCHAR(64) NOT NULL REFERENCES tenants(id),
    call_id         VARCHAR(64) NOT NULL,
    items           TEXT NOT NULL,
    party           VARCHAR(128) DEFAULT NULL,
    delivery        VARCHAR(256) DEFAULT NULL,
    estimated_value NUMERIC(16,4) DEFAULT NULL,
    status          VARCHAR(16) NOT NULL,
    readback_at     DATETIME NOT NULL,
    created_at      DATETIME NOT NULL,
    decided_at      DATETIME DEFAULT NULL,
    approved_by     VARCHAR(128) DEFAULT NULL,
    FOREIGN KEY (tenant_id, call_id) REFERENCES call_sessions(tenant_id, id),
    UNIQUE (tenant_id, call_id),
    UNIQUE (tenant_id, id),
    CONSTRAINT ck_orders_draft_status CHECK (status IN ('pending','approved','rejected'))
);

CREATE TABLE IF NOT EXISTS calling_artifacts (
    id         VARCHAR(64) PRIMARY KEY,
    tenant_id  VARCHAR(64) NOT NULL REFERENCES tenants(id),
    call_id    VARCHAR(64) NOT NULL,
    kind       VARCHAR(32) NOT NULL,
    object_key VARCHAR(512) DEFAULT NULL,
    transcript TEXT DEFAULT NULL,
    expires_at DATETIME DEFAULT NULL,
    FOREIGN KEY (tenant_id, call_id) REFERENCES call_sessions(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS ix_calling_artifacts_expiry ON calling_artifacts(tenant_id, expires_at);

CREATE TABLE IF NOT EXISTS calling_receipts (
    tenant_id  VARCHAR(64) NOT NULL REFERENCES tenants(id),
    event_id   VARCHAR(128) NOT NULL,
    body_hash  VARCHAR(64) NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (tenant_id, event_id)
);

