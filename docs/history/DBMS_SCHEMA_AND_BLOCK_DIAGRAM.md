# VoiceGuru AI — Complete System Block Chart & DBMS Relational Schema

> **Verified Against Codebase:** [`backend/db.py`](../../backend/app/core/db.py) (Schema **v7**), [`backend/automation.py`](../../backend/app/chat/automation.py), [`voice-core/app/storage/models.py`](../../voice-core/app/storage/models.py), [`voice-core/app/storage/calling.py`](../../voice-core/app/storage/calling.py), [`wa-bridge/`](../../wa-bridge/index.js), and [`src/`](../../old-web-app/src/App.jsx).  
> **Executable SQL DDL:** [`docs/DBMS_SCHEMA.sql`](DBMS_SCHEMA.sql) (all **50** relational tables validated in SQLite with `PRAGMA foreign_keys = ON`).

---

## 1. Complete System Block Charts

### 1.1 High-Level Multi-Service Architecture Block Chart

```mermaid
flowchart TB
    subgraph Clients["1. Client & Channel Interfaces"]
        UI["React + Vite Dashboard (src/pages/*: 17 Pages + Web Push)"]
        WebCaller["Browser WebCall Client (Audio PCM / WebSocket)"]
        WAUser["WhatsApp Customers & Owner Phone"]
        PhoneCaller["PSTN / SIP Phone Callers"]
    end

    subgraph Gateways["2. Channel Gateways & Bridges"]
        WABridge["wa-bridge (Node.js + whatsapp-web.js on :8100)"]
        MetaAPI["Meta WhatsApp Cloud API Webhook"]
        VapiAPI["Vapi Telephony Webhook"]
        Asterisk["Asterisk ARI / AudioSocket (:8088)"]
    end

    subgraph Backend["3. Main FastAPI Backend (backend/main.py on :8000)"]
        Auth["auth.py + assistant_auth.py (Argon2id + CSRF + Sessions + Secrets Fernet)"]
        RouterAPI["REST + SSE + WebSocket API Router (main.py)"]
        WAEngine["whatsapp.py + whatsapp_web.py + opt_out.py"]
        CallEngine["webcall.py + webcall_gate.py + vapi.py + asterisk_ari.py"]
        AIBrain["brain.py + identity_guard.py + vision.py"]
        ContextMem["rag.py + kb.py + site_fetch.py + adaptive.py + tone_adapter.py"]
        BizTools["tools.py (Bookings, Bills, Stock, WhatsApp, Escalation)"]
        VoiceAudio["voice.py + cloning.py + omnivoice_preview.py + studio.py + recording.py"]
        RouterProv["provider_router.py + provider_registry.py"]
        AsyncOps["automation.py + worker.py + push.py + evals.py + events.py"]
    end

    subgraph VoiceCore["4. Voice-Core Microservice (voice-core/app/main.py)"]
        VCApi["REST API: /tts /stt /voices /omnivoice /tenants"]
        VCWorkers["ARQ + Redis Workers + Retention Cleanup"]
        VCCalling["Inbound Calling State & Consent Policies"]
    end

    subgraph Providers["5. External & Local AI / Cloud Providers"]
        LLM["Groq LLM / NVIDIA NIM / Local LLM"]
        STT["Groq Whisper / Sarvam STT / Local Faster-Whisper"]
        TTS["Sarvam Bulbul v3 / Cartesia / Edge-TTS / OpenVoice v2 / OmniVoice CPU & Kaggle GPU"]
        WebPush["Web Push VAPID Endpoints"]
    end

    subgraph Storage["6. Persistence Layer (DBMS + Blob Disk)"]
        MainDB[("Main SQLite WAL DB: backend/voiceflow.db (32 Tables)")]
        VCDB[("Voice-Core DB: SQLAlchemy / Postgres or SQLite (18 Tables)")]
        DiskBlobs["Disk Blobs: omnivoice_storage/, clones/, recordings/, .wwebjs_auth/"]
    end

    UI -->|"REST + SSE + Session Cookies"| Auth
    Auth --> RouterAPI
    WebCaller <-->|"Signed Ticket WS"| CallEngine
    WAUser <-->|"WhatsApp Messages & Voice Notes"| WABridge
    WAUser <-->|"Cloud Messages"| MetaAPI
    PhoneCaller <--> VapiAPI
    PhoneCaller <--> Asterisk

    WABridge <-->|"X-Bridge-Token REST"| WAEngine
    MetaAPI -->|"HMAC-SHA256 Webhook"| WAEngine
    VapiAPI -->|"Secret Webhook"| CallEngine
    Asterisk <--> CallEngine

    RouterAPI --> WAEngine
    RouterAPI --> CallEngine
    RouterAPI --> ContextMem
    RouterAPI --> VoiceAudio
    RouterAPI --> AsyncOps

    WAEngine --> AIBrain
    CallEngine --> AIBrain
    AIBrain --> ContextMem
    AIBrain --> BizTools
    AIBrain --> RouterProv
    VoiceAudio --> RouterProv
    VoiceAudio -->|"HTTP + API Key"| VCApi
    VCApi --> VCWorkers
    VCApi --> VCCalling

    RouterProv --> LLM
    RouterProv --> STT
    RouterProv --> TTS
    AsyncOps --> WebPush

    RouterAPI --> MainDB
    WAEngine --> MainDB
    CallEngine --> MainDB
    ContextMem --> MainDB
    BizTools --> MainDB
    VoiceAudio --> MainDB
    AsyncOps --> MainDB
    Auth --> MainDB

    VCApi --> VCDB
    VCCalling --> VCDB
    VoiceAudio --> DiskBlobs
    WABridge --> DiskBlobs
    VCApi --> DiskBlobs
```

