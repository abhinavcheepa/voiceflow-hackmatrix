<p align="center">
  <img src="docs/media/voiceguru-icon.png" alt="VoiceGuru AI logo" width="140" />
</p>

<h1 align="center">VoiceGuru AI</h1>

<p align="center">
  <strong>Your voice. Your accent. Answering every customer.</strong><br/>
  An AI receptionist for Indian shops and small businesses. It answers calls in the customer's own language,<br/>
  tells the price, checks the stock, takes the booking and keeps a record of every conversation.
</p>

<p align="center">
  <a href="https://voiceguruai.in"><strong>Open the live site</strong></a> ·
  <a href="#mobile-app"><strong>Get the mobile app</strong></a> ·
  <a href="#features">Features</a> ·
  <a href="#run-it-on-your-computer">Run it yourself</a>
</p>

<p align="center">
  <a href="https://github.com/abhinavcheepa/voiceguru-ai/actions/workflows/ci.yml"><img src="https://github.com/abhinavcheepa/voiceguru-ai/actions/workflows/ci.yml/badge.svg?branch=main" alt="Tests" /></a>
  <a href="https://github.com/abhinavcheepa/voiceguru-ai/actions/workflows/security.yml"><img src="https://github.com/abhinavcheepa/voiceguru-ai/actions/workflows/security.yml/badge.svg?branch=main" alt="Security checks" /></a>
</p>

<p align="center">
  <strong>Team Voice Guru</strong> · Abhinav Cheepa (Lead) · Raghav Goyal
</p>

![Home page of VoiceGuru AI](docs/media/landing.png)

---

## Mobile app

