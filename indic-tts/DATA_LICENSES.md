# IndicVoice Data, Codec & Evaluation Model Licences Ledger

> **Policy (Hard Rule 3):** Only datasets, codecs, and auxiliary evaluation models with a verified commercial-permissive licence may enter the production training or inference path. Any asset whose licence cannot be verified with high confidence is marked **`UNVERIFIED`** and excluded from final model builds.

## 1. Speech Datasets

| Name | Source URL | Licence | Commercial Use | Languages | Scale / Hours | Status & Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **AI4Bharat IndicVoices-R** | https://huggingface.co/datasets/ai4bharat/indicvoices_r | `CC-BY-4.0` | **Yes** (attribution required) | 22 scheduled Indian languages (`hi`, `mr`, `ta`, `te`, ...) | ~1,704 hours | **APPROVED** — TTS-filtered multi-speaker corpus; preserve attribution notice |
| **AI4Bharat IndicVoices** | https://huggingface.co/datasets/ai4bharat/IndicVoices | `CC-BY-4.0` | **Yes** (attribution required) | 22 scheduled Indian languages | ~11.2K+ transcribed hrs (~23.7K total) | **APPROVED** — Apply strict SNR/VAD/transcript QC before TTS use |
| **Mozilla Common Voice** | https://commonvoice.mozilla.org/ | `CC0-1.0` | **Yes** (public domain) | `hi`, `mr`, `ta`, `te`, and other Indic languages | Varies per release (hundreds of hrs validated total) | **APPROVED** — Deduplicate prompts and filter background noise |
| **OpenSLR SLR64 (Marathi)** | https://www.openslr.org/64/ | `CC-BY-SA-4.0` | ShareAlike (`SA`) | `mr` (Marathi) | ~2 hours | **HOLD (SA risk)** — Excluded from final weights by default to avoid ShareAlike obligations on trained weights |
| **OpenSLR SLR65 (Tamil)** | https://www.openslr.org/65/ | `CC-BY-SA-4.0` | ShareAlike (`SA`) | `ta` (Tamil) | ~7 hours | **HOLD (SA risk)** — Excluded from final weights by default |
| **OpenSLR SLR66 (Telugu)** | https://www.openslr.org/66/ | `CC-BY-SA-4.0` | ShareAlike (`SA`) | `te` (Telugu) | ~6 hours | **HOLD (SA risk)** — Excluded from final weights by default |
| **OpenSLR SLR103 (Hindi)** / **Vakyansh** | https://www.openslr.org/103/ / https://github.com/Open-Speech-EkStep/vakyansh-models | **`UNVERIFIED`** | **Unknown** (sub-resource licence inspection pending) | `hi` (Hindi) | ~95h (SLR103) / ~4,200h (Vakyansh) | **EXCLUDED** until Phase 1 download verifier inspects exact bundled `LICENSE` file |
| **IndicTTS (IIT Madras)** | https://www.iitm.ac.in/donlab/tts/ | **`UNVERIFIED`** | **Unknown** (legacy academic vs Bhashini `CC-BY-4.0` distribution) | 13+ Indian languages | ~20h/language studio | **EXCLUDED** unless downloaded directly from an explicitly `CC-BY-4.0` mirror with verified terms |

## 2. Candidate Neural Audio Codecs (Phase 3 Selection)

| Name | Source URL | Licence | Commercial Use | Rate / Frame Rate | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Kyutai Mimi Codec** | https://huggingface.co/kyutai/mimi | `CC-BY-4.0` | **Yes** (attribution required) | 24 kHz, 12.5 Hz (8 codebooks, ~1.1 kbps) | Very compact sequence length; verify checkpoint card before Phase 3 freeze |
| **SNAC (`snac_24khz`)** | https://huggingface.co/hubertsiuzdak/snac_24khz | `MIT` | **Yes** | 24 kHz (~0.98 kbps, multi-scale RVQ) | Fully permissive MIT; multi-scale token alignment needed |
| **Descript Audio Codec (DAC)** | https://github.com/descriptinc/descript-audio-codec | `MIT` | **Yes** | 24 kHz (~75 Hz, RVQ) | Fully permissive MIT; uniform grid at higher token rate |

## 3. Auxiliary ASR, Speaker-Verification & Frontend Tools (Data Prep & Eval Only)

| Tool / Model | Purpose | Licence | Notes |
| :--- | :--- | :--- | :--- |
| `faster-whisper` (`Systran/faster-whisper-*`) | ASR transcript QC, consent check, WER eval | `MIT` | OpenAI Whisper weights MIT + CTranslate2 wrapper MIT |
| SpeechBrain ECAPA-TDNN (`speechbrain/spkrec-ecapa-voxceleb`) | Speaker similarity evaluation & consent SV check | `Apache-2.0` (`SpeechBrain` code) / Checkpoint `CC-BY-4.0` | Verify HF card licence in Phase 6 (`UNVERIFIED` for commercial bundle until checked directly on HF card) |
| `espeak-ng` | Optional fallback phoneme path only | `GPL-3.0` | **GPL-3.0 copyleft** — NOT linked in Python; optional subprocess only, default frontend is pure-Python grapheme |
