# Model and Provider License Audit Register

> **Policy**: In accordance with the VoiceFlow AI governance policy, no speech synthesis, recognition, or cloning engine is permitted in production without a recorded human license review. Any engine with `Status: unreviewed` will fail the automated CI/CD production gating check.

---

## 1. Engine & Model Inventory

| Component / Provider | Engine Role | Repository / Model Source | Stated License | Production Audit Status | Commercial SaaS Permitted | Audit Notes & Restrictions |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **OmniVoice 0.2.1** | Local voice cloning and previews | [Upstream](https://github.com/k2-fsa/OmniVoice) · [Model card](https://huggingface.co/k2-fsa/OmniVoice#license) | Code Apache-2.0, pretrained weights CC-BY-NC | **PROHIBITED in production (non-commercial)** | **NO (PROHIBITED in production)** | Development preview only: weights non-commercial; production use requires a commercial licence from the rights holders or our own weights; the architecture code is Apache-2.0. Unreachable and blocked in production (`APP_ENV=production` / `ENV=production`). |
| **Hugging Face Transformers 5.3.0** | Dev-only dependency for OmniVoice (`requirements-omnivoice.txt`) | [huggingface/transformers](https://github.com/huggingface/transformers) | Apache-2.0 | **DEV-ONLY** | **N/A (excluded from prod image)** | Installed only in dev venv via `backend/requirements-omnivoice.txt`; absent from `backend/requirements.txt` and production `backend/Dockerfile`. |
| **OpenVoice V1 / V2** | Voice Cloning | [myshell-ai/OpenVoice](https://github.com/myshell-ai/OpenVoice) | MIT License | **REVIEWED (PASS)** | **YES** | Official GitHub repository LICENSE file is MIT (reviewed 2026-11-01). Permissive commercial use granted by MyShell.ai. Model checkpoints in v2 released under MIT terms. |
| **faster-whisper** | Speech-to-Text (STT) | [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT License | **REVIEWED (PASS)** | **YES** | Built on CTranslate2. Open-source, permissive MIT license (reviewed 2026-11-01). Commercial self-hosted deployment on GPU/CPU permitted without royalties. Base OpenAI Whisper weights licensed under MIT. |
| **CTranslate2** | Inference Engine | [OpenNMT/CTranslate2](https://github.com/OpenNMT/CTranslate2) | MIT License | **REVIEWED (PASS)** | **YES** | Fast inference engine for Transformer models. Permissive commercial use (MIT, reviewed 2026-11-01). |
| **Sarvam AI (Saaras & Bulbul)** | Managed STT & TTS | [Sarvam AI Platform](https://www.sarvam.ai/) | Commercial Terms of Service | **UNREVIEWED (owner: me)** | **PENDING REVIEW** | Managed Indian cloud API. Enterprise commercial terms pending owner legal review. Model weights proprietary to Sarvam AI. |
| **ElevenLabs** | TTS Fallback | [ElevenLabs Enterprise API](https://elevenlabs.io/) | Commercial Terms of Service | **UNREVIEWED (owner: me)** | **PENDING REVIEW** | Managed cloud API. Multi-tenant commercial terms pending owner legal review. |
| **Silero VAD** | Voice Activity Detection | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) | MIT License | **NOT CURRENTLY USED IN CODEBASE** | **N/A** | Repository check confirmed zero imports of Silero VAD in active codebase (legacy notes in cloning.py state VAD runs offline without Silero downloads). MIT license available if imported. |
| **Chatterbox Multilingual** | Self-Hosted TTS & Cloning | Model Card Repository | MIT (Model Card label) | **UNREVIEWED** | **PENDING AUDIT** | Must verify whether underlying base pretraining weights contain non-commercial clauses (e.g., LLaMA or academic CC-BY-NC pre-weights). |
| **Microsoft Edge TTS (Legacy)** | Legacy Speech Synthesis | Undocumented Browser Endpoint | Reverse-Engineered / Proprietary | **REJECTED (FAIL)** | **NO (PROHIBITED)** | No commercial license or SLA. Barred from production defaults. |

---

## 2. VoiceStudio AGPL-3.0 Separation Audit

- **VoiceStudio (debpalash/VoiceStudio)**: Licensed under AGPL-3.0.
- **Audit Findings**:
  - VoiceStudio is an external tool. No VoiceStudio code is bundled or copied into voice-core.
  - All `voice-core` modules (`app/api`, `app/providers`, `app/storage`) are independent implementations utilizing standard FastAPI, SQLAlchemy, faster-whisper, and PyTorch libraries.
  - Integration with any desktop studio tooling occurs strictly through external out-of-process REST/HTTP boundaries or standalone local executables.

