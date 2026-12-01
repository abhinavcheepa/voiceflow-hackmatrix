# VoiceFlow AI — Master Brain & System Architecture Documentation (`brain.md`)

> **Comprehensive Engineering & Evolution Guide**  
> *Project: VoiceFlow AI (HackMatrix)*  
> *Document Purpose*: Project ke start se lekar ab tak jitne bhi components, engines, integrations, aur security systems build hue hain, unka complete deep-dive architecture aur operational reference.

---

## 1. Executive Overview & Core Vision

**VoiceFlow AI** ek autonomous, multimodal, enterprise-grade AI Business Assistant platform hai jo businesses ko real-time voice conversations (PSTN/SIP, browser WebCall) aur messaging channels (WhatsApp) par automate karta hai.

Platform ka primary focus:
1. **Ultra-Low Latency Voice (<1.5s First-Audio)**: Natural Hinglish/Hindi conversation bina lambe pauses ke.
2. **Dual-Persona Architecture**: Casual human-like friendly persona (**Drishty**) testing/conversations ke liye, aur structured corporate persona business operations ke liye.
3. **Fail-Closed Security & Default-Deny Privacy**: Koi bhi stranger message bina explicit allowlist approval ke auto-reply nahi hota; phone numbers hamesha mask rehte hain (`91****1234`).
4. **Dual WhatsApp Providers**: Meta Cloud API (Official Enterprise) aur Local Headless `wa-bridge` (Puppeteer + WhatsApp Web).
5. **Grounded Business Logic**: LLM hallucination-free rehta hai through strict Knowledge Base (RAG) and transactional tools (Billing, Stock, Appointments).

---

## 2. High-Level Architecture Diagram

```mermaid
flowchart TD
    subgraph Clients["Inbound Channels"]
        BrowserCall["Browser WebCall (Microphone / AudioWorklet)"]
        WhatsAppUser["WhatsApp Inbound (Text / Voice Note / Image)"]
        PhoneUser["PSTN / Telephony (Asterisk ARI / Vapi)"]
    end

    subgraph SecurityGate["Security & Access Gatekeeper"]
        WebCallGate["WebCall Gate (Tickets, Concurrency, Minute Budgets)"]
        WAGate["WhatsApp Gate (Default Deny, Allowlist, Opt-Out)"]
        AuthMiddleware["Bearer Token API Auth & Origin Validator"]
    end

    subgraph CoreBackend["FastAPI Backend Core (:8000)"]
        Router["FastAPI Application & SSE Broadcaster"]
        IdentityGuard["Identity Guard & Persona Engine"]
        RAG["RAG Engine (3-Tier Knowledge Matcher)"]
        ToolEngine["Transactional Tool Runner (Bills, Stock, Bookings)"]
        Brain["Brain Engine (Prompt Assembler, LLM Orchestrator)"]
        VoiceEngine["Voice Pipeline (Whisper STT -> Edge-TTS / ElevenLabs)"]
    end

    subgraph AIProviders["LLM & Model Hub (Dynamic Failover)"]
        Groq["Groq API (Primary LLM & Whisper Turbo)"]
        NVIDIA["NVIDIA NIM (Nemotron & DeepSeek Vision)"]
        Ollama["Local LLM (Offline Fallback)"]
    end

    subgraph Storage["Persistence Layer"]
        DB[(SQLite WAL: backend/voiceflow.db)]
        Clones["Voice Cloning Storage (/clones)"]
    end

    subgraph Bridge["WhatsApp Headless Bridge (:8100)"]
        NodeBridge["Node.js + whatsapp-web.js (Patched)"]
        Chromium["Headless Chrome Runtime"]
    end

    BrowserCall --> WebCallGate --> Router
    WhatsAppUser --> NodeBridge --> WAGate --> Router
    PhoneUser --> Router
    Router --> AuthMiddleware
    Router --> IdentityGuard --> RAG --> Brain
    Brain --> AIProviders
    Brain --> ToolEngine --> DB
    Brain --> VoiceEngine --> BrowserCall
```

---

## 3. Detailed Timeline of Integrations (Start se lekar Ab tak)

