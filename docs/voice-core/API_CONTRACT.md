# voice-core REST API Contract Specification

## 1. Authentication & Common Headers

All requests to `voice-core` occur over internal TLS and must supply the following headers:

| Header Name | Type | Description | Mandatory | Example |
| :--- | :--- | :--- | :--- | :--- |
| `Authorization` | String | Bearer service key for machine-to-machine authentication. | Yes | `Bearer vc_live_99f2e308b4...` |
| `X-Tenant-ID` | UUID | Identifier of the tenant owning the resource or request. | Yes | `a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11` |
| `X-Idempotency-Key` | String | Unique UUID per client operation for safe retries without side-effects. | Conditional | `7c4b083b-9685-48fa-bb61-a87f54c99021` |
| `X-Correlation-ID` | String | Distributed tracing ID passed across Asterisk, wa-bridge, and backend. | Yes | `corr_01HZX87PQRS45` |

---

## 2. Standardized Error Response Model

Errors follow the RFC 7807 problem details specification:

```json
{
  "type": "https://api.voiceflow.ai/errors/CONSENT_NOT_VERIFIED",
  "title": "Consent Verification Failed",
  "status": 403,
  "detail": "Target voice clone has not completed acoustic consent validation or consent was revoked.",
  "instance": "/v1/tts",
  "code": "VOICE_CONSENT_INVALID",
  "correlation_id": "corr_01HZX87PQRS45",
  "timestamp": "2026-11-22T08:45:00Z"
}
```

### HTTP Status Code Taxonomy
- `200 OK`: Synchronous request succeeded.
- `201 Created`: Resource (voice profile, consent record) successfully created.
- `202 Accepted`: Long-running job accepted (e.g. voice cloning, model fine-tune).
- `400 Bad Request`: Malformed JSON or invalid audio format (sample rate, channels).
- `401 Unauthorized`: Missing or invalid `Authorization` header.
- `403 Forbidden`: Tenant mismatch or unconsented voice clone usage.
- `404 Not Found`: Voice ID or Job ID does not exist for tenant.
- `409 Conflict`: Concurrency conflict or duplicate idempotency key with mismatching payload.
- `422 Unprocessable Entity`: Audio validation failed (insufficient speech length, SNR too low).
- `429 Too Many Requests`: Tenant rate limit exceeded (leaky bucket response).
- `502 Bad Gateway`: Upstream model engine failure with circuit open.
- `503 Service Unavailable`: Local GPU worker overloaded or undergoing warm-up.

---

## 3. Endpoints

### 3.1 `POST /v1/stt` — Speech-to-Text Transcription
Transcribes streaming or single-shot audio into text with Indic language detection.

- **Content-Type**: `multipart/form-data` or `application/json` (base64 audio)
- **Rate Limit**: 120 req/min per tenant.
- **Latency Target**: p95 < 450ms for 5-second audio.

#### Request Schema (Multipart)
- `file`: Binary audio (`audio/ogg`, `audio/wav`, `audio/mp3`, `audio/webm`).
- `language`: String (`"hi"`, `"en"`, `"mr"`, `"ta"`, `"auto"` — default `"auto"`).
- `temperature`: Float (default `0.0`).
- `prompt`: String (optional domain vocabulary hints, e.g. `"Kirana, UPI, Thali, Invoice"`).
- `provider`: String (`"faster-whisper"` | `"sarvam"` | `"auto"` — default `"auto"`).

#### Response Schema (JSON `200 OK`)
```json
{
  "text": "नमस्ते भैया मुझे 2 किलो चीनी और दाल चाहिए",
  "language": "hi",
  "language_probability": 0.984,
  "duration_seconds": 3.42,
  "provider_used": "faster-whisper",
  "latency_ms": 312,
  "words": [
    {"word": "नमस्ते", "start": 0.12, "end": 0.65, "probability": 0.99},
    {"word": "भैया", "start": 0.68, "end": 1.05, "probability": 0.97}
  ]
}
```

---

### 3.2 `POST /v1/tts` — Text-to-Speech Synthesis
Synthesizes text into high-naturalness speech using default catalog voices or owner-cloned voices.

- **Content-Type**: `application/json`
- **Accept**: `audio/mpeg`, `audio/wav`, `audio/ogg; codecs=opus`
- **Rate Limit**: 60 req/min per tenant.

