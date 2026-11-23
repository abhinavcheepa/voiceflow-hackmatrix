# voice-core End-to-End System Flows

## 1. Flow A: Inbound WhatsApp Voice Note to Cloned Reply Voice Note

```mermaid
sequenceDiagram
    autonumber
    actor Customer as WhatsApp Customer
    participant Bridge as wa-bridge (Node.js)
    participant Backend as VoiceFlow Backend (FastAPI)
    participant Core as voice-core Microservice
    participant LLM as Brain / LLM Engine (Groq / Nemotron)
    participant S3 as S3 / MinIO Storage

    Customer->>Bridge: Sends Voice Note (OGG Opus)
    Bridge->>Bridge: Download media, dedupe & resolve sender phone
    Bridge->>Backend: POST /api/whatsapp/web/incoming (audio_base64)
    Backend->>Backend: Allowlist & Opt-out Check
    
    rect rgb(240, 248, 255)
    Note over Backend,Core: Step 1: Fast STT Transcription
    Backend->>Core: POST /v1/stt (multipart audio)
    Core->>Core: faster-whisper GPU transcribe (< 350ms)
    Core-->>Backend: 200 OK (text: "दुकान कब खुलेगी?", lang: "hi")
    end

    Backend->>LLM: Generate Answer with RAG context
    LLM-->>Backend: "नमस्ते! दुकान सुबह 9 बजे खुलती है।"

    rect rgb(255, 245, 238)
    Note over Backend,Core: Step 2: Cloned Voice Synthesis
    Backend->>Core: POST /v1/tts (text, voice_id="v_clone_8829", lang="hi")
    Core->>Core: Validate Voice Consent Active
    Core->>Core: Chatterbox / Sarvam synthesize + Watermark
    Core->>S3: Put reply audio buffer
    Core-->>Backend: 200 OK (binary OGG Opus audio stream)
    end

    Backend->>Bridge: POST /send/audio (audio_base64, to=Customer)
    Bridge->>Customer: Delivers WhatsApp Voice Note
```

---

## 2. Flow B: Inbound WhatsApp Text to Text Reply

```mermaid
sequenceDiagram
    autonumber
    actor Customer as WhatsApp Customer
    participant Bridge as wa-bridge (Node.js)
    participant Backend as VoiceFlow Backend (FastAPI)
    participant LLM as Brain / LLM Engine (Groq)
    participant DB as VoiceFlow DB

    Customer->>Bridge: Sends Text Message ("Bill bhej do")
    Bridge->>Backend: POST /api/whatsapp/web/incoming (text="Bill bhej do")
    Backend->>Backend: Check Allowlist & Opt-out table
    Backend->>DB: Store incoming message (needs_reply=1)
    Backend->>Backend: Claim reply lock (claim_pending_reply)
    Backend->>LLM: Generate conversational reply (System Persona + Tools)
    LLM-->>Backend: "Aapka bill bhej diya gaya hai. Kul rashi 450 rupaye hai."
    Backend->>Bridge: POST /send/text (to=Customer, text=Reply)
    Bridge->>Customer: Delivers WhatsApp Text
    Backend->>DB: Update message (needs_reply=0, reply_status="sent")
```

---

## 3. Flow C: Telephony End-of-Call Processing (Asterisk / PBX)

```mermaid
sequenceDiagram
    autonumber
    actor Caller as Phone Caller
    participant PBX as Asterisk PBX (ARI)
    participant Backend as VoiceFlow Backend
    participant Core as voice-core Microservice
    participant S3 as S3 / MinIO Storage
    participant DB as VoiceFlow DB

    Caller->>PBX: Inbound Call
    PBX->>Backend: ARI StasisStart event (channel_id)
    Backend->>PBX: Answer & bridge audio RTP stream
    Note over Caller,PBX: Call in progress (Live conversational turns)
    Caller->>PBX: Hangs up (Hangup event)
    PBX->>Backend: ARI ChannelDestroyed event + local recording WAV path
    
    rect rgb(245, 255, 250)
    Note over Backend,Core: Post-Call Offline Pipeline
    Backend->>S3: Upload raw dual-channel call recording
    Backend->>Core: POST /v1/stt (full call WAV for clean diarized transcript)
    Core-->>Backend: Full verbatim transcript with timestamps
    Backend->>Backend: LLM Extraction (Summary, Intent, Booking, CRM Update)
    Backend->>DB: INSERT into calls & UPDATE contacts
    Backend->>DB: Trigger Automation Engine (Send WhatsApp follow-up)
    end
```

---

## 4. Flow D: Voice-Clone Onboarding with Recorded Consent

```mermaid
sequenceDiagram
    autonumber
    actor Owner as Business Owner (Dashboard)
    participant Frontend as React 19 Dashboard
    participant Backend as VoiceFlow Backend
    participant Core as voice-core Microservice
    participant S3 as S3 / MinIO Storage
    participant DB as voice-core Metadata DB

    Owner->>Frontend: Records 45s Clean Voice Sample
    Owner->>Frontend: Speaks Statutory Legal Consent Declaration on Video/Audio
    Frontend->>Backend: Submit Onboarding Package (sample + consent audio)
    Backend->>Core: POST /v1/voices/clone
    Core->>DB: Create Voice record (status="processing")
    Core-->>Backend: 202 Accepted (job_id="job_cln_01", voice_id="v_clone_99")
    Backend-->>Frontend: Display "Verifying Consent and Training Voice..."

    rect rgb(255, 250, 240)
    Note over Core,S3: Background Worker Processing
    Core->>Core: Run STT on consent_audio
    Core->>Core: Calculate WER vs Statutory Declaration Text (< 0.15 threshold)
    Core->>Core: Verify Speaker Verification Score (Sample vs Consent Audio > 0.82)
    Core->>Core: Extract Speaker Embedding (.safetensors)
    Core->>S3: Upload embedding & consent proof audio
    Core->>DB: INSERT voice_consents & UPDATE voices status="ready"
    Core->>Backend: Webhook Callback / SSE Event (Clone Ready)
    end

    Backend->>Frontend: Dashboard Banner: "Your Voice Clone is Live & Verified!"
```

---

## 5. Flow E: Voice Consent Revocation & Immediate Purge

```mermaid
sequenceDiagram
    autonumber
    actor Owner as Business Owner
    participant Frontend as React 19 Dashboard
    participant Backend as VoiceFlow Backend
    participant Core as voice-core Microservice
    participant S3 as S3 / MinIO Storage
    participant DB as voice-core Metadata DB

    Owner->>Frontend: Clicks "Revoke Consent & Delete Voice"
    Frontend->>Backend: DELETE /api/voice/profile (voice_id="v_clone_99")
    Backend->>Core: DELETE /v1/voices/v_clone_99
    
    rect rgb(255, 235, 235)
    Note over Core,DB: Synchronous Deletion Execution
    Core->>DB: UPDATE voices SET status="revoked"
    Core->>DB: UPDATE voice_consents SET revoked_at=NOW()
    Core->>S3: Permanently DELETE embedding file (.safetensors/.pt)
    Core->>S3: Permanently DELETE raw voice samples
    Core->>DB: INSERT into audit_events (action="voice.purged", actor="owner")
    Core-->>Backend: 200 OK (embeddings_deleted=true)
    end

    Backend->>DB: Clear active voice_id from agents table
    Backend-->>Frontend: "Voice profile and all biometric data permanently erased."
```

