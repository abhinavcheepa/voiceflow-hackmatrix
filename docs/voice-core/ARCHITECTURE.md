# voice-core Architecture Blueprint

## 1. System Overview & Context

`voice-core` is an independent, enterprise-grade voice microservice purpose-built for VoiceFlow AI. VoiceFlow AI is a voice-agent and WhatsApp automation SaaS serving Indian Small & Medium Businesses (SMBs) where communication occurs across English, Hindi, and regional Indic languages/dialects (Hinglish, Marathi, Tamil, Gujarati, etc.).

### 1.1 Objectives
1. **Self-Owned Voice Pipeline**: Transition away from third-party call orchestrators (e.g., Vapi) to an internal speech runtime spanning Speech-to-Text (STT), Text-to-Speech (TTS), and Voice Cloning.
2. **Indian Linguistic Fidelity**: Optimized for fast conversational turns with accents, code-switching (Hindi-English mix), and domain-specific terminology (billing, stock, appointments).
3. **Owner Identity & Consent Guard**: Allow business owners to clone their own voice for customer replies, strictly safeguarded by non-repudiable acoustic and written consent.
4. **Data Sovereignty & Enterprise Isolation**: Retain sensitive customer speech and call recordings within enterprise-controlled infrastructure in compliance with the Digital Personal Data Protection Act (DPDP Act 2023).
5. **Clean Separation of Concerns**: `voice-core` provides dedicated audio inference and voice management; the FastAPI application server coordinates business workflows, tool calling, and persistence; `wa-bridge` handles messaging; Asterisk manages SIP/RTP telephony.

---

## 2. Component Architecture & Responsibilities

| Subsystem | Core Responsibilities | Trust Domain | Tech Stack |
| :--- | :--- | :--- | :--- |
| **`voice-core` Service** | High-performance inference engine for STT, TTS, and Voice Cloning. Orchestrates model adapters, provider circuit breakers, and audio transcoding. | Internal Service Mesh (Zero Trust) | FastAPI, PyTorch / ONNX Runtime, libsndfile, ffmpeg |
| **Async Worker Queue** | Offline and long-running operations: clone embedding generation, audio watermarking, speech normalization, and batch transcription. | Internal Backend VPC | Redis 7 + Celery / ARQ |
| **Asset Storage (S3/MinIO)** | Encrypted blob storage for raw audio notes, reference samples, synthesized voice responses, and consent evidence. | Object Storage (SSE-S3 / SSE-KMS) | AWS S3 or self-hosted MinIO (Mumbai region) |
| **Metadata Store** | ACID relational storage for tenants, voices, acoustic consent records, job states, audit logs, and provider metrics. | Internal DB Network | PostgreSQL 16 + pgvector |
| **VoiceFlow Backend** | Business logic, agent orchestration, CRM / booking database, telephony bridge to Asterisk, and WhatsApp routing. | Private App Tier | Python FastAPI, SQLAlchemy / asyncpg |
| **Asterisk PBX** | Telephony ingress/egress, SIP trunking, Asterisk REST Interface (ARI) audio channels, and ExternalMedia RTP streaming. | DMZ / Telecom VPC | Asterisk 20 LTS, PJSIP, ARI WebSocket |
| **wa-bridge** | WhatsApp Web protocol driver and Meta Cloud API integration for text and audio notes. | Isolated Container | Node.js, Puppeteer, whatsapp-web.js |

---

## 3. Trust Boundaries & Network Segregation

