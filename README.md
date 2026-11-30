# VoiceFlow AI

**Your voice. Your accent. Answering every customer.**

A self-hosted, multilingual AI voice & WhatsApp reception platform for Indian small businesses. It answers live browser voice calls and WhatsApp messages/voice notes 24/7 in **Hindi, Hinglish, English, Marathi, Tamil, Telugu**, and more — with fluent Indian neural voices (**Sarvam AI Bulbul v3**), consented **Zero-Shot Voice Cloning (OmniVoice)**, an **Owner Copilot ("My Assistant")**, and a full **Business Operations Dashboard**.

**Team — Voice Flow** · Abhinav Cheepa (Lead) · Raghav Goyal

---

## Live Audio Demo & Screenshots

### Hear VoiceFlow AI (Sarvam Bulbul v3 — Hindi/Hinglish)

- 🔊 **Playable Demo Video + Audio:** [docs/media/demo-hindi-greeting.mp4](docs/media/demo-hindi-greeting.mp4)
- 🎵 **Raw MP3 Audio Clip:** [docs/media/demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3)

<audio controls src="docs/media/demo-hindi-greeting.mp3"></audio>

> [!TIP]
> Click **[demo-hindi-greeting.mp4](docs/media/demo-hindi-greeting.mp4)** or **[demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3)** above to listen to Drishty's fluent Hindi greeting synthesized by Sarvam Bulbul v3 (`ritu`).

### Application Screenshots

| Dashboard & Live Operations | WebCall (Drishty & My Assistant) |
| :---: | :---: |
| ![VoiceFlow Dashboard](docs/media/dashboard.png) | ![WebCall Interface](docs/media/webcall.png) |

| Voice Studio (Sarvam Bulbul v3 + Tuning) | OmniVoice Cloning (Consented) |
| :---: | :---: |
| ![Voice Studio](docs/media/voice-studio.png) | ![OmniVoice Cloning](docs/media/omnivoice-cloning.png) |

| Analytics & Agent Performance | Voice-Managed Stock & Inventory |
| :---: | :---: |
| ![Analytics](docs/media/analytics.png) | ![Stock Management](docs/media/stock.png) |

---

## Complete Feature Overview (A to Z)

| Feature | Status | Details |
| :--- | :--- | :--- |
| **WebCall (Live Browser Voice Agent)** | ✅ Live | Real-time WebSocket voice calls with adaptive mic calibration, VAD/RMS gating, barge-in interruption, sentence-streamed TTS, and call recording/transcripts. |
| **My Assistant (Owner Copilot)** | ✅ Live | PIN-authenticated owner mode (`POST /api/assistant/auth`) with full tool access (check/update stock, generate bills, manage bookings, send WhatsApp messages, manage allowlist) and sentence-streamed replies. |
| **Sarvam AI Bulbul v3 TTS** | ✅ Live | Natural Indian voices (`ritu`, `priya`, `neha`, `shreya`, `kavya`, `shubh`, `aditya`, `rohan`, `kabir`) across `hi-IN`, `en-IN`, `mr-IN`, `ta-IN`, `te-IN` with phrase caching and retry logic. |
| **Fallback & Multi-Provider TTS** | ✅ Live | Supports **Sarvam AI**, **Microsoft Edge TTS**, **Cartesia Sonic**, **NVIDIA Magpie**, and **VoiceStudio (`voice-core`)**, behind a unified `TTSCircuitBreaker` (5 failures / 30s -> 60s text-only fallback). |
| **Speech-to-Text (STT)** | ✅ Live | **Groq Whisper (`whisper-large-v3-turbo`)** for ultra-fast Hindi/Hinglish/English recognition + automatic fallback to local **`faster-whisper`** (`voice-core` or in-process) with hallucination & language-outlier filtering. |
| **OmniVoice Zero-Shot Voice Cloning** | ✅ Live (Dev) | Clone your own voice from a 3–12s server-issued consent recording (Hindi or English). Supports **Kaggle T4 GPU** (via ngrok/tunnel) or **Local CPU**, previewable in 600+ languages with instant **Revoke** & **Purge**. |
| **OpenVoice v2 Local Cloning** | ✅ Live | Free local tone-color conversion (`backend/clones/`) on top of Edge TTS base voices. |
| **WhatsApp Web Bridge (`wa-bridge`)** | ✅ Live | QR-paired `whatsapp-web.js` Puppeteer bridge (no Meta KYC required) with text + voice-note replies, allowlist protection, `STOP` opt-out suppression, and owner alerts. |
| **Business Operations Suite** | ✅ Live | Manage **Agents** (multi-persona + handoff), **Knowledge Base**, **Bookings**, **Stock/Inventory**, **Bills/Invoices**, **Contacts CRM**, **Campaigns**, and **Analytics**. |
| **Security & Auth Hardening** | ✅ Live | Argon2id owner passphrase, HMAC-signed `HttpOnly` session cookies (`vf_session`), `X-CSRF-Token` (`vf_csrf`), single-use WebSocket tickets, per-IP rate limiting, outbound URL policy wrapper (`ALLOW_EXTERNAL_*`), and production fail-fast guards. |