### 1.2 Backend Execution & Data-Flow Block Chart

```mermaid
flowchart TB
    subgraph S1["Stage 1: Inbound Ingress, Gates & Multimodal Preprocessing"]
        direction LR
        InMsg["Inbound Input (Text / Voice / Call Audio)"] --> Gate{"Allowlist, Opt-Out & Budget Gates"}
        Gate -->|"Denied"| StorePurge["Store skipped_not_allowed + Audit Log"]
        Gate -->|"Allowed"| MediaDec{"Voice or Image?"}
        MediaDec -->|"Voice"| STTFlow["brain.transcribe -> Sarvam / Groq / Whisper"]
        MediaDec -->|"Image"| VisionFlow["vision.describe_image"]
        MediaDec -->|"Text"| GroundingReady["Normalized User Text"]
        STTFlow --> GroundingReady
        VisionFlow --> GroundingReady
    end

    subgraph S2["Stage 2: Context Grounding, Tool Loop, Delivery & Post-Turn Hooks"]
        direction LR
        Grounding["Context Assembly: History (12) + RAG (KB & Site) + Adaptive Q&A + Approved Tone"] --> LLMCall["brain.reply (4-Round Tool Loop)"]
        LLMCall <-->|"Tool Calls"| ToolDB["tools.py: bookings, stock, bills, whatsapp, escalation"]
        LLMCall --> OutputClean["fix_gender + sanitize_output"]
        OutputClean --> OutMode{"Voice Needed?"}
        OutMode -->|"Yes"| TTSFlow["voice.synthesize (OmniVoice / OpenVoice / Sarvam / Cartesia / Edge)"]
        OutMode -->|"No"| Deliver["Send Text & Record messages (origin='ai')"]
        TTSFlow --> Deliver
        Deliver --> PostHooks["automation.emit_event + adaptive.extract_learnings + push.notify + SSE"]
    end

    subgraph S3["Stage 3: Human Tone Sync Loop"]
        direction LR
        HistorySync["Manual Dashboard Send / Bridge History Sync"] -->|"origin='human_dashboard' or 'human_phone'"| ToneWorker["tone_adapter.maybe_refresh_for_phones (Redacted -> LLM -> pending)"]
    end

    GroundingReady --> Grounding
    ToneWorker -.->|"Once approved in Dashboard"| Grounding
```

---

## 2. Entity-Relationship (ER) Diagrams

### 2.1A Main Application Database ER Diagram — Core Business, Messaging, Voice & Knowledge (19 Tables)

```mermaid
erDiagram
    agents ||--o{ campaigns : "runs"
    agents ||--o{ learned_answers : "learns"
    agents ||--o{ eval_cases : "tested_by"
    agents ||--o{ kb_docs : "logical_agent_id"
    agents ||--o{ calls : "logical_agent_id"
    agents ||--o{ conversations : "logical_agent_id"
    agents ||--o{ stock : "logical_agent_id"
    agents ||--o{ bills : "logical_agent_id"

    conversations ||--o{ messages : "has_turns"
    contacts ||--o| conversations : "logical_phone_match"
    contacts ||--o| opt_outs : "logical_phone_match"
    contacts ||--o| contact_styles : "logical_tenant_phone"
    contacts ||--o{ bookings : "logical_phone_match"

    campaigns ||--o{ campaign_targets : "targets"
    kb_docs ||--o{ kb_chunks : "chunks_cascade"
    eval_cases ||--o{ eval_runs : "executions"
    stock ||--o{ stock_entries : "movements"
    stock ||--o{ bill_items : "logical_stock_id"
    bills ||--o{ bill_items : "line_items_cascade"

    agents {
        INTEGER id PK
        TEXT name
        TEXT prompt
        TEXT greeting
        TEXT language
        TEXT voice_id
        TEXT facts
        INTEGER is_default
        TEXT tenant_id
        TEXT created_at
    }

    conversations {
        INTEGER id PK
        TEXT name
        TEXT phone UK
        TEXT language
        INTEGER auto_reply
        INTEGER agent_id
        TEXT goal
        TEXT tenant_id
        TEXT updated_at
    }

    messages {
        INTEGER id PK
        INTEGER conversation_id FK
        TEXT sender
        TEXT kind
        TEXT body
        INTEGER seconds
        INTEGER read
        INTEGER failed
        INTEGER needs_reply
        TEXT wa_id UK
        TEXT reply_status
        INTEGER imported
        TEXT origin
        TEXT created_at
    }

    contact_styles {
        TEXT tenant_id PK
        TEXT phone PK
        INTEGER enabled
        TEXT status
        TEXT relationship
        TEXT formality
        TEXT address_form
        TEXT language_mix
        TEXT length_style
        TEXT emoji_habit
        TEXT slang_phrases
        TEXT style_summary
        TEXT example_phrases
        TEXT manual_override
        INTEGER locked
        INTEGER source_msg_count
        INTEGER last_msg_id
        TEXT updated_at
    }

    contacts {
        INTEGER id PK
        TEXT name
        TEXT phone UK
        TEXT email
        TEXT status
        TEXT notes
        TEXT tenant_id
        TEXT created_at
        TEXT last_seen_at
    }

    opt_outs {
        TEXT phone PK
        TEXT reason
        TEXT created_at
    }

    calls {
        TEXT id PK
        TEXT vapi_call_id UK
        TEXT caller_key
        TEXT name
        TEXT phone
        TEXT language
        TEXT intent
        INTEGER agent_id
        INTEGER duration_sec
        TEXT outcome
        TEXT status
        TEXT transcript
        TEXT recording_url
        TEXT record_url
        TEXT summary
        INTEGER success
        TEXT tenant_id
        TEXT started_at
    }

    campaigns {
        INTEGER id PK
        TEXT name
        INTEGER agent_id FK
        TEXT status
        TEXT tenant_id
        TEXT created_at
    }

    campaign_targets {
        INTEGER id PK
        INTEGER campaign_id FK
        TEXT name
        TEXT phone
        TEXT status
        TEXT call_id
        TEXT error
    }

    kb_docs {
        INTEGER id PK
        INTEGER agent_id
        TEXT filename
        INTEGER chunks
        TEXT tenant_id
        TEXT created_at
    }

    kb_chunks {
        INTEGER id PK
        INTEGER doc_id FK
        INTEGER agent_id
        TEXT text
        BLOB embedding
    }

    learned_answers {
        INTEGER id PK
        INTEGER agent_id FK
        TEXT question
        TEXT answer
        TEXT source
        REAL confidence
        TEXT status
        INTEGER use_count
        TEXT created_at
        TEXT approved_at
    }

    bookings {
        INTEGER id PK
        TEXT phone
        TEXT name
        TEXT item
        TEXT when_text
        TEXT notes
        TEXT channel
        TEXT status
        INTEGER escalated
        TEXT tenant_id
        TEXT created_at
    }

    stock {
        INTEGER id PK
        INTEGER agent_id
        TEXT name
        TEXT category
        REAL quantity
        TEXT unit
        REAL rate
        REAL gst_percent
        REAL min_stock
        TEXT tenant_id
        TEXT created_at
        TEXT updated_at
    }

    stock_entries {
        INTEGER id PK
        INTEGER stock_id FK
        TEXT entry_type
        REAL quantity
        TEXT notes
        TEXT created_at
    }

    bills {
        INTEGER id PK
        TEXT bill_number UK
        TEXT customer_name
        TEXT customer_phone
        INTEGER agent_id
        TEXT channel
        REAL subtotal
        REAL gst_total
        REAL total
        TEXT status
        TEXT notes
        TEXT tenant_id
        TEXT created_at
    }

    bill_items {
        INTEGER id PK
        INTEGER bill_id FK
        INTEGER stock_id
        TEXT item_name
        REAL quantity
        REAL rate
        REAL gst_percent
        REAL amount
    }

    eval_cases {
        INTEGER id PK
        TEXT name
        INTEGER agent_id FK
        TEXT mode
        TEXT turns
        TEXT persona
        INTEGER max_turns
        TEXT rubric
        TEXT created_at
    }

    eval_runs {
        INTEGER id PK
        INTEGER case_id FK
        INTEGER passed
        TEXT reason
        TEXT transcript
        TEXT tools
        TEXT created_at
    }
```

