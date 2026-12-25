# VoiceFlow AI — Project Change Memory (November 2026 & December 2026)

> **Generated:** 2026-12-10  
> **Repository:** `voiceflow-hackmatrix`  
> **Scope Covered:**  
> - **Current Month (December 2026: `2026-12-01` – `2026-12-10`):** **36 non-merge commits** across branches (`main`, `wa-stability`, `phase3`, `feature-tone-adapter`, `clone-bench`, `eval-any-model`) + current uncommitted/untracked & stashed workspace artifacts.  
> - **Previous Month (November 2026: `2026-11-01` – `2026-11-30`):** **147 unique non-merge commits** (`164` raw entries across branches before deduplicating PR #4 merges) spanning `ISSUE-01..ISSUE-15`, `voice-core` integration, `W1b–W4g` security/privacy audits (`F1–F177`), and OmniVoice cloning.

---

## Branch Topology Snapshot (as of `2026-12-10`)

| Branch | Tip Commit | Built From | Role / Summary |
| :--- | :--- | :--- | :--- |
| `main` (`origin/main`) | `a15f984` (Dec 2) | `wa-stability` merge | Production baseline with `S0–S10` and `Phase2B` encrypted secret store & Model Hub |
| `wa-stability` (`origin/wa-stability`) | `fe8ebec` (Dec 2) | `S0–S10` + `Phase2B` | Source branch merged into `main` |
| `phase3` (`origin/phase3`) | `0c7d4e1` (Dec 5) | `main` | `Stage1–Stage9`: real provider stats, smart router, Sarvam STT, OmniVoice WhatsApp live replies, ModelHub routing |
| `feature-website-source` | `0c7d4e1` (Dec 5) | `phase3` | Branched at `phase3` tip (untracked `backend/site_fetch.py` in working tree) |
| `feature-tone-adapter` (`origin/feature-tone-adapter`) | `04b4e4f` (Dec 6) | `phase3` | `T1–T5` + `T2b`: WhatsApp per-contact tone adaptation, provenance, deep sync, and hardening (+ `stash@{0}`) |
| `clone-bench` (`origin/clone-bench`) | `b7965e0` (Dec 8) | `phase3` | `C1` + `C1b`: offline voice-clone quality & ECAPA similarity/WER benchmark |
| `eval-any-model` (`HEAD`, `origin/eval-any-model`) | `4a15243` (Dec 10) | `phase3` | `E1` + `E1b` + latency + `E1c`: unified strict/faithful RAG evaluator for any chat LLM |

---

# PART A — December 2026 (Current Month) Complete Ledger

All **36 commits** in December 2026 listed chronologically by milestone, including **which files changed**, **what changed**, and **how it was implemented**.

---

## A1. Dec 1 — Sarvam Bulbul v3 TTS, Auth Fixes & Full Documentation (`main` / `wa-stability`)

### `f9cb01b` (2026-12-01) — *feat: Sarvam Bulbul v3 TTS, CSRF & STT fixes, full A-Z & free setup README with screenshots & audio demo*
- **Files Changed (38 files):**
  - Backend: `backend/voice.py`, `backend/auth.py`, `backend/brain.py`, `backend/main.py`, `backend/webcall.py`, `backend/run_backend.bat`, `backend/requirements-omnivoice.txt`, `backend/requirements-test.txt`, `backend/test_login_hardening.py`, `backend/test_voice_and_startup_check.py`
  - Frontend: `src/pages/VoiceStudio.jsx`, `src/pages/WebCall.jsx`, `src/test_no_vite_secret.mjs`
  - Infra & Config: `Caddyfile`, `compose.pilot.yml` (`A`), `.gitleaks.toml`
  - Docs & Media: `README.md`, `docs/FREE_HOSTING_PLAN.md` (`A`), `docs/W4h_FINDINGS.md` (`A`), `docs/KAGGLE_OMNIVOICE_PIPELINE.md`, `docs/OMNIVOICE_EVAL.md`, `docs/OUTBOUND_LEDGER.md`, `docs/PUBLISH_PLAN.md`, `docs/W4c..g_FINDINGS.md`, `docs/media/*` (`analytics.png`, `dashboard.png`, `demo-hindi-greeting.mp3/.mp4`, `omnivoice-cloning.png`, `stock.png`, `voice-studio.png`, `webcall.png`), `scripts/kaggle_omnivoice_server.py`, `tests/data/own_voice/README.md`
- **What & How:**
  - Added native **Sarvam Bulbul v3** TTS (`_sarvam_key()`, `_sarvam_library()`, `async def _sarvam_speak()`) in `backend/voice.py` with speaker selection (`SARVAM_SPEAKER`) and Wav/Audio conversion, preserving cloning fallback rules.
  - Updated `backend/auth.py` and `backend/main.py` CSRF/session handling and updated `Caddyfile` + added `compose.pilot.yml` for pilot hosting alongside `docs/FREE_HOSTING_PLAN.md` and `docs/W4h_FINDINGS.md`.
  - Expanded `README.md` with A–Z setup instructions, free-tier setup, screenshots, and Hindi greeting demo audio/video; updated streaming UI handling in `VoiceStudio.jsx` and `WebCall.jsx`.

### `6d4a4b8` (2026-12-01) — *docs: add 4 architecture/tool/automation/cloning Mermaid diagrams and 9 clean screenshots + audio demo to README*
- **Files Changed:** `README.md` (`M`), `docs/media/agents.png` (`A`), `docs/media/landing.png` (`A`), `docs/media/learning.png` (`A`)
- **What & How:** Added 4 Mermaid diagrams covering system architecture, tool execution, automation, and voice cloning flows plus 3 additional UI screenshots to `README.md`.

---

## A2. Dec 2 — Stability Sweep (`S0–S10`) & Encrypted Provider Secrets + Metrics (`Phase2B`)

Merged to `main` via `a15f984` (2026-12-02 18:32:39).

### `8593e91` (2026-12-02) — *S0: stop tracking bridge.prev.log and isolate outbound policy flags in tests*
- **Files Changed:** `backend/conftest.py` (`M`), `wa-bridge/bridge.prev.log` (`D`)
- **What & How:** Removed committed runtime log `wa-bridge/bridge.prev.log` from git tracking and updated `isolate_auth_and_voice_state` fixture in `conftest.py` to reset `ALLOW_EXTERNAL_STT/LLM/TTS/TELEPHONY` on `outbound_http` between tests so env flags never leak across suites.

### `381aaad` (2026-12-02) — *S2: fail loudly on unsupported VOICE_PROVIDER instead of silent Cartesia fallback*
- **Files Changed:** `backend/voice.py` (`M`), `backend/test_voice_provider.py` (`A`)
- **What & How:** Made `backend/voice.py` validate `VOICE_PROVIDER` explicitly during reload/synthesis and raise an explicit error for unknown providers instead of silently falling back to Cartesia; added `test_voice_provider.py`.

### `7b31405` (2026-12-02) — *S3: register Sarvam TTS in provider_registry, env examples, and Landing copy*
- **Files Changed:** `backend/provider_registry.py` (`M`), `.env.example` (`M`), `src/data.js` (`M`)
- **What & How:** Added `"sarvam"` TTS entry to `PROVIDER_REGISTRY`, added Sarvam env variables to `.env.example`, and updated `src/data.js` landing copy.

### `007ceed` (2026-12-02) — *S4/S5: expose cloning failures in health/profile/UI and verify multi-clip enrollment*
- **Files Changed:** `backend/cloning.py` (`M`), `backend/voice.py` (`M`), `backend/main.py` (`M`), `src/pages/VoiceStudio.jsx` (`M`), `backend/test_cloning.py` (`M`)
- **What & How:** Added `_record_result()` in `cloning.py` and `_clone_last_error()` in `voice.py` so failed cloning conversions expose concrete status reasons through `/health` / profile APIs and `VoiceStudio.jsx`; verified multi-clip enrollment passes all clips in `test_cloning.py`.

### `3f99160` (2026-12-02) — *S7: standardize .env.example files, quote BUSINESS_NAME, and document policy/cloning flags*
- **Files Changed:** `.env.example` (`M`), `backend/.env.example` (`M`)
- **What & How:** Quoted `"VoiceFlow Demo"` in both `.env.example` files and added documented defaults for `ALLOW_EXTERNAL_*`, `SARVAM_*`, `CLONE_TIMEOUT_SECONDS`, `ENABLE_OMNIVOICE_PREVIEW`, and `OMNIVOICE_KAGGLE_URL`.

### `28614e8` (2026-12-02) — *S8: remove verified dead code and unused imports across backend*
- **Files Changed:** `backend/adaptive.py`, `backend/assistant_auth.py`, `backend/cloning.py`, `backend/db.py`, `backend/webcall_gate.py`
- **What & How:** Pruned dead helper functions and unused imports (e.g., unused `list_clones` in `cloning.py`, unused token helper in `assistant_auth.py`).

### `54e84f8` (2026-12-02) — *S9: wire worker.schedule into bookings, remove shadowed should_auto_reply, fix async automation tests*
- **Files Changed:** `backend/tools.py` (`M`), `backend/db.py` (`M`), `backend/test_automation.py` (`M`)
- **What & How:** Wired `worker.schedule("reminder", ..., delay_seconds=3600)` into `_book_appointment` in `tools.py`, deleted shadowed `should_auto_reply` wrapper in `db.py`, and switched `test_automation.py` markers to `@pytest.mark.anyio`.

### `1c3f1f2` (2026-12-02) — *S10: deduplicate root scripts/ARCHITECTURE.md, move reports/logo to docs, and update provider docs*
- **Files Changed:** `ARCHITECTURE.md` (`D`), `run.bat` (`D`), `README.md` (`M`), `docs/ARCHITECTURE.md` (`M`), renamed `voiceflow_ai_logo_*.jpg` -> `docs/media/voiceflow_logo.jpg` and `.doc` reports -> `docs/voiceflow_phase1_report.doc` / `docs/voiceflow_phase2_report.doc`
- **What & How:** Removed duplicate root `ARCHITECTURE.md` and `run.bat`, consolidated reports and logo under `docs/`.

### `482f585` (2026-12-02) — *Phase2B-K1: encrypted provider secret store, provider_stats schema, and test dotenv guard*
- **Files Changed:** `.gitignore` (`M`), `backend/requirements.txt` (`M`), `backend/secrets_store.py` (`A`), `backend/db.py` (`M`), `backend/brain.py` (`M`), `backend/main.py` (`M`), `backend/test_secrets_store.py` (`A`)
- **What & How:**
  - Created `secrets_store.py` using `cryptography.fernet` (`_resolve_fernet_key()`, allowlisted key names via `allowed_names()`, `get`/`set`/`delete`/`status`).
  - Added `secrets` and `provider_stats` tables + `idx_provider_stats_kind` index in `db.py` (`secret_get/set/delete`, `record_provider_call`, `provider_stats_summary`).
  - Added `VF_TEST_MODE=1` dotenv load guard so tests never accidentally load developer `.env` tokens.

### `3398713` (2026-12-02) — *Phase2-M5/K4: add WER/CER metrics and call-time encrypted secret lookup across providers*
- **Files Changed:** `backend/metrics.py` (`A`), `backend/test_metrics.py` (`A`), `backend/brain.py` (`M`), `backend/voice.py` (`M`), `backend/provider_registry.py` (`M`)
- **What & How:**
  - Added `metrics.py` implementing `normalize_text`, `_levenshtein`, `wer`, and `cer`.
  - Added `_secret()` in `brain.py`, `_lookup_key()` in `provider_registry.py`, and `_cartesia_key()` / encrypted lookup in `voice.py` so runtime API calls prefer UI-saved encrypted secrets seamlessly.

### `3ed4cdd` (2026-12-02) — *Phase2B-K2/K3/M6/M7: encrypted UI provider key routes, live tests, benchmark, and ModelHub Setup panel*
- **Files Changed:** `backend/main.py` (`M`), `backend/test_models_keys_api.py` (`A`), `src/pages/ModelHub.jsx` (`M`)
- **What & How:**
  - Added authenticated rate-limited routes `PUT/DELETE /api/models/{model_id:path}/key`, `POST /api/models/{model_id:path}/test`, `POST /api/models/benchmark`, and `GET /api/models/benchmark/latest` (`_enforce_key_write_rate`, `_require_key_management_allowed`).
  - Added inline API key Setup, Save & Test, Remove UI Key, and benchmark runner UI in `ModelHub.jsx`.

### `fe8ebec` (2026-12-02) — *chore: normalize trailing newline in metrics and key test files*
- **Files Changed:** `backend/metrics.py`, `backend/test_metrics.py`, `backend/test_models_keys_api.py`, `backend/test_secrets_store.py`

---

## A3. Dec 4–5 — Smart Provider Router, Live Telemetry, Sarvam STT & Live OmniVoice (`phase3`: `Stage1–Stage9`)

### `967c9be` (2026-12-04) — *Stage1: clone policy check, secrets-aware switch, honest hub status*
- **Files Changed:** `backend/main.py`, `backend/provider_registry.py`, `backend/voice.py`, `backend/test_doctor_and_fixes.py`, `backend/test_models_hub.py`
- **What & How:** Promoted `lookup_key(env_name)` as public API in `provider_registry.py`, enforced `ALLOW_EXTERNAL_TTS` on clone voice synthesis when using external paths, made `/api/models/switch` resolve secrets-store keys, and fixed hub configured/misconfigured reporting (`test_models_hub.py`).

### `125bf54` (2026-12-04) — *Stage2: record real provider stats, live latency in hub*
- **Files Changed:** `backend/brain.py`, `backend/voice.py`, `backend/db.py`, `backend/main.py`, `backend/provider_registry.py`, `backend/test_provider_stats_recording.py` (`A`)
- **What & How:** Added `_record_stt` / `_timed_stt` (`brain.py`) and `_record_tts` / `_timed_tts` (`voice.py`) writing real call latency and success/failure counts into `provider_stats` (without storing customer text/PII), 7-day rolling percentile summary (`db.py`), and `liveLatency` strings on `/api/models/hub` cards.

### `7f29028` (2026-12-04) — *Stage3: provider router with manual/fastest/balanced/accurate*
- **Files Changed:** `backend/provider_router.py` (`A`), `backend/test_provider_router.py` (`A`), `backend/brain.py`, `backend/voice.py`, `backend/doctor.py`, `backend/main.py`, `backend/provider_registry.py`
- **What & How:** Implemented `provider_router.py` supporting `manual`, `fastest`, `balanced`, and `accurate` routing modes (`order(kind, language)`, `_score`, `routing_summary`) using live `provider_stats` latencies + benchmark WER, wired ordered fallback execution (`_run_stt` in `brain.py`, `_speak_with` in `voice.py`) under total latency budgets, and exposed `GET/PUT /api/models/routing`.

### `ebb903a` (2026-12-04) — *Stage4: Sarvam STT provider*
- **Files Changed:** `backend/brain.py`, `backend/provider_registry.py`, `backend/main.py`, `backend/test_sarvam_stt.py` (`A`), `backend/test_provider_router.py`, `src/Landing.jsx`, `src/data.js`, `src/pages/ModelHub.jsx`
- **What & How:** Registered `sarvam-stt` (`saaras:v4`) in `PROVIDER_REGISTRY`, implemented `_sarvam_language_code`, `_allow_external_stt_runtime`, and `async def _transcribe_sarvam` in `brain.py` with key-masked HTTP error handling, integrated it with `provider_router`, and updated UI/landing labels.

### `d103181` (2026-12-04) — *Stage5: OmniVoice clones in WhatsApp voice replies, gated live calls*
- **Files Changed:** `backend/cloning.py`, `backend/omnivoice_preview.py`, `backend/voice.py`, `backend/main.py`, `backend/webcall.py`, `backend/whatsapp.py`, `backend/test_omnivoice_live.py` (`A`), `src/pages/OmniVoiceClones.jsx`
- **What & How:**
  - Added strict `_wav_to_mp3` in `cloning.py` and `OmniVoiceError`, `is_voice_usable()`, `synthesize_voice()`, `_record_result()` in `omnivoice_preview.py`.
  - Wired `omni:` voices via `_parse_omni_id`, `_omni_status`, `_omni_speak` in `voice.py` so WhatsApp voice notes play live OmniVoice clones directly, while WebCall live calls are explicitly gated behind `POST /api/voice/omnivoice/{voice_id}/benchmark` and `PUT /api/voice/omnivoice/live-calls` (falling back safely to base voice if revoked/timed out/ungated).

### `d013d34` (2026-12-04) — *Stage6: routing mode control, live stats and play sample in Model Hub*
- **Files Changed:** `backend/main.py`, `backend/voice.py`, `src/pages/ModelHub.jsx`, `src/test_modelhub_routing.test.js` (`A`)
- **What & How:** Added Model Hub routing mode selector (`manual`/`fastest`/`balanced`/`accurate`), live latency/success badges, and sample playback controls (`_speak_with`).

### `64e43ee` (2026-12-04) — *Stage7: docs match behaviour*
- **Files Changed:** `.env.example`, `README.md`, `backend/.env.example`, `backend/provider_registry.py`, `docs/ARCHITECTURE.md`, `src/pages/ModelHub.jsx`, `src/pages/VoiceStudio.jsx`
- **What & How:** Synchronized documentation, `.env.example` descriptions, and ModelHub/VoiceStudio copy with actual provider routing, cloning, and Sarvam behaviour.

### `aefb9e3` (2026-12-04) — *Stage8: history scrub instructions*
- **Files Changed:** `SCRUB_HISTORY.md` (`A`)
- **What & How:** Documented repository history scrubbing procedure for removing accidentally tracked sensitive/build artifacts.

### `0c7d4e1` (2026-12-05) — *Stage9: test isolation, pydub dependency, Sarvam length guard*
- **Files Changed:** `backend/brain.py`, `backend/cloning.py`, `backend/requirements.txt`, `backend/test_omnivoice_live.py`, `backend/test_sarvam_stt.py`
- **What & How:** Added `pydub` to `requirements.txt` and `_configure_pydub_ffmpeg()` in `cloning.py`; added `_wav_duration_seconds`, `_probe_duration_ffmpeg`, and `_audio_duration_seconds` in `brain.py` to enforce Sarvam STT's `<= 30s` audio limit (falling back cleanly on longer clips).

---

## A4. Dec 6 — Per-Contact Adaptive WhatsApp Tone (`feature-tone-adapter`: `T1–T5` + `Fix` + `T2b`)

### `e833382` (2026-12-06) — *T1: message provenance and contact_styles schema*
- **Files Changed:** `backend/db.py`, `backend/main.py`, `backend/whatsapp.py`, `backend/tools.py`, `backend/worker.py`, `backend/test_tone_provenance.py` (`A`)
- **What & How:** Added message `origin` column (`customer`, `bot_ai`, `bot_template`, `owner_device`, `human_dashboard`), created `contact_styles` table in `db.py`, implemented `is_training_text()` & `_matches_recent_bot_message()` so echoed bot replies without `wa_id` never masquerade as owner training samples, and ensured `opt_out` / delete / purge remove associated `contact_styles` rows.

### `1b64f52` (2026-12-06) — *T2: per-contact tone analyzer*
- **Files Changed:** `backend/tone_adapter.py` (`A`), `backend/test_tone_adapter.py` (`A`)
- **What & How:** Built `tone_adapter.py` with `fetch_owner_training_pairs()` (bot fingerprint exclusion), `redact()` (phones, OTPs, emails, amounts), `refresh_contact_style()` LLM extraction returning strict validated JSON (`pending` status by default), daily budget tracking (`ToneBudgetError`), lock/cooldown gating, and profanity/unsafe-field sanitization (`_is_safe_phrase`, `_sanitize_summary`).

### `f7546c1` (2026-12-06) — *T3: tone wiring, routes and preview*
- **Files Changed:** `backend/tone_adapter.py`, `backend/brain.py`, `backend/db.py`, `backend/main.py`, `backend/whatsapp.py`, `backend/test_tone_wiring.py` (`A`)
- **What & How:** Added per-contact tone cache + invalidation (`_invalidate_tone_cache`), `style_prompt_block()` injected into `brain.py` / `whatsapp.py` ONLY for `approved` profiles when global switch is enabled, background refresh hooks (`maybe_refresh_for_phones`), and authenticated tenant-scoped REST endpoints `GET/PUT /api/whatsapp/tone-settings`, `GET /api/whatsapp/styles`, and `GET/PUT/POST approve/POST refresh/POST preview/DELETE /api/whatsapp/styles/{phone}`.

### `69866ee` (2026-12-06) — *T4: per-contact tone UI*
- **Files Changed:** `src/pages/WhatsApp.jsx`, `src/test_whatsapp_tone.test.js` (`A`)
- **What & How:** Added global tone adaptation toggle, per-contact tone badge/chip (`toneChipLabel`), editable style controls (warmth/slang/emoji/address form/lock), approve/reset/re-analyze/preview buttons, and friendly error formatting (`formatLanguageMix`, `formatToneError`) in `WhatsApp.jsx`.

### `a9c6357` (2026-12-06) — *T5: single-chat deep sync*
- **Files Changed:** `wa-bridge/index.js`, `backend/whatsapp_web.py`, `backend/main.py`, `backend/test_whatsapp_sync_chat.py` (`A`)
- **What & How:** Added `POST /sync-chat` in `wa-bridge`, `whatsapp_web.sync_chat(phone, limit=40)`, and `_maybe_deep_sync_contact` in `main.py` triggered during style refresh when a contact's stored message count is below threshold (rate-limited hourly).

### `ed845a9` (2026-12-06) — *Fix: visible tone-settings error alert and tenant_id migration v7*
- **Files Changed:** `backend/db.py`, `backend/test_tone_provenance.py`, `src/pages/WhatsApp.jsx`
- **What & How:** Added schema migration `v7` ensuring `conversations` and `contacts` have `tenant_id` on upgraded legacy DBs, and exposed visible 401/404 alerts when toggling tone settings in `WhatsApp.jsx`.

### `04b4e4f` (2026-12-06) — *T2b: tone analyzer hardening*
- **Files Changed:** `backend/tone_adapter.py`, `backend/main.py`, `backend/test_tone_adapter.py`, `backend/test_tone_wiring.py`, `backend/test_legacy_db_tone.py` (`A`)
- **What & How:**
  - **Performance:** Bounded fetch to last 600 messages (`ORDER BY id DESC LIMIT 600`), exact normalized set + `bisect` ±5s window + length-ratio/char-bitmask/`SequenceMatcher.quick_ratio()` pre-filters on last 300 bot bodies, and offloaded DB fetch via `asyncio.to_thread` after cheap cooldown/lock/status checks.
  - **Prompt Injection Defense:** Collapsed newlines/whitespace (`' '.join(s.split())`) and serialized user prompt as structured JSON `{role: 'owner'|'them', text}` array with explicit non-instruction system rules.
  - **Validation & Redaction:** Leetspeak/separator-normalized Hinglish & English profanity filter + markup strip + regex masking for 4+ digit runs, `lakh/crore/k/hazar` amounts, and `otp/pin/cvv/code` numbers.
  - **Failure & Budget Safety:** Preserved `approved` profiles during auto-refresh, recorded `tone_last_attempt` with 30-min error cooldown vs 6-hour success cooldown, wrapped LLM calls in safe try/except, made `_increment_daily_count` atomic (`threading.Lock`), verified every `main.py` caller runs via `BackgroundTasks` safely, and tested full v6->v7 legacy migration (`test_legacy_db_tone.py`).

---

## A5. Dec 8 — Voice Clone Quality Benchmark (`clone-bench`: `C1` + `C1b`)

### `1724cb9` (2026-12-08) — *C1: voice clone quality benchmark*
- **Files Changed:** `backend/scripts/clone_bench.py` (`A`), `backend/test_clone_bench.py` (`A`), `.gitignore` (`M`), `README.md` (`M`)
- **What & How:** Built extensible adapter-registry benchmark (`EngineAdapter`: `omnivoice`, `openvoice`) sweeping `--steps` (`12,16,24,32`) and `--ref-seconds` (`3,6,10`) across Hindi, Hinglish, English, and numbers sentences; measures latency, local Whisper WER (`ALLOW_EXTERNAL_STT`-gated), SpeechBrain ECAPA speaker cosine similarity (`cosine_similarity`), writes timestamped WAVs + `results.csv` + `results.md`, and prints step-plateau & median-latency summaries without committing audio.

### `b7965e0` (2026-12-08) — *C1b: clone benchmark calibration, safer WER, listening page*
- **Files Changed:** `backend/scripts/clone_bench.py`, `backend/test_clone_bench.py`
- **What & How:** Updated `BENCHMARK_SENTENCES` with Devanagari WER reference for Hinglish & word-spelled reference (`पंद्रह सौ`) with numeral normalization for `1500`; added `--ref-wav2` and `--negative-wav` (with Edge/Sarvam default baseline synthesis) to compute calibrated `relative_similarity` and warn if `upper <= lower`; added `--sentences` / `--quick` flags + live ETA countdown with 5s interrupt window; added n-gram repetition loop `'unreliable'` WER detector; generated local offline `<audio controls>` `index.html` listening page sorted by `relative_similarity`.

---

## A6. Dec 8–10 — Unified Any-Model RAG Evaluation & Latency/Faithfulness Hardening (`eval-any-model`: `E1`, `E1b`, `E1c`)

### `da89bbf` (2026-12-08) — *E1: RAG eval for any chat model*
- **Files Changed:** `backend/provider_registry.py`, `backend/run_rag_eval.py` (`A`), `backend/run_rag_eval_nemotron.py`, `backend/main.py`, `src/pages/ModelHub.jsx`, `backend/test_rag_eval_runner.py` (`A`)
- **What & How:** Enabled `eval_gate_required: True` on `deepseek-ai/deepseek-v4.1-flash` for chat use while keeping `vision.py` (`NVIDIA_MODEL_VISION`) ungated; generalized the 45-question RAG eval (`DEV_SET` 30 + `HELD_OUT_SET[:15]` 15) into `run_rag_eval.py --model <id>` (resolving keys via `lookup_key` and restoring `brain.CHAT_*` in `finally`), converted `run_rag_eval_nemotron.py` to a 3-line wrapper, added `evalStatus` to `/api/models/hub`, and rendered `'RAG eval: passed / failed / not run'` badges on `ModelHub.jsx`.

### `b5780ef` (2026-12-09) — *E1b: strict, faithful, clean RAG eval*
- **Files Changed:** `backend/brain.py`, `backend/rag.py`, `backend/run_rag_eval.py`, `backend/main.py`, `src/pages/ModelHub.jsx`, `backend/test_rag_eval_runner.py`
- **What & How:** Added `brain.EVAL_PROVIDER_OVERRIDE` so `chat_providers()` returns strictly `[override]` (no `_secret()`, no Groq/NVIDIA fallback), wired override into `rag.classify_query_llm` + new `_call_eval_provider`; tracked provider/classifier errors (`LAST_PROVIDER_ERROR`, `LAST_CLASSIFIER_ERROR`) so `>2` split errors write `'error'` and exit code `2` while `T3_BUSINESS_REFUSAL_OFFLINE` / timeouts never inflate `refusal_correct`; implemented `find_ungrounded_facts()` checking numbers/times/prices/proper nouns on `T1_LOCAL_GROUNDED` answers (`ungrounded_facts` + `hallucinations`); deleted non-global `agent_id=9901` KB docs + cleared `_RAG_CACHE` before and in `finally:`; stored `model_id`, `provider_host`, `date`, `errors` and showed `RAG eval: error — <date> · <N> errors` in `ModelHub.jsx`.

### `ab4c12d` (2026-12-10) — *E1b: reduce RAG eval latency via pooling, concurrency, and fast decoding*
- **Files Changed:** `backend/rag.py`, `backend/run_rag_eval.py`, `backend/test_rag_eval_runner.py`
- **What & How:** Added persistent keep-alive `httpx.Client` pool (`_get_eval_http_client`/`close_eval_http_client`) eliminating per-question TLS handshakes, bounded `ThreadPoolExecutor` concurrency (`--concurrency`, default `4`) with thread-local `_ERR_LOCAL` error tracking and `_CACHE_LOCK` cache locking, reduced `max_tokens` (`120` generation, `5` classifier) and disabled slow reasoning chains (`enable_thinking=False` / `reasoning_effort="low"`), and returned `chunks` in `answer_query` to skip redundant second retrieval in `evaluate_set`.

### `4a15243` (2026-12-10) — *E1c: no false positives in faithfulness check*
- **Files Changed:** `backend/run_rag_eval.py`, `backend/test_rag_eval_runner.py`
- **What & How:** Updated `find_ungrounded_facts` with `_is_sentence_initial()` so sentence-leading capitalized words are never flagged alone while keeping strict checks on numbers, prices, times, title-prefixed names (`Dr.`, `Mr.`, `Mrs.`, `Ms.`, `Prof.`, `Shri`, `Smt.`), 2+ letter acronyms, multi-word names, and mid-sentence proper nouns; added 25-word `_OPENER_ALLOWLIST` (`Namaste`, `Welcome`, `Hamari`, `Aap`, `Ji`, `Haan`, etc.); added 14-answer Hinglish/Hindi/English faithfulness regression suite.

---

## A7. Uncommitted / Untracked & Stashed Items (Dec 2026 Workspace)

- **DBMS Schema & Architecture Documentation (`docs/`):** `docs/DBMS_SCHEMA.sql`, `docs/DBMS_SCHEMA_AND_BLOCK_DIAGRAM.md`, `docs/DBMS_SCHEMA_AND_BLOCK_DIAGRAM.pdf` (untracked full normalized schema across SQLite & `voice-core` Postgres + Mermaid/PDF block diagrams).
- **Website Fetcher Draft (`backend/`):** `backend/site_fetch.py` & `backend/test_site_fetch.py` (untracked SSRF-safe public URL resolution & bounded page fetch module).
- **Git Stash:** `stash@{0}` on `feature-tone-adapter` (`wip-before-clone-bench`).

---
---

# PART B — November 2026 (Previous Month) Complete Ledger

All **147 unique commits** across the **17 active dates** (`2026-11-01` – `2026-11-30`), organized chronologically into 7 architectural waves with files and mechanisms.

---

## B1. Nov 1–2 — Core Security & Reliability Hardening (`ISSUE-01`..`ISSUE-15`, PR #4 & Part 8/9/10)

### 2026-11-01 (`18` unique commits)
1. **`89bfc88` — `ISSUE-11` KB Embedder Fallback:** `backend/kb.py`, `conftest.py`, `backend/test_issue11_embedder.py` (`A`). Added `ThreadPoolExecutor` timeout (`KB_EMBED_TIMEOUT_SECONDS`), failure cooldown, and `VF_OFFLINE` skip in `_get_embedder()` so `kb.search()` falls back cleanly to BM25 without stalling.
2. **`a471e60` — `ISSUE-12` Speech Percentage Assert:** `backend/test_assistant.py`. Verified spoken text normalization vs preserved `%` in stored/displayed messages.
3. **`c7db839` — `ISSUE-05` DB Migrations & PRAGMAs:** `backend/db.py`, `.gitignore`, `backend/test_issue05_db.py` (`A`). Enabled SQLite WAL/FK/timeout PRAGMAs, created `schema_version` table & migration runner, added `check_foreign_keys_safe()`, and added composite performance indexes.
4. **`76d04ff` — `ISSUE-01` Cloning API Wiring:** `backend/cloning.py`, `backend/test_cloning.py`, `backend/test_issue01_voice_profile.py` (`A`). Implemented `cloning.missing()`, `cloning.is_available()`, and multi-clip `enroll(clips)` wiring.
5. **`0230ffc` — `ISSUE-02` Clone Path Traversal Guard:** `backend/cloning.py`, `backend/main.py`, `backend/test_issue02_path_traversal.py` (`A`). Hardened `_path(clone_id)` using strict containment verification so path-traversal clone IDs raise/400 safely.
6. **`241218a` — `ISSUE-03`/`07` Contact Disambiguation:** `backend/db.py`, `backend/tools.py`, `conftest.py`, `backend/test_issue03_contacts.py` (`A`), `backend/test_issue11_embedder.py`. Added `find_candidate_contacts()` indexed SQL prefiltering and `_score_contact()` token scoring so partial/ambiguous names trigger disambiguation rather than wrong matches.
7. **`a51437e` — `ISSUE-04` Webhook Deduplication:** `backend/whatsapp.py`, `backend/whatsapp_web.py`, `wa-bridge/index.js`, `backend/test_issue04_webhook_dedup.py` (`A`). Extracted `wa_id` across Meta & Web bridge payloads to deduplicate webhooks and prevent double replies.
8. **`7da5568` & `862490a` — `ISSUE-06` & Part 8 Phone Normalization & Merge Migration:** `backend/db.py`, `backend/migrate_phone_normalization.py` (`A`), `backend/tools.py`, `test_hardening.py`, `backend/test_issue06_phone_normalization.py` (`A`), `backend/test_issue03_contacts.py`, `backend/test_issue02_path_traversal.py`. Created canonical `migrate_phone_normalization.py` (`plan_and_migrate`, `dry_run`), normalized phone writes/lookups in `db.py`, merged protective flags/notes across duplicate rows, added unique phone indexes, and expired stale pending send confirmations.
9. **`3323a57`, `50fb9b2`, `eeec861`, `30f6f3c` — `ISSUE-08` & Part 9 Hybrid WebCall Gate:** `backend/webcall_gate.py` (`A`), `backend/auth.py`, `backend/main.py`, `backend/check_relationships.py` (`A`), `src/pages/WebCall.jsx`, `ARCHITECTURE.md`, `README.md`, `backend/.env.example`, `backend/test_issue08_webcall_gate.py` (`A`), `backend/test_cloning.py`, `backend/test_issue01_voice_profile.py`. Built `WebCallGate` with single-use TTL tickets (`/api/web-call/ticket` via subprotocol/first JSON frame — removed from query string), Origin checks, separate ticket vs WS rate limits, slot concurrency caps & crash release, global/per-IP daily budgets, duration timeout close codes, trusted proxy IP extraction, and demo-mode guardrails. *(Also `0d0f67a` expanded `.gitignore` for `wwebjs_auth`, clones, recordings, uploads, patches.)*
10. **`79e21e4`, `6dfeb29`, `94ef595` — `ISSUE-09` & Part 10 Assistant PIN Hardening:** `backend/assistant_auth.py` (`A`), `backend/auth.py`, `backend/main.py`, `src/pages/WebCall.jsx`, `test_hardening.py`, `backend/test_assistant.py`, `backend/test_issue09_assistant_pin.py` (`A`), `backend/test_issue06_phone_normalization.py`. Implemented `AssistantAuthManager` with constant-time `verify_pin_constant_time()`, IP + identity dual-key lockouts & exponential backoff, unauthenticated status concealment, WS session tokens only (`sessionStore` in frontend), `/api/assistant/auth` & `/status`, and strict default-PIN rejection.
11. **`3d9dd4c` (Nov 1) & `d70b85c` (Nov 2) — Trusted Proxies, Fail-Closed Webhooks & Owner Tool Isolation:** `backend/webcall_gate.py`, `backend/assistant_auth.py`, `backend/db.py`, `backend/main.py`, `backend/whatsapp.py`, `Caddyfile`, `docker-compose.yml`, `backend/.env.example`, `README.md`, `backend/test_issue05_db.py`, `backend/test_issue04_webhook_dedup.py`, `backend/test_issue08_webcall_gate.py`, `backend/test_issue09_assistant_pin.py`. Added CIDR `parse_trusted_proxies` / rightmost XFF traversal, safe `delete_campaign`/`delete_conversation`, fail-closed Meta/WA webhooks in production, and blocked WhatsApp inbound senders from reaching owner tools.

### 2026-11-02 (`17` commits)
1. **`6e9fea4` — `ISSUE-10` Upload Security:** `backend/upload_security.py` (`A`), `backend/kb.py`, `backend/main.py`, `backend/whatsapp.py`, `docker-compose.yml`, `backend/test_issue10_uploads.py` (`A`). Implemented `UploadQuotaManager` (per-IP concurrency & daily caps), `read_bounded` streaming size limits, `validate_magic_bytes_audio` / `validate_magic_bytes_document`, PDF page cap, `sanitize_filename`, and Docker loopback port binding.
2. **`da3d5fe` — `ISSUE-15` STOP / Opt-Out Suppression:** `backend/opt_out.py` (`A`), `backend/db.py`, `backend/main.py`, `backend/tools.py`, `backend/upload_security.py`, `backend/whatsapp.py`, `README.md`, `backend/test_issue15_opt_out.py` (`A`), `backend/test_issue10_uploads.py`, `backend/test_assistant.py`. Created `opt_outs` table + `opt_out`/`opt_in`/`is_opted_out`, STOP/START keyword parsing (`is_opt_out_keyword`, `is_resubscribe_keyword`), campaign dialing & owner send suppression, and 507 storage cap enforcement + WebM browser audio upload support.
3. **`64e8ab6` & `653affe` — Strict Allowlist Gate & Owner Exemption:** `backend/db.py`, `backend/main.py`, `backend/opt_out.py`, `backend/whatsapp.py`, `backend/tools.py`, `src/pages/WhatsApp.jsx`, `test_hardening.py`, `README.md`, `backend/test_issue12_whatsapp_allowlist.py` (`A`), `backend/test_issue15_opt_out.py`, `backend/test_assistant.py`, `backend/test_brain.py`, `backend/test_issue04_webhook_dedup.py`, `backend/test_issue10_uploads.py`. Implemented `WhatsAppRateLimiter` (cooldown & daily cap), fail-closed allowlist storage/API (`/api/whatsapp/allowlist`, `/api/whatsapp/status`), owner phone exemption, and exact whole-phrase opt-out matching. *(Plus `6164cb1`, `fbda71c` rewrote README PowerShell / 3-terminal WhatsApp setup docs.)*
4. **`a7d9c8f`, `6939b0a`, `395cddc`, `dad2e3c` — Startup Self-Check, Error Masking & Env Loading:** `backend/brain.py`, `backend/voice.py`, `backend/recording.py`, `backend/main.py`, `backend/webcall.py`, `backend/whatsapp.py`, `wa-bridge/index.js`, `docker-compose.yml`, `backend/requirements.txt`, `.env.example`, `backend/.env.example`, `README.md`, `src/pages/WebCall.jsx`, `src/pages/WhatsApp.jsx`, `backend/test_voice_and_startup_check.py` (`A`). Added `run_startup_self_check()` (`stt_status`, `tts_status`, `ffmpeg_status`, `llm_status`), preloaded local Whisper option, `mask_error()` sanitizing tokens in logs, offline TTS fallback, reliable root/backend `.env` search, and `POST /api/whatsapp/clear-error`.
5. **`0c3ff38`, `9952c60`, `da46a8a` — Diagnostics `doctor.py`, Cloning Installer & STT Lang Guard:** `backend/doctor.py` (`A`), `backend/install_cloning.ps1` (`A`), `backend/main.py`, `backend/brain.py`, `backend/voice.py`, `backend/webcall.py`, `backend/whatsapp.py`, `src/api.js`, `src/pages/Dashboard.jsx`, `src/pages/VoiceStudio.jsx`, `src/pages/WhatsApp.jsx`, `wa-bridge/index.js`, `README.md`, `backend/.env.example`, `backend/test_doctor_and_fixes.py` (`A`), `backend/test_stt_language_and_cloning.py` (`A`), `backend/test_voice_and_startup_check.py`. Built async diagnostics suite (`GET /api/doctor` + `SystemCheckCard` in `Dashboard.jsx`), added Groq outlier-language STT retry with `fallback_language` (`_effective_fallback_lang`), fail-closed `check_whatsapp()` mode, cloning traceability logs, and `install_cloning.ps1`.
6. **`0512891`, `82ea980`, `b201574` — Owner Assistant Reliability, Bill Flow & Latency Reduction:** `backend/brain.py`, `backend/db.py`, `backend/tools.py`, `backend/webcall.py`, `src/pages/WebCall.jsx`, `README.md`, `backend/test_owner_assistant_bill_flow.py` (`A`), `backend/test_owner_assistant_voice_reliability.py` (`A`), `backend/test_voice_and_startup_check.py`. Added `_chat_body`, single-turn LLM/tool bounds (max 4 rounds), `sanitize_output()`, `db.update_bill` + `_update_bill`, `429`/`Retry-After` backoff & `413` message trim retries, `check_audio_loudness()` RMS/VAD gate + `_filter_stt_segments()`, dynamic `owner_schemas_for_turn()`, and tuned WebCall VAD sensitivity cutting turn latency to ~1.8s.

---

## B2. Nov 3–4 — Cloning Stability, 3-Path Voice Turns, Pure JS VAD & Agentic RAG

### 2026-11-03 (`5` commits)
- **`b6e9900` — 3-Path Voice Turns, Clarification Ladder, Loop Breaker & TTS Circuit Breaker:** `backend/brain.py`, `backend/voice.py`, `backend/webcall.py`, `backend/main.py`, `src/pages/WhatsApp.jsx`, `backend/test_owner_assistant_bill_flow.py`, `backend/test_voice_clarification_and_fixes.py` (`A`). Split STT into `transcribe_detailed` (`silence`/`rejected`/`valid`) driving 3 turn paths (ignore silence, clarify ladder -> handoff, valid speech), added identical-tool-call loop breaker, and added `TTSCircuitBreaker`.
- **`daf4f63`, `3a82918`, `f93aa94`, `2a8fd06` — Cloning & STT Refinements:** `backend/cloning.py`, `backend/main.py`, `backend/voice.py`, `backend/brain.py`, `backend/webcall.py`, `src/pages/VoiceStudio.jsx`, `src/pages/WebCall.jsx`, `start.ps1`. Fixed Silero VAD network hang & increased cloning timeout to 120s, added `_normalize_audio_to_wav` (WebM->PCM), prevented deleting profile on re-enroll, added `to_iso_lang()` 2-letter ISO normalization for Whisper, and enabled `--reload` in `start.ps1`.

### 2026-11-04 (`2` commits)
- **`49da471` — Pure JS VAD, Early Barge-In, Streaming Replies & Latency Harness:** `src/vad.mjs` (`A`), `src/vad.test.mjs` (`A`), `src/pages/WebCall.jsx`, `backend/brain.py`, `backend/voice.py`, `backend/webcall.py`, `backend/eval_rag_baseline.py` (`A`), `backend/measure_live_real_latency.py` (`A`), `backend/test_call_features.py` (`A`), `backend/test_stt_language_and_cloning.py`, `backend/test_stt_mutation.py` (`A`), `backend/test_vad_echo_replay.py` (`A`), `backend/test_voice_and_startup_check.py`. Built `VADProcessor` in `src/vad.mjs` with echo replay simulator + barge-in task cancellation in `webcall.py`, streaming `_stream_chat_sentences` / `reply_stream` -> `speak_stream`, Edge TTS phrase cache & fallback voice, and 45-question `eval_rag_baseline.py` + `measure_live_real_latency.py`.
- **`890237d` — Tiered Agentic RAG (`T0–T3`, Rules `R1–R6`):** `backend/rag.py` (`A`), `backend/test_rag.py` (`A`), `backend/eval_rag_baseline.py`, `backend/webcall.py`, `backend/whatsapp.py`. Implemented `answer_query` / `rag_context_block` (T0 LRU cache, T1 hybrid KB grounded citations, T2 general fallback + medical/legal/financial disclaimers, T3 strict business refusal), PII web query scrubber (`sanitize_web_query`), `<untrusted_web_data>` anti-injection sanitization, SSRF IP/loopback checks (`validate_external_url`), and voice caller filler lines (`get_turn_filler`).

---

## B3. Nov 7 — NVIDIA Failover, WhatsApp Vision, Magpie TTS & Model Hub UI (`10` commits)

- **`1ceb991` & `84d32c6` — NVIDIA Failover, Nemotron Eval & WhatsApp Vision:** `backend/vision.py` (`A`), `backend/test_vision.py` (`A`), `backend/test_nvidia_provider.py` (`A`), `scripts/check_nvidia.py` (`A`), `scripts/eval_nemotron.py` (`A`), `backend/brain.py`, `backend/rag.py`, `backend/kb.py`, `backend/eval_rag_baseline.py`, `backend/webcall.py`, `backend/whatsapp.py`, `backend/test_rag.py`, `backend/.env.example`, `.gitignore`, `ARCHITECTURE.md`, `README.md`. Added opt-in WhatsApp receipt/photo vision (`vision.describe_image` with EXIF stripping & 2MB/1920px resize), NVIDIA NIM chat failover with thinking disabled (`enable_thinking=False`), `expand_retrieval_query` Hindi/Hinglish synonym expansion, `classify_query_llm`, and `.held_out_eval_lock`.
- **`78bd155` — NVIDIA Magpie TTS:** `backend/voice.py`, `backend/test_magpie_tts.py` (`A`), `scripts/eval_tts_magpie.py` (`A`). Integrated NVCF Magpie TTS (`_to_magpie_locale`, `_magpie_speak`) with Edge fallback + latency benchmark script.
- **`bd3b7f0`, `ecfc2b9`, `13ef563`, `26a11d6`, `a55e213`, `5b17232`, `a28373a` — Model Hub UI, 4-Terminal Launcher & SSE Fixes:** `src/pages/ModelHub.jsx` (`A`), `src/AppShell.jsx`, `src/main.jsx`, `src/events.js`, `backend/main.py`, `backend/monitor_engine.py` (`A`), `start.ps1`, `backend/run_backend.bat` (`A`), `backend/run_monitor.bat` (`A`), `run_frontend.bat` (`A`), `wa-bridge/run_bridge.bat` (`A`), `backend/whatsapp_web.py`, `backend/test_models_hub.py` (`A`), `test_modelhub_switch.test.js` (`A`). Built Model Hub (`/api/models/hub`, `/api/models/switch`), replaced unconfigured Cartesia default, guarded switch against unconfigured providers, reduced SSE reconnect backoff to 2s + focus reconnect, and updated `start.ps1` + `.bat` scripts with a live telemetry monitor console.

---

## B4. Nov 9–12 — `Part W` Hardening, Identity Guard, Allowlist Fail-Closed & Drishty Tuning (`20` commits)

- **`564a0b9`, `a60fcec`, `32c4abe`, `6605ed2`, `8e7dd50`, `2a82d57` (Nov 9) — `Part W` Hardening & `IdentityGuard`:**
  - Created `backend/identity_guard.py` (`A`), `backend/provider_registry.py` (`A`), `backend/run_rag_eval_nemotron.py` (`A`), `wa-bridge/lock_utils.js` (`A`), `.dockerignore`/`backend/.dockerignore`/`wa-bridge/.dockerignore`, `test_bridge_locks_and_auth.test.js` (`A`), `backend/test_bridge_token_canonical.py` (`A`), `backend/test_identity_guard.py` (`A`), `backend/test_persona_names.py` (`A`), utility `scripts/*` (`add_ready`, `backup_live_db`, `measure_s0_timeline`, `verify_w1_guard`, etc.), plus updates across `conftest.py`, `backend/conftest.py`, `brain.py`, `db.py`, `main.py`, `rag.py`, `voice.py`, `webcall.py`, `whatsapp_web.py`, `ModelHub.jsx`, `docker-compose.yml`, `start.ps1`, `wa-bridge/Dockerfile`, `wa-bridge/index.js`.
  - **How:** Enforced session-isolated temp DB & prod-DB write guard in `conftest.py`; built `identity_guard.py` (0ms identity pre-route, vendor-token leak sanitizer, `apply_gender()` Hindi agreement); added explicit `PROVIDER_REGISTRY` with `eval_gate_required` checked by `switch_model`; added `/health/ready` and `/api/business/profile`; hardened `WA_BRIDGE_TOKEN` constant-time auth & Puppeteer stale lock cleanup.
- **`7fa1193`, `e54b6bd`, `8f65b50`, `3069248`, `c27a359` (Nov 10) — Fail-Closed WhatsApp Allowlist Gate & Retention:** `backend/db.py`, `backend/main.py`, `backend/whatsapp.py`, `backend/worker.py`, `src/pages/WhatsApp.jsx`, `wa-bridge/index.js`, `vite.config.js`, `start.ps1`, `backend/test_whatsapp_allowlist_gate.py` (`A`), `backend/test_assistant.py`, `backend/test_issue12_whatsapp_allowlist.py`, `backend/test_issue15_opt_out.py`. Created `auto_reply_decisions` audit table and unified `AutoReplyDecision`, added `purge_old_non_allowed_messages()` retention policy + startup/daily worker sweep (`/api/whatsapp/retention`, `/api/whatsapp/decisions`), fixed Vite `EBUSY` crash ignoring `wa-bridge` cookies, and overhauled WhatsApp inbox UI visibility/name fallbacks.
- **`3bbea77` (Nov 10), `95eac53` (Nov 10), `1db0a4a` (Nov 11), `8e30e9b`, `5608817`, `f07bede`, `9eb9976` (Nov 11), `9c69951` (Nov 12) — WebCall Speedup, Agent Binding & Drishty Routing:** `backend/doctor.py`, `backend/main.py`, `backend/webcall.py`, `backend/db.py`, `backend/whatsapp.py`, `backend/brain.py`, `backend/identity_guard.py`, `backend/rag.py`, `src/pages/WebCall.jsx`, `src/pages/WhatsApp.jsx`, `docker-compose.yml`, `wa-bridge/index.js`, `test_hardening.py`. Enforced 32-byte `WA_BRIDGE_TOKEN`, prevented WebCall mic feedback loops, eliminated duplicate blocking RAG pre-fetch cutting voice latency to ~3s, added migration v5 (`messages.sender` includes `'owner'`, `imported` flag), added active WhatsApp agent selector (`PUT /api/whatsapp/agent`), and added `is_conversational_query()` in `rag.py` for natural greetings.

---

## B5. Nov 21 — Dashboard Footer, Bridge Recovery Cap & Isolation Suites (`11` commits)

- **`d4d22a7`, `2fa0f71`, `f7a92d3`:** Added multi-port & Docker stack collision guard in `start.ps1`; auth-gated `GET /api/system/info` (filename-only DB path, commit hash, dirty flag) rendered in `AppShell.jsx` `SystemFooter`.
- **`b72dbfb`, `8eea2d8`, `31f6b51`, `358d48d`:** Pinned `whatsapp-web.js` strictly to `1.34.7`; documented all 7 `node_modules` patches in `wa-bridge/PATCHES.md` + contract tests (`test_wa_contract.js`); capped bridge auto-recovery (`MAX=5`) with exponential backoff, `needs_qr` state, `/reset-recoveries`, and guarded `/logout?wipe=true` (`test_recovery_cap.js`).
- **`40a4154`, `ef75294`, `7639f97`, `f715850`:** Added atomic `db.claim_pending_reply()` guard before replying and TTS->text fallback in `whatsapp.py`; refined `voice.py` emoji prosody (`detect_emoji_emotion`, `speech_text`, `adjust_percentage`, `adjust_pitch`); created `brain.md` architecture doc, `query_root_db.py`, `test_conversation_isolation.py`, `test_persona_safety_and_emoji.py`, and `test_system_info_auth.py`.

---

## B6. Nov 23–28 — `voice-core` Microservice, Postgres/Alembic, `W1b–W3e` Audits & OmniVoice Cloning (`13` commits)

- **`662315b` (Nov 23) — `voice-core` Initial Baseline (205 files):** Added event/rule automation engine (`backend/automation.py`, `test_automation.py`), VoiceStudio proxy (`backend/studio.py`, `test_studio_integration.py`, `ProductionWorkspace.jsx`), per-agent KB attachment flow (`kb.py`, `Agents.jsx`, `test_agent_documents.py`), WhatsApp chat history backfill (`wa-bridge/chat_history.js`, `test_whatsapp_inbox_sync.py`), and the entire `voice-core/` microservice (FastAPI v1 STT/TTS/Voices/Providers routers, SQLAlchemy models, Alembic 0001–0002, Faster-Whisper, Edge/Cartesia/Chatterbox router, ARQ Redis worker, S3 blob storage, compose & docs under `docs/voice-core/*`, `docs/REVIEW.md`, `docs/LICENSES.md`).
- **`052a8a6` & `d424f6d` (Nov 23):** Untracked sample WAVs/OGGs via `.gitignore`; added migration `0003` (`AudioAsset`, stock mapping validation) and fail-closed production startup guards in `voice-core/app/config.py` / `main.py` (`test_prod_lifespan_refuses_*`).
- **`b634648` & `c08b091` (Nov 24) — `W1b` & `W2`:** Added comprehensive `docs/INTEGRATION_AUDIT.md`, compose timeouts/hardening, Alembic `0004_tenant_api_keys.py`, `TenantApiKey` hashed API key auth (`hash_api_key`, `get_current_tenant_id`, `/tenants/keys`), and full tenant isolation across `stt`/`tts`/`voices`/`audio`.
- **`d4ba692`, `d4a345c`, `51ead08` (Nov 25) — `W2b`, `W3`, `W3b`:** Added `0005_tenants_table.py`, production bootstrap `cli.py` (`create-tenant`), worker Redis heartbeats + `healthcheck.py`, `docs/CORRECTIONS.md`, `VOICE_PROVIDER` / external leak gating (`voice_core_client.py`, `brain.py`, `voice.py`), and dynamic DB TTS provider validation (`get_registered_tts_providers`).
- **`4ca86a3` (Nov 27) — `W3c` Remediation:** Created `backend/outbound_http.py` (`PolicyTransport`, `check_outbound_url_policy`, `get_policy_client`) centrally blocking unapproved external hosts in `brain.py`/`vapi.py`/`voice.py`, added `check_llm_health()` and `get_degraded_llm_reply()`, and added `docs/EQUAL_AI_CALLING_RESEARCH_2026-11-27.md`, `docs/PRODUCT_AUDIT_2026-11-25.md`, `backend/test_w3c_proofs.py`.
- **`44caf63`, `238aea6`, `b311f2d`, `9e63cd8`, `6377cd5`, `8e262ff`, `13f27d8`, `0a468c2` (Nov 28) — `W3d/e`, Inbound Calling Schema & OmniVoice Preview Launch:**
  - Untracked `voice-core/.coverage` and tightened explicit text-only `VOICE_PROVIDER`.
  - Authored `docs/CALLING_AUDIT.md` & `docs/CALLING_DECISION.md` (SIP + private AudioSocket) and Alembic `0006_inbound_calling.py`, `calling.py`, `calling_secrets.py` (tenant-bound key sealing + caller minimization), `calling_retention.py`, and evidence + tests.
  - Launched consented non-commercial **OmniVoice** preview stack (`voice-core/app/providers/omnivoice_preview.py`, `app/api/v1/omnivoice.py`, `Dockerfile.omnivoice`, `docker-compose.omnivoice.yml`, `backend/omnivoice_preview.py`, `src/pages/OmniVoiceClones.jsx`, `docs/OMNIVOICE_CLONING.md`) with audio format conversion & prompt reuse tests.
  - Hardened compose env guards & pinned gitleaks rules in `docs/SECURITY_SCAN.md`.

---

## B7. Nov 29–30 — `W4b–W4g` Security Audits, Cookie/Argon2id/CSRF Auth, Direct OmniVoice & Kaggle GPU (`47` commits)

- **Nov 29 (`22` commits):**
  - `69268e4`, `8397b91`: Fixed uvicorn process-tree orphan leaks (`Kill-ProcessTree`) and socket release checks in `start.ps1`; raised `monitor_engine.py` ping timeout to 15s.
  - `c11bb92`: Added all 646 OmniVoice languages (`omnivoice_languages.json`).
  - `1a54eb8`, `2c1f874`, `007816f`, `5c703bf`, `e2ae794`: Blocked & unmounted OmniVoice preview routes in production `voice-core`, gated Edge TTS behind `ALLOW_EXTERNAL_TTS` (`test_voice_gating.py`), added `voice-core/.env.test` & `.gitleaks.toml` allowlist.
  - `0e5ad1e`, `38bc212`, `fd1b850`, `9cf5530`, `6b114a7`: Bound Vite (`127.0.0.1`) & backend strictly to loopback by default, tightened CORS, added HMAC signed URLs (`sign_media_url`/`verify_media_signature`) for `/api/calls/*` and `/api/voice/cloned-audios/*` (`test_recording_auth.py`), added `DEV ONLY` non-commercial OmniVoice banner, enforced `X-Bridge-Token` + loopback check on `wa-bridge` `/status` & `/qr` (`test_bridge_auth.mjs`), implemented HttpOnly cookie session login & tenant scoping across PII routes (`test_pii_auth_and_session.py`).
  - `b622887`, `8c64bc2`, `fdd42c3` & `W4b–W4e` docs: Added frontend secret scan (`src/test_no_vite_secret.mjs`) wired into `npm run build` prebuild, `.github/workflows/ci.yml`, `scripts/check_loopback_exposure.ps1`, `scripts/frontend_smoke.py`, `docs/PUBLISH_PLAN.md`, and `docs/W4b..W4e_FINDINGS.md`.
- **Nov 30 (`25` commits):**
  - `1005441`: **Full Login Hardening (`F153`)** — Argon2id `owner_credentials` table, `auth_sessions` DB-backed revocation, CSRF token cookie/header enforcement, per-IP/tenant lockouts, `/api/auth/bootstrap` + `/login` + `/logout`, updated `AppShell.jsx` & `api.js`, `test_login_hardening.py`.
  - `bee27d1`, `31fbcad`, `153887a`, `7c2184b`, `0c46300`: **Direct Backend OmniVoice Engine & Consent Security (`F159–F173`)** — Moved OmniVoice execution directly into `backend/omnivoice_preview.py` (`omnivoice_languages.json`), enforced `validate_production_omnivoice_guard()`, switched all OmniVoice routes to `auth.require_strict_principal()`, built server-issued consent challenges (`/challenge`), single-take challenge binding + challenge rate limits + separate reference rejection + revoke/purge (`/revoke`), and isolated dev deps into `requirements-omnivoice.txt`.
  - `7562788`, `9671ba0`, `9339c2d`, `28311f5`, `5c90535`: **Kaggle GPU & Hindi Consent STT** — Connected Kaggle GPU OmniVoice server (`scripts/kaggle_omnivoice_server.py`, `_kaggle_request`), fixed 24kHz enrollment resampling, added dedicated `_transcribe_consent_local()` with Devanagari STT hints & Hindi nuqta/Romanized-digit matching (`_consent_matches`), kept retry challenges valid, and fixed UI 401 modal reopen bug (`AppShell.jsx`).
  - `3057310`, `cff86ce`, `d809bfb`: Recorded Edge TTS ledger entry & switched fixtures to git-ignored `tests/data/own_voice/`, added offline OmniVoice accent eval harness (`scripts/eval_omnivoice_accents.py`, `docs/OMNIVOICE_EVAL.md`) + Kaggle `results.json`/`listening_sheet.csv` merge.
  - `ae41cb6`, `32932fb`, `5857e4a`, `5603d0c`, `d18fd4e`, `11cc5af`, `457ec7d`, `ccbd084`, `965a009`, `6c4633d`: Resolved container test regressions (`F160`, `F168–F170`, `F175`), moved TTS mocks out of prod code into tests, added pip retries in `backend/Dockerfile`, and finalized `docs/W4f_FINDINGS.md` & `docs/W4g_FINDINGS.md`.

---

# PART C — Quick Index by Core File (`Nov` + `Dec` Impact Map)

| File / Area | Key November Changes | Key December Changes |
| :--- | :--- | :--- |
| `backend/db.py` | WAL/FK PRAGMAs, `schema_version`, normalized phones, `opt_outs`, `auto_reply_decisions`, retention purge, KB attachment storage, migration v5, cookie tenant checks, `owner_credentials`/`auth_sessions` | `secrets` + `provider_stats` tables (`Phase2B-K1`), `contact_styles` + message `origin` (`T1`), tone cache invalidation (`T3`), migration `v7` `tenant_id` (`Fix`/`T2b`), percentiles & stats (`Stage2`) |
| `backend/main.py` | WebCall ticket route, Assistant PIN auth/lockout, Upload caps, WhatsApp allowlist/retention/decisions/sync routes, `/api/doctor`, ModelHub APIs, `/health/ready`, `/api/system/info`, cookie auth/bootstrap/logout, strict OmniVoice mount | Encrypted key CRUD/test/benchmark routes (`Phase2B`), `/api/models/routing`, OmniVoice live benchmark/toggle (`Stage5`), tone CRUD/approve/preview/refresh & sync-chat wiring (`T3`/`T5`/`T2b`), `evalStatus` + `errors`/`date` (`E1`/`E1b`) |
| `backend/brain.py` | ISO language codes, STT VAD/loudness & 3-path `transcribe_detailed`, 429/413 retries, `reply_stream`, NVIDIA failover, `identity_guard` integration, `outbound_http` health/degraded fallback | Call-time `_secret()`, `_record_stt`/`_timed_stt`, `provider_router` STT ordering, `sarvam-stt` (`saaras:v4`) + 30s audio duration guard, tone style injection (`T3`), `EVAL_PROVIDER_OVERRIDE` strict mode (`E1b`) |
| `backend/voice.py` | TTS phrase cache, `TTSCircuitBreaker`, fallback voices, `detect_emoji_emotion` & prosody, Magpie TTS (`NVCF`), `ALLOW_EXTERNAL_TTS` gating | `sarvam` Bulbul v3 TTS, explicit unknown `VOICE_PROVIDER` error, cloning last-error surfacing, `_secret()` lookup, `_record_tts`, `provider_router` fallback, live `omni:` WA speech (`Stage5`), `play` sample helper |
| `backend/rag.py` | New file (`890237d`): `T0–T3` orchestrator, Rules `R1–R6`, PII sanitizer, SSRF guard, Hindi/Hinglish expansion, small-LLM classifier, conversational routing | `EVAL_PROVIDER_OVERRIDE` + `LAST_CLASSIFIER_ERROR`/`LAST_PROVIDER_ERROR` + `_call_eval_provider` (`E1b`), persistent HTTP keep-alive pool, thread-local error state, `_CACHE_LOCK`, `enable_thinking=False`, returning `chunks` (`ab4c12d`) |
| `backend/tone_adapter.py` | *(did not exist)* | Created (`T2`) & wired (`T3`) & hardened (`T2b`): fingerprint filter (`bisect`/bitmask/quick_ratio), PII redaction, JSON-array anti-injection transcript, normalized leetspeak profanity filter, budget lock & cooldowns |
| `backend/run_rag_eval.py` & `run_rag_eval_nemotron.py` | Created `run_rag_eval_nemotron.py` for 45-question Nemotron eval | Replaced logic into `run_rag_eval.py --model <id>` (leaving 3-line wrapper), strict override, error invalidation (`>2` -> `'error'` / exit `2`), `find_ungrounded_facts()` faithfulness + opener allowlist (`E1c`), KB `9901` cleanup, `ThreadPoolExecutor` concurrency |
| `backend/provider_registry.py` | Created explicit `PROVIDER_REGISTRY` with `eval_gate_required` & `check_rag_eval_gate` | Registered `sarvam` TTS, `sarvam-stt`, `lookup_key()`, live stat/router metadata, gated `deepseek-ai/deepseek-v4.1-flash` (`eval_gate_required: True`) |
| `backend/omnivoice_preview.py` & `cloning.py` | Cloning path traversal, Silero VAD hang fix, WAV/WebM normalize, `voice-core` proxy -> direct backend OmniVoice engine, 646 langs, consent challenge, Hindi ASR nuqta/digits, Kaggle GPU routing | MP3 conversion & `synthesize_voice()` live playback (`Stage5`), `pydub` ffmpeg config (`Stage9`), offline `clone_bench.py` (`C1`/`C1b`) |
| `backend/auth.py` & `secrets_store.py` | Fail-closed auth, media signed URLs (`sign_media_url`), `issue_session_token`, Argon2id & CSRF | Created `secrets_store.py` (`Phase2B-K1`) Fernet-encrypted SQLite credential store |
| `src/pages/*.jsx` & `src/` | `WebCall.jsx` + `src/vad.mjs`, `ModelHub.jsx`, `OmniVoiceClones.jsx`, `VoiceStudio.jsx`, `WhatsApp.jsx` inbox overhaul, `AppShell.jsx` login/bootstrap/SystemFooter, `api.js` CSRF, `test_no_vite_secret.mjs` | `ModelHub.jsx` (encrypted key setup, routing mode control, sample player, `RAG eval: passed/failed/error` with date & errors), `WhatsApp.jsx` (per-contact tone panel & error alerts), `OmniVoiceClones.jsx` (live benchmark/call toggle) |
| `wa-bridge/*` | `wa_id` dedup, pinned `1.34.7`, `PATCHES.md`, `lock_utils.js` (stale locks + backoff cap MAX=5 + loopback `/status`/`/qr` auth), `chat_history.js` backfill | Stopped tracking `bridge.prev.log`, added `POST /sync-chat` (`T5`) |
| `voice-core/*` | Added complete microservice (Alembic `0001–0006`, tenant API keys, calling schema/retention/secrets, OmniVoice preview + prod unmount, container/policy tests) | Consumed cleanly via `studio.py`/`voice_core_client.py` with Sarvam/OmniVoice live paths prioritized |