---

## How Voice Cloning Works (OmniVoice + DPDP Consent)

VoiceFlow AI implements a strict **consent-bound voice cloning pipeline** (`backend/omnivoice_preview.py` + `src/pages/OmniVoiceClones.jsx`):

1. **Non-Commercial Dev Guard**: OmniVoice weights (`CC-BY-NC`) are strictly gated behind `ENABLE_OMNIVOICE_PREVIEW=true` and **refuse to mount in production** (`ENV=production`), enforced by `validate_production_omnivoice_guard()`.
2. **Server-Issued Random Challenge Phrase**:
   - When you open **Voice Studio → OmniVoice cloning**, the backend issues a cryptographically random 3-digit challenge phrase (in Hindi or English) with a unique `challenge_id`, `600s` TTL, and per-IP/tenant rate limiting (`_check_challenge_rate_limit`).
   - Example (Hindi): *"यह मेरी आवाज़ है और इस परीक्षण के लिए मेरी अनुमति है कोड पांच पांच आठ"*
3. **One-Take Consent = Reference Audio Binding**:
   - You record (or upload a 3–12s clip of) yourself speaking that exact phrase.
   - Separate reference audio uploads are rejected (`422`), ensuring the consent recording **is** the voice reference.
4. **Local STT Verification**:
   - The recording is normalized to 16 kHz mono WAV via `ffmpeg` and transcribed locally (`_transcribe_consent_local`).
   - `_consent_matches()` verifies both the random spoken digits and >=50% phrase token overlap before enrolling the voice, then consumes the one-time `challenge_id` (preventing replay attacks).
5. **Dual Execution Modes (Kaggle GPU or Local CPU)**:
   - **Kaggle GPU Mode (`OMNIVOICE_KAGGLE_URL`)**: Forwards synthesis to your Kaggle T4 notebook (`scripts/kaggle_omnivoice_server.py`) for fast GPU inference (~1–3s per clip). See [docs/KAGGLE_OMNIVOICE_PIPELINE.md](docs/KAGGLE_OMNIVOICE_PIPELINE.md).
   - **Local CPU Mode**: Runs OmniVoice directly on your machine using PyTorch CPU when no Kaggle tunnel URL is set.
6. **Preview, Revoke, and Purge Lifecycle**:
   - Preview your cloned voice across **600+ languages** (searchable in the UI).
   - **Revoke**: Immediately deletes the reference audio/prompt and blocks further synthesis (`403`).
   - **Delete / Purge**: Permanently removes all stored artifacts for that voice ID.

---

## System Architecture

```mermaid
flowchart LR
    U1["🌐 Browser (React + Vite PWA)"]
    U2["💬 WhatsApp (wa-bridge / Puppeteer)"]
    U3["📞 Telephony (Vapi / Asterisk ARI)"]

    API["⚡ FastAPI Backend (:8000)<br/>auth · brain · voice · webcall · db"]
    VC["🎙️ voice-core (:8001)<br/>faster-whisper · Chatterbox/Studio"]
    KG["🚀 Kaggle GPU / Local CPU<br/>OmniVoice Cloning"]

    STT["Groq Whisper<br/>whisper-large-v3-turbo"]
    LLM["Groq / NVIDIA NIM / Ollama<br/>LLM + Tool Calling"]
    TTS["Sarvam AI Bulbul v3<br/>Edge / Cartesia / Magpie"]
    DB[("SQLite WAL + Recordings")]

    U1 <-->|REST + SSE + WS| API
    U2 <-->|X-Bridge-Token| API
    U3 <-->|Webhook / ARI| API
    API <--> DB
    API --> STT
    API --> LLM
    API --> TTS
    API -.-> VC
    API -.-> KG
```