### 2.1B Main Application Database ER Diagram — Auth, Config, Worker Queue, Voice Clones & Automation (13 Tables)

```mermaid
erDiagram
    owner_credentials ||--o{ auth_sessions : "logical_tenant_id"
    events ||--o{ automation_dlq : "logical_event_id"
    automation_rules ||--o{ automation_dlq : "logical_rule_id"

    cloned_audios {
        INTEGER id PK
        TEXT clone_id
        TEXT text
        TEXT filename
        TEXT filepath
        INTEGER size_bytes
        TEXT tenant_id
        TEXT created_at
    }

    owner_credentials {
        TEXT tenant_id PK
        TEXT password_hash
        TEXT created_at
    }

    auth_sessions {
        TEXT jti PK
        TEXT tenant_id
        TEXT csrf_token
        INTEGER expires_at
        INTEGER revoked_at
    }

    secrets {
        TEXT name PK
        BLOB value_enc
        TEXT updated_at
    }

    settings {
        TEXT key PK
        TEXT value
    }

    schema_version {
        INTEGER version PK
        TEXT applied_at
        TEXT description
    }

    push_subscriptions {
        TEXT endpoint PK
        TEXT subscription_json
        TEXT created_at
    }

    scheduled_jobs {
        INTEGER id PK
        TEXT job_type
        TEXT payload
        TEXT status
        TEXT run_at
        TEXT claimed_at
        TEXT finished_at
        INTEGER attempts
        TEXT error
        TEXT created_at
    }

    auto_reply_decisions {
        INTEGER id PK
        TEXT phone
        TEXT masked_phone
        TEXT path
        TEXT decision
        TEXT reason
        TEXT created_at
    }

    provider_stats {
        INTEGER id PK
        TEXT kind
        TEXT provider
        TEXT language
        INTEGER ok
        INTEGER latency_ms
        TEXT error
        TEXT ts
    }

    events {
        TEXT id PK
        TEXT event_type
        TEXT payload
        TEXT idempotency_key UK
        TEXT created_at
    }

    automation_rules {
        TEXT id PK
        TEXT name
        TEXT trigger_event
        TEXT conditions
        TEXT actions
        INTEGER is_active
        TEXT created_at
    }

    automation_dlq {
        TEXT id PK
        TEXT event_id
        TEXT rule_id
        TEXT error_message
        INTEGER retry_count
        TEXT created_at
    }
```

### 2.2 Voice-Core Microservice ER Diagram (`voice-core` — 18 Tables)

