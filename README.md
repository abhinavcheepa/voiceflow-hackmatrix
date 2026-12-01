<p align="center">
  <img src="voiceflow_ai_logo_1788534232945.jpg" alt="VoiceFlow AI Logo" width="140" />
</p>

<h1 align="center">VoiceFlow AI</h1>

<p align="center">
  <strong>Your voice. Your accent. Answering every customer.</strong><br/>
  Self-hosted, multilingual AI voice &amp; WhatsApp reception platform for Indian SMBs — with <strong>Sarvam AI Bulbul v3</strong> Hindi/Indic voices, consented <strong>OmniVoice Zero-Shot Voice Cloning</strong>, an <strong>Owner Copilot ("My Assistant")</strong>, and event-driven business automation.
</p>

<p align="center">
  <strong>Team — Voice Flow</strong> · Abhinav Cheepa (Lead) · Raghav Goyal
</p>

---

## Live Audio Recording & Application Showcase

### Hear VoiceFlow AI Speak (Sarvam AI Bulbul v3 — `ritu`)

- 🎬 **Playable Demo Recording (MP4 Video + Audio):** [docs/media/demo-hindi-greeting.mp4](docs/media/demo-hindi-greeting.mp4)
- 🎵 **Direct Audio Clip (MP3):** [docs/media/demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3)

<audio controls src="docs/media/demo-hindi-greeting.mp3"></audio>

> [!TIP]
> Click **[demo-hindi-greeting.mp4](docs/media/demo-hindi-greeting.mp4)** or **[demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3)** to hear Drishty's natural Hindi greeting generated live by Sarvam Bulbul v3.

### Dashboard & Product Screenshots

| Landing Page | Live Operations Dashboard |
| :---: | :---: |
| ![Landing Page](docs/media/landing.png) | ![VoiceFlow Dashboard](docs/media/dashboard.png) |

| WebCall (Customer + My Assistant) | Voice Studio (Sarvam Bulbul v3 + Tuning) |
| :---: | :---: |
| ![WebCall Interface](docs/media/webcall.png) | ![Voice Studio](docs/media/voice-studio.png) |

| OmniVoice Consented Cloning | Multi-Agent Personas & Handoff |
| :---: | :---: |
| ![OmniVoice Cloning](docs/media/omnivoice-cloning.png) | ![Agents](docs/media/agents.png) |

| Analytics & Outcomes | Voice-Managed Stock & Inventory |
| :---: | :---: |
| ![Analytics](docs/media/analytics.png) | ![Stock Management](docs/media/stock.png) |

| Adaptive Learning (Auto Q&A Review) |
| :---: |
| ![Adaptive Learning](docs/media/learning.png) |

---

## Block Diagrams — How Everything Connects & Works

### 1. End-to-End System Architecture Block Diagram

