# VoiceFlow AI

**Your voice. Your accent. Answering every customer.**

A self-hosted AI agent for Indian small businesses. It answers calls and
WhatsApp messages 24/7, in whatever language the customer speaks, and logs
every conversation into one dashboard.

**Team — Voice Flow** · Abhinav Cheepa (Lead) · Raghav Goyal

---

## What actually works today

Nothing below is a mock. Every row was measured on a real run.

| Feature | State | Notes |
| ------- | ----- | ----- |
| **Web call** — talk to the agent in the browser | ✅ working | ~4s per turn, end to end |
| **WhatsApp auto-reply** — text and voice notes | ✅ working | via WhatsApp Web, no Meta KYC |
| **Multiple agents** — different personas | ✅ working | picked per call |
| **Voice** — 55 ready voices, 6 Hindi | ✅ working | Cartesia |
| **Contacts / CRM** — auto-built from calls + chats | ✅ working | one timeline per customer |
| **Campaigns** — bulk outbound list | ✅ built | needs telephony to dial |
| **Analytics** — volume, outcomes, per-agent | ✅ working | |
| **Phone calls** — real PSTN | ⚠️ partial | Asterisk answers and logs; live audio is not wired yet |
| **Voice cloning** — the owner's own voice | ✅ working | Free local OpenVoice v2 tone-cloning + Cartesia clone API |

The honest summary: **web call, WhatsApp auto-reply, and voice cloning are demoable right now.** Phone
calls need hardware that isn't set up yet — see [Telephony](#telephony).

---

### Data & Privacy

Understand where audio, transcripts, and customer messages flow:
- **With `GROQ_API_KEY` and `STT_PROVIDER=auto`**: Caller audio recordings and transcribed conversational turns are transmitted to Groq's cloud infrastructure (`api.groq.com`) for speech-to-text and LLM generation.
- **STT Name Hints (`STT_NAME_HINTS=1`)**: When enabled (default on), saved contact names and common business terms are passed as a Whisper prompt hint to improve speech recognition accuracy for the owner assistant. If disabled (`STT_NAME_HINTS=0`), contact names are omitted from the STT provider prompt.
- **With `STT_PROVIDER=local` and a local LLM**: Audio transcription runs strictly on your machine's CPU via `faster-whisper`, and replies are generated on-premise without outbound data transfer.
- **Speech Synthesis (TTS)**: Microsoft Edge TTS (`VOICE_PROVIDER=edge`) connects to Microsoft's cloud endpoints (`speech.platform.bing.com`) to synthesize spoken replies into MP3 audio. Not all data stays local unless a local offline TTS engine is installed.

## Quick start

Requirements: **Node 18+**, **Python 3.10+**.

```bash
git clone <repo-url> && cd voiceflow-ai
```

```bash
python -m venv backend/venv && backend/venv/Scripts/pip install -r backend/requirements.txt
```

```bash
npm install
```

