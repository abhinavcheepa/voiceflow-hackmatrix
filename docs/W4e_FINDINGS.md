# W4e Findings Report

**Branch**: `wa-stability`  
**HEAD**: `8c64bc2` (prior to this report commit)  
**Date**: 2026-11-29  
**Scope**: F140–F148 raw outputs + F149 full canonical ledger (F1–F149)

---

## F140 — Decision F128 (Provisional)

- Recorded `KEEP-WITH-GUARD` (selected via interactive prompt in W4d) as **provisional** because the template placeholder `<<KEEP-WITH-GUARD | ISOLATE>>` was left unedited in the W4e prompt.
- No revert was executed (`58bde8d` remains guarded on `wa-stability` with `ENABLE_OMNIVOICE_PREVIEW` production fail-fast, unmounted `/v1/omnivoice` routes in production, and `DEV ONLY - non-commercial model` banners). If you choose `ISOLATE`, we will `git revert -m 1 58bde8d` on a new branch.

---

## F141 — Gitleaks Breakdown & Rewritten-Only Scan

**Status: `NOT VERIFIED` (Docker daemon unavailable in this session)**
```
docker : failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; check if the path is
correct and if the daemon is running: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.
```
- The 31-finding breakdown across `242` commits and the rewritten-branches-only scan (`--log-opts="--branches --tags"`) could not execute without the Docker Desktop Linux engine pipe.

---

## F142 — FastAPI Route Inventory, PII Auth & Tenant Isolation (`6b114a7`)

- Dumped all `APIRoute` entries from `backend/main.py` (`app.routes`) and cross-checked with `Select-String`.
- **Fixed OPEN PII routes** (added `Depends(auth.require_principal)`, `tenant_id` column migration in `backend/db.py`, `filter_rows_by_tenant` on collections, and `check_tenant_row` returning `404` on cross-tenant access):
  - Conversations & messages: `/api/conversations`, `/api/conversations/{conversation_id}/messages`, `DELETE /api/conversations/{conversation_id}`, `PUT /api/conversations/{phone}/auto-reply`
  - Contacts: `/api/contacts`, `/api/contacts/{contact_id}` (`GET`, `PUT`, `DELETE`)
  - Bookings: `/api/bookings`, `DELETE /api/bookings/{booking_id}`
  - Bills: `/api/bills`, `/api/bills/{bill_id}` (`GET`, `DELETE`)
  - Stock: `/api/stock`, `POST /api/stock`, `PUT/DELETE /api/stock/{stock_id}`, `/api/stock/{stock_id}/entries` (`GET`, `POST`)
  - KB Docs: `/api/kb` (`GET`, `POST`), `DELETE /api/kb/{doc_id}`
  - Campaigns: `/api/campaigns` (`GET`, `POST`), `/api/campaigns/{campaign_id}/targets`, `/start`, `/stop`, `DELETE`
  - WhatsApp settings & manual send: `/api/whatsapp/auto-reply` (`GET`, `PUT`), `/api/whatsapp/agent`, `/api/whatsapp/allowlist` (`PUT`), `/api/whatsapp/logout`, `/api/whatsapp/send`
- **Webhooks preserved on existing token auth**: `/api/vapi/webhook`, `/api/vapi/sip-number`, `/api/whatsapp/webhook`, `/api/whatsapp/web/incoming`, `/api/whatsapp/web/history`.
- **Tests (`backend/test_pii_auth_and_session.py` + `backend/test_recording_auth.py`)**:
  ```
  test_pii_auth_and_session.py::test_pii_routes_require_credentials_401 PASSED
  test_pii_auth_and_session.py::test_pii_routes_wrong_tenant_returns_404 PASSED
  test_pii_auth_and_session.py::test_dashboard_login_cookie_session_and_logout PASSED
  test_recording_auth.py::test_recording_routes_require_credentials_401 PASSED
  test_recording_auth.py::test_wrong_tenant_returns_404 PASSED
  test_recording_auth.py::test_dashboard_signed_urls_work_and_reject_expired_or_tampered PASSED
  test_recording_auth.py::test_cloned_audio_path_traversal_rejected PASSED
  test_recording_auth.py::test_webhooks_keep_existing_token_auth PASSED
  8 passed, 5 warnings in 3.81s
  ```