```mermaid
flowchart TB
    subgraph Clients["1. Customer & Owner Channels"]
        BRW["🌐 Browser PWA<br/>React 19 + Vite (:5174)"]
        WA["💬 WhatsApp Customers<br/>wa-bridge Puppeteer (:8100)"]
        TEL["📞 Phone Calls<br/>Vapi Webhook / Asterisk ARI"]
    end

    subgraph Security["2. Gateway, Auth & Policy Guard"]
        CAD["🔒 Caddy HTTPS Reverse Proxy<br/>(:80 / :443, SSE flush)"]
        AUTH["🛡️ TokenAuthMiddleware (auth.py)<br/>Argon2id · vf_session HttpOnly · X-CSRF-Token"]
        GATE["🎫 WebCall Gate (webcall_gate.py)<br/>Single-use WS Ticket · Rate Limits · Daily Budgets"]
        POL["🚦 Outbound Policy (outbound_http.py)<br/>ALLOW_EXTERNAL_TTS / STT / LLM Gates"]
    end

    subgraph Core["3. FastAPI Backend Core (:8000 · Single Worker)"]
        WC["🎧 webcall.py<br/>VAD · Sentence-Stream TTS · Barge-in"]
        WAPP["📲 whatsapp.py<br/>Allowlist · STOP Opt-out · Voice Note Sync"]
        BRN["🧠 brain.py<br/>Language Detect · Prompt Builder · LLM Loop"]
        TLS["🧰 tools.py<br/>Customer + Owner Tools · Confirmation Gate"]
        AUT["⚙️ automation.py & worker.py<br/>Events · Rules · DLQ · 15s Job Poller"]
        CLN["🎙️ omnivoice_preview.py & cloning.py<br/>Challenge Nonce · Consent STT · Voice Clone"]
        DB[("💾 SQLite WAL (db.py)<br/>Agents · Calls · Chats · Bills · Stock · Jobs")]
    end

    subgraph Engines["4. Speech, AI & Cloning Engines"]
        STT["🗣️ Speech-to-Text<br/>Groq whisper-large-v3-turbo / local faster-whisper"]
        LLM["🤖 LLM & Failover<br/>Groq / NVIDIA NIM / Local Ollama"]
        TTS["🔊 Text-to-Speech<br/>Sarvam Bulbul v3 / Edge TTS / Cartesia / Magpie"]
        GPU["🚀 Kaggle T4 GPU / Local CPU<br/>OmniVoice Zero-Shot & OpenVoice v2"]
    end

    BRW <-->|REST + SSE + WebSocket| CAD
    WA <-->|X-Bridge-Token| AUTH
    TEL <-->|X-Vapi-Secret / ARI| AUTH
    CAD --> AUTH --> GATE
    GATE --> WC
    AUTH --> WAPP & CLN

    WC <--> BRN
    WAPP <--> BRN
    BRN <--> TLS
    TLS <--> DB
    WC & WAPP --> AUT
    AUT <--> DB

    BRN --> POL
    WC & WAPP --> CLN
    POL --> STT & LLM & TTS
    CLN --> GPU
```

---

### 2. How Tool Calling Works (Customer Isolation vs Owner Copilot)

Every turn passes through `brain.py` and `tools.py` with strict **role separation** (`tools_ctx["owner"]`), **intent-based schema pruning**, and a **mandatory confirmation gate** before external WhatsApp actions execute:

```mermaid
flowchart LR
    H["🎙️ Caller / Owner Speech<br/>(STT Transcript)"] --> CTX{"Check Session Context<br/>tools_ctx (webcall.py)"}

    CTX -->|"tools_ctx is None<br/>(Untrusted)"| INJ["🚫 Structural Injection Guard<br/>Reject ALL tool_calls"]
    CTX -->|"Customer Call<br/>owner = False"| CUST["👤 Customer Schemas<br/>• search_knowledge (KB + RAG)<br/>• book_appointment<br/>• escalate_to_human<br/>• check_stock / bills<br/>• transfer_to_agent (if squad)"]
    CTX -->|"My Assistant<br/>owner = True (PIN verified)"| OWN["👑 Owner Copilot Schemas<br/>(owner_schemas_for_turn pruning)<br/>• send_whatsapp · send_bill<br/>• start_whatsapp_chat<br/>• auto_reply_settings<br/>• find_contact · recent_activity<br/>• create_bill / update_bill / add_stock_entry"]

    CUST & OWN --> LLM["🤖 brain._chat_once()<br/>LLM chooses tool + JSON args"]
    LLM -->|"tool_calls"| RUN["⚙️ tools.run(name, args, ctx)"]

    RUN -->|"DB / RAG Read & Write"| DBW["💾 SQLite + rag.py<br/>Returns grounded facts"]
    RUN -->|"External WhatsApp Send<br/>(send_whatsapp / send_bill)"| CONF{"🛡️ _confirm() Gate<br/>Owner voice approval?"}

    CONF -->|"Pending Approval"| ASK["🗣️ Ask owner: 'Bhej doon?'<br/>Stored in tools_ctx['_pending']"]
    CONF -->|"Owner says 'Haan / Yes'<br/>approve_pending()"| WAOUT["📲 Deliver via wa-bridge<br/>or WhatsApp Cloud API"]

    DBW & ASK & WAOUT --> SAN["✨ sanitize_output + fix_gender<br/>→ Sentence-Streamed TTS"]
```