#### Request Schema
```json
{
  "text": "जी आपकी अपॉइंटमेंट कल शाम 5 बजे के लिए बुक कर दी गई है।",
  "voice_id": "v_clone_88291a9f",
  "language": "hi",
  "speed": 1.05,
  "pitch": 0.0,
  "format": "ogg_opus",
  "sample_rate": 24000,
  "watermark": true,
  "provider_preference": ["chatterbox", "sarvam", "elevenlabs"]
}
```

#### Response
- Binary audio stream with HTTP headers:
  - `Content-Type: audio/ogg; codecs=opus`
  - `X-VoiceCore-Latency-Ms: 420`
  - `X-VoiceCore-Provider: chatterbox`
  - `X-VoiceCore-Watermarked: true`

---

### 3.3 `POST /v1/voices/clone` — Initiate Voice Clone
Enqueues voice cloning from a reference recording and mandatory consent speech sample.

- **Content-Type**: `multipart/form-data`
- **Response**: `202 Accepted`

#### Request Parameters
- `name`: String (e.g. `"Ramesh Ji - Store Owner"`).
- `audio_sample`: Audio file (15s to 60s of clean speech, WAV/MP3/M4A).
- `consent_audio`: Audio file where owner speaks exact statutory declaration.
- `consent_text`: Literal declaration text matching the spoken declaration.
- `target_language`: String (`"hi-IN"`, `"en-IN"`).

#### Response Schema (`202 Accepted`)
```json
{
  "job_id": "job_cln_01JAX892N",
  "voice_id": "v_clone_88291a9f",
  "status": "processing",
  "check_url": "/v1/jobs/job_cln_01JAX892N",
  "created_at": "2026-11-22T08:45:00Z"
}
```

---

### 3.4 `GET /v1/voices` & `GET /v1/voices/{voice_id}`
Retrieves registered voice profiles, consent status, and capabilities.

#### Response Schema (`200 OK`)
```json
{
  "voices": [
    {
      "voice_id": "v_clone_88291a9f",
      "tenant_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
      "name": "Ramesh Ji - Store Owner",
      "type": "cloned",
      "status": "ready",
      "consent_verified": true,
      "consent_timestamp": "2026-11-20T11:24:10Z",
      "languages": ["hi", "en"],
      "provider_model": "chatterbox_v2",
      "created_at": "2026-11-20T11:22:00Z"
    }
  ]
}
```

---

### 3.5 `DELETE /v1/voices/{voice_id}` — Revoke Consent & Purge Voice
Immediately revokes consent, deletes `.pt` embeddings, and removes reference audio files from S3.

- **Response**: `200 OK`
```json
{
  "voice_id": "v_clone_88291a9f",
  "status": "purged",
  "embeddings_deleted": true,
  "consent_revoked_at": "2026-11-22T08:46:12Z",
  "audit_event_id": "evt_aud_9981240"
}
```

---

### 3.6 `GET /v1/providers` — Engine Status & Circuit Breakers
Returns live availability, active circuit breakers, and latency percentiles.

```json
{
  "providers": {
    "stt": [
      {"name": "faster-whisper", "type": "self_hosted", "status": "HEALTHY", "circuit": "CLOSED", "latency_p50_ms": 280},
      {"name": "sarvam_saaras", "type": "managed_api", "status": "HEALTHY", "circuit": "CLOSED", "latency_p50_ms": 420}
    ],
    "tts": [
      {"name": "chatterbox", "type": "self_hosted", "status": "HEALTHY", "circuit": "CLOSED", "latency_p50_ms": 410},
      {"name": "sarvam_bulbul", "type": "managed_api", "status": "HEALTHY", "circuit": "CLOSED", "latency_p50_ms": 520},
      {"name": "elevenlabs", "type": "managed_api", "status": "STANDBY", "circuit": "CLOSED", "latency_p50_ms": 890}
    ]
  }
}
```

---

### 3.7 `GET /health` — Liveness & Readiness Probe
Returns orchestrator and worker readiness for Kubernetes / Docker health checks.

```json
{
  "status": "UP",
  "version": "1.0.0",
  "gpu_available": true,
  "gpu_memory_used_mb": 4200,
  "gpu_memory_total_mb": 16384,
  "redis_connected": true,
  "db_connected": true
}
```