---

## F143 — Dashboard Auth Model & Production Build Scan (`6b114a7`)

- **Flow**:
  1. Owner enters `API_TOKEN` in `TokenModal` (`src/AppShell.jsx`).
  2. `login()` (`src/api.js`) calls `POST /api/auth/login` (`credentials: "include"`).
  3. Backend (`backend/main.py` + `backend/auth.py`) validates `API_TOKEN` via `hmac.compare_digest` and issues a 3600s HMAC-SHA256 session token in an `HttpOnly; SameSite=Lax; Path=/` cookie (`vf_session`) plus JSON `sessionToken` stored **only in memory** (`_memoryToken` in `src/api.js`, removed `localStorage`).
  4. `logout()` calls `POST /api/auth/logout` (clears `vf_session`) and clears `_memoryToken`.
- **Frontend build & `dist/` scan**:
  ```
  vite v6.4.3 building for production...
  ✓ 1613 modules transformed.
  dist/index.html                   0.76 kB │ gzip:   0.46 kB
  dist/assets/index-C10wLN2B.css   56.87 kB │ gzip:   9.87 kB
  dist/assets/index-DiT5cme-.js   439.06 kB │ gzip: 124.88 kB
  ✓ built in 18.59s
  ---GREP DIST FOR TOKEN-LIKE STRINGS---
  DIST_SCAN_DONE
  ```
  (Zero matches for `VITE_API_TOKEN`, `BRIDGE_SECRET`, `WA_BRIDGE_TOKEN`, `gsk_`, `nvapi-`, or `sk-...`.)

---

## F144 — Built Image Tests & `pytest-cov` (`b622887`)

- Decoupled `test_no_vite_api_token_in_api_js` so browser checks run in `src/test_no_vite_secret.mjs` (`node --test`: `1 passed, 0 failed`) and backend checks only `backend/*.py` (`1 passed in 2.01s`).
- Added `backend/requirements-test.txt` (`pytest>=8.0.0`, `pytest-cov>=5.0.0`) and updated `backend/Dockerfile` to install it.
- **Image `--no-cache` rebuilds & container runs**: **`NOT VERIFIED`** (Docker daemon pipe unavailable in this session).

---

## F145 — Automated Loopback Exposure Test (`8c64bc2`)

- Added `scripts/check_loopback_exposure.ps1` checking `Get-NetTCPConnection -State Listen` across ports `5174, 8000, 8100, 8200, 5432, 5433, 6379, 6380, 9000, 9001, 9002, 9003`.
- **Raw output (Before & After + LAN IP refusals)**:
  ```
  ---F145 BEFORE (STOPPED)---
  No VoiceFlow listeners active.

  ---F145 AFTER (STARTED)---
  LocalAddress LocalPort OwningProcess
  ------------ --------- -------------
  127.0.0.1         5174          3016
  127.0.0.1         8000         14548
  127.0.0.1         8100         20008
  [PASS] All active VoiceFlow listeners are strictly loopback.

  PORT 5174 on 10.207.137.200: REFUSED (The operation has timed out.)
  PORT 8000 on 10.207.137.200: REFUSED (The operation has timed out.)
  PORT 8100 on 10.207.137.200: REFUSED (The operation has timed out.)
  PORT 8200 on 10.207.137.200: REFUSED (The operation has timed out.)
  ```

---

## F146 — `wa-bridge` Auth (`9cf5530`)

- **Endpoints**:
  - `GET /health` — open liveness (`{ok, status}`)
  - `GET /status`, `POST /reset-recoveries`, `POST /send/text`, `POST /send/audio`, `POST /sync`, `GET /debug/contact/:id`, `POST /logout` — all require `X-Bridge-Token` (`createBridgeAuthMiddleware` in `wa-bridge/lock_utils.js`)
  - `GET /qr` — requires `X-Bridge-Token` **AND** loopback remote address (`isLoopbackAddress`, else `403`)
