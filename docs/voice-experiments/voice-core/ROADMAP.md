# voice-core Phased Implementation Roadmap (M0 - M6)

> [!NOTE]
> **ROADMAP STATUS NOTICE**: The milestones (M0 through M6) below represent the target engineering plan and architectural roadmap. They do not constitute completed, deployed, or certified capabilities unless explicitly backed by verified test executions in the codebase.

## Milestone Overview

```
M0 (Provider Benchmark) ──► M1 (Standalone Engine) ──► M2 (Consent & Storage) 
       │
       ▼
M3 (WhatsApp Integration) ──► M4 (Asterisk Telephony) ──► M5 (Rules Engine) ──► M6 (GA Production)
```

---

## Detailed Milestone Breakdown

### Milestone M0: Indic Language Provider Benchmark
> **Objective**: Quantitative evaluation of STT, TTS, and Voice Cloning candidates on Hindi, Indian English, and Hinglish before any infrastructure or commercial commitment.

- **Duration**: 2 Weeks
- **Effort**: 1 Senior Audio ML Engineer, 1 Backend Architect
- **Benchmark Dataset**: 500 audio samples covering:
  - High ambient noise (street traffic, ceiling fan hum, store buzz)
  - Code-mixed Hinglish ("bhaiya order cancel karna hai invoice number 402")
  - Fast conversational turns and typical Indian phone codecs (8kHz G.711 / AMR-WB)
- **Acceptance Criteria**:
  - **STT**: `faster-whisper-large-v3` vs `Sarvam Saaras`. Target Word Error Rate (WER) < 12% on Hindi and < 15% on Hinglish; p95 latency < 450ms.
  - **TTS / Clone**: `Chatterbox Multilingual` vs `Sarvam Bulbul` vs `ElevenLabs`. Target Mean Opinion Score (MOS) >= 4.0; speaker similarity cosine score >= 0.85; time-to-first-byte (TTFB) < 400ms.
  - **License Review Complete**: Written and signed audit confirming Chatterbox weights license allows commercial multi-tenant SaaS.

---

### Milestone M1: `voice-core` Standalone Microservice Skeleton
- **Duration**: 2 Weeks
- **Effort**: 2 Backend Engineers
- **Scope**:
  - FastAPI service repository structure with OpenAPI 3.0 spec compliance.
  - Integration of `faster-whisper` and `Chatterbox` local GPU runners on CUDA 12.
  - Provider adapters with circuit breakers (`CLOSED` -> `OPEN` -> `HALF_OPEN`).
  - Unit tests achieving > 85% test coverage using mock and recorded audio fixtures.
- **Acceptance Criteria**:
  - `POST /v1/stt` and `POST /v1/tts` returning functional audio in local GPU test container.
  - Circuit breaker trips to secondary provider when primary latency exceeds 800ms.

---

### Milestone M2: Data Model, Storage & Consent Enclave
- **Duration**: 2.5 Weeks
- **Effort**: 1 Data Engineer, 1 Security Specialist
- **Scope**:
  - PostgreSQL 16 schema deployment with Alembic migrations.
  - S3/MinIO bucket compartmentalization with tenant SSE-KMS encryption.
  - Non-repudiable acoustic consent pipeline: declaration transcript matching (WER < 0.15) and speaker verification check (> 0.82).
  - Audio synthetic watermarking integration on synthesized outputs.
- **Acceptance Criteria**:
  - Voice cloning rejects sample when consent declaration fails textual or acoustic verification.
  - `DELETE /v1/voices/{id}` invalidates consent and permanently deletes embeddings in < 200ms.

---

### Milestone M3: WhatsApp Integration & End-to-End Voice Notes
- **Duration**: 2 Weeks
- **Effort**: 1 Full-Stack Engineer, 1 Backend Engineer
- **Scope**:
  - Rewire `backend/app/chat/whatsapp.py` and `wa-bridge` to route audio through `voice-core`.
  - Inbound WhatsApp voice note -> `voice-core` STT -> Brain RAG -> `voice-core` Cloned TTS -> WhatsApp reply voice note.
  - End-to-end latency optimization to achieve < 2.0s total conversational turnaround.
- **Acceptance Criteria**:
  - 50 real WhatsApp voice notes processed in test environment with zero dropped turns and proper allowlist gating.

---

### Milestone M4: Asterisk Telephony Audio Streaming Loop
- **Duration**: 3 Weeks
- **Effort**: 1 Telephony / VoIP Engineer, 1 Audio ML Engineer
- **Scope**:
  - Upgrade `asterisk/` configuration and `asterisk_ari.py` to support Asterisk ExternalMedia RTP streaming.
  - Chunked streaming STT and streaming TTS directly between Asterisk channels and `voice-core`.
  - Barge-in voice activity detection (VAD) via Silero VAD to halt agent speech on customer interruption.
- **Acceptance Criteria**:
  - Live phone call turn latency (caller stops speaking -> agent audio begins) < 1200ms.
  - Smooth interruption handling with < 150ms barge-in cutoff.

---

### Milestone M5: Automation Engine & Event-Driven Workflows
- **Duration**: 2 Weeks
- **Effort**: 1 Backend Engineer, 1 Frontend Engineer
- **Scope**:
  - Celery / Redis event bus with CloudEvents schema.
  - Trigger-Condition-Action rules execution engine.
  - Dead-Letter Queue (DLQ) with one-click retry in Dashboard.
  - Dashboard UI for custom business triggers (e.g., auto-send invoice after call).
- **Acceptance Criteria**:
  - Post-call WhatsApp summary delivered within 5s of call completion with 100% idempotency under simulated network failure.

---

### Milestone M6: General Availability (GA) & Production Hardening
- **Duration**: 2 Weeks
- **Effort**: Full Team (DevOps, QA, Legal)
- **Scope**:
  - Production deployment on Kubernetes (EKS / GKE in Mumbai region) with GPU node auto-scaling.
  - Comprehensive Prometheus metrics, Grafana dashboards, and Datadog tracing.
  - Third-party penetration testing and formal DPDP Act 2023 legal audit sign-off.
- **Acceptance Criteria**:
  - 99.9% uptime over 14-day staging soak test with 100 concurrent voice calls.
  - Zero unconsented voice generations in penetration test.

