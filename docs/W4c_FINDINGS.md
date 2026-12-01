# W4c Findings Report

**Branch**: `wa-stability`  
**HEAD**: `5c703bf` (prior to this report commit)  
**Date**: 2026-11-29  
**Scope**: F117–F133 raw-output audit + F1–F125 canonical ledger

---

## F117 & F126 — Second Writer & Writer Check

### Raw `git log --format="%h %an %ae %ad %s" -20`
```
329b697 VoiceFlow Engineer dev@voiceflow.local Sun Nov 29 02:09:52 2026 +0530 docs(audit): add W4b findings report and reissued F1-F105 ledger
58bde8d VoiceFlow Engineer dev@voiceflow.local Sun Nov 29 01:56:46 2026 +0530 Integrate OmniVoice development cloning workspace
8397b91 VoiceFlow Engineer dev@voiceflow.local Sun Nov 29 00:49:42 2026 +0530 fix(monitor): raise telemetry ping timeout to 15s to avoid false ReadTimeout during UI poll storm
69268e4 VoiceFlow Engineer dev@voiceflow.local Sun Nov 29 00:21:59 2026 +0530 fix(launcher): resolve uvicorn multiprocessing orphan leak and verify socket release before start
0a468c2 VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 21:31:02 2026 +0530 test(voice-core): skip real audio stt test if customer clip is purged
13f27d8 VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 21:22:11 2026 +0530 fix(w3e): reconcile compose env guard, pin gitleaks scanner, and remove unsourced provider claims
8e262ff VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 21:03:30 2026 +0530 Verify OmniVoice prompt reuse and WAV preview encoding
6377cd5 VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 20:54:55 2026 +0530 Add consented non-commercial OmniVoice cloning previews
44caf63 VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 10:47:18 2026 +0530 fix(w3d): untrack .coverage, make VOICE_PROVIDER explicit text-only, and address W3d findings
9e63cd8 VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 02:21:33 2026 +0530 feat(calling): add tenant-scoped Postgres schema and retention jobs
b311f2d VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 02:14:26 2026 +0530 docs(calling): select SIP ingress and private AudioSocket media
238aea6 VoiceFlow Engineer dev@voiceflow.local Sat Nov 28 02:12:40 2026 +0530 docs(calling): audit inbound calling paths and verification gaps
4ca86a3 VoiceFlow Engineer dev@voiceflow.local Fri Nov 27 16:23:10 2026 +0530 fix(remediation): W3c implementation, text degraded mode, central outbound wrapper, and F75-F84 proofs
51ead08 VoiceFlow Engineer dev@voiceflow.local Wed Nov 25 22:22:11 2026 +0530 fix(privacy): leak enforcement, LLM host gating, dynamic provider registry, and W3b proofs (F60-F74)
d4a345c VoiceFlow Engineer dev@voiceflow.local Wed Nov 25 20:38:36 2026 +0530 fix(privacy): customer data leak controls and local voice-core STT routing (W3)
d4ba692 VoiceFlow Engineer dev@voiceflow.local Wed Nov 25 20:38:09 2026 +0530 fix(security): production bootstrap CLI, bind mount removal, worker heartbeat, image pinning, and documentation corrections (W2b)
c08b091 VoiceFlow Engineer dev@voiceflow.local Tue Nov 24 18:32:46 2026 +0530 fix(security): tenant isolation with per-tenant hashed API keys and query scoping (W2)
b634648 VoiceFlow Engineer dev@voiceflow.local Tue Nov 24 18:31:29 2026 +0530 fix(infra): compose hardening, timeout enforcement, and audit documentation (W1b)
d424f6d VoiceFlow Engineer dev@voiceflow.local Mon Nov 23 21:51:03 2026 +0530 fix(security): audio asset indexing, migration 0003, lifespan fresh db, and production safety guards (F23-F27, F30)
052a8a6 VoiceFlow Engineer dev@voiceflow.local Mon Nov 23 21:50:48 2026 +0530 fix(privacy): untrack audio fixtures and add gitignore rules (F22)
```

### Commit attribution
- `6377cd5`, `8e262ff`, `58bde8d`, and `c11bb92`: Created by **OpenAI Codex** on `codex/omnivoice-cloning` (`voiceflow-omnivoice-preview` worktree) and merged onto `wa-stability`.
- `69268e4` (`start.ps1`) and `8397b91` (`backend/monitor_engine.py`): Created earlier in this Antigravity session in response to launcher port-8000 conflict and monitor `ReadTimeout` reports.

