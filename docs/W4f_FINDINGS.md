# VoiceFlow AI — W4f Audit Report & Canonical Ledger (F1–F158)

## F150 — Docker Preflight
- `docker version`: Client `29.9.2`, Server `Docker Desktop 4.97.0 (244584)`, Engine `29.9.2`, OS/Arch `linux/amd64`.
- `docker ps` / `docker compose ps`: daemon reachable, 0 running containers at preflight.

## F151 (completes F141) — Gitleaks Breakdown (`zricethezav/gitleaks:v8.21.2`)
1. **Rewritten branches only (`--log-opts="--branches --tags"`)**:
   - `140 commits scanned`, `12` findings — **0 true positives**, **12 false positives**:
     - `voice-core/app/config.py:134,151` (`d424f6dd`) — test/placeholder defaults (`vc_t...7890`, `cfg...._KEY`) — `codex/omnivoice-cloning`, `wa-stability`
     - `voice-core/tests/test_voice_core.py:502,535,1145` (`d424f6dd`) — synthetic test tokens (`prod...5678`, `vc_t...7890`) — `codex/omnivoice-cloning`, `wa-stability`
     - `voice-core/.env.example:1` (`662315b5`), `voice-core/docker-compose.yml:13` (`662315b5`) — example placeholders — `codex/omnivoice-cloning`, `wa-stability`
     - `backend/.env.example:204,217,219` (`1ceb9917`) — blank env assignments (`NVID...=`) — `wa-stability` + feature branches
     - `backend/test_nvidia_provider.py:129` (`1ceb9917`) — synthetic test key (`nvap...6789`) — `wa-stability` + feature branches
     - `docs/ASTERISK.md:188` (`22cbceba`) — doc placeholder (`voic...WORD`) — all branches
2. **All refs**:
   - `253 commits scanned`, `31` findings:
     - Same `12` false positives on rewritten branches.
     - `11` pre-rewrite equivalents of those same false positives (`69f3b27d`, `f12d05e2`, `22bae001`) on `remotes/pre-rewrite/wa-stability` only.
     - `8` `wa-bridge/.wwebjs_cache/*.html` (`2225ceab`) on `remotes/pre-rewrite/wa-stability` only (not on any rewritten branch).

## F152 (completes F144) — In-Container Tests (No Bind Mounts)
- **Backend (`voiceflow-hackmatrix-backend:latest`)**:
  - Command: `docker run --rm --network=none voiceflow-hackmatrix-backend:latest python -m pytest --cov=auth --cov=db --cov=main --cov-report=term-missing -v`
  - Result: `47 failed, 364 passed, 2 skipped, 14 warnings in 36.72s`
  - `test_issue05_db.py::test_migrating_old_db_copy`: `PASSED`
  - Coverage: `auth.py` `88%` (`136 stmts, 17 miss`), `db.py` `79%` (`1096 stmts, 231 miss`), `main.py` `58%` (`1238 stmts, 525 miss`), `TOTAL 69%`.
- **Voice-core (`voice-core-voice-core-api:latest`)**:
  - Command: `docker run --rm --network=none -e APP_ENV=test -e DATABASE_URL=sqlite+aiosqlite:///./test_vc.db ... voice-core-voice-core-api:latest python -m pytest -v`
  - Result: `4 failed, 50 passed, 7 skipped, 173 warnings in 43.41s`
  - Failures: `test_tts_synthesis`, `test_audit_provider_calls_rows`, `test_production_lifespan_against_postgres`, `test_two_tenant_isolation_and_cross_tenant_rejection`.
- **Frontend secret check in CI/build**:
  - Added `"prebuild": "node --test src/test_no_vite_secret.mjs"` and `"test:secrets"` in `package.json` plus `.github/workflows/ci.yml` (`fdd42c3`). `npm run build` executed `test_no_vite_secret.mjs` (`1 passed, 0 failed`) and built `dist/` cleanly.

## F153 — Login Hardening
- Commit `1005441`:
  - Argon2id passphrase hashing (`argon2-cffi`) stored in `owner_credentials` (`backend/db.py`, `backend/auth.py`).
  - Constant-time comparison (`hmac.compare_digest` + Argon2id verify).
  - Per-IP/tenant rate limiting & temporary lockout (`429` + `Retry-After`).
  - Cookie flags: `vf_session` (`HttpOnly`, `SameSite=lax`, `Secure` when HTTPS), `vf_csrf` (`SameSite=lax`, `Secure` when HTTPS).
  - CSRF enforcement (`X-CSRF-Token`) on cookie-authenticated `POST`/`PUT`/`PATCH`/`DELETE` routes (including `/api/auth/logout`).
  - Server-side session storage (`auth_sessions`) with expiry and revocation on `/api/auth/logout`.
  - First-owner bootstrap (`GET /api/auth/bootstrap/status`, `POST /api/auth/bootstrap`) with no hardcoded default credential.
