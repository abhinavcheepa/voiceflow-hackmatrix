# Known Issues

## 1. `voice-core` MinIO Configuration vs. Local-Disk Consent & Voice Storage

*Recorded during Phase 0 study (`feature/indic-tts-scratch`; `voice-core` is intentionally out of scope for this branch and left untouched).*

### What the Code Does Today
- **`voice-core/docker-compose.yml`:** Provisions a `minio` service (`:9000` / `:9001`) and injects `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, and `S3_BUCKET` into both `voice-core-api` and `voice-core-worker`.
- **`voice-core/app/config.py`:** Validates S3/MinIO environment settings at startup (`validate_environment_safety`), rejecting unset S3 credentials, `minioadmin` defaults, and `-test` buckets in `APP_ENV=production`.
- **`voice-core/app/storage/blob.py`:** Implements `save_audio_file()`, `read_audio_file()`, and `delete_audio_file()` exclusively against the local filesystem directory `settings.LOCAL_STORAGE_DIR` (default `./storage_data`). No `boto3`/MinIO object-storage client is wired.
- **`voice-core/app/api/v1/voices.py` & `voice-core/app/api/v1/omnivoice.py`:** Call `save_audio_file()` / write directly under `LOCAL_STORAGE_DIR` for sample WAVs, spoken consent WAVs, generated TTS caches, and `.pt` prompts, storing the local container path in PostgreSQL (`voices.embedding_path`, `voice_consents.phrase_audio_path`, `audio_assets.path`).

### Risk
- Consent recordings (`VoiceConsent.phrase_audio_path`), enrolled voice reference samples (`AudioAsset`), and cloned prompts sit on ephemeral container-local disk (`LOCAL_STORAGE_DIR`) rather than durable object storage (MinIO/S3).
- Container rebuilds, multi-replica scaling, or unmounted `LOCAL_STORAGE_DIR` volumes result in dangling DB paths (`voices` / `voice_consents` records pointing to missing local files) and unrecoverable loss of consent evidence or accidental persistence across container snapshots if backups are taken carelessly.
- IndicVoice voices enrolled and persisted through `voice-core` inherit the same `LOCAL_STORAGE_DIR` local-disk versus MinIO durability risk (`voice-core/app/storage/blob.py` remains untouched here).

