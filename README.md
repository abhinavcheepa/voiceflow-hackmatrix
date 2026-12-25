<p align="center">
  <img src="docs/media/voiceguru_logo.jpg" alt="VoiceGuru AI Logo" width="140" />
</p>

<h1 align="center">VoiceGuru AI</h1>

<p align="center">
  <strong>Your voice. Your accent. Answering every customer.</strong><br/>
  Self-hosted, multilingual AI voice &amp; WhatsApp reception platform for Indian SMBs — with <strong>Sarvam AI Bulbul v3</strong> Hindi/Indic voices, consented <strong>OmniVoice Zero-Shot Voice Cloning</strong>, an <strong>Owner Copilot ("My Assistant")</strong>, and event-driven business automation.
</p>

<p align="center">
  <strong>Team — Voice Guru</strong> · Abhinav Cheepa (Lead) · Raghav Goyal
</p>

---

## Live Audio Recording & Application Showcase

### Hear VoiceGuru AI Speak (Sarvam AI Bulbul v3 — `ritu`)

- 🎬 **Playable Demo Recording (MP4 Video + Audio):** [docs/media/demo-hindi-greeting.mp4](docs/media/demo-hindi-greeting.mp4)
- 🎵 **Direct Audio Clip (MP3):** [docs/media/demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3)

<audio controls src="docs/media/demo-hindi-greeting.mp3"></audio>

> [!TIP]
> Click **[demo-hindi-greeting.mp4](docs/media/demo-hindi-greeting.mp4)** or **[demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3)** to hear Drishty's natural Hindi greeting generated live by Sarvam Bulbul v3.

### Dashboard & Product Screenshots

| Landing Page | Live Operations Dashboard |
| :---: | :---: |
| ![Landing Page](docs/media/landing.png) | ![VoiceGuru Dashboard](docs/media/dashboard.png) |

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
        STT["🗣️ Speech-to-Text<br/>Groq Whisper / Sarvam Saaras / faster-whisper / VoiceStudio"]
        LLM["🤖 LLM & Failover<br/>Groq / NVIDIA NIM / Local Ollama"]
        TTS["🔊 Text-to-Speech<br/>Edge / Sarvam Bulbul v3 / Cartesia / Magpie / VoiceStudio"]
        GPU["🚀 Voice Cloning<br/>OpenVoice v2 (local) & OmniVoice (Kaggle GPU / local CPU)"]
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
    CTX -->|"Customer Call<br/>owner = False"| CUST["👤 Customer Schemas<br/>• search_knowledge (KB + RAG)<br/>• book_appointment<br/>• escalate_to_human<br/>• check_stock<br/>• transfer_to_agent (if squad)"]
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

VoiceGuru AI runs **three coordinated automation loops** inside the single-worker FastAPI lifespan:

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
| **Speech-to-Text (STT)** | ✅ Live | **Groq Whisper**, **Sarvam STT (`saaras:v4`)**, **local `faster-whisper`**, and **VoiceStudio ASR**, routed via `provider_router` within `STT_TOTAL_BUDGET_SECONDS`. |
| **OmniVoice Zero-Shot Voice Cloning** | ✅ Live (Dev) | Consent-verified cloning from a 3–12s recording (**Kaggle T4 GPU** or **local CPU**). Used directly in **WhatsApp voice replies** (bypasses `voice-core`, MP3-encoded) and **gated on live calls** (`omni_live_calls`, disabled above 3s/sentence median latency). |
| **OpenVoice v2 Local Cloning** | ✅ Live | Local tone-color conversion (`backend/clones/`, `clone:<id>`) layered onto Edge base audio for WebCall and WhatsApp voice replies (`ALLOW_EXTERNAL_TTS` required). |
| **WhatsApp Web Bridge (`wa-bridge`)** | ✅ Live | QR-paired `whatsapp-web.js` Puppeteer bridge (no Meta KYC required) with text + voice-note replies, allowlist protection, `STOP` opt-out suppression, and owner notifications. |
| **WhatsApp Inbox (Dashboard)** | ✅ Live | WhatsApp-style inbox on the dashboard **WhatsApp** page: searchable chat list, open a chat to read its messages, "Adapt to my tone" per-contact style, and a per-contact **auto-reply** toggle (adds/removes the number from the allowlist). One-tap **Logout / unlink** (`POST /api/whatsapp/logout`), **delete a message** (`DELETE /api/conversations/{id}/messages/{id}`) and **delete a whole chat** (`DELETE /api/conversations/{id}`). On phones it uses a **list-first layout** — the chat list is the first screen, tap a contact to open the thread, and a back button returns to the list. The SPA shell (`index.html`) is served with `Cache-Control: no-cache` so dashboard updates appear on a normal refresh. |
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
# Keep ENV=development for local dev only; ENV defaults to production if unset, and production must NOT use ENV=development.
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

## Speech, Cloning & Routing Matrix

### Supported Providers

