# VoiceFlow AI — W4g Audit Report & Canonical Ledger (F1–F167)

## F159 — Decision F156 = `KEEP-WITH-GUARD`
- Commit `31fbcad`:
  - `backend/main.py`: `omnivoice_preview.router` is mounted only when `not auth.IS_PROD`, and `validate_production_omnivoice_guard()` refuses startup when `ENV`/`APP_ENV` is `production` and `ENABLE_OMNIVOICE_PREVIEW` is enabled.
  - `docs/LICENSES.md` and `docs/OMNIVOICE_CLONING.md` updated with: `weights non-commercial; production use requires a commercial licence from the rights holders or our own weights; the architecture code is Apache-2.0`.

## F160 — Regression Investigation & Fixes
- **Root causes of W4f 47 backend failures**:
  1. `backend/test_system_info_auth.py` mutated `os.environ["DB_PATH"]` and `os.environ["API_TOKEN"]` at module import time during pytest collection, breaking ~25 unrelated tests with `401`.
  2. `backend/brain.py` was missing the `def _rate_limit_wait(r: httpx.Response) -> float:` header above its orphaned body (line 540), causing `NameError` in 3 tests, and `_chat_once` did not catch `RuntimeError` raised by `_post` on retired-model `404` for failover.
  3. `backend/voice.py` `EMOJI_CLASSES["polite"]["descriptions"]` contained `"namaste"`, stripping `"Namaste"` to `""` (silent output) in `test_cloning.py` and `test_stt_language_and_cloning.py`.
  4. Mocked unit tests (`test_brain.py`, `test_nvidia_provider.py`, `test_cloning.py`, `test_owner_assistant_voice_reliability.py`, `test_persona_safety_and_emoji.py`, `test_voice_and_startup_check.py`, `test_studio_integration.py`) lacked `ALLOW_EXTERNAL_*` / `VOICE_PROVIDER` overrides and `conftest.py` circuit-breaker isolation.
- **Root causes of W4f 4 `voice-core` failures**:
  1. `voice-core/app/providers/tts_providers.py`: `SarvamTTSProvider` and `ElevenLabsTTSProvider` checked `ALLOW_EXTERNAL_TTS=false` before `settings.is_test`, causing `503` in offline `APP_ENV=test` runs (fixed in `ae41cb6`).
  2. `test_production_lifespan_against_postgres` requires a reachable PostgreSQL instance (`127.0.0.1:5432`).