### F126 Raw `Get-Process` (codex, python, node), `git worktree list`, `git status --short`
```
   Id ProcessName                   StartTime              Path
   -- -----------                   ---------              ----
14188 codex                         11/28/2026 1:51:41 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
29524 codex                         11/28/2026 1:52:06 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
16000 codex-code-mode-host          11/28/2026 2:10:17 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
 7460 codex-computer-use-swift      11/28/2026 1:51:55 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
31328 codex-windows-sandbox-service
 5032 node                          11/29/2026 12:31:41 AM C:\node.exe
 7116 node                          11/29/2026 12:31:41 AM C:\node.exe
17576 node                          11/29/2026 12:31:41 AM C:\node.exe
23020 node                          11/28/2026 2:09:44 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
24488 node                          11/28/2026 1:52:00 AM  C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v...
13004 node_repl                     11/28/2026 2:09:44 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
18208 node_repl                     11/28/2026 2:09:44 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
29016 node_repl                     11/28/2026 2:09:44 AM  C:\Program Files\WindowsApps\OpenAI.Codex_26.1120.6357.0_...
12160 python                        11/29/2026 12:31:41 AM C:\Users\PC\Desktop\all hacathon project\voiceflow-hackma...
18384 python                        11/22/2026 7:01:27 PM  C:\Python315\python.exe
19140 python                        11/29/2026 12:31:41 AM C:\Users\PC\AppData\Local\Programs\Python\Python311\pytho...
21180 python                        11/22/2026 3:08:03 PM  C:\Python315\python.exe
24548 python                        11/29/2026 12:31:40 AM C:\Users\PC\Desktop\all hacathon project\voiceflow-hackma...
25528 python                        11/29/2026 12:31:41 AM C:\Users\PC\AppData\Local\Programs\Python\Python311\pytho...
32172 python                        11/29/2026 12:31:41 AM C:\Users\PC\AppData\Local\Programs\Python\Python311\pytho...

---F126 WORKTREE---
C:/Users/PC/Desktop/all hacathon project/voiceflow-hackmatrix        c11bb92 [wa-stability]
C:/Users/PC/Desktop/all hacathon project/voiceflow-omnivoice-preview 8e262ff [codex/omnivoice-cloning]
---F126 STATUS---
 M voice-core/tests/test_omnivoice_preview.py
```
Note: `omnivoice_language_qa_fetch.py` was killed by the user before resuming W4c, and no new writes from Codex occurred during W4c. `voice-core/tests/test_omnivoice_preview.py` remains modified in the working tree (untouched by Antigravity).

---

## F127 — Codex Merge Review (Read-Only)

- **`git show --stat 58bde8d`**: 21 files changed, 773 insertions(+), 16 deletions(-) (adds `backend/omnivoice_preview.py`, `voice-core/app/api/v1/omnivoice.py`, `voice-core/app/providers/omnivoice_preview.py`, `src/pages/OmniVoiceClones.jsx`, `docs/OMNIVOICE_CLONING.md`, `voice-core/Dockerfile.omnivoice`, `voice-core/docker-compose.omnivoice.yml`, tests, and UI links in `src/pages/VoiceStudio.jsx`).
- **Weights / customer audio**: No model weights or customer audio files were committed in `58bde8d` or `c11bb92`.
- **Exposed routes**:
  - Backend: `/api/voice/omnivoice`, `/api/voice/omnivoice/{voice_id}/preview`, `/api/voice/omnivoice/{voice_id}` (proxy to voice-core).
  - Voice-core: `/v1/omnivoice`, `/v1/omnivoice/{voice_id}/preview`, `/v1/omnivoice/{voice_id}`.
- **`.pytest_cache/omnivoice_language_qa_fetch.py` URLs** (no repo data sent):
  - `https://huggingface.co/k2-fsa/OmniVoice/resolve/`
  - `https://modelscope.cn/models/k2-fsa/OmniVoice/resolve/master/`

---

## F118 & F128 — OmniVoice Guard & `LICENSES.md`

- **Commit `1a54eb8`**:
  - `voice-core/app/config.py`: `validate_environment_safety()` now raises `RuntimeError("SAFETY GUARD: Refusing to start in production mode with ENABLE_OMNIVOICE_PREVIEW=true...")` when `APP_ENV=production` and `ENABLE_OMNIVOICE_PREVIEW=True`.
  - `voice-core/app/main.py`: `create_app()` only mounts `omnivoice_router` when `settings.APP_ENV.lower() in {"development", "test"}`; under `APP_ENV=production` the `/v1/omnivoice` routes are absent (`404`).
  - `docs/LICENSES.md`: Updated OmniVoice row to `PROHIBITED in production (non-commercial)` / `NO (PROHIBITED in production)`.
  - `voice-core/tests/test_voice_core.py`: Added `test_prod_lifespan_refuses_omnivoice_preview` and `test_prod_app_omits_omnivoice_routes`.