Copy `backend/.env.example` to `backend/.env` and add the two keys under
[API keys](#api-keys). Then, on Windows:

```powershell
.\start.ps1
```

That starts the backend, the dashboard and the WhatsApp bridge, and prints what
is live. Stop everything with `.\start.ps1 -Stop`.

Open **http://localhost:5174/app**.

### First Run: LLM Key & Self-Check

1. **Set your LLM Key in `backend/.env`**:
   - **Groq (Free)**: Sign up at [console.groq.com/keys](https://console.groq.com/keys) and set `GROQ_API_KEY=gsk_...`.
   - **Or NVIDIA NIM (Free)**: Sign up at [build.nvidia.com](https://build.nvidia.com) and set `CHAT_BASE_URL=https://integrate.api.nvidia.com/v1` and `CHAT_API_KEY=nvapi-...`.
   - **Optional NVIDIA Multi-Tier Failover & WhatsApp Vision**:
     - Set `NVIDIA_ENABLED=1` in `backend/.env` to add Nemotron (`nvidia/nemotron-3.5-lightning-30b-a3b`) as a resilient failover provider.
     - Set `WHATSAPP_VISION_ENABLED=1` to allow opt-in WhatsApp image OCR via `deepseek-ai/deepseek-v4.1-flash` (with automated EXIF stripping and 2MB payload capping).
2. **Run the Diagnostic Doctor**:
   Before running a demo, verify all subsystems locally with:
   ```bash
   python backend/doctor.py
   ```
   Every core check (`Network`, `.env`, `LLM`, `STT`, `TTS`, `ffmpeg`, `Web-Call`, `Security`) must report `[ OK ]`.
3. **Verify `/health` Self-Check**:
   Start the backend (`cd backend && uvicorn main:app --port 8000`) and query the health endpoint:
   ```bash
   curl http://127.0.0.1:8000/health
   ```
   Confirm that `self_check` reports status `ok` across all core subsystems.

#### Demo-Day Risks & Contingencies
Before presenting or demonstrating live:
1. **Venue DNS / Internet Outage**: Cloud LLM, Groq STT, and Edge TTS require internet. **Fallback**: Keep your smartphone's 4G/5G mobile hotspot active and ready to switch Wi-Fi networks in seconds.
2. **Edge TTS Online Requirement**: `VOICE_PROVIDER=edge` streams speech audio in real-time from `speech.platform.bing.com`. If the network drops, WebCall falls back to display text and WhatsApp falls back to text replies.
3. **WhatsApp Web Unofficial Ban Risk**: Running automated browser sessions via `whatsapp-web.js` carries risk of number flags or session disconnection. **Always** use a dedicated disposable or business test SIM, never your primary personal phone number.

### Connect WhatsApp (Local Web Bridge)

> [!WARNING]
> **Spare Number Required:** Always use a dedicated business SIM or spare number with WhatsApp Web automation. Do **not** link your primary personal phone number. WhatsApp Web automation drives a browser session and carries a risk of temporary or permanent phone number flags from Meta anti-spam systems.

The web bridge connects WhatsApp Web to the VoiceFlow backend, listening on port **8100** by default.

---

#### Mode A: Docker Compose (Production)
- **Environment variables in root `.env`:**
  - `WHATSAPP_PROVIDER=web`
  - `BRIDGE_SECRET=your_strong_secret_32_chars`
- **Internal container routing (configured in `docker-compose.yml`):**
  - `backend` connects to: `WA_BRIDGE_URL=http://wa-bridge:8100`
  - `wa-bridge` connects to: `BACKEND_URL=http://backend:8000`
- **Run & Link:**
  1. Start the stack: `docker compose up -d`
  2. Open **`http://localhost/app/whatsapp`** (served through Caddy on port 80).
  3. Scan the QR code using WhatsApp on your spare phone (*Settings &rarr; Linked Devices &rarr; Link a Device*) or view the terminal QR code via `docker compose logs -f wa-bridge`.

---

#### Mode B: Local Run without Docker (Development)

Run the three services across separate terminals. Both `backend` and `wa-bridge` load configuration from their respective `.env` files (or environment variables).

##### 1. Environment Configuration

**Backend (`backend/.env`):**
```env
# WhatsApp provider configuration
WHATSAPP_PROVIDER=web
WA_BRIDGE_URL=http://127.0.0.1:8100
BRIDGE_SECRET=your_strong_secret_32_chars

# Auto-reply mode & owner bypass
AUTO_REPLY_MODE=allowlist
OWNER_PHONE=+919999000001
```

**Web Bridge (`wa-bridge/.env`):**
```env
BRIDGE_PORT=8100
BACKEND_URL=http://127.0.0.1:8000
BRIDGE_SECRET=your_strong_secret_32_chars
```

##### 2. Start the Three Terminals

- **Terminal 1: WhatsApp Web Bridge**
  *(If Puppeteer's automatic Chromium download is blocked or fails on your network, use your installed Chrome or Edge)*:
  ```powershell
  # Optional: skip Chromium download if blocked
  $env:PUPPETEER_SKIP_DOWNLOAD = "true"
  cd wa-bridge
  npm install

  # Point to your installed browser (or set PUPPETEER_EXECUTABLE_PATH in wa-bridge/.env)
  $env:PUPPETEER_EXECUTABLE_PATH = "C:\Program Files\Google\Chrome\Application\chrome.exe"
  npm start
  ```
  *(The bridge initializes Chromium/Chrome and listens on port 8100, displaying a terminal QR code if not yet paired).*

- **Terminal 2: FastAPI Backend**
  ```powershell
  cd backend
  uvicorn main:app --port 8000 --reload
  ```
  *(FastAPI loads `backend/.env`, validates `BRIDGE_SECRET`, and listens on `http://127.0.0.1:8000`).*

- **Terminal 3: React Frontend**
  ```powershell
  npm run dev
  ```
  *(Vite development server starts on `http://localhost:5174`).*

##### 3. Link WhatsApp
Open **`http://localhost:5174/app/whatsapp`** in your browser. Verify the bridge status displays `ready` or shows the QR code, then scan the QR code from WhatsApp on your phone (*Settings &rarr; Linked Devices &rarr; Link a Device*).

---

### Production Authentication (Docker & API_TOKEN)

When running in production (`ENV=production` in Docker or root `.env`) with an `API_TOKEN` set:
- **No Secret in Client Builds**: `VITE_*` environment variables are compiled into static client-side JavaScript bundles and must **never** hold confidential API tokens.
- **Client Token Storage**: The dashboard frontend retrieves the authentication token from browser storage via `localStorage.getItem("voiceflow_api_token")`.
- **One-Time Token Setup**:
  1. Open the dashboard at `http://localhost/app` (or `http://localhost:5174/app`).
  2. If the backend returns `401 Unauthorized`, the dashboard automatically opens the **API Authentication Token** modal.
  3. Enter your `API_TOKEN` and click **Save Token** (saved to `localStorage["voiceflow_api_token"]`).
  4. You can also click the **Token** (key icon) button in the sidebar anytime to view, update, or clear the token, or run in the browser console:
     ```javascript
     localStorage.setItem("voiceflow_api_token", "your_api_token_here");
     location.reload();
     ```
  5. Verify no build-time credentials leak into production client assets:
     ```bash
     grep -rn "VITE_API_TOKEN" dist/  # returns 0 occurrences
     ```

---

#### First Live Test Checklist

Once paired, verify the end-to-end flow before enabling broad auto-replies:

1. **Verify Connection Status:**
   - Navigate to `/app/whatsapp` (on `http://localhost:5174/app/whatsapp` for local Vite, or `http://localhost/app/whatsapp` for Docker).
   - Confirm status shows **Provider: web**, **Bridge Reachable: Yes**, and status is **CONNECTED** with your paired phone number.
2. **Test Stranger Protection (Allowlist Enforcement):**
   - From an unallowlisted external phone, send a test message (e.g., *"Hello"*).
   - Check the dashboard: the message appears in the conversation inbox marked with `needs_reply`, and **no automated reply is sent** (LLM is not invoked).
3. **Test Explicit Allowlist Add:**
   - In `/app/whatsapp`, add the test number to the Allowlist (or ask the assistant during an owner voice call: *"Add [number] to allowlist"*).
   - Send another message from the test phone; verify the assistant replies automatically.
4. **Test Opt-Out Suppression (STOP):**
   - From the test phone, reply with **"STOP"** or **"band karo"**.
   - Verify the assistant sends a suppression confirmation, records the opt-out in the database suppression table, and blocks subsequent automated replies.
5. **Test Owner Exemption:**
   - From the number configured in `OWNER_PHONE`, send a message.
   - Verify that `OWNER_PHONE` only skips the allowlist for auto-replies; the allowlist is managed from the dashboard or the voice assistant.

---

### Run with Docker (Production Stack)

> [!CAUTION]
> **Stop local servers first:** Local development processes and Docker containers share the same ports (`8000`, `8100`, `5174/80`). Ensure all local dev processes are stopped before starting Docker (`.\start.ps1 -Stop` on Windows).

#### 1. Build the Frontend
Caddy serves pre-compiled production assets from `./dist`:
```bash
npm run build
```

#### 2. Configure Environment (`.env`)
Create a `.env` file in the repository root (see `.env.example`).

#### 3. Start the Stack
```bash
docker compose up -d --build
```

#### 4. Access URLs & Logs
- **Dashboard:** `http://localhost`
- **WhatsApp Web Bridge:** `http://localhost/app/whatsapp`
- **View Container Logs:**
  ```bash
  docker compose logs -f backend wa-bridge caddy
  ```
- **Stop Stack:**
  ```bash
  docker compose down
  ```

---

## API keys

Two keys get everything working. Both have a free tier that needs no card.

| Key | Where | Used for | Required? |
| --- | ----- | -------- | --------- |
| `GROQ_API_KEY` | [console.groq.com](https://console.groq.com) | Speech-to-text + replies | **Yes** |
| `CARTESIA_API_KEY` | [play.cartesia.ai](https://play.cartesia.ai) | The agent's voice | **Yes** |
| `WHATSAPP_PROVIDER=web` | — | WhatsApp without KYC | for WhatsApp |
| `VAPI_PRIVATE_KEY` | [vapi.ai](https://vapi.ai) | Phone calls, hosted route | optional |
| `ASTERISK_ARI_PASSWORD` | your own Asterisk | Phone calls, self-hosted | optional |

Without Groq the app still starts and falls back to a local Whisper model — no
key, no bill, but roughly 6s per transcription instead of 1.3s.

`backend/.env.example` documents every variable with where to get it.

> A key left **blank** in `.env` is treated as "use the default" — the app
> strips empty values at startup so they can't silently override a default with
> an empty string.

---

## How it fits together

```mermaid
flowchart LR
    C1["📞 Caller"]
    C2["💬 WhatsApp"]
    C3["🌐 Browser"]

    BR["wa-bridge<br/>WhatsApp Web"]
    AST["Asterisk<br/>self-hosted PBX"]
    API["FastAPI backend"]
    UI["React dashboard"]
    DB[("SQLite")]

    G["Groq<br/>Whisper + Llama"]
    CA["Cartesia<br/>voice"]

    C2 <--> BR --> API
    C1 <--> AST --> API
    C3 <--> UI --> API
    API --> G
    API --> CA
    API <--> DB

    style API fill:#2ee6a822,stroke:#2ee6a8
    style DB fill:#ff8a3d22,stroke:#ff8a3d
```

One pipeline serves all three channels:

**audio in → transcribe → agent replies → speak → send back**

Full detail, module by module: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**

---

## Using the dashboard

### Agents
Each agent is a persona: a name, a greeting, a language, and instructions. Put
your real business facts in the instructions — timings, prices, services — and
**also say what the agent does not know**. It then defers instead of inventing.

The agent is told it has no calendar, so it will never claim a slot is free. It
takes the name and time and says it will confirm.

### Web call
Pick an agent, press call, talk. Same pipeline a phone caller gets. The browser
decides when you've stopped speaking and sends that turn.

Includes **Owner Assistant mode** ("Jarvis" mode). For remote access (e.g. from a phone on Wi-Fi), it requires configuring `ASSISTANT_PIN` in `backend/.env` (minimum 8 characters, alphanumeric recommended). The frontend exchanges the PIN via `POST /api/assistant/auth` for an ephemeral session token; raw PIN is never accepted over WebSockets or URLs.

Half-duplex — the agent finishes before it listens again. Interrupting
mid-sentence needs the streaming media loop that isn't built yet.

### WhatsApp
Scan the QR once. After that, messages arrive in the dashboard and the agent
replies on its own — text gets text, a voice note gets a voice note.

Two switches control it:

- **Auto-reply** — the master switch. Off, and messages still arrive and are
  stored; they just don't get answered.
- **Only reply to these numbers** — an allowlist. **Essential if the number
  also carries personal chats**, or the agent will answer your friends.

Each conversation also has its own toggle, for taking one chat over by hand.

### Voice Studio

Open **Voice Studio → Production workspace** for the integrated VoiceStudio editor. VoiceFlow can also use its voice profiles and transcription engine for web calls and WhatsApp. The feature list covers each workspace, its model requirements and local or Docker setup. [VoiceStudio integration](docs/voicestudio-integration.md)
Pick the voice for every call and voice note. 55 voices, filtered to Hindi,
Tamil, Telugu and English. Preview auditions a voice without switching to it.

Includes **Voice Cloning** — record or upload a 30s+ sample of the owner's voice to generate a custom voice clone profile using local OpenVoice v2 tone-conversion (completely free, zero API charges) or Cartesia. The agent speaks in the owner's exact voice across web calls and WhatsApp voice notes.

Also where you describe the **writing style** for WhatsApp text replies.

### Contacts, Campaigns, Analytics
Contacts build themselves from calls and messages, with both channels merged
into one timeline. Campaigns take a pasted list of numbers and dial them one at
a time. Analytics covers volume, outcomes and per-agent breakdown.

---

## Telephony

Asterisk is free. Reaching the phone network is not. The options, honestly:

| Route | Cost | State |
| ----- | ---- | ----- |
| **Android + Bluetooth** — your SIM in an old phone | ₹0, incoming is free in India | configs + installer ready, needs a Linux box |
| **SIP trunk** (Exotel, Plivo) | ~₹500–1500/mo + per minute | needs business KYC |
| **USB GSM dongle** | ₹8k–25k hardware | `chan_dongle` is largely unmaintained |
| **Vapi** | per minute, USD | fastest to demo, US numbers |

**Asterisk needs Linux.** Not Windows, not macOS — `chan_mobile` depends on
BlueZ, which is Linux-only. WSL2 has no Bluetooth passthrough either.

Guides: [GSM-GATEWAY.md](docs/GSM-GATEWAY.md) (your SIM, step by step) ·
[PHONE-SETUP.md](docs/PHONE-SETUP.md) (getting a number) ·
[ASTERISK.md](docs/ASTERISK.md) (install) ·
[ASTERISK-PLAN.md](docs/ASTERISK-PLAN.md) (what's left, with estimates)

---

## Documentation

Everything lives in **[docs/](docs/README.md)** — architecture, WhatsApp setup,
telephony guides. Component notes sit next to their code
([wa-bridge](wa-bridge/README.md)).

Setting this up on a different computer: **[docs/SETUP.md](docs/SETUP.md)**.

---

## Project layout

```
voiceflow-ai/
├── src/                  React dashboard + landing page
│   ├── pages/            one file per screen
│   ├── api.js            fetch helper + polling hook
│   └── ui.jsx            shared components
│
├── backend/              FastAPI — the brain
│   ├── main.py           every route
│   ├── db.py             SQLite schema and queries
│   ├── brain.py          Groq: transcription + replies
│   ├── voice.py          Cartesia: voices + speech
│   ├── whatsapp.py       WhatsApp logic, provider-agnostic
│   ├── whatsapp_web.py   client for the local bridge
│   ├── webcall.py        browser call session
│   ├── vapi.py           hosted telephony
│   ├── asterisk_ari.py   self-hosted telephony
│   └── test_brain.py     runnable checks
│
├── wa-bridge/            Node service driving WhatsApp Web
├── asterisk/             PBX config + Ubuntu installer
├── docs/                 architecture and setup guides
└── start.ps1             starts everything
```

Each external service is owned by exactly one file, so swapping a provider is
one file's worth of work.

---

## Tests

```bash
cd backend && ./venv/Scripts/python test_brain.py
```

Covers language detection, WhatsApp payload parsing, and the filter that stops
Whisper hallucinations reaching the agent. No framework — plain asserts.

---

## Known limits

Deliberate, with the upgrade path:

- **Phone-call audio isn't wired.** Asterisk answers and logs; the streaming
  media loop is 7–10 days of work ([plan](docs/ASTERISK-PLAN.md)).
- **Voice cloning needs a paid Cartesia plan.** Ready voices are used instead.
- **WhatsApp Web is against WhatsApp's terms.** Numbers can be banned — use a
  dedicated SIM, never a personal one. Chat import is broken by library drift;
  live messages work.
- **Single-worker server architecture.** Uvicorn must run with a single worker process (`--workers 1`) because the SSE broadcaster and background job queues are held in-memory.
- **Half-duplex conversation.** No barge-in.

---

## Deployment (Docker & Production)

VoiceFlow AI is fully containerized with persistent storage for SQLite database and WhatsApp sessions:

### 1. Configure Environment
```bash
cp .env.example .env
```
Ensure the following are set in `.env`:
- `ENV=production`
- `API_TOKEN=<your-secret-token>`
- `BRIDGE_SECRET=<shared-secret-for-bridge>`
- `VAPID_PUBLIC_KEY` & `VAPID_PRIVATE_KEY` (generate via `python -m push generate-keys`)
- `DOMAIN=voiceflow.yourdomain.com`

### 2. Start Services
```bash
docker compose up -d --build
```
This starts:
- **`backend`**: FastAPI running on Python 3.11 with SQLite WAL mode, background job worker, and single-worker uvicorn. Persists database to `voiceflow_data`.
- **`wa-bridge`**: WhatsApp Web Puppeteer bridge with Chromium. Persists session authentication to `voiceflow_wa_session` (scan QR code once, stays authenticated).
- **`caddy`**: Automated HTTPS reverse proxy with SSL certificate management. Configured with unbuffered SSE streaming (`flush_interval -1`).
  - **Reverse Proxy IP Trust (`TRUSTED_PROXIES`)**: Backend extracts real client IPs from `X-Forwarded-For` only when the immediate peer falls within `TRUSTED_PROXIES` (comma-separated CIDR blocks, defaulting to loopback `127.0.0.1/32,::1/128`). In Docker Compose behind Caddy, configure `TRUSTED_PROXIES=172.16.0.0/12,127.0.0.1/32` so rate limiting and lockouts bind to individual visitor IPs rather than the shared Caddy container IP.

### 3. Asterisk (Telephony)
Asterisk PBX requires direct UDP RTP port access (10000–20000). For containerized setups, run with `network_mode: host` or point `ASTERISK_ARI_URL` in `.env` to your bare-metal / cloud Asterisk server.

---

## Install on Mobile Phone (PWA Remote Control)

The phone acts as your mobile dashboard and remote control. All business logic (calls, background jobs, WhatsApp auto-replies) runs on the server 24/7 even when your phone tab is closed or locked.

### Android (Chrome)
1. Navigate to your HTTPS domain in Google Chrome.
2. Tap the browser menu (**⋮**) and select **Install app** (or **Add to Home screen**).
3. The app installs as a native standalone PWA with its own icon and window.
4. Tap the **Token** icon (key) in the top bar to save your `API_TOKEN`.

### iPhone / iPad (iOS Safari)
1. Open your domain in Safari.
2. Tap the **Share** button (**⎋**) at the bottom.
3. Scroll down and tap **Add to Home Screen**.
4. Open VoiceFlow from your Home Screen to run in standalone full-screen mode.
5. In the top bar, enter your `API_TOKEN`.

### Remote Controls from Phone
- **Automation Switch**: Tap **Automation Active / Paused** in the top navigation bar to instantly freeze or resume all automated auto-replies, sweeps, and scheduled worker jobs server-wide.
- **Live SSE Status**: The green pulsing badge indicates a live Server-Sent Events connection. When waking up your phone, the app automatically verifies connection and fetches fresh updates.


---

## WebCall Security & Architecture

VoiceFlow includes an in-depth security and resource gate for browser web calls (`backend/webcall_gate.py`):
- **Single-use Cryptographic Tickets**: Minted via `/api/web-call/ticket` (TTL 30s) and exchanged strictly via WebSocket subprotocol (`vf-ticket.<token>`) or the first JSON frame. Tickets are **never** passed in the URL query string, preventing exposure in server logs.
- **Separate Rate Limiting**: Independent sliding windows for ticket minting and WebSocket connections.
- **Daily Budget & Concurrency Protections**: Global call limits (10 concurrent), call duration timeouts (5 min), idle timeouts (60s), frame size limits (1MB), frame-rate caps (25 frames/s), and global / per-IP daily minute budgets.
- **Persona Isolation**: Customer web calls run in an unprivileged context; owner-only tools (`send_whatsapp`, `auto_reply_settings`, `start_chat`) are strictly unreachable.
- See [ARCHITECTURE.md](file:///c:/Users/PC/Desktop/all%20hacathon%20project/voiceflow-hackmatrix/ARCHITECTURE.md) for full architectural specifications, state lifecycle, and clustered scaling proposals.
