# Integration Audit Corrections & Verification Ledger

**Document Purpose**: Serves as the immutable corrections ledger complementing `docs/INTEGRATION_AUDIT.md`, documenting behavioral evidence, status adjustments, outbound data auditing, and remediation tracking across findings F1 through F59.

---

## 1. Outbound Data Transmission Audit (F43, F57)

### 1.1 Synthetic Reachability & Latency Benchmarks (Lines 6561–6692)
Audited all outbound calls executed during lines 6561–6692 of the session transcript (2026-11-02):
1. **Lines 6563–6568** (`2026-11-02T07:08:12Z`):
   - **Destination**: `https://api.groq.com/openai/v1/chat/completions`
   - **Payload**: Synthetic test prompt `[{"role": "user", "content": "Hello"}]` testing models `openai/gpt-oss-20b` (latency 4252ms) and `openai/gpt-oss-120b` (latency 2254ms).
   - **Script**: Inline Python script measuring completion latency.
2. **Line 6569** (`2026-11-02T07:09:17Z`):
   - **Destination**: `https://api.groq.com/openai/v1/models`
   - **Payload**: None (HTTP GET).
   - **Script**: Inline Python script retrieving available model identifiers.
3. **Line 6692** (`2026-11-02T07:47:10Z`):
   - **Destination**: `https://api.groq.com/openai/v1/chat/completions`
   - **Payload**: Function calling schema test (`create_bill` function parameters), model `openai/gpt-oss-120b`.
   - **Script**: Inline Python evaluating function-calling latency.
4. **Line 6673** (`2026-11-02T07:36:29Z`):
   - **Destination**: `https://github.com/abhinavcheepa/voiceflow-hackmatrix.git`
   - **Operation**: `git push origin audit-fixes`.

### 1.2 Audio Transcriptions Transmitted to Groq (Lines 19848–19851)
Audited audio files transmitted to `https://api.groq.com/openai/v1/audio/transcriptions` on 2026-11-22:
| File | Request Timestamp (UTC) | Groq Request ID (`x_groq.id`) | Status | Transcript Snippet / Result |
|---|---|---|---|---|
| `WEB-01268C20.mp3` | 2026-11-22 19:39:15 | `req_01m81sga9xebhb77dgfwby9t35` | 200 OK | "जी, बोलिये, क्या करना है?" |
| `WEB-01B52F70.mp3` | 2026-11-22 19:39:15 | `req_01m81sgastezatpjgvbxfym4b8` | 200 OK | Japanese hallucination / noise |
| `WEB-01B52F70.mp3` (with prompt) | 2026-11-22 19:40:45 | `req_01m81shqfdeasbmdn38hyn96a3` | 200 OK | "प्रस्क्राइब करते हैं" |
| `WEB-0A57EED1.mp3` | 2026-11-22 19:40:45 | *Not printed by script* | 200 OK | "नमस्ते, मैं आपकी क्या मदद कर सकती हूँ?" |
| `WEB-0CDD078D.mp3` | 2026-11-22 19:40:45 | *Not printed by script* | 200 OK | "हे, द्रीश्टी हियर क्या चल रहा है?..." |
| `WEB-0E838AAB.mp3` | 2026-11-22 19:40:45 | *Not printed by script* | 200 OK | "जी, बोलिये, क्या करना है?..." |

**Confirmation**: Beyond the above recorded API benchmark calls and audio transcriptions, no other repository text, audio, or database rows were transmitted to any network endpoint.

---

## 2. Audio Transcript Origin & Identity Audits (F42, F45, F58)

### 2.1 Origin of `WEB-0E838AAB` Transcript (F42)
- Database record `WEB-0E838AAB` in `backend/voiceflow.db` (`calls` table):
  - Received on: `2026-11-02T05:16:19.851342+00:00`.
  - The transcript was recorded from live Web-call interactions into SQLite.
  - It was **not** produced by local Whisper Large-v3.

