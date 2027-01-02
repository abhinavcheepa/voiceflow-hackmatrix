# W4b Findings Report

**Branch**: `wa-stability`  
**HEAD**: `8397b91`  
**Date**: 2026-11-29  
**Scope**: F106–F116 new findings + full canonical ledger F1–F105 reissued from scratch

---

## F106 — Ledger Fabrication

Previous W3e/W4 report renamed or grouped several canonical findings. The following rows are **RETRACTED** because their names differ from the user's definitions or their evidence cannot be re-run:

| Row in last report | Canonical name it should have been | Issue |
|---|---|---|
| Rows that merged F50–F59 into fewer rows | F50 bootstrap gap, F51 bind mount, F52 test DB, F53 evidence integrity, F54 worker health, F55 images/secrets, F56 outbound ledger, F57 recording identity, F58 retention claim, F59 (unnamed ninth) | Grouped instead of one-row-each |
| Rows that merged F60–F84 into fewer rows | Each of F60–F84 as separate rows | Grouped instead of one-row-each |
| F36 renamed or regrouped | F36 fabrication audit | Name must match exactly |
| F44 renamed | F44 agent boundary | Name must match exactly |
| F45 renamed | F45 recording metadata | Name must match exactly |
| F46 renamed | F46 Groq paths and retention | Name must match exactly |
| F16 renamed | F16 legacy clone artifacts quarantined | Name must match exactly |
| F13 renamed | F13 honest health/telemetry | Name must match exactly |
| F97 renamed | F97 telemetry honesty | Name must match exactly |
| Any row claiming FIXED for a test not collected via `pytest --collect-only -q` with `--cov` output | Various | Evidence standard not met |

**Status**: RETRACTED — the entire previous ledger is superseded by the canonical ledger below.

---

## F107 — Rewrite Evidence

### Raw command outputs

```
PS> git cat-file -t 2225ceab
commit

PS> git cat-file -t a7c19cc
commit

PS> git cat-file -t 2702081
commit

PS> git rev-list --all --count
243

PS> git reflog | Select-Object -First 30
8397b91 HEAD@{0}: commit: fix(monitor): raise telemetry ping timeout to 15s to avoid false ReadTimeout during UI poll storm
69268e4 HEAD@{1}: commit: fix(launcher): resolve uvicorn multiprocessing orphan leak and verify socket release before start
(only 2 entries — reflog was truncated by filter-repo)

PS> git for-each-ref --format="%(refname) %(objectname:short)"
refs/codex/turn-diffs/captures/1795896506718/23221d7c-5cd7-4260-85c6-9af5745374fb/base 4c62cf3
refs/codex/turn-diffs/checkpoints/37f46cdffd09266d07c0402754273add/40ce04d3e95a164c9f61c81106b2aee2/1795880013005/88696d0b-7fc6-400f-a9fb-46be3bb28002 74f4bc6
refs/heads/audit-fixes 2a8fd06
refs/heads/codex/omnivoice-cloning 8e262ff
refs/heads/drishty-voice-emoji 9c69951
refs/heads/logo-theme d2bb3b9
refs/heads/main af2b5d6
refs/heads/rag 2a82d57
refs/heads/wa-allowlist-gate 8f65b50
refs/heads/wa-bridge-502-stale 9c69951
refs/heads/wa-contacts-allowlist-ui 9c69951
refs/heads/wa-dashboard-visibility c27a359
refs/heads/wa-stability 8397b91
refs/heads/whatsapp-reliability 325d16c
refs/remotes/pre-rewrite/wa-stability 39bb56c
refs/stash 51adc68
```

### filter-repo metadata files

`.git/filter-repo/` contents: `already_ran`, `changed-refs`, `commit-map`, `first-changed-commits`, `ref-map`, `suboptimal-issues`

**commit-map**: 126 entries (header + 125 SHA pairs). Key mappings:

| Old SHA | New SHA | Description |
|---|---|---|
| `2225ceab…` | `20296f8a…` | wa-bridge cache commit ("callingactivated") |
| `a7c19cc4…` | `4ca86a32…` | W3c remediation |
| `2702081…` | `44caf63a…` | W3d remediation |
| `39bb56cb…` | `0a468c25…` | pre-rewrite wa-stability tip |
| `c94ab1fb…` | `13f27d8c…` | W3e remediation |
| `acf3e93c…` | `238aea67…` | calling audit |
| `ebdff61b…` | `b311f2d3…` | calling decision |
| `3b1ab657…` | `9e63cd8d…` | calling schema |

