# VoiceFlow integration audit

## Verdict

**VoiceStudio integration status: external service only.** VoiceFlow calls the v0.5.8 speech API and opens its editor. The source comparison found no copied VoiceStudio implementation. High confidence in the boundary, medium in the negative copy finding (§A).  
**Architecture match: 1 Implemented, 8 Partial, 0 Missing** across nine requested items. A separate service exists and the backend calls its TTS endpoint. The complete voice-note and clone journeys do not work as designed (§B).  
**Risk 1 · P0.** Core enrollment reports verified consent and a ready clone without verifying the spoken phrase or enrolling a provider voice (§B3).  
**Risk 2 · P0.** A shared credential and unscoped voice lookups leave synthesis and deletion without enforced tenant ownership (§B1, B3).  
**Risk 3 · P0.** Production lacks the stock-voice mapping table, and successful TTS returns an audio URL the service does not serve (§B4, B6).

**Scope.** Working tree on `wa-stability`, HEAD `16daa199b8af8466878770ea961dd88a2959bb5f`, final checks on 2026-11-23. This is a working-tree audit. The integration, core and tests include uncommitted files. Other changes appeared during inspection, so the final-source scan and final Docker run take precedence over the earlier run. Commands 1, 35, 40, 49–57 document the snapshots. Paths before a colon are repo-relative unless marked upstream or installed. High confidence means direct source, metadata or observed output. Medium denotes bounded negative evidence or an inference across components. **NOT VERIFIED** denotes a claim for which the evidence is insufficient.

## Table A · What came from VoiceStudio

| Finding | Classification | What VoiceFlow actually does and evidence | Confidence |
|---|---|---|---|
| Speech service discovery | Called as an external unmodified service | Resolves configured URL or a local desktop port record, builds an HTTP client with an optional bearer token, checks the discovery document and protocol identity, and lists models. The backend mounts the router and validates provider switching. `backend/studio.py:30–55,93–107`, `backend/main.py:90,394–402`. Upstream `backend/api/routers/speech_platform.py:18,134`. | High |
| TTS, saved voice library and STT | Called as an external unmodified service | HTTP GET models and voices, POST speech and multipart transcriptions. Provider selection actually dispatches synthesis and transcription. Upstream owns inference and voice profiles. `backend/studio.py:93–146`, `backend/voice.py:297–298,587–588,868–869`, `backend/brain.py:657–658`, `backend/provider_registry.py:63–74`. Upstream `backend/api/routers/openai_compat.py:836,1478,1567,1587`. | High |
| Production tools displayed in VoiceFlow | Called as an external unmodified service | The menu contains 18 destinations: home, voice cloning and speech, voice design, saved voices, gallery, video dubbing, transcription, stories, audiobooks, projects, audio tools, batch queue, workflows, calls, integrations, model manager, pronunciation and workspace settings. Code constructs an upstream hash URL for an iframe or new tab, or asks the backend to open the local executable. No individual feature implementation or acceptance test follows from a menu entry. `src/pages/ProductionWorkspace.jsx:7–28,50–52,69,88`, `backend/studio.py:151–162,177–217`, `src/pages/VoiceStudio.jsx:665,689–690`. | High for wiring; individual editor functions NOT VERIFIED |
| Optional Docker service and Windows desktop | Called as an external unmodified service | Optional Compose overlay references the upstream GHCR tag `0.5.8`, publishes port 3900 on loopback, supplies `OMNIVOICE_*` settings to that container and mounts its own data volume. Native launch is separate. Installed EXE product version was 0.5.8.0. Three installed backend files matched the tag after text normalization. No image digest or full installed-binary equivalence was established. `compose.voicestudio.yml:2–19`, `start.ps1:129–133`, `backend/studio.py:151–161,207–217`; commands 27, 53, 56. | High for boundary and sampled files; full deployed provenance NOT VERIFIED |
| Release links, project name, UX messages and documentation | Mentioned only | A link, route name, fixture or status string alone does not invoke a provider. Examples: `README.md:348`, `docs/voicestudio-integration.md:3,35,53`, `docs/LICENSES.md:24–28`, `src/main.jsx:11,40`, `src/pages/ProductionWorkspace.jsx:78`, `backend/test_studio_integration.py:18–21,31–32,76`. Full literal inventory below. | High |
| Native VoiceStudio/OmniVoice packages, MCP client and named ASR internals | Not integrated | No first-party import/package pin, submodule entry, or VoiceFlow MCP call to this service was found. No literal `speech_client`, `k2-fsa`, `WhisperX` or `/mcp/` in the scanned working tree. External service internals remain behind HTTP. Dependency boundaries: `voice-core/requirements.txt:1–24`, `backend/studio.py:51–55,103–146`, `compose.voicestudio.yml:9–19`. Commands 2, 13, 18, 25, 29, 51, 62 cover manifests, lockfiles, environment files and submodules. | High within scanned scope |
| Legacy MyShell OpenVoice | Dependency installed | An independent OpenVoice V2 tone-color converter is installed in the backend environment. Its installer, package metadata, checkpoint configuration and runtime call sites agree. See legacy details below. `backend/install_cloning.ps1:52,133–139`, `backend/cloning.py:36,58–69,174–188`. | High |
| Alleged source port of VoiceStudio | Not integrated | No copied or adapted implementation was identifiable by source comparison. Strongest similarities were Alembic migration boilerplate. `voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py:14` and upstream `backend/migrations/versions/0006_strip_object_object_instruct.py:23`. See similarity results. | Medium |

**Git history.** Case-insensitive commit-message searches over all local refs returned no VoiceStudio or OmniVoice commit. OpenVoice matched `8b9e8fd` and `9ebfa97`. The local page already occurs in commit `3f94f5a`. No gitlink or initialized submodule was found. A commit-message search cannot exclude differently named work or missing refs. Commands 1, 2, 13, 18 and 29; current external entry points are `backend/studio.py:103–146` and `compose.voicestudio.yml:9`. **High** for these Git observations.

### Literal hit inventory

Each source line receives one classification here even when several tokens match. Display strings and fixtures are “Mentioned only.” Executable client selection, runtime configuration and frame wiring are “Called as an external unmodified service.” A bundled line containing both is assigned the executable classification. Command 51 enumerates 378 candidate paths from tracked and nonignored untracked files plus actual environment files and the frontend build. It reads UTF-8 text up to 16 MB. Commands 2–5, 13–16, 25 and 62 provide complementary scans. No actual environment secret values are reproduced. **High** for the listed matches.

| File and lines | Search terms on those lines | Classification |
|---|---|---|
| `.env.example:53,55,56,58,60,64` | `voicestudio` | Mentioned only |
| `README.md:348` | `voicestudio` | Mentioned only |
| `backend/brain.py:872,873` | `voicestudio` | Mentioned only |
| `backend/main.py:401` | `voicestudio` | Mentioned only |
| `backend/provider_registry.py:63,64,69,70` | `voicestudio` | Called as an external unmodified service |
| `backend/provider_registry.py:65,71` | `voicestudio` | Mentioned only |
| `backend/studio.py:1,70,78,80,89,99,107,114,117,121,132,147,194,199,213` | `voicestudio` | Mentioned only |
| `backend/studio.py:17,18,31,34,36,48,52,104,106,143,155,156,157,183` | `voicestudio`, `:3900`, `/.well-known/voicestudio-speech`, `/v1/audio/transcriptions` | Called as an external unmodified service |
| `backend/test_studio_integration.py:1,27,28,31,32,76,97,98,103` | `voicestudio`, `0.5.8`, `/.well-known/voicestudio-speech`, `/v1/audio/transcriptions`, `:3900` | Mentioned only |
| `backend/voice.py:189,869` | `voicestudio` | Mentioned only |
| `brain.md:253` | `voicestudio` | Mentioned only |
| `compose.voicestudio.yml:4,5,6,8,9,12,14,15,16,17,19` | `voicestudio`, `:3900`, `ghcr.io/debpalash`, `0.5.8`, `omnivoice` | Called as an external unmodified service |
| `dist/assets/index-DDQMkB61.js:394` | `voicestudio`, `0.5.8` | Called as an external unmodified service |
| `docs/LICENSES.md:24,26` | `voicestudio` | Mentioned only |
| `docs/REVIEW.md:17` | `voicestudio` | Mentioned only |
| `docs/voice-core/FOLDER_STRUCTURE.md:85,119` | `voicestudio` | Mentioned only |
| `docs/voicestudio-integration.md:1,3,9,10,31,35,43,45,48,51,53` | `voicestudio`, `0.5.8`, `omnivoice`, `:3900` | Mentioned only |
| `src/main.jsx:11,40` | `voicestudio` | Mentioned only |
| `src/pages/ProductionWorkspace.jsx:29,45,46,77,78,79` | `voicestudio`, `0.5.8` | Mentioned only |
| `src/pages/ProductionWorkspace.jsx:88` | `voicestudio` | Called as an external unmodified service |
| `src/pages/VoiceStudio.jsx:43,665,689,690` | `voicestudio` | Called as an external unmodified service |
| `src/pages/VoiceStudio.jsx:606` | `voicestudio` | Mentioned only |
| `start.ps1:129` | `voicestudio` | Mentioned only |
| `start.ps1:130,131,132,133` | `voicestudio` | Called as an external unmodified service |

### Copy detection and legacy OpenVoice