| Phase / Date | Milestone | What Was Built & Integrated |
| :--- | :--- | :--- |
| **Phase 1** | Foundation & Core Database | FastAPI scaffold, SQLite with WAL mode (`journal_mode = WAL`), schema migrations for conversations, messages, calls, stock, bills, bookings, and agents. |
| **Phase 2** | Telephony & Voice Pipeline | Asterisk ARI and Vapi integration for inbound/outbound PSTN calling. Edge-TTS and ElevenLabs voice cloning pipeline. |
| **Phase 3** | Groq & Whisper STT | High-speed hosted Whisper API (`whisper-large-v3-turbo`) for voice note transcription and caller audio input. |
| **Phase 4** | WhatsApp Bridge v1 | Node.js local bridge (`wa-bridge`) driving WhatsApp Web via Puppeteer, webhook integration with FastAPI. |
| **Phase 5** | WebCall Interactive Browser Voice | WebSocket `/api/web-call/ws`, client-side VAD (Voice Activity Detection), barge-in / interruption handling, and dynamic audio streaming. |
| **Phase 6** | Security Hardening & Gatekeeper | `WebCallGate` (single-use tickets, sliding-window rate limits, daily budget protection) and WhatsApp Default-Deny allowlist gate (ISSUE-12). |
| **Phase 7** | Opt-Out & Compliance (ISSUE-15) | TCPA/GDPR compliance keyword engine: `STOP`, `UNSUBSCRIBE`, `PAUSE` suppress auto-replies; `START` resubscribes. |
| **Phase 8** | NVIDIA NIM & Vision Integration | Added NVIDIA NIM failover (`nvidia/nemotron-3.5-lightning-30b-a3b`) and WhatsApp multimodal bill/receipt inspection via `deepseek-ai/deepseek-v4.1-flash`. EXIF privacy stripper. |
| **Phase 9** | Drishty Persona & Identity Guard | Enforced anti-hallucination, brevity rules (1–2 sentences, max 15 words), stripped corporate `"VoiceFlow Demo"` framing, honesty about AI identity (`"Haan, main AI hoon"`). |
| **Phase 10** | WhatsApp Modern Bundle & Session Stability | Fixed breaking changes in WhatsApp Web v2.3000.x+ (`WAWebSocketModel` null crashes, `[data-ref]` QR extraction, pinned `whatsapp-web.js: 1.34.7`, watchdog relaunch loop fix). |
| **Phase 11** | Idempotency & Split-Brain Prevention | Added `claim_pending_reply` atomic claim to eliminate duplicate sweep sends (ISSUE-13), multi-port collision launcher guard in `start.ps1`, and live dashboard runtime footer. |

---

## 4. Deep-Dive: Core Subsystems & Mechanisms

### 4.1 The Brain & LLM Orchestration (`backend/brain.py`)
`brain.py` system ka intelligence hub hai jo inbound text aur transcribed audio ko context ke mutabiq process karke conversational actions trigger karta hai.

* **Multi-Provider Failover Priority**:
  1. **Primary**: Groq Hosted API (`openai/gpt-oss-20b` or configured fast model).
  2. **Secondary**: Secondary Groq model key / model fallback for rate-limit protection.
  3. **Tertiary (NVIDIA NIM)**: When `NVIDIA_ENABLED=1`, routes to `NVIDIA_KEY_LLM_1` with thinking disabled (`enable_thinking: False`) to preserve ultra-low latency voice turns.
  4. **Fallback**: Local Ollama or general OpenAI-compatible endpoint.
* **Stream & Non-Stream Responses**:
  - WebCall ke liye streaming token generation use hota hai taaki pehla audio chunk milliseconds me generate ho sake.
  - WhatsApp ke liye complete structured response evaluate hota hai taaki tool results (e.g. Bill total ya Booking confirmation) context me ground ho sakein.

---

### 4.2 Voice Engine & Telephony Pipeline (`backend/voice.py`, `backend/webcall.py`)
Voice interaction ko human-like aur seamless banane ke liye multiple engines integrate hain:

1. **Speech-to-Text (STT)**:
   - Hosted Groq Whisper (`whisper-large-v3-turbo`) with automated Hindi/Hinglish language hint detection.
   - Fallback to local faster-whisper when offline.
2. **Text-to-Speech (TTS)**:
   - **Microsoft Edge-TTS**: Free, ultra-fast neural voice (`hi-IN-SwaraNeural` / `hi-IN-MadhurNeural`). Zero quota costs.
   - **ElevenLabs**: Cloned custom voice model used for personalized customer engagement.
   - **Cartesia**: Sonic multilingual engine for sub-200ms audio packet streaming.