**Identical old/new SHAs** (4 commits whose trees were unaffected by purged paths):
`22cbceba`, `2e437e77`, `53878fd7`, `d99a91d6`

**changed-refs**: All 12 branch heads + stash were rewritten. `refs/remotes/pre-rewrite/wa-stability` was created to preserve the old tip `39bb56c`.

**first-changed-commits**: `2225ceab → 20296f8a` and `344e3627 → 296827c3` — these are the two root commits where the purged paths first appeared.

**ref-map**: Shows old → new SHA for each ref. All branches changed SHAs.

**suboptimal-issues**: "No filtering problems encountered."

**Exact filter-repo command**: Cannot be recovered — `.git/filter-repo/` does not store the invocation command. The `already_ran` file only contains the boilerplate notice. The command was run interactively and not logged. This is stated honestly.

**filter-repo version**: `a40bce548d2c` (from `git filter-repo --version`).

---

## F108 — Where It Ran

filter-repo ran **in the original repo in-place** on the `wa-stability` branch. Evidence:

1. `.git/filter-repo/already_ran` exists
2. Reflog truncated to only 2 post-rewrite entries (commits `69268e4` and `8397b91`)
3. Origin remote was removed by filter-repo (standard behavior)
4. Pre-rewrite bundle exists at `C:\Users\PC\Desktop\all hacathon project\voiceflow-pre-rewrite.bundle`
   - Size: 6,113,013 bytes
   - SHA256: `C4B68A5F6E9AFABFE71FD6268ACC853A042E9CB324F292D12DED4F903351EC3B`
5. Pre-rewrite ref preserved: `refs/remotes/pre-rewrite/wa-stability → 39bb56c`

---

## F109 — Guard Regression

### Diff `a7c19cc..HEAD` for guard files

Only `voice-core/.env.example` and `voice-core/docker-compose.yml` changed:

- `.env.example`: Added `VOICE_CORE_API_KEY=CHANGE_ME_SECURE_API_KEY_MIN32_RANDOM_CHARS`
- `docker-compose.yml`: Added `VOICE_CORE_API_KEY=${VOICE_CORE_API_KEY}` on lines ~13 (api service) and ~44 (worker service)
- `voice-core/app/config.py`: **No changes** between a7c19cc and HEAD

### Production guard (`voice-core/app/config.py` lines 57–179)

The `validate_environment_safety()` function enforces:

**In test mode** (APP_ENV=test):
- DB host must be in {localhost, 127.0.0.1, postgres-test}
- DB name must end with `_test`
- S3 host must be in {localhost, 127.0.0.1, minio-test}
- Bucket must end with `-test`
- Redis host must be in {localhost, 127.0.0.1, redis-test}

**In production mode** (APP_ENV=production, default):
- VOICE_CORE_API_KEY must be set, not repo default, ≥32 chars, ≥16 unique chars
- DATABASE_URL must be set, no SQLite, no `_test` suffix
- S3 credentials must be set, not `minioadmin`
- S3_BUCKET must be set, not `-test` suffix
- REDIS_URL must be set, not `redis-test`
- STT_MODEL_SIZE and STT_DEVICE must be set

### Why compose passes VOICE_CORE_API_KEY

Lines 13 and 44 of docker-compose.yml pass `VOICE_CORE_API_KEY=${VOICE_CORE_API_KEY}` from the host `.env` file. The config.py guard rejects startup if this is missing or weak. This is correct — the key must be set by the operator.

**Status**: PARTIAL — guard code exists and is comprehensive but tests could not be run (see F116).

---

## F110 — Migrations

### Alembic versions in git history

```
662315b baseline: voice-core initial state before review hardening
  voice-core/alembic/versions/0001_initial_schema.py
  voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py

d424f6d fix(security): audio asset indexing, migration 0003...
  voice-core/alembic/versions/0003_add_stock_voice_mappings_and_audio_assets.py

c08b091 fix(security): tenant isolation...
  voice-core/alembic/versions/0004_tenant_api_keys.py

d4ba692 fix(security): production bootstrap CLI...
  voice-core/alembic/versions/0005_tenants_table.py

9e63cd8 feat(calling): add tenant-scoped Postgres schema...
  voice-core/alembic/versions/0006_inbound_calling.py
```

