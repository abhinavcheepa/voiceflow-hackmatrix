# Model and Provider License Audit Register

> **Policy**: In accordance with the VoiceFlow AI governance policy, no speech synthesis, recognition, or cloning engine is permitted in production without a recorded human license review. Any engine with `Status: unreviewed` will fail the automated CI/CD production gating check.

---

## 1. Engine & Model Inventory

| Component / Provider | Engine Role | Repository / Model Source | Stated License | Production Audit Status | Commercial SaaS Permitted | Audit Notes & Restrictions |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **OpenVoice V1 / V2** | Voice Cloning | [myshell-ai/OpenVoice](https://github.com/myshell-ai/OpenVoice) | MIT License | **REVIEWED (PASS)** | **YES** | Official GitHub repository LICENSE file is MIT. Permissive commercial use granted by MyShell.ai. Model checkpoints in v2 released under MIT terms. |
| **faster-whisper** | Speech-to-Text (STT) | [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT License | **REVIEWED (PASS)** | **YES** | Built on CTranslate2. Open-source, permissive MIT license. Commercial self-hosted deployment on GPU/CPU permitted without royalties. |
| **CTranslate2** | Inference Engine | [OpenNMT/CTranslate2](https://github.com/OpenNMT/CTranslate2) | MIT License | **REVIEWED (PASS)** | **YES** | Fast inference engine for Transformer models. Permissive commercial use. |
| **Sarvam AI (Saaras & Bulbul)** | Managed STT & TTS | [Sarvam AI Platform](https://www.sarvam.ai/) | Commercial API Terms | **REVIEWED (PASS)** | **YES** | Managed Indian cloud API. Data processed inside Indian territory. Permitted subject to standard API subscription terms. |
| **ElevenLabs** | TTS Fallback | [ElevenLabs Enterprise API](https://elevenlabs.io/) | Commercial API Terms | **REVIEWED (PASS)** | **YES** | Permitted for enterprise multi-tenant commercial generation under paid subscription tier. |
| **Silero VAD** | Voice Activity Detection | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) | MIT License | **REVIEWED (PASS)** | **YES** | Permissive commercial use. |
| **Chatterbox Multilingual** | Self-Hosted TTS & Cloning | Model Card Repository | MIT (Model Card label) | **UNREVIEWED** | **PENDING AUDIT** | Must verify whether underlying base pretraining weights contain non-commercial clauses (e.g., LLaMA or academic CC-BY-NC pre-weights). |
| **Microsoft Edge TTS (Legacy)** | Legacy Speech Synthesis | Undocumented Browser Endpoint | Reverse-Engineered / Proprietary | **REJECTED (FAIL)** | **NO (PROHIBITED)** | No commercial license or SLA. Must not be used in production. |

---

## 2. AGPL-3.0 Anti-Contamination Verification

- **VoiceStudio (debpalash/VoiceStudio)**: Licensed under AGPL-3.0.
- **Audit Findings**:
  - Zero lines of code, modules, or abstractions from VoiceStudio have been copied, embedded, or linked into `voice-core` or `backend/`.
  - All `voice-core` implementations (`app/api`, `app/providers`, `app/storage`) are clean-room implementations utilizing standard FastAPI, SQLAlchemy, faster-whisper, and PyTorch libraries.
  - Integration with any desktop studio tooling occurs strictly through external out-of-process REST/HTTP boundaries or standalone local executables.