3. **Client-Side VAD & Barge-in (`src/vad.mjs`)**:
   - WebCall browser call ke dauran user bolna shuru karta hai to frontend turant server ko interruption packet bhejta hai.
   - Server current audio buffer playback aur active LLM synthesis ko cancel kar deta hai, giving a zero-lag human conversation experience.

---

### 4.3 WebCall Security Gate (`backend/webcall_gate.py`)
Public web call endpoints ko DDoS, bot-calling, aur API budget exhaustion se protect karne ke liye multi-tier cryptographic gate hai:

* **Cryptographic Single-Use Tickets**: Browser WebSocket connect karne se pehle `/api/web-call/ticket` se 32-byte cryptographic token leta hai (30s TTL). Ticket ek hi baar consume ho sakta hai.
* **In-Frame Negotiation**: Token WebSocket query string me pass nahi hota (preventing web log leaks); balki `vf-ticket.<token>` subprotocol ya first frame JSON me deliver hota hai.
* **Budget Limits**: Global daily budget (e.g. 120 minutes) aur per-IP daily budget (e.g. 15 minutes). Budget exceed hone par WebSocket `4002` close code ke saath terminate hota hai.
* **Origin Whitelisting**: Strict browser Origin verification preventing Cross-Site WebSocket Hijacking (CSWSH).

---

### 4.4 WhatsApp System: Dual Providers & Bridge Stability (`backend/whatsapp.py`, `wa-bridge/`)
Platform do alag WhatsApp pipelines support karta hai:

1. **Meta Cloud API (Official)**:
   - Webhook-based, business-verified, zero ban risk.
   - Handles inbound audio media ids, downloads media asynchronously, sends outbound text and template messages.
2. **Local WhatsApp Web Bridge (`wa-bridge/index.js`)**:
   - Node.js service running Puppeteer driving WhatsApp Web.
   - **Modern Bundle Patches (Pinned v1.34.7)**:
     - *Patch 1 (`headless: "new"`)*: Modern Chrome headless runtime for WebCrypto & canvas execution.
     - *Patch 2 & 7 (`WAWebUserPrefsMeUser`)*: Checks `getMaybeMePnUser()` and `hasLoggedIn()` instead of broken `WAWebSocketModel`.
     - *Patch 3 (`[data-ref]` DOM Fallback)*: Reads QR code directly from DOM attributes when internal crypto tables are not yet initialized.
     - *Patch 4 & 5 (Safe Resolvers)*: Null-safe guards on `AuthStore` and `getState()`.
     - *Patch 6 (Watchdog Exemption)*: Bridge does not kill browser process while waiting for QR scan.

---

### 4.5 Central Gatekeeper & Privacy Engine (`backend/db.py`)
* **Default-Deny Policy**: Har incoming message by default blocked rehta hai jab tak number allowlist me na ho.
* **Allowlist Management**: Owner dashboard se ya assistant ke through numbers allowlist me add/remove kar sakta hai.
* **Compliance (ISSUE-15)**: `STOP` keyword aane par contact immediately opt-out mark ho jata hai aur future auto-replies completely suppress ho jati hain.
* **Masking Rule**: Dashboard, logs, aur API responses me phone numbers hamesha mask rehte hain (`91****1234`). Contact names aur sensitive bodies customer isolation me protect rehti hain.

---

### 4.6 Identity Guard & Persona Engine (`backend/identity_guard.py`)
LLM ko prompt injection, model leaking, aur corporate confusion se protect karne ke liye `identity_guard.py` har system prompt ko sanitize karta hai:

1. **AI Honesty**: Caller ya chatter agar poochhe *"kya tum AI ho?"*, to agent hamesha sach bolta hai (`"Haan, main AI assistant hoon"`).
2. **No Fake Real-Life Claims**: Agent kabhi jhooth nahi bolta jaise *"main abhi khana kha rahi hoon"*, *"traffic mein phasi hoon"*, ya *"lab mein kaam kar rahi hoon"*.
3. **No Vendor / Model Leaks**: Agent kabhi open source model names (Llama, Groq, OpenAI, Mistral) reveal nahi karta.
4. **Persona Distinction**:
   - **Drishty**: Casual, warm, friendly Hinglish. Strict 1–2 short sentences (max 15 words) for low latency. Stripped of corporate framing when business name is absent.
   - **Business Agent**: Professional representative representing the configured business name and services.