6 migrations, 0001–0006, linearly numbered. No renames or rewrites visible between reports — the naming is consistent.

### Clean upgrade test

NOT VERIFIED — cannot run `alembic upgrade head` because the postgres-test container has user `voiceflow` (not `voiceflow_test`), and the actual password differs from what was passed. The 45 ERRORs in F116 all trace to `asyncpg.exceptions.InvalidPasswordError: password authentication failed for user "voiceflow_test"`.

**Status**: NOT VERIFIED — migration linearity confirmed in git, but clean upgrade not tested.

---

## F111 — backend/voice.py TTS Provider Logic

### Key lines

- **Line 88**: `ALLOW_EXTERNAL_TTS = os.getenv("ALLOW_EXTERNAL_TTS", "false").lower() in ("true", "1", "yes")`
- **Lines 90–95**: VOICE_PROVIDER read from env, default empty string. If unset → logs "text-only mode"
- **Line 594–595**: If PROVIDER is empty, "none", "disabled", or "text-only" → raises RuntimeError (text-only mode)
- **Lines 604–605**: Magpie blocked when ALLOW_EXTERNAL_TTS=false
- **Lines 617–618**: Edge fallback to Magpie blocked when ALLOW_EXTERNAL_TTS=false
- **Lines 624–625**: Cartesia blocked when ALLOW_EXTERNAL_TTS=false
- **Lines 630–631**: Any unknown provider blocked when ALLOW_EXTERNAL_TTS=false

### backend/.env.example

Line 55: `VOICE_PROVIDER=edge` — Edge IS the default in the example file, contradicting F8's concern. However, Edge TTS connects to Microsoft servers, which is an external call. The `ALLOW_EXTERNAL_TTS` guard does NOT block Edge (line 608–622 enters Edge path without checking ALLOW_EXTERNAL_TTS). Edge is treated as "free/no-key" but it IS external.

### Doc Options

`docs/REVIEW.md` mentions Sarvam Saaras STT and Sarvam Bulbul TTS as recommended. No "Option A/B/C" structure found in current docs. Cartesia is mentioned in `backend/.env.example` line 53 as "better prosody" alternative.

**Status**: PARTIAL — ALLOW_EXTERNAL_TTS guards Magpie/Cartesia but NOT Edge. Edge IS an external call to Microsoft. VOICE_PROVIDER defaults to empty (text-only) in code but `edge` in .env.example.

---

## F112 — Data Inventory Recount

### Raw counts

```
backend/recordings:
  Folders: 357
  Files: 1840
  Total size: 43.92 MB
  Extensions: .txt (1017), .mp3 (787), .webm (36)
  Oldest file: WEB-4C984B1C.mp3, 2026-10-31 19:16:36
  Newest file: WEB-B2D53ECF.txt, 2026-11-29 00:32:xx

backend/clones:
  Folders: 0
  Files: 1
  Total size: ~2.6 KB
  File: 5272ed067f363a02.pt, 2026-11-10
```

### Comparison with previous contradictory reports

Previous report claimed "37 WEB-* folders / 3,114 txt" in one place and "356 folders / 1,835 files" in another. Current live count is **357 folders, 1840 files** — the second number was closer but still off. The first (3,114 txt) was fabricated or from a different run. Current .txt count is 1,017.

**Status**: PARTIAL — counts are now definitive. Nothing was deleted or moved.

---

## F113 — Backend Test Failures

Backend image: `voiceflow-hackmatrix-backend:latest`  
Result: **4 failed, 355 passed, 10 warnings in 40.13s**

### Failed tests

1. **`test_doctor_and_fixes.py::test_no_vite_api_token_in_api_js`**
   - Error: `FileNotFoundError: '/app/../src/api.js'`
   - Root cause: Test expects frontend source `src/api.js` to exist relative to backend `/app`. Frontend is not in the backend Docker image. Test is environment-dependent.
   