```mermaid
erDiagram
    tenants ||--o{ tenant_api_keys : "logical_tenant_id"
    tenants ||--o{ voices : "logical_tenant_id"
    tenants ||--o{ phone_numbers : "owns"
    tenants ||--o{ telephony_credentials : "owns"
    tenants ||--|| calling_policy : "policy"
    tenants ||--o{ call_sessions : "owns"
    tenants ||--o{ usage_meter : "daily_meter"
    tenants ||--o{ calling_receipts : "idempotency"

    voices ||--|| voice_consents : "logical_voice_id"
    voices ||--o{ stock_voice_mappings : "logical_voice_id"
    voices ||--o{ audio_assets : "logical_voice_id"
    voices ||--o{ deletion_records : "logical_voice_id"

    phone_numbers ||--o{ call_sessions : "composite_fk_tenant_number"
    call_sessions ||--o{ call_events : "composite_fk_tenant_call"
    call_sessions ||--|| disclosure_log : "composite_fk_tenant_call"
    call_sessions ||--o| orders_draft : "composite_fk_tenant_call"
    call_sessions ||--o{ calling_artifacts : "composite_fk_tenant_call"

    tenants {
        VARCHAR id PK
        VARCHAR name
        DATETIME created_at
    }

    tenant_api_keys {
        VARCHAR id PK
        VARCHAR tenant_id
        VARCHAR key_hash UK
        VARCHAR name
        BOOLEAN is_active
        DATETIME created_at
        DATETIME revoked_at
    }

    voices {
        VARCHAR id PK
        VARCHAR tenant_id
        VARCHAR owner_id
        VARCHAR name
        VARCHAR voice_type
        VARCHAR status
        VARCHAR provider
        INTEGER sample_rate
        TEXT embedding_path
        VARCHAR consent_id
        DATETIME created_at
    }

    voice_consents {
        VARCHAR id PK
        VARCHAR voice_id UK
        VARCHAR tenant_id
        VARCHAR owner_id
        TEXT phrase_text
        TEXT phrase_audio_path
        VARCHAR audio_hash
        FLOAT wer_score
        DATETIME accepted_at
        DATETIME revoked_at
    }

    deletion_records {
        VARCHAR id PK
        VARCHAR voice_id
        VARCHAR owner_id
        VARCHAR tenant_id
        DATETIME deleted_at
        TEXT artifacts_removed
    }

    provider_calls {
        VARCHAR id PK
        VARCHAR tenant_id
        VARCHAR call_type
        VARCHAR provider_name
        INTEGER latency_ms
        INTEGER input_units
        FLOAT cost_inr
        BOOLEAN success
        BOOLEAN is_mock
        VARCHAR error_code
        DATETIME created_at
    }

    stock_voice_mappings {
        VARCHAR id PK
        VARCHAR voice_id
        VARCHAR provider_name
        VARCHAR provider_voice_id
        BOOLEAN is_active
    }

    audio_assets {
        VARCHAR id PK
        VARCHAR tenant_id
        VARCHAR voice_id
        TEXT path
        VARCHAR kind
        DATETIME created_at
    }

    phone_numbers {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR e164 UK
        VARCHAR provider
        VARCHAR provider_ref
        VARCHAR status
        VARCHAR agent_id
        VARCHAR handoff_number
        JSON business_hours
        VARCHAR challenge_hash
        DATETIME challenge_expires_at
        DATETIME claim_expires_at
        DATETIME created_at
        DATETIME activated_at
        DATETIME last_verified_at
        DATETIME last_heard_at
        VARCHAR error_code
    }

    telephony_credentials {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR provider_ref UK
        BLOB ciphertext
        DATETIME created_at
        BOOLEAN active
    }

    calling_policy {
        VARCHAR tenant_id PK
        BOOLEAN recording_enabled
        INTEGER retention_days
        INTEGER max_concurrent
        INTEGER max_duration_s
        INTEGER daily_minute_cap
        TEXT disclosure_text
    }

    call_sessions {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR number_id FK
        VARCHAR provider_call_id
        VARCHAR caller_masked
        VARCHAR caller_hash
        DATETIME started_at
        DATETIME ended_at
        DATETIME deadline_at
        INTEGER duration_s
        VARCHAR outcome
        BOOLEAN disclosure_played
        BOOLEAN recording_consent
        NUMERIC est_cost
        VARCHAR error_code
    }

    call_events {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR call_id FK
        VARCHAR kind
        JSON payload
        DATETIME created_at
    }

    usage_meter {
        VARCHAR tenant_id PK
        DATE usage_day PK
        INTEGER seconds
        INTEGER completed_calls
    }

    disclosure_log {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR call_id FK
        VARCHAR text_version
        DATETIME played_at
        BOOLEAN consent
    }

    orders_draft {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR call_id FK
        JSON items
        VARCHAR party
        VARCHAR delivery
        NUMERIC estimated_value
        VARCHAR status
        DATETIME readback_at
        DATETIME created_at
        DATETIME decided_at
        VARCHAR approved_by
    }

    calling_artifacts {
        VARCHAR id PK
        VARCHAR tenant_id FK
        VARCHAR call_id FK
        VARCHAR kind
        VARCHAR object_key
        TEXT transcript
        DATETIME expires_at
    }

    calling_receipts {
        VARCHAR tenant_id PK
        VARCHAR event_id PK
        VARCHAR body_hash
        DATETIME created_at
    }
```

---

## 3. Complete DBMS Relational Schema (All 50 Tables)

### Part A — Main Application Database (`backend/voiceflow.db`, Schema v7 — 32 Tables)