**Medium confidence: no VoiceStudio AGPL implementation appears copied or adapted in the compared VoiceFlow source.** A shallow checkout of tag `v0.5.8`, commit `c1050c16d9b3881e5d4161ee58ccc0582b3f20f9`, supplied the baseline. On this Windows host literal `/tmp/voicestudio` resolved to an unavailable root location. Commands 6, 12 and 17 record the attempts and the resulting external temp checkout at `C:\Users\PC\AppData\Local\Temp\voicestudio`. No upstream source was added to the repo. [Upstream release tree](https://github.com/debpalash/VoiceStudio/tree/c1050c16d9b3881e5d4161ee58ccc0582b3f20f9)

Command 50 compared **143** local source files in `voice-core/`, `backend/`, `wa-bridge/` and all of `src/` with **3,754** upstream source files. It compared normalized full-file hashes, exact parsed Python functions of at least 30 AST nodes, long prose/comment lines, and distinct 12-token windows retaining identifiers, punctuation and literal content. There were **zero identical file pairs** and **zero identical substantive Python function pairs**. The 39 file-pair/prose matches reduce to one distinct horizontal comment separator, for example `backend/rag.py:29` and upstream `tests/test_dub_per_lang_subtitles.py:78` (command 61). Representative highest scores are below. Percentages describe source-token overlap, not the probability of copying. **High** for measured results.

| VoiceFlow file and start of longest match | Upstream file and start | Jaccard | Smaller-file containment | Longest exact token run |
|---|---|---:|---:|---:|
| `voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py:14` | `backend/migrations/versions/0006_strip_object_object_instruct.py:23` | 5.30% | 12.87% | 38 |
| Same local migration at line 14 | `backend/migrations/versions/0015_voice_sync_prep.py:20` | 5.27% | 13.86% | 30 |
| Same local migration at line 14 | `backend/migrations/versions/0013_generation_history_design_recipe.py:21` | 5.26% | 13.86% | 30 |
| `voice-core/alembic/versions/0001_initial_schema.py:13` | `backend/migrations/versions/0001_phase1_settings_table.py:31` | 4.15% | 8.75% | 41 |

The highest-scoring lines are Alembic revision metadata, type annotations and migration structure. VoiceFlow's actual DDL builds voice/consent/telemetry tables. The highest match is an upstream migration for a different schema change. See `voice-core/alembic/versions/0001_initial_schema.py:20–76`, `voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py:12–23`, command 60. The table is representative. The exact ranking is preserved below. **High** for the identified overlaps. **NOT VERIFIED:** authors' clean-room process, heavily renamed or translated fragments, other upstream revisions, ignored machine files or third-party binary provenance. This scan is evidence about observed source, not proof of independent authorship.

**Legacy path, high confidence.** `backend/install_cloning.ps1:52,133–139` obtains MyShell OpenVoice and V2 checkpoints. Installed distribution `backend/venv/Lib/site-packages/myshell_openvoice-0.0.0.dist-info/METADATA:2–8` reports package version `0.0.0`; installed direct-URL metadata identifies Git revision `74a1d147b17a8c3092dd5430504bd83ef6c7eb23` (command 30). This package version differs from the model generation. `backend/openvoice/checkpoints_v2/converter/config.json:2` identifies **V2**. The local converter checkpoint was 131,320,490 bytes. The observed `backend/clones/5272ed067f363a02.pt` was 2,664 bytes. Enrollment extracts a speaker embedding, stores it by clone ID and loads it for tone-color conversion over synthesized base audio. See `backend/cloning.py:36,58–71,174–188,213–222,275–285`, `backend/voice.py:589–595,648–666,853–856,874–877` and `backend/main.py:995,1035`. The artifact's producer, speaker, consent and exact binary contents are **NOT VERIFIED**. No artifact was deserialized by the auditor. This is a real independent legacy path. Core does not acquire a working clone adapter through this installation.

## Table B · Architecture conformance

Each numbered item contributes one vote to the verdict. **Implemented** covers the requested interface in B1. **Partial** means at least one operational component and at least one unmet part. Subitem labels below distinguish working pieces, stubs, missing contracts and deviations.

| Item | Status | Found in code and observed behavior | Confidence |
|---|---|---|---|
| B1. Separate service and authenticated routes | **Implemented** | FastAPI has public GET `/health` and protected POST `/v1/stt`, POST `/v1/tts`, POST and GET `/v1/voices`, DELETE `/v1/voices/{voice_id}`, and GET `/v1/providers`. Auth checks a bearer token or API key with constant-time comparison. API has its own process and port. Live OpenAPI confirmed all paths (command 53). Health is liveness only and always says DB connected. `voice-core/app/main.py:22–31,57–90`, `voice-core/app/core/auth.py:7–29`, `voice-core/app/api/v1/stt.py:23`, `voice-core/app/api/v1/tts.py:33`, `voice-core/app/api/v1/voices.py:23,128,155`, `voice-core/app/api/v1/providers.py:8`, `voice-core/docker-compose.yml:2–14`. The separate spec advertises a different clone path at `docs/voice-core/openapi.yaml:147`. | High |
| B2. Providers, ordered fallback, breaker, call logging | **Partial** | Real Faster Whisper, Sarvam TTS and ElevenLabs TTS code exists. Chatterbox is stubbed. Core has no Sarvam STT or functioning clone-enrollment adapter. Ordered TTS routing and an in-process circuit breaker work. Health reads a different router instance. Telemetry is incomplete. See provider table below. `voice-core/app/providers/tts_router.py:30–57,66–142`, `voice-core/app/core/circuit_breaker.py:16–36`, `voice-core/app/api/v1/providers.py:5–26`. | High |
| B3. Clone, consent, revoke, purge and watermark | **Partial** | **Implemented:** DB lookup checks clone type, consent ID, consent existence and revocation. Unknown stock IDs use active mappings. **Stubbed:** enrollment accepts caller-supplied phrase text and audio of sufficient byte length, normalizes and hashes it, then sets ready, hard-codes WER 0.05, uses sample WAV as the embedding and reports verified. No phrase transcription, liveness challenge, speaker match or provider enrollment. **Partial purge:** marks consent/voice revoked, attempts two local file deletions and writes a deletion record. It can return purged after a failed deletion. No cache purge, remote-provider deletion or independent embedding removal. GET list scopes by tenant; synth and delete queries use voice ID alone. **Missing:** core watermark insertion, detector and Opus survival measurement. `voice-core/app/api/v1/voices.py:23–69,75–125,128–137,155–205`, `voice-core/app/api/v1/tts.py:47–96,124–133`, `voice-core/app/storage/blob.py:28–35`, `voice-core/app/core/audio.py:39–62`. | High for code and missing core stages; codec survival NOT VERIFIED |
| B4. Data layer and deployment | **Partial** | Async SQLAlchemy/Postgres, Alembic, Redis config, MinIO image and the five requested services are present in Compose, plus three test services. API startup runs Alembic. Audio bytes use local file I/O without shared API/worker storage. The MinIO SDK is declared but the blob implementation never uses it. **Production schema gap:** the ORM queries `stock_voice_mappings`. Only test initialization creates/seeds it. Neither migration creates it. Read-only production Postgres query found only `alembic_version`, `deletion_records`, `provider_calls`, `voice_consents`, `voices`. The observed running subset comprised API, production/test Postgres and production/test Redis. Worker and MinIO were defined but absent from the running list. `voice-core/docker-compose.yml:2–42,44–83,85–125`, `voice-core/requirements.txt:5–13`, `voice-core/app/storage/blob.py:8–35`, `voice-core/app/storage/database.py:13–24,32–61`, `voice-core/app/storage/models.py:72–79`, `voice-core/alembic/versions/0001_initial_schema.py:20–76`, `voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py:18–23`; command 53. | High |
| B5. Events, rule engine, queue, retries and dead letters | **Partial** | Backend SQLite persists events with optional unique idempotency key, active trigger/condition/action rules and a DLQ. There are real text and TTS reply actions. Repeated event key returns before actions are replayed. Lookup then insert races. A missing condition field passes equality filtering. Rules run inline, with direct DLQ insertion on exceptions and no backoff. Audio download failures may be swallowed. Vapi schedules event emission as an in-process task. The Redis-backed arq worker registers only a sleep-and-return clone job. The existing backend job queue has independent claim/retry logic. `backend/automation.py:14–45,48–68,72–108,116–137`, `backend/main.py:1866–1888`, `voice-core/app/workers/arq_worker.py:9–23`, `backend/db.py:2439,2483`, `backend/worker.py:81,159`. | High |
| B6. Existing bridge, Vapi, backend client, persona and SSE | **Partial** | Bridge receives POST `/send/audio`; inbound POST `/api/whatsapp/web/incoming` checks `X-Bridge-Token`. Vapi secret is checked and end-of-call reports persist and broadcast. WhatsApp selects an agent and invokes the LLM with persona/agent context. SSE uses a ticket and EventSource. **Deviates:** no authenticated tenant-to-persona binding. Core client fixes the service URL, shared key and tenant by default, and has STT/list/TTS but no enroll/delete. Only TTS has real production call sites. Inbound transcription still calls the existing brain. Core TTS stores bytes and returns `/v1/audio/…`, which is absent from source routes and live OpenAPI. The reply caller fetches it and can reach send with empty audio on non-200, then fall back to text. `wa-bridge/index.js:574–576,610–620,690–703`, `backend/main.py:446,456,643–658,1843–1847,1866–1888,1919–1935`, `backend/whatsapp_web.py:68–79`, `backend/whatsapp.py:155,273,464–512,525`, `backend/voice_core_client.py:9–50`, `voice-core/app/api/v1/tts.py:124–133`, `voice-core/app/main.py:66–93`, `backend/events.py:100,119`, `src/events.js:28`; commands 37, 53, 57, 62. | High for code and actual route set; live recipient delivery NOT VERIFIED |
| B7. Native voice studio and WhatsApp UI | **Partial** | Routes exist. The native studio records clips, submits multipart audio to the legacy clone endpoint, previews real generated audio and deletes saved recordings. Consent UI shows a phrase and checkbox. Submitted fields contain only name, gender and samples. A separate consent-blob state is unused, there is no file-picker path in that native form, and saved-audio delete is distinct from revoking the core voice. Legacy backend also offers a clone delete endpoint. WhatsApp renders voice-note messages and has an automatic voice reply branch. External studio tools open through the separate workspace. `src/main.jsx:33,40`, `src/pages/VoiceStudio.jsx:44,169–177,208–227,317–341,381,499–521,689–690`, `backend/main.py:995,1035,1119,1156`, `src/pages/WhatsApp.jsx:145–170,757`, `backend/whatsapp.py:485–511`. | High for implementation; browser-to-recipient flow NOT VERIFIED |
| B8. Source and licence constraints | **Partial** | No detectable upstream implementation in compared app sources. License register correctly identifies OpenVoice V1/V2 as MIT and records Chatterbox as unreviewed. Its zero-copy, completed reviews, automated production licence gate and some services' commercial/residency assertions exceed the evidence. Legacy synthesis can default to Edge despite its recorded rejection. `docs/LICENSES.md:3,11–18,24–28`, `backend/voice.py:88,595,725`, `voice-core/app/providers/tts_router.py:66–88`. Per-source checks below. | High for recorded labels and dispatch; medium for negative/provenance findings |
| B9. Tests, execution and coverage | **Partial** | pytest, a custom ASGI smoke runner, mocked upstream adapter tests, optional live tests and a separate migration script exist. In a read-only Docker source mount **23 passed and 1 failed**. Coverage measured **86%** of 781 reported statements. The custom six-suite script passed on the same mounted code. The failing real STT test lacked a cached model offline. Real provider responses, full Compose and Opus watermark survival remain unproven. `voice-core/tests/test_voice_core.py:28–52,646,782,863,878`, `voice-core/run_tests.py:1`, `voice-core/tests/test_live_integration.py:11–18,58,111,159`, `voice-core/test_postgres_migrations.py:24,48,79`, `backend/test_studio_integration.py:18–21,60–90`. Exact output below. | High for observed suite and coverage scope |

### Provider behavior behind B2

| Adapter or mechanism | Real calls, canned output and scope | Confidence and evidence |
|---|---|---|
| Faster Whisper STT | Lazily constructs WhisperModel from configured weights, then calls its inference method. A load failure can produce a canned Hindi or English transcript only in test mode. Outside test it raises unavailable, mapped to 503. Core STT instantiates this provider directly. | High. `voice-core/app/providers/stt_whisper.py:19–32,44–73,96–103`, `voice-core/app/api/v1/stt.py:13–14,76–106`. Real transcript quality NOT VERIFIED. |
| Sarvam | Bulbul TTS uses keyed HTTP, decodes returned base64, and optionally converts WAV to Opus. With no key it emits a tone only in test mode, otherwise unavailable. No core Sarvam STT or voice-clone adapter found. | High. `voice-core/app/providers/tts_providers.py:38–82`, `voice-core/app/api/v1/stt.py:13–14,76–83`. Live account/model entitlement NOT VERIFIED. |
| Chatterbox TTS and cloning | TTS returns a tone in test. Outside test all paths raise unavailable, including the CUDA-available branch. Enrollment writes “ready” and a successful provider-call row without an inference or enrollment call. Worker sleeps and returns completed. | High. `voice-core/app/providers/tts_providers.py:87–113`, `voice-core/app/api/v1/voices.py:81–123`, `voice-core/app/workers/arq_worker.py:9–13`. |
| ElevenLabs | Keyed HTTP request to text-to-speech and real response bytes. A missing key yields a test-only tone or production unavailability. The real path echoes the requested format, returns a fixed duration and does not ensure the response codec matches the requested one. No provider voice creation/deletion in core. | High. `voice-core/app/providers/tts_providers.py:116–160`, `voice-core/app/api/v1/voices.py:155–205`. Live response/codec NOT VERIFIED. |
| Routing and telemetry | Order is Sarvam, Chatterbox, ElevenLabs, filtered by eligible providers and stock mappings. Runtime exceptions accumulate in a per-process breaker. Unavailable providers are skipped. Success/failure TTS rows and successful STT rows are written best-effort. Costs are constants, skipped providers/failing STT calls lack equivalent records, and reported provider health comes from a separate router plus a literal STT status. | High. `voice-core/app/providers/tts_router.py:30–57,66–96,111–142`, `voice-core/app/core/circuit_breaker.py:7–36`, `voice-core/app/api/v1/tts.py:14,65–96`, `voice-core/app/api/v1/providers.py:5–26`, `voice-core/app/api/v1/stt.py:88–106`. |

**Watermark distinction.** Installed legacy OpenVoice can initialize WavMark, add a watermark during conversion and run detection. The call in VoiceFlow goes through that legacy converter. Core's own output path writes provider bytes or transcodes them with FFmpeg. Its Opus converter can even return the input WAV on encoder failure. The core contains no independently identifiable watermark encode/verify stage. Survival through Opus, WhatsApp re-encoding, recoverable ownership payload, and actual legacy embedder activation in deployment are **NOT VERIFIED**. High confidence in code paths. `backend/venv/Lib/site-packages/openvoice/api.py:105,141–162,186`, `backend/cloning.py:279–285`, `voice-core/app/core/audio.py:39–62`, `voice-core/app/api/v1/tts.py:124–133`, `docs/voice-core/SECURITY.md:53–66`.

### Document claims checked against implementation

| Claimed in docs | Found in code | Confidence |
|---|---|---|
| Verbatim consent, WER threshold, speaker similarity and sealed evidence. `docs/voice-core/SECURITY.md:35–40` | Hash and timestamp are real. WER is a constant, phrase text comes from the caller, and enrollment does not calculate speaker similarity. `voice-core/app/api/v1/voices.py:32–69,92–123`. | High |
| Revocation and complete purge, including in-flight protection. `docs/REVIEW.md:25–27,42–45`, `docs/voice-core/SECURITY.md:47` | TTS checks DB state before synthesis. Saving generated bytes happens later without a second revocation check. Delete records only two attempted file removals. `voice-core/app/api/v1/tts.py:47–79,106–130`, `voice-core/app/api/v1/voices.py:171–205`. In-flight result is a code-path inference, not a concurrency experiment. | High for ordering, medium for race outcome |
| All synthesized speech is watermarked and a verifier endpoint exists. `docs/voice-core/SECURITY.md:53–66` | Provider bytes are stored after optional conversion. The running route set contains no watermark verifier. `voice-core/app/api/v1/tts.py:124–133`, `voice-core/app/main.py:66–93`, command 53. | High |
| Production gating rejects an unreviewed model. `docs/LICENSES.md:3,17` | The candidate list includes Chatterbox. Its current production exit is due to missing implementation/weights. No checked-in licence gate was identified. `voice-core/app/providers/tts_router.py:66–88`, `voice-core/app/providers/tts_providers.py:107–113`. | High for code, independent deployment controls NOT VERIFIED |

## AGPL and licence findings

The non-code column is the recorded claim. The evidence column reflects upstream terms or actual local behavior. A repository licence check does not establish who performed the human reviews recorded in the register, which commercial plan was purchased, or which weights were deployed.

| Register entry or claim | Independent check | Confidence |
|---|---|---|
| VoiceStudio is AGPL; all code was clean-room. `docs/LICENSES.md:24–28` | Upstream explicitly declares **AGPL-3.0-only** for the application and describes separate terms for bundled OmniVoice code (Apache-2.0) and downloaded models. The external HTTP, executable and image boundaries are verifiable. The register's categorical zero-copy/process claim is stronger than the source comparison can establish. Legal compliance of a particular deployment, modified service or redistribution is **NOT VERIFIED**. [Release licence](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/LICENSE) · [Release notice, lines 5–21 and 48–57](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/LICENSE-NOTICE.md#L48-L57) | High for licence and boundary, medium for no detectable copy |
| OpenVoice V1 and V2 are MIT. `docs/LICENSES.md:11` | Correct in the audited version of the register. The official repo names both releases, the repo licence is MIT and the V2 checkpoint card labels the release MIT. Installed package metadata also says MIT. Exact lineage of the local binary checkpoint is **NOT VERIFIED**. [Official release description](https://github.com/myshell-ai/OpenVoice#openvoice-v2) · [Licence](https://raw.githubusercontent.com/myshell-ai/OpenVoice/main/LICENSE) · [V2 model card](https://huggingface.co/myshell-ai/OpenVoiceV2/blob/main/README.md) | High |
| faster-whisper and CTranslate2 are MIT. `docs/LICENSES.md:12–13` | Official source licences agree. These findings concern the software. Independently downloaded ASR weights require their own provenance. Core pins the two packages at `voice-core/requirements.txt:21–22`. [faster-whisper licence](https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/LICENSE) · [CTranslate2 licence](https://raw.githubusercontent.com/OpenNMT/CTranslate2/master/LICENSE) | High for projects |
| Sarvam API terms and India-only processing. `docs/LICENSES.md:14` | Managed-service terms exist. The public privacy policy allows international transfers. This does not substantiate an unconditional India-only statement. A deployment-specific data-residency commitment, subscription and permission for this workload are **NOT VERIFIED**. Code calls the managed endpoint at `voice-core/app/providers/tts_providers.py:60–75`. [Sarvam terms](https://www.sarvam.ai/terms-of-service) · [Sarvam privacy policy](https://www.sarvam.ai/privacy-policy) | High for published policy; project entitlement NOT VERIFIED |
| ElevenLabs paid commercial use. `docs/LICENSES.md:15` | The provider describes conditional commercial use for qualifying paid plans, subject to rights and product exclusions such as beta services. Public terms do not establish this deployment's enterprise or multi-tenant rights. The code merely accepts a credential at `voice-core/app/providers/tts_providers.py:124–150`. [Terms of use](https://elevenlabs.io/terms-of-use) · [Provider's commercial-use guidance](https://help.elevenlabs.io/hc/en-us/articles/13313564601361-Can-I-publish-the-content-I-generate-on-the-platform) | High for published distinction; specific agreement NOT VERIFIED |
| Silero VAD is MIT. `docs/LICENSES.md:16` | Project licence agrees. This verifies the register's licence label. It does not identify the exact local model artifact from the label alone. [Official Silero VAD licence](https://raw.githubusercontent.com/snakers4/silero-vad/master/LICENSE) | High for project |
| Chatterbox Multilingual “UNREVIEWED”. `docs/LICENSES.md:3,17` | The label is present. Resemble publishes an MIT source licence and an MIT-labelled model card. A completed transitive weights review or production approval was **NOT VERIFIED**. The router includes Chatterbox and the adapter fails because inference is missing. No versioned CI or runtime check against the review register was found. `voice-core/app/providers/tts_router.py:66–87`, `voice-core/app/providers/tts_providers.py:93–113`. [Source licence](https://raw.githubusercontent.com/resemble-ai/chatterbox/master/LICENSE) · [Publisher model card](https://huggingface.co/ResembleAI/chatterbox/blob/main/README.md) | High for status and adapter, medium for absence of gating outside repo |
| Edge TTS “REJECTED (FAIL)”. `docs/LICENSES.md:18` | This is the project's recorded policy. The edge-tts client has LGPL terms with a separately licensed file. Access to Microsoft's online service has separate terms. Neither a per-project service licence/SLA nor the register's blanket legal conclusion was verified. Backend nonetheless defaults to Edge and calls its client. `.env.example:54`, `backend/voice.py:88,595,693,725`. [Client licence](https://raw.githubusercontent.com/rany2/edge-tts/master/LICENSE) · [Microsoft Services Agreement](https://www.microsoft.com/en-us/servicesagreement) | High for policy/implementation mismatch; service entitlement NOT VERIFIED |

## Gaps by priority

| Priority | Gap and impact | Concrete fix and acceptance condition | Evidence and confidence |
|---|---|---|---|
| P0 | Unverified consent and nonexistent provider enrollment are recorded as successful. | Keep enrollment pending until a server-issued phrase, transcription, speaker match and provider enrollment succeed. Persist separate evidence and provider ID. Replayed, silent or mismatched evidence must fail and create no ready voice. | `voice-core/app/api/v1/voices.py:32–69,81–123`; high |
| P0 | Shared default credentials and unscoped lookups leave cross-tenant voice use/deletion without an ownership check. | Require deployment secrets, bind credentials to tenant identity, scope voice and consent queries together, and enforce authorisation at read, synth, fetch and delete. Add two-tenant ownership tests. | `voice-core/app/config.py:13,22`, `voice-core/docker-compose.yml:9–18`, `voice-core/app/api/v1/tts.py:47–71`, `voice-core/app/api/v1/voices.py:155–179`, `backend/voice_core_client.py:9–15`; high |
| P0 | Production stock TTS cannot resolve its table. Successful TTS results have an unusable download URL. | Add an Alembic migration and production provisioning for provider-specific stock IDs. Serve an authorized artifact or return the bytes. Require verified bytes and matching MIME before bridge delivery. Assert migrate → stock TTS → fetch → bridge receipt in an isolated integration test. | `voice-core/app/storage/database.py:32–61`, `voice-core/app/api/v1/tts.py:82–96,124–133`, `backend/whatsapp.py:155,489–511`, command 53; high |
| P1 | Revocation does not purge every artifact and can report success after storage errors. Per-container audio survives neither replacement nor coordinated deletion reliably. | Index sample, consent, embedding, generated objects and provider IDs by tenant/voice. Use shared durable storage. Track revocation, block in-flight writes, retry provider and storage cleanup, and record remaining artifacts before declaring success. | `voice-core/app/storage/blob.py:8–35`, `voice-core/app/api/v1/voices.py:171–205`, `voice-core/app/api/v1/tts.py:124–133`, `voice-core/docker-compose.yml:2–42`; high |
| P1 | Native enrollment, preview and deletion use legacy paths. No live consent handoff or end-to-end tenant persona in core. | Connect backend enroll/preview/revoke routes to the core with tenant and agent identity. Add file input and distinct challenge recording to the native UI. Verify the same voice is used and revoked for that tenant in both channels. | `src/pages/VoiceStudio.jsx:208–227,317–341,381,521`, `backend/main.py:995,1035,1119`, `backend/whatsapp.py:464–491`, `backend/voice_core_client.py:9–50`; high |
| P1 | Missing inference/codec guarantees and missing core watermark. | Implement or disable unimplemented providers. Verify actual audio codecs and durations, implement the documented watermark and detector, and measure detection before and after real Opus encoding. Require reviewed assets for enabling a clone provider. | `voice-core/app/providers/tts_providers.py:75–82,93–113,139–160`, `voice-core/app/core/audio.py:39–62`, `docs/voice-core/SECURITY.md:53–66`; high |
| P1 | Delivery of automation actions can be lost or duplicated. | Persist event and per-action outbox state atomically, dispatch through a worker with idempotent delivery and bounded retries, close failed deliveries into a replayable DLQ, and fail missing condition fields. Exercise worker restart and concurrent duplicate events. | `backend/automation.py:48–68,86–108,127–137`, `backend/main.py:1875`, `voice-core/app/workers/arq_worker.py:9–18`; high |
| P1 | STT URL ingestion checks scheme and buffers the HTTP response before applying the payload limit. | Restrict destinations to approved media sources, apply egress controls, and bound transfer sizes while streaming. Test rejection of disallowed origins and oversized inputs with mocked transport. | `voice-core/app/api/v1/stt.py:35–66`; high for implementation; deployed egress policy NOT VERIFIED |
| P1 | Production default can select a rejected external provider; documented licence gate lacks repo enforcement. | Choose an explicitly approved production provider, refuse rejected/unreviewed providers before routing, and bind review records to pinned source and model versions. | `docs/LICENSES.md:3,17–18`, `backend/voice.py:88,595`, `voice-core/app/providers/tts_router.py:66–87`; high for default, medium for absence of external gate |
| P2 | Readiness and telemetry overstate health, cost or completed work. Tests with “production” in their names may only exercise an in-process response. | Report real dependency readiness and active router state, record measured outcomes and distinguish unavailability. Add isolated migrated-Postgres, media-fetch, GPU/ASR and worker tests with pinned fixtures, and report their coverage separately. | `voice-core/app/main.py:57–64`, `voice-core/app/api/v1/providers.py:5–26`, `voice-core/app/providers/tts_router.py:43–57`, `voice-core/tests/test_voice_core.py:863,878–889`; high |

## Verified and NOT VERIFIED

- **Verified, high confidence.** External protocol, workspace navigation and release boundary (§A). Executable metadata and three sampled installed Python sources match the named release. Legacy OpenVoice package and V2 config exist. The core exposes its own HTTP routes, and the WhatsApp backend calls its TTS client. The observed production schema lacks the stock mapping. Evidence is in Table A, B1, B4 and B6 and commands 27, 30, 53 and 56.
- **Verified, high confidence.** Tenant filtering on list differs from synth/delete checks. The enrollment success flag, WER, provider attribution, codec handling and deletion outcomes follow directly from branches in B2/B3. The Docker test outputs and coverage below are measurements from this audit.
- **NOT VERIFIED.** Independent clean-room development process, exact composition of all upstream release binaries/images, legal compliance of a particular distribution, commercial entitlements, human licence sign-offs, model provenance and consent attached to the existing legacy embedding (§A and licence table).
- **NOT VERIFIED.** Live speech quality, successful paid Sarvam/ElevenLabs generation, live clone enrollment, live recipient or Vapi call, full browser/bridge/core round-trip, recovery after worker restart, or completeness of external workspace features (§B2–B7). No real user message, enrollment, revocation or call was initiated.
- **NOT VERIFIED.** Effective core watermark detection after Opus, irreversible purge across all stores/providers, real tenant isolation, full Compose integration, and coverage outside the measured pytest files (§B3–B5, B9). The true scope of code running in other deployments is unknown.

## Test execution and exact output

The host run predates changes to the working tree. It saw four passing and two failing core pytest cases on an uninitialized temporary database, six passing custom smoke suites, and five passing backend VoiceStudio integration tests. The backend tests replace the upstream HTTP transport (`backend/test_studio_integration.py:18–21`). The later Linux Docker run mounted current source read-only, used only an already-present image, disabled networking and wrote its database, audio and coverage file to disposable storage. The current core pytest result is **23 passed, 1 failed, 33 warnings, 10.78 s**. The offline model-loading test failed because the Tiny weights were absent. The core custom runner passed all six suites. See `voice-core/tests/test_voice_core.py:28–52,863–889`, `voice-core/run_tests.py:1` and commands 32, 49 and 55. **High confidence.**

The measured **86%** covers the 781 statements listed by the tool. TTS route coverage was 65%, voice lifecycle 72%, and storage blobs 74%. The worker, backend, bridge, frontend and unreported files are outside this figure. The opt-in live suite requires external credentials, weights or CUDA and creates an outputs directory. The separate migration script executes schema changes including downgrades. Neither was run against an existing deployment. The test named for production Postgres patches the environment and GETs the unconditional ASGI health endpoint. It does not validate a DB connection. `voice-core/tests/test_live_integration.py:11–18,51–58,111,159`, `voice-core/test_postgres_migrations.py:24,48,79`, `voice-core/tests/test_voice_core.py:878–889`, `voice-core/app/main.py:57–64`. **High confidence.** Full repository test coverage is **NOT VERIFIED**.

The existing backend automation tests isolate SQLite and mock WhatsApp sends, including a failure routed to the DLQ. They exercise rules directly rather than a Redis worker. `backend/test_automation.py:12–21,26–43,47–81`. The first isolated host attempt timed out after 180 seconds. The retry with automatic pytest plugin loading disabled also timed out after 80 seconds. No passing or failing assertion result was observed in either attempt. The automation suite result is **NOT VERIFIED**. Earlier outputs are retained for reproducibility. Terminal line endings are normalized to LF.

<details>
<summary>Command 32 · Earlier host pytest, custom smoke and backend adapter pytest</summary>

````text
TEST core-pytest EXIT 1
C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))
....FF                                                                   [100%]
================================== FAILURES ===================================
E   sqlite3.OperationalError: no such table: voices

The above exception was the direct cause of the following exception:
E   sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: voices
    [SQL: SELECT voices.id, voices.tenant_id, voices.owner_id, voices.name, voices.voice_type, voices.status, voices.provider, voices.sample_rate, voices.embedding_path, voices.consent_id, voices.created_at 
    FROM voices 
    WHERE voices.id = ?]
    [parameters: ('sarvam_default',)]
    (Background on this error at: https://sqlalche.me/e/21/e3q8)
C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\site-packages\aiosqlite\core.py:63: sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: voices
E   sqlite3.OperationalError: no such table: voices

The above exception was the direct cause of the following exception:
E   sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: voices
    [SQL: INSERT INTO voices (id, tenant_id, owner_id, name, voice_type, status, provider, sample_rate, embedding_path, consent_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)]
    [parameters: ('v_clone_d70bd3b8', 'test_tenant_01', 'owner_123', 'Ramesh Store Owner', 'cloned', 'ready', 'chatterbox', 24000, 'C:\\Users\\PC\\AppData\\Local\\Temp\\vf-readonly-audit-kr8nuyjw\\artifacts\\sample_v_clone_d70bd3b8.wav', 'cst_f9e9d0dc', '2026-11-22 13:34:58.244610')]
    (Background on this error at: https://sqlalche.me/e/21/e3q8)
C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\site-packages\aiosqlite\core.py:63: sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: voices
=========================== short test summary info ===========================
FAILED ..\..\..\..\Desktop\all hacathon project\voiceflow-hackmatrix\voice-core\tests\test_voice_core.py::test_tts_synthesis
FAILED ..\..\..\..\Desktop\all hacathon project\voiceflow-hackmatrix\voice-core\tests\test_voice_core.py::test_voice_cloning_and_consent_lifecycle
2 failed, 4 passed in 4.80s
TEST core-script EXIT 0
--- STARTING TESTS ---
✓ DB schema initialized
Testing /health ...
2026-11-22 19:05:01,579 [INFO] voice_core: {"request_id": "req_59dbb7edd804", "correlation_id": "req_59dbb7edd804", "method": "GET", "path": "/health", "status_code": 200, "duration_ms": 0.68}
2026-11-22 19:05:01,580 [INFO] httpx: HTTP Request: GET http://test/health "HTTP/1.1 200 OK"
✓ Health check passed
Testing Auth rejection ...
2026-11-22 19:05:01,581 [INFO] voice_core: {"request_id": "req_07d689f0c0ba", "correlation_id": "req_07d689f0c0ba", "method": "GET", "path": "/v1/providers", "status_code": 401, "duration_ms": 0.9}
2026-11-22 19:05:01,583 [INFO] httpx: HTTP Request: GET http://test/v1/providers "HTTP/1.1 401 Unauthorized"
✓ Auth rejection passed
Testing /v1/providers ...
2026-11-22 19:05:01,585 [INFO] voice_core: {"request_id": "req_bb5cab8a8394", "correlation_id": "req_bb5cab8a8394", "method": "GET", "path": "/v1/providers", "status_code": 200, "duration_ms": 0.91}
2026-11-22 19:05:01,585 [INFO] httpx: HTTP Request: GET http://test/v1/providers "HTTP/1.1 200 OK"
✓ Providers listing passed
Testing /v1/stt ...
2026-11-22 19:05:01,692 [INFO] voice_core: {"request_id": "req_2193fb285952", "correlation_id": "req_2193fb285952", "method": "POST", "path": "/v1/stt", "status_code": 200, "duration_ms": 106.26}
2026-11-22 19:05:01,693 [INFO] httpx: HTTP Request: POST http://test/v1/stt "HTTP/1.1 200 OK"
✓ STT passed (text: नमस्ते! मैं आपकी कैसे सहायता क...)
Testing /v1/tts ...
2026-11-22 19:05:01,888 [INFO] voice_core: {"request_id": "req_d29be29ca2a8", "correlation_id": "req_d29be29ca2a8", "method": "POST", "path": "/v1/tts", "status_code": 200, "duration_ms": 191.58}
2026-11-22 19:05:01,889 [INFO] httpx: HTTP Request: POST http://test/v1/tts "HTTP/1.1 200 OK"
✓ TTS passed (audio_url: /v1/audio/tts_0a6649417cda.ogg)
Testing /v1/voices lifecycle ...
2026-11-22 19:05:02,173 [INFO] voice_core: {"request_id": "req_c57d56db481e", "correlation_id": "req_c57d56db481e", "method": "POST", "path": "/v1/voices", "status_code": 200, "duration_ms": 281.31}
2026-11-22 19:05:02,174 [INFO] httpx: HTTP Request: POST http://test/v1/voices "HTTP/1.1 200 OK"
✓ Voice clone created (voice_id: v_clone_c61db724)
2026-11-22 19:05:02,179 [INFO] voice_core: {"request_id": "req_c0d62440ad59", "correlation_id": "req_c0d62440ad59", "method": "GET", "path": "/v1/voices", "status_code": 200, "duration_ms": 5.17}
2026-11-22 19:05:02,181 [INFO] httpx: HTTP Request: GET http://test/v1/voices "HTTP/1.1 200 OK"
✓ Voice listed in catalog
2026-11-22 19:05:02,354 [INFO] voice_core: {"request_id": "req_fbf9a3504165", "correlation_id": "req_fbf9a3504165", "method": "POST", "path": "/v1/tts", "status_code": 200, "duration_ms": 172.87}
2026-11-22 19:05:02,355 [INFO] httpx: HTTP Request: POST http://test/v1/tts "HTTP/1.1 200 OK"
✓ Synthesis with cloned voice passed
2026-11-22 19:05:02,377 [INFO] voice_core: {"request_id": "req_af54c92aec68", "correlation_id": "req_af54c92aec68", "method": "DELETE", "path": "/v1/voices/v_clone_c61db724", "status_code": 200, "duration_ms": 21.84}
2026-11-22 19:05:02,377 [INFO] httpx: HTTP Request: DELETE http://test/v1/voices/v_clone_c61db724 "HTTP/1.1 200 OK"
✓ Voice purged & consent revoked
2026-11-22 19:05:02,383 [INFO] voice_core: {"request_id": "req_39fa4f8386a3", "correlation_id": "req_39fa4f8386a3", "method": "POST", "path": "/v1/tts", "status_code": 403, "duration_ms": 4.66}
2026-11-22 19:05:02,384 [INFO] httpx: HTTP Request: POST http://test/v1/tts "HTTP/1.1 403 Forbidden"
✓ Post-revocation synthesis properly blocked (403 Forbidden)

================ ALL 6 TEST SUITES PASSED ================
TEST backend-studio EXIT 0
.....                                                                    [100%]
5 passed, 5 warnings in 1.29s
````

</details>

<details>
<summary>Command 49 · Current Docker core pytest and coverage, exit 1</summary>

````text
/usr/local/lib/python3.12/site-packages/pytest_asyncio/plugin.py:208: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture caching scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to function scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session"

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))
......................F.                                                 [100%]
=================================== FAILURES ===================================
/usr/local/lib/python3.12/site-packages/huggingface_hub/_snapshot_download.py:388: huggingface_hub.errors.LocalEntryNotFoundError: Cannot find an appropriate cached snapshot folder for the specified revision on the local disk and outgoing traffic has been disabled. To enable repo look-ups and downloads online, set 'HF_HUB_OFFLINE=0' as environment variable.

---------- coverage: platform linux, python 3.12.16-final-0 ----------
Name                                    Stmts   Miss  Cover
-----------------------------------------------------------
/audit/app/api/v1/providers.py              7      0   100%
/audit/app/api/v1/stt.py                   51      5    90%
/audit/app/api/v1/tts.py                   68     24    65%
/audit/app/api/v1/voices.py                80     22    72%
/audit/app/config.py                       58      0   100%
/audit/app/core/audio.py                   28      6    79%
/audit/app/core/auth.py                    17      2    88%
/audit/app/core/circuit_breaker.py         31      0   100%
/audit/app/core/exceptions.py               4      0   100%
/audit/app/core/logging.py                 20      0   100%
/audit/app/main.py                         39      9    77%
/audit/app/providers/stt_base.py           27      2    93%
/audit/app/providers/stt_whisper.py        43     10    77%
/audit/app/providers/tts_base.py           25      2    92%
/audit/app/providers/tts_providers.py      95     13    86%
/audit/app/providers/tts_router.py         76      5    93%
/audit/app/storage/blob.py                 27      7    74%
/audit/app/storage/database.py             29      3    90%
/audit/app/storage/models.py               56      0   100%
-----------------------------------------------------------
TOTAL                                     781    110    86%

=========================== short test summary info ============================
FAILED ../audit/tests/test_voice_core.py::test_real_faster_whisper_tiny_code_path
1 failed, 23 passed, 33 warnings in 10.78s
````

</details>

<details>
<summary>Command 55 · Current Docker custom smoke, exit 0</summary>

````text
--- STARTING TESTS ---
✓ DB schema initialized
Testing /health ...
2026-11-23 09:57:12,837 [INFO] voice_core: {"request_id": "req_586482b348f7", "correlation_id": "req_586482b348f7", "method": "GET", "path": "/health", "status_code": 200, "duration_ms": 0.62}
2026-11-23 09:57:12,837 [INFO] httpx: HTTP Request: GET http://test/health "HTTP/1.1 200 OK"
✓ Health check passed
Testing Auth rejection ...
2026-11-23 09:57:12,841 [INFO] voice_core: {"request_id": "req_12b936d9e684", "correlation_id": "req_12b936d9e684", "method": "GET", "path": "/v1/providers", "status_code": 401, "duration_ms": 0.95}
2026-11-23 09:57:12,841 [INFO] httpx: HTTP Request: GET http://test/v1/providers "HTTP/1.1 401 Unauthorized"
✓ Auth rejection passed
Testing /v1/providers ...
2026-11-23 09:57:12,843 [INFO] voice_core: {"request_id": "req_82ce200886e8", "correlation_id": "req_82ce200886e8", "method": "GET", "path": "/v1/providers", "status_code": 200, "duration_ms": 0.65}
2026-11-23 09:57:12,844 [INFO] httpx: HTTP Request: GET http://test/v1/providers "HTTP/1.1 200 OK"
✓ Providers listing passed
Testing /v1/stt ...
2026-11-23 09:57:13,492 [INFO] voice_core: {"request_id": "req_ca9d06891b45", "correlation_id": "req_ca9d06891b45", "method": "POST", "path": "/v1/stt", "status_code": 200, "duration_ms": 645.75}
2026-11-23 09:57:13,492 [INFO] httpx: HTTP Request: POST http://test/v1/stt "HTTP/1.1 200 OK"
✓ STT passed (text: नमस्ते! मैं आपकी कैसे सहायता क...)
Testing /v1/tts ...
2026-11-23 09:57:13,636 [INFO] voice_core: {"request_id": "req_39fc4b009f92", "correlation_id": "req_39fc4b009f92", "method": "POST", "path": "/v1/tts", "status_code": 200, "duration_ms": 140.8}
2026-11-23 09:57:13,637 [INFO] httpx: HTTP Request: POST http://test/v1/tts "HTTP/1.1 200 OK"
✓ TTS passed (audio_url: /v1/audio/tts_214185c076fc.ogg)
Testing /v1/voices lifecycle ...
2026-11-23 09:57:13,838 [INFO] voice_core: {"request_id": "req_8dca4644da72", "correlation_id": "req_8dca4644da72", "method": "POST", "path": "/v1/voices", "status_code": 200, "duration_ms": 197.92}
2026-11-23 09:57:13,839 [INFO] httpx: HTTP Request: POST http://test/v1/voices "HTTP/1.1 200 OK"
✓ Voice clone created (voice_id: v_clone_b712c13a)
2026-11-23 09:57:13,847 [INFO] voice_core: {"request_id": "req_e5632a2e66ce", "correlation_id": "req_e5632a2e66ce", "method": "GET", "path": "/v1/voices", "status_code": 200, "duration_ms": 6.13}
2026-11-23 09:57:13,848 [INFO] httpx: HTTP Request: GET http://test/v1/voices "HTTP/1.1 200 OK"
✓ Voice listed in catalog
2026-11-23 09:57:13,995 [INFO] voice_core: {"request_id": "req_b70113b4baa2", "correlation_id": "req_b70113b4baa2", "method": "POST", "path": "/v1/tts", "status_code": 200, "duration_ms": 145.27}
2026-11-23 09:57:13,996 [INFO] httpx: HTTP Request: POST http://test/v1/tts "HTTP/1.1 200 OK"
✓ Synthesis with cloned voice passed
2026-11-23 09:57:14,013 [INFO] voice_core: {"request_id": "req_bfe5990f41dd", "correlation_id": "req_bfe5990f41dd", "method": "DELETE", "path": "/v1/voices/v_clone_b712c13a", "status_code": 200, "duration_ms": 15.51}
2026-11-23 09:57:14,014 [INFO] httpx: HTTP Request: DELETE http://test/v1/voices/v_clone_b712c13a "HTTP/1.1 200 OK"
✓ Voice purged & consent revoked
2026-11-23 09:57:14,022 [INFO] voice_core: {"request_id": "req_c4687ded818c", "correlation_id": "req_c4687ded818c", "method": "POST", "path": "/v1/tts", "status_code": 403, "duration_ms": 6.11}
2026-11-23 09:57:14,022 [INFO] httpx: HTTP Request: POST http://test/v1/tts "HTTP/1.1 403 Forbidden"
✓ Post-revocation synthesis properly blocked (403 Forbidden)

================ ALL 6 TEST SUITES PASSED ================
````

</details>

<details>
<summary>Command 59 · Isolated automation pytest, timed out</summary>

````text
Traceback (most recent call last):
  File "<stdin>", line 12, in <module>
  File "C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\subprocess.py", line 550, in run
    stdout, stderr = process.communicate(input, timeout=timeout)
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\subprocess.py", line 1209, in communicate
    stdout, stderr = self._communicate(input, endtime, timeout)
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\subprocess.py", line 1630, in _communicate
    raise TimeoutExpired(self.args, orig_timeout)
subprocess.TimeoutExpired: Command '['C:\\Users\\PC\\AppData\\Local\\Programs\\Python\\Python311\\python.exe', '-B', '-m', 'pytest', '-q', '--tb=line', '--disable-warnings', '-p', 'no:cacheprovider', 'C:\\Users\\PC\\Desktop\\all hacathon project\\voiceflow-hackmatrix\\backend\\test_automation.py']' timed out after 180 seconds
````

</details>

<details>
<summary>Command 63 · Automation pytest retry, timed out</summary>

````text
Traceback (most recent call last):
  File "<stdin>", line 13, in <module>
  File "C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\subprocess.py", line 550, in run
    stdout, stderr = process.communicate(input, timeout=timeout)
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\subprocess.py", line 1209, in communicate
    stdout, stderr = self._communicate(input, endtime, timeout)
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "C:\Users\PC\AppData\Local\Programs\Python\Python311\Lib\subprocess.py", line 1630, in _communicate
    raise TimeoutExpired(self.args, orig_timeout)
subprocess.TimeoutExpired: Command '['C:\\Users\\PC\\AppData\\Local\\Programs\\Python\\Python311\\python.exe', '-B', '-m', 'pytest', '-p', 'pytest_asyncio.plugin', '-q', '--tb=line', '--disable-warnings', '-p', 'no:cacheprovider', 'C:\\Users\\PC\\Desktop\\all hacathon project\\voiceflow-hackmatrix\\backend\\test_automation.py']' timed out after 80 seconds
````

</details>

<details>
<summary>Command 50 · Complete final similarity ranking</summary>

````text
files 143 3754 exact files [] exact function pairs 0 [] prose lines 39 [(('backend/rag.py', 'backend/services/sentence_chunker.py'), 1), (('backend/test_persona_safety_and_emoji.py', 'backend/services/sentence_chunker.py'), 1), (('backend/test_rag.py', 'backend/services/sentence_chunker.py'), 1), (('backend/rag.py', 'omnivoice/cli/demo.py'), 1), (('backend/test_persona_safety_and_emoji.py', 'omnivoice/cli/demo.py'), 1), (('backend/test_rag.py', 'omnivoice/cli/demo.py'), 1), (('backend/rag.py', 'omnivoice/models/omnivoice.py'), 1), (('backend/test_persona_safety_and_emoji.py', 'omnivoice/models/omnivoice.py'), 1)]
Jaccard 5.3 12.87 26 38 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0006_strip_object_object_instruct.py 23
Jaccard 5.27 13.86 28 30 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0015_voice_sync_prep.py 20
Jaccard 5.26 13.86 28 30 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0013_generation_history_design_recipe.py 21
Jaccard 4.15 8.75 44 41 voice-core/alembic/versions/0001_initial_schema.py 13 backend/migrations/versions/0001_phase1_settings_table.py 31
Jaccard 3.98 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0001_phase1_settings_table.py 32
Jaccard 3.91 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0004_mcp_client_bindings.py 31
Jaccard 3.85 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0002_voice_profile_demo_fields.py 33
Jaccard 3.69 12.87 26 30 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0003_voice_profile_consent.py 32
containment 5.26 13.86 28 30 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0013_generation_history_design_recipe.py 21
containment 5.27 13.86 28 30 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0015_voice_sync_prep.py 20
containment 3.98 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0001_phase1_settings_table.py 32
containment 3.85 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0002_voice_profile_demo_fields.py 33
containment 3.91 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0004_mcp_client_bindings.py 31
containment 3.55 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0005_unified_profiles.py 36
containment 3.13 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0008_pronunciation_dictionary.py 35
containment 3.59 13.37 27 31 voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py 14 backend/migrations/versions/0009_generation_history_starred.py 28
````

</details>

## Command ledger

All shell command blocks are recorded below in dispatch order, including failed probes and retries. All started in the audit workspace. Commands containing Python subprocesses show their full invocation, arguments, environment changes and temporary working directory. Shell commands were recorded as entered. Re-reading captured outputs, polling a running command, composing the report and delivering it used tool APIs without starting additional shell commands. The report was written with the patch tool solely to `docs/INTEGRATION_AUDIT.md`. Command 65 is the final read-back check. Source fingerprint for the final 143 compared local files is `7becde1be732ca569bd223eb74a7fab5ea35e2082602e8c53fefb5503051fd97` (command 64).

<details>
<summary>All 65 shell commands</summary>

#### Command 1

````powershell
git status --short --branch --untracked-files=normal
````

#### Command 2

````powershell
git rev-parse HEAD
 git log --all --oneline -i --grep=voicestudio --grep=omnivoice --grep=openvoice
 git submodule status
 git ls-files -s | Select-String '^160000'
````

#### Command 3

````powershell
rg --files --hidden voice-core docs -g '!**/__pycache__/**' -g '!**/.pytest_cache/**' -g '!**/.git/**' | Sort-Object
````

#### Command 4

````powershell
Get-Location
[System.IO.Path]::GetFullPath('/tmp/voicestudio')
Test-Path -LiteralPath '/tmp/voicestudio'
Get-ChildItem -Force -Name | Sort-Object
rg --files --hidden -g '.env*' -g '!**/node_modules/**' -g '!**/venv/**' -g '!**/.git/**'
````

#### Command 5

````powershell
rg --files --hidden -g 'AGENTS.md' -g '!**/node_modules/**' -g '!**/venv/**' -g '!**/.git/**'
rg --files backend -g '!**/venv/**' -g '*clon*' -g '*voice*' -g '*studio*'
Get-ChildItem -LiteralPath backend/clones -ErrorAction SilentlyContinue | Select-Object Name,Length
````

#### Command 6

````powershell
git -c advice.detachedHead=false clone --depth 1 --branch v0.5.8 --single-branch https://github.com/debpalash/VoiceStudio.git /tmp/voicestudio
````

#### Command 7

````powershell
$files=Get-Item voice-core/app/main.py,voice-core/app/api/v1/*.py,voice-core/app/core/*.py,voice-core/app/config.py;foreach($f in $files){$i=0;Write-Output $f.FullName;Get-Content -LiteralPath $f.FullName | ForEach-Object {$i++; '{0,4} {1}' -f $i,$_}}
````

#### Command 8

````powershell
$files=Get-Item voice-core/app/providers/*.py;foreach($f in $files){$i=0;Write-Output $f.FullName;Get-Content -LiteralPath $f.FullName | ForEach-Object {$i++; '{0,4} {1}' -f $i,$_}}
````

#### Command 9

````powershell
$files=Get-Item voice-core/app/storage/*.py,voice-core/app/workers/*.py;foreach($f in $files){$i=0;Write-Output $f.FullName;Get-Content -LiteralPath $f.FullName | ForEach-Object {$i++; '{0,4} {1}' -f $i,$_}}
````

#### Command 10

````powershell
$files=Get-Item voice-core/Dockerfile,voice-core/docker-compose.yml,voice-core/requirements.txt,voice-core/app/core/auth.py,backend/voice_core_client.py,docs/LICENSES.md;foreach($f in $files){$i=0;Write-Output $f.FullName;Get-Content -LiteralPath $f.FullName | ForEach-Object {$i++; '{0,4} {1}' -f $i,$_}}
````

#### Command 11

````powershell
$files=Get-Item voice-core/run_tests.py,voice-core/tests/test_voice_core.py,voice-core/check_app.py;foreach($f in $files){$i=0;Write-Output $f.FullName;Get-Content -LiteralPath $f.FullName | ForEach-Object {$i++; '{0,4} {1}' -f $i,$_}}
````

#### Command 12

````powershell
git -c core.longpaths=true -c advice.detachedHead=false clone --depth 1 --branch v0.5.8 --single-branch https://github.com/debpalash/VoiceStudio.git C:\tmp\voicestudio
````

#### Command 13

````powershell
git log --all --oneline -i --grep=voicestudio
 git log --all --oneline -i --grep=omnivoice
 git log --all --oneline -i --grep=openvoice
 git log -1 --oneline -- src/pages/VoiceStudio.jsx
 git ls-files --stage -- .gitmodules backend/openvoice backend/clones voice-core | Select-Object -First 30
Get-ChildItem -Name backend/openvoice -Force | Select-Object -First 25
````

#### Command 14

````powershell
rg -n 'voice_core|VoiceCore|VOICE_CORE|voice-core|/v1/voices|/v1/stt|/v1/tts' backend src wa-bridge -g '!**/node_modules/**' -g '!**/venv/**' -g '!*.md' -g '!*.lock'
````

#### Command 15

````powershell
rg -n 'STUDIO|Studio|studio\.|v1/audio|^def |^async def |router\.' backend/studio.py backend/voice.py backend/brain.py backend/main.py | rg -i 'studio|/v1/audio'
````

#### Command 16

````powershell
rg -n 'app.post\("/send/audio|send/audio|/api/whatsapp/web/incoming|X-Bridge-Token|end-of-call-report|/api/vapi/webhook|EventSource|StreamingResponse|brain.chat|voice.synthesize|brain.transcribe|tenant_id|voice_core' wa-bridge/index.js backend/whatsapp*.py backend/vapi*.py backend/webcall.py backend/main.py src/events.js backend/events.py backend/worker.py
````

#### Command 17

````powershell
$comparison=Join-Path ([IO.Path]::GetTempPath()) 'voicestudio'; if(Test-Path -LiteralPath $comparison){git -C $comparison rev-parse HEAD}else{git -c core.longpaths=true -c advice.detachedHead=false clone --depth 1 --branch v0.5.8 --single-branch https://github.com/debpalash/VoiceStudio.git $comparison};Write-Output $comparison
````

#### Command 18

````powershell
git submodule status
 git ls-tree -r HEAD | Select-String '^160000'
````

#### Command 19

````powershell
rg -n 'brain\.|voice\.|send_voice|tenant|agent_id|save_.*call|end-of-call-report|publish\(|X-Bridge-Token|Bridge.Token' backend/whatsapp.py backend/worker.py backend/whatsapp_web.py backend/main.py | rg 'whatsapp|end-of-call-report|save_.*call|X-Bridge-Token' | Select-Object -First 145
````

#### Command 20

````powershell
rg -n 'OPENVOICE|OpenVoice|checkpoints|\.pt|ToneColorConverter|wavmark|watermark|\.convert\(|torch\.(save|load)|enroll|delete\(|CLONE_PREFIX|_clone_speak' backend/cloning.py backend/requirements-clone.txt backend/install_cloning.ps1 backend/voice.py
````

#### Command 21

````powershell
rg -n 'api/voice|voice-core|consent|MediaRecorder|type="file"|<input|remove|delete|ProductionWorkspace|iframe' src/pages/VoiceStudio.jsx src/pages/ProductionWorkspace.jsx src/main.jsx
rg -n 'audio|voice|EventSource|useEvent' src/pages/WhatsApp.jsx | Select-Object -First 55
````

#### Command 22

````powershell
Get-Content conftest.py
Get-Content backend/conftest.py -TotalCount 170
rg -n 'STORAGE|DATABASE|KEY|MODEL|DEVICE|URL' voice-core/app/config.py | ForEach-Object {$_ -replace '(: str = ).*(secret|test_key).*','$1[omitted]'}
````

#### Command 23

````powershell
Get-Command python,pytest,jscpd,scancode,bash,wsl,docker -ErrorAction SilentlyContinue | Select-Object Name,Source
py -0p
Get-ChildItem -LiteralPath backend/openvoice/checkpoints_v2/converter -File | Select-Object Name,Length
Get-ChildItem -Path backend/venv/Lib/site-packages -Filter '*openvoice*' | Select-Object Name
Get-ChildItem -Force -Name voice-core
rg -n '@.*audio|watermark|enqueue_job|idempoten|dead.letter|alembic|boto3|Minio\(|event.*table|class Rule' voice-core/app voice-core/requirements.txt
````

#### Command 24

````powershell
rg -n 'CREATE TABLE.*(event|rule|job)|idempotency|dead.letter|retry|mark_.*fail|claim_.*job|voice-note|trigger|conditions|actions' backend/db.py backend/worker.py | Select-Object -First 85
rg -n 'voice-studio|path="whatsapp"|/api/voice/clone|end-of-call-report|handle_end|X-Vapi|_require.*bridge|events\.broadcast' src/main.jsx backend/main.py | rg 'voice-studio|whatsapp|clone|end-of-call|Vapi|bridge' | Select-Object -First 51
rg -n -i 'clean.room|consent|watermark|alembic|idempot|docker|test|mock|in progress' docs/REVIEW.md docs/voice-core/ROADMAP.md docs/voice-core/SECURITY.md docs/voice-core/AUTOMATION.md | Select-Object -First 55
````

#### Command 25

````powershell
@'
from pathlib import Path
import subprocess,re,json,collections
paths=set(subprocess.check_output(["git","ls-files","-co","--exclude-standard","-z"]).decode("utf-8").split("\0"))-{""}
paths.update([".env","backend/.env","voice-core/.env.example"])
paths.update(p.as_posix() for p in Path("dist").rglob("*") if p.is_file() and p.suffix in (".js",".html"))
rx=re.compile(r"voicestudio|omnivoice|ghcr\.io/debpalash|:3900|/\.well-known/voicestudio-speech|/v1/audio/transcriptions|speech_client|k2-fsa|whisperx|(?<!\d)0\.5\.8(?!\d)|/mcp/",re.I)
print("Paths",len(paths))
for f in sorted(paths):
 p=Path(f)
 if not p.is_file() or p.stat().st_size>16000000:continue
 try:s=p.read_bytes().decode("utf-8-sig")
 except UnicodeDecodeError:continue
 if "\x00" in s:continue
 groups=collections.defaultdict(list)
 for i,line in enumerate(s.splitlines(),1):
  for term in {m.group(0).lower() for m in rx.finditer(line)}:groups[term].append(i)
 if groups:print(f,json.dumps(groups,separators=(",",":")))
'@ | .\backend\venv\Scripts\python.exe -B -
````

#### Command 26

````powershell
$py=Resolve-Path .\backend\venv\Scripts\python.exe
& $py -B -c "import importlib.util as u; print({m:bool(u.find_spec(m)) for m in ['pytest','pytest_asyncio','coverage','sqlalchemy','pydantic_settings','aiosqlite','faster_whisper','arq']})"
python -B -c "import importlib.util as u; print({m:bool(u.find_spec(m)) for m in ['pytest','pytest_asyncio','coverage','sqlalchemy','pydantic_settings','aiosqlite','faster_whisper','arq']})"
docker compose -f voice-core/docker-compose.yml config --services
docker ps --format '{{.Names}}'
````

#### Command 27

````powershell
$up='C:\Users\PC\AppData\Local\Temp\voicestudio';git -C $up rev-parse HEAD; git -C $up describe --tags --exact-match HEAD; git -C $up rev-parse --is-shallow-repository
rg -n 'AGPL|AFFERO|^#|commercial' "$up/LICENSE" "$up/LICENSING.md" | Select-Object -First 12
rg -n 'def list_models|@router.post\(|def list_voices|def get_speech_capabilities|voicestudio.speech.v1|/audio/speech|/audio/transcriptions' "$up/backend/api/routers/openai_compat.py" "$up/backend/api/routers/speech_platform.py" | Select-Object -Last 25
Get-ChildItem -LiteralPath $up -Name | Select-String 'license|copy'
````

#### Command 28

````powershell
$p='C:\Users\PC\AppData\Local\Programs\Python\Python311\python.exe'; & $p -B -c "import importlib.util as u; print({m:bool(u.find_spec(m)) for m in ['pytest','pytest_asyncio','coverage','sqlalchemy','pydantic_settings','aiosqlite','faster_whisper','arq']})"
rg -n 'tts_|StaticFiles|/audio/|audio_url|watermark|WavMark|account|delete' voice-core/app/api/v1/*.py voice-core/app/main.py
rg -n 'sendAudioAsVoice|audio_base64|require.*token|bridge.*token' wa-bridge/index.js backend/whatsapp_web.py backend/main.py | Select-Object -Last 50
rg -n 'VAPI|end-of-call|message\[|insert_call|save_call|record_call|upsert_call|events\.broadcast' backend/main.py | Select-Object -Last 33
rg -n 'watermark|message=|enable_watermark|_CONVERTER.convert' backend/cloning.py
rg -n 'CI|pytest|docker compose|run_tests.py' .github -g '*.*'
````

#### Command 29

````powershell
git submodule status
 docker ps --format '{{.Names}}'
````

#### Command 30

````powershell
Get-ChildItem -LiteralPath backend/venv/Lib/site-packages -Filter '*openvoice*.dist-info' | ForEach-Object {$m=Get-Content (Join-Path $_.FullName 'METADATA') | Select-String '^(Name|Version|License):'; $m.Line; if(Test-Path (Join-Path $_.FullName 'direct_url.json')){$v=Get-Content -Raw (Join-Path $_.FullName 'direct_url.json')|ConvertFrom-Json; $v.vcs_info.commit_id}}
Get-ChildItem backend/openvoice/checkpoints_v2/converter,backend/clones -File | ForEach-Object {'{0} {1}' -f $_.Name,$_.Length}
rg -n 'def test_|MockTransport|monkeypatch|fake|stub' backend/test_studio_integration.py | Select-Object -First 35
Get-ChildItem -Force -Name .github,voice-core/.dockerignore -ErrorAction SilentlyContinue
rg --files -g 'test*.py' -g '*.test.js' -g '!node_modules' | Measure-Object | Select-Object -ExpandProperty Count
````

#### Command 31

````powershell
@'
from pathlib import Path
import re,subprocess,collections,hashlib,difflib,ast,keyword
A=Path.cwd(); B=Path(r"C:\Users\PC\AppData\Local\Temp\voicestudio")
def paths(root,local):
 cmd=["git","-C",str(root),"ls-files","-z"]+(["-co","--exclude-standard"] if local else [])
 for name in subprocess.check_output(cmd).decode().split("\0"):
  p=Path(name)
  if p.suffix.lower() not in {".py",".js",".jsx",".ts",".tsx",".mjs",".cjs",".ps1",".sh",".cpp",".h",".rs"}:continue
  if local and not name.startswith(("voice-core/","backend/","wa-bridge/","src/")):continue
  if (root/p).is_file():yield name
word=re.compile(r"[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|[^\w\s]",re.UNICODE)
def read(root,p):return (root/p).read_text("utf-8-sig",errors="replace")
def windows(tokens):return {hash(tuple(tokens[j:j+12])) for j in range(len(tokens)-11)}
def prose(s):return set(x.strip().casefold() for x in s.splitlines() if len(x.strip())>=65 and (x.lstrip().startswith(("#","//","*","\"\"\"","'''")) or len(x.split())>=12))
def shape(s,p):
 if not p.endswith(".py"):return set()
 try:tree=ast.parse(s)
 except (SyntaxError,ValueError):return set()
 return {hash(ast.dump(n,include_attributes=False)) for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and sum(1 for _ in ast.walk(n))>=30}
db=[];inv=collections.defaultdict(list); ci=collections.defaultdict(list); fi=collections.defaultdict(list); exact={}; pairs=[]; sharedcomments=[]; sharedfunc=[]; equal=[]
for p in paths(A,True):
 s=read(A,p);w=windows(word.findall(s));i=len(db);db.append((p,w));exact.setdefault(hashlib.sha256(s.encode()).digest(),[]).append(p)
 for h in w:inv[h].append(i)
 for line in prose(s):ci[line].append(p)
 for h in shape(s,p):fi[h].append(p)
n=0
for p in paths(B,False):
 n+=1;s=read(B,p);w=windows(word.findall(s));hits=collections.Counter(i for h in w if h in inv for i in inv[h])
 for i,k in hits.items():
  if k>=5:
   q,z=db[i];pairs.append((k/len(z|w),k/min(len(z),len(w)),k,q,p))
 for q in exact.get(hashlib.sha256(s.encode()).digest(),[]):equal.append((q,p))
 for line in prose(s):
  for q in ci.get(line,[]):sharedcomments.append((q,p))
 for h in shape(s,p):
  for q in fi.get(h,[]):sharedfunc.append((q,p))
print("files",len(db),n,"exact files",equal[:20],"exact function pairs",len(sharedfunc),sharedfunc[:12],"prose lines",len(sharedcomments),collections.Counter(sharedcomments).most_common(8))
for label,rows in [("Jaccard",sorted(pairs,reverse=True)[:8]),("containment",sorted(pairs,key=lambda e:e[1],reverse=True)[:8])]:
 for j,c,k,q,p in rows:
  l,r=word.findall(read(A,q)),word.findall(read(B,p))
  match=difflib.SequenceMatcher(None,l,r,autojunk=False).find_longest_match()
  def line(root,f,t):return read(root,f)[:list(word.finditer(read(root,f)))[t].start()].count("\n")+1
  print(label,round(100*j,2),round(100*c,2),k,match.size,q,line(A,q,match.a),p,line(B,p,match.b))
'@ | .\backend\venv\Scripts\python.exe -B -W ignore -
````

#### Command 32

````powershell
@'
from pathlib import Path
import os,tempfile,sys,subprocess
repo=Path.cwd();core=repo/"voice-core"
globalpy=Path(os.environ["USERPROFILE"])/"AppData/Local/Programs/Python/Python311/python.exe"
localpy=repo/"backend/venv/Scripts/python.exe"
tests={
 "core-pytest":(globalpy,["-m","pytest","-q","--tb=line","--disable-warnings","-p","no:cacheprovider","--confcutdir="+str(core),str(core/"tests")]),
 "core-script":(globalpy,[str(core/"run_tests.py")]),
 "backend-studio":(localpy,["-m","pytest","-q","--tb=line","--disable-warnings","-p","no:cacheprovider",str(repo/"backend/test_studio_integration.py")]),
}
for name,(python,args) in tests.items():
 with tempfile.TemporaryDirectory(prefix="vf-readonly-audit-") as work:
  env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1",PYTHONIOENCODING="utf-8",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONPATH=str(core) if name.startswith("core") else str(repo),DATABASE_URL="sqlite+aiosqlite:///"+(Path(work)/"isolated.db").as_posix(),LOCAL_STORAGE_DIR=str(Path(work)/"artifacts"),SARVAM_API_KEY="",ELEVENLABS_API_KEY="",DB_PATH=str(Path(work)/"vf.db"),DATABASE_PATH=str(Path(work)/"vf.db"))
  proc=subprocess.run([str(python),"-B",*args],cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
  print("TEST",name,"EXIT",proc.returncode,flush=True);print(proc.stdout.decode("utf-8",errors="replace"),end="",flush=True)
'@ | .\backend\venv\Scripts\python.exe -B -X utf8 -
````

#### Command 33

````powershell
$up='C:\Users\PC\AppData\Local\Temp\voicestudio'; rg -n '.' "$up/LICENSE-NOTICE.md" | Select-Object -First 25
rg -n 'proprietary|license|SaaS|source|commercial' "$up/LICENSE-NOTICE.md" | Select-Object -First 18
rg -n 'whisper|agpl|watermark|sarvam|elevenlabs|chatterbox' voice-core/app/providers/tts_providers.py
rg -n 'read_audio_file|/v1/audio|watermark|enqueue_job|idempoten|dead.letter|alembic|boto3|Minio\(|event.*table|class Rule' voice-core/app
Get-Command coverage,coverage3 -ErrorAction SilentlyContinue | Select-Object Name
rg -n 'X-Bridge-Token|compare_digest|handle_incoming|handle_end|X-Vapi|check_secret|verify_webhook' backend/main.py backend/whatsapp_web.py backend/vapi*.py backend/auth.py | Select-Object -Last 23
````

#### Command 34

````powershell
$f='backend/venv/Lib/site-packages/openvoice/api.py'; rg -n 'version|enable_watermark|detect_watermark|add_watermark|WavMark|converter|def convert' $f | Select-Object -Last 30
rg -n 'version|watermark' backend/openvoice/checkpoints_v2/converter/config.json
rg -n 'message|tau|convert\(' backend/cloning.py | Select-Object -Last 15
Get-ChildItem -Path backend/venv/Lib/site-packages -Filter '*openvoice*.dist-info' | ForEach-Object {rg -n '^Name:|^Version:|^License:' (Join-Path $_.FullName 'METADATA')}
rg -n '/v1/watermark|/v1/audio|voices/\{voice_id\}|/voices/' docs/voice-core/openapi.yaml voice-core/app/api/v1
git check-ignore backend/clones/5272ed067f363a02.pt voice-core/voice_core.db voice-core/storage_data/sample_v_clone_2af8b3b8.wav
rg -n 'VOICE_PROVIDER|STT_PROVIDER|PUBLIC' .env.example | Select-Object -First 7
````

#### Command 35

````powershell
@'
from pathlib import Path
import hashlib,subprocess
lst=[s for s in subprocess.check_output(["git","ls-files","-co","--exclude-standard","-z"]).decode().split("\0") if s and (s.startswith(("voice-core/","backend/","src/","wa-bridge/","docs/")) or s in ("compose.voicestudio.yml","docker-compose.yml","start.ps1",".env.example")) and Path(s).suffix.lower() in (".py",".jsx",".js",".txt",".yml",".yaml",".md",".ps1",".example")]
for s in sorted(lst):
 if Path(s).is_file():print(hashlib.sha256(Path(s).read_bytes()).hexdigest(),s)
'@ | .\backend\venv\Scripts\python.exe -B -
````

#### Command 36

````powershell
$fs=Get-Item voice-core/app/api/v1/tts.py,voice-core/app/api/v1/voices.py,voice-core/app/storage/models.py,voice-core/app/storage/blob.py,voice-core/app/providers/tts_router.py;foreach($f in $fs){$i=0;$f.Name;Get-Content $f.FullName | ForEach-Object {$i++; "$i $_"}}
````

#### Command 37

````powershell
rg -n 'voice_core|VoiceCore|VOICE_CORE|voice-core' backend src wa-bridge/index.js -g '*.py' -g '*.jsx' -g '*.js'
rg --files voice-core -g '*.py' -g '*alembic*'
git status --short
````

#### Command 38

````powershell
$fs=Get-Item backend/automation.py;foreach($f in $fs){$i=0;Get-Content $f.FullName | ForEach-Object {$i++; "$i $_"}}
rg -n -i 'automation|enqueue_event|emit_event|publish_event|process_event|automation_rules|dead.letter|idempotency|events \(|FROM events|INSERT INTO events' backend/db.py backend/main.py backend/whatsapp.py backend/worker.py
````

#### Command 39

````powershell
$i=0;Get-Content backend/whatsapp.py | ForEach-Object {$i++;if($i -ge 483 -and $i -le 528){"$i $_"}}
rg -n 'consent_id|VoiceConsent|embedding_path|wer_score|sample_path|revoked|purged|delete_audio|tenant_id|consent_verified' voice-core/app/api/v1/voices.py voice-core/app/storage/models.py
rg -n 'application/json|FileResponse|StaticFiles|/audio/' voice-core/app
rg -n 'import .*automation|import automation|from automation|enqueue|check_and_trigger_rules|DLQ' backend -g '*.py'
rg -n 'type="file"|consent|voice-core|/v1/voices|/api/voice/clone' src/pages/VoiceStudio.jsx
rg -n 'OpenVoice|Chatterbox|AGPL' docs/LICENSES.md
````

#### Command 40

````powershell
git status --short --branch
rg -n 'VoiceCoreClient|voice_core_client|/v1/audio|/api/voice-core|/v1/voices|/v1/stt|/v1/tts' backend src voice-core/app -g '*.py' -g '*.jsx'
rg -n -i 'unreviewed|OpenVoice|Silero|commercial|license gating' docs/LICENSES.md
rg --files voice-core | Sort-Object | Select-Object -First 120
````

#### Command 41

````powershell
rg -n 'consent_|wer_score|similarity|revoked|tenant_id|voice_type|delete_audio|provider|@router' voice-core/app/api/v1/voices.py voice-core/app/api/v1/tts.py | Select-Object -Last 90
rg -n 'def connect\(|def conn\(|def get_conn|emit_event|asyncio.create_task|audio_out =|consentBlob|\.append\(|idempotency|INSERT INTO automation_dlq' backend/automation.py backend/db.py backend/whatsapp.py src/pages/VoiceStudio.jsx backend/main.py | rg 'automation\.py|def connect|consentBlob|voice-core|audio_out|emit_event|form.append' | Select-Object -First 62
rg -n 'license|permit|production' voice-core/app/config.py voice-core/app/providers -i
````

#### Command 42

````powershell
$fs=Get-Item voice-core/app/api/v1/tts.py,voice-core/app/api/v1/voices.py,voice-core/app/api/v1/stt.py,voice-core/app/api/v1/providers.py;foreach($f in $fs){$f.FullName; $n=0;Get-Content -Encoding utf8 $f.FullName | ForEach-Object {$n++; '{0} {1}' -f $n,$_}}
````

#### Command 43

````powershell
$fs=Get-Item voice-core/app/providers/tts_providers.py,voice-core/app/providers/stt_whisper.py,voice-core/app/providers/tts_router.py;foreach($f in $fs){$f.FullName; $n=0;Get-Content -Encoding utf8 $f.FullName | ForEach-Object {$n++; '{0} {1}' -f $n,$_}}
````

#### Command 44

````powershell
$fs=Get-Item voice-core/app/main.py,voice-core/app/config.py,voice-core/app/storage/models.py,voice-core/app/storage/blob.py,voice-core/app/storage/database.py,voice-core/app/workers/arq_worker.py,voice-core/app/core/audio.py;foreach($f in $fs){$f.FullName; $n=0;Get-Content -Encoding utf8 $f.FullName | ForEach-Object {$n++; '{0} {1}' -f $n,$_}}
````

#### Command 45

````powershell
$fs=Get-Item voice-core/Dockerfile,voice-core/Dockerfile.gpu,voice-core/docker-compose.yml,voice-core/requirements.txt,voice-core/pytest.ini,docs/LICENSES.md;foreach($f in $fs){$f.FullName; $n=0;Get-Content -Encoding utf8 $f.FullName | ForEach-Object {$n++; '{0} {1}' -f $n,$_}}
````

#### Command 46

````powershell
$fs=Get-Item voice-core/tests/*.py,voice-core/run_tests.py,backend/test_automation.py;foreach($f in $fs){$f.FullName; $n=0;Get-Content -Encoding utf8 $f.FullName | ForEach-Object {$n++; '{0} {1}' -f $n,$_}}
````

#### Command 47

````powershell
$fs=Get-Item backend/automation.py,backend/voice_core_client.py;foreach($f in $fs){$f.FullName; $n=0;Get-Content -Encoding utf8 $f.FullName | ForEach-Object {$n++; '{0} {1}' -f $n,$_}}
````

#### Command 48

````powershell
docker ps --format '{{.Names}} {{.Image}}'
docker image ls --format '{{.Repository}}:{{.Tag}}' | Select-String -Pattern 'voice-core|voice_core'
Get-ChildItem -Name voice-core/alembic/versions,voice-core/alembic,voice-core -ErrorAction SilentlyContinue | Select-String 'alembic|env.py|00|conftest|docker|test|cover'
rg -n 'create_table|stock_voice_mappings|bulk_insert|op\.|async_engine|DATABASE_URL' voice-core/alembic -g '*.py' | Select-Object -First 28
rg -n 'docker|coverage|ENABLE|RUN_LIVE_TESTS' voice-core/pytest.ini voice-core/Dockerfile.gpu voice-core/requirements.txt
Get-Content voice-core/app/config.py | Select-Object -Skip 62 -First 26
rg -n 'write|open\(|makedirs|mkdir|subprocess|test_real_faster|drop_all' voice-core/tests
& 'C:\Users\PC\AppData\Local\Programs\Python\Python311\python.exe' -B -c "import importlib.util as u; print({m:bool(u.find_spec(m)) for m in ['coverage','pytest_cov','pytest_asyncio','faster_whisper']})"
````

#### Command 49

````powershell
$sourcePath=(Resolve-Path voice-core).Path
docker run --rm --pull=never --network none --read-only --tmpfs /tmp --mount "type=bind,source=$sourcePath,target=/audit,readonly" --workdir /tmp -e PYTHONPATH=/audit -e PYTHONDONTWRITEBYTECODE=1 -e APP_ENV=test -e RUN_LIVE_TESTS=0 -e HF_HUB_OFFLINE=1 -e DATABASE_URL=sqlite+aiosqlite:////tmp/audit_test.db -e LOCAL_STORAGE_DIR=/tmp/audio -e COVERAGE_FILE=/tmp/.coverage --entrypoint python voice-core-voice-core-api:latest -B -m pytest -o addopts= -p no:cacheprovider -q --tb=line --disable-warnings --cov=/audit/app --cov-report=term --confcutdir=/audit/tests /audit/tests/test_voice_core.py
````

#### Command 50

````powershell
@'
from pathlib import Path
import re,subprocess,collections,hashlib,difflib,ast,keyword
A=Path.cwd(); B=Path(r"C:\Users\PC\AppData\Local\Temp\voicestudio")
def paths(root,local):
 cmd=["git","-C",str(root),"ls-files","-z"]+(["-co","--exclude-standard"] if local else [])
 for name in subprocess.check_output(cmd).decode().split("\0"):
  p=Path(name)
  if p.suffix.lower() not in {".py",".js",".jsx",".ts",".tsx",".mjs",".cjs",".ps1",".sh",".cpp",".h",".rs"}:continue
  if local and not name.startswith(("voice-core/","backend/","wa-bridge/","src/")):continue
  if (root/p).is_file():yield name
word=re.compile(r"[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|[^\w\s]",re.UNICODE)
def read(root,p):return (root/p).read_text("utf-8-sig",errors="replace")
def windows(tokens):return {hash(tuple(tokens[j:j+12])) for j in range(len(tokens)-11)}
def prose(s):return set(x.strip().casefold() for x in s.splitlines() if len(x.strip())>=65 and (x.lstrip().startswith(("#","//","*","\"\"\"","'''")) or len(x.split())>=12))
def shape(s,p):
 if not p.endswith(".py"):return set()
 try:tree=ast.parse(s)
 except (SyntaxError,ValueError):return set()
 return {hash(ast.dump(n,include_attributes=False)) for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and sum(1 for _ in ast.walk(n))>=30}
db=[];inv=collections.defaultdict(list); ci=collections.defaultdict(list); fi=collections.defaultdict(list); exact={}; pairs=[]; sharedcomments=[]; sharedfunc=[]; equal=[]
for p in paths(A,True):
 s=read(A,p);w=windows(word.findall(s));i=len(db);db.append((p,w));exact.setdefault(hashlib.sha256(s.encode()).digest(),[]).append(p)
 for h in w:inv[h].append(i)
 for line in prose(s):ci[line].append(p)
 for h in shape(s,p):fi[h].append(p)
n=0
for p in paths(B,False):
 n+=1;s=read(B,p);w=windows(word.findall(s));hits=collections.Counter(i for h in w if h in inv for i in inv[h])
 for i,k in hits.items():
  if k>=5:
   q,z=db[i];pairs.append((k/(len(z)+len(w)-k),k/min(len(z),len(w)),k,q,p))
 for q in exact.get(hashlib.sha256(s.encode()).digest(),[]):equal.append((q,p))
 for line in prose(s):
  for q in ci.get(line,[]):sharedcomments.append((q,p))
 for h in shape(s,p):
  for q in fi.get(h,[]):sharedfunc.append((q,p))
print("files",len(db),n,"exact files",equal[:20],"exact function pairs",len(sharedfunc),sharedfunc[:12],"prose lines",len(sharedcomments),collections.Counter(sharedcomments).most_common(8))
for label,rows in [("Jaccard",sorted(pairs,reverse=True)[:8]),("containment",sorted(pairs,key=lambda e:e[1],reverse=True)[:8])]:
 for j,c,k,q,p in rows:
  l,r=word.findall(read(A,q)),word.findall(read(B,p))
  match=difflib.SequenceMatcher(None,l,r,autojunk=False).find_longest_match()
  def line(root,f,t):return read(root,f)[:list(word.finditer(read(root,f)))[t].start()].count("\n")+1
  print(label,round(100*j,2),round(100*c,2),k,match.size,q,line(A,q,match.a),p,line(B,p,match.b))
'@ | .\backend\venv\Scripts\python.exe -B -W ignore -
````

#### Command 51

````powershell
@'
from pathlib import Path
import subprocess,re,json,collections
paths=set(subprocess.check_output(["git","ls-files","-co","--exclude-standard","-z"]).decode("utf-8").split("\0"))-{""}
paths.update([".env","backend/.env","voice-core/.env.example"])
paths.update(p.as_posix() for p in Path("dist").rglob("*") if p.is_file() and p.suffix in (".js",".html"))
rx=re.compile(r"voicestudio|omnivoice|ghcr\.io/debpalash|:3900|/\.well-known/voicestudio-speech|/v1/audio/transcriptions|speech_client|k2-fsa|whisperx|(?<!\d)0\.5\.8(?!\d)|/mcp/",re.I)
print("Paths",len(paths))
for f in sorted(paths):
 p=Path(f)
 if not p.is_file() or p.stat().st_size>16000000:continue
 try:s=p.read_bytes().decode("utf-8-sig")
 except UnicodeDecodeError:continue
 if "\x00" in s:continue
 groups=collections.defaultdict(list)
 for i,line in enumerate(s.splitlines(),1):
  for term in {m.group(0).lower() for m in rx.finditer(line)}:groups[term].append(i)
 if groups:print(f,json.dumps(groups,separators=(",",":")))
'@ | .\backend\venv\Scripts\python.exe -B -
````

#### Command 52

````powershell
rg -n '^(def|async def)|pytest|DROP|TRUNCATE|upgrade|subprocess|psycopg' voice-core/test_postgres_migrations.py
rg -n 'CREATE TABLE|def connect|def _connect|row_factory' backend/db.py | Select-Object -First 15
rg -n 'alembic|stock_voice|STOCK|initial|test_|voice core' voice-core/alembic/versions
rg -n 'MIME|voice.OUTPUT_MIME|audio_base64|send_voice\(' backend/whatsapp.py backend/whatsapp_web.py backend/voice.py | Select-Object -First 28
rg -n 'voice|consent|register|mock' docs/REVIEW.md | Select-Object -First 18
rg -n '^\s*(async )?def test_|__main__' backend/test_automation.py
````

#### Command 53

````powershell
docker exec voice-core-api python -B -c "import urllib.request as u,json; b='http://127.0.0.1:8200'; print('health',json.load(u.urlopen(b+'/health',timeout=4))); print('routes', sorted(json.load(u.urlopen(b+'/openapi.json',timeout=4))['paths']))"
docker exec voice-core-postgres psql -X -U voiceflow -d voice_core -At -c "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
docker compose -f voice-core/docker-compose.yml config --services
docker ps -a --filter 'name=voice-core' --format '{{.Names}} {{.Status}}'
rg -n 'volume|build|COPY|faster|torch|arq|pip ' voice-core/Dockerfile voice-core/Dockerfile.gpu voice-core/requirements.txt
````

#### Command 54

````powershell
rg -n 'async def|raise|retry|audio_url|resp|send_voice|send_text|conditions|if field|INSERT|ON CONFLICT' backend/automation.py | Select-Object -Last 35
rg -n 'wer_score|audio_hash|torch|watermark|version' backend/cloning.py backend/openvoice/checkpoints_v2/converter/config.json voice-core/app/api/v1/voices.py voice-core/app/core/audio.py
rg -n -i 'license|chatterbox|unreviewed' --glob '!*.md' --glob '!*.lock' --glob '!package-lock.json' voice-core/app voice-core/Dockerfile.gpu .github scripts | Select-Object -First 20
rg -n 'name: |license: |speech: |websocket|remote' docs/LICENSES.md | Select-Object -First 3
rg -n 'types|state|logs|security|provider|request' voice-core/test_postgres_migrations.py | Select-Object -First 7
````

#### Command 55

````powershell
$sourcePath=(Resolve-Path voice-core).Path
docker run --rm --pull=never --network none --read-only --tmpfs /tmp --mount "type=bind,source=$sourcePath,target=/audit,readonly" --workdir /tmp -e PYTHONPATH=/audit -e PYTHONDONTWRITEBYTECODE=1 -e APP_ENV=test -e RUN_LIVE_TESTS=0 -e HF_HUB_OFFLINE=1 -e DATABASE_URL=sqlite+aiosqlite:////tmp/audit_test.db -e LOCAL_STORAGE_DIR=/tmp/audio -e COVERAGE_FILE=/tmp/.coverage --entrypoint python voice-core-voice-core-api:latest -B /audit/run_tests.py
````

#### Command 56

````powershell
$up='C:\Users\PC\AppData\Local\Temp\voicestudio'
$p='C:\Users\PC\AppData\Local\Programs\VoiceStudio'
if(Test-Path "$p\VoiceStudio.exe"){(Get-Item "$p\VoiceStudio.exe").VersionInfo | Select-Object ProductVersion}
& .\backend\venv\Scripts\python.exe -B -c "from pathlib import Path;import hashlib; a=Path(r'$up');b=Path(r'$p')/'resources';files=['backend/api/routers/openai_compat.py','backend/api/routers/speech_platform.py','backend/main.py']; print([(f,(a/f).read_text('utf-8')==(b/f).read_text('utf-8')) for f in files])"
rg -n 'CHATS|/api/studio/status|/api/studio/desktop|workspaceUrl|iframe|/workflows|/clone|/calls|href|/integrations' src/pages/ProductionWorkspace.jsx
rg -n '_OPEN_PATHS|/api/events|action|X-Bridge|require_|ARTIFACT|NOCASE' backend/main.py | rg '65[0-9]:|64[0-9]:|186[0-9]:|events'
rg -n 'consent_blob|consentBlob|consentRecord|form.append|type="file"|onChange=.*Consent|<CloneYourVoice' src/pages/VoiceStudio.jsx
rg -n '^ *(@router|if |return|with |await|class |async def)' voice-core/app/workers/arq_worker.py
````

#### Command 57

````powershell
rg -n 'getenv.*PROVIDER|EDGE_MODEL|edge_tts|def handle|end-of-call-report|db\..*call|events\.broadcast\("call_update"' backend/voice.py backend/main.py
rg -n '.' docs/LICENSES.md src/pages/ProductionWorkspace.jsx | Select-Object -First 48
rg -n 'studio|Workspace|profile' backend/provider_registry.py src/pages/VoiceStudio.jsx | Select-String 'provider_registry.py:6|provider_registry.py:7|VoiceStudio.jsx:43:|VoiceStudio.jsx:665:|VoiceStudio.jsx:689:|VoiceStudio.jsx:690:'
rg -n 'test_|def ' backend/test_automation.py
git rev-parse HEAD
Test-Path -LiteralPath docs/INTEGRATION_AUDIT.md
````

#### Command 58

````powershell
$up=Join-Path ([IO.Path]::GetTempPath()) 'voicestudio'
rg -n 'revision|down_revision|branch_labels|depends_on|def upgrade|create_table' voice-core/alembic/versions/0002_add_consent_id_and_is_mock.py "$up/backend/migrations/versions/0006_strip_object_object_instruct.py" "$up/backend/migrations/versions/0015_voice_sync_prep.py"
rg -n '@router\.(get|post).*audio|voicestudio.speech.v1|well-known' "$up/backend/api/routers/speech_platform.py" "$up/backend/api/routers/openai_compat.py" | Select-Object -First 25
rg -n '^(def|async def) test_|MonkeyPatch|MockTransport|skip' voice-core/tests/test_live_integration.py
````

#### Command 59

````powershell
@'
from pathlib import Path
import os,tempfile,sys,subprocess
repo=Path.cwd();core=repo/"voice-core"
globalpy=Path(os.environ["USERPROFILE"])/"AppData/Local/Programs/Python/Python311/python.exe"
localpy=repo/"backend/venv/Scripts/python.exe"
tests={
 "backend-automation":(globalpy,["-m","pytest","-q","--tb=line","--disable-warnings","-p","no:cacheprovider",str(repo/"backend/test_automation.py")]),
}
for name,(python,args) in tests.items():
 with tempfile.TemporaryDirectory(prefix="vf-readonly-audit-") as work:
  env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1",PYTHONIOENCODING="utf-8",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONPATH=str(core) if name.startswith("core") else os.pathsep.join([str(repo/"backend"),str(repo),str(repo/"backend/venv/Lib/site-packages")]),DATABASE_URL="sqlite+aiosqlite:///"+(Path(work)/"isolated.db").as_posix(),LOCAL_STORAGE_DIR=str(Path(work)/"artifacts"),SARVAM_API_KEY="",ELEVENLABS_API_KEY="",DB_PATH=str(Path(work)/"vf.db"),DATABASE_PATH=str(Path(work)/"vf.db"))
  proc=subprocess.run([str(python),"-B",*args],cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
  print("TEST",name,"EXIT",proc.returncode,flush=True);print(proc.stdout.decode("utf-8",errors="replace"),end="",flush=True)
'@ | .\backend\venv\Scripts\python.exe -B -X utf8 -
````

#### Command 60

````powershell
$up='C:\Users\PC\AppData\Local\Temp\voicestudio'
rg -n 'branch_labels|depends_on|def upgrade' "$up/backend/migrations/versions/0006_strip_object_object_instruct.py" "$up/backend/migrations/versions/0015_voice_sync_prep.py"
rg -n '@router\.(get|post).*audio|voicestudio.speech.v1|well-known' "$up/backend/api/routers/speech_platform.py" "$up/backend/api/routers/openai_compat.py" | Select-Object -First 25
rg -n '.' docs/LICENSES.md compose.voicestudio.yml
rg -n '^(def|async def) test_' voice-core/tests/test_voice_core.py | Select-Object -Last 8
````

#### Command 61

````powershell
@'
import subprocess,collections
from pathlib import Path
up=Path(r"C:\Users\PC\AppData\Local\Temp\voicestudio"); root=Path.cwd()
def take(d,local):
    out=collections.defaultdict(list)
    cmd=["git","-C",str(d),"ls-files","-z"]+(["-co","--exclude-standard"] if local else [])
    for p in set(subprocess.check_output(cmd).decode().split("\0")):
        if Path(p).suffix.lower() not in {".py",".js",".jsx",".ts",".tsx",".mjs",".cjs",".ps1",".sh",".cpp",".h",".rs"} or local and not p.startswith(("voice-core/","backend/","wa-bridge/","src/")) or not (d/p).is_file():continue
        for i,line in enumerate((d/p).read_text("utf-8-sig",errors="replace").splitlines(),1):
            t=line.strip().casefold()
            if len(t)>=65 and (t.startswith(("#","//","*",'"""',"'''")) or len(t.split())>=12):
                out[t].append((p,i))
    return out
a=take(root,True);b=take(up,False)
for t in sorted(a.keys() & b.keys()):
    print(ascii(t[:100]),a[t][0],b[t][0])
'@ | .\backend\venv\Scripts\python.exe -B -
````

#### Command 62

````powershell
rg --files --hidden --no-ignore -g '.env*' -g '!**/.git/**' -g '!**/node_modules/**' -g '!**/venv/**' -g '!**/.venv/**'
rg -n 'api/voice/clone|api/voice/preview|delete.*clone|consent' src/pages/VoiceStudio.jsx backend/main.py | Select-Object -First 31
rg -n 'get_default_agent|agent =|agent_id|brain.transcribe|brain.*reply|OUTPUT_MIME' backend/whatsapp.py | Select-Object -Last 25
rg -n 'watermark|consent|purge' docs/voice-core/SECURITY.md
rg -n 'embedding|se_extractor|torch.save|ToneColorConverter|checkpoints_v2' backend/cloning.py
````

#### Command 63

````powershell
@'
from pathlib import Path
import os,tempfile,sys,subprocess
repo=Path.cwd();core=repo/"voice-core"
globalpy=Path(os.environ["USERPROFILE"])/"AppData/Local/Programs/Python/Python311/python.exe"
localpy=repo/"backend/venv/Scripts/python.exe"
tests={
 "backend-automation":(globalpy,["-m","pytest","-p","pytest_asyncio.plugin","-q","--tb=line","--disable-warnings","-p","no:cacheprovider",str(repo/"backend/test_automation.py")]),
}
for name,(python,args) in tests.items():
 with tempfile.TemporaryDirectory(prefix="vf-readonly-audit-") as work:
  env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1",PYTHONIOENCODING="utf-8",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONPATH=str(core) if name.startswith("core") else os.pathsep.join([str(repo/"backend"),str(repo),str(repo/"backend/venv/Lib/site-packages")]),DATABASE_URL="sqlite+aiosqlite:///"+(Path(work)/"isolated.db").as_posix(),LOCAL_STORAGE_DIR=str(Path(work)/"artifacts"),SARVAM_API_KEY="",ELEVENLABS_API_KEY="",DB_PATH=str(Path(work)/"vf.db"),DATABASE_PATH=str(Path(work)/"vf.db"))
  env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]="1"
  proc=subprocess.run([str(python),"-B",*args],cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=80)
  print("TEST",name,"EXIT",proc.returncode,flush=True);print(proc.stdout.decode("utf-8",errors="replace"),end="",flush=True)
'@ | .\backend\venv\Scripts\python.exe -B -X utf8 -
````

#### Command 64

````powershell
@'
from pathlib import Path
import hashlib,subprocess
def digest(parts):
    h=hashlib.sha256()
    for p in sorted(parts):
        h.update(p.encode()+b"\0"+hashlib.sha256(Path(p).read_bytes()).digest())
    return h.hexdigest()
files=[p for p in set(subprocess.check_output(["git","ls-files","-co","--exclude-standard","-z"]).decode().split("\0")) if p and Path(p).is_file() and p.startswith(("voice-core/","backend/","wa-bridge/","src/")) and Path(p).suffix in {".py",".jsx",".js",".mjs",".cjs",".ts",".tsx",".ps1",".sh",".cpp",".h",".rs"}]
print("Source fingerprint",len(files),digest(files))
'@ | .\backend\venv\Scripts\python.exe -B -
rg -n '^(VOICESTUDIO|#.*VoiceStudio|#.*voiceStudio|#.*voicestudio)' .env.example
rg -n 'add_column|create_table|drop_table' voice-core/alembic/versions
rg -n 'def test_|async def test_' voice-core/test_postgres_migrations.py
rg -n '^async def.*(run|test)|^def.*(run|test)|init_db|fake_|mock' voice-core/run_tests.py | Select-Object -First 15
````

#### Command 65

````powershell
@'
from pathlib import Path
import re
p=Path("docs/INTEGRATION_AUDIT.md")
s=p.read_text("utf-8")
assert all(t in s for t in ["## Verdict","## Table A","## Table B","## AGPL","## Gaps","## Verified","## Test execution","## Command ledger","23 passed","1 failed","781","ALL 6 TEST SUITES PASSED","5 passed, 5 warnings","stock_voice_mappings","NOT VERIFIED"])
assert len(re.findall(r"^\| B[1-9]\.",s,re.M))==9
assert len(re.findall(r"^#### Command [0-9]+$",s,re.M))==65
print(p, p.stat().st_size, "bytes; 9 matrix items; 65 commands; required sections and test outputs present")
'@ | .\backend\venv\Scripts\python.exe -B -
git status --short -- docs/INTEGRATION_AUDIT.md
````

</details>

<details>
<summary>Web lookups for source and licence verification</summary>

The following are browser tool inputs, including repeated opens and alternate paths. A requested URL alone does not establish a finding. Supporting primary sources are linked in the licence table. No browser session or external account was modified.

````text
open https://github.com/debpalash/VoiceStudio
open https://raw.githubusercontent.com/myshell-ai/OpenVoice/main/LICENSE
open https://huggingface.co/myshell-ai/OpenVoiceV2/raw/main/README.md
open https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/LICENSE
open https://raw.githubusercontent.com/OpenNMT/CTranslate2/master/LICENSE
open https://raw.githubusercontent.com/snakers4/silero-vad/master/LICENSE
open https://huggingface.co/ResembleAI/chatterbox/raw/main/README.md
open https://raw.githubusercontent.com/resemble-ai/chatterbox/master/LICENSE
open https://raw.githubusercontent.com/myshell-ai/OpenVoice/main/README.md
open https://www.sarvam.ai/terms-of-service
open https://www.sarvam.ai/privacy-policy
open https://elevenlabs.io/terms-of-use
open https://raw.githubusercontent.com/rany2/edge-tts/master/LICENSE
open https://www.microsoft.com/en-us/edge/features/read-aloud
open https://raw.githubusercontent.com/snakers4/silero-vad/master/LICENSE
open https://huggingface.co/ResembleAI/chatterbox/raw/main/README.md
open https://raw.githubusercontent.com/resemble-ai/chatterbox/master/LICENSE
open https://raw.githubusercontent.com/debpalash/VoiceStudio/v0.5.8/LICENSE
open https://raw.githubusercontent.com/debpalash/VoiceStudio/v0.5.8/LICENSE.md
open https://www.sarvam.ai/terms-of-service
open https://www.sarvam.ai/privacy-policy
open https://elevenlabs.io/terms-of-use
open https://help.elevenlabs.io/hc/en-us/articles/13313564601361-Can-I-publish-the-content-I-generate-on-the-platform
open https://www.microsoft.com/en-us/servicesagreement
search Sarvam AI terms of service enterprise API data India residency sarvam.ai terms
search ElevenLabs terms of use paid plan commercial use enterprise API data site:elevenlabs.io
search site:microsoft.com Edge read aloud use terms API commercial azure speech edge-tts LGPL official
search Chatterbox multilingual ResembleAI model model card license MIT Silero VAD license
find https://www.sarvam.ai/terms-of-service | commercial
find https://www.sarvam.ai/privacy-policy | outside India
find https://elevenlabs.io/terms-of-use | commercial
````

</details>