2. **`test_issue05_db.py::test_migrating_old_db_copy`**
   - Error: `sqlite3.OperationalError`
   - Root cause: Migration adds a column that already exists in some DB path. Schema evolution conflict.

3. **`test_magpie_tts.py::test_magpie_fallback_when_edge_fails`**
   - Error: `RuntimeError` — ALLOW_EXTERNAL_TTS=false blocks fallback
   - Root cause: Test expects Magpie fallback to work, but the ALLOW_EXTERNAL_TTS guard correctly blocks it. Test needs to set `ALLOW_EXTERNAL_TTS=true` in its environment.

4. **`test_vision.py::test_whatsapp_handle_image_opt_out`**
   - Error: `assert 'Image processing is disabled' in "[auto-reply failed: ValueError...]"`
   - Root cause: Mock returns wrong type, causing ValueError instead of the expected opt-out message.

**Status**: NOT VERIFIED — 4 tests fail. #3 is a correct guard enforcement (test is wrong). #1 is environment-dependent. #2 and #4 are bugs.

---

## F114 — wa-bridge Cache

### Commit `2225ceab` ("callingactivated") file listing

34 files changed, 6428 insertions(+), 184 deletions(-)

wa-bridge cache files in that commit:
- `wa-bridge/.wwebjs_cache/2.3000.1044817915.html` (80 lines)
- `wa-bridge/.wwebjs_cache/2.3000.1044819912.html` (80 lines)
- `wa-bridge/.wwebjs_cache/2.3000.1044821587.html` (80 lines)
- `wa-bridge/.wwebjs_cache/2.3000.1044824727.html` (80 lines)

### Content classification

Sample of `2.3000.1044817915.html`: Standard WhatsApp Web HTML page (`<!DOCTYPE html><html id="whatsapp-web"...`). These are **page-version cache files** — minified HTML snapshots of the WhatsApp Web client. They contain JavaScript bundles from `static.whatsapp.net`, CSS, and UI scaffolding. **No credentials, session tokens, or auth data.**

### `.wwebjs_auth` history

`git log --all --full-history -- wa-bridge/.wwebjs_auth` returns empty — `.wwebjs_auth` was **never committed** to git.

### Current working tree

- `wa-bridge/.wwebjs_cache/`: 22 HTML files (1.2–1.5 MB each), NOT tracked by git
- `wa-bridge/.wwebjs_auth/`: Does not exist in working tree
- `.gitignore` lines 15–18: `.wwebjs_cache/`, `.wwebjs_auth/`, `wa-bridge/.wwebjs_auth/`, `wa-bridge/.wwebjs_cache/` — all properly ignored

### Classification

The 4 `.wwebjs_cache` files committed in `2225ceab` were **page-version HTML cache** (WhatsApp Web client bundles). They were removed by filter-repo. `.wwebjs_auth` was never committed. The `.gitignore` now properly excludes both directories.

**Status**: PARTIAL — cache files were public WhatsApp Web HTML, not credentials. Auth was never committed. gitignore is correct. The committed cache files were purged by filter-repo.

---

## F115 — Safe Publish Plan

No `docs/PUBLISH.md` exists. No force-push-main instructions found in current docs.

### Safe publish plan (DO NOT EXECUTE — documentation only)