#### Domain 1: Schema Versioning, Auth, Secrets & Configuration (5 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `schema_version` | `version` | `version INTEGER PK`, `applied_at TEXT NN`, `description TEXT NN` | — |
| `owner_credentials` | `tenant_id` | `tenant_id TEXT PK`, `password_hash TEXT NN` (Argon2id), `created_at TEXT NN` | — |
| `auth_sessions` | `jti` | `jti TEXT PK`, `tenant_id TEXT NN`, `csrf_token TEXT NN`, `expires_at INTEGER NN`, `revoked_at INTEGER NULL` | `idx_auth_sessions_exp(expires_at)` |
| `secrets` | `name` | `name TEXT PK`, `value_enc BLOB NN` (Fernet), `updated_at TEXT NN` | — |
| `settings` | `key` | `key TEXT PK`, `value TEXT NN` (allowlist, routing, tone settings, cooldowns, latency) | — |

#### Domain 2: AI Agents, Knowledge Base & Adaptive Q&A Learning (4 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `agents` | `id` | `id INTEGER PK AUTOINCREMENT`, `name TEXT NN`, `prompt TEXT NN`, `greeting TEXT NN`, `language TEXT NN DEFAULT 'Hindi'`, `voice_id TEXT NULL`, `facts TEXT NULL`, `is_default INTEGER NN DEFAULT 0`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN` | — |
| `kb_docs` | `id` | `id INTEGER PK AUTOINCREMENT`, `agent_id INTEGER NULL`, `filename TEXT NN`, `chunks INTEGER NN DEFAULT 0`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN` | — |
| `kb_chunks` | `id` | `id INTEGER PK AUTOINCREMENT`, `doc_id INTEGER NN FK -> kb_docs(id) ON DELETE CASCADE`, `agent_id INTEGER NULL`, `text TEXT NN`, `embedding BLOB NULL` | `idx_kb_chunks_agent(agent_id)`, `idx_kb_chunks_agent_doc(agent_id, doc_id)` |
| `learned_answers` | `id` | `id INTEGER PK AUTOINCREMENT`, `agent_id INTEGER NULL FK -> agents(id)`, `question TEXT NN`, `answer TEXT NN`, `source TEXT NN DEFAULT 'conversation'`, `confidence REAL NN DEFAULT 0.5`, `status TEXT NN DEFAULT 'pending'`, `use_count INTEGER NN DEFAULT 0`, `created_at TEXT NN`, `approved_at TEXT NULL` | `idx_learned_agent(agent_id, status)`, `idx_learned_status(status)` |

#### Domain 3: Contacts, Opt-Outs, WhatsApp Threads & Per-Contact Tone (6 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `contacts` | `id` | `id INTEGER PK AUTOINCREMENT`, `name TEXT NULL`, `phone TEXT NN UNIQUE`, `email TEXT NULL`, `status TEXT NN DEFAULT 'New'`, `notes TEXT NULL`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN`, `last_seen_at TEXT NN` | `idx_contacts_seen(last_seen_at)`, `idx_contacts_last_seen(last_seen_at)`, `idx_contacts_phone_unique(phone)` |
| `opt_outs` | `phone` | `phone TEXT PK`, `reason TEXT NN DEFAULT 'user_requested'`, `created_at TEXT NN` | `idx_opt_outs_phone(phone)` |
| `conversations` | `id` | `id INTEGER PK AUTOINCREMENT`, `name TEXT NN`, `phone TEXT NN UNIQUE`, `language TEXT NN DEFAULT 'Hindi'`, `auto_reply INTEGER NN DEFAULT 1`, `agent_id INTEGER NULL`, `goal TEXT NULL`, `tenant_id TEXT NN DEFAULT 'default'`, `updated_at TEXT NN` | `idx_conversations_phone_unique(phone)` |
| `messages` | `id` | `id INTEGER PK AUTOINCREMENT`, `conversation_id INTEGER NN FK -> conversations(id)`, `sender TEXT NN CHECK(sender IN ('us','them','owner'))`, `kind TEXT NN CHECK(kind IN ('text','voice'))`, `body TEXT NN`, `seconds INTEGER NULL`, `read INTEGER NN DEFAULT 0`, `failed INTEGER NN DEFAULT 0`, `needs_reply INTEGER NN DEFAULT 0`, `wa_id TEXT UNIQUE NULL`, `reply_status TEXT NULL`, `imported INTEGER NN DEFAULT 0`, `origin TEXT NULL`, `created_at TEXT NN` | `idx_msgs_conv`, `idx_msgs_wa_id(wa_id)` UK, `idx_messages_conv_id`, `idx_messages_needs_reply(created_at) WHERE needs_reply=1`, `idx_messages_created` |
| `contact_styles` | `(tenant_id, phone)` | `tenant_id TEXT NN DEFAULT 'default'`, `phone TEXT NN`, `enabled INTEGER NN DEFAULT 1`, `status TEXT NN DEFAULT 'pending'`, `relationship TEXT NN DEFAULT 'unknown'`, `formality TEXT NN DEFAULT 'neutral'`, `address_form TEXT NN DEFAULT ''`, `language_mix TEXT NN DEFAULT ''`, `length_style TEXT NN DEFAULT 'short'`, `emoji_habit TEXT NN DEFAULT 'none'`, `slang_phrases TEXT NN DEFAULT '[]'`, `style_summary TEXT NN DEFAULT ''`, `example_phrases TEXT NN DEFAULT '[]'`, `manual_override TEXT NN DEFAULT ''`, `locked INTEGER NN DEFAULT 0`, `source_msg_count INTEGER NN DEFAULT 0`, `last_msg_id INTEGER NN DEFAULT 0`, `updated_at TEXT NN` | Composite PK `(tenant_id, phone)` |
| `auto_reply_decisions` | `id` | `id INTEGER PK AUTOINCREMENT`, `phone TEXT NN`, `masked_phone TEXT NN`, `path TEXT NN`, `decision TEXT NN`, `reason TEXT NN`, `created_at TEXT NN` | `idx_decisions_created(created_at)` |

