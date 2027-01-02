# voice-core Monorepo Folder Structure & Integration Layout

To maintain a clean boundary between the VoiceGuru web dashboard, backend application server, telephony adapters, and the audio microservice, `voice-core` is organized as a dedicated top-level service within the existing repository.

```
voiceguru-ai/
├── backend/                             # VoiceGuru Application Server
│   ├── main.py                          # App entry point & HTTP router
│   ├── brain.py                         # LLM agent reasoning & RAG
│   ├── db.py                            # Application DB (calls, messages, CRM)
│   ├── whatsapp.py                      # WhatsApp flow router (Meta & Web)
│   ├── asterisk_ari.py                  # Asterisk ARI channel controller
│   ├── webcall.py                       # Browser WebCall WebSocket handler
│   ├── voice_core_client.py             # Internal SDK calling voice-core
│   └── requirements.txt
│
├── voice-core/                          # NEW: Dedicated Voice Microservice
│   ├── Dockerfile.gpu                   # NVIDIA CUDA 12 PyTorch runtime
│   ├── Dockerfile.cpu                   # CPU-only fallback runtime
│   ├── requirements.txt                 # torch, faster-whisper, onnxruntime, etc.
│   ├── pyproject.toml
│   │
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                      # FastAPI gateway (Port 8200)
│   │   ├── config.py                    # Environment & secret settings
│   │   │
│   │   ├── api/                         # REST & Streaming Routers
│   │   │   ├── v1/
│   │   │   │   ├── stt.py               # POST /v1/stt
│   │   │   │   ├── tts.py               # POST /v1/tts
│   │   │   │   ├── voices.py            # POST/GET/DELETE /v1/voices
│   │   │   │   └── providers.py         # GET /v1/providers
│   │   │   └── health.py                # GET /health
│   │   │
│   │   ├── core/                        # Engine Abstractions & Circuit Breakers
│   │   │   ├── security.py              # HMAC token & Tenant verification
│   │   │   ├── circuit_breaker.py       # Failure tracking & automatic fallback
│   │   │   ├── watermarking.py          # Inaudible audio watermark embedder
│   │   │   └── consent_verifier.py      # Transcript match (WER) & speaker sim
│   │   │
│   │   ├── providers/                   # Model Adapter Implementations
│   │   │   ├── base.py                  # Abstract Base Classes (STT, TTS, Clone)
│   │   │   ├── stt_whisper.py           # faster-whisper GPU adapter
│   │   │   ├── stt_sarvam.py            # Sarvam Saaras API adapter
│   │   │   ├── tts_chatterbox.py        # Chatterbox Multilingual GPU adapter
│   │   │   ├── tts_sarvam.py            # Sarvam Bulbul API adapter
│   │   │   ├── tts_elevenlabs.py        # ElevenLabs fallback adapter
│   │   │   └── clone_chatterbox.py      # Speaker embedding extractor
│   │   │
│   │   ├── workers/                     # Async Background Jobs (Celery/ARQ)
│   │   │   ├── celery_app.py
│   │   │   ├── clone_tasks.py           # Offline embedding generation
│   │   │   └── watermark_tasks.py       # Batch watermarking & archival
│   │   │
│   │   ├── storage/                     # Blob Storage & Database Layer
│   │   │   ├── s3_client.py             # S3 / MinIO multipart storage
│   │   │   ├── models.py                # SQLAlchemy ORM models
│   │   │   └── database.py              # Async PostgreSQL session manager
│   │   │
│   │   └── tests/                       # Unit & Integration Tests
│   │       ├── conftest.py
│   │       ├── test_stt_pipeline.py
│   │       ├── test_tts_circuit.py
│   │       ├── test_consent_engine.py
│   │       └── test_watermark.py
│   │
│   └── migrations/                      # Alembic Database Migrations
│       ├── env.py
│       └── versions/
│           └── 0001_voice_core_baseline.py
│
├── wa-bridge/                           # WhatsApp Web Bridge (Node.js)
│   ├── index.js                         # Headless Chromium WhatsApp driver
│   ├── package.json                     # Pinned whatsapp-web.js 1.34.7
│   └── PATCHES.md                       # Documented runtime patches
│
├── asterisk/                            # Telephony PBX Configuration
│   ├── extensions.conf                  # Dialplan routing to Stasis(voiceflow-ai)
│   ├── pjsip.conf                       # SIP trunk & endpoint configuration
│   └── ari.conf                         # Asterisk REST Interface credentials
│
├── src/                                 # Frontend Dashboard (React 19 + Vite)
│   ├── pages/
│   │   ├── VoiceStudio.jsx              # Voice library & consent recording UI
│   │   ├── WebCall.jsx                  # Realtime browser audio caller
│   │   └── WhatsApp.jsx                 # WhatsApp inbox & audio note preview
│   └── AppShell.jsx
│
├── docs/                                # Technical Documentation & Blueprints
│   └── voice-core/                      # Architecture blueprints & contracts
│       ├── ARCHITECTURE.md
│       ├── API_CONTRACT.md
│       ├── openapi.yaml
│       ├── DATA_MODEL.md
│       ├── PROVIDERS.md
│       ├── FLOWS.md
│       ├── AUTOMATION.md
│       ├── SECURITY.md
│       ├── ROADMAP.md
│       └── FOLDER_STRUCTURE.md
│
├── docker-compose.yml                   # Complete stack orchestrator
└── start.ps1                            # Guarded local development launcher
```

---

## 2. Integration Points in Existing Codebase

1. **`backend/app/chat/whatsapp.py`**:
   - Replace direct Groq / ElevenLabs calls.
   - Redirect incoming audio notes to `voice_core_client.transcribe(audio_bytes)`.
   - Synthesize auto-replies via `voice_core_client.synthesize(text, voice_id)`.
2. **`backend/app/calls/asterisk_ari.py`**:
   - Upgrade from Phase 1-5 (SIP bridge to Vapi) to direct ExternalMedia RTP connection communicating with `voice-core` streaming endpoints.
3. **`backend/app/calls/vapi.py`**:
   - Phase out as telephony calls transition entirely to Asterisk + `voice-core`.
4. **`src/pages/VoiceStudio.jsx`**:
   - Add the statutory consent recording step before permitting voice clone generation.