**Core Pipeline:**
`Audio In -> VAD/RMS Loudness Gate -> STT (Groq / faster-whisper) -> LLM + Business Tools -> Speech Sanitizer -> Sentence-Streamed TTS (Sarvam / Clone / Edge) -> Audio Out`

---

## Complete Setup Guide (A to Z)

### Prerequisites

- **Python 3.11+**
- **Node.js 18+** & `npm`
- **ffmpeg** (bundled automatically via `imageio-ffmpeg` in Python, or system `ffmpeg`)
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

If you want to run VoiceFlow on your own PC with **zero paid APIs and zero accounts** (just Ollama + Edge TTS + local Whisper + local OmniVoice):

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

### Backend Tests

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest -q
```

### Frontend Secret Scan & Production Build

```powershell
npm run build
```

*(Runs `node --test src/test_no_vite_secret.mjs` to ensure zero secrets leak into `dist/`, followed by `vite build`.)*

### Health Check

```powershell
curl http://127.0.0.1:8000/health
```

Verify `self_check` reports `ok` for `stt`, `tts`, `ffmpeg`, and `llm`.

---

## Project Layout

```text
voiceflow-hackmatrix/
├── src/                        React 19 + Vite + Tailwind CSS dashboard & PWA
│   ├── pages/                  Dashboard, WebCall, VoiceStudio, OmniVoiceClones, WhatsApp, Calls, Stock, Bills, Bookings, Agents, Analytics, ModelHub
│   ├── api.js                  Session + CSRF-aware fetch helper & useApi hook
│   └── events.js               Live SSE client
├── backend/                    FastAPI backend
│   ├── main.py                 API routes, auth cookies, startup self-check
│   ├── auth.py                 Argon2id passphrase, HMAC sessions, CSRF middleware, signed media URLs
│   ├── brain.py                STT (Groq + faster-whisper), LLM, tool calling, language detection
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
| **`Voice temporarily offline (text-only mode)`** | `VOICE_PROVIDER` unset, `ALLOW_EXTERNAL_TTS=false`, or TTS circuit breaker tripped | Set `VOICE_PROVIDER=sarvam`, `ALLOW_EXTERNAL_TTS=true`, and `SARVAM_API_KEY` in `backend/.env`, then restart backend. |
| **WebCall replies `"Awaaz saaf nahi aayi"` even when speaking clearly** | `ALLOW_EXTERNAL_STT=false` forcing weak local `base` Whisper or backend not restarted | Set `ALLOW_EXTERNAL_STT=true` and `GROQ_API_KEY` in `backend/.env` and restart the backend. |
| **`Hamara automated assistant abhi maintenance mein hai`** | `ALLOW_EXTERNAL_LLM=false` or invalid `CHAT_API_KEY` | Set `ALLOW_EXTERNAL_LLM=true` and valid `CHAT_API_KEY` / `CHAT_BASE_URL` in `backend/.env`. |
| **OmniVoice returns `recording must contain consent phrase`** | Background noise, too quiet mic, or expired 600s challenge | Click **Retry** for a fresh challenge phrase, speak clearly near the mic, and upload within 10 minutes. |

---

## Documentation Index

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — Module-by-module system architecture
- **[docs/SETUP.md](docs/SETUP.md)** — Detailed environment & onboarding guide
- **[docs/OMNIVOICE_CLONING.md](docs/OMNIVOICE_CLONING.md)** — OmniVoice consent & security design
- **[docs/KAGGLE_OMNIVOICE_PIPELINE.md](docs/KAGGLE_OMNIVOICE_PIPELINE.md)** — Kaggle T4 GPU server setup
- **[docs/WHATSAPP_SETUP.md](docs/WHATSAPP_SETUP.md)** — WhatsApp Web Bridge setup
- **[docs/LICENSES.md](docs/LICENSES.md)** — Model & dependency license compliance