#### Domain 4: Voice Calls, Cloned Audios & Provider Stats (3 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `calls` | `id` | `id TEXT PK`, `vapi_call_id TEXT UNIQUE NULL`, `caller_key TEXT NULL`, `name TEXT NN DEFAULT 'Unknown'`, `phone TEXT NN`, `language TEXT NN DEFAULT 'Hindi'`, `intent TEXT NN DEFAULT 'General enquiry'`, `agent_id INTEGER NULL`, `duration_sec INTEGER NN DEFAULT 0`, `outcome TEXT NN DEFAULT 'Answered'`, `status TEXT NN DEFAULT 'ended'`, `transcript TEXT NULL`, `recording_url TEXT NULL`, `record_url TEXT NULL`, `summary TEXT NULL`, `success INTEGER NULL`, `tenant_id TEXT NN DEFAULT 'default'`, `started_at TEXT NN` | `idx_calls_started`, `idx_calls_phone`, `idx_calls_caller_key` |
| `cloned_audios` | `id` | `id INTEGER PK AUTOINCREMENT`, `clone_id TEXT NN`, `text TEXT NN`, `filename TEXT NN`, `filepath TEXT NN`, `size_bytes INTEGER NN DEFAULT 0`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN` | — |
| `provider_stats` | `id` | `id INTEGER PK AUTOINCREMENT`, `kind TEXT NN`, `provider TEXT NN`, `language TEXT NN DEFAULT ''`, `ok INTEGER NN`, `latency_ms INTEGER NN`, `error TEXT NN DEFAULT ''`, `ts TEXT NN` | `idx_provider_stats_kind(kind, provider, ts)` |

#### Domain 5: Outbound Campaigns (2 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `campaigns` | `id` | `id INTEGER PK AUTOINCREMENT`, `name TEXT NN`, `agent_id INTEGER NULL FK -> agents(id)`, `status TEXT NN DEFAULT 'draft'`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN` | — |
| `campaign_targets` | `id` | `id INTEGER PK AUTOINCREMENT`, `campaign_id INTEGER NN FK -> campaigns(id)`, `name TEXT NULL`, `phone TEXT NN`, `status TEXT NN DEFAULT 'pending'`, `call_id TEXT NULL`, `error TEXT NULL` | `idx_targets_campaign`, `idx_campaign_targets_lookup` |