---

### 3. How Automation, Background Worker & Adaptive Learning Work

VoiceFlow AI runs **three coordinated automation loops** inside the single-worker FastAPI lifespan:

```mermaid
flowchart TB
    subgraph Trigger["Domain Triggers & Incoming Events"]
        E1["📞 Call Ended / Missed"]
        E2["💬 Inbound WhatsApp Message"]
        E3["📦 Low Stock / Invoice Event"]
        E4["⏰ Scheduled Follow-up / Reminder"]
    end

    subgraph EventEngine["A. Event & Rule Engine (automation.py)"]
        EMIT["emit_event(event_type, payload, idempotency_key)<br/>Deduplicates & writes to `events` table"]
        EVAL["evaluate_rules_for_event()<br/>Matches active `automation_rules` conditions"]
        ACT["execute_action()<br/>e.g. send_whatsapp auto-message"]
        DLQ["⚠️ automation_dlq<br/>Failed rules logged for retry/inspection"]
        EMIT --> EVAL --> ACT
        EVAL -->|On Exception| DLQ
    end

    subgraph WorkerLoop["B. Background Job Worker (worker.py · 15s Poll)"]
        SW{"Master Switch<br/>automation_enabled() == 'on'?"}
        REC["🔄 Crash Recovery<br/>recover_stuck_jobs (&gt;5 min)"]
        PRV["🧹 Daily Privacy Purge<br/>Redacts expired non-allowed msgs"]
        CLAIM["Atomic Claim (pending job)<br/>• retry_reply (re-checks allowlist!)<br/>• follow_up (delayed WhatsApp)<br/>• reminder (Web Push notification)"]
        SW -->|Paused| WAIT["Skip execution (safe pause)"]
        SW -->|Active| REC --> PRV --> CLAIM
    end

    subgraph LearnSSE["C. Adaptive Learning & Live UI Sync"]
        ADP["🧠 adaptive.py<br/>Extracts Q&A pairs after calls<br/>→ Pending Review in Learning UI"]
        SSE["📡 events.broadcast()<br/>Live SSE stream updates Dashboard & UI"]
    end

    E1 & E2 & E3 --> EMIT
    E2 & E4 --> CLAIM
    E1 --> ADP
    CLAIM & ACT & ADP --> SSE
```

---

### 4. Consented Voice Cloning Pipeline (OmniVoice)

```mermaid
flowchart LR
    U["🎤 Owner in Voice Studio"] -->|"1. Request Challenge<br/>(Rate-limited)"| CH["🔐 Server Issues Random Phrase<br/>+ challenge_id (600s TTL, 1-time)"]
    CH -->|"2. Record 3–12s audio<br/>reading exact phrase"| UP["📤 POST /api/voice/omnivoice<br/>(One-take consent = reference)"]
    UP --> FFM["🎛️ ffmpeg → 16 kHz Mono WAV"]
    FFM --> STT["📝 Local Whisper STT Check<br/>_consent_matches() verifies digits + phrase"]
    STT -->|Mismatch / Replay| REJ["❌ 422 Rejected (Never enrolled)"]
    STT -->|Verified| ENG{"Execution Mode"}
    ENG -->|"OMNIVOICE_KAGGLE_URL set"| KG["🚀 Kaggle T4 GPU Server<br/>(~1-3s inference)"]
    ENG -->|"Local Dev"| CPU["💻 Local CPU PyTorch<br/>(OMNIVOICE_DEVICE=cpu)"]
    KG & CPU --> PRE["🔊 Preview in 600+ Languages<br/>or Revoke / Purge Anytime"]
```

---

## Complete Feature Overview (A to Z)