**App link: [voiceguruai.in/app](https://voiceguruai.in/app)**

<table>
  <tr>
    <td align="center" width="220">
      <img src="docs/media/app-qr.png" alt="QR code that opens voiceguruai.in/app" width="180" /><br/>
      Scan with your phone
    </td>
    <td>
      <strong>Android</strong><br/>
      1. Open the link in Chrome.<br/>
      2. Tap the three dots at the top right.<br/>
      3. Tap <strong>Add to Home screen</strong>, then <strong>Install</strong>.<br/><br/>
      <strong>iPhone</strong><br/>
      1. Open the link in Safari.<br/>
      2. Tap the Share button.<br/>
      3. Tap <strong>Add to Home Screen</strong>.
    </td>
  </tr>
</table>

The app then opens from its own icon, in full screen, like any other app. It installs straight from the website, so there is no APK file, and it is not on the Play Store or the App Store yet. New versions arrive on their own.

| Dashboard | Talk to your agent | WhatsApp chat |
| :---: | :---: | :---: |
| <img src="docs/media/phone-dashboard.png" alt="Dashboard on a phone" width="240" /> | <img src="docs/media/phone-webcall.png" alt="Web call on a phone" width="240" /> | <img src="docs/media/phone-whatsapp.png" alt="WhatsApp chat on a phone" width="240" /> |

| Analytics | Contacts | Home page |
| :---: | :---: | :---: |
| <img src="docs/media/phone-analytics.png" alt="Analytics on a phone" width="240" /> | <img src="docs/media/phone-contacts.png" alt="Contacts on a phone" width="240" /> | <img src="docs/media/phone-landing.png" alt="Home page on a phone" width="240" /> |

---

## The app in pictures

The shop, the names and the numbers in these pictures are made up.

| Dashboard | Every call with its summary |
| :---: | :---: |
| ![Dashboard](docs/media/dashboard.png) | ![Calls](docs/media/calls.png) |

| Talk to the agent from the browser | WhatsApp inbox |
| :---: | :---: |
| ![Web call](docs/media/webcall.png) | ![WhatsApp inbox](docs/media/whatsapp.png) |

| Bookings taken by the agent | Stock with low stock warning |
| :---: | :---: |
| ![Bookings](docs/media/bookings.png) | ![Stock](docs/media/stock.png) |

| Bills | Contacts, filled on their own |
| :---: | :---: |
| ![Bills](docs/media/bills.png) | ![Contacts](docs/media/contacts.png) |

| Agents | Voice Studio |
| :---: | :---: |
| ![Agents](docs/media/agents.png) | ![Voice Studio](docs/media/voice-studio.png) |

| Learning, only after the owner approves | Analytics |
| :---: | :---: |
| ![Learning](docs/media/learning.png) | ![Analytics](docs/media/analytics.png) |

**Hear the voice:** [demo-hindi-greeting.mp3](docs/media/demo-hindi-greeting.mp3) (or the [video](docs/media/demo-hindi-greeting.mp4)), a Hindi greeting in the voice "Ritu".

---

## What is new (December 2026)

- **Faster calls.** The agent starts thinking while the customer is still speaking. On the live server the reply came in 1.0 to 1.6 seconds (measured on 28 December 2026).
- **Real phone calls.** A shop keeps its old number, forwards it, and the agent answers the phone.
- **Your own voice.** The shop owner can clone their own voice in Voice Studio.
- **Credits and UPI payment.** 200 free credits every month. More can be bought by scanning a UPI QR code.
- **Own account for every shop.** Sign up with an email code. Forgotten password by email, two-step login, list of logged-in devices, and a history of what was done.
- **Every shop has its own separate database.**
- **New website** with features, how it works and pricing pages, on its own domain [voiceguruai.in](https://voiceguruai.in).
- **Works as a mobile app**, with screens made for the phone.
- **Automatic checks** on every change, and a robot that checks the system every 10 minutes.

---

## Features

✅ live on the website · 🧪 pilot, runs on our own computer and is not open on the live site yet · 🔒 built, but switched off for now

### Talking to customers

| Feature | What it does | Status |
| :--- | :--- | :---: |
| Call from the browser | The customer talks on the site, and the AI replies by voice at once | ✅ |
| Phone call | The AI answers when a call comes to the shop's number | ✅ |
| Interrupting in between | If the customer speaks while the AI is talking, the AI stops and listens | ✅ |
| Many languages | Hindi, Hinglish, English, Marathi, Tamil and other Indian languages. If the customer changes the language, the AI also changes | ✅ |
| Remembers past calls | When a customer calls again from the same number, the AI knows the earlier calls | ✅ |
| One agent to another | The call is passed to the agent who knows that subject | ✅ |
| Handing over to a person | If the customer is angry or asks for a person, the shop owner is informed | ✅ |
| Replies on WhatsApp | Replies to text, voice notes and photos | 🧪 |
| Campaign | Calls a list of numbers one by one | 🔒 |

### Shop work

| Feature | What it does | Status |
| :--- | :--- | :---: |
| Bookings and orders | The AI notes down the booking while talking | ✅ |
| Stock | Items, quantity, price, GST and low stock limit | ✅ |
| Bills | The shop owner makes a bill by speaking, the stock reduces on its own, and the bill downloads as a PDF | ✅ |
| Contacts | Name, number, notes and full history of every customer | ✅ |
| My assistant | The shop owner gets work done by speaking: accounts, bills, stock | ✅ |
| Dashboard and analytics | How many calls, in which language, with what result | ✅ |
| Call records | Recording, the full conversation in writing, and a summary | ✅ |

### Teaching the AI

| Feature | What it does | Status |
| :--- | :--- | :---: |
| Agents | Name, way of working, first sentence, language and voice | ✅ |
| Shop documents | Give a PDF, price list or FAQ, and the AI replies from it | ✅ |
| Learning on its own | Picks questions and answers from calls. They are used only after the shop owner approves | ✅ |
| Testing the agent | A pretend conversation checks the agent before real customers talk to it | ✅ |
| Choosing or cloning a voice | Ready-made voices, or the shop owner's own voice | ✅ |
| Owner's style on WhatsApp | Writes to each contact the way the shop owner writes to them | 🧪 |

### Account and money

| Feature | What it does | Status |
| :--- | :--- | :---: |
| Sign-up and login | Email code, password, forgotten password by email, two-step login, list of devices | ✅ |
| Credits | 200 free every month. A call uses 5 credits a minute, a WhatsApp reply uses 1 | ✅ |
| Payment by UPI QR | Scan, pay, enter the UTR number. We check it and add the credits | ✅ |
| Razorpay | Card, UPI and net banking, fully automatic | 🔒 |
| Login with Google | Login in one click | 🔒 |

---

## How it works

### The whole system

```mermaid
flowchart LR
    B["Browser or mobile app"] --> CF["Cloudflare<br/>voiceguruai.in"]
    CF --> API["VoiceGuru server<br/>FastAPI on Railway"]
    P["Phone call<br/>Plivo"] --> API
    W["WhatsApp<br/>bridge, pilot"] --> API
    API --> DB[("One database<br/>for each shop")]
    API --> S["Sarvam<br/>listening, thinking, speaking"]
    API --> G["Groq and NVIDIA<br/>backup"]
    API --> D["Dashboard<br/>updates live"]
```

### One call, step by step

```mermaid
sequenceDiagram
    participant C as Customer
    participant V as VoiceGuru
    participant A as Sarvam AI
    participant S as Shop's data
    C->>V: Speaks
    V->>A: Sends the sound while the customer is still speaking
    A-->>V: Words
    V->>S: Looks in documents, stock and past calls
    S-->>V: Facts
    V->>A: Asks for the reply
    A-->>V: First sentence
    V-->>C: Starts speaking at once
    Note over C,V: If the customer speaks in between, the AI stops
    V->>S: Saves the booking, recording, text and summary
```

### How the agent learns

```mermaid
flowchart LR
    A["Call ends"] --> B["Questions and answers<br/>are picked out"]
    B --> C{"Shop owner<br/>approves?"}
    C -->|Yes| D["Used in the next calls"]
    C -->|No| E["Never used"]
```

### What it is made with

| Part | Made with |
| :--- | :--- |
| Server | Python 3.11, FastAPI, SQLite (SQLCipher when a database key is set) |
| Web and mobile app | React 19, Vite, Tailwind CSS |
| Listening and speaking | Sarvam (Saaras and Bulbul v3). Backup: Groq Whisper and Microsoft Edge voices |
| Thinking | Sarvam for calls, Groq for WhatsApp and the assistant, NVIDIA as backup |
| Phone | Plivo |
| WhatsApp | Our own bridge in Node.js, or Meta's official Cloud API |
| Hosting | Railway, with Cloudflare in front |

---

## Run it on your computer

You need **Python 3.11** and **Git**. Node.js 22 is needed only for WhatsApp. These commands are for Windows PowerShell.

**1. Download the code and install**

```powershell
git clone https://github.com/abhinavcheepa/voiceguru-ai.git
cd voiceguru-ai\backend
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
```

**2. Make a file named `.env` in the `backend` folder**

```env
ENV=development

# Voice and listening: a key from sarvam.ai (paid by use)
SARVAM_API_KEY=
VOICE_PROVIDER=sarvam

# Backup, WhatsApp and the assistant: a key from console.groq.com
GROQ_API_KEY=

# Allow the app to use these services
ALLOW_EXTERNAL_TTS=true
ALLOW_EXTERNAL_STT=true
ALLOW_EXTERNAL_LLM=true
```

The app also starts without any key, but then it cannot talk. All other settings are explained in [backend/.env.example](backend/.env.example).

> [!IMPORTANT]
> Never put `.env`, keys, databases or recordings on GitHub. They are already listed in `.gitignore`.

**3. Start**

```powershell
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** and make an account. The web app comes ready-built with the server, so nothing else has to be started.

**4. WhatsApp (only if you want it)**

```powershell
cd wa-bridge
npm install
npm start
```

Then follow [wa-bridge/README.md](wa-bridge/README.md).

> [!WARNING]
> The bridge works through WhatsApp Web, which is outside WhatsApp's terms, and a number can get banned. Use a separate SIM, never your personal number. The official way is Meta's Cloud API: [docs/WHATSAPP_SETUP.md](docs/WHATSAPP_SETUP.md).

---

## Tests and safety checks

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest -q tests
```

There are more than 800 automatic tests for the server. On every change GitHub runs six checks: the server, the web app, the WhatsApp bridge, a scan of the code, a scan of the libraries and the site, and a pretend attack on a copy of the app. One more check runs when the voice files change.

---

## Folders

| Folder | What is inside |
| :--- | :--- |
| `backend/main.py` | Every web address of the server |
| `backend/app/core/` | The base: database, live updates, background jobs, email |
| `backend/app/security/` | Login, secret keys, firewall, upload checks |
| `backend/app/ai/` | What the agent knows and answers |
| `backend/app/speech/` | Voices, voice cloning, recordings |
| `backend/app/calls/` | Calls in the browser and on the phone, campaigns |
| `backend/app/chat/` | WhatsApp |
| `backend/app/shop/` | Credits, payments, bills on the shop's own paper |
| `backend/app/health/` | Is everything running |
| `backend/tests/` | The automatic tests of the server |
| `backend/webui/` | The web and mobile app, ready-built. This is what the live site shows |
| `wa-bridge/` | The WhatsApp bridge |
| `deploy/` | Files for putting it on a server, and the Cloudflare Worker |
| `docs/` | Documents and pictures |
| `scripts/` | Tools run by hand: measurements and checks |
| `old-web-app/` | An older version of the web app's source code |
| `indic-tts/`, `voice-core/`, `asterisk/` | Older experiments, see below |

### Older experiments

These are not used on the live site. The code and the notes are kept for learning.

- **OmniVoice cloning** on a Kaggle GPU: [docs/voice-experiments/OMNIVOICE_CLONING.md](docs/voice-experiments/OMNIVOICE_CLONING.md), [docs/voice-experiments/KAGGLE_OMNIVOICE_PIPELINE.md](docs/voice-experiments/KAGGLE_OMNIVOICE_PIPELINE.md). Its licence (CC-BY-NC) does not allow business use.
- **Our own voice for Indian languages:** [docs/voice-experiments/INDIC_TTS_DESIGN.md](docs/voice-experiments/INDIC_TTS_DESIGN.md)
- **Own telephone exchange with Asterisk:** [docs/asterisk/ASTERISK.md](docs/asterisk/ASTERISK.md)
- **Voice server `voice-core`:** [docs/voice-experiments/voicestudio-integration.md](docs/voice-experiments/voicestudio-integration.md)

---

## Cost and licences

- Sarvam, Groq, NVIDIA and Plivo have their own prices and limits. Check their pricing pages before you start a business on them.
- Microsoft Edge voices come from an unofficial address. They need no key, but there is no guarantee and no business licence.
- Licences of all models and libraries: [docs/LICENSES.md](docs/LICENSES.md)

## More documents

- [docs/README.md](docs/README.md): list of all documents
- [docs/SETUP.md](docs/SETUP.md): setup in detail
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the code is arranged, and where to change what
- [docs/PHONE-SETUP.md](docs/PHONE-SETUP.md): getting a phone number in India
