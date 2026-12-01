# OmniVoice cloning in VoiceFlow

> **DEV ONLY - non-commercial model**: OmniVoice pretrained weights are licensed under **CC-BY-NC** (non-commercial): weights non-commercial; production use requires a commercial licence from the rights holders or our own weights; the architecture code is Apache-2.0. Production startup refuses `ENABLE_OMNIVOICE_PREVIEW=true` and OmniVoice routes are unmounted (`404`) when `APP_ENV=production` or `ENV=production`.

Open **Voice Studio → OmniVoice cloning** in the owner dashboard. Choose Hindi or English, read the displayed phrase aloud for 3–12 seconds, or upload your own recording of it. Give the voice a name and select **Create preview voice**. Choose a preview language, enter up to 240 characters, and select **Preview**. **Delete** revokes consent and removes the reference and encoded prompt from the service.

The same saved voice can preview any of the 646 language IDs in OmniVoice 0.2.1. Search by language name or code and enter the text in that language. Changing the selector controls speech generation and leaves your text intact. The API and dashboard use the same catalog, derived from the pinned SDK language map. [Upstream language table](https://github.com/k2-fsa/OmniVoice/blob/5ba967c4d5b0f08244ae856b033eea583d1e4517/docs/languages.md)

## Where the engine connects

```mermaid
flowchart TD
    UI["Owner dashboard"] --> API["VoiceFlow backend"]
    WA["WhatsApp bridge"] --> API
    WEB["Browser call"] --> API
    TEL["Asterisk / Vapi events"] --> API
    API --> AG["Agent instructions, documents, LLM and tools"]
    AG --> SQL["SQLite business data"]
    API --> OLD["Legacy speech and optional external VoiceStudio"]
    API --> CORE["voice-core, scoped by tenant API key"]
    CORE --> SPEECH["Existing STT and customer TTS providers"]
    UI -. "OmniVoice cloning tab" .-> API
    CORE -. "Local Whisper checks the recorded phrase" .-> OMNI["Local OmniVoice model"]
    OMNI -. "Encode the same recording" .-> FILES["Private consent WAV and reusable prompt"]
    CORE -. "Voice, consent, hash and deletion record" .-> PG["PostgreSQL"]
    FILES -. "Load approved prompt" .-> OMNI
    OMNI -. "Generate WAV on request" .-> CORE
    CORE -. "Private preview via backend" .-> UI
```

The dotted paths implement non-commercial previews. The model runs on the voice-core API host. Enrollment uses the spoken declaration as its only reference. The recognizer must match the selected phrase; case and punctuation are normalized. This checks the words spoken and does not establish a person's identity or liveness. The prompt and reference stay in private file storage. Preview responses carry `Cache-Control: no-store`. Generic customer TTS rejects these voices and the normal agent voice list omits them.

## Development setup

Use a dedicated non-commercial voice-core development instance. The optional CPU image includes PyTorch, torchaudio and the upstream Python package. The first model load needs access to Hugging Face and disk space for the checkpoint and tokenizer.

1. Configure the usual development PostgreSQL, Redis and MinIO credentials for the voice-core Compose project. Set a strong service bootstrap `VOICE_CORE_API_KEY` and a real multilingual `STT_MODEL_SIZE` such as `small`, with `STT_DEVICE=cpu`. Use separate ports or stop another instance if it already owns the published ports.
2. From `voice-core/`, run the command below. The API runs migrations, stores voice artifacts in the `preview_audio` volume and caches downloaded models in `preview_models`.

   ```sh
   docker compose -f docker-compose.yml -f docker-compose.omnivoice.yml up --build -d voice-core-api
   ```

3. Use a tenant key provisioned in this development database. To create a new one, run the following command in the same directory and store its one-time output privately.

   ```sh
   docker compose -f docker-compose.yml -f docker-compose.omnivoice.yml exec voice-core-api python -m app.cli create-tenant --name "Preview owner"
   ```

4. Configure the dashboard backend with its own `API_TOKEN`, the reachable `VOICE_CORE_URL` (normally `http://127.0.0.1:8200` for a host backend) and the **tenant key** as its `VOICE_CORE_API_KEY`. Restart the development backend and open `/app/voice-studio?tab=omnivoice`. Microphone recording needs localhost or HTTPS. Audio file upload also works.

For native development, use a separate Python environment, FFmpeg, CPU PyTorch and torchaudio 2.8.0, then install `requirements.txt` and `requirements-omnivoice.txt` together. Set `APP_ENV=development` and `ENABLE_OMNIVOICE_PREVIEW=true` on voice-core. `OMNIVOICE_MODEL` accepts a local checkpoint directory with its tokenizer. The default is `k2-fsa/OmniVoice`. `OMNIVOICE_DEVICE` defaults to `cpu`.

## Reproduce the multilingual audio test

From `voice-core/`, use the optional OmniVoice runtime, `APP_ENV=test`, an isolated test database and a test `VOICE_CORE_API_KEY`. Set `STT_MODEL_SIZE` to a real local multilingual Whisper model and `OMNIVOICE_MODEL` to the downloaded OmniVoice checkpoint directory. Set `OMNIVOICE_QA_CONSENT_WAV` to a 3–12 second WAV containing the displayed English declaration. To keep the generated WAVs, set `OMNIVOICE_QA_OUTPUT_DIR` to an empty output directory.

```sh
python -m pytest -q tests/test_omnivoice_preview.py::test_real_enrollment_and_preview
```

The test enrolls one voice, requests six previews through the API, checks the PCM format, duration, signal variation and clipping, then deletes the enrolled voice. The six prompts cover Hindi, Bengali, Tamil, Marathi, Spanish and Bhojpuri. A separate test exercises all 646 language IDs with a model stub. Pronunciation and speaker similarity require a listening assessment.

## License

The upstream code uses Apache-2.0. The published pretrained checkpoint uses CC-BY-NC. Production requests to create or synthesize an OmniVoice clone are blocked even if the preview flag is set. An existing clone can still be deleted when the flag is off. [Official model card](https://huggingface.co/k2-fsa/OmniVoice#license) · [Upstream repository](https://github.com/k2-fsa/OmniVoice)