| Category | Provider | Where It Is Used & Key Requirements |
| :--- | :--- | :--- |
| **TTS** | **Edge** (`edge`) | Multilingual Indian & English synthesis; no API key required (`ALLOW_EXTERNAL_TTS=true`). |
| **TTS** | **Sarvam TTS** (`sarvam`) | Bulbul v3 Indic & English voices; requires `SARVAM_API_KEY`. |
| **TTS** | **Cartesia** (`cartesia`) | Cartesia Sonic streaming TTS; requires `CARTESIA_API_KEY`. |
| **TTS** | **Magpie** (`magpie`) | NVIDIA NVCF Multilingual TTS; requires `NVIDIA_ENABLED=1` and `NVIDIA_KEY_TTS`. |
| **TTS** | **VoiceStudio** (`voicestudio`) | Local/companion studio speech service (`VOICESTUDIO_URL`); skips automatic fallback router. |
| **STT** | **Groq** (`groq`) | Hosted `whisper-large-v3-turbo`; requires `GROQ_API_KEY` + `ALLOW_EXTERNAL_STT=true`. |
| **STT** | **local faster-whisper** (`local`) | On-device CPU transcription (`faster-whisper-base-int8`, ~3.5s/turn on CPU); no API key. |
| **STT** | **Sarvam STT** (`sarvam-stt`) | Sarvam AI `saaras:v4` REST API (`/speech-to-text`); requires `SARVAM_API_KEY` + `ALLOW_EXTERNAL_STT=true`. |
| **STT** | **VoiceStudio** (`voicestudio-asr`) | Local/companion studio transcription service (`VOICESTUDIO_URL`); single-attempt primary mode. |
| **Clone** | **OpenVoice** (`clone:<id>`) | Tone-color conversion on top of Edge TTS; used across **WebCall** and **WhatsApp voice replies** (respects `CLONE_TIMEOUT_SECONDS` & `ALLOW_EXTERNAL_TTS`). |
| **Clone** | **OmniVoice** (`omni:<tenant>:<uuid>`) | Consented dev-only cloning (`CC-BY-NC`, blocked in production). Used in **WhatsApp voice replies** (MP3) and **gated in live calls** (`omni_live_calls == "1"` and `<= 3000 ms` benchmark median; `OMNIVOICE_TIMEOUT_SECONDS`). |

### Routing Modes & Live Call Stats

- **Real Stats Recording**: Every actual TTS synthesis and STT transcription call records outcome (`ok`), latency (`ms`), language, and short exception class to `provider_stats` (7-day retention; spoken text and audio are never stored). Model Hub cards show live `median` / `p95` / success rate / sample count `n` alongside `indicative` reference baselines.
- **Routing Modes** (`GET`/`PUT /api/models/routing` or `ROUTING_MODE`):
  - **`manual`**: Selected primary provider first, then configured fallbacks matching the turn's language and external policy.
  - **`fastest`**: Orders configured language-capable providers by ascending 7-day `median_ms` (requires `n >= 5`).
  - **`accurate`**: Orders by ascending round-trip intelligibility WER from the latest `/api/models/benchmark` run (`benchmark:latest`).
  - **`balanced`**: Combined score `0.5 * normalized(median_ms) + 0.5 * normalized(WER)` across providers with both `n >= 5` and benchmark WER.
  - If no provider qualifies in automatic modes, the router uses `manual` ordering (`note: "no data yet"`).
- **Safe Fallback Rules**: Fallbacks run within `TTS_TOTAL_BUDGET_SECONDS` (default `10s`) / `STT_TOTAL_BUDGET_SECONDS` (default `6s`), swap to the target provider's own default voice ID (`_default_voice_for`), and STT never falls back on a valid `'silence'` detection.

---

## Licensing and cost notes