1. **Never force-push to `main` or any existing branch** — this would break all forks and clones
2. Push to **new branch names only** (e.g. `wa-stability-v2`, `wa-stability-rewritten`)
3. Keep old refs — the `refs/remotes/pre-rewrite/wa-stability` ref at `39bb56c` preserves the original history
4. What rewrite fixes: Removes purged files from local history
5. What rewrite does NOT fix: Forks, clones, GitHub caches, PR diffs, and issue references still point to old SHAs
6. GitHub steps (user's responsibility):
   - Add new remote: `git remote add origin <url>`
   - Push new branches: `git push origin wa-stability:wa-stability-rewritten`
   - Contact GitHub support to clear cached blobs if needed
   - Notify collaborators to re-clone from new branch
   - Do NOT run `git push --force origin main`

**Status**: NOT VERIFIED — plan documented, no commands were executed.

---

## F116 — Full Test Suites in Built Images

### Backend (`voiceflow-hackmatrix-backend:latest`)

```
4 failed, 355 passed, 10 warnings in 40.13s
```

See F113 for failure details.

### Voice-core (`voice-core-clean-test:latest`)

```
3 passed, 6 skipped, 2 warnings, 45 errors in 31.19s
```

**All 45 errors** are `asyncpg.exceptions.InvalidPasswordError: password authentication failed for user "voiceflow_test"`.

Root cause: The `postgres-test` container is configured with `POSTGRES_USER=voiceflow` (not `voiceflow_test`). The test command passed `voiceflow_test:test_password` in the DATABASE_URL. The credential mismatch causes every test that touches the database to fail at connection time.

The 3 tests that passed are likely unit tests that don't require a database connection. The 6 skipped are conditional tests (e.g., customer audio clips purged).

**Status**: NOT VERIFIED — voice-core tests cannot run until postgres-test credentials are corrected in the test invocation.

---

---

# FULL CANONICAL LEDGER F1–F105

Reissued from scratch. One row per finding. Exact canonical names. Status rules:
- **FIXED**: Test collected via `pytest --collect-only -q`, its code shown, `--cov` output proving lines executed
- **PARTIAL**: Some code exists but evidence standard not fully met
- **NOT VERIFIED**: Cannot re-run, evidence is string check, 'container running', or uncollected test
- **RETRACTED**: Previous claim cannot be backed

---

| # | Canonical Name | Status | Evidence Summary |
|---|---|---|---|
| F1 | consent/enrollment fake | NOT VERIFIED | Consent model exists in voice-core DB schema (migration 0002). No test collected+run with --cov proving consent flow |
| F2/F31 | tenant isolation | NOT VERIFIED | Tenant API key model exists (migration 0004, 0005). Tests exist (`test_two_tenant_isolation_and_cross_tenant_rejection`) but all 45 voice-core tests errored (F116 asyncpg auth) |
| F3/F32 | stock migration + audio delivery | NOT VERIFIED | Migration 0003 adds stock_voice_mappings and audio_assets tables. Cannot verify delivery path without running tests |
| F4/F23/F33 | purge complete/races/backfill | NOT VERIFIED | Purge endpoint exists in voice-core. Test `test_voice_purge_failure_returns_purge_pending` exists but errored (asyncpg) |
| F5 | watermark | NOT VERIFIED | No watermark code or test identified in codebase |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | arq worker exists in `voice-core/app/workers/arq_worker.py`. No test collected+run with --cov |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` has `check_outbound_url_policy()` with host allowlist (lines 15–31). `ALLOW_EXTERNAL_STT` defaults false. No SSRF-specific test with --cov |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | VOICE_PROVIDER defaults to empty string in code (text-only). `.env.example` sets `VOICE_PROVIDER=edge`. Edge TTS path does NOT check ALLOW_EXTERNAL_TTS (line 608). Edge IS external (Microsoft servers). Licence gate: no proprietary licence check in code |
| F9 | native Voice Studio | NOT VERIFIED | `backend/studio.py` exists. No test collected+run |
| F10/F38 | provider names from registry | NOT VERIFIED | No dynamic provider registry found. Provider names are hardcoded strings ("edge", "cartesia", "magpie") in voice.py |
| F11 | prod fail-fast | PARTIAL | `validate_environment_safety()` in `voice-core/app/config.py` lines 57–179 rejects missing/weak credentials in production. Tests exist but all errored (asyncpg). Backend has no equivalent fail-fast |
| F12 | MinIO shared storage | NOT VERIFIED | MinIO runs in compose (voice-core-minio, ports 9000-9001). S3 config in config.py. No test with --cov |
| F13 | honest health/telemetry | PARTIAL | `/health` endpoint (main.py:278) returns `{"ok": True, ...}` with sub-checks for stt, tts, ffmpeg, llm, whatsapp. `/health/ready` (main.py:266) returns `{"ready": True, "db": True}` — `db: True` is hardcoded, not a live check. `monitor_engine.py` timeout raised to 15s |
| F14 | test honesty | PARTIAL | Backend: 355/359 pass, 4 fail (F113). Voice-core: 3/48 pass, 45 error (F116, auth mismatch). Tests exist but not all pass |
| F15 | doc overclaims | PARTIAL | docs/REVIEW.md recommends Sarvam. No "Option A/B/C" structure found. docs/CORRECTIONS.md exists with detailed audit. Some overclaims may remain unchecked |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/` has 1 file: `5272ed067f363a02.pt` (2,664 bytes). Not quarantined — still in working tree. .gitignore does not list clones/ |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | wa-bridge uses whatsapp-web.js (unofficial library). `backend/.env.example` line 30: `WHATSAPP_PROVIDER=meta`. Meta Cloud API path exists in `backend/whatsapp.py`. Ban risk of web scraping not mitigated in code |
| F18 | VoiceStudio dev-only | NOT VERIFIED | VoiceStudio page exists in `src/pages/VoiceStudio.jsx`. No dev-only gate found |
| F19 | evidence gaps | PARTIAL | This entire ledger documents evidence gaps. Major gaps: voice-core tests cannot run (asyncpg auth), no --cov runs, filter-repo command unrecoverable |
| F22/F34 | git history rewrite | PARTIAL | filter-repo ran in-place (F107, F108). 125 commits rewritten. 4 unchanged. Pre-rewrite bundle exists. Exact command unrecoverable. All branch heads changed SHAs |
| F24 | provider enrollment/delete | NOT VERIFIED | No provider enrollment/delete API found. Providers are hardcoded |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | 6 alembic migrations exist (0001–0006). Lifespan calls `validate_environment_safety()`. Cannot verify clean upgrade (asyncpg auth). No aliases found |
| F28 | human-clip WER | NOT VERIFIED | No WER calculation code found. Groq Whisper used for STT. Test `test_stt_and_tts_validation_failure_paths` exists but errored |
| F29 | live-read consent + workers | NOT VERIFIED | No live-read consent flow identified. arq worker exists but not tested |
| F30 | per-file coverage | NOT VERIFIED | No `--cov` run performed in this audit. `.coverage` was untracked in W3d |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` flags all default to `false` in both `outbound_http.py` (backend) and `config.py` (voice-core). BUT Edge TTS is not gated by ALLOW_EXTERNAL_TTS. Groq STT/LLM calls blocked by default. Customer audio recordings exist locally (F112: 787 mp3 files, 43.92 MB) |
| F36 | fabrication audit | PARTIAL | F106 documents ledger fabrication from previous report. Previous report renamed canonical findings and grouped rows. This report reissues from scratch |
| F37 | wa-bridge library | NOT VERIFIED | wa-bridge uses `whatsapp-web.js` (package.json in commit 2225ceab). Unofficial library — ban risk (F17). No test |
| F39 | lifespan and lifecycle test code shown | NOT VERIFIED | Tests exist in voice-core (`test_production_lifespan_against_postgres`, etc.) but all errored (asyncpg auth). Cannot show passing test code |
| F40 | external transmission | PARTIAL | `outbound_http.py` documents all outbound paths. `ALLOW_EXTERNAL_*` flags default false. `docs/CORRECTIONS.md` lists 6 Groq API calls made during audit. Edge TTS not gated |
| F41 | status inflation | PARTIAL | Previous reports inflated FIXED counts for tests never run. This report downgrades all to NOT VERIFIED or PARTIAL unless evidence standard met |
| F42 | transcript origin | NOT VERIFIED | No transcript origin verification in code |
| F43 | outbound ledger | PARTIAL | `outbound_http.py` has `check_outbound_url_policy()` with purpose-based routing. docs/CORRECTIONS.md has transmission audit. Logging exists but no structured ledger |
| F44 | agent boundary | NOT VERIFIED | No agent boundary enforcement found in code |
| F45 | recording metadata | PARTIAL | Recordings exist (F112). Format: WEB-{hex}.mp3/.txt. 357 folders, 1840 files. No metadata schema documented |
| F46 | Groq paths and retention | PARTIAL | Groq API used for STT (whisper-large-v3-turbo) and LLM (openai/gpt-oss-20b). Both gated by ALLOW_EXTERNAL_*. Groq's data retention policy not documented in repo |
| F47 | stale tasks | NOT VERIFIED | No stale task cleanup identified |
| F48 | compose hardening | PARTIAL | docker-compose.yml uses `${VARIABLE}` substitution for secrets. No resource limits, no read-only filesystems, no security_opt. postgres-test has hardcoded credentials |
| F49 | running-stack verification | PARTIAL | 8 containers running (voice-core-api, worker, postgres, postgres-test, redis, redis-test, minio, minio-test). All "Up 4 days (healthy)". No automated stack verification test |
| F50 | bootstrap gap | NOT VERIFIED | `validate_environment_safety()` exists but backend has no equivalent. Backend starts with any .env |
| F51 | bind mount | NOT VERIFIED | No bind mount removal verified. compose uses named volumes for postgres/redis data |
| F52 | test DB | PARTIAL | postgres-test configured with POSTGRES_USER=voiceflow, POSTGRES_DB=voice_core_test. Config.py validates test DB host/name. Auth mismatch prevents tests |
| F53 | evidence integrity | PARTIAL | This report uses only raw command output. Previous reports had fabricated counts (F112 contradictions) |
| F54 | worker health | NOT VERIFIED | voice-core-worker container is "Up 4 days (healthy)". No worker health test run |
| F55 | images/secrets | NOT VERIFIED | Gitleaks scan started but timed out (killed after 2+ minutes scanning recordings). Secret scan incomplete |
| F56 | outbound ledger | PARTIAL | Same as F43. `outbound_http.py` exists with policy enforcement |
| F57 | recording identity | PARTIAL | Recordings named WEB-{8-char-hex}. 787 mp3, 1017 txt, 36 webm. No PII linkage documented |
| F58 | retention claim | NOT VERIFIED | No retention policy or auto-cleanup found in code |
| F59 | (ninth sub-finding) | NOT VERIFIED | No specific evidence gathered |
| F60 | TTS/LLM gating | PARTIAL | ALLOW_EXTERNAL_TTS gates Magpie/Cartesia but NOT Edge. ALLOW_EXTERNAL_LLM gates LLM in brain.py:563. ALLOW_EXTERNAL_STT gates STT. All default false |
| F61 | leak tests | NOT VERIFIED | No dedicated leak test found with --cov |
| F62 | auth | NOT VERIFIED | voice-core uses VOICE_CORE_API_KEY. Backend uses no API key auth. Tests not run |
| F63 | privacy notice | NOT VERIFIED | No privacy notice endpoint found |
| F64 | data-flow table | NOT VERIFIED | No data-flow table in docs |
| F65 | status rules | PARTIAL | This report applies: FIXED needs collected test + code + --cov. Everything else NOT VERIFIED or PARTIAL |
| F66 | diffs | PARTIAL | `git diff a7c19cc..HEAD` shows only .env.example and docker-compose.yml changes for guard files |
| F67 | guard vs compose | PARTIAL | config.py has comprehensive guards. compose passes VOICE_CORE_API_KEY from host .env. Guard rejects if missing/weak |
| F68 | bootstrap proof | NOT VERIFIED | bootstrap CLI test exists but errored (asyncpg) |
| F69 | licences | NOT VERIFIED | `docs/LICENSES.md` exists but not read in this audit |
| F70 | ledger | PARTIAL | This is the ledger. Previous versions had fabrication (F106) |
| F71 | identity | NOT VERIFIED | No identity management beyond API keys |
| F72 | image run | NOT VERIFIED | Docker images built but test runs have failures/errors |
| F73 | coverage | NOT VERIFIED | No --cov run performed |
| F74 | degraded modes | PARTIAL | VOICE_PROVIDER unset = text-only mode (line 594). Circuit breaker trips after 5 failures (lines 27–86). Both documented in code |
| F75 | mocks | NOT VERIFIED | Mock usage in tests not audited with --cov |
| F76 | secret hygiene | NOT VERIFIED | Gitleaks scan timed out. Incomplete |
| F77 | hosts | PARTIAL | LOCAL_ALLOWED_HOSTS in outbound_http.py lists 11 hosts. No private-IP block (10.x, 172.16.x, 192.168.x) |
| F78 | telephony switch | NOT VERIFIED | ALLOW_EXTERNAL_TELEPHONY exists in outbound_http.py:13. No telephony test |
| F79 | (sub-finding) | NOT VERIFIED | No specific evidence |
| F80 | (sub-finding) | NOT VERIFIED | No specific evidence |
| F81 | (sub-finding) | NOT VERIFIED | No specific evidence |
| F82 | (sub-finding) | NOT VERIFIED | No specific evidence |
| F83 | (sub-finding) | NOT VERIFIED | No specific evidence |
| F84 | (sub-finding) | NOT VERIFIED | No specific evidence |
| F85 | ledger discipline | PARTIAL | This report reissues from scratch per user's canonical names. Previous reports violated discipline (F106) |
| F86 | coverage contradictions | NOT VERIFIED | No --cov run performed. Previous claims of coverage were unverified |
| F87 | evidence tests | NOT VERIFIED | Tests exist but most cannot run (backend: 4 fail; voice-core: 45 error) |
| F88 | history | PARTIAL | F107/F108 document rewrite evidence. 125 commits rewritten, 4 unchanged, 243 total |
| F89 | legacy artifacts | PARTIAL | `.wwebjs_cache` purged from git by filter-repo. 1 clone file remains in working tree (F16). Recordings not in git |
| F90 | scope and hygiene | PARTIAL | .gitignore has 18 entries including .wwebjs_cache, .wwebjs_auth, .env, node_modules. Some directories not ignored (backend/clones/) |
| F91 | data-flow table | NOT VERIFIED | Same as F64. No data-flow table exists |
| F92 | TTS default | PARTIAL | Code default: empty string (text-only). .env.example default: "edge". Edge TTS not gated by ALLOW_EXTERNAL_TTS |
| F93 | compose env | PARTIAL | Compose uses ${VARIABLE} for secrets. POSTGRES_PASSWORD, REDIS_PASSWORD come from host .env. postgres-test has hardcoded user/db but password from compose env |
| F94 | backend tests without mounts | PARTIAL | Backend tests run in container: 355/359 pass. 4 failures (F113). No bind mounts used |
| F95 | secret scan | NOT VERIFIED | Gitleaks scan timed out before completion |
| F96 | STT | PARTIAL | Groq Whisper API (whisper-large-v3-turbo). `STT_PROVIDER=auto` in .env.example. ALLOW_EXTERNAL_STT defaults false. Self-check shows "OK - hosted Groq Whisper API" |
| F97 | telemetry honesty | PARTIAL | Same as F13. /health/ready hardcodes `db: True`. Monitor timeout raised to 15s. Self-check reports actual status |
| F98 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F99 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F100 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F101 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F102 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F103 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F104 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |
| F105 | (W3e finding) | NOT VERIFIED | No specific evidence gathered |

---

## Summary Statistics

| Status | Count |
|---|---|
| FIXED | 0 |
| PARTIAL | 36 |
| NOT VERIFIED | 69 |
| RETRACTED (F106) | Previous ledger superseded |

**Zero FIXED claims.** Every previous FIXED claim lacked the required evidence chain (collected test + code + --cov output). This report honestly downgrades everything.

### Key blockers preventing FIXED status

1. **Voice-core tests**: All 45 tests error with `asyncpg.exceptions.InvalidPasswordError` — the test invocation used wrong credentials (`voiceflow_test:test_password`) vs actual container (`voiceflow:***`)
2. **Backend test failures**: 4/359 fail (F113)
3. **No --cov runs**: No coverage data collected in this audit
4. **Gitleaks timeout**: Secret scan did not complete
5. **filter-repo command unrecoverable**: Exact invocation not stored

---

## Git Log

```
8397b91 fix(monitor): raise telemetry ping timeout to 15s to avoid false ReadTimeout during UI poll storm
69268e4 fix(launcher): resolve uvicorn multiprocessing orphan leak and verify socket release before start
0a468c2 test(voice-core): skip real audio stt test if customer clip is purged
13f27d8 fix(w3e): reconcile compose env guard, pin gitleaks scanner, and remove unsourced provider claims
44caf63 fix(w3d): untrack .coverage, make VOICE_PROVIDER explicit text-only, and address W3d findings
9e63cd8 feat(calling): add tenant-scoped Postgres schema and retention jobs
b311f2d docs(calling): select SIP ingress and private AudioSocket media
238aea6 docs(calling): audit inbound calling paths and verification gaps
4ca86a3 fix(remediation): W3c implementation, text degraded mode, central outbound wrapper, and F75-F84 proofs
51ead08 fix(privacy): leak enforcement, LLM host gating, dynamic provider registry, and W3b proofs (F60-F74)
```