| Feature | Status | Details |
| :--- | :--- | :--- |
| **WebCall (Live Browser Voice Agent)** | ✅ Live | Real-time WebSocket voice calls with adaptive mic calibration, VAD/RMS gating, barge-in interruption, sentence-streamed TTS, and call recording/transcripts. |
| **My Assistant (Owner Copilot)** | ✅ Live | PIN-authenticated owner mode (`POST /api/assistant/auth`) with full tool access (stock, bills, bookings, WhatsApp messaging, allowlist control), confirmation gate, and sentence-streamed replies. |
| **Sarvam AI Bulbul v3 TTS** | ✅ Live | Natural Indian voices (`ritu`, `priya`, `neha`, `shreya`, `kavya`, `shubh`, `aditya`, `rohan`, `kabir`) across `hi-IN`, `en-IN`, `mr-IN`, `ta-IN`, `te-IN` with phrase caching and retry logic. |
| **Multi-Provider TTS + Circuit Breaker** | ✅ Live | Supports **Sarvam AI**, **Microsoft Edge TTS**, **Cartesia Sonic**, **NVIDIA Magpie**, and **VoiceStudio (`voice-core`)**, behind a `TTSCircuitBreaker` (5 failures / 30s → 60s text-only mode). |
| **Speech-to-Text (STT)** | ✅ Live | **Groq Whisper (`whisper-large-v3-turbo`)** for fast Hindi/Hinglish/English recognition + automatic fallback to local **`faster-whisper`** with hallucination & language-outlier filtering. |
| **OmniVoice Zero-Shot Voice Cloning** | ✅ Live (Dev) | Clone your voice from a 3–12s server-issued consent recording (Hindi or English). Supports **Kaggle T4 GPU** or **Local CPU**, previewable in 600+ languages with instant **Revoke** & **Purge**. |
| **OpenVoice v2 Local Cloning** | ✅ Live | Free local tone-color conversion (`backend/clones/`) on top of Edge TTS base voices. |
| **WhatsApp Web Bridge (`wa-bridge`)** | ✅ Live | QR-paired `whatsapp-web.js` Puppeteer bridge (no Meta KYC required) with text + voice-note replies, allowlist protection, `STOP` opt-out suppression, and owner notifications. |
| **Event Automation & Job Worker** | ✅ Live | Idempotent `events` + `automation_rules` + Dead-Letter Queue (`automation_dlq`), plus atomic 15s background worker (`retry_reply`, `follow_up`, `reminder`) with dashboard pause toggle. |
| **Business Operations Suite** | ✅ Live | Manage **Agents** (multi-persona + live handoff), **Adaptive Learning**, **Knowledge Base**, **Bookings**, **Stock/Inventory**, **Bills/Invoices**, **Contacts CRM**, **Campaigns**, and **Analytics**. |
| **Security & Auth Hardening** | ✅ Live | Argon2id owner passphrase, HMAC-signed `HttpOnly` cookies (`vf_session`), `X-CSRF-Token` (`vf_csrf`), single-use WS tickets, rate limits, outbound policy wrapper (`ALLOW_EXTERNAL_*`), and production fail-fast guards. |

---

## Complete Setup Guide (A to Z)

### Prerequisites

- **Python 3.11+**
- **Node.js 18+** & `npm`
- **ffmpeg** (bundled via `imageio-ffmpeg` in Python, or system `ffmpeg`)
- **Docker Desktop** (optional, for containerized production stack)

### 1. Clone & Install Dependencies

```bash
git clone <your-repo-url>
cd voiceflow-hackmatrix
```

**Backend (Python virtual environment):**

```powershell
python -m venv backend/venv
.\backend\venv\Scripts\pip install -r backend/requirements.txt
```

*(Optional, for local OmniVoice CPU cloning):*
```powershell
.\backend\venv\Scripts\pip install -r backend/requirements-omnivoice.txt
```

**Frontend (React + Vite):**

```powershell
npm install
```

**WhatsApp Web Bridge (optional, for WhatsApp automation):**

```powershell
cd wa-bridge
npm install
cd ..
```

### 2. Configure `backend/.env`

Copy `backend/.env.example` to `backend/.env` and set your keys & policy switches:

```env
# --- Security ---
ENV=development
API_TOKEN=change-me-to-a-strong-random-token
ASSISTANT_PIN=12345678

# --- Outbound Policy Gates (OFF by default in code; enable explicitly in .env) ---
ALLOW_EXTERNAL_TTS=true
ALLOW_EXTERNAL_STT=true
ALLOW_EXTERNAL_LLM=true

# --- TTS: Sarvam AI Bulbul v3 (Fluent Hindi / Indian Languages) ---
VOICE_PROVIDER=sarvam
SARVAM_API_KEY=your_sarvam_api_key
VOICE_ID=ritu
VOICE_LANGUAGE=hi

# --- STT & LLM: Groq ---
STT_PROVIDER=auto
GROQ_API_KEY=your_groq_api_key
GROQ_STT_MODEL=whisper-large-v3-turbo
CHAT_BASE_URL=https://api.groq.com/openai/v1
CHAT_API_KEY=your_groq_api_key
CHAT_MODEL=openai/gpt-oss-20b

# --- OmniVoice Cloning (DEV ONLY) ---
ENABLE_OMNIVOICE_PREVIEW=true
# Optional: set OMNIVOICE_KAGGLE_URL=https://<your-ngrok-url> for Kaggle T4 GPU
```

> [!IMPORTANT]
> Never commit `backend/.env`, `API_TOKEN`, `SARVAM_API_KEY`, `GROQ_API_KEY`, customer recordings, or `.db` files. All of these are already listed in `.gitignore`.

### 3. Run Locally (Development)

**Quick start on Windows (starts Backend, Frontend, and WA Bridge):**

```powershell
.\start.ps1
```

Or start each service manually in separate terminals:

```powershell
# Terminal 1: FastAPI Backend (port 8000)
cd backend
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000

# Terminal 2: React Frontend (port 5174, proxies /api -> :8000)
npm run dev

# Terminal 3 (optional): WhatsApp Web Bridge (port 8100)
cd wa-bridge
npm start
```

Open **http://localhost:5174/app** in your browser.
When prompted for the **API Authentication Token**, paste your `API_TOKEN` from `backend/.env` (this exchanges it for an `HttpOnly` session cookie `vf_session` + `vf_csrf` CSRF token).

### 4. Run OmniVoice on Kaggle GPU (Recommended for Fast Cloning)

1. Open a Kaggle notebook with **GPU T4 x2 / P100** enabled and Internet ON.
2. Run [`scripts/kaggle_omnivoice_server.py`](scripts/kaggle_omnivoice_server.py) in Kaggle and expose port `8000` via ngrok/Cloudflare tunnel.
3. Set `OMNIVOICE_KAGGLE_URL=https://<your-tunnel-url>` in `backend/.env` and restart the backend.
4. Open **Voice Studio → OmniVoice cloning** — the badge will display **`Mode: Kaggle GPU`**.

Full guide: [docs/KAGGLE_OMNIVOICE_PIPELINE.md](docs/KAGGLE_OMNIVOICE_PIPELINE.md).

### 5. Run with Docker Compose (Production Stack)

```bash
# 1. Build frontend production assets for Caddy
npm run build

# 2. Configure root .env (ENV=production, API_TOKEN, BRIDGE_SECRET, etc.)
cp .env.example .env

# 3. Build and start all containers (backend, wa-bridge, voice-core, postgres, caddy)
docker compose up -d --build
```

Access the production dashboard at **http://localhost** (or your configured HTTPS `DOMAIN`).

---

## Run & Access Every Service 100% Free (₹0 Stack)

You can run **every single feature** of VoiceFlow AI without paying a rupee or entering a credit card. Pick either the **Zero-API Local Mode** or the **Free Cloud Tier Mode**:

### Service-by-Service Free Breakdown