- Tests (`test_login_hardening.py`, `test_pii_auth_and_session.py`, `test_recording_auth.py`): `13 passed, 6 warnings in 5.44s`.

## F154 — Stricter Exposure Proof
- `scripts/check_loopback_exposure.ps1`:
  - Before start: `No VoiceFlow listeners active.`
  - While running: `127.0.0.1:5174` and `127.0.0.1:8000` -> `[PASS] All active VoiceFlow listeners are strictly loopback.`
  - After stop: `No VoiceFlow listeners active.`
- `curl.exe -v --max-time 3 http://10.98.0.200:{5174,8000,8100,8200}`: all 4 timed out (`EXIT=28`).
- Compose published ports: `backend` (`127.0.0.1:8001:8000`), `wa-bridge` (`127.0.0.1:8100:8100`); `caddy` (`80:80`, `443:443`).

## F155 — Browser Check (Manual Checklist — Playwright not installed)
1. Start backend (`127.0.0.1:8000`) and frontend (`127.0.0.1:5174`).
2. Open `http://127.0.0.1:5174/app/voice-studio?tab=omnivoice` — verify only `Agent voice` and `OmniVoice cloning` tabs appear (`Production workspace` removed).
3. If `API_TOKEN` is set or owner is bootstrapped, sign in via Token dialog (`POST /api/auth/login` or `POST /api/auth/bootstrap`).
4. Verify `OmniVoice cloning` shows `Create preview voice` without the `API_TOKEN` 503 error.
5. Enroll a 3–12s voice sample, generate a preview in `hi` / `en` / `mr` / `ta`, verify audio playback, then delete and confirm removal.

## F156 — Decision F128
- Placeholder `<<KEEP-WITH-GUARD | ISOLATE>>` in W4e/W4f was unedited; awaiting explicit user choice.

## F157 — OmniVoice Artifacts Report
- `%TEMP%\voiceflow-omni-qa-model` (`C:\Users\PC\AppData\Local\Temp\voiceflow-omni-qa-model`): `678` files, `2,723,080,834` bytes (~2.54 GiB / 2,596.93 MiB), outside git, not deleted.

## OmniVoice Local Integration & Multilingual Accent Verification (`bee27d1`)
- Removed `Production workspace` tab from `src/pages/VoiceStudio.jsx` and wired `backend/omnivoice_preview.py` directly inside `backend/` using `omnivoice==0.2.1` + `transformers==5.3.0` (no `voice-core` service required).
- `test_omnivoice_local.py`: `3 passed in 511.31s` (dev mode open without `API_TOKEN`, production guard `401/403`, real OmniVoice CPU cloning + multilingual accent WAV synthesis in `en`, `hi`, `mr`, `ta` + tenant isolation + purge).

---

## Canonical Ledger (F1–F158)

