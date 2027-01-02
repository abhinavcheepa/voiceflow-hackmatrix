# IndicVoice Design Document (Zero-Shot Multilingual Indic TTS From Scratch)

> **Phase 0 Deliverable (`feature/indic-tts-scratch`)** — Technical specification for designing, training, evaluating, and serving **IndicVoice**, a commercial-permissive zero-shot voice-cloning TTS built from scratch for Indian languages in VoiceGuru AI.

---

## 1. Objectives & Constraints

- **Product Goal:** Given a short consented reference clip (`3–10s`) of any speaker in any supported language and target text in a chosen target language, synthesize natural, intelligible **24 kHz** speech preserving the speaker's timbre — including **cross-lingual** synthesis (e.g., Hindi/English reference → Tamil speech) — for VoiceGuru calls and WhatsApp voice notes.
- **From-Scratch Guarantee:** All model architecture code, frontend/training scripts, and TTS weights are trained from scratch. **No OmniVoice weights, no Higgs Audio tokenizer, and no pretrained TTS checkpoints** are used as initialization or teachers.
- **Licence Safety:** Every production component (dataset, neural audio codec, runtime libraries) must have an explicit commercial-permissive licence recorded in [`indic-tts/DATA_LICENSES.md`](../../indic-tts/DATA_LICENSES.md). Any unclear licence is marked **`UNVERIFIED`** and excluded from production training.

---

## 2. Target Languages & Scripts

### Phase 1 (Initial Launch — 4 Languages + Mixed English Support)

| Code | Language | Primary Script (Unicode Block) | Target Text Challenges |
| :--- | :--- | :--- | :--- |
| `hi` | Hindi | Devanagari (`U+0900–U+097F`) | Schwa deletion, nukta normalization, English loanwords (Hinglish), Indian numbering (`lakh`/`crore`), currencies (`₹`, `Rs.`) |
| `mr` | Marathi | Devanagari (`U+0900–U+097F`) | Distinct `ळ` (`U+0933`), eyelash-ra, Marathi number morphology (`एकोणतीस`), dates |
| `ta` | Tamil | Tamil (`U+0B80–U+0BFF`) | Agglutinative suffixes, Grantha letters (`ஜ`, `ஷ`, `ஸ`, `ஹ`), consonant allophony without dedicated voiced graphemes |
| `te` | Telugu | Telugu (`U+0C00–U+0C7F`) | Vowel harmony & halant clusters (`్`), geminates, numeric readouts |

### Phase 2+ Expansion Roadmap (Remaining 18 Scheduled Languages → Total 22)

Config-driven grapheme/script frontend supports expanding via YAML without code changes:
- **Indo-Aryan / Devanagari & Eastern:** `as` (Assamese — Bengali-Assamese), `bn` (Bengali), `doi` (Dogri — Devanagari), `gu` (Gujarati), `kok` (Konkani — Devanagari), `mai` (Maithili — Devanagari), `ne` (Nepali — Devanagari), `or` (Odia), `pa` (Punjabi — Gurmukhi), `sa` (Sanskrit — Devanagari), `sd` (Sindhi — Perso-Arabic/Devanagari).
- **Dravidian:** `kn` (Kannada), `ml` (Malayalam).
- **Perso-Arabic / Tibeto-Burman / Munda:** `ks` (Kashmiri — Perso-Arabic), `ur` (Urdu — Perso-Arabic), `brx` (Bodo — Devanagari), `mni` (Manipuri — Meitei/Bengali), `sat` (Santali — Ol Chiki).

---

## 3. Dataset Candidates & Licence Audit

Detailed ledger tracked in [`indic-tts/DATA_LICENSES.md`](../../indic-tts/DATA_LICENSES.md). Summary for Phase 1 selection:

| Dataset | Source URL | Licence | Commercial Use? | Phase 1 Langs & Rough Scale | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **AI4Bharat IndicVoices-R** *(TTS-curated)* | `huggingface.co/ai4bharat/indicvoices_r` | `CC-BY-4.0` | **Yes** (attribution) | All 22 langs (~1,704h total across 22 langs; clean multi-speaker TTS-filtered) | **PRIMARY** |
| **AI4Bharat IndicVoices** | `huggingface.co/ai4bharat/IndicVoices` | `CC-BY-4.0` | **Yes** (attribution) | All 22 langs (11.2K+ transcribed hrs across read/extempore/conv) | **PRIMARY** (strict SNR/VAD filtering needed for extempore/noisy clips) |
| **Mozilla Common Voice** | `commonvoice.mozilla.org` | `CC0-1.0` | **Yes** (public domain) | `hi`, `mr`, `ta`, `te`, `bn`, `pa`, etc. (tens–hundreds of hrs validated per top lang) | **PRIMARY** (dedupe speakers/sentences, filter low-SNR crowd mics) |
| **OpenSLR SLR103 (Hindi ASR)** / Vakyansh | `openslr.org/103` | `UNVERIFIED` *(must verify SLR103 vs Vakyansh-GitHub licence per file)* | **Pending audit** | Hindi (~95h MUCS / ~4,200h Vakyansh Hindi) | **HOLD** until exact `LICENSE` header inside downloaded tarball/repo is verified |
| **OpenSLR SLR64/65/66** | `openslr.org/64`, `/65`, `/66` | `CC-BY-SA-4.0` | **Yes — WITH SHARE-ALIKE RISK** | `mr` (~2h), `ta` (~7h), `te` (~6h) studio crowdsourced | **EXCLUDE FROM FINAL WEIGHTS BY DEFAULT** unless legal confirms whether trained weights trigger SA derivative obligation |
| **IndicTTS (IIT Madras)** | `iitm.ac.in/donlab/tts` | `UNVERIFIED` *(older IITM academic/custom vs newer Bhashini CC-BY-4.0 mirror)* | **Pending audit** | 13+ Indian langs (~20h/lang studio) | **HOLD** — only ingest from explicitly `CC-BY-4.0`-marked Bhashini/AIKosh release after verifying header |

---

## 4. Data Volume Targets & Sampling Strategy

| Stage | Hours / Language | Total Audio (4 Phase-1 Langs) | Speakers / Language Target | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **Smoke Test (Phase 4)** | ~0.2h (25 utts) | ~0.8h (100 samples) | `>= 5` | Verify gradient flow, loss convergence (< 10 min on GPU) |
| **Baseline v1 (`small.yaml`)** | **50–100h** clean post-filter | **200–400h** | `>= 100` multi-speaker | Intelligible Phase-1 cloning across `hi`, `mr`, `ta`, `te` |
| **Production Target** | **150–300h** clean post-filter | **600–1,200h** | `>= 300` multi-speaker | Robust zero-shot cross-lingual prosody & dialect generalization |

- **Language-Balanced Sampling:** Temperature-weighted sampling ($p_l \propto N_l^\alpha$, with $\alpha \approx 0.3–0.5$) prevents high-resource Hindi from drowning `mr`/`ta`/`te`.
- **Same-Speaker Prompt Pairing:** Training samples pull a random `3–10s` acoustic prompt from a **different utterance of the same `speaker_id`** (when a speaker has $\ge 2$ utterances; otherwise a non-overlapping slice of the same utterance).

---

## 5. Audio Codec Choice (Phase 3 Design)

Candidate codecs evaluated for commercial-permissive weights, 24 kHz speech quality, and low frame rate:

| Codec | Licence | Sample Rate & Bitrate | Token Topology | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **SNAC 24kHz** (`hubertsiuzdak/snac_24khz`) | **MIT** | 24 kHz, ~0.98 kbps | Multi-scale RVQ (`3`–`4` hierarchical streams) | Candidate — requires aligning/upsampling hierarchical streams to uniform frames or multi-rate heads |
| **Descript Audio Codec (DAC 24kHz)** | **MIT** | 24 kHz | Uniform frame-aligned RVQ (`K` codebooks at fixed frame rate, ~75 Hz) | Candidate — straightforward uniform `[K, T]` grid for full-codebook masking; higher bitrate |
| **Kyutai Mimi** | **CC-BY-4.0** | 24 kHz, ~1.1 kbps | Uniform `K=8` codebooks at **12.5 Hz** (~80ms/frame!) | **Strongest architectural match** (`12.5 Hz` keeps sequence length short: 10s = 125 frames! Semantic + acoustic RVQ) |

Final selection in Phase 3 will verify HuggingFace checkpoint licence files directly in Python/README and benchmark 20 samples/lang reconstruction quality before committing to dataset tokenization.

---

## 6. Architecture, Compute & Training Estimates (`small.yaml`)

