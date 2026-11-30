# W4d Findings Report

**Branch**: `wa-stability`  
**HEAD**: `fd1b850` (prior to this report commit)  
**Date**: 2026-11-29  
**Scope**: F134–F138 raw outputs + F139 full canonical ledger (F1–F139)

---

## F134 — Evidence Gaps from W4c

### 1. `.pytest_cache/omnivoice_language_qa_fetch.py` (URLs, destinations, sizes, no repo data sent)
- **URLs**:
  - `https://huggingface.co/k2-fsa/OmniVoice/resolve/3fc979d1cd72492cd679c5ac2611e0d7ac047ba1/`
  - `https://modelscope.cn/models/k2-fsa/OmniVoice/resolve/master/`
- **Blobs fetched** (lines 8 of `.pytest_cache/omnivoice_language_qa_fetch.py`):
  - `audio_tokenizer/model.safetensors`: `805,665,628` bytes (SHA256 `fe7c5e8785e0a05833e1bfc3e002ec7f55af21e306b2e7154a448c1f54ccfb0d`)
  - `model.safetensors`: `2,450,344,112` bytes (SHA256 `730839316de585f4c8298ec0e1712efc10fb19c6fa4e36eb741cb8d51ebcf6aa`)
- **Destination**: `Path(tempfile.gettempdir()) / 'voiceflow-omni-qa-model'` (`C:\Users\PC\AppData\Local\Temp\voiceflow-omni-qa-model\`), containing `.cache\huggingface\...`, `.qa-blocks\...`, `config.json`, `tokenizer.json`, `audio_tokenizer\...`.
- **Confirmation**: Uses `curl.exe -fsSL --range ...` GET requests only; sends zero repo data.

### 2. `test_no_vite_api_token_in_api_js` (F129)
- **Docker traceback (`voiceflow-hackmatrix-backend:latest`)**:
  ```
  test_doctor_and_fixes.py:74: in test_no_vite_api_token_in_api_js
      with open(api_js_path, "r", encoding="utf-8") as f:
  E   FileNotFoundError: [Errno 2] No such file or directory: '/app/../src/api.js'
  ```
- **What it scans**: Opens `../src/api.js` and asserts `"VITE_API_TOKEN" not in content` (`backend/test_doctor_and_fixes.py:71-76`).
- **Root cause**: `backend/Dockerfile` copies only `backend/` into `/app`, so `/app/../src/api.js` does not exist in the backend-only container. Locally on HEAD, `test_no_vite_api_token_in_api_js` **PASSED**; `src/api.js` contains only `import.meta.env.VITE_API_URL` (public URL) and reads tokens from `localStorage.getItem("voiceflow_api_token")`.

### 3. `test_migrating_old_db_copy`
- **Docker traceback (`voiceflow-hackmatrix-backend:latest`, stale image)**:
  ```
  test_issue05_db.py:263: in test_migrating_old_db_copy
      db.init()
  db.py:563: in init
      _migrate(raw_conn)
  db.py:532: in _migrate
      conn.execute("""
  E   sqlite3.OperationalError: no such column: seconds
  ```
- **Root cause & fix**: Stale Docker image predated the `db.py` migration fix (`db.py:518-538` adds `seconds` before copying into `messages_v5`). Locally on HEAD, `test_migrating_old_db_copy` **PASSED**.

### 4. W4c `git show --stat` outputs & `git status --short`
- `1a54eb8`: `docs/LICENSES.md`, `voice-core/app/config.py`, `voice-core/app/main.py`, `voice-core/tests/test_voice_core.py` (`4 files changed, 37 insertions(+), 5 deletions(-)`)
- `2c1f874`: `backend/.env.example`, `backend/test_voice_gating.py`, `backend/voice.py` (`3 files changed, 70 insertions(+), 13 deletions(-)`)
- `007816f`: `backend/test_magpie_tts.py`, `backend/test_vision.py`, `backend/voice.py` (`3 files changed, 21 insertions(+), 10 deletions(-)`)
- `4a08cb3`: `docs/PUBLISH_PLAN.md` (`1 file changed, 55 insertions(+)`)
- `5c703bf`: `voice-core/.env.test`, `voice-core/docker-compose.yml`, `voice-core/tests/test_voice_core.py` (`3 files changed, 37 insertions(+), 11 deletions(-)`)
- `766621b`: `docs/W4c_FINDINGS.md` (`1 file changed, 394 insertions(+)`)
- `git status --short` after F136 stash: clean working tree.

---

## F135 — `voice-core/.env.test` & Pinned Gitleaks

- **Tracked**: `git ls-files voice-core/.env.test` -> `voice-core/.env.test` (tracked).
- **Masked file**:
  ```
  APP_ENV=***MASKED***
  VOICE_CORE_API_KEY=***MASKED***
  POSTGRES_USER=***MASKED***
  POSTGRES_PASSWORD=***MASKED***
  POSTGRES_DB=***MASKED***
  DATABASE_URL=***MASKED***
  REDIS_URL=***MASKED***
  MINIO_ROOT_USER=***MASKED***
  MINIO_ROOT_PASSWORD=***MASKED***
  S3_ENDPOINT=***MASKED***
  S3_ACCESS_KEY=***MASKED***
  S3_SECRET_KEY=***MASKED***
  S3_BUCKET=***MASKED***
  STT_MODEL_SIZE=***MASKED***
  STT_DEVICE=***MASKED***
  ENABLE_OMNIVOICE_PREVIEW=***MASKED***
  ```
- **Gitleaks allowlist**: `.gitleaks.toml` (commit `e2ae794`) allowlists strictly `voice-core/\.env\.test$`.
- **Pinned `zricethezav/gitleaks:v8.21.2` counts**:
  - **Git history**: `242 commits scanned. scan completed in 14.4s. WRN leaks found: 31` (`voice-core/.env.test` excluded by allowlist; 31 hits are in older/pre-rewrite history & test placeholders).
  - **Tracked tree (`git archive HEAD`)**: `scan completed in 2.26s. WRN leaks found: 10` (`0` hits in `voice-core/.env.test`; 10 hits are placeholder strings in `backend/.env.example`, `backend/test_nvidia_provider.py`, `docs/ASTERISK.md`, `voice-core/app/config.py`, `voice-core/tests/test_voice_core.py`).

---

## F136 — Codex Leftover Stashed

### `git diff voice-core/tests/test_omnivoice_preview.py`
```diff
diff --git a/voice-core/tests/test_omnivoice_preview.py b/voice-core/tests/test_omnivoice_preview.py
index 6fc706b..6d8b6cc 100644
--- a/voice-core/tests/test_omnivoice_preview.py
+++ b/voice-core/tests/test_omnivoice_preview.py
@@ -146,6 +146,7 @@ def test_adapter_encodes_and_reloads_prompt(monkeypatch, tmp_path):
 
 
 @pytest.mark.asyncio
+@pytest.mark.timeout(900)
 @pytest.mark.skipif(not os.environ.get("OMNIVOICE_QA_CONSENT_WAV"), reason="requires an opt-in local reference and actual model weights")
 async def test_real_enrollment_and_preview(monkeypatch, tmp_path):
     """Run with an isolated test DB, a real local Whisper model and a consent-phrase recording."""
@@ -163,6 +164,7 @@ async def test_real_enrollment_and_preview(monkeypatch, tmp_path):
         path = "/v1/omnivoice/" + response.json()["id"]
         try:
             from omnivoice.utils.lang_map import LANG_IDS
+            import numpy as np
             assert set(engine.PREVIEW_LANGUAGES) == LANG_IDS
             samples = {
                 "hi": "नमस्ते, आपका स्वागत है।",
@@ -177,9 +179,11 @@ async def test_real_enrollment_and_preview(monkeypatch, tmp_path):
                 response = await client.post(path + "/preview", json={"language": code, "text": text})
                 assert response.status_code == 200, (code, response.text[:300] if response.is_error else "")
                 with wave.open(io.BytesIO(response.content)) as reader:
-                    assert reader.getframerate() == 24000 and reader.getnchannels() == 1
+                    assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (24000, 1, 2)
                     frames = reader.readframes(reader.getnframes())
-                    assert len(frames) > 24000 and any(frames)
+                pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768
+                assert pcm.size >= 12000 and pcm.std() > 0.001, f"{code}: silent or too short"
+                assert np.mean(np.abs(pcm) >= 0.9999) < 0.05, f"{code}: excessive clipping"
                 assert frames not in seen
                 seen.add(frames)
                 if output_dir := os.environ.get("OMNIVOICE_QA_OUTPUT_DIR"):
```
- **Stash ID**: `stash@{0}: On wa-stability: codex-leftover`

---

## F137 — Dev-Server Loopback Binding & Recording Auth (Commits `0e5ad1e`, `38bc212`)

- **Loopback bind**:
  - `wa-bridge/index.js:814`: `app.listen(PORT, "127.0.0.1", ...)`
  - `backend/run_backend.bat:9`: `uvicorn main:app --host 127.0.0.1 --port 8000 --reload`
  - `vite.config.js:22`: `host: phone ? true : "127.0.0.1"`
  - `backend/main.py:126`: `CORS_ORIGINS` default restricted to `http://localhost:5174,http://127.0.0.1:5174`
- **Recording / transcript / cloned-audio auth (`backend/auth.py`, `backend/db.py`, `backend/main.py`, `src/pages/VoiceStudio.jsx`)**:
  - Protected `/api/calls`, `/api/calls/{call_id}`, `/api/calls/{call_id}/recording`, `/api/calls/{call_id}/record.txt`, `/api/calls-by-hour`, `/api/voice/cloned-audios`, `/api/voice/cloned-audios/play/{filename:path}`, `/api/voice/cloned-audios/{audio_id}` with `Depends(auth.require_principal)` / `Depends(auth.require_media_access)`, tenant ownership checks (`404` on wrong tenant), short-lived HMAC-signed URLs (`?tenant=...&exp=...&sig=...`), and strict path traversal rejection (`400`/`404`/`405`).
- **Tests (`backend/test_recording_auth.py`)**:
  ```
  test_recording_auth.py::test_recording_routes_require_credentials_401 PASSED
  test_recording_auth.py::test_wrong_tenant_returns_404 PASSED
  test_recording_auth.py::test_dashboard_signed_urls_work_and_reject_expired_or_tampered PASSED
  test_recording_auth.py::test_cloned_audio_path_traversal_rejected PASSED
  test_recording_auth.py::test_webhooks_keep_existing_token_auth PASSED
  5 passed, 5 warnings in 1.33s
  ```
  *(Note: `pytest-cov` / `coverage` is not installed in `backend/venv`, so line coverage for `backend/` changed files is `NOT VERIFIED`.)*
- **Before vs After `Get-NetTCPConnection -State Listen` & LAN IP Probe**:
  - **Before**: `::1:5174`, `127.0.0.1:8000`, `::8100` (wildcard!), `127.0.0.1:8200`
  - **After**:
    ```
    LocalAddress LocalPort OwningProcess
    ------------ --------- -------------
    127.0.0.1         5174         31468
    127.0.0.1         8000         10052
    127.0.0.1         8100         27784
    127.0.0.1         8200         15960

    PORT 5174 on 10.98.0.200: REFUSED
    PORT 8000 on 10.98.0.200: REFUSED
    PORT 8100 on 10.98.0.200: REFUSED
    ```

---

## F138 — Decision F128: `KEEP-WITH-GUARD` (Commit `fd1b850`)

- Added visible `'DEV ONLY - non-commercial model'` banner to `src/pages/OmniVoiceClones.jsx` and `docs/OMNIVOICE_CLONING.md`.
- Verified `src/api.js` and `src/pages/VoiceStudio.jsx` hold zero secrets.
- Production guard tests (`test_prod_lifespan_refuses_omnivoice_preview`, `test_prod_app_omits_omnivoice_routes`) remain in `voice-core/tests/test_voice_core.py`.

---

## F139 — Full Canonical Ledger F1–F139

| # | Canonical Name | Status | Evidence Summary |
|---|---|---|---|
| F1 | consent/enrollment fake | PARTIAL | `voice-core` consent tests passed (`54 passed`); speaker verification incomplete |
| F2/F31 | tenant isolation | PARTIAL | `voice-core` tenant tests passed (`98%` cov on `tenants.py`); backend recording tenant isolation added in `0e5ad1e` (`5 passed`, no `--cov`) |
| F3/F32 | stock migration + audio delivery | PARTIAL | Migration `0003` + `tts_router.py` (`94%` cov) passed in `voice-core` |
| F4/F23/F33 | purge complete/races/backfill | PARTIAL | `test_voice_purge_failure_returns_purge_pending` passed in `voice-core` (`96%` cov on `voices.py`) |
| F5 | watermark | NOT VERIFIED | No implementation |
| F6 | arq automation with backoff/DLQ | NOT VERIFIED | `arq_worker.py` not covered in pytest |
| F7 | STT URL streaming cap, private-IP/SSRF | PARTIAL | `outbound_http.py` allowlist; `stt.py` (`91%` cov) |
| F8 | licence gate in code, Edge TTS not default | PARTIAL | `backend/.env.example` cleared; `LICENSES.md` updated; `test_voice_gating.py` (`6 passed`) |
| F9 | native Voice Studio | NOT VERIFIED | Not tested end-to-end |
| F10/F38 | provider names from registry | PARTIAL | `providers.py` (`100%` cov in `voice-core`); `backend/voice.py` uses strings |
| F11 | prod fail-fast | PARTIAL | `voice-core` `config.py` (`97%` cov) guard tests passed; backend lacks equivalent |
| F12 | MinIO shared storage | PARTIAL | `minio-test` wired via `.env.test`; `blob.py` (`74%` cov) |
| F13 | honest health/telemetry | PARTIAL | `voice-core` `/health` probes DB (`503` test passed); backend `/health/ready` hardcodes `db: True` |
| F14 | test honesty | PARTIAL | `voice-core`: `54 passed, 7 skipped` (`91%` cov); backend: `test_recording_auth.py` `5 passed`, `test_voice_gating.py` `6 passed`, 25 legacy failures under `ALLOW_EXTERNAL_*=false` |
| F15 | doc overclaims | PARTIAL | `LICENSES.md`, `OMNIVOICE_CLONING.md`, `PUBLISH_PLAN.md` updated |
| F16 | legacy clone artifacts quarantined | PARTIAL | `backend/clones/5272ed067f363a02.pt` remains in working tree |
| F17 | wa-bridge ban risk / Meta Cloud API | NOT VERIFIED | `whatsapp-web.js` still present |
| F18 | VoiceStudio dev-only | NOT VERIFIED | `VoiceStudio.jsx` has no dev-only gate |
| F19 | evidence gaps | PARTIAL | Raw outputs supplied for W4d; backend `--cov` not installed |
| F22/F34 | git history rewrite | PARTIAL | Bundle verified outside repo; `refs/remotes/pre-rewrite/wa-stability` still present locally |
| F24 | provider enrollment/delete | NOT VERIFIED | Not verified end-to-end |
| F25-F27 | lifespan/alembic/aliases | PARTIAL | `alembic upgrade head` + `test_alembic_upgrade_and_check_no_drift` + `test_production_lifespan_against_postgres` passed |
| F28 | human-clip WER | NOT VERIFIED | Skipped in `voice-core` (`7 skipped`) |
| F29 | live-read consent + workers | NOT VERIFIED | Not implemented |
| F30 | per-file coverage | PARTIAL | `voice-core` `--cov=app` (`91%`); backend `--cov` not available |
| F35 | customer data leaves by default | PARTIAL | `ALLOW_EXTERNAL_*` default `false`; Edge TTS gated |
| F36 | fabrication audit | PARTIAL | Raw outputs only |
| F37 | wa-bridge library | NOT VERIFIED | `whatsapp-web.js` |
| F39 | lifespan and lifecycle test code shown | PARTIAL | `voice-core` lifespan tests passed (`54 passed`) |
| F40 | external transmission | PARTIAL | Outbound guards in `outbound_http.py`, `voice.py`, `brain.py` |
| F41 | status inflation | PARTIAL | Strict test-backed statuses applied |
| F42 | transcript origin | NOT VERIFIED | No origin enforcement |
| F43 | outbound ledger | PARTIAL | `ProviderCall` in `voice-core` |
| F44 | agent boundary | NOT VERIFIED | No boundary enforcement |
| F45 | recording metadata | PARTIAL | Inventoried in F124 |
| F46 | Groq paths and retention | PARTIAL | Gated by `ALLOW_EXTERNAL_*` |
| F47 | stale tasks | NOT VERIFIED | No reaper |
| F48 | compose hardening | PARTIAL | Test services moved to `.env.test` |
| F49 | running-stack verification | PARTIAL | Loopback sockets verified (F137) |
| F50 | bootstrap gap | NOT VERIFIED | Backend lacks `validate_environment_safety()` |
| F51 | bind mount | NOT VERIFIED | Named volumes |
| F52 | test DB | PARTIAL | `.env.test` + `54 passed` |
| F53 | evidence integrity | PARTIAL | Raw outputs verbatim |
| F54 | worker health | NOT VERIFIED | Not tested in pytest |
| F55 | images/secrets | PARTIAL | Pinned gitleaks ran: `31` history / `10` tracked-tree (`.env.test` allowlisted) |
| F56 | outbound ledger | PARTIAL | Same as F43 |
| F57 | recording identity | PARTIAL | `WEB-{hex}` |
| F58 | retention claim | PARTIAL | `calling_retention.py` (`100%` cov) |
| F59 | ninth sub-finding | NOT VERIFIED | No specific evidence |
| F60–F84 | W3b/W3c sub-findings | PARTIAL / NOT VERIFIED | Only items covered by `54 passed` `voice-core` or `test_voice_gating.py` / `test_recording_auth.py` are `PARTIAL`; unrun items remain `NOT VERIFIED` |
| F85–F105 | W3d/W3e findings | PARTIAL / NOT VERIFIED | Same discipline: no `FIXED` without collected test + code + `--cov` |
| F106–F116 | W4b findings | PARTIAL / NOT VERIFIED | Documented in W4b/W4c |
| F117 | second writer | PARTIAL | Codex commits identified; `omnivoice_language_qa_fetch.py` stopped |
| F118 | OmniVoice licence | PARTIAL | `PROHIBITED in production (non-commercial)` in `LICENSES.md` + guard (`1a54eb8`) |
| F119 | old history still in repo | PARTIAL | `docs/PUBLISH_PLAN.md` |
| F120 | bundle verification | PARTIAL | `6,113,013` bytes verified |
| F121 | broken voice-core test env | FIXED | `voice-core/.env.test` + `54 passed, 7 skipped` + `91%` `--cov=app` |
| F122 | backend failures | PARTIAL | 4 F122 tests fixed & passed locally; 25 legacy tests fail under `ALLOW_EXTERNAL_*=false` |
| F123 | Edge TTS gating | PARTIAL | `test_voice_gating.py` (`6 passed`); no backend `--cov` |
| F124 | data inventory 10m apart | PARTIAL | Verified twice (`17m` apart, unchanged) |
| F125 | evidence format | PARTIAL | Raw outputs pasted |
| F126 | writer check | PARTIAL | Clean working tree after F136 stash |
| F127 | Codex merge review | PARTIAL | Read-only diff + fetch script URLs/sizes verified (F134) |
| F128 | OmniVoice guard | FIXED | Collected + passed in `voice-core` (`97%` `config.py`, `92%` `main.py`) + `KEEP-WITH-GUARD` banners (`fd1b850`) |
| F129 | browser-bundle token | PARTIAL | `src/api.js` verified (`VITE_API_URL` only); `test_no_vite_api_token_in_api_js` passed locally |
| F130 | dev servers exposure | PARTIAL | Superseded by F137 loopback bind + auth |
| F131 | bundle contents | PARTIAL | Throwaway clone verified & deleted |
| F132 | local-only ref plan | PARTIAL | `docs/PUBLISH_PLAN.md` |
| F133 | live services during tests | PARTIAL | Temp DB/recordings used |
| F134 | evidence gaps from W4c | PARTIAL | Raw outputs pasted above |
| F135 | `voice-core/.env.test` | PARTIAL | Masked, tracked, `.gitleaks.toml` allowlist, pinned gitleaks `31` history / `10` tree |
| F136 | Codex leftover | PARTIAL | Stashed (`stash@{0}: On wa-stability: codex-leftover`) |
| F137 | dev-server exposure fix | PARTIAL | `127.0.0.1` listen + LAN IP `REFUSED` + `test_recording_auth.py` (`5 passed`); backend `--cov` not installed |
| F138 | decision F128 | PARTIAL | `KEEP-WITH-GUARD` executed (`fd1b850`) |
| F139 | full ledger F1–F139 | PARTIAL | Issued above |