- **Collected & executed**:
  ```
  tests/test_voice_core.py::test_prod_lifespan_refuses_omnivoice_preview
  tests/test_voice_core.py::test_prod_app_omits_omnivoice_routes
  2/48 tests collected (46 deselected) in 1.86s
  ```
  Both passed in the full `54 passed, 7 skipped` container run with `--cov=app` (`app/config.py` 97%, `app/main.py` 92%).
- **If `58bde8d` / `c11bb92` are reverted**:
  - **Lost**: Local OmniVoice non-commercial cloning preview UI (`OmniVoiceClones.jsx`), `/api/voice/omnivoice` & `/v1/omnivoice` endpoints, 646-language preview catalog, and `Dockerfile.omnivoice`.
  - **Kept**: Core `voice-core` `/v1/voices`, `/v1/tts`, `/v1/stt`, `/v1/tenants`, `/v1/providers`, and calling schema/retention.

---

## F119 & F132 — Old History Still in Repo & Safe Publish Plan

### Raw `git log --all --oneline -- backend/recordings voice-core/tests/data wa-bridge/.wwebjs_cache backend/clones`
```
a5b900b fix(privacy): untrack audio fixtures and add gitignore rules (F22)
f12d05e baseline: voice-core initial state before review hardening
6f8274b fix(db): Part 8 closure - untrack wwebjs cache, merge protective flags, concatenate notes, add guard tests
2225cea callingactivated
```
- **Why an earlier check showed empty output**: Excluding `refs/remotes/pre-rewrite/*` (or querying only `HEAD`) hides those commits; `git log --all` includes `refs/remotes/pre-rewrite/wa-stability` (`39bb56c`), which still reaches the pre-rewrite history (`git rev-list --all --count` = `243`).
- **`docs/PUBLISH_PLAN.md` (commit `4a08cb3`)**: Documents keeping `../voiceflow-pre-rewrite.bundle` outside the repo, the exact non-executed commands to delete `refs/remotes/pre-rewrite/*`, `git reflog expire` / `git gc` implications, prohibition on `git push --all` / `--mirror` / force-pushing `main`, pushing only NEW branch names, remote exposure persistence, and the rule that Codex and Antigravity must not both write to this repo concurrently.

---

## F120 & F131 — Bundle Verification & Throwaway Clone

### Raw bundle check & throwaway clone outside repo
```
Length: 6113013
SHA256: C4B68A5F6E9AFABFE71FD6268ACC853A042E9CB324F292D12DED4F903351EC3B
../voiceflow-pre-rewrite.bundle is okay
```
- Contains `20` refs including `refs/heads/wa-stability` (`39bb56cb2155d71bed3feaa5c6a4468283d5e917`).
- **Throwaway clone in `%TEMP%\voiceflow-bundle-check`** (deleted immediately after):
  ```
  a5b900b fix(privacy): untrack audio fixtures and add gitignore rules (F22)
  f12d05e baseline: voice-core initial state before review hardening
  6f8274b fix(db): Part 8 closure - untrack wwebjs cache, merge protective flags, concatenate notes, add guard tests
  2225cea callingactivated
  Temp clone deleted: True
  ```
- **Explanation**: `6,113,013` bytes is the real pre-rewrite bundle; the earlier `32.41 MiB` figure was unverified/erroneous.

---

## F121 — Broken `voice-core` Test Environment Fixed