| Service | 100% Free Provider | Cost & Limits | How to Enable in `backend/.env` |
| :--- | :--- | :--- | :--- |
| **LLM (Brain & Tools)** | **Ollama** (local) *or* **Groq Free Tier** / **NVIDIA NIM** | ₹0 (Ollama unlimited offline; Groq free tier requires no card) | Local: `ALLOW_EXTERNAL_LLM=false` + `ollama serve`<br/>Free Cloud: `ALLOW_EXTERNAL_LLM=true` + `GROQ_API_KEY=...` |
| **Speech-to-Text (STT)** | **`faster-whisper`** (local CPU) *or* **Groq Whisper** | ₹0 (local CPU unlimited; Groq `whisper-large-v3-turbo` free tier) | Local: `STT_PROVIDER=local`, `WHISPER_MODEL=base`<br/>Free Cloud: `STT_PROVIDER=auto`, `ALLOW_EXTERNAL_STT=true` |
| **Text-to-Speech (TTS)** | **Microsoft Edge TTS** *or* **Sarvam AI** (free credits) | ₹0 (Edge TTS has **no key & unlimited quota**; Sarvam gives free credits on signup) | Unlimited Free: `VOICE_PROVIDER=edge`, `ALLOW_EXTERNAL_TTS=true`<br/>Fluent Hindi: `VOICE_PROVIDER=sarvam`, `SARVAM_API_KEY=...` |
| **Voice Cloning** | **OmniVoice on Kaggle T4 GPU** *or* **Local CPU** / **OpenVoice v2** | ₹0 (Kaggle gives **30 hrs/week free GPU**; Local CPU & OpenVoice are completely free) | `ENABLE_OMNIVOICE_PREVIEW=true` + optional `OMNIVOICE_KAGGLE_URL=...` |
| **WhatsApp Automation** | **`wa-bridge`** (WhatsApp Web Puppeteer) | ₹0 (no Meta Business API fee or KYC; use a spare SIM) | `WHATSAPP_PROVIDER=web`, `WA_BRIDGE_URL=http://127.0.0.1:8100` |
| **Database & Dashboard** | **SQLite WAL** + **React PWA** | ₹0 (self-hosted, zero SaaS database fees) | Built-in (`DATABASE_PATH=voiceflow.db`) |
| **Public Hosting & HTTPS** | **DuckDNS** + **Caddy** + Free Pilot VPS / **ngrok** | ₹0 (Caddy auto-HTTPS + DuckDNS free subdomain; see [FREE_HOSTING_PLAN.md](docs/FREE_HOSTING_PLAN.md)) | Use `compose.pilot.yml` + `Caddyfile` |

### Zero-Key Offline/Local `.env` Example (No API Keys Needed at All)

```env
ENV=development
API_TOKEN=my-local-secret-token

# Local LLM via Ollama (install from ollama.com, then run: ollama pull mistral)
ALLOW_EXTERNAL_LLM=false
CHAT_BASE_URL=http://127.0.0.1:11434/v1
CHAT_MODEL=mistral

# Local CPU Speech-to-Text
ALLOW_EXTERNAL_STT=false
STT_PROVIDER=local
WHISPER_MODEL=base

# Unlimited Free Indian Neural Voices (Edge TTS — no API key required)
ALLOW_EXTERNAL_TTS=true
VOICE_PROVIDER=edge
VOICE_ID=hi-IN-SwaraNeural

# Free Consented Voice Cloning
ENABLE_OMNIVOICE_PREVIEW=true

# Free WhatsApp Web Automation
WHATSAPP_PROVIDER=web
WA_BRIDGE_URL=http://127.0.0.1:8100
```

---

## Testing & Verification

```powershell
# Backend tests
cd backend
.\venv\Scripts\python.exe -m pytest -q

# Frontend secret scan + production build
cd ..
npm run build

# Health self-check (stt, tts, ffmpeg, llm, whatsapp)
curl http://127.0.0.1:8000/health
```

---

## Project Layout