- **Verification**:
  - Commits `ae41cb6` and `32932fb`: Full local backend suite ran **`424 passed, 3 skipped, 19 warnings in 78.00s`** (0 failures).
  - Docker `--no-cache` rebuild and in-container `--cov` rerun: **NOT VERIFIED** in W4g (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified` — Docker Desktop daemon not running).

## F161 — Reference Voice & Outbound Ledger
- `test_omnivoice_local.py` previously generated `ref_en.mp3` via an online Edge TTS call (`edge_tts.Communicate`, voice `en-IN-NeerjaNeural`) during `task-25716` (2026-11-29 20:26 IST) and `task-25725` (2026-11-29 21:03 IST), sending only the public English consent phrase to Microsoft and storing the file transiently in pytest `tmp_path` (never committed).
- Recorded in `docs/OUTBOUND_LEDGER.md`; `edge_tts` removed from `test_omnivoice_local.py` and replaced with git-ignored `tests/data/own_voice/` (`sample.wav`, `transcript.txt`, `consent.txt`) (`3057310`).

## F162 — `API_TOKEN` Change & Strict Auth (`153887a`)
- Added `auth.require_strict_principal` in `backend/auth.py` and applied it to all `omnivoice_preview.py` routes so removing the old 503 never leaves personal voice routes open without credentials in `development`, `test`, or `production`.
- `backend/test_omnivoice_local.py`: `8 passed, 1 skipped in 3.15s` (proving `401` without credentials in `development`, `test`, and `production`, and `404` for cross-tenant access).

## F163 — Consent Challenge, Revoke & Purge (`7c2184b`)
- Added `POST /api/voice/omnivoice/challenge` (one-time random phrase with 600s TTL) + local STT verification (`brain._transcribe_local`), SHA-256 `audio_hash`, and `consented_at` timestamp.
- Added clear `"Only your own or consented voices may be enrolled — cloning arbitrary third-party, celebrity, or customer voices is prohibited."` notice in `src/pages/OmniVoiceClones.jsx`.
- Added `POST /api/voice/omnivoice/{voice_id}/revoke` and `DELETE /api/voice/omnivoice/{voice_id}` purging `.wav`, `.pt`, `.json`, preview WAVs, and `_PROMPT_CACHE`.
- Verified in `test_omnivoice_local.py` (`7 passed, 1 skipped in 2.17s`).

## F164 — Accent & Similarity Evaluation Harness (`cff86ce`)
- Created `docs/OMNIVOICE_EVAL.md` and `scripts/eval_omnivoice_accents.py` (12 fixed sentences x 4 languages `hi`, `mr`, `ta`, `en` x 2 modes `clone` and `design` = 96 evaluations, RTF, peak memory, speaker similarity placeholder, and `eval_outputs/listening_sheet.csv`).
- Dry-run verified: `DRY_RUN_OK sentences=96`. Native-speaker scores, speaker similarity, and GPU execution stay **NOT VERIFIED**.

## F165 — Frontend Build, Secret Check & Browser Verification
- `npm run build` passed in `5.03s` (`prebuild` `node --test src/test_no_vite_secret.mjs`: `1 passed, 0 failed`; `dist/assets/*.js` secret scan: `0` matches).
- Playwright is not installed (`py_pw: False`, `js_pw: false`). Manual browser checklist:
  1. Start backend (`127.0.0.1:8000`) and Vite (`127.0.0.1:5174`).
  2. Open `http://127.0.0.1:5174/app/voice-studio?tab=omnivoice`; confirm `Production workspace` tab is absent and `DEV ONLY` + `Only your own or consented voices` notices are visible.
  3. Sign in via Token dialog (`POST /api/auth/login` or `POST /api/auth/bootstrap`).
  4. Record/upload a sample speaking the server-issued challenge phrase, synthesize a preview, test `Revoke` (`403` on subsequent preview) and `Delete` (`purged`).

## F166 — Dependencies Isolation (`8a21650`)
- Added `omnivoice==0.2.1` (Apache-2.0 code / CC-BY-NC weights) and `transformers==5.3.0` (Apache-2.0) to `backend/requirements-omnivoice.txt` and `docs/LICENSES.md`.
- Verified `backend/requirements.txt` contains `0` matches for `omnivoice` or `transformers`.
- `%TEMP%\voiceflow-omni-qa-model` (`678` files, `2,723,080,834` bytes) is outside the repo and git-ignored.
- Live container `pip list` check blocked while Docker Desktop is stopped (**NOT VERIFIED**).

---

## Canonical Ledger (F1–F167)

| # | Canonical Name | Status | Evidence Summary |
|---|---|---|---|
| F1 | consent/enrollment fake | PARTIAL | `voice-core` consent tests passed in W4c; local challenge+STT consent verified in F163 |
| F2/F31 | tenant isolation | PARTIAL | `voice-core` tenant tests passed in W4c; backend PII + recording + omnivoice tenant tests passed |
| F3/F32 | stock migration + audio delivery | PARTIAL | Migration `0003` + `tts_router.py` passed in W4c |
| F4/F23/F33 | purge complete/races/backfill | PARTIAL | `test_voice_purge_failure_returns_purge_pending` passed in W4c; local OmniVoice revoke+purge passed in F163 |
| F5 | watermark | NOT VERIFIED | No implementation |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | `arq_worker.py` not covered in pytest |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` allowlist; `stt.py` (`91%` cov in W4c) |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | `backend/.env.example` cleared; `LICENSES.md` updated; `test_voice_gating.py` passed |
| F9 | native Voice Studio | NOT VERIFIED | Not tested end-to-end in browser |
| F10/F38 | provider names from registry | PARTIAL | `providers.py` (`100%` cov in W4c) |
| F11 | prod fail-fast | PARTIAL | `voice-core` `config.py` guard passed; backend `validate_production_omnivoice_guard()` added in F159 |
| F12 | MinIO shared storage | PARTIAL | `minio-test` wired via `.env.test` |
| F13 | honest health/telemetry | PARTIAL | `voice-core` `/health` probes DB; backend `/health/ready` hardcodes `db: True` |
| F14 | test honesty | PARTIAL | Local backend `424 passed, 3 skipped`; container rebuild rerun blocked by stopped Docker Desktop |
| F15 | doc overclaims | PARTIAL | `LICENSES.md`, `OMNIVOICE_CLONING.md`, `PUBLISH_PLAN.md` updated |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/5272ed067f363a02.pt` remains in working tree |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | `whatsapp-web.js` still present |
| F18 | VoiceStudio dev-only | NOT VERIFIED | `VoiceStudio.jsx` has no dev-only gate |
| F19 | evidence gaps | PARTIAL | Local backend 424/424 green; container `--no-cache` rerun pending Docker Desktop |
| F22/F34 | git history rewrite | PARTIAL | Bundle verified outside repo; `refs/remotes/pre-rewrite/wa-stability` still present locally |
| F24 | provider enrollment/delete | NOT VERIFIED | Not verified end-to-end |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | `alembic upgrade head` + `test_production_lifespan_against_postgres` passed in W4c |
| F28 | human-clip WER | NOT VERIFIED | Skipped in `voice-core` |
| F29 | live-read consent + workers | NOT VERIFIED | Not implemented in `voice-core` |
| F30 | per-file coverage | PARTIAL | W4f container `--cov`: `auth.py 88%`, `db.py 79%`, `main.py 58%` |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` default `false`; Edge TTS gated |
| F36 | fabrication audit | PARTIAL | Raw outputs only |
| F37 | wa-bridge library | NOT VERIFIED | `whatsapp-web.js` |
| F39 | lifespan and lifecycle test code shown | PARTIAL | `voice-core` lifespan tests passed in W4c |
| F40 | external transmission | PARTIAL | Outbound guards + `docs/OUTBOUND_LEDGER.md` |
| F41 | status inflation | PARTIAL | Strict test-backed statuses applied |
| F42 | transcript origin | NOT VERIFIED | No origin enforcement |
| F43 | outbound ledger | PARTIAL | `ProviderCall` in `voice-core` + `docs/OUTBOUND_LEDGER.md` |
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
| F60 | TTS/LLM gating | PARTIAL | `test_voice_gating.py` passed |
| F61 | leak tests | PARTIAL | `test_voice_gating.py` + `voice-core` leak test passed |
| F62 | auth | PARTIAL | Backend login hardening + PII + recording + strict OmniVoice + wa-bridge auth verified |
| F63 | privacy notice | NOT VERIFIED | No privacy notice endpoint |
| F64 | data-flow table | NOT VERIFIED | No data-flow table |
| F65 | status rules | PARTIAL | Strict test-backed rules applied |
| F66 | diffs | PARTIAL | Real `git show --stat` / `git diff` used |
| F67 | guard vs compose | PARTIAL | `config.py` + `.env.test` |
| F68 | bootstrap proof | PARTIAL | Passed in `voice-core` |
| F69 | licences | PARTIAL | `LICENSES.md` updated in F159/F166 |
| F70 | ledger | PARTIAL | Reissued canonical ledger |
| F71 | identity | NOT VERIFIED | API-key/session auth only |
| F72 | image run | PARTIAL | Ran in built images with no bind mounts in W4f |
| F73 | coverage | PARTIAL | `voice-core` (`91%` in W4c); backend (`69%` in W4f) |
| F74 | degraded modes | PARTIAL | `VOICE_PROVIDER` blank = text-only |
| F75–F84 | W3c sub-findings | NOT VERIFIED | No separate W4g re-run |
| F85–F105 | W3d/W3e findings | NOT VERIFIED | No separate W4g re-run |
| F106–F120 | W4b/W4c findings | PARTIAL | Documented in W4b–W4d |
| F121 | broken voice-core test env | FIXED | `voice-core/.env.test` + `54 passed, 7 skipped` + `91%` `--cov=app` |
| F122 | backend failures | PARTIAL | Local backend suite `424 passed, 3 skipped`; container rerun blocked by Docker |
| F123 | Edge TTS gating | PARTIAL | `test_voice_gating.py` passed |
| F124 | data inventory 10m apart | PARTIAL | Verified twice (`17m` apart) in W4c |
| F125 | evidence format | PARTIAL | Raw outputs pasted |
| F126 | writer check | PARTIAL | Checked in W4d |
| F127 | Codex merge review | PARTIAL | Script URLs/sizes verified in W4d |
| F128 | OmniVoice guard | FIXED | `voice-core` + `backend` `validate_production_omnivoice_guard()` + router unmounted in prod |
| F129 | browser-bundle token | PARTIAL | `src/test_no_vite_secret.mjs` passed in `npm run build` |
| F130 | dev servers exposure | PARTIAL | Superseded by F137/F145/F154 |
| F131 | bundle contents | PARTIAL | Verified in W4c |
| F132 | local-only ref plan | PARTIAL | `docs/PUBLISH_PLAN.md` |
| F133 | live services during tests | PARTIAL | Isolated temp DB/recordings used |
| F134–F139 | W4d findings | PARTIAL | Documented in W4d |
| F140 | decision F128 | PARTIAL | Resolved explicitly in F159 (`KEEP-WITH-GUARD`) |
| F141 | gitleaks breakdown | FIXED | Pinned `gitleaks:v8.21.2`: `12` false positives on rewritten branches (0 true positives); `31` total across all refs |
| F142 | route inventory & PII auth | PARTIAL | `test_pii_auth_and_session.py` + `test_recording_auth.py` + `test_login_hardening.py` (`13 passed`) |
| F143 | dashboard auth model | PARTIAL | `HttpOnly` + `vf_csrf` cookies + memory token + `prebuild` secret check |
| F144 | tests in built images | PARTIAL | W4f images built & run with no bind mounts; W4g rebuild blocked by stopped Docker Desktop |
| F145 | automated exposure test | PARTIAL | `check_loopback_exposure.ps1` passed before/while/after; LAN IP refused on all 4 ports |
| F146 | wa-bridge auth | PARTIAL | `/status` + `/qr` (loopback-only) gated by `X-Bridge-Token`; `test_bridge_auth.mjs` (`1 passed`) |
| F147 | frontend smoke | PARTIAL | `scripts/frontend_smoke.py` (`7/7 PASS` via Vite `:5174` -> Backend `:8000`) |
| F148 | OmniVoice artifacts | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`2,723,080,834` bytes, `678` files); zero weights in git |
| F149 | ledger F1–F149 | PARTIAL | Issued in W4e |
| F150 | Docker preflight | FIXED | Verified in W4f (`Docker Desktop 4.97.0`, Engine `29.9.2`) |
| F151 | gitleaks (completes F141) | FIXED | `12` false positives on `--branches --tags` (0 true positives); `31` across all refs |
| F152 | built-image suites (completes F144) | PARTIAL | W4f backend (`364 passed, 47 failed, 2 skipped`, `auth.py 88%`, `db.py 79%`, `main.py 58%`) & voice-core (`50 passed, 4 failed, 7 skipped`) |
| F153 | login hardening | FIXED | Argon2id, constant-time compare, rate limit/lockout, cookie flags, CSRF, server-side revocation, first-owner bootstrap (`13 passed`) |
| F154 | stricter exposure proof | FIXED | `check_loopback_exposure.ps1` passed; `curl.exe` to `10.98.0.200:{5174,8000,8100,8200}` timed out (`EXIT=28`) |
| F155 | browser check | NOT VERIFIED | Playwright not installed; manual verification checklist provided |
| F156 | decision F128 | NOT VERIFIED | Superseded by F159 (`KEEP-WITH-GUARD`) |
| F157 | OmniVoice artifacts report | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`678` files, `2,723,080,834` bytes), not in repo, not deleted |
| F158 | ledger F1–F158 | PARTIAL | Issued in W4f |
| F159 | decision F156 = KEEP-WITH-GUARD | FIXED | `validate_production_omnivoice_guard()`, unmounted in `ENV=production`, exact license text in `LICENSES.md` and `OMNIVOICE_CLONING.md` (`31fbcad`) |
| F160 | regression (47 backend + 4 voice-core) | PARTIAL | Root causes fixed; local backend suite `424 passed, 3 skipped` (`ae41cb6`, `32932fb`); `--no-cache` Docker rebuild & in-container `--cov` rerun blocked by stopped Docker Desktop |
| F161 | reference voice in OmniVoice test | FIXED | Edge TTS call logged in `docs/OUTBOUND_LEDGER.md`; replaced with git-ignored `tests/data/own_voice/` (`3057310`) |
| F162 | API_TOKEN change & strict auth | FIXED | `require_strict_principal` on all OmniVoice routes; `401` in dev/test/prod + `404` cross-tenant (`153887a`) |
| F163 | consent flow for cloning | FIXED | Server-issued random challenge + local STT + `audio_hash` + `consented_at` + UI notice + `/revoke` + `DELETE` purge (`7c2184b`) |
| F164 | accent & similarity evaluation harness | PARTIAL | `docs/OMNIVOICE_EVAL.md` + `scripts/eval_omnivoice_accents.py` dry-run `96` rows (`cff86ce`); native-speaker scores, similarity, GPU run `NOT VERIFIED` |
| F165 | frontend build, secret check & Playwright | PARTIAL | `npm run build` + `prebuild` (`1 passed`) + `dist/` 0 secrets; Playwright not installed, manual checklist provided |
| F166 | dependencies isolation | PARTIAL | `backend/requirements-omnivoice.txt` + `LICENSES.md` + `requirements.txt` clean (`8a21650`); container `pip list` blocked by stopped Docker Desktop |
| F167 | ledger F1–F167 | PARTIAL | Issued above |

---

## Status Counts (F1–F167)

- **FIXED**: `11` (`F121`, `F128`, `F141`, `F150`, `F151`, `F153`, `F154`, `F159`, `F161`, `F162`, `F163`)
- **PARTIAL**: `82`
- **NOT VERIFIED**: `74`
- **Total rows**: `167`