```
                    ┌────────────────────────────────────────────────────────┐
                    │                   EXTERNAL WORLD                       │
                    │   WhatsApp Users / Phone Callers / WebCall Clients     │
                    └───────────────────────────┬────────────────────────────┘
                                                │ TLS / SRTP
════════════════════════════════════════════════╪══════════════════════════════════════════════════
[EDGE / INGRESS DMZ]                            │
                                                ▼
                   ┌─────────────────────────────────────────────────────────┐
                   │               Reverse Proxy & TLS Terminator            │
                   │               (Caddy / Nginx / Envoy Gateway)           │
                   └──────┬─────────────────────┬───────────────────┬────────┘
                          │                     │                   │
                          │ SIP/RTP             │ Webhook/HTTPS     │ HTTPS/WSS
                          ▼                     ▼                   ▼
                   ┌──────────────┐     ┌──────────────┐    ┌──────────────┐
                   │ Asterisk PBX │     │  wa-bridge   │    │  Dashboard   │
                   │  (Telephony) │     │  (Node.js)   │    │ (React 19)   │
                   └──────┬───────┘     └──────┬───────┘    └──────┬───────┘
                          │                    │                   │
══════════════════════════╪════════════════════╪═══════════════════╪══════════════════════════════
[APPLICATION TIER]        │ Internal           │ Internal          │ JWT / Bearer
                          │ WSS (ARI)          │ HTTP (HMAC)       │
                          ▼                    ▼                   ▼
                   ┌───────────────────────────────────────────────────────┐
                   │             VoiceFlow Backend (FastAPI)               │
                   │  (Business Logic, RAG, Allowlist Gate, Tool Engine)   │
                   └───────────────────────────┬───────────────────────────┘
                                               │
                                               │ Mutual TLS / Service HMAC Token
                                               │ (X-VoiceCore-Key, Tenant-Id)
═══════════════════════════════════════════════╪══════════════════════════════════════════════════
[VOICE-CORE SERVICE TIER]                       ▼
                    ┌──────────────────────────────────────────────────────┐
                    │                   voice-core API                     │
                    │       FastAPI Gateway (Port 8200)                    │
                    │  ├── /v1/stt       (Streaming & Batch Transcribe)    │
                    │  ├── /v1/tts       (Streaming & Synthesize)          │
                    │  ├── /v1/voices    (Voice Profile & Consent CRUD)    │
                    │  └── /v1/providers (Engine Health & Circuit Breakers)│
                    └───┬──────────────────────┬──────────────────────┬────┘
                        │                      │                      │
         ┌──────────────┴───────┐   ┌──────────┴───────────┐   ┌──────┴──────────────┐
         ▼                      ▼   ▼                      ▼   ▼                     ▼
┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐  ┌───────────────────────┐
│ faster-whisper   │  │  Sarvam Bulbul   │  │ Chatterbox Multi │  │  ElevenLabs Fallback  │
│ (Self-hosted GPU)│  │  (Managed API)   │  │ (Self-hosted GPU)│  │  (Managed API)        │
└──────────────────┘  └──────────────────┘  └──────────────────┘  └───────────────────────┘
         │                      │                      │                     │
         └──────────────────────┴──────────┬───────────┴─────────────────────┘
                                           │
                        ┌──────────────────┴──────────────────┐
                        ▼                                     ▼
             ┌─────────────────────┐               ┌────────────────────┐
             │   PostgreSQL 16     │               │   Redis 7 Cache    │
             │   (Data & Audit)    │               │  & Task Queue      │
             └─────────────────────┘               └────────────────────┘
```

### Trust Boundary Rules
1. **Public vs App Tier**: Asterisk RTP and wa-bridge endpoints are isolated behind token/secret checks. WhatsApp incoming payloads require valid HMAC signatures (`X-Bridge-Token` or Meta Webhook signature).
2. **Backend to `voice-core`**: Completely private. Accessible only over internal container overlay networks or VPC. Every request carries an internal service authorization token (`X-VoiceCore-Key`) and explicit `X-Tenant-ID` header.
3. **`voice-core` to Providers**: External calls to vendor APIs (Sarvam, ElevenLabs) route via egress NAT with TLS 1.3. Model downloads and runtime containers have zero access to production tenant databases.
4. **Data Isolation**: Multi-tenant database schemas guarantee tenant separation using row-level tenant keys and distinct object prefixes in S3 (`s3://voiceflow-assets/tenants/{tenant_id}/`).

---

## 4. Synchronous vs. Asynchronous Execution Boundaries

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                 EXECUTION BOUNDARIES                                   │
├────────────────────────────────────────┬───────────────────────────────────────────────┤
│ SYNCHRONOUS / REAL-TIME PATHS          │ ASYNCHRONOUS / BACKGROUND WORKER PATHS        │
│ (Target SLA: < 500ms - 1500ms)         │ (Target SLA: 5s - 120s)                       │
├────────────────────────────────────────┼───────────────────────────────────────────────┤
│ • Inbound WhatsApp voice note STT      │ • Speaker profile embedding extraction        │
│ • Turn-by-turn conversational TTS      │ • Acoustic consent verification audio match   │
│ • WebCall live audio streaming         │ • Post-call full audio archival & redaction   │
│ • Provider health probe & circuit trip │ • Audio synthetic watermarking injection      │
│ • Voice profile metadata lookup        │ • Bulk campaign speech pre-rendering          │
│ • Voice consent token validation       │ • Long-term GDPR/DPDP data purge sweeps       │
└────────────────────────────────────────┴───────────────────────────────────────────────┘
```

### Flow Execution Separation
1. **Synchronous Inbound WhatsApp Reply**:
   - `wa-bridge` pushes voice note to Backend.
   - Backend calls `POST /v1/stt` synchronously on `voice-core` (`faster-whisper` returns text within 350ms).
   - Backend queries Brain/LLM with RAG for reply text within 800ms.
   - Backend calls `POST /v1/tts` with target `voice_id` (cloned voice) on `voice-core` within 500ms.
   - Backend passes audio stream to `wa-bridge` to deliver reply voice note.
   - Total round-trip latency budget: **< 2000ms**.

2. **Asynchronous Voice Onboarding**:
   - Owner records 30-second voice sample and speaks mandatory legal declaration.
   - Backend submits job to `POST /v1/voices/clone`.
   - `voice-core` immediately responds with `HTTP 202 Accepted` and `job_id`.
   - Worker extracts speaker embeddings, matches text against consent script via STT, embeds cryptographic watermark, saves `.pt` / `.safetensors` embedding to S3, and notifies Backend via Webhook/SSE.