```text
voiceflow-hackmatrix/
├── src/                        React 19 + Vite + Tailwind CSS dashboard & PWA
│   ├── pages/                  Dashboard, WebCall, VoiceStudio, OmniVoiceClones, WhatsApp, Calls, Stock, Bills, Bookings, Agents, Analytics, Learning, ModelHub
│   ├── api.js                  Session + CSRF-aware fetch helper & useApi hook
│   └── events.js               Live SSE client
├── backend/                    FastAPI backend
│   ├── main.py                 API routes, auth cookies, startup self-check
│   ├── auth.py                 Argon2id passphrase, HMAC sessions, CSRF middleware, signed media URLs
│   ├── brain.py                STT (Groq + faster-whisper), LLM, tool calling, language detection
│   ├── tools.py                Customer + Owner Copilot tools & confirmation gate
│   ├── automation.py           Idempotent events, rules engine & dead-letter queue (DLQ)
│   ├── worker.py               Single-worker 15s poller (retry_reply, follow_up, reminder, privacy purge)
│   ├── adaptive.py             Post-call Q&A extraction for owner approval
│   ├── voice.py                TTS router (Sarvam Bulbul v3, Edge, Cartesia, Magpie, Studio, Clones)
│   ├── webcall.py              WebSocket call session, sentence-streaming, barge-in, My Assistant
│   ├── webcall_gate.py         Single-use WS tickets, rate limits, daily call budgets
│   ├── omnivoice_preview.py    Consented OmniVoice cloning (challenge nonce, STT check, Kaggle/CPU, revoke/purge)
│   ├── cloning.py              Local OpenVoice v2 tone conversion
│   ├── whatsapp.py             Provider-agnostic WhatsApp automation + allowlist + STOP opt-out
│   └── db.py                   SQLite WAL persistence
├── voice-core/                 Standalone ASR/TTS/VoiceStudio microservice + Postgres
├── wa-bridge/                  Node.js Puppeteer WhatsApp Web bridge
├── scripts/                    Kaggle OmniVoice GPU server & accent evaluation harness
├── docs/                       Architecture, setup, audit findings, and media assets
└── docker-compose.yml          Production stack with Caddy HTTPS reverse proxy
```

---

## Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| **`Missing or invalid CSRF token`** | Stale cookie or raw `fetch` missing `X-CSRF-Token` | Refresh the page or sign in again via the **Token** button in the sidebar. |
| **`Voice temporarily offline (text-only mode)`** | `VOICE_PROVIDER` unset, `ALLOW_EXTERNAL_TTS=false`, or TTS circuit breaker tripped | Set `VOICE_PROVIDER=sarvam` (or `edge`), `ALLOW_EXTERNAL_TTS=true` in `backend/.env`, then restart backend. |
| **WebCall replies `"Awaaz saaf nahi aayi"` even when speaking clearly** | `ALLOW_EXTERNAL_STT=false` forcing weak local `base` Whisper or backend not restarted | Set `ALLOW_EXTERNAL_STT=true` and `GROQ_API_KEY` in `backend/.env` and restart the backend. |
| **`Hamara automated assistant abhi maintenance mein hai`** | `ALLOW_EXTERNAL_LLM=false` or invalid `CHAT_API_KEY` | Set `ALLOW_EXTERNAL_LLM=true` and valid `CHAT_API_KEY` / `CHAT_BASE_URL` in `backend/.env` (or start Ollama). |
| **OmniVoice returns `recording must contain consent phrase`** | Background noise, too quiet mic, or expired 600s challenge | Click **Retry** for a fresh challenge phrase, speak clearly near the mic, and upload within 10 minutes. |

---

## Documentation Index

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — Module-by-module system architecture
- **[docs/SETUP.md](docs/SETUP.md)** — Detailed environment & onboarding guide
- **[docs/OMNIVOICE_CLONING.md](docs/OMNIVOICE_CLONING.md)** — OmniVoice consent & security design
- **[docs/KAGGLE_OMNIVOICE_PIPELINE.md](docs/KAGGLE_OMNIVOICE_PIPELINE.md)** — Kaggle T4 GPU server setup
- **[docs/WHATSAPP_SETUP.md](docs/WHATSAPP_SETUP.md)** — WhatsApp Web Bridge setup
- **[docs/FREE_HOSTING_PLAN.md](docs/FREE_HOSTING_PLAN.md)** — ₹0 pilot cloud hosting plan
- **[docs/LICENSES.md](docs/LICENSES.md)** — Model & dependency license compliance
