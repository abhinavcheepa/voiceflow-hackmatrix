# VoiceStudio in VoiceFlow

Open **Voice Studio → Production workspace** in the VoiceFlow dashboard. The tool picker opens the official VoiceStudio 0.5.8 editor. A new-tab link is available for a larger workspace and for installations that restrict embedding. **Open desktop studio** opens the Windows application on the dashboard host. [Upstream release and source](https://github.com/debpalash/VoiceStudio/releases/tag/v0.5.8)

## Feature inventory

| Feature | Where to use it | What it does |
| --- | --- | --- |
| Agent speech | Model Engine → TTS → VoiceStudio speech | Uses the studio's active speech engine for VoiceFlow web calls, voice previews and WhatsApp audio replies. |
| Agent transcription | Model Engine → STT → VoiceStudio transcription | Routes call audio and incoming WhatsApp voice notes to the studio's active recognizer. |
| Voice library | Voice Studio → Agent voice | Audition and select the engine default or a saved studio profile. VoiceFlow stores this selection separately from its other providers. |
| Voice cloning and multilingual speech | Production workspace → Voice cloning and speech | Generate and export speech, including from a reference recording with permission. Language coverage, cloning and speaking styles depend on the installed engine. |
| Voice design | Voice design | Describe a voice, audition generated takes and save a profile with a compatible engine. |
| Profiles and discovery | Saved voices, Voice gallery | Organize speakers, browse voices, preview samples and reuse saved profiles. |
| Transcription and captions | Transcription | Transcribe recordings, review timestamps and export text or timed subtitles. |
| Desktop dictation | Open desktop studio | Capture live speech with a global shortcut and insert text in another application. Requires a microphone and OS permissions. |
| Dubbing and translation | Video dubbing | Transcribe the source, identify speakers, edit translated segments, assign voices, adjust timing and export the result. |
| Speaker diarization and vocal isolation | Video dubbing, Audio tools | Identify speaker turns and separate vocals from backing audio with the corresponding models. |
| Audio processing | Audio tools | Provides voice conversion, sound effects and watermark embedding/detection through the studio's installed tools. |
| Pronunciation | Pronunciation | Maintain pronunciations and glossary entries for recurring names and terms. |
| Stories | Stories | Write multi-speaker scenes, cast voices and render dialogue. |
| Audiobooks | Audiobooks | Prepare long-form text, assign narration, render chapters and export audio. |
| Projects | Projects | Manage production work, media and portable project bundles. |
| Batch processing | Batch queue | Submit multiple generation jobs and track progress or failures. |
| Automation | Workflows | Build and run reusable production recipes. File watching uses the host's access to the chosen folder. |
| Studio calls | Calls | Configure studio call workflows, transports and actions. Twilio calling requires the operator's phone account and credentials. |
| Developer integrations | Integrations, Workspace settings | Connect clients via the studio's CLI, MCP, streaming endpoints and OpenAI-compatible speech API. |
| Engines and compute | Model manager | Choose speech, recognition and other supported engines, download weights and inspect device support. Windows can use CPU or supported acceleration. |
| Operations | Workspace settings | Manage media, storage, exports, network, sharing, credentials, permissions, appearance and diagnostics. Desktop updates and global shortcuts use the native app. |

Studio production projects belong to the connected VoiceStudio instance. Selecting an engine in VoiceFlow is an explicit step in **Model Engine**. In **Agent voice**, select a saved profile to use it across VoiceFlow audio replies. Hosted phone providers retain their own voice configuration. [Studio features and engines](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/docs/feature-catalog.md) · [Speech API implementation](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/backend/api/routers/openai_compat.py)

## Local installation and verification

The Windows installation uses KittenTTS for English speech and Faster-Whisper base for multilingual transcription on CPU. VoiceFlow's adapters generated an English MP3 and transcribed it back to the original sentence on this installation. For Hindi speech or reference-voice cloning, select a compatible engine and install its weights in **Model manager**. The default OmniVoice model asks the operator to review its model terms. [Studio engine catalog](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/docs/feature-catalog.md)

The browser runs a first-use wizard for each new browser profile. It checks the system and installed models, offers privacy settings, and opens the editor when you choose **Enter studio**.

All 18 tool-picker destinations opened in the embedded editor during browser verification. Both Model Engine switches, selecting a voice, generating audio through VoiceFlow's preview endpoint, and recognizing that audio were exercised with the installed studio and an isolated VoiceFlow database. Full-length dubbing, audiobook renders, outbound phone calls and every optional model were outside the live smoke test.

## Running the integration

**Windows desktop.** Install the official desktop release, complete its local runtime setup and choose models in the studio. The VoiceFlow Windows launcher starts an installed VoiceStudio in the background. VoiceFlow discovers its port from the desktop record, with a fallback of `http://127.0.0.1:3900`. A nonstandard executable location can be specified with `VOICESTUDIO_DESKTOP_EXE`. [Windows setup](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/docs/install/windows.md)

**Docker.** For a Compose deployment, set a dedicated `VOICESTUDIO_API_KEY` in the root `.env`, then run the following from the VoiceFlow project directory. The overlay uses the pinned image and a separate persistent volume for VoiceStudio data. Open the studio in its own tab to enter the studio credential when requested.

```sh
docker compose -f docker-compose.yml -f compose.voicestudio.yml up -d
```

**Remote dashboard.** Configure `VOICESTUDIO_URL` on the VoiceFlow backend with the studio service URL and `VOICESTUDIO_PUBLIC_URL` with the browser-accessible studio origin. Use HTTPS for remote access. A server credential in `VOICESTUDIO_API_KEY` authenticates VoiceFlow's backend requests. The browser editor uses VoiceStudio's own authentication. [Docker and server configuration](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/docs/install/docker.md)

Optional engines download weights on demand. Some require separate model terms, specific hardware or provider credentials. Language coverage varies by engine. Cloud accounts, paid services and outbound calls require their own setup. The upstream application is distributed under its published license. [Upstream license](https://github.com/debpalash/VoiceStudio/blob/v0.5.8/LICENSE)
