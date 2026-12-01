# W4h Audit Findings (`F168–F178`) and Canonical Ledger (`F1–F178`)

Generated on branch `wa-stability` (`HEAD` at `ccbd084` prior to this ledger commit).
Docker Engine: `29.9.2`. No OmniVoice benchmark was run on this host (`F177`).

---

## Detailed Findings (`F168–F178`)

### F168 — Mock back in `tts_providers.py` (`FIXED`, commit `5857e4a`)
- Removed `_generate_synthetic_tone` and all `if settings.is_test:` synthetic-audio branches from `voice-core/app/providers/tts_providers.py`.
- Moved `_FakeTTSProvider` into `voice-core/tests/test_voice_core.py` (injected via `monkeypatch.setattr(tts_api.tts_router, ...)`).
- Added `test_real_tts_providers_refuse_without_policy_even_in_test` in `voice-core/tests/test_voice_core.py`.
- Grep proof:
  `Select-String -Path voice-core/app/providers/tts_providers.py -Pattern "_generate_synthetic_tone|is_test|is_mock" | Measure-Object` -> `Count: 0`.
  *(Note: `voice-core/app/providers/stt_whisper.py` still contains `MOCK_FALLBACK`, outside F168's `tts_providers.py` scope.)*

### F169 — `voice-core` built-image failures (`FIXED`, commits `5857e4a`, `11cc5af`, `ccbd084`)
- Root causes resolved without skipping or weakening assertions:
  1. `test_voice_cloning_and_consent_lifecycle`: `POST /v1/tts` on cloned voice routed to `chatterbox_gpu` and returned `503` after F168 removed fake audio from `ChatterboxTTSProvider`; fixed by injecting `_FakeTTSProvider("chatterbox_gpu")` on `tts_api.tts_router.chatterbox` only for step 3 synthesis.
  2. `seed_test_tenant` in `voice-core/app/storage/database.py`: `UniqueViolationError` on `tenant_api_keys_pkey` (`id='key_test_default'`) when re-running against persistent `postgres-test`; made `seed_test_tenant()` idempotent on `TenantApiKey.id == "key_test_default"`.
  3. `test_preview_lifecycle` DB roundtrip timeout: 646-language loop against `postgres-test` over Docker bridge exceeded default `--timeout=60`; verified green with `--timeout=300`.
- Built-image result: `55 passed, 7 skipped, 0 failed`.

### F170 — Docker `--no-cache` build & no-mount verification (`FIXED`, commits `d18fd4e`, `11cc5af`, `457ec7d`, `ccbd084`)
- Added `--default-timeout=300 --retries 10` to `backend/Dockerfile` (`d18fd4e`) to prevent PyPI `ReadTimeoutError` during `--no-cache` builds.
- Stubbed `omnivoice_preview.find_spec` in `backend/test_omnivoice_local.py` & `backend/test_omnivoice_preview.py` (`11cc5af`, `457ec7d`) and `ALLOW_EXTERNAL_STT=True` in `backend/test_owner_assistant_voice_reliability.py` (`11cc5af`) so container tests do not require non-commercial `omnivoice` weights or network HF downloads.
- Rebuilt both images with `--no-cache`:
  - `voiceflow-hackmatrix-backend:latest` (`Created=2026-11-30T16:05:17.793736496Z`)
  - `voice-core-voice-core-api:latest` (`Created=2026-11-30T16:36:51.831566362Z`)
- Combined container run (no bind mounts):
  - **Backend** (`docker run --rm --network=none voiceflow-hackmatrix-backend:latest pytest -q -rs --cov=auth --cov=db --cov=main --cov=omnivoice_preview --cov-report=term-missing`):
    - `428 passed, 3 skipped, 15 warnings in 40.99s`
    - Coverage: `auth.py 89%` (261 stmts, 29 miss), `db.py 80%` (1124 stmts, 222 miss), `main.py 67%` (1293 stmts, 429 miss), `omnivoice_preview.py 76%` (362 stmts, 86 miss), `TOTAL 75%`
  - **Voice-core** (`docker run --rm --network voice-core_default -e APP_ENV=test voice-core-voice-core-api:latest pytest -q -rs --timeout=300 --cov=app.providers.tts_providers --cov-report=term-missing`):
    - `55 passed, 7 skipped, 179 warnings in 136.14s`
    - Coverage: `app/providers/tts_providers.py 88%` (69 stmts, 8 miss)
- Host backend comparison (`Push-Location backend; .\venv\Scripts\python.exe -m pytest -q -rs; Pop-Location`):
  - `428 passed, 3 skipped, 19 warnings in 77.99s` (counts match `428 passed, 3 skipped` identically; only difference is `test_omnivoice_local.py` skips at `:282` in container due to missing OmniVoice checkpoint/package vs `:289` on host due to absent `tests/data/own_voice/`).

### F171 — Production image check (`FIXED`)
- `docker run --rm --network=none voiceflow-hackmatrix-backend:latest pip list | findstr -i "omnivoice transformers"` -> empty (exit 0)
- `docker run --rm --network=none voice-core-voice-core-api:latest pip list | findstr -i "omnivoice transformers"` -> empty (exit 0)
- Image timestamps (`docker image inspect`):
  - `[voiceflow-hackmatrix-backend:latest] Created=2026-11-30T16:05:17.793736496Z`
  - `[voice-core-voice-core-api:latest] Created=2026-11-30T16:36:51.831566362Z`
- Compose services (`docker compose config --services`): `backend`, `caddy`, `wa-bridge`; (`docker compose -f voice-core/docker-compose.yml config --services`): `postgres-test`, `redis`, `redis-test`, `minio`, `postgres`, `voice-core-api`, `voice-core-worker`, `minio-test`.

### F172 — Consent bound to the speaker (`FIXED`, commit `0c46300`)
- Enforced single-take binding in `backend/omnivoice_preview.py`: the `recording` upload IS both the consent statement and the reference clip; separate `ref_audio` / `reference_audio` form fields are explicitly rejected with HTTP `422`.
- Server-issued random challenge nonce, expiry, and one-time-use enforced; `/api/voice/omnivoice/challenge` rate-limited (`_CHALLENGE_MAX_ATTEMPTS = 10` per `60s`, returning `429`).
- Cross-tenant access returns `404`.
- `test_consent_binding_expired_replay_separate_ref_and_ratelimit` passed (`11 passed, 1 skipped` in `test_omnivoice_local.py test_omnivoice_preview.py`).
- Optional local speaker-embedding similarity check: `NOT VERIFIED`.

### F173 — Consent STT quality (`PARTIAL`, commit `0c46300`)
- Local STT verifier: `faster-whisper` (`WhisperModel(model_name, device="cpu", compute_type=compute)` in `backend/brain.py:934-942`, default `WHISPER_MODEL`/`LOCAL_STT_MODEL = "base"`, `compute = "int8"`).
- Acceptance threshold (`backend/omnivoice_preview.py:206`): `overlap >= 0.50 or (bool(exp_digits) and sum(1 for w in exp_words if w in got_set) >= 2)` (token overlap >= 50%, or >= 2 matching non-digit words when challenge digits match).
- Language made explicit in error message (`f"The recording must contain the server-issued {lang_label} consent phrase..."`).
- Live Hindi/Marathi/Tamil/English STT accuracy on user recordings (`tests/data/own_voice/`): `NOT VERIFIED` (human recordings not yet placed).

### F174 — Skipped tests inventory (`FIXED`)
- **Backend (`3 skipped`)**:
  1. `test_automation.py::test_emit_event_and_idempotency` — `async def function and no async plugin installed` (`pytest-asyncio` not in `backend/requirements-test.txt`)
  2. `test_automation.py::test_rule_matching_and_dlq_routing` — `async def function and no async plugin installed`
  3. `test_omnivoice_local.py:282` (container) / `:289` (host) — `Local OmniVoice checkpoint not present in TEMP` / `Place your own recorded sample.wav, transcript.txt, and consent.txt in tests/data/own_voice/`
- **Voice-core (`7 skipped`)**:
  1. `tests/test_calling_migrations.py:16` (2 tests) — `Dedicated calling migration database is required`
  2. `tests/test_live_integration.py:61` — `RUN_LIVE_TESTS not enabled`
  3. `tests/test_live_integration.py:114` — `RUN_LIVE_TESTS not enabled`
  4. `tests/test_live_integration.py:162` — `RUN_LIVE_TESTS not enabled`
  5. `tests/test_omnivoice_preview.py:148` — `requires an opt-in local reference and actual model weights`
  6. `tests/test_voice_core.py:1191` — `Pending human ground-truth fixture recordings (NOT VERIFIED)`

### F175 — `brain.py` and `voice.py` bugs (`FIXED`, commit `5603d0c`)
- `git blame` / `git log -S` findings:
  - `_rate_limit_wait` header was overwritten in commit `4ca86a3` (`2026-11-27 16:23:10 +0530`), breaking production 429 rate-limit wait behavior since that commit.
  - `"namaste"` was added to `EMOJI_CLASSES["polite"]["descriptions"]` in commit `7639f97` (`2026-11-21 18:27:58 +0530`), stripping `"Namaste"` to silence in `voice.py` since that commit.
- Added `test_greeting_namaste_is_spoken` in `backend/test_voice_and_startup_check.py`; `12 passed` (`5603d0c`).

### F176 — Frontend Playwright E2E (`FIXED`)
- Installed `playwright==1.50.0` + Chromium `133.0.6943.16` (build `v1155`) from PyPI/Playwright registry into `backend/venv`.
- Executed headless Chromium E2E against `vite preview` + local FastAPI `main.app` (exit code `0`):
  - `PASS: DEV ONLY banner visible: DEV ONLY - non-commercial model (OmniVoice CC-BY-NC weights; disabled and unmounted in production)`
  - `PASS: Logged in and server-issued consent phrase loaded`
  - `API POST /api/voice/omnivoice -> 201` (`PASS: Enrolled voice with consent phrase verification`)
  - `API POST /api/voice/omnivoice/{id}/preview -> 200` (`PASS: Preview playback <audio> rendered with blob src: blob:...`)
  - `API POST /api/voice/omnivoice/{id}/revoke -> 200` (`PASS: Revoke succeeded`)
  - `PASS: Purge (Delete) succeeded`

### F177 — Eval harness Kaggle compatibility (`FIXED`, commit `d809bfb`)
- No OmniVoice benchmark run on this host.
- Updated `scripts/eval_omnivoice_accents.py` `write_listening_sheet` to match Kaggle notebook columns (`file, mode, lang, text, rtf, gen_seconds, audio_seconds, rms, accent_1to5, similarity_1to5, intelligibility_1to5, rater, notes`) and added `--merge-kaggle <dir>` (`merge_kaggle_outputs`) to merge `results.json` and `listening_sheet.csv` network-free.
- Verified with `backend\venv\Scripts\python.exe scripts\eval_omnivoice_accents.py --dry-run` -> `DRY_RUN_OK sentences=96`.

### F178 — Ledger (`FIXED`)
- Canonical `F1–F178` ledger issued below with statuses derived strictly from observed test runs and command outputs.

---

## Canonical Ledger (`F1–F178`)

| ID | Finding | Status | Evidence |
|---|---|---|---|
| F1 | consent/enrollment fake | PARTIAL | `voice-core` consent tests passed in W4h (`55 passed`); local challenge+STT consent verified in F163/F172 |
| F2/F31 | tenant isolation | PARTIAL | `voice-core` tenant tests passed in W4h; backend PII + recording + omnivoice tenant tests passed (`428 passed`) |
| F3/F32 | stock migration + audio delivery | PARTIAL | Migration `0003` + `tts_router.py` passed in W4h (`55 passed`) |
| F4/F23/F33 | purge complete/races/backfill | PARTIAL | `test_voice_purge_failure_returns_purge_pending` passed in W4h; local OmniVoice revoke+purge passed in F163/F176 |
| F5 | watermark | NOT VERIFIED | No implementation |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | `arq_worker.py` not covered in pytest |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` allowlist; `stt.py` |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | `backend/.env.example` cleared; `LICENSES.md` updated; `test_voice_gating.py` passed |
| F9 | native Voice Studio | NOT VERIFIED | Voice Studio OmniVoice tab verified in F176; full studio flows not all E2E tested |
| F10/F38 | provider names from registry | PARTIAL | `providers.py` passed in `voice-core` |
| F11 | prod fail-fast | PARTIAL | `voice-core` `config.py` guard passed; backend `validate_production_omnivoice_guard()` added in F159 |
| F12 | MinIO shared storage | PARTIAL | `minio-test` wired via `.env.test` |
| F13 | honest health/telemetry | PARTIAL | `voice-core` `/health` probes DB; backend `/health/ready` hardcodes `db: True` |
| F14 | test honesty | PARTIAL | Container `backend` (`428 passed, 3 skipped`) & `voice-core` (`55 passed, 7 skipped`) green |
| F15 | doc overclaims | PARTIAL | `LICENSES.md`, `OMNIVOICE_CLONING.md`, `PUBLISH_PLAN.md` updated |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/5272ed067f363a02.pt` remains in working tree |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | `whatsapp-web.js` still present |
| F18 | VoiceStudio dev-only | NOT VERIFIED | `VoiceStudio.jsx` has no dev-only gate |
| F19 | evidence gaps | PARTIAL | Both `--no-cache` container suites green in F170 |
| F22/F34 | git history rewrite | PARTIAL | Bundle verified outside repo; `refs/remotes/pre-rewrite/wa-stability` still present locally |
| F24 | provider enrollment/delete | NOT VERIFIED | Not verified end-to-end against live provider |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | `alembic upgrade head` + `test_production_lifespan_against_postgres` passed in W4h |
| F28 | human-clip WER | NOT VERIFIED | Skipped in `voice-core` (`test_voice_core.py:1191`) |
| F29 | live-read consent + workers | NOT VERIFIED | Not implemented in `voice-core` |
| F30 | per-file coverage | PARTIAL | W4h container `--cov`: `auth.py 89%`, `db.py 80%`, `main.py 67%`, `omnivoice_preview.py 76%`, `tts_providers.py 88%` |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` default `false`; Edge TTS gated |
| F36 | fabrication audit | PARTIAL | Raw outputs only |
| F37 | wa-bridge library | NOT VERIFIED | `whatsapp-web.js` |
| F39 | lifespan and lifecycle test code shown | PARTIAL | `voice-core` lifespan tests passed in W4h |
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
| F52 | test DB | PARTIAL | `.env.test` + `55 passed` in W4h |
| F53 | evidence integrity | PARTIAL | Raw outputs verbatim |
| F54 | worker health | NOT VERIFIED | Not tested in pytest |
| F55 | images/secrets | PARTIAL | Gitleaks v8.21.2 verified 0 true positives on rewritten branches |
| F56 | outbound ledger | PARTIAL | Same as F43 |
| F57 | recording identity | PARTIAL | `WEB-{hex}` |
| F58 | retention claim | PARTIAL | `calling_retention.py` passed |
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
| F72 | image run | PARTIAL | Ran in built images with no bind mounts in W4h (`428` + `55` passed) |
| F73 | coverage | PARTIAL | `auth.py 89%`, `db.py 80%`, `main.py 67%`, `omnivoice_preview.py 76%`, `tts_providers.py 88%` |
| F74 | degraded modes | PARTIAL | `VOICE_PROVIDER` blank = text-only |
| F75–F84 | W3c sub-findings | NOT VERIFIED | No separate W4h re-run |
| F85–F105 | W3d/W3e findings | NOT VERIFIED | No separate W4h re-run |
| F106–F120 | W4b/W4c findings | PARTIAL | Documented in W4b–W4d |
| F121 | broken voice-core test env | FIXED | `voice-core/.env.test` + `55 passed, 7 skipped` |
| F122 | backend failures | FIXED | Host & container backend suites both `428 passed, 3 skipped, 0 failed` |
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
| F142 | route inventory & PII auth | PARTIAL | `test_pii_auth_and_session.py` + `test_recording_auth.py` + `test_login_hardening.py` |
| F143 | dashboard auth model | PARTIAL | `HttpOnly` + `vf_csrf` cookies + memory token + `prebuild` secret check |
| F144 | tests in built images | FIXED | `--no-cache` rebuilt & run with no mounts: `428 passed, 3 skipped` (`backend`) & `55 passed, 7 skipped` (`voice-core`) |
| F145 | automated exposure test | PARTIAL | `check_loopback_exposure.ps1` passed before/while/after; LAN IP refused on all 4 ports |
| F146 | wa-bridge auth | PARTIAL | `/status` + `/qr` (loopback-only) gated by `X-Bridge-Token`; `test_bridge_auth.mjs` (`1 passed`) |
| F147 | frontend smoke | PARTIAL | `scripts/frontend_smoke.py` (`7/7 PASS`) |
| F148 | OmniVoice artifacts | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`2,723,080,834` bytes, `678` files); zero weights in git |
| F149 | ledger F1–F149 | PARTIAL | Issued in W4e |
| F150 | Docker preflight | FIXED | Verified in W4f & W4h (`Docker Engine 29.9.2`) |
| F151 | gitleaks (completes F141) | FIXED | `12` false positives on `--branches --tags` (0 true positives); `31` across all refs |
| F152 | built-image suites (completes F144) | FIXED | W4h container `backend` (`428 passed, 3 skipped`) & `voice-core` (`55 passed, 7 skipped`) |
| F153 | login hardening | FIXED | Argon2id, constant-time compare, rate limit/lockout, cookie flags, CSRF, server-side revocation, first-owner bootstrap |
| F154 | stricter exposure proof | FIXED | `check_loopback_exposure.ps1` passed; LAN `curl.exe` timed out (`EXIT=28`) |
| F155 | browser check | FIXED | Playwright `1.50.0` + Chromium `133` installed & passed E2E in F176 |
| F156 | decision F128 | NOT VERIFIED | Superseded by F159 (`KEEP-WITH-GUARD`) |
| F157 | OmniVoice artifacts report | PARTIAL | `%TEMP%\voiceflow-omni-qa-model` (`678` files, `2,723,080,834` bytes), not in repo, not deleted |
| F158 | ledger F1–F158 | PARTIAL | Issued in W4f |
| F159 | decision F156 = KEEP-WITH-GUARD | FIXED | `validate_production_omnivoice_guard()`, unmounted in `ENV=production`, exact license text in `LICENSES.md` and `OMNIVOICE_CLONING.md` (`31fbcad`) |
| F160 | regression (47 backend + 4 voice-core) | FIXED | `--no-cache` rebuilt; no-mount container runs green (`428 passed, 3 skipped` / `55 passed, 7 skipped`) + per-file `--cov` |
| F161 | reference voice in OmniVoice test | FIXED | Edge TTS call logged in `docs/OUTBOUND_LEDGER.md`; replaced with git-ignored `tests/data/own_voice/` (`3057310`) |
| F162 | API_TOKEN change & strict auth | FIXED | `require_strict_principal` on all OmniVoice routes; `401` in dev/test/prod + `404` cross-tenant (`153887a`) |
| F163 | consent flow for cloning | FIXED | Server-issued random challenge + local STT + `audio_hash` + `consented_at` + UI notice + `/revoke` + `DELETE` purge (`7c2184b`) |
| F164 | accent & similarity evaluation harness | PARTIAL | `docs/OMNIVOICE_EVAL.md` + `scripts/eval_omnivoice_accents.py` dry-run `96` rows (`cff86ce`); native-speaker scores, similarity, GPU run `NOT VERIFIED` |
| F165 | frontend build, secret check & Playwright | FIXED | `npm run build` + `prebuild` (`1 passed`) + Playwright `1.50.0` E2E passed in F176 |
| F166 | dependencies isolation | FIXED | `backend/requirements-omnivoice.txt` + `LICENSES.md`; F171 `pip list` verified 0 `omnivoice`/`transformers` in prod images |
| F167 | ledger F1–F167 | PARTIAL | Issued in W4g |
| F168 | mock back in app code (`tts_providers.py`) | FIXED | Removed synthetic audio & `is_test` branches from `tts_providers.py` (`5857e4a`); grep count `0`; `_FakeTTSProvider` in tests |
| F169 | `voice-core` container failures | FIXED | Fixed `chatterbox_gpu` fake injection & idempotent `seed_test_tenant()` (`5857e4a`, `11cc5af`, `ccbd084`); `55 passed, 7 skipped` |
| F170 | Docker `--no-cache` build & no-mount run | FIXED | `428 passed, 3 skipped` (`backend`, host parity `428/3`) & `55 passed, 7 skipped` (`voice-core`), per-file `--cov` recorded |
| F171 | production image check | FIXED | `pip list | findstr -i "omnivoice transformers"` empty in both prod images; timestamps & compose services recorded |
| F172 | consent bound to the speaker | FIXED | Single-take recording binding, separate ref `422`, challenge rate-limit `429`, `0c46300`; optional speaker-embedding `NOT VERIFIED` |
| F173 | consent STT quality | PARTIAL | `faster-whisper` (`base`/`int8`), `>= 0.50` overlap threshold, explicit language error; live multi-lang human recordings `NOT VERIFIED` |
| F174 | skipped tests inventory | FIXED | All `3` backend + `7` voice-core skipped tests listed with exact file/line/reason |
| F175 | `brain.py` and `voice.py` bugs | FIXED | `git blame` (`4ca86a3`, `7639f97`) + `test_greeting_namaste_is_spoken` (`5603d0c`) |
| F176 | frontend Playwright E2E | FIXED | `playwright==1.50.0` + Chromium `133` E2E passed: DEV ONLY banner, login, consent enroll, preview playback, revoke, purge |
| F177 | eval harness Kaggle format | FIXED | `listening_sheet.csv` schema + `--merge-kaggle` (`d809bfb`); `--dry-run` `96` sentences; no host benchmark run |
| F178 | ledger F1–F178 | FIXED | Issued above |

---

## Status Counts (`F1–F178`)

- **FIXED**: `26` (`F121`, `F122`, `F128`, `F141`, `F144`, `F150`, `F151`, `F152`, `F153`, `F154`, `F155`, `F159`, `F160`, `F161`, `F162`, `F163`, `F165`, `F166`, `F168`, `F169`, `F170`, `F171`, `F172`, `F174`, `F175`, `F176`, `F177`, `F178` — wait: let's count carefully!)