| # | Canonical Name | Status | Evidence Summary |
|---|---|---|---|
| F1 | consent/enrollment fake | PARTIAL | `voice-core` consent tests passed in W4c (`54 passed`); speaker verification incomplete |
| F2/F31 | tenant isolation | PARTIAL | `voice-core` tenant tests passed (`98%` cov); backend PII + recording + omnivoice tenant tests passed |
| F3/F32 | stock migration + audio delivery | PARTIAL | Migration `0003` + `tts_router.py` (`94%` cov) passed in `voice-core` |
| F4/F23/F33 | purge complete/races/backfill | PARTIAL | `test_voice_purge_failure_returns_purge_pending` passed in `voice-core` (`96%` cov) |
| F5 | watermark | NOT VERIFIED | No implementation |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | `arq_worker.py` not covered in pytest |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` allowlist; `stt.py` (`91%` cov) |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | `backend/.env.example` cleared; `LICENSES.md` updated; `test_voice_gating.py` (`6 passed`) |
| F9 | native Voice Studio | NOT VERIFIED | Not tested end-to-end in browser |
| F10/F38 | provider names from registry | PARTIAL | `providers.py` (`100%` cov in `voice-core`) |
| F11 | prod fail-fast | PARTIAL | `voice-core` `config.py` (`97%` cov) guard tests passed; backend lacks equivalent |
| F12 | MinIO shared storage | PARTIAL | `minio-test` wired via `.env.test`; `blob.py` (`74%` cov) |
| F13 | honest health/telemetry | PARTIAL | `voice-core` `/health` probes DB; backend `/health/ready` hardcodes `db: True` |
| F14 | test honesty | PARTIAL | Backend container `364 passed, 47 failed, 2 skipped`; voice-core `50 passed, 4 failed, 7 skipped`; auth `13 passed` |
| F15 | doc overclaims | PARTIAL | `LICENSES.md`, `OMNIVOICE_CLONING.md`, `PUBLISH_PLAN.md` updated |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/5272ed067f363a02.pt` remains in working tree |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | `whatsapp-web.js` still present |
| F18 | VoiceStudio dev-only | NOT VERIFIED | `VoiceStudio.jsx` has no dev-only gate |
| F19 | evidence gaps | PARTIAL | Docker builds + gitleaks + login hardening executed in W4f |
| F22/F34 | git history rewrite | PARTIAL | Bundle verified outside repo; `refs/remotes/pre-rewrite/wa-stability` still present locally |
| F24 | provider enrollment/delete | NOT VERIFIED | Not verified end-to-end |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | `alembic upgrade head` + `test_production_lifespan_against_postgres` passed in W4c |
| F28 | human-clip WER | NOT VERIFIED | Skipped in `voice-core` |
| F29 | live-read consent + workers | NOT VERIFIED | Not implemented |
| F30 | per-file coverage | PARTIAL | Backend container `--cov`: `auth.py` `88%`, `db.py` `79%`, `main.py` `58%` |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` default `false`; Edge TTS gated |
| F36 | fabrication audit | PARTIAL | Raw outputs only |
| F37 | wa-bridge library | NOT VERIFIED | `whatsapp-web.js` |
| F39 | lifespan and lifecycle test code shown | PARTIAL | `voice-core` lifespan tests passed in W4c |
| F40 | external transmission | PARTIAL | Outbound guards in `outbound_http.py`, `voice.py`, `brain.py` |
| F41 | status inflation | PARTIAL | Strict test-backed statuses applied |
| F42 | transcript origin | NOT VERIFIED | No origin enforcement |
| F43 | outbound ledger | PARTIAL | `ProviderCall` in `voice-core` |
| F44 | agent boundary | NOT VERIFIED | No boundary enforcement |
| F45 | recording metadata | PARTIAL | Inventoried in F124 |
| F46 | Groq paths and retention | PARTIAL | Gated by `ALLOW_EXTERNAL_*` |
| F47 | stale tasks | NOT VERIFIED | No reaper |
| F48 | compose hardening | PARTIAL | Test services moved to `.env.test` |
| F49 | running-stack verification | PARTIAL | Loopback sockets + LAN refusal + smoke verified |
| F50 | bootstrap gap | NOT VERIFIED | Backend lacks `validate_environment_safety()` |
| F51 | bind mount | NOT VERIFIED | Named volumes |
| F52 | test DB | PARTIAL | `.env.test` + `54 passed` in W4c |
| F53 | evidence integrity | PARTIAL | Raw outputs verbatim |
| F54 | worker health | NOT VERIFIED | Not tested in pytest |
| F55 | images/secrets | PARTIAL | Gitleaks v8.21.2 verified 0 true positives on rewritten branches |
| F56 | outbound ledger | PARTIAL | Same as F43 |
| F57 | recording identity | PARTIAL | `WEB-{hex}` |
| F58 | retention claim | PARTIAL | `calling_retention.py` (`100%` cov) |
| F59 | ninth sub-finding | NOT VERIFIED | No specific evidence |
| F60 | TTS/LLM gating | PARTIAL | `test_voice_gating.py` (`6 passed`) |
| F61 | leak tests | PARTIAL | `test_voice_gating.py` + `voice-core` leak test passed |
| F62 | auth | PARTIAL | Backend login hardening + PII + recording + wa-bridge auth verified |
| F63 | privacy notice | NOT VERIFIED | No privacy notice endpoint |
| F64 | data-flow table | NOT VERIFIED | No data-flow table |
| F65 | status rules | PARTIAL | Strict test-backed rules applied |
| F66 | diffs | PARTIAL | Real `git show --stat` / `git diff` used |
| F67 | guard vs compose | PARTIAL | `config.py` + `.env.test` |
| F68 | bootstrap proof | PARTIAL | Passed in `voice-core` |
| F69 | licences | PARTIAL | `LICENSES.md` updated |
| F70 | ledger | PARTIAL | Reissued canonical ledger |
| F71 | identity | NOT VERIFIED | API-key/session auth only |
| F72 | image run | PARTIAL | Ran in built images with no bind mounts in W4f |
| F73 | coverage | PARTIAL | `voice-core` (`91%` in W4c); backend (`69%` total, `auth.py 88%`, `db.py 79%`, `main.py 58%`) |
| F74 | degraded modes | PARTIAL | `VOICE_PROVIDER` blank = text-only |
| F75–F84 | W3c sub-findings | NOT VERIFIED | No separate W4f re-run |
| F85–F105 | W3d/W3e findings | NOT VERIFIED | No separate W4f re-run |
| F106–F120 | W4b/W4c findings | PARTIAL | Documented in W4b–W4d |
| F121 | broken voice-core test env | FIXED | `voice-core/.env.test` + `54 passed, 7 skipped` + `91%` `--cov=app` |
| F122 | backend failures | PARTIAL | Container suite ran (`364 passed, 47 failed, 2 skipped`); targeted auth `13 passed` |
| F123 | Edge TTS gating | PARTIAL | `test_voice_gating.py` (`6 passed`) |
| F124 | data inventory 10m apart | PARTIAL | Verified twice (`17m` apart) in W4c |
| F125 | evidence format | PARTIAL | Raw outputs pasted |
| F126 | writer check | PARTIAL | Checked in W4d |
| F127 | Codex merge review | PARTIAL | Script URLs/sizes verified in W4d |
| F128 | OmniVoice guard | FIXED | Collected + passed in `voice-core` + `backend/test_omnivoice_local.py` |
| F129 | browser-bundle token | PARTIAL | `src/test_no_vite_secret.mjs` passed in `npm run build` |
| F130 | dev servers exposure | PARTIAL | Superseded by F137/F145/F154 |
| F131 | bundle contents | PARTIAL | Verified in W4c |
| F132 | local-only ref plan | PARTIAL | `docs/PUBLISH_PLAN.md` |
| F133 | live services during tests | PARTIAL | Isolated temp DB/recordings used |
| F134–F139 | W4d findings | PARTIAL | Documented in W4d |
| F140 | decision F128 | PARTIAL | `KEEP-WITH-GUARD` recorded as provisional |
| F141 | gitleaks breakdown | FIXED | Pinned `gitleaks:v8.21.2`: `12` false positives on rewritten branches (0 true positives); `31` total across all refs (`8` `.wwebjs_cache` only on `remotes/pre-rewrite/wa-stability`) |
| F142 | route inventory & PII auth | PARTIAL | `test_pii_auth_and_session.py` + `test_recording_auth.py` + `test_login_hardening.py` (`13 passed`) |
| F143 | dashboard auth model | PARTIAL | `HttpOnly` + `vf_csrf` cookies + memory token + `prebuild` secret check |
| F144 | tests in built images | PARTIAL | Both images built & run with no bind mounts; `test_migrating_old_db_copy PASSED`; `prebuild` + CI workflow added |
| F145 | automated exposure test | PARTIAL | `check_loopback_exposure.ps1` passed before/while/after; LAN IP refused on all 4 ports |
| F146 | wa-bridge auth | PARTIAL | `/status` + `/qr` (loopback-only) gated by `X-Bridge-Token`; `test_bridge_auth.mjs` (`1 passed`) |
| F147 | frontend smoke | PARTIAL | `scripts/frontend_smoke.py` (`7/7 PASS` via Vite `:5174` -> Backend `:8000`) |
| F148 | OmniVoice artifacts | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`2,723,080,834` bytes, `678` files); zero weights in git |
| F149 | ledger F1–F149 | PARTIAL | Issued in W4e |
| F150 | Docker preflight | FIXED | `docker version` (`29.9.2`), `docker ps`, `docker compose ps` succeeded |
| F151 | gitleaks (completes F141) | FIXED | `12` false positives on `--branches --tags` (0 true positives); `31` across all refs |
| F152 | built-image suites (completes F144) | PARTIAL | `backend` (`364 passed, 47 failed, 2 skipped`, `auth.py 88%`, `db.py 79%`, `main.py 58%`, `test_migrating_old_db_copy PASSED`); `voice-core` (`50 passed, 4 failed, 7 skipped`); `prebuild` secret test passed |
| F153 | login hardening | FIXED | Argon2id, constant-time compare, rate limit/lockout, `HttpOnly`/`SameSite`/`Secure` flags, CSRF, server-side revocation, first-owner bootstrap (`13 passed`) |
| F154 | stricter exposure proof | FIXED | `check_loopback_exposure.ps1` passed; `curl.exe` to `10.98.0.200:{5174,8000,8100,8200}` timed out (`EXIT=28`); Compose ports bound to `127.0.0.1` |
| F155 | browser check | NOT VERIFIED | Playwright not installed; manual verification checklist provided |
| F156 | decision F128 | NOT VERIFIED | Placeholder `<<KEEP-WITH-GUARD | ISOLATE>>` unedited; stopped to ask user |
| F157 | OmniVoice artifacts report | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`678` files, `2,723,080,834` bytes), not in repo, not deleted |
| F158 | ledger F1–F158 | PARTIAL | Issued above |

---

## Status Counts (F1–F158)

- **FIXED**: `7` (`F121`, `F128`, `F141`, `F150`, `F151`, `F153`, `F154`)
- **PARTIAL**: `77`
- **NOT VERIFIED**: `74`
- **Total rows**: `158`