- **Backbone:** Bidirectional Transformer (`d_model=768`, `12` layers, `12` attention heads, SwiGLU FFN `~2048` inner dim, RMSNorm, RoPE) → **~100M–115M parameters** including text/language embeddings, acoustic sum embeddings, and `K` parallel output heads + lightweight duration head.
- **Masking Schedule:** Cosine mask ratio $\gamma(u) = \cos(\frac{\pi}{2} u)$ with $u \sim \mathcal{U}(0, 1)$, full-codebook random masking across `[K, T]` target positions, higher loss weight on coarse RVQ layers ($w_0 > w_1 > \dots > w_{K-1}$).
- **CFG Dropout:** Independently drop text conditioning and/or reference prompt with `p = 0.1` each during training.
- **GPU Memory & Runtime Estimate (`small.yaml`, `bf16`):**
  - Sequence lengths: `~10–80` text tokens + `~40–150` prompt frames + `~40–250` target frames = **~100–480 total tokens** (especially compact at `12.5 Hz` or `24–50 Hz`).
  - Parameter memory (`105M` params, AdamW `fp32` states + `bf16` weights/grads): `~1.7 GB`.
  - Activations (`batch_size=16`, seq `~480`, `12` layers, `bf16`): `~3–5 GB`. Total VRAM with headroom: **~8–11 GB** → fits comfortably on **1x NVIDIA RTX 3060 (12 GB) / T4 (16 GB) / L4 (24 GB) / RTX 4090 (24 GB)**.
  - **Training Time Estimate:** `100,000` optimizer steps at `batch_size=32` (via grad accum):
    - On 1x **RTX 4090 / A10G (bf16)**: ~12–20 hours.
    - On 1x **T4 (fp16/amp, no native bf16 hardware acceleration)**: ~35–50 hours (smoke test of 100 samples < 5 min).

---

## 7. Risks & Mitigations

| Risk | Severity | Mitigation |
| :--- | :--- | :--- |
| **Unverified / ShareAlike dataset leakage** | High | Strict `DATA_LICENSES.md` ledger; block `UNVERIFIED` / `CC-BY-SA-4.0` from production manifest filter by default |
| **Crowd data noise / clipping / wrong lang tags** | High | Mandatory Phase 1 Silero/WebRTC VAD trim, SNR threshold, clipping check, and open LangID + ASR transcript confidence filtering |
| **Devanagari & code-switching pronunciation errors** | Medium | Explicit NFC normalization, nukta retention/consistency, per-language number/date/currency text expansion + 30 golden tests/lang |
| **CPU inference latency (>3s voice-call limit)** | High | Compact 100M model, low frame-rate codec, fewer steps (`16–24`), sentence-level streaming generator, automatic VoiceGuru fallback to base TTS above budget |
| **Non-consented cloning / impersonation abuse** | Critical | Mandatory Phase 6 ASR + speaker-verification enrollment against random server phrase, strict owner-only auth + audit log + synthetic metadata + watermark TODO |

---

## 8. Evaluation Plan (Phase 6 & Gate Definitions)

Every language is evaluated on a **strict speaker-disjoint held-out test split** across **both same-language and cross-lingual pairs** (`4 × 4` source-ref × target-text matrix):

1. **Intelligibility (WER / CER):** Synthesize held-out test sentences, run open ASR (e.g., `faster-whisper` or AI4Bharat IndicConformer — separate from training TTS), compare against ground-truth normalized text. Normalize baseline against real human audio WER on the exact same test split (`eval_gates.yaml`).
2. **Speaker Similarity:** Cosine similarity between ECAPA-TDNN / Resemblyzer speaker embeddings of original reference clip vs. synthesized output (same-speaker floor vs random-speaker calibration).
3. **Human Listening Evaluation (MOS):** CSV evaluation sheet template covering `>= 10` native listeners × `20` sentences per language rating **Naturalness (1–5)** and **Speaker Similarity (1–5)**.
4. **Speed & Streaming Latency:** Measure **RTF** (Real-Time Factor) and **TTFA** (time to first sentence audio chunk) on both GPU and CPU, verifying compliance with VoiceGuru's `<= 3000 ms` live-call interactive budget.
5. **Release Gating (`configs/eval_gates.yaml`):** A language receives the **`stable`** badge in Voice Studio / ModelHub only when both objective WER margin and speaker similarity meet configured thresholds; otherwise it ships flagged **`experimental`**.

---

## 9. Latency Budget & Deployment Plan