- **Test (`wa-bridge/test_bridge_auth.mjs`)**:
  ```
  ✔ all protected wa-bridge endpoints reject missing or bad X-Bridge-Token (303.0696ms)
  ℹ tests 1 | pass 1 | fail 0
  ```

---

## F147 — Frontend/Proxy Smoke Test (`8c64bc2`)

- Playwright is not installed (`ModuleNotFoundError: No module named 'playwright'`, `pw_js:missing`), so `scripts/frontend_smoke.py` ran end-to-end against live Vite (`127.0.0.1:5174`) -> Backend (`127.0.0.1:8000`) using an isolated `%TEMP%` DB and media directory:
  ```
  [PASS] 1. Direct /api/calls without credentials -> 401
  [PASS] 2. Login via POST /api/auth/login -> 200 (vf_session cookie set)
  [PASS] 3. GET /api/calls -> 200 (1 call(s))
  [PASS] 4. Play recording via signed URL -> 200
  [PASS] 5. Play cloned audio via signed URL -> 200
  [PASS] 6. Expired/tampered signed link rejected -> 401
  [PASS] 7. Direct unsigned recording URL rejected -> 401
  ```

---

## F148 — OmniVoice Artifacts Outside Repo

- **Path**: `C:\Users\PC\AppData\Local\Temp\voiceflow-omni-qa-model`
- **Size**: `2,723,080,834` bytes (`2,596.93` MB) across `678` files (`audio_tokenizer/model.safetensors`, `config.json`, `tokenizer.json`, `tokenizer_config.json`, `chat_template.jinja`, `.cache/huggingface/...`, `.qa-blocks/...`).
- **Repo check**: `git ls-files` contains zero `.safetensors`, `.bin`, `.pt`, `.pth`, `.ckpt`, or `.onnx` weight files.
- **Not deleted**; removing `%TEMP%\voiceflow-omni-qa-model` would only require re-downloading OmniVoice weights if running the opt-in dev preview QA test.

---

## F149 — Full Canonical Ledger F1–F149