---

### 4.7 RAG & Knowledge Base Engine (`backend/rag.py`)
Hallucinations prevent karne ke liye 3-tier retrieval pipeline execute hoti hai:

* **Tier 1 (T1_FAQ_MATCH)**: User ke sawal ka exact match company knowledge base me milne par grounded answer return hota hai.
* **Tier 2 (T2_GENERAL_FALLBACK)**: Knowledge base me direct answer na hone par agent friendly fallback deta hai bina galat information fabricate kiye.
* **Tier 3 (T3_BUSINESS_REFUSAL)**: Out-of-scope sawal (jaise medical advice, political opinions, ya competitors ke details) par agent polite refusal deta hai.

---

### 4.8 Transactional Tools Engine (`backend/tools.py`)
Agents real actions perform kar sakte hain bina human intervention ke:
- **Billing**: Customer order ke items identify karke automated invoice/bill create karna (`create_bill`).
- **Stock Management**: Inventory levels check karna aur low stock alert karna (`check_stock`).
- **Bookings**: Appointments schedule karna, timing slots check karna (`book_appointment`).
- **Owner Assistant Security**: Management tools (`start_chat`, `auto_reply_settings`) strictly check karte hain `ctx.get("owner") == True`. Customer caller sessions in tools ko call nahi kar sakte.

---

### 4.9 Database Architecture & Idempotency (`backend/db.py`)
Database `backend/voiceflow.db` single source of truth hai:

* **SQLite WAL Engine**: `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL`, aur `busy_timeout = 5000` concurrent reads/writes ensure karte hain bina locks ke.
* **Atomic Claim (`claim_pending_reply`)**:
  ```sql
  UPDATE messages SET needs_reply = 0 WHERE id = ? AND needs_reply = 1;
  ```
  Agar background worker sweep aur incoming webhook simultaneously chal rahe hon, to sirf ek worker hi message claim kar sakta hai. Duplicate message sending impossible ho jati hai.
* **Failed Send Status Chips**: Failed messages me raw traceback text store karne ke bajaye clean text aur `failed = 1`, `reply_status = 'failed'` store hota hai, jisse UI me red outline aur status badge render hota hai.

---

### 4.10 Split-Brain Prevention & Unified Launcher (`start.ps1`)
System me do launch mechanisms hone se pehle database split-brain ho jata tha (root `voiceflow.db` vs `backend/voiceflow.db` vs Docker volume). Isko permanently fix kiya gaya hai:

1. **One Launch Command**: `.\start.ps1` hi official launcher hai.
2. **Preflight Collision Guard**:
   - Port 8000 (Backend), 8001 (Docker), 8100 (Bridge), aur 5174 (Frontend) ko verify karta hai. Agar koi port pehle se kisi unmanaged process ke paas occupied ho, to start hone se refuse kar deta hai.
   - Check karta hai ki Docker `voiceflow` container running to nahi hai.
3. **Live Dashboard Footer**: Har page ke sidebar par instance type (`local` vs `docker`), canonical database path (`backend/voiceflow.db`), aur git commit hash (`2ca5773`) clearly display hota hai.

---

## 5. Directory Structure Reference