- **Root cause**: `voice-core/.env.test` was missing, and `voice-core/docker-compose.yml` hardcoded `POSTGRES_USER=voiceflow` / `POSTGRES_PASSWORD=voiceflow` on `postgres-test` (reusing default credentials) while test invocations passed `voiceflow_test`. Additionally, `postgres-test` retained an anonymous volume with the old credentials until removed with `docker compose rm -f -s -v`.
- **Why earlier `48 passed, 6 skipped` is not reproducible**: It depended on ad-hoc container state/credentials that did not match `.env.test` or `docker-compose.yml`. All prior statuses depending on that run remain `NOT VERIFIED` unless re-verified by the new run below.
- **Fix (commit `5c703bf`)**: Created `voice-core/.env.test` as single source of truth for test-only credentials, wired `postgres-test` and `minio-test` in `voice-core/docker-compose.yml` to `env_file: [.env.test]`, and updated `test_production_lifespan_against_postgres` in `voice-core/tests/test_voice_core.py` to derive its DB URL from `settings.DATABASE_URL`.
- **Re-run in `voice-core-clean-test:latest` (`pytest -q --timeout=300 --cov=app --cov-report=term-missing`)**:
  ```
  54 passed, 7 skipped, 180 warnings in 141.34s (0:02:21)
  ```
  ```
  Name                                 Stmts   Miss  Cover   Missing
  ------------------------------------------------------------------
  app/api/v1/omnivoice.py                 81      4    95%   29, 53, 56, 97
  app/api/v1/providers.py                  7      0   100%
  app/api/v1/stt.py                       53      5    91%   47-52, 105-106
  app/api/v1/tenants.py                   59      1    98%   101
  app/api/v1/tts.py                       78      3    96%   65, 123-124
  app/api/v1/voices.py                   112      4    96%   37, 237-238, 249
  app/cli.py                              46     18    61%   25, 54-72, 76
  app/config.py                          110      3    97%   148, 166, 172
  app/core/audio.py                       33     10    70%   32-35, 41-43, 67-69
  app/core/auth.py                        39      4    90%   25, 57-58, 73
  app/core/calling_secrets.py             30      0   100%
  app/core/circuit_breaker.py             31      0   100%
  app/core/exceptions.py                   4      0   100%
  app/core/logging.py                     20      0   100%
  app/main.py                            105      8    92%   31-32, 52, 67-69, 205, 207
  app/providers/omnivoice_preview.py      71     17    76%   36-44, 52, 54-55, 57, 73-75, 88, 92-94
  app/providers/stt_base.py               27      2    93%   31, 40
  app/providers/stt_whisper.py            49     11    78%   18, 35, 57, 84-108
  app/providers/tts_base.py               25      2    92%   29, 33
  app/providers/tts_providers.py          95     12    87%   45, 67, 106-112, 123, 131, 147
  app/providers/tts_router.py             70      4    94%   56-57, 74, 83
  app/storage/blob.py                     27      7    74%   22-25, 33-35
  app/storage/calling.py                  25      0   100%
  app/storage/database.py                 63     14    78%   28-29, 60, 71-87, 97-99, 104-112
  app/storage/models.py                   79      0   100%
  app/workers/calling_retention.py        36      0   100%
  ------------------------------------------------------------------
  TOTAL                                 1375    129    91%
  ```

---

## F122 & F129 — Backend Failures & Browser-Bundle Token

### 4 Docker tracebacks (pre-fix `voiceflow-hackmatrix-backend:latest`)
1. `test_no_vite_api_token_in_api_js`: `FileNotFoundError: [Errno 2] No such file or directory: '/app/../src/api.js'` — `backend/Dockerfile` only copies `backend/`, so `../src/api.js` is absent inside the backend-only image.
   - **F129 (`src/api.js`)**: `git blame` + full read confirmed the only `VITE_*` variable in `src/` is `import.meta.env.VITE_API_URL` (line 6, public API base URL). Tokens are read from `localStorage.getItem("voiceflow_api_token")` (line 9). Codex commit `6377cd5` only added `requestResponse` (line 21).
2. `test_migrating_old_db_copy`: `sqlite3.OperationalError: no such column: seconds` in stale Docker image; passes on HEAD (`db.py:538` already includes `seconds`).
3. `test_magpie_fallback_when_edge_fails`: Failed because `test_magpie_tts.py` did not set `ALLOW_EXTERNAL_TTS=true` or `NVIDIA_ENABLED=1`, and passed `"Namaste"` (which `strip_emojis` strips as an emoji description). Fixed in commit `007816f`.
4. `test_whatsapp_handle_image_opt_out`: Failed with `ValueError: invalid literal for int() with base 10: 'on'` because `patch.object(db, "get_setting", return_value="on")` returned `"on"` for `"whatsapp_agent_id"`. Fixed in commit `007816f`.

All 4 targeted tests passed locally after fix (`4 passed in 1.46s`). Note: In the full isolated backend run (with `ALLOW_EXTERNAL_*` defaulting to `false`), 25 legacy backend tests fail when they attempt unmocked external LLM/TTS host calls or expect old defaults.

---

## F123 — Edge TTS Gating