#### Domain 6: Business Operations — Bookings, Stock & Billing (5 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `bookings` | `id` | `id INTEGER PK AUTOINCREMENT`, `phone TEXT NULL`, `name TEXT NULL`, `item TEXT NN`, `when_text TEXT NULL`, `notes TEXT NULL`, `channel TEXT NN DEFAULT 'call'`, `status TEXT NN DEFAULT 'new'`, `escalated INTEGER NN DEFAULT 0`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN` | `idx_bookings_created(created_at)` |
| `stock` | `id` | `id INTEGER PK AUTOINCREMENT`, `agent_id INTEGER NULL`, `name TEXT NN`, `category TEXT NULL`, `quantity REAL NN DEFAULT 0`, `unit TEXT NN DEFAULT 'pcs'`, `rate REAL NN DEFAULT 0`, `gst_percent REAL NN DEFAULT 0`, `min_stock REAL NN DEFAULT 0`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN`, `updated_at TEXT NN` | `idx_stock_name(name)` |
| `stock_entries` | `id` | `id INTEGER PK AUTOINCREMENT`, `stock_id INTEGER NN FK -> stock(id)`, `entry_type TEXT NN CHECK(entry_type IN ('in','out','adjust'))`, `quantity REAL NN`, `notes TEXT NULL`, `created_at TEXT NN` | `idx_stock_entries_stock(stock_id)` |
| `bills` | `id` | `id INTEGER PK AUTOINCREMENT`, `bill_number TEXT NN UNIQUE`, `customer_name TEXT NULL`, `customer_phone TEXT NULL`, `agent_id INTEGER NULL`, `channel TEXT NN DEFAULT 'call'`, `subtotal REAL NN DEFAULT 0`, `gst_total REAL NN DEFAULT 0`, `total REAL NN DEFAULT 0`, `status TEXT NN DEFAULT 'draft'`, `notes TEXT NULL`, `tenant_id TEXT NN DEFAULT 'default'`, `created_at TEXT NN` | `idx_bills_created(created_at)`, `idx_bills_customer_phone(customer_phone)` |
| `bill_items` | `id` | `id INTEGER PK AUTOINCREMENT`, `bill_id INTEGER NN FK -> bills(id) ON DELETE CASCADE`, `stock_id INTEGER NULL`, `item_name TEXT NN`, `quantity REAL NN DEFAULT 1`, `rate REAL NN`, `gst_percent REAL NN DEFAULT 0`, `amount REAL NN` | `idx_bill_items_bill(bill_id)` |

#### Domain 7: Evals, Web Push & Scheduled Worker Queue (4 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `eval_cases` | `id` | `id INTEGER PK AUTOINCREMENT`, `name TEXT NN`, `agent_id INTEGER NULL FK -> agents(id)`, `mode TEXT NN DEFAULT 'script' CHECK(mode IN ('script','simulate'))`, `turns TEXT NULL`, `persona TEXT NULL`, `max_turns INTEGER NN DEFAULT 4`, `rubric TEXT NN`, `created_at TEXT NN` | — |
| `eval_runs` | `id` | `id INTEGER PK AUTOINCREMENT`, `case_id INTEGER NN FK -> eval_cases(id)`, `passed INTEGER NN`, `reason TEXT NULL`, `transcript TEXT NULL`, `tools TEXT NULL`, `created_at TEXT NN` | `idx_eval_runs_case(case_id, id)` |
| `push_subscriptions` | `endpoint` | `endpoint TEXT PK`, `subscription_json TEXT NN`, `created_at TEXT NN` | — |
| `scheduled_jobs` | `id` | `id INTEGER PK AUTOINCREMENT`, `job_type TEXT NN`, `payload TEXT NN DEFAULT '{}'`, `status TEXT NN DEFAULT 'pending' CHECK(status IN ('pending','running','done','failed','skipped_not_allowed'))`, `run_at TEXT NN`, `claimed_at TEXT NULL`, `finished_at TEXT NULL`, `attempts INTEGER NN DEFAULT 0`, `error TEXT NULL`, `created_at TEXT NN` | `idx_jobs_pending(status, run_at)` |

#### Domain 8: Event Automation & DLQ (`backend/automation.py` — 3 Tables)

| Table | Primary Key | Columns & Constraints | Indexes |
|---|---|---|---|
| `events` | `id` | `id TEXT PK`, `event_type TEXT NN`, `payload TEXT NN` (JSON), `idempotency_key TEXT UNIQUE NULL`, `created_at TEXT NN` | `idempotency_key` UK |
| `automation_rules` | `id` | `id TEXT PK`, `name TEXT NN`, `trigger_event TEXT NN`, `conditions TEXT NN` (JSON), `actions TEXT NN` (JSON), `is_active INTEGER NN DEFAULT 1`, `created_at TEXT NN` | — |
| `automation_dlq` | `id` | `id TEXT PK`, `event_id TEXT NN`, `rule_id TEXT NN`, `error_message TEXT NN`, `retry_count INTEGER NN DEFAULT 0`, `created_at TEXT NN` | — |

---

### Part B — Voice-Core Microservice Database (`voice-core` — 18 Tables)

#### Domain 9: Tenants, Cloned Voices & Compliance (`models.py` — 8 Tables)

| Table | Primary Key | Key Columns & Constraints |
|---|---|---|
| `tenants` | `id` | `id VARCHAR(64) PK`, `name VARCHAR(128) NN`, `created_at DateTime` |
| `tenant_api_keys` | `id` | `id PK`, `tenant_id` (IDX), `key_hash UNIQUE` (IDX), `name`, `is_active BOOL`, `created_at`, `revoked_at` |
| `voices` | `id` | `id PK`, `tenant_id`, `owner_id`, `name`, `voice_type`, `status`, `provider`, `sample_rate`, `embedding_path`, `consent_id`, `created_at` |
| `voice_consents` | `id` | `id PK`, `voice_id UNIQUE`, `tenant_id`, `owner_id`, `phrase_text`, `phrase_audio_path`, `audio_hash`, `wer_score FLOAT`, `accepted_at`, `revoked_at` |
| `deletion_records` | `id` | `id PK`, `voice_id`, `owner_id`, `tenant_id`, `deleted_at`, `artifacts_removed TEXT` |
| `provider_calls` | `id` | `id PK`, `tenant_id`, `call_type`, `provider_name`, `latency_ms`, `input_units`, `cost_inr`, `success BOOL`, `is_mock BOOL`, `error_code`, `created_at` |
| `stock_voice_mappings` | `id` | `id PK`, `voice_id` (IDX), `provider_name`, `provider_voice_id`, `is_active BOOL` |
| `audio_assets` | `id` | `id PK`, `tenant_id`, `voice_id` (IDX), `path TEXT`, `kind`, `created_at` |

#### Domain 10: Tenant-Scoped Inbound Calling & Orders (`calling.py` — 10 Tables)

| Table | Primary Key | Composite FKs, Checks & Unique Constraints |
|---|---|---|
| `phone_numbers` | `id` | `tenant_id FK -> tenants.id`, `e164 UNIQUE`, `UNIQUE(tenant_id, id)`, `CHECK(status IN ('pending','verifying','active','disabled','failed'))` |
| `telephony_credentials` | `id` | `tenant_id FK -> tenants.id`, `provider_ref UNIQUE`, `ciphertext LargeBinary`, `active BOOL`, `INDEX(tenant_id)` |
| `calling_policy` | `tenant_id` | `tenant_id PK FK -> tenants.id`, `CHECK(retention_days BETWEEN 0 AND 365 AND max_concurrent > 0 AND max_duration_s > 0 AND daily_minute_cap > 0)` |
| `call_sessions` | `id` | `tenant_id FK -> tenants.id`, `FK (tenant_id, number_id) -> phone_numbers(tenant_id, id)`, `UNIQUE(tenant_id, provider_call_id)`, `UNIQUE(tenant_id, id)`, `CHECK(outcome IN ('answered','handoff','failed','abandoned'))`, `INDEX(tenant_id, started_at)` |
| `call_events` | `id` | `tenant_id FK -> tenants.id`, `FK (tenant_id, call_id) -> call_sessions(tenant_id, id)`, `UNIQUE(tenant_id, call_id, id)`, `INDEX ix_call_events_timeline` |
| `usage_meter` | `(tenant_id, usage_day)` | `tenant_id FK -> tenants.id`, `CHECK(seconds >= 0 AND completed_calls >= 0)` |
| `disclosure_log` | `id` | `tenant_id FK -> tenants.id`, `FK (tenant_id, call_id) -> call_sessions(tenant_id, id)`, `UNIQUE(tenant_id, call_id)` |
| `orders_draft` | `id` | `tenant_id FK -> tenants.id`, `FK (tenant_id, call_id) -> call_sessions(tenant_id, id)`, `UNIQUE(tenant_id, call_id)`, `UNIQUE(tenant_id, id)`, `CHECK(status IN ('pending','approved','rejected'))` |
| `calling_artifacts` | `id` | `tenant_id FK -> tenants.id`, `FK (tenant_id, call_id) -> call_sessions(tenant_id, id)`, `INDEX ix_calling_artifacts_expiry` |
| `calling_receipts` | `(tenant_id, event_id)` | `tenant_id FK -> tenants.id`, `body_hash`, `created_at` |

---

### Part C — Non-SQLite On-Disk File Stores

| Store Path | Owner Module | Stored Data & Keying |
|---|---|---|
| `backend/omnivoice_storage/private/<tenant>/` | `backend/omnivoice_preview.py` | `<uuid>.wav`, `<uuid>.pt` voice prompt tensor, `<uuid>.json` metadata + consent + `revoked_at` |
| `backend/clones/` & `backend/recordings/cloned/` | `backend/cloning.py` | `<clone_id>.pt` OpenVoice v2 speaker embeddings + synthesized `.mp3` clips |
| `backend/recordings/` | `backend/recording.py` | Call audio segments & stitched `.mp3`/`.wav` recordings |
| `wa-bridge/.wwebjs_auth/` | `wa-bridge/index.js` | Persistent Chromium / WhatsApp Web LocalAuth session |

---

## 4. Formal DBMS Rules, Normalization & Referential Integrity Audit

### 4.1 Normalization Evaluation (1NF -> BCNF)

1. **First Normal Form (1NF):** Scalar business tables (`calls`, `messages`, `bills`, `bill_items`, `stock`, `stock_entries`, `contacts`, `agents`) use atomic columns and unique keys. **Intentional JSON-encoded columns** (`contact_styles.slang_phrases`, `contact_styles.example_phrases`, `scheduled_jobs.payload`, `automation_rules.conditions`, `automation_rules.actions`, `phone_numbers.business_hours`, `call_events.payload`, `orders_draft.items`) carry flexible semi-structured payloads instead of extra EAV tables.
2. **Second Normal Form (2NF):** Every table with a composite primary key — `contact_styles(tenant_id, phone)`, `usage_meter(tenant_id, usage_day)`, and `calling_receipts(tenant_id, event_id)` — depends on the **entire** composite PK (zero partial dependencies).
3. **Third Normal Form (3NF) & BCNF:** Core schema satisfies 3NF except for deliberate read-optimization denormalizations:
   - `bills.subtotal`, `gst_total`, `total` cache sums derived from `bill_items`.
   - `kb_docs.chunks` caches row counts of `kb_chunks`.
   - `conversations.auto_reply` mirrors `settings.auto_reply_allowlist` + `opt_outs` for fast webhook lookup.
   - `calls.name`, `conversations.name`, `bookings.name`, `bills.customer_name` keep point-in-time name snapshots independent of `contacts.name`.

### 4.2 Entity & Referential Integrity

- **Declared & Enforced Foreign Keys (`PRAGMA foreign_keys = ON`):**
  - `voiceflow.db` enforces **9** FKs: `messages -> conversations`, `campaign_targets -> campaigns`, `campaigns -> agents`, `kb_chunks -> kb_docs (ON DELETE CASCADE)`, `learned_answers -> agents`, `eval_cases -> agents`, `eval_runs -> eval_cases`, `stock_entries -> stock`, `bill_items -> bills (ON DELETE CASCADE)`. `check_foreign_keys_safe()` runs `PRAGMA foreign_key_check` at startup.
  - `voice-core` enforces composite tenant FKs `(tenant_id, parent_id) -> parent(tenant_id, id)` across calling tables to guarantee tenant isolation at the DBMS level.
- **Logical / Application-Managed References:** `calls.agent_id`, `conversations.agent_id`, `kb_docs.agent_id`, `kb_chunks.agent_id`, `stock.agent_id`, `bills.agent_id`, `bill_items.stock_id`, `campaign_targets.call_id`, normalized `phone` joins, and `automation_dlq` (`event_id`, `rule_id`) are managed in Python helpers (`delete_contact`, `delete_conversation`, `opt_out`, `purge_old_non_allowed_messages`, `voice.on_voice_removed`).

### 4.3 ACID, Concurrency & Security Controls

- **Concurrency & WAL:** SQLite uses `PRAGMA journal_mode = WAL`, `PRAGMA busy_timeout = 5000`, `PRAGMA synchronous = NORMAL`. Schema upgrades serialize inside `BEGIN IMMEDIATE` in `db.init()`.
- **Race-Free Atomic Claims:** `scheduled_jobs` (`UPDATE ... WHERE status='pending' AND run_at <= now RETURNING *`), `messages.needs_reply` (`claim_pending_reply`), and `owner_credentials` (`INSERT OR IGNORE`).
- **Idempotency Keys:** `messages.wa_id`, `events.idempotency_key`, `calls.vapi_call_id`, `bills.bill_number`, `calling_receipts(tenant_id, event_id)`, `contact_styles(tenant_id, phone)`.
- **Security at Rest:** `secrets.value_enc` (Fernet), `owner_credentials.password_hash` (Argon2id), `telephony_credentials.ciphertext` (encrypted `BLOB`), plus `PYTEST_CURRENT_TEST` guard preventing test runs from opening production `voiceflow.db`.
