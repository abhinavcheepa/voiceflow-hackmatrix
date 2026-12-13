# IndicVoice — Data, Codec & Model Licences

Every dataset, neural audio codec, ASR/verification model, and text tool considered for IndicVoice is audited here.

**Hard Rule:** Only commercial-use-allowed licences (`CC-BY-4.0`, `CC0-1.0`, `Apache-2.0`, `MIT`) may be used in the training, evaluation, or production serving path. Any source marked `EXCLUDED` or `UNVERIFIED` must never enter `indic-tts/configs/data_*.yaml` or training manifests.

| Component | Name & ID | URL | Licence | Commercial Use | Languages / Scope | Est. Hours / Size | Quality Tier | Status (Checked `2026-12-13`) |
|---|---|---|---|---|---|---|---|---|
| **Primary TTS Corpus** | **AI4Bharat IndicVoices-R** (`ai4bharat/indicvoices_r`) | https://huggingface.co/datasets/ai4bharat/indicvoices_r | **CC-BY-4.0** (attribution required; HF gated access) | **Yes** | 22 Indian languages (`hi` ~73–110h, `mr`, `ta`, `te`, etc.) | 1,704h total across 22 langs | `high` | **APPROVED — Phase 1 Active (`hi`)** |
| **Speaker-Variety Corpus** | **Mozilla Common Voice** (via Mozilla Data Collective) | https://datacollective.mozillafoundation.org / https://commonvoice.mozilla.org | **CC0-1.0** (Public Domain) | **Yes** | `hi`, `mr`, `ta`, `te` | `hi` ~26.7h total / 15.7h validated (~0.6–1.0 GB) | `medium` | **APPROVED — Phase 1 Active (`hi`, variety tier)** |
| Raw ASR Corpus (Not Used in Phase 1) | AI4Bharat IndicVoices (`ai4bharat/IndicVoices`) | https://huggingface.co/datasets/ai4bharat/IndicVoices | CC-BY-4.0 | Yes | 22 languages | 7,348h+ | raw/noisy | **HOLD** — superseded by TTS-grade `IndicVoices-R` |
| Excluded Corpus | IITM IndicTTS Database | https://www.iitm.ac.in/donlab/indictts | Research / custom (non-commercial or unverified per release) | **No / Unclear** | `hi`, `mr`, `ta`, `te`, etc. | — | — | **EXCLUDED** (Phase 1 instruction + unverified commercial terms) |
| Excluded Corpus | OpenSLR SLR103 / Vakyansh Hindi | https://www.openslr.org/103/ | **UNVERIFIED** (license header omitted/ambiguous on portal) | **Unknown** | `hi` | — | — | **EXCLUDED** (`UNVERIFIED`) |
| Excluded Corpus | OpenSLR SLR64 / SLR65 / SLR66 (Google Crowdsourced Indic) | https://www.openslr.org/64/ | **CC-BY-SA-4.0** (ShareAlike copyleft) | Restricted (ShareAlike) | `mr`, `ta`, `te` | — | — | **EXCLUDED** (ShareAlike not permitted per Phase 1 spec) |
| Excluded Reference | OmniVoice (`k2-fsa/OmniVoice`) | https://github.com/k2-fsa/OmniVoice | Apache-2.0 code / **CC-BY-NC-4.0 weights** | **No** (weights) | Multilingual | — | — | **FORBIDDEN** (design study only; zero code/weights reuse) |
| Neural Codec (Phase 3 Candidate) | Descript Audio Codec (`descript/dac`) | https://github.com/descriptinc/descript-audio-codec | **MIT** | Yes | 24 kHz / 44.1 kHz | — | — | Candidate for Phase 3 |
| Neural Codec (Phase 3 Candidate) | Kyutai Mimi / Moshi (`kyutai/mimi`) | https://huggingface.co/kyutai/mimi | **CC-BY-4.0** | Yes | 24 kHz | — | — | Candidate for Phase 3 |
| Open ASR (Data Prep / Eval) | Faster-Whisper / OpenAI Whisper (`Systran/faster-whisper-small`) | https://github.com/SYSTRAN/faster-whisper | **MIT** | Yes | Multilingual (`hi`, `mr`, `ta`, `te`, `en`) | — | — | **APPROVED** (dev/filter/eval only; never distilled into TTS weights) |
| Phonemizer (Optional Phase 2) | eSpeak NG (`espeak-ng/espeak-ng`) | https://github.com/espeak-ng/espeak-ng | **GPL-3.0** | Subprocess CLI only (verify before bundling) | Multilingual | — | — | Phase 2 optional subprocess only |

## Phase 1 License Enforcement Rules

1. `indic_tts/data/pipeline.py` enforces an allowlist of `(source, licence)` pairs loaded from `configs/data_hi.yaml`. Any manifest row whose `source` is not in the approved config or whose `licence` is `UNVERIFIED` or contains `SA` / `NC` raises a validation error before processing.
2. Download scripts (`scripts/download_indicvoices_r.py`, `scripts/download_common_voice.py`) inspect the dataset card / metadata prior to downloading audio and refuse to proceed if the license metadata contradicts `CC-BY-4.0` or `CC0-1.0`.
3. Required copyright notices for `CC-BY-4.0` sources are maintained in `indic-tts/ATTRIBUTION.md`.
