# OmniVoice Study & VoiceGuru Voice Integration Audit

> **Phase 0 Deliverable (`feature/indic-tts-scratch`)** — Read-only architectural study of how VoiceGuru uses OmniVoice and other speech providers today, paired with a technical summary of *OmniVoice* ([arXiv:2604.00688](https://arxiv.org/abs/2604.00688), `k2-fsa/OmniVoice`). No OmniVoice code or weights are copied into IndicVoice; only architectural lessons are extracted.

---

## Part A: How VoiceGuru Uses OmniVoice Today

VoiceGuru currently hosts **two** OmniVoice integration paths (both strictly gated to non-production/dev mode due to CC-BY-NC weight licensing) alongside OpenVoice v2, Sarvam AI, Edge TTS, NVIDIA Magpie, Cartesia, and VoiceStudio.

### 1. Component & File Inventory

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| Main backend OmniVoice workspace | `backend/app/speech/omnivoice_preview.py` | Consent challenges, Whisper consent verification, local CPU or Kaggle GPU enroll/preview/revoke/delete |
| OmniVoice language map | `backend/app/speech/omnivoice_languages.json` | 648 ISO language code → display name pairs |
| Voice router & channel adapter | `backend/app/speech/voice.py` | Public `synthesize()`, `library()`, `select()`, `profile()`, `_omni_speak()`, `_clone_speak()`, `TTSCircuitBreaker` |
| OpenVoice v2 local cloner | `backend/app/speech/cloning.py` | Local `ToneColorConverter` (`openvoice/checkpoints_v2/`), `clone:<id>` embeddings, WAV→MP3 export |
| Provider metadata catalog | `backend/app/ai/provider_registry.py` | `PROVIDER_REGISTRY` entries for LLMs, TTS (`sarvam`, `edge`, `magpie`, `cartesia`, `voicestudio`), STT |
| Latency/WER/manual router | `backend/app/speech/provider_router.py` | Dynamic provider ordering (`manual`, `fastest`, `accurate`, `balanced`) for stock TTS & STT |
| Voice-Core HTTP client | `backend/app/speech/voice_core_client.py` | HTTP client targeting standalone `voice-core` service (`:8200`) with Bearer API key + `X-Tenant-ID` |
| VoiceStudio bridge | `backend/app/speech/studio.py` | HTTP proxy for standalone VoiceStudio desktop/web speech engine (`:3900`, `voicestudio.speech.v1`) |
| Standalone voice microservice | `voice-core/app/...` | Postgres/Alembic + Redis + MinIO compose stack (`voice-core/app/api/v1/omnivoice.py`, `tts.py`, `voices.py`, `providers/tts_router.py`, `storage/models.py`, `storage/blob.py`) |

---

### 2. Exact Request / Response Contracts

#### 2.1 Main Backend (`backend/app/speech/omnivoice_preview.py`, mounted at `/api/voice/omnivoice`)

Mounted in `backend/main.py` **only when `not auth.IS_PROD`** (requires strict authentication via `auth.require_strict_principal`, which enforces Bearer/session + `X-Tenant-ID`). Disabled in production (`unavailable_reason()` returns an error unless `ENV` is non-production and `ENABLE_OMNIVOICE_PREVIEW` is truthy).

1. **`POST /api/voice/omnivoice/challenge`**
   - **Request JSON (`ChallengeRequest`):** `{"language": "hi" | "en"}` (default `"en"`). Rate-limited to `10` requests per `60s` per `client_ip:tenant`.
   - **Response JSON:** `{"challenge_id": "<uuid>", "tenant": "<tenant>", "language": "hi|en", "phrase": "<consent_phrase> कोड/code <3 digit words>", "expires_at": <unix_epoch>}` (`600s` TTL).

2. **`GET /api/voice/omnivoice`**
   - **Response JSON:**
     ```json
     {
       "unavailable": null,
       "mode": "kaggle_gpu | local_cpu",
       "tenant": "default",
       "live_calls": true,
       "selected_voice": "ritu",
       "phrases": {"hi": "...", "en": "..."},
       "challenges": {"hi": "<uuid>", "en": "<uuid>"},
       "voices": [
         {
           "id": "<uuid>",
           "name": "Owner",
           "status": "ready | revoked",
           "language": "hi",
           "consented_at": "2026-...",
           "audio_hash": "<sha256>",
           "latency_ms": 204037
         }
       ],
       "preview_languages": {"hinglish": "Hinglish (...)", ...648 entries...}
     }
     ```

3. **`POST /api/voice/omnivoice` (Enroll, `201 Created`)**
   - **Request (`multipart/form-data`):**
     - `name`: string (trimmed, non-empty)
     - `language`: `"hi" | "en"` (consent phrase language)
     - `recording`: audio file (`<= 4 MB`, converted by `ffmpeg` to 16 kHz mono 16-bit PCM WAV; must be `3.0s–12.1s`)
     - `challenge_id`: optional nonce ID from `/challenge`
     - Explicitly rejects `ref_audio` / `reference_audio` fields with HTTP `422` so the spoken consent clip *is* the reference voice sample.
   - **Processing:** Transcribes 16 kHz WAV with local `faster-whisper` (`beam_size=5, temperature=0.0, vad_filter=False`), verifies phrase overlap (`>= 50%` or `>= 2` words with matching 3 trailing digits), re-encodes input to 24 kHz mono WAV, extracts `VoiceClonePrompt` locally or forwards `multipart/form-data` `(voice_id, ref_text, audio)` to Kaggle `POST /enroll` (header `X-OmniVoice-Token`).
   - **Response JSON (`201`):** `{"id": "<uuid>", "name": "...", "status": "ready", "audio_hash": "<sha256>", "consented_at": "..."}`.

4. **`POST /api/voice/omnivoice/{voice_id}/preview`**
   - **Request JSON (`Preview`):** `{"text": "<1..240 chars>", "language": "<key in PREVIEW_LANGUAGES>"}` (default `"hi"`).
   - **Synthesis params:** `language=None` when `"hinglish"` (triggers OmniVoice auto language/code-switching), `normalize_text=False`. Runs under module `_lock` (`_preview_sync`) or remote `POST /preview` on Kaggle.
   - **Response:** Raw `audio/wav` bytes (`PCM_16` at `engine.sampling_rate`), `Cache-Control: no-store`.

5. **`POST /api/voice/omnivoice/{voice_id}/revoke` and `DELETE /api/voice/omnivoice/{voice_id}`**
   - Marks `revoked_at` (or purges `.wav`, `.pt`, `.json`, preview `.wav`s), clears `_PROMPT_CACHE`, deletes from remote Kaggle worker if applicable, and calls `voice.on_voice_removed("omni:<tenant>:<uuid>")` to reset active DB/agent voice assignments.

6. **Live Channel Contract (`backend/app/speech/voice.py` → `synthesize()` → `_omni_speak()`)**
   - Callers (WebCall, WhatsApp voice replies, Voice Preview) call:
     `await voice.synthesize(text, language=..., as_voice="omni:<tenant>:<uuid>", prosody=..., channel="call"|"whatsapp") -> bytes` (MP3).
   - `_omni_speak()` invokes `omnivoice_preview.synthesize_voice(tenant, raw_uuid, text, locale)` inside `asyncio.wait_for(..., timeout=OMNIVOICE_TIMEOUT_SECONDS [default 20s])` and transcodes WAV → MP3 (`128k` via `cloning._wav_to_mp3(..., strict=True)`).

#### 2.2 Standalone `voice-core` Microservice (`voice-core/app/`)

1. **`voice-core` OmniVoice Routes (`/v1/omnivoice`, gated to `APP_ENV in {"development", "test"}` and `ENABLE_OMNIVOICE_PREVIEW=true`):**
   - `GET /v1/omnivoice`: returns `{unavailable, phrases, preview_languages, voices}`.
   - `POST /v1/omnivoice` (`201`): `Form(name, language)` + `File(recording <= 4 MB)` → decodes 16 kHz mono WAV (`3–12s`), runs `stt_provider.transcribe_sync(wav, language)` (requires `not result.is_mock`), compares `_words(result.text) == _words(PHRASES[language])`, calls `OmniVoice.create_voice_clone_prompt(ref_audio, ref_text)`. Returns `{id, name, status: "ready"}`.
   - `POST /v1/omnivoice/{voice_id}/preview`: verifies `Voice.status == "ready"` and active `VoiceConsent.revoked_at IS NULL`, runs `engine.generate(text, language, voice_clone_prompt)`, returns `audio/wav` (`Cache-Control: no-store`).
   - `DELETE /v1/omnivoice/{voice_id}`: calls shared `purge_voice(..., provider="omnivoice")`.

2. **Standard `voice-core` TTS & Cloned-Voice Routes (`/v1/tts`, `/v1/voices`, consumed by `backend/app/speech/voice_core_client.py`):**
   - `POST /v1/tts` (`TTSRequestPayload`: `{voice_id, text, language="hi", format="ogg_opus", sample_rate=24000}`) → `TTSResponsePayload` (`{audio_url, duration_seconds, format, provider, latency_ms}`).
   - **Strict OmniVoice block in `/v1/tts` (`tts.py:56-57`):** rejects `voice_record.provider == "omnivoice"` with HTTP `403` (`"This voice is available only through the non-commercial preview."`).
   - **Standard Cloned Voices (`POST /v1/voices`):** gated behind `ENABLE_VOICE_CLONING_PROD=true` in non-test envs; requires `owner_id`, `sample_audio`, `consent_audio`, and `consent_json={"text": ...}`. Enforces consent & `revoked_at IS NULL` before running `TTSRouter`.

#### 2.3 Other Voice Cloning & Studio Contracts in Main Backend

- **OpenVoice v2 (`backend/app/speech/cloning.py` + `voice._clone_speak`):** Extracts speaker embedding `.pt` via `ToneColorConverter.extract_se` into `backend/clones/{clone_id}.pt`. Synthesis first generates base audio with Microsoft Edge Neural TTS in target `locale` (`EDGE_BY_LANGUAGE` / `EDGE_MALE_BY_LANGUAGE`), then converts timbre (`convert(..., tau=0.20)`) under `CLONE_TIMEOUT_SECONDS` (default `30s`) and returns MP3 (`128k`).
- **VoiceStudio (`backend/app/speech/studio.py`):** Connects to a separate speech server (`/.well-known/voicestudio-speech` expecting `protocol == "voicestudio.speech.v1"`), calling `GET /v1/audio/voices`, `POST /v1/audio/speech` (`response_format="mp3"`), and `POST /v1/audio/transcriptions`.
- **VoiceGuru Agent Selection:** Selected voice saved as `voice_id` (`"clone:<id>"`, `"omni:<tenant>:<uuid>"`, or stock speaker name) in SQLite `settings` or per-agent `agents.voice_id`.

---

### 3. Where Language Codes Come From

1. **OmniVoice list:** Static JSON dictionary [`backend/app/speech/omnivoice_languages.json`](../../backend/app/speech/omnivoice_languages.json) (**648** language keys, ISO 639-1 two-letter like `hi`, `mr`, `ta`, `te`, `en` + ISO 639-3 three-letter like `bho`, `brx`, `mag`, `mai`) duplicated at `voice-core/app/providers/omnivoice_languages.json`.
   - `backend/app/speech/omnivoice_preview.py` prepends `"hinglish": "Hinglish (Code-switched Hindi/English)"`.
   - `_normalize_omni_language()` maps both codes and lowercase display names (`"Hindi" -> "hi"`, `"Hinglish" -> "hinglish"`, `"hi-IN" -> "hi"`), defaulting unknown codes to `"hi"`.
2. **Core VoiceGuru TTS (`backend/app/speech/voice.py`):**
   - `LANGUAGE_CODES`: maps `{"hi", "en", "mr", "ta", "te", "Hindi", "Hinglish", "English", "Marathi", "Tamil", "Telugu"}` to canonical 2-letter locale (`DEFAULT_LANGUAGE = os.getenv("VOICE_LANGUAGE", "hi")`).
   - `SARVAM_LOCALES`: `{"hi": "hi-IN", "en": "en-IN", "mr": "mr-IN", "ta": "ta-IN", "te": "te-IN"}`.
   - `EDGE_BY_LANGUAGE` / `EDGE_MALE_BY_LANGUAGE`: 9 Indian locales (`hi`, `en`, `mr`, `ta`, `te`, `bn`, `gu`, `kn`, `ml`).
3. **Router normalization (`backend/app/speech/provider_router.py`):** `_norm_lang()` resolves via `brain.to_iso_lang()` → `voice.LANGUAGE_CODES` → 2-letter prefix.

---

### 4. How Voices and Consent Are Stored

| Runtime | Metadata & Consent Store | Binary Audio & Embeddings | Revocation / Purge Behavior |
| :--- | :--- | :--- | :--- |
| **Main Backend OmniVoice** (`backend/app/speech/omnivoice_preview.py`) | JSON sidecar `<uuid>.json` (`id`, `name`, `language`, `backend`, `consent_phrase`, `audio_hash` sha256, `consented_at`, `revoked_at`, `created_at`) + in-memory `_CHALLENGES` (`600s` TTL) + SQLite `settings` (`voice_id = "omni:<tenant>:<uuid>"`, `omni_live_calls`, `omni_latency_ms:<uuid>`) | Local filesystem `OMNIVOICE_STORAGE_DIR/<tenant>/` (default `backend/recordings/omnivoice-private/<tenant>/`): `<uuid>.wav` (24 kHz PCM) & `<uuid>.pt` (`VoiceClonePrompt` or `"kaggle_gpu_remote"`) | Sets `revoked_at`, deletes `.wav`, `.pt`, preview `.wav`s, pops `_PROMPT_CACHE`, deletes Kaggle copy, clears `settings`/`agents` via `voice.on_voice_removed()` |
| **Main Backend OpenVoice** (`backend/app/speech/cloning.py`) | SQLite `settings` (`voice_id = "clone:<16-hex-sha256>"`, `voice_name`, `voice_source`, `voice_gender`) + `cloned_audios` table | `backend/clones/<id>.pt` (speaker embedding tensor) + `backend/recordings/cloned/*.mp3` | `cloning.delete_clone` unlinks `.pt` and pops `_target_cache` |
| **`voice-core` Service** (`voice-core/app/storage/`) | PostgreSQL (via SQLAlchemy async + Alembic; SQLite `_test.db` in test mode): `voices`, `voice_consents` (`phrase_text`, `phrase_audio_path`, `audio_hash`, `wer_score`, `accepted_at`, `revoked_at`), `deletion_records`, `audio_assets`, `provider_calls`, `tenants`, `tenant_api_keys` | **Important finding:** `docker-compose.yml` & `config.py` provision MinIO (`S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`), **however `app/storage/blob.py` currently writes/reads/deletes exclusively on local filesystem `settings.LOCAL_STORAGE_DIR` (`./storage_data/`)** — no `boto3`/MinIO client is wired in `blob.py` | `purge_voice()` marks `Voice.status` (`revoked` → `purged`/`purge_pending`), sets `VoiceConsent.revoked_at`, unlinks indexed `AudioAsset` files, writes `DeletionRecord` |

---

### 5. Provider Selection and Fallback Architecture

1. **Registry & Configuration (`backend/app/ai/provider_registry.py`):**
   - `PROVIDER_REGISTRY` declares metadata, `key_env`, `requires_nvidia`, `languages`, and `eval_gate_required` for LLMs, TTS (`voicestudio`, `sarvam`, `edge`, `magpie`, `cartesia`), and STT (`voicestudio-asr`, `groq`, `local`, `sarvam-stt`).
   - Note: `omnivoice` and OpenVoice (`clone:`) are **not** entries in `PROVIDER_REGISTRY`; they are dispatched by `voice_id` prefix (`omni:` / `clone:`).
2. **TTS Routing (`backend/app/speech/voice.py` + `backend/app/speech/provider_router.py`):**
   - `TTSCircuitBreaker` trips `OPEN` after `5` failures in `30s` and stays `OPEN` for `60s` (`text-only` degradation) before a `HALF_OPEN` probe.
   - `voice.synthesize()` bypasses `provider_router` for: explicit single-provider auditions (`provider=...`), `voicestudio`, `omni:...` (`_omni_speak`), and `clone:...` (`_clone_speak`).
   - For standard stock voices, `provider_router.order("tts", locale)` selects active configured providers allowed for `locale` and `ALLOW_EXTERNAL_TTS`, ordered by `routing_mode`:
     - `manual`: active `VOICE_PROVIDER` first, then other eligible providers.
     - `fastest`: ascending 7-day `median_ms` from SQLite `provider_stats` (requires `n >= 5` samples).
     - `accurate`: ascending WER from `settings["benchmark:latest"]`.
     - `balanced`: `0.5 * norm(median_ms) + 0.5 * norm(WER)` (requires both `n >= 5` and WER).
   - Fallbacks run inside a `TTS_TOTAL_BUDGET_SECONDS` (default `10s`) wall-clock budget; timeouts abort further fallbacks.
3. **OmniVoice Fallback (`backend/app/speech/voice.py:_omni_speak`):**
   - If `channel == "call"` and `settings["omni_live_calls"] != "1"` → immediately falls back to `_default_voice_for(active_provider, locale, vid)`.
   - On malformed ID, `OmniVoiceError` (`revoked`, `missing`, `unavailable`, `failed`), or `asyncio.TimeoutError` (`OMNIVOICE_TIMEOUT_SECONDS`, default `20s`) → records failure in `omnivoice_preview.last_result` and synthesizes with active base provider default voice (`_fallback_base`). If `kind == "revoked"`, cleans up DB/agent references.
4. **OpenVoice Fallback (`backend/app/speech/voice.py:_clone_speak`):**
   - Synthesizes base Edge audio (`_edge_speak`), then attempts `cloning.convert(..., timeout=CLONE_TIMEOUT_SECONDS [30s])`. If checkpoints are missing, conversion raises, or timeout expires → returns clean Edge `base` audio so calls never go silent.
5. **`voice-core` Router (`voice-core/app/providers/tts_router.py`):**
   - Cloned voices are strictly locked to their provisioned `allowed_providers` (cross-provider fallback is forbidden for clones). Stock voices fall back through `[sarvam_bulbul, chatterbox_gpu, elevenlabs]` guarded by per-provider `CircuitBreaker`.

---

### 6. Measured Latency Telemetry in Codebase

| Source | Where Logged | Observed / Documented Latency |
| :--- | :--- | :--- |
| **`provider_stats` (SQLite)** | `db.record_provider_call` via `voice._timed_tts("omnivoice", locale, ...)` | 7-day rolling `median_ms` / `p95` used by `provider_router` |
| **OmniVoice 3-sentence benchmark** | `POST /api/voice/omnivoice/{id}/benchmark` → `settings["omni_latency_ms:<uuid>"]` | **Local CPU observed:** `204,037 ms` (`204.04 s` / sentence median) in workspace UI (`abhinav` test voice); `.env.example` also notes `~61s` per sentence on CPU. UI blocks `Use in live calls` above **`3000 ms`**. |
| **Edge TTS & Magpie baselines** | `provider_registry.py` & `voice.warm_up()` | Edge cold `~7.7s` / warm `~2.1s`; indicative Edge `p50=1948.2ms, p95=4972.1ms (20% drops)`; Magpie `p50=2108.5ms, p95=2696.3ms (0% drops)` |
| **OpenVoice v2 CPU** | `cloning.last_result` (`backend/app/speech/cloning.py`) | Live workspace measurement on CPU: conversion **`2360 ms – 5218 ms`** (~4.2s total warm preview including Edge TTS) |
| **`voice-core` Postgres telemetry** | `ProviderCall.latency_ms` (`voice-core/app/api/v1/omnivoice.py` & `tts_router.py`) | Per-call end-to-end enroll / TTS latency in ms |

---

## Part B: OmniVoice Paper Summary (`arXiv:2604.00688` & `k2-fsa/OmniVoice`)

Reference paper: *OmniVoice: Towards Omnilingual Zero-Shot Text-to-Speech with Diffusion Language Models* (arXiv:2604.00688, Xiaomi Corp. / k2-fsa).

### 1. Core Architectural Ideas in OmniVoice

1. **Single-Stage Non-Autoregressive (NAR) Discrete Architecture:** Replaces traditional two-stage TTS pipelines (autoregressive text-to-semantic tokens followed by acoustic flow/vocoder decoding) with a single discrete generative denoiser predicting all acoustic codebooks directly from text + prompt tokens.
2. **Discrete Neural Codec Tokens:** Audio at 24 kHz is tokenized into `K` parallel discrete codebook streams (OmniVoice uses **Higgs Audio v2 Tokenizer**, `K = 8` codebooks) rather than continuous mel-spectrograms/latents. This allows exact cross-entropy training and discrete mask-token generation.
3. **Bidirectional Transformer Backbone with LLM Initialization:** Uses a non-causal (full bidirectional attention) Transformer initialized from **Qwen3-0.6B** (`~0.8B` total params with codec heads, `28` layers, `hidden=1024`, GQA `16Q/8KV`). Initializing from a pretrained LLM transfers multilingual tokenization and semantic priors without training a massive text encoder from scratch.
4. **Masked-Token Diffusion Training & Full-Codebook Random Masking:** Instead of causal next-token prediction or hierarchical coarse-to-fine masking alone, OmniVoice samples a mask ratio from a cosine schedule and applies **full-codebook random masking** across parallel codec streams and time frames, optimizing cross-entropy on masked target positions with **classifier-free guidance (CFG)** dropout over text/prompt conditioning.
5. **In-Context Zero-Shot Voice Conditioning & Duration Control:** The input sequence concatenates language + text + unmasked reference-audio codec tokens (providing timbre & speaking-style context without a separate external speaker-embedding bottleneck) + masked target frames. Inference starts fully masked and performs **iterative confidence-based unmasking** (default 24–32 steps) with CFG and an explicit duration target/speed factor.

### 2. Reuse vs. Build-From-Scratch Matrix for IndicVoice

| OmniVoice Concept | Reuse in IndicVoice? | IndicVoice Design Decision |
| :--- | :--- | :--- |
| Discrete multi-codebook NAR diffusion | **REUSE** | Masked discrete-diffusion directly onto 24 kHz codec tokens |
| Bidirectional Transformer + RoPE / RMSNorm / SwiGLU | **REUSE** | Custom ~100M architecture from scratch (`small.yaml`: `d_model=768`, `12` layers, `12` heads) |
| Masked-token objective + full-codebook random masking + cosine schedule | **REUSE** | Cross-entropy on masked tokens only, higher loss weight on coarse codebooks |
| In-context unmasked reference acoustic prompt (no external speaker encoder) | **REUSE** | Random 3–10 s same-speaker clip prepended unmasked to target tokens |
| Iterative confidence-based unmasking + CFG + duration head | **REUSE** | Default `steps=24`, `cfg_scale=2.0`, `temperature=0.7`, `speed=1.0` + predicted length from text/prompt speaking rate |
| Qwen3-0.6B initialization / OmniVoice weights | **DO NOT REUSE** | Random-initialized weights trained from scratch; OmniVoice weights are **CC-BY-NC-4.0** |
| Higgs Audio v2 Tokenizer | **DO NOT REUSE** | Restricted by Boson Community License (100k annual user cap, LLM restrictions). Replaced with **MIT-licensed SNAC 24 kHz** (or DAC) |
| Unverified web-scraped Emilia-style data | **DO NOT REUSE** | Strictly audited Indic corpora in `indic-tts/DATA_LICENSES.md` (`CC-BY-4.0`, `CC0-1.0` verified) |
