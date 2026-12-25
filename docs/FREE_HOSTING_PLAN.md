# VoiceFlow ka ₹0 hosting plan

> Ye purana plan hai. Server lagane ke liye [SERVER-SETUP.md](SERVER-SETUP.md) dekho.

**30 November 2026.** Pilot ki duration activation se 30 din hai. Ek owner, ek linked WhatsApp account aur low demo traffic assume kiya hai. Public deployment abhi pending hai.

**Card-free pilot.** MilesWeb India 30 din ka ₹0 Ubuntu-compatible VPS advertise karta hai. Site par trial button paid plans par le gaya. Sales chat se free activation link manga hai. Sirf ₹0 trial activate hone par deploy karo. Isi VM par Caddy, frontend, FastAPI, persistent SQLite aur WhatsApp ka linked Chromium browser chalenge. [Trial aur expiry terms](https://www.milesweb.in/hosting/cloud-hosting/free-cloud-vps)

## Kya kahan host hoga

| Component | Host / address | Data aur availability |
|---|---|---|
| React dashboard, agent setup, chats, analytics, bookings, bills | Pilot VM par Caddy, `https://<hostname>/app` | Built `dist/` files. DNS ke liye apna existing domain ya free Duck DNS subdomain. |
| FastAPI backend, browser calls, REST, WebSocket, live events | Wahi VM, Caddy se private `backend:8000` | Browser same hostname par `/api/*` use karta hai. Uvicorn ka ek worker, kyunki broadcaster aur job loop process ke andar hain. |
| Main database, agent documents aur conversation history | Backend volume `app_data` mein `/data/voiceflow.db` | SQLite mein contacts, chats, agents, appointments, jobs aur knowledge-base text/chunks hain. Main app ko Postgres URL dene se ye data migrate nahi hota. |
| Recordings / generated audio / legacy clone profiles | VM ke private volumes | Recordings `/data/recordings`, generated audio `/data/recordings/cloned`, legacy profiles `/app/clones`. Static frontend directory se bahar. Volume se model dependencies khud install nahi hoti. |
| WhatsApp Web bridge | Wahi VM, backend ke shared network namespace mein `127.0.0.1:8100` | One Node/Chromium instance. Login `wa_session` volume mein. Backend ka callback `127.0.0.1:8000` hai. Owner dashboard se ek baar QR pairing karega. |
| Backups | Owner ke encrypted off-server storage par | SQLite snapshot, recordings aur zaroori media server se bahar rakho. Owner ke paas restore key rahe. Trial ka backup VM ki deletion se bachna chahiye. |
| AI replies / STT / TTS | Local CPU Whisper for STT. Text replies ke liye optional Groq Free Plan ya an existing private model endpoint | Account ka actual model quota check karo. Audio playback ke liye compatible configured TTS chahiye. Hosting ki free quota se paid speech API credits nahi milte. [Groq limits](https://console.groq.com/docs/rate-limits) |
| OmniVoice cloning / Kaggle notebook | Private local development ya private Kaggle GPU evaluation | Published weights CC-BY-NC hain. Production backend OmniVoice router mount nahi karta. Kaggle ke WAV benchmark outputs hain. [Model licence](https://huggingface.co/k2-fsa/OmniVoice#license) · [Kaggle notebook guide](https://www.kaggle.com/docs/notebooks) |
| Optional voice-core stack | Zarurat hone par alag private deployment | Is service ka apna PostgreSQL, Redis, MinIO aur worker hai. Root dashboard database SQLite hi hai. Current backend ka OmniVoice development tab directly backend mein chalta hai. Base pilot mein in extra services ke CPU, disk ya availability assume nahi kiye gaye. |
| External VoiceStudio, Asterisk, PSTN / forwarding number | VoiceStudio optional private service. SIP/ARI setup aur telephony provider alag | Public phone number, forwarding aur call minutes tabhi enable karo jab number, provider aur tariffs approve hon. Browser calls aur real phone-network calls ke prerequisites alag hain. |

```text
User ka browser / phone
        |
        | HTTPS · existing domain ya free Duck DNS naam
        v
   Caddy on pilot VM --------------------> React dist/  (/app)
        |
        +-- /api, SSE, WebSocket --------> FastAPI · single worker
                                              |
                     +------------------------+------------------+
                     |                        |                  |
               SQLite + files         WhatsApp bridge       AI / speech
               private disk           loopback only         configured provider
                     |                        |
               encrypted backup        WhatsApp Web
                     |
               owner ka encrypted off-server backup

Private R&D: Kaggle GPU / local PC --> OmniVoice evaluation WAVs
```

## Free service ki actual limits

| Option | Kya milta hai | Is pilot ka decision |
|---|---|---|
| **MilesWeb India Cloud VPS trial** | 30 din ₹0, card ki zaroorat nahi aur automatic charge nahi. Trial mein 1 vCPU, 4 GB RAM aur 50 GB NVMe milte hain. Expiry ke baad server aur data remove hote hain. | Demo frontend, backend, SQLite aur ek WhatsApp bridge. Voice workload ki latency aur memory server par test karna hai. [Official trial FAQ](https://www.milesweb.in/hosting/cloud-hosting/free-cloud-vps) |
| **Azure for Students** | Eligible full-time students (18+) ke liye academic verification ke saath $100 tak, 12 months, signup par card ki zaroorat nahi. | Educational demo ke liye alternative. VM, disk, public IP aur traffic ka combined estimate remaining credit ke andar hona chahiye. [Microsoft offer](https://azure.microsoft.com/en-in/pricing/offers/ms-azr-0170p/) |
| **Oracle aur Google Cloud** | Oracle signup mein card manga gaya. Google Cloud trial mein payment method verify hota hai. | Is card-free deployment ke liye inka signup band hai. [Oracle FAQ](https://www.oracle.com/cloud/free/faq/) · [Google Cloud trial](https://docs.cloud.google.com/free/docs/free-cloud-features) |
| **Duck DNS + Caddy** | Free subdomain, Caddy public TLS certificate issue/renew kar sakta hai. | Naam ko VM ke public IP par point karo. IP badle to DNS update karo. [Duck DNS](https://www.duckdns.org/) · [Caddy HTTPS](https://caddyserver.com/docs/automatic-https) |
| **Render Free** | Free web service 15 minutes tak inbound traffic na milne par sleep karti hai. Filesystem ephemeral hai. | Static frontend ka option hai. Persistent SQLite aur linked WhatsApp browser ke liye is pilot mein VM use karo. [Render Free limits](https://render.com/docs/free) |

₹0 ka matlab selected free quotas ke andar pilot infrastructure hai. Domain purchase, PSTN number, forwarding, paid LLM/TTS, GPU aur excess storage/traffic ke liye alag cost aa sakti hai. Region-specific capacity, account eligibility aur actual spend account console mein hi confirm honge. In offers ka koi resource is plan ke liye purchase ya provision nahi hua.

## Server par deploy karne ka order

1. **Account aur VM.** Dashboard par Ubuntu VPS ka ₹0 total, 30-day expiry aur trial limits verify karo. Provider se free activation link milne tak paid checkout skip karo. VPS par Docker Engine aur Compose V2 chahiye. 4 GB server par RAM bachane ke liye frontend locally Node.js 22 + npm se build karke reviewed `dist/` transfer kar sakte ho. [Docker on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
2. **DNS aur firewall.** Free subdomain ya existing hostname ko VM ke IPv4 par point karo. IPv6 tabhi publish karo jab end-to-end configured ho. TCP **80/443** public, SSH **22** sirf admin IP se. Database, bridge, Redis, MinIO aur model ports public mat kholo. Docker published ports ko cloud firewall par bhi verify karo. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)
3. **Clean release.** Reviewed source ko fresh server checkout mein rakho. Is release mein `compose.pilot.yml`, updated `Caddyfile` aur `backend/Dockerfile` hone chahiye. Laptop ka personal `.env`, WhatsApp session, recordings aur database build context mein copy mat karo. Purana data chahiye to neeche wala migration step use karo.
4. **Server credentials.** Fresh checkout ke root par neeche ka Bash block chalao. Actual DNS naam enter karo. Yeh file sirf nayi deployment ke liye banti hai aur existing file overwrite nahi karti. Owner ke password manager mein `API_TOKEN` securely store karo. Yehi token dashboard login ke liye hai. `WA_BRIDGE_TOKEN` ek alag internal credential hai.

   ```bash
   (
     set -euC
     umask 077
     read -rp 'Pilot hostname (without https://): ' host
     [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}$ ]]
     {
       printf 'DOMAIN=%s\n' "$host"
       printf 'API_TOKEN=%s\n' "$(openssl rand -hex 32)"
       printf 'WA_BRIDGE_TOKEN=%s\n' "$(openssl rand -hex 32)"
       printf '%s\n' 'ENV=production' 'WHATSAPP_PROVIDER=web' 'STT_PROVIDER=local' 'WHISPER_MODEL=base' 'WHISPER_COMPUTE=int8' 'ALLOW_EXTERNAL_TELEPHONY=false' 'ALLOW_EXTERNAL_LLM=false' 'ALLOW_EXTERNAL_TTS=false' 'ENABLE_OMNIVOICE_PREVIEW=false'
     } > .env
   )
   ```

5. **Build aur launch.** Repo root se commands chalao. Frontend same origin se API use karta hai. `VITE_API_URL` blank rakho. Pilot Compose Caddy ko fixed private IP deta hai taaki backend sirf us proxy ke forwarded client headers trust kare. Agar `172.29.87.0/24` host/VPN par already routed hai, Compose mein subnet, Caddy IP aur dono trusted-IP settings saath badlo. Build ke waqt final machine architecture par Python wheels aur system Chromium dono pass hone chahiye.

   ```bash
   npm ci
   npm run build
   test -s dist/index.html
   docker compose -f compose.pilot.yml config --quiet
   docker compose -f compose.pilot.yml up -d --build
   docker compose -f compose.pilot.yml ps
   ```

6. **Browser aur bridge verify karo.** `https://<hostname>/app` kholo aur owner token se sign in karo. Browser Network panel mein live events connected dekho. WhatsApp tab mein QR scan karo. Apne test number se ek naya message bhejo aur dashboard mein usi message ka timestamp verify karo. QR/session ko logs ya screenshots mein share mat karo.
7. **AI aur phone alag activate karo.** Pehle fresh database par private demo verify karo. AI replies ke liye selected provider ki free quota, model ID aur customer text bhejne ki permission verify karke server credentials set karo. Speech test mein actual audio play karo. Paid telephony enable karne se pehle number aur cost approve karo.

### Cutover checks

| Check | Expected |
|---|---|
| `curl -fsS https://<hostname>/health/ready` | JSON mein `ready: true`. |
| Logged-out request to `/api/system/info` | HTTP 401. Owner login ke baad dashboard load ho. |
| Public `/api/auth/bootstrap` | HTTP 404 at Caddy. Owner provisioning stays behind the edge. |
| `docker compose -f compose.pilot.yml exec -T backend curl -fsS http://127.0.0.1:8100/health` | Bridge process ka health JSON. WhatsApp account linked hone ka alag test QR + message hai. |
| API / WebSocket / SSE | Ek private test browser call connect ho aur ek real test message live aaye. |
| Persistence | Test agent + document save karo. Controlled restart ke baad agent, document aur linked WhatsApp account verify karo. Pairing status ko restart ke baad bhi check karo. |
| Production OmniVoice | Authorized request to `/api/voice/omnivoice` returns 404. Development preview private hi rahe. |

## Existing data, backups aur day 30

- Fresh pilot empty DB se start hota hai. Agar real data move karna hai, pehle exact source `DB_PATH`, media aur authorization confirm karo. SQLite ka **online backup API** use karo. Live `.db` ko akela copy karne se WAL mein latest writes chhoot sakti hain. Target ko writes se rok kar verified copy restore karo aur service UID **10001** ko access do. Ek WhatsApp session ko do live bridges par saath mat chalao. New server par owner QR pairing sabse seedha cutover hai.
- Daily snapshot banane ke liye server par neeche ka example chala sakte ho. Ye SQL backup aur integrity check karta hai. Fresh successful snapshot ko VM se bahar owner ke encrypted off-server storage par copy karna, media/profile snapshot lena aur retention schedule set karna deployment operator ke steps hain.

  ```bash
  docker compose -f compose.pilot.yml exec -T backend python - <<'PY'
  from datetime import datetime, timezone
  from pathlib import Path
  import sqlite3
  folder = Path("/data/backups")
  folder.mkdir(mode=0o700, exist_ok=True)
  snapshot = folder / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".db")
  with sqlite3.connect("file:/data/voiceflow.db?mode=ro", uri=True) as src, sqlite3.connect(snapshot) as dst:
      src.backup(dst)
      assert dst.execute("PRAGMA integrity_check").fetchone() == ("ok",)
  print(snapshot.name)
  PY
  ```

- Suggested small-pilot retention: 7 daily copies if encrypted copies fit the available backup storage. Rotate local copies after confirming off-host upload. Keep media deletions and consent revocations consistent during recovery. For a consistent full snapshot, briefly pause writes and capture DB, recordings and profiles together. Test restoration on a separate private directory/VM with outbound messaging disabled. Confirm a known agent, a document and a recording before switching traffic.
- Check account quota, disk growth, backup size, available memory and failed health checks weekly. For an update, retain the previous release and backup, build both app images, then update the stack together. If rollback needs an older DB schema, restore the matching verified backup during downtime. Avoid `down -v` on the live deployment.
- Trial activate hote hi provider ka exact expiry timestamp note karo. Expiry se kam se kam 48 ghante pehle final encrypted copy off-host restore karke verify karo. MilesWeb ke mutabik expiry ke baad trial server aur data remove hote hain. [Trial expiry](https://www.milesweb.in/hosting/cloud-hosting/free-cloud-vps)

## Evidence and verification

The hosting layout follows the [pilot Compose file](../compose.pilot.yml), [Caddy routes](../Caddyfile), [single-worker backend image](../backend/Dockerfile), [SQLite data model](../backend/db.py), [Chromium session and loopback listener](../wa-bridge/index.js), [production router guard](../backend/main.py) and [optional speech stack](../voice-core/docker-compose.yml).

Local verification passed for the production frontend build, the rendered Compose configuration and Caddy 2.11.9 configuration validation. The pilot publishes Caddy on ports 80 and 443 and places the bridge in the backend network namespace. All 11 focused dashboard authentication tests passed. Through the local dashboard proxy, anonymous system info returned HTTP 401. Owner login, authenticated system info, the development OmniVoice endpoint, live-event ticket issuance and logout each returned HTTP 200. Trial activation, server image builds, public DNS/TLS, cloud restore, WhatsApp pairing and call quality on the selected VM still need live verification. No public URL has been issued.