- **Edge TTS** (`edge`) calls Microsoft's unofficial public speech endpoint. It needs no key for development testing, but has **no SLA and no commercial licence guarantee** — do not represent it as commercially licensed.
- **Sarvam AI** (`sarvam` & `sarvam-stt`) uses paid pay-as-you-go APIs (`SARVAM_API_KEY`). Before selling or redistributing Sarvam-generated or cloned customer audio commercially, perform a **commercial-licensing check** against Sarvam's terms.
- **Provider Pricing Changes**: VoiceGuru never hardcodes live vendor tariffs in code or UI. Check each vendor's official pricing page before production budgeting:
  - Sarvam AI: [sarvam.ai/api-pricing](https://www.sarvam.ai/api-pricing)
  - Cartesia AI: [cartesia.ai/pricing](https://cartesia.ai/pricing)
  - Groq Cloud: [console.groq.com](https://console.groq.com)
  - NVIDIA NIM / NVCF: [build.nvidia.com](https://build.nvidia.com)
- **OmniVoice (`CC-BY-NC`)**: Non-commercial weights (`ENABLE_OMNIVOICE_PREVIEW=true` is blocked in `ENV=production` at startup).

---

## Optional services

Configure optional features in `backend/.env` and verify readiness via `GET /health`:

| Service | Exact Enable Steps | Verification Field |
| :--- | :--- | :--- |
| **Vapi (Hosted Telephony)** | Set `VAPI_PRIVATE_KEY`, `VAPI_WEBHOOK_SECRET`, `PUBLIC_URL` (public HTTPS URL), and `ALLOW_EXTERNAL_TELEPHONY=true` in `backend/.env`. Point your Vapi assistant webhook URL to `<PUBLIC_URL>/api/vapi/webhook`. | `GET /health` → `"vapi": true` |
| **Web Push (VAPID)** | Run `cd backend && python -m push generate-keys`, then set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_CONTACT=mailto:...` in `backend/.env`. | `GET /health` → `"push": true` |
| **Owner Assistant (`ASSISTANT_PIN`)** | Set `ASSISTANT_PIN` (8+ characters, non-default) in `backend/.env` for remote Wi-Fi access to **My Assistant**. Frontend exchanges the PIN at `POST /api/assistant/auth`. | `POST /api/assistant/auth` (returns session token; intentionally omitted from unauthenticated `/health`) |
| **Asterisk PBX (Self-Hosted)** | Configure Asterisk on Linux (`asterisk/`) and set `ASTERISK_ARI_URL`, `ASTERISK_ARI_USERNAME`, `ASTERISK_ARI_PASSWORD`, and `ASTERISK_ARI_APP` in `backend/.env`. | `GET /health` → `"asterisk": true` |
| **WhatsApp Web Bridge (`wa-bridge`)** | Use a **dedicated SIM** (WhatsApp Web automation is outside Meta's official Cloud API Terms and carries ban risk). Set `WHATSAPP_PROVIDER=web`, `WA_BRIDGE_URL=http://127.0.0.1:8100`, and matching `WA_BRIDGE_TOKEN` (`BRIDGE_TOKEN` in `wa-bridge`), then run `cd wa-bridge && npm install && npm start` and scan the QR code. | `GET /health` → `"whatsapp": true` |

---

## Local & Zero-Card Setup Modes

You can develop and run VoiceGuru AI using **local open-source compute** (Ollama, `faster-whisper`, OpenVoice v2, SQLite WAL) alongside **third-party developer/trial tiers** or **paid pay-as-you-go APIs** depending on your requirements:

### Service-by-Service Breakdown

| Service | Local / Open-Source Option | Hosted Cloud Option | How to Configure in `backend/.env` |
| :--- | :--- | :--- | :--- |
| **LLM (Brain & Tools)** | **Ollama** (local compute) | **Groq** / **NVIDIA NIM** (subject to vendor tier limits) | Local: `ALLOW_EXTERNAL_LLM=false` + `ollama serve`<br/>Cloud: `ALLOW_EXTERNAL_LLM=true` + `GROQ_API_KEY=...` |
| **Speech-to-Text (STT)** | **`faster-whisper`** (local CPU, ~3.5s/turn) | **Groq Whisper** / **Sarvam STT** (`saaras:v4`) | Local: `STT_PROVIDER=local`, `WHISPER_MODEL=base`<br/>Cloud: `STT_PROVIDER=auto`, `ALLOW_EXTERNAL_STT=true` |
| **Text-to-Speech (TTS)** | **VoiceStudio** (local companion) | **Edge TTS** (unofficial endpoint, no key) / **Sarvam** / **Cartesia** / **Magpie** | Dev Edge: `VOICE_PROVIDER=edge`, `ALLOW_EXTERNAL_TTS=true`<br/>Sarvam: `VOICE_PROVIDER=sarvam`, `SARVAM_API_KEY=...` |
| **Voice Cloning** | **OpenVoice v2** (local) / **OmniVoice CPU** (~61s/sentence) | **OmniVoice on Kaggle GPU** (subject to Kaggle GPU quota) | `ENABLE_OMNIVOICE_PREVIEW=true` + optional `OMNIVOICE_KAGGLE_URL=...` |
| **WhatsApp Automation** | **`wa-bridge`** (dedicated SIM; ToS ban risk) | **Meta Cloud API** (official KYC required) | `WHATSAPP_PROVIDER=web`, `WA_BRIDGE_URL=http://127.0.0.1:8100` |
| **Database & Dashboard** | **SQLite WAL** + **React PWA** | Docker Compose + Caddy HTTPS (`docs/FREE_HOSTING_PLAN.md`) | Built-in (`DATABASE_PATH=voiceflow.db`) |

### Local-First Development `.env` Example (No Cloud Paid Keys Required)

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

# Unofficial Edge Neural Voices (dev testing only — no commercial licence guarantee)
ALLOW_EXTERNAL_TTS=true
VOICE_PROVIDER=edge
VOICE_ID=hi-IN-SwaraNeural

# Dev-Only Consented OmniVoice Cloning
ENABLE_OMNIVOICE_PREVIEW=true

# WhatsApp Web Automation (dedicated SIM only)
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