```text
voiceflow-hackmatrix/
├── backend/
│   ├── main.py                     # FastAPI server, endpoints, SSE broadcaster
│   ├── brain.py                    # LLM orchestration, model failovers
│   ├── db.py                       # SQLite database manager & idempotency claims
│   ├── webcall.py                  # Real-time WebSocket audio streaming server
│   ├── webcall_gate.py             # Single-use tickets & call budget protection
│   ├── whatsapp.py                 # WhatsApp automation & default-deny gatekeeper
│   ├── whatsapp_web.py             # HTTP client communicating with wa-bridge
│   ├── identity_guard.py           # Persona integrity & AI honesty rules
│   ├── rag.py                      # 3-tier Knowledge Base grounded retrieval
│   ├── voice.py                    # TTS synthesis (Edge-TTS, ElevenLabs, Cartesia)
│   ├── vision.py                   # WhatsApp image OCR & privacy EXIF stripper
│   ├── tools.py                    # Transactional tools (Billing, Stock, Appointments)
│   ├── worker.py                   # Background cron sweeps & pending reply retries
│   ├── opt_out.py                  # STOP / START compliance keyword engine
│   ├── voiceflow.db                # Canonical SQLite production database
│   └── run_backend.bat             # Terminal 1 runner (launched by start.ps1)
│
├── wa-bridge/
│   ├── index.js                    # Node.js service running whatsapp-web.js
│   ├── lock_utils.js               # Clean stale locks & readiness watchdog
│   ├── PATCHES.md                  # Comprehensive document of 7 applied patches
│   ├── test_wa_contract.js         # Contract verification test asserting DOM/bundle
│   ├── package.json                # Pinned exact dependencies ("whatsapp-web.js": "1.34.7")
│   └── run_bridge.bat              # Terminal 3 runner (launched by start.ps1)
│
├── src/
│   ├── AppShell.jsx                # Unified app layout, nav, control bar, system footer
│   ├── api.js                      # Centralized API fetch wrapper with Bearer token
│   ├── events.js                   # Server-Sent Events (SSE) listener
│   ├── vad.mjs                     # Client-side Voice Activity Detection
│   └── pages/
│       ├── WebCall.jsx             # Browser call interface with real-time waveform
│       ├── WhatsApp.jsx            # WhatsApp management, chat view, allowlist editor
│       ├── Agents.jsx              # Agent prompt editor, knowledge base config
│       ├── VoiceStudio.jsx         # Voice clone recorder & playback
│       └── ModelHub.jsx            # Provider latency stats & engine switcher
│
├── start.ps1                       # Master 1-click launcher with split-brain guards
├── docker-compose.yml              # Containerized multi-service deployment
└── brain.md                        # Master architectural blueprint (this file)
```

---

## 6. How Everything Works: End-to-End Execution Flows

### Flow A: Inbound WhatsApp Message
```text
1. Customer sends WhatsApp message.
2. Bridge (wa-bridge) receives event -> sends HTTP POST to /api/whatsapp/webhook.
3. Central Gate evaluates:
   - Is sender in Allowlist? -> If NO, message stored with needs_reply=0, no reply sent.
   - Did sender send 'STOP'? -> Marked opt-out, ACK sent, no further replies.
   - If ALLOWED -> Claim pending reply atomically (claim_pending_reply).
4. RAG evaluates tier (FAQ match vs general fallback).
5. Identity Guard injects persona rules (Drishty brevity / business identity).
6. Brain calls LLM -> generates response.
7. Outbound message delivered via wa-bridge.
8. Status chip updated to 'sent' (or 'failed' if network down).
```

### Flow B: Real-Time WebCall In-Browser
```text
1. User visits /app/web-call -> clicks "Start Call".
2. Browser calls POST /api/web-call/ticket -> WebCallGate validates rate limits and budget.
3. Gate issues single-use token (30s TTL).
4. Browser opens WebSocket with subprotocol vf-ticket.<token>.
5. Backend verifies token, claims active concurrency slot.
6. AudioWorklet captures microphone audio -> VAD buffers speech chunks.
7. Speech ended -> Groq Whisper transcribes -> Brain streams LLM answer.
8. Edge-TTS / Cartesia converts stream to audio chunks -> Browser plays audio via WebAudio API.
9. If user speaks mid-playback -> VAD sends interruption -> Backend immediately stops audio stream (barge-in).
```

---

## 7. Operational Commandments & Safety Rules

1. **One Launcher Rule**: System hamesha `.\start.ps1` se start kiya jaye. Kabhi manual orphan processes start na karein jo port 8000 par split-brain database kholein.
2. **Database Integrity**: Canonical database hamesha `backend/voiceflow.db` hai. Root folder ka `voiceflow.db` ek retired stale artifact hai.
3. **Allowlist Safety**: Live allowlist ko unit tests me kabhi touch nahi kiya jata; tests hamesha isolated temporary SQLite databases (`tmp_path`) use karte hain.
4. **Privacy First**: Log files aur console outputs me phone numbers hamesha `91****1234` masked form me aate hain. Contact names aur raw bodies isolated rehte hain.
5. **WhatsApp Bridge Fragility**: WhatsApp Web ke patches inherently fragile hain. Meta ke future web bundle updates par `wa-bridge/test_wa_contract.js` run karke verify karna zaroori hai. Production reliability ke liye Meta Official Cloud API recommended hai.