- **Live-Call Target:** **`<= 3.0 s` (`3000 ms`) first-audio latency** for the first spoken sentence on phone/WebCall turns (matching VoiceGuru's `liveCallsTooSlow` gate in `src/pages/OmniVoiceClones.jsx`).
- **Planned Deployment:** Separate **GPU TTS microservice** (FastAPI service over HTTP/JSON, mirroring the `voice-core` microservice pattern) so the main FastAPI backend remains lightweight on CPU hosts and can fail over to configured base TTS on timeout/error.
- **Required Phase 5 Measurements (Recorded to `indic-tts/README.md`):**
  1. **GPU Real-Time Factor (RTF)** and **First-Audio Latency (ms)** across step counts **`steps = 8, 16, 24`** (sentence split + first-sentence codec decode).
  2. **CPU Reference Latency & RTF** at **`steps = 8, 16, 24`** for transparency on non-GPU hosts.

---

## 10. Phase 1 Pre-Download Storage & Bandwidth Estimates

24 kHz mono 16-bit PCM WAV consumes $24{,}000 \times 2 = 48{,}000\text{ bytes/sec} = \mathbf{164.8\text{ MiB/hour}}$ ($\sim 0.165\text{ GB/hour}$).

| Language | IndicVoices-R (`CC-BY-4.0`, `high`) | Mozilla Common Voice (`CC0-1.0`, `medium`) | Normalized 24 kHz WAV Disk (at `--max_hours 100`) |
| :--- | :--- | :--- | :--- |
| **`hi` (Hindi, first)** | Gated HF Parquet (22-lang corpus = 1,704h total, 9–175h/lang → est. **~2–10 GB** for `hi`, ~1.8–5.5 GB if capped at 50–100h) | ~26.74h total / **15.71h** validated (**~0.5–1.0 GB**) | **~16.5 GB** (+ ~2–4 GB temp staging during conversion) |
| **`mr` (Marathi)** | Est. **~1–6 GB** (`9–175h` corpus range) | ~27.72h total / **18.94h** validated (**~0.5–1.0 GB**) | **~16.5 GB** (or scaled to available valid hrs) |
| **`ta` (Tamil)** | Est. **~2–10 GB** | ~425.42h total / **234.82h** validated (**8.58 GB** `.tar.gz`) | **~16.5 GB** at `--max_hours 100` |
| **`te` (Telugu)** | Est. **~1–6 GB** | ~3.20h total / **0.94h** validated (**< 0.2 GB**) | **~16.5 GB** (or scaled to available valid hrs) |

---

## 11. Final Integration Architecture (Phase 7)

```
Voice Studio / ModelHub (src/)
   │  GET /api/voices/languages  (auth required)
   │  POST /api/voice/indic/challenge, /enroll, /{id}/preview, DELETE /{id}
   ▼
VoiceGuru Backend (backend/main.py, voice.py, provider_router.py, indicvoice_client.py)
   ├─ Calls & WhatsApp route through voice.synthesize(..., channel="call"|"whatsapp")
   ├─ Consent failure (revoked/missing/tenant mismatch) ──▶ Fail closed (NEVER fall back)
   ├─ Timeout / 503 / unavailable / ungated experimental ──▶ Log reason & fall back to base TTS
   │
   ├──▶ voice-core (Postgres: voices, voice_consents, deletion_records, audio_assets, provider_calls)
   │       Sole persistent source of truth for consented voices & revocation
   │
   └──▶ indic-tts Service (indic-tts/service/app.py, internal network :8300, compose.indic.yml gpu profile)
           ├─ Bearer INDIC_TTS_TOKEN (required on startup, constant-time compare)
           ├─ HMAC-signed backend tenant assertion (ignores raw X-Tenant-Id client headers)
           ├─ Strict JSON schema (extra="forbid", rejects raw reference audio) + 1000-char limit
           ├─ Per-voice/per-tenant 429 rate limits + GPU semaphore queue/synth 503 timeouts
           └─ Verifies consent & loads ref audio via voice-core, emits RIFF-tagged PCM16 WAV + telemetry
```

- **Checkpoint-Absent Behaviour:** When no trained checkpoint exists on disk, `/healthz` reports `model_status: "unavailable"` and `/v1/languages` returns `"unavailable"` for all languages; `/v1/synthesize` returns `503` and VoiceGuru cleanly falls back to the configured base provider. Languages are marked `"stable"` only when an evaluation-produced `language_status.json` verifies objective gates in `configs/eval_gates.yaml`.