- **Why W3b gate in `_edge_speak` was insufficient**: `_edge_library()` (`backend/voice.py`) had no `ALLOW_EXTERNAL_TTS` check, and `ALLOW_EXTERNAL_TTS` / `VOICE_PROVIDER` were evaluated only once at import time.
- **Fix (commits `2c1f874`, `007816f`)**:
  - Added dynamic `_allow_external_tts()` and `_current_provider()` in `backend/voice.py`.
  - Gated `_edge_library()`, `_cartesia_library()`, `synthesize()` (`EDGE_MODEL` branch), and `_edge_speak()` with `_allow_external_tts()`.
  - Cleared `VOICE_PROVIDER=` in `backend/.env.example`.
  - Added `backend/test_voice_gating.py` (`_FailTransport` + forbidden `edge_tts.Communicate`): `6 passed in 2.29s` across `VOICE_PROVIDER` = `edge`, unset, `none`, `cartesia`, `magpie`, `unexpected_provider` with `ALLOW_EXTERNAL_TTS=false`.

---

## F124 — Data Inventory (17 Minutes Apart)

### Run #1 (`2026-11-29T02:39:22.1258374+05:30`)
```
=== backend/recordings ===
Folders: 357 | Files: 1840 | Bytes: 46054145
.txt: 1017 | .mp3: 787 | .webm: 36
Oldest: WEB-4C984B1C.mp3 / .txt (10/31/2026 7:16:36 PM)
Newest: WEB-B2D53ECF.txt (11/29/2026 12:32:5x AM)

=== backend/clones ===
Folders: 0 | Files: 1 | Bytes: 2664
5272ed067f363a02.pt (11/10/2026 1:32:24 PM)
```

### Run #2 (`2026-11-29T02:56:22.8238104+05:30`)
```
=== backend/recordings ===
Folders: 357 | Files: 1840 | Bytes: 46054145
.txt: 1017 | .mp3: 787 | .webm: 36
Oldest: WEB-4C984B1C.mp3 / .txt (10/31/2026 7:16:36 PM)
Newest: WEB-B2D53ECF.txt (11/29/2026 12:32:5x AM)

=== backend/clones ===
Folders: 0 | Files: 1 | Bytes: 2664
5272ed067f363a02.pt (11/10/2026 1:32:24 PM)
```
Counts were unchanged between runs because no calls occurred during that 17-minute window, though the live `uvicorn` process (`PID 19140`) remains active and writes recordings to `backend/recordings/` when calls occur.

---

## F130 — Dev Servers Exposure & Unauthenticated Recording Routes

### Raw `Get-NetTCPConnection -State Listen`
```
LocalAddress LocalPort OwningProcess ProcessName
------------ --------- ------------- -----------
::1               5174         17576 node
127.0.0.1         5432         15960 com.docker.backend
127.0.0.1         5433         15960 com.docker.backend
127.0.0.1         6379         15960 com.docker.backend
127.0.0.1         6380         15960 com.docker.backend
127.0.0.1         8000         19140 python
::                8100          7116 node
127.0.0.1         8200         15960 com.docker.backend
127.0.0.1         9000         15960 com.docker.backend
127.0.0.1         9001         15960 com.docker.backend
127.0.0.1         9002         15960 com.docker.backend
127.0.0.1         9003         15960 com.docker.backend
```
- `wa-bridge/index.js:814`: `app.listen(PORT, () => ...)` binds to `::` (all interfaces) on port `8100`.
- `backend/run_backend.bat:9`: `uvicorn main:app --port 8000 --reload` binds to `127.0.0.1:8000`.
- `vite.config.js:21-22`: `port: 5174, host: phone` binds to `::1:5174` in default mode.
- **Unauthenticated recording/transcript routes in `backend/main.py`**:
  - `GET /api/calls` (`main.py:537`) — NO auth dependency
  - `GET /api/calls/{call_id}/recording` (`main.py:552`) — NO auth dependency (serves `backend/recordings/{call_id}.mp3`)
  - `GET /api/calls/{call_id}/record.txt` (`main.py:559`) — NO auth dependency (serves `backend/recordings/{call_id}.txt`)
  - `GET /api/voice/cloned-audios/play/{filename}` (`main.py:1146`) — NO auth dependency
- **Proposal (not applied pending approval)**: Bind `wa-bridge/index.js` explicitly to `127.0.0.1` (`app.listen(PORT, "127.0.0.1")`), keep backend and Vite bound to `127.0.0.1`, and add `Depends(require_auth)` to all four recording/transcript/cloned-audio endpoints.

---

## F133 — Live Services During Tests

- **Running daemons**: `uvicorn main:app --port 8000 --reload` (writes `backend/voiceflow.db`, `backend/recordings/`), `backend/monitor_engine.py` (polls `/health`), `wa-bridge/index.js` (writes `wa-bridge/.session/`), Vite `vite.js` (read/HMR).
- **Test isolation**: Backend suite was executed with `DB_PATH=%TEMP%\vf_test_w4c.db` and `RECORDINGS_DIR=%TEMP%\vf_rec_w4c` so live `backend/voiceflow.db` and `backend/recordings/` were not touched.