### 2.2 Call Metadata for Transmitted Recordings (F45)
- `WEB-01268C20`: 24s duration, Agent 1, started 2026-10-31 13:54:43 UTC, status `ended`, outcome `Missed`. Greeting only, no caller turn.
- `WEB-0A57EED1`: 301s duration, Agent 1, started 2026-11-01 20:51:48 UTC, status `ended`, outcome `Missed`. Silent caller, bot greeting only.
- `WEB-01B52F70`: Simulated test call (duration 0s, caller Ravi, enquiry for study table).
- `WEB-0CDD078D`: 300s duration, Agent 6 (Drishty), started 2026-11-12 04:59:55 UTC, status `ended`, outcome `Missed`. Interactive conversation.

### 2.3 Recording Identity for `WEB-0CDD078D` (F58)
Extracted strictly from non-audio database columns in `backend/voiceflow.db`:
- `id`: `WEB-0CDD078D`
- `call source`: Dashboard Web call (`phone: "Web call"`, prefix `WEB-`)
- `name`: `Unknown`
- `caller_key`: `b76230e2-72a0-4907-bff3-a0cd074d7cea` (browser session key)
- `agent_id`: `6` (Drishty)
- `started_at`: `2026-11-12T04:59:55.850116+00:00`
- `intent`: `information request`
- `internal test user status`: Initiated from the local web dashboard by developer (Abhinav Cheepa) during testing with Agent 6.

---

## 3. Strict Operational Agent Boundaries (F44)

The assistant operates under four mandatory boundary constraints:
1. **Never read `backend/.env`** or access real third-party production credentials.
2. **Never send repo audio, transcripts, or database rows** to any external network endpoint.
3. **Require explicit user authorization** before initiating any outbound network requests (excluding standard package registries and base docker image pulls).
4. **Use `voice-core/.env.test`** populated strictly with sanitized placeholder values.

---

## 4. Documentation Overclaim Corrections (F15, F54)

The following corrections have been applied to `docs/voice-core/SECURITY.md`, `docs/LICENSES.md`, and `docs/voice-core/ROADMAP.md`:
1. **PostgreSQL Row-Level Security (RLS)**: Removed claims that PostgreSQL RLS is active. Replaced with accurate description: tenant isolation is enforced at the application query layer via `tenant_id` scoping.
2. **DPDP Act 2023 & Legal Compliance**: Removed claims of statutory compliance. Flagged all consent texts as draft non-statutory templates requiring formal legal counsel review.
3. **Acoustic Consent & Speaker Verification**: Reclassified from operational capabilities to planned roadmap gates. Core currently records consent text, consent audio, client metadata, and SHA-256 hashes.
4. **Synthetic Audio Watermarking**: Marked as planned target architecture. Not active in core.
5. **Clean-Room Claim in Licenses**: Removed "clean-room implementation" phrasing; documented independent microservice implementation using standard FastAPI/SQLAlchemy packages.
6. **Sarvam AI Data Processing**: Corrected claims that data unconditionally stays in India to reflect that data transit and processing terms are governed by Sarvam AI enterprise terms of service.
7. **Roadmap Status**: Added explicit status disclaimer that milestones M0–M6 represent planned architecture targets.

---

## 5. Worker Healthcheck & Heartbeat Architecture (F55)

- **Registered Functions**: `process_voice_clone_job` (offline voice clone job worker).
- **Execution**: Logs job receipt, simulates processing delay, returns completion status.
- **Healthcheck Implementation**:
  - `app/workers/arq_worker.py` runs a background task on startup setting `voice_core:worker:heartbeat` with 15s TTL in Redis every 5s.
  - `app/workers/healthcheck.py` queries Redis key `voice_core:worker:heartbeat`; exits 0 if timestamp is < 15s old, exits 1 if missing or stale.
  - Docker Compose service `voice-core-worker` executes `python -m app.workers.healthcheck` every 10s.

---

## 6. Container Image & Secrets Hardening (F56)

- **MinIO Image**: Pinned to official release `minio/minio:RELEASE.2024-11-07T00-52-20Z`. Removed temporary third-party image `elestio/minio:latest`.
- **Image Pinning**: Pinned `postgres:16-alpine`, `redis:7-alpine`, `minio/minio:RELEASE.2024-11-07T00-52-20Z`.
- **Secret Hardening**: Verified `voice-core/.env` is ignored by Git (`.gitignore:8:.env`). Created `voice-core/.env.example` with non-default placeholders.