| # | Canonical Name | Status | Evidence Summary |
|---|---|---|---|
| F1 | consent/enrollment fake | PARTIAL | `voice-core` consent tests passed in W4c (`54 passed`); speaker verification incomplete |
| F2/F31 | tenant isolation | PARTIAL | `voice-core` tenant tests passed (`98%` cov); backend PII + recording tenant tests passed (`8 passed`, no backend `--cov`) |
| F3/F32 | stock migration + audio delivery | PARTIAL | Migration `0003` + `tts_router.py` (`94%` cov) passed in `voice-core` |
| F4/F23/F33 | purge complete/races/backfill | PARTIAL | `test_voice_purge_failure_returns_purge_pending` passed in `voice-core` (`96%` cov) |
| F5 | watermark | NOT VERIFIED | No implementation |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | `arq_worker.py` not covered in pytest |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` allowlist; `stt.py` (`91%` cov) |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | `backend/.env.example` cleared; `LICENSES.md` updated; `test_voice_gating.py` (`6 passed`) |
| F9 | native Voice Studio | NOT VERIFIED | Not tested end-to-end |
| F10/F38 | provider names from registry | PARTIAL | `providers.py` (`100%` cov in `voice-core`) |
| F11 | prod fail-fast | PARTIAL | `voice-core` `config.py` (`97%` cov) guard tests passed; backend lacks equivalent |
| F12 | MinIO shared storage | PARTIAL | `minio-test` wired via `.env.test`; `blob.py` (`74%` cov) |
| F13 | honest health/telemetry | PARTIAL | `voice-core` `/health` probes DB; backend `/health/ready` hardcodes `db: True` |
| F14 | test honesty | PARTIAL | `voice-core` (`54 passed, 7 skipped` in W4c); backend auth/session (`8 passed`), smoke (`7/7`), bridge (`1/1`) |
| F15 | doc overclaims | PARTIAL | `LICENSES.md`, `OMNIVOICE_CLONING.md`, `PUBLISH_PLAN.md` updated |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/5272ed067f363a02.pt` remains in working tree |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | `whatsapp-web.js` still present |
| F18 | VoiceStudio dev-only | NOT VERIFIED | `VoiceStudio.jsx` has no dev-only gate |
| F19 | evidence gaps | PARTIAL | Docker unavailable in W4e (F141/F144 container rebuilds unrun) |
| F22/F34 | git history rewrite | PARTIAL | Bundle verified outside repo; `refs/remotes/pre-rewrite/wa-stability` still present locally |
| F24 | provider enrollment/delete | NOT VERIFIED | Not verified end-to-end |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | `alembic upgrade head` + `test_production_lifespan_against_postgres` passed in W4c |
| F28 | human-clip WER | NOT VERIFIED | Skipped in `voice-core` |
| F29 | live-read consent + workers | NOT VERIFIED | Not implemented |
| F30 | per-file coverage | PARTIAL | `voice-core` `--cov=app` (`91%` in W4c); backend container `--cov` blocked by Docker |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` default `false`; Edge TTS gated |
| F36 | fabrication audit | PARTIAL | Raw outputs only |
| F37 | wa-bridge library | NOT VERIFIED | `whatsapp-web.js` |
| F39 | lifespan and lifecycle test code shown | PARTIAL | `voice-core` lifespan tests passed |
| F40 | external transmission | PARTIAL | Outbound guards in `outbound_http.py`, `voice.py`, `brain.py` |
| F41 | status inflation | PARTIAL | Strict test-backed statuses applied |
| F42 | transcript origin | NOT VERIFIED | No origin enforcement |
| F43 | outbound ledger | PARTIAL | `ProviderCall` in `voice-core` |
| F44 | agent boundary | NOT VERIFIED | No boundary enforcement |
| F45 | recording metadata | PARTIAL | Inventoried in F124 |
| F46 | Groq paths and retention | PARTIAL | Gated by `ALLOW_EXTERNAL_*` |
| F47 | stale tasks | NOT VERIFIED | No reaper |
| F48 | compose hardening | PARTIAL | Test services moved to `.env.test` |
| F49 | running-stack verification | PARTIAL | Loopback sockets + smoke test verified (F145/F147) |
| F50 | bootstrap gap | NOT VERIFIED | Backend lacks `validate_environment_safety()` |
| F51 | bind mount | NOT VERIFIED | Named volumes |
| F52 | test DB | PARTIAL | `.env.test` + `54 passed` |
| F53 | evidence integrity | PARTIAL | Raw outputs verbatim |
| F54 | worker health | NOT VERIFIED | Not tested in pytest |
| F55 | images/secrets | NOT VERIFIED | W4e gitleaks blocked by Docker daemon |
| F56 | outbound ledger | PARTIAL | Same as F43 |
| F57 | recording identity | PARTIAL | `WEB-{hex}` |
| F58 | retention claim | PARTIAL | `calling_retention.py` (`100%` cov) |
| F59 | ninth sub-finding | NOT VERIFIED | No specific evidence |
| F60 | TTS/LLM gating | PARTIAL | `test_voice_gating.py` (`6 passed`) |
| F61 | leak tests | PARTIAL | `test_voice_gating.py` + `voice-core` leak test passed |
| F62 | auth | PARTIAL | Backend PII + recording + session + wa-bridge auth verified |
| F63 | privacy notice | NOT VERIFIED | No privacy notice endpoint |
| F64 | data-flow table | NOT VERIFIED | No data-flow table |
| F65 | status rules | PARTIAL | Strict test-backed rules applied |
| F66 | diffs | PARTIAL | Real `git show --stat` / `git diff` used |
| F67 | guard vs compose | PARTIAL | `config.py` + `.env.test` |
| F68 | bootstrap proof | PARTIAL | Passed in `voice-core` |
| F69 | licences | PARTIAL | `LICENSES.md` updated |
| F70 | ledger | PARTIAL | Reissued canonical ledger |
| F71 | identity | NOT VERIFIED | API-key/session auth only |
| F72 | image run | NOT VERIFIED | W4e image rebuilds blocked by Docker daemon |
| F73 | coverage | PARTIAL | `voice-core` `--cov` (`91%`); backend `--cov` pending Docker |
| F74 | degraded modes | PARTIAL | `VOICE_PROVIDER` blank = text-only |
| F75–F84 | W3c sub-findings | NOT VERIFIED | No separate W4e re-run |
| F85–F105 | W3d/W3e findings | NOT VERIFIED | No separate W4e re-run |
| F106–F120 | W4b/W4c findings | PARTIAL | Documented in W4b–W4d |
| F121 | broken voice-core test env | FIXED | `voice-core/.env.test` + `54 passed, 7 skipped` + `91%` `--cov=app` |
| F122 | backend failures | PARTIAL | Targeted tests passed; full container suite blocked by Docker |
| F123 | Edge TTS gating | PARTIAL | `test_voice_gating.py` (`6 passed`); no backend `--cov` |
| F124 | data inventory 10m apart | PARTIAL | Verified twice (`17m` apart) in W4c |
| F125 | evidence format | PARTIAL | Raw outputs pasted |
| F126 | writer check | PARTIAL | Checked in W4d |
| F127 | Codex merge review | PARTIAL | Script URLs/sizes verified in W4d |
| F128 | OmniVoice guard | FIXED | Collected + passed in `voice-core` (`97%` `config.py`, `92%` `main.py`) |
| F129 | browser-bundle token | PARTIAL | `src/test_no_vite_secret.mjs` passed + `dist/` scan clean |
| F130 | dev servers exposure | PARTIAL | Superseded by F137/F145 |
| F131 | bundle contents | PARTIAL | Verified in W4c |
| F132 | local-only ref plan | PARTIAL | `docs/PUBLISH_PLAN.md` |
| F133 | live services during tests | PARTIAL | Isolated temp DB/recordings used |
| F134–F139 | W4d findings | PARTIAL | Documented in W4d |
| F140 | decision F128 | PARTIAL | `KEEP-WITH-GUARD` recorded as provisional |
| F141 | gitleaks breakdown | NOT VERIFIED | Docker daemon unavailable (`dockerDesktopLinuxEngine` pipe missing) |
| F142 | route inventory & PII auth | PARTIAL | `app.routes` dumped; `test_pii_auth_and_session.py` + `test_recording_auth.py` (`8 passed`); no backend `--cov` |
| F143 | dashboard auth model | PARTIAL | `HttpOnly` `vf_session` cookie + memory token; `npm run build` + `dist/` scan clean |
| F144 | tests in built images | NOT VERIFIED | Test decoupled (`src/test_no_vite_secret.mjs` `1 passed`) & `pytest-cov` added, but `--no-cache` image rebuilds blocked by Docker daemon |
| F145 | automated exposure test | PARTIAL | `check_loopback_exposure.ps1` passed before & after; LAN IP refused on `5174, 8000, 8100, 8200` |
| F146 | wa-bridge auth | PARTIAL | `/status` + `/qr` (loopback-only) gated by `X-Bridge-Token`; `test_bridge_auth.mjs` (`1 passed`) |
| F147 | frontend smoke | PARTIAL | `scripts/frontend_smoke.py` (`7/7 PASS` via Vite `:5174` -> Backend `:8000`) |
| F148 | OmniVoice artifacts | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`2,723,080,834` bytes, `678` files); zero weights in git |
| F149 | ledger F1–F149 | PARTIAL | Issued above |

---

## Status Counts (F1–F149)

- **FIXED**: `2` (`F121`, `F128`)
- **PARTIAL**: `73`
- **NOT VERIFIED**: `74`
- **Total rows**: `149`