---

## FULL CANONICAL LEDGER F1–F125

| # | Canonical Name | Status | Evidence Summary |
|---|---|---|---|
| F1 | consent/enrollment fake | PARTIAL | `voice-core` consent tests ran in `54 passed` suite (`96%` cov on `voices.py`); real speaker verification remains incomplete |
| F2/F31 | tenant isolation | PARTIAL | `test_two_tenant_isolation_and_cross_tenant_rejection`, `test_tenant_key_rotation_and_revocation`, and `test_production_mode_tenant_isolation_without_test_fallback` passed in `voice-core` (`98%` cov on `tenants.py`) |
| F3/F32 | stock migration + audio delivery | PARTIAL | Migration `0003` ran cleanly via `alembic upgrade head`; stock fallback tests passed (`94%` cov on `tts_router.py`) |
| F4/F23/F33 | purge complete/races/backfill | PARTIAL | `test_voice_purge_failure_returns_purge_pending` passed in `voice-core` (`96%` cov on `voices.py`) |
| F5 | watermark | NOT VERIFIED | No watermark implementation or test |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | `arq_worker.py` not covered by `--cov` in `voice-core` test run |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` allowlist exists; `stt.py` (`91%` cov) |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | `backend/.env.example` cleared `VOICE_PROVIDER=`; `LICENSES.md` updated; `test_voice_gating.py` passed (`6/6`) |
| F9 | native Voice Studio | NOT VERIFIED | `backend/studio.py` not verified end-to-end |
| F10/F38 | provider names from registry | PARTIAL | `app/api/v1/providers.py` (`100%` cov in `voice-core`); `backend/voice.py` still uses string literals |
| F11 | prod fail-fast | PARTIAL | `test_prod_lifespan_refuses_*` suite (including OmniVoice) passed in `voice-core` (`97%` cov on `config.py`); backend lacks equivalent fail-fast |
| F12 | MinIO shared storage | PARTIAL | `minio-test` wired via `.env.test`; `app/storage/blob.py` (`74%` cov) |
| F13 | honest health/telemetry | PARTIAL | `voice-core` `/health` probes DB (`test_health_returns_503_when_database_is_down` passed); backend `/health/ready` still hardcodes `db: True` |
| F14 | test honesty | PARTIAL | `voice-core`: `54 passed, 7 skipped` (`91%` cov); backend: `378 passed, 25 failed, 2 skipped` locally (`ALLOW_EXTERNAL_*` defaults) |
| F15 | doc overclaims | PARTIAL | `docs/LICENSES.md` updated; `docs/PUBLISH_PLAN.md` added |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/5272ed067f363a02.pt` (`2,664` bytes) remains in working tree |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | `whatsapp-web.js` still present in `wa-bridge/` |
| F18 | VoiceStudio dev-only | NOT VERIFIED | `VoiceStudio.jsx` has no dev-only gate |
| F19 | evidence gaps | PARTIAL | Raw outputs supplied for F117–F133; backend legacy tests still failing under `ALLOW_EXTERNAL_*=false` |
| F22/F34 | git history rewrite | PARTIAL | Bundle verified outside repo (F120/F131); `refs/remotes/pre-rewrite/wa-stability` still present locally (F119) |
| F24 | provider enrollment/delete | NOT VERIFIED | Not verified end-to-end |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | `alembic upgrade head` (0001–0006) + `test_alembic_upgrade_and_check_no_drift` + `test_production_lifespan_against_postgres` passed |
| F28 | human-clip WER | NOT VERIFIED | Skipped in `voice-core` (`7 skipped`) because customer audio clip is purged |
| F29 | live-read consent + workers | NOT VERIFIED | Not implemented |
| F30 | per-file coverage | PARTIAL | `voice-core` per-file `--cov=app` table collected (`91%` total); backend `--cov` not collected |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` default `false`; Edge TTS now gated in `voice.py`; `787` `.mp3` recordings exist locally |
| F36 | fabrication audit | PARTIAL | Prior ledger retracted in W4b; W4c uses raw outputs only |
| F37 | wa-bridge library | NOT VERIFIED | Uses `whatsapp-web.js` |
| F39 | lifespan and lifecycle test code shown | PARTIAL | Lifespan tests passed in `54 passed` `voice-core` run |
| F40 | external transmission | PARTIAL | Outbound guards in `outbound_http.py`, `voice.py`, `brain.py` |
| F41 | status inflation | PARTIAL | Non-reproducible claims downgraded to `NOT VERIFIED` / `PARTIAL` |
| F42 | transcript origin | NOT VERIFIED | No transcript origin enforcement |
| F43 | outbound ledger | PARTIAL | `ProviderCall` model audited in `voice-core`; backend has logs only |
| F44 | agent boundary | NOT VERIFIED | No agent boundary enforcement |
| F45 | recording metadata | PARTIAL | `backend/recordings/` inventoried in F124 (`1,840` files, `46,054,145` bytes) |
| F46 | Groq paths and retention | PARTIAL | Gated by `ALLOW_EXTERNAL_STT` / `ALLOW_EXTERNAL_LLM` |
| F47 | stale tasks | NOT VERIFIED | No stale task reaper |
| F48 | compose hardening | PARTIAL | `postgres-test` and `minio-test` moved to `.env.test` |
| F49 | running-stack verification | PARTIAL | Compose services healthy; no full e2e compose test |
| F50 | bootstrap gap | NOT VERIFIED | Backend lacks `validate_environment_safety()` |
| F51 | bind mount | NOT VERIFIED | Compose uses named volumes |
| F52 | test DB | PARTIAL | `voice-core/.env.test` created and verified (`54 passed`) |
| F53 | evidence integrity | PARTIAL | Raw outputs pasted verbatim in W4c |
| F54 | worker health | NOT VERIFIED | `voice-core-worker` healthy in compose; not tested in pytest |
| F55 | images/secrets | NOT VERIFIED | Gitleaks scan timed out in W4b |
| F56 | outbound ledger | PARTIAL | Same as F43 |
| F57 | recording identity | PARTIAL | `WEB-{hex}` files inventoried in F124 |
| F58 | retention claim | PARTIAL | `calling_retention.py` (`100%` cov in `voice-core`); backend recordings have no auto-purge |
| F59 | ninth sub-finding | NOT VERIFIED | No specific evidence |
| F60 | TTS/LLM gating | PARTIAL | `voice.py` Edge TTS + library lookups gated (F123); `brain.py` gated |
| F61 | leak tests | PARTIAL | `test_external_data_leak_switches_prevent_outbound_calls` & `test_voice_gating.py` passed |
| F62 | auth | PARTIAL | `voice-core` `auth.py` (`90%` cov); backend recording routes unauthenticated (F130) |
| F63 | privacy notice | NOT VERIFIED | No privacy notice endpoint |
| F64 | data-flow table | NOT VERIFIED | No data-flow table in docs |
| F65 | status rules | PARTIAL | Strict `0 FIXED` / `PARTIAL` / `NOT VERIFIED` applied |
| F66 | diffs | PARTIAL | Real `git diff` / `git show --stat` used |
| F67 | guard vs compose | PARTIAL | `config.py` (`97%` cov) + `.env.test` reconciled |
| F68 | bootstrap proof | PARTIAL | `test_production_bootstrap_cli_and_tenant_isolation_lifecycle` passed in `voice-core` |
| F69 | licences | PARTIAL | `docs/LICENSES.md` updated for OmniVoice |
| F70 | ledger | PARTIAL | Reissued canonical ledger |
| F71 | identity | NOT VERIFIED | API-key tenant auth only |
| F72 | image run | PARTIAL | `voice-core-clean-test:latest` built and passed `54/54` (`7 skipped`) |
| F73 | coverage | PARTIAL | `voice-core` `--cov=app` (`91%`); backend `--cov` not run |
| F74 | degraded modes | PARTIAL | `VOICE_PROVIDER` blank = text-only mode |
| F75 | mocks | NOT VERIFIED | Backend mocks partially fixed (F122) |
| F76 | secret hygiene | NOT VERIFIED | Gitleaks incomplete; `src/api.js` verified free of `VITE_API_TOKEN` (F129) |
| F77 | hosts | PARTIAL | `outbound_http.py` allowlist; no CIDR private-IP block |
| F78 | telephony switch | NOT VERIFIED | `ALLOW_EXTERNAL_TELEPHONY` not tested |
| F79–F84 | sub-findings | NOT VERIFIED | No separate evidence |
| F85 | ledger discipline | PARTIAL | Exact canonical rows preserved |
| F86 | coverage contradictions | PARTIAL | Prior `48 passed` retracted as non-reproducible; fresh `54 passed` (`91%` cov) recorded |
| F87 | evidence tests | PARTIAL | `voice-core` passed; backend has 25 legacy failures under `ALLOW_EXTERNAL_*=false` |
| F88 | history | PARTIAL | Bundle verified outside repo (F120/F131); local ref still present (F119) |
| F89 | legacy artifacts | PARTIAL | `backend/clones/5272ed067f363a02.pt` still in working tree |
| F90 | scope and hygiene | PARTIAL | `.gitignore` excludes `.wwebjs_*` |
| F91 | data-flow table | NOT VERIFIED | Same as F64 |
| F92 | TTS default | PARTIAL | `backend/.env.example` `VOICE_PROVIDER=` cleared (F123) |
| F93 | compose env | PARTIAL | `postgres-test` / `minio-test` moved to `.env.test` |
| F94 | backend tests without mounts | PARTIAL | Stale image had 4 failures; local isolated run had `378 passed, 25 failed` |
| F95 | secret scan | NOT VERIFIED | Gitleaks timed out |
| F96 | STT | PARTIAL | `stt.py` (`91%` cov), `stt_whisper.py` (`78%` cov) |
| F97 | telemetry honesty | PARTIAL | Backend `/health/ready` still hardcodes `db: True` |
| F98–F105 | W3e findings | NOT VERIFIED | No separate evidence |
| F106 | ledger fabrication | PARTIAL | Prior ledger retracted |
| F107 | rewrite evidence | PARTIAL | `.git/filter-repo/` evidence documented in W4b |
| F108 | where it ran | PARTIAL | Ran in-place; bundle verified outside repo |
| F109 | guard regression | PARTIAL | Production guard tests passed in `voice-core` |
| F110 | migrations | PARTIAL | `alembic upgrade head` + `test_alembic_upgrade_and_check_no_drift` passed |
| F111 | `backend/voice.py` | PARTIAL | Dynamic provider/gate fixed (F123) |
| F112 | data inventory recount | PARTIAL | Verified twice in F124 |
| F113 | backend test failures | PARTIAL | 4 failures root-caused; 2 test bugs fixed (F122) |
| F114 | wa-bridge cache | PARTIAL | `.wwebjs_cache` was HTML snapshots; `.wwebjs_auth` never committed |
| F115 | safe publish plan | PARTIAL | Documented in `docs/PUBLISH_PLAN.md` (F132) |
| F116 | full test suites in built images | PARTIAL | `voice-core-clean-test:latest` passed (`54 passed, 7 skipped`); backend image stale |
| F117 | second writer | PARTIAL | Codex commits identified; `omnivoice_language_qa_fetch.py` stopped by user |
| F118 | OmniVoice licence | PARTIAL | Marked `PROHIBITED in production (non-commercial)` in `LICENSES.md` and guarded (F128) |
| F119 | old history still in repo | PARTIAL | `git log --all` raw output captured; cleanup commands documented in `docs/PUBLISH_PLAN.md` |
| F120 | bundle verification | PARTIAL | `6,113,013` bytes verified |
| F121 | broken voice-core test env | PARTIAL | Fixed with `.env.test`; `54 passed, 7 skipped`, `91%` cov |
| F122 | backend failures | PARTIAL | 4 failures root-caused; `test_magpie_fallback_when_edge_fails` & `test_whatsapp_handle_image_opt_out` fixed |
| F123 | Edge TTS gating | PARTIAL | Dynamic gating + `test_voice_gating.py` (`6 passed`) + `.env.example` cleared |
| F124 | data inventory 10m apart | PARTIAL | Both runs (`02:39:22` & `02:56:22`) identical (`357` folders, `1,840` files, `46,054,145` bytes) |
| F125 | evidence format | PARTIAL | Raw outputs included in W4c |
| F126 | writer check | PARTIAL | Re-checked `Get-Process`, `git worktree list`, `git status` |
| F127 | Codex merge review | PARTIAL | Read-only diff, routes, and fetch URLs reviewed |
| F128 | OmniVoice guard | PARTIAL | Guard + route removal + `LICENSES.md` + tests passed in `voice-core` |
| F129 | browser-bundle token | PARTIAL | `src/api.js` uses `VITE_API_URL` only; no `VITE_API_TOKEN` |
| F130 | dev servers exposure | PARTIAL | Ports & unauthenticated recording routes listed; fix proposed pending approval |
| F131 | bundle contents | PARTIAL | Throwaway clone outside repo verified pre-rewrite history and deleted |
| F132 | local-only ref plan | PARTIAL | Written to `docs/PUBLISH_PLAN.md` |
| F133 | live services during tests | PARTIAL | Backend tests run against isolated `%TEMP%` DB and recordings dir |

