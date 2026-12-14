# Phase 3a Codec Decision Matrix (`CODEC_DECISION.md`)

Evaluated candidates for **IndicVoice** (24 kHz mono zero-shot masked discrete-diffusion TTS, **`<= 3.0 s` live-call first-audio target**).
All three candidates hold commercial-permissive licences audited on `2026-12-14` in `indic-tts/DATA_LICENSES.md`.

---

## 1. Decision Weights (Ordered by Architecture & Latency Impact)

1. **Sequence Length (`T` for 10 s / 20 s) — Highest Weight:** Self-attention scales as $O(T^2)$, and iterative unmasking steps (`8..24`) run full forward passes. Shorter `T` directly cuts both GPU training cost and first-sentence TTFA toward the `<= 3 s` call budget.
2. **Reconstruction Quality & Speaker Similarity:** Preserving Indian retroflex/aspiration consonants (measured by open-ASR round-trip **WER** + **Multi-Res STFT / Mel L1**) and speaker timbre (**ECAPA / Resemblyzer cosine**) after round-trip encode → decode sets the **upper bound** on our TTS model's quality.
3. **Commercial-Permissive Licence:** Only **MIT**, **Apache-2.0**, or **CC-BY-4.0** (no `-NC`, no `-SA`, no Boson community cap).
4. **Simplicity of `[K, T]` Layout:** Uniform single-rate RVQ grids (`Mimi`, `DAC`) require zero temporal interleaving or grouped multi-frame flattening, avoiding complex intra-frame token dependencies inside parallel non-autoregressive masking.

---

## 2. Candidate Structural Specification & Cost Table

| Candidate | Setting | Licence | Frame Rate | Codebooks (`K`) | Codebook Size | Tokens/sec | Length @10s | Length @20s | `[K, T]` Layout & Head Cost |
|---|---|---|---|---:|---:|---:|---:|---:|---|
| **Kyutai Mimi 24 kHz** | `mimi_k4` | **CC-BY-4.0** (attribution) | **12.5 Hz** | 4 | 2,048 | 50.0 | **125** | **250** | Uniform `[4, T]` — simplest layout |
| **Kyutai Mimi 24 kHz** | **`mimi_k8`** | **CC-BY-4.0** (attribution) | **12.5 Hz** | **8** | 2,048 | **100.0** | **125** | **250** | Uniform `[8, T]` — semantic level 0 + 7 acoustic RVQs |
| **Kyutai Mimi 24 kHz** | `mimi_k32` | **CC-BY-4.0** (attribution) | **12.5 Hz** | 32 | 2,048 | 400.0 | 125 | 250 | Uniform `[32, T]` — 32 output heads (`32 × 2048` logits) |
| **SNAC 24 kHz** | **`snac_k7`** (`grouped_12hz`) | **MIT** | **11.72 Hz** (coarse) | **7** packed | 4,096 | **82.03** | **117** | **235** | Multi-rate `[4,2,1]` packed into `[7, T_c]`; 7 heads (`4096` vocab) |
| **SNAC 24 kHz** | `snac_k3` (`upsampled_47hz`) | **MIT** | 46.88 Hz | 3 | 4,096 | 140.6 | 469 | 938 | Repeated `c0`×4 / `c1`×2; `4×` longer `T` (`16×` attention cost) |
| **DAC 24 kHz** | `dac_k4` | **MIT** | 75.0 Hz | 4 | 1,024 | 300.0 | 750 | 1,500 | Uniform `[4, T]`, but `6×` longer sequence than Mimi |
| **DAC 24 kHz** | `dac_k8` | **MIT** | 75.0 Hz | 8 | 1,024 | 600.0 | 750 | 1,500 | Uniform `[8, T]`, high VRAM at 20 s (`T = 1500` + prompt) |
| **DAC 24 kHz** | `dac_k32` | **MIT** | 75.0 Hz | 32 | 1,024 | 2,400.0 | 750 | 1,500 | Near-lossless ceiling, too many tokens/sec for fast diffusion |

---

## 3. Quality Tradeoff When Using Fewer Codebooks

Residual Vector Quantization (RVQ) is coarse-to-fine by construction:
- **`K = 1..4` (Severe compression):** Retains intelligibility, pitch contour, and word identity (usually reasonable ASR WER), but loses high-frequency consonant crispness (sibilants/aspirated stops like स/श, ख/फ), introduces audible phasey/metallic vocoder buzz, and measurably drops **speaker cosine similarity** because vocal-tract micro-timbre lives in mid/fine residual levels.
- **`K = 7..8` (Sweet spot for speech TTS):** Codebook 0 carries phonetic/semantic content; codebooks 1–7 fill in speaker formants, timbre, and natural breath/room acoustics cleanly without blowing up the output vocabulary or parallel-head parameter count.
- **`K = 32` (Studio ceiling):** Reconstructs ambient hiss, breath harmonics, and >8 kHz crispness slightly better, at the cost of `4×` more output head parameters/cross-entropy terms and `4×` more discrete tokens for the masked-diffusion denoiser to predict accurately at low step budgets (`8–16` steps).

---

## 4. Measured Hindi Bake-Off Results (Fill From `bakeoff_report.md`)

Run `indic-tts/notebooks/01a_codec_bakeoff.ipynb` (`SMOKE_TEST = False`, 200 Hindi VAL+TEST utterances) and paste the measured table + your listening ratings here before Phase 3b:

| Setting | Licence | K | Seq @10s | Seq @20s | STFT Loss | Mel L1 | Recon WER | Spk Cosine | Enc RTF | Dec RTF | Owner MOS (1–5) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `mimi_k4` | `CC-BY-4.0` | 4 | 125 | 250 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |
| `mimi_k8` | `CC-BY-4.0` | 8 | 125 | 250 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |
| `mimi_k32` | `CC-BY-4.0` | 32 | 125 | 250 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |
| `snac_k7` | `MIT` | 7 | 117 | 235 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |
| `dac_k4` | `MIT` | 4 | 750 | 1,500 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |
| `dac_k8` | `MIT` | 8 | 750 | 1,500 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |
| `dac_k32` | `MIT` | 32 | 750 | 1,500 | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* | *pending* |

---

## 5. Locked Choice (`2026-12-14`): `mimi_k8`

> **Status: LOCKED FOR PHASE 3b** (`indic-tts/configs/codec_mimi_k8.yaml`). Once real Hindi corpus runs are completed on Kaggle, record the empirical table above before Phase 4 full training.

1. **Selected Codec & Codebook Count: `mimi_k8` (`kyutai/mimi`, 12.5 Hz, `K = 8`, `CC-BY-4.0`)**
   - **Why:** Best balance of ultra-short transformer sequence (`T = 125` frames for 10 s — **`6×` shorter than DAC**), cleanest uniform `[8, T]` layout (zero multi-rate interleaving bugs), streaming-ready architecture, and native semantic-first codebook (`c0` distilled toward speech semantics, ideal for non-autoregressive masked prediction & `<= 3 s` interactive TTS). Requires displaying Kyutai's `CC-BY-4.0` notice in product acknowledgements (`indic-tts/ATTRIBUTION.md`).
2. **Runner-Up (Zero-Attribution MIT Fallback): `snac_k7` (`hubertsiuzdak/snac_24khz`, `grouped_12hz`, 11.72 Hz, `K = 7`, `MIT`)**
   - **Why:** Equally short coarse sequence (`T = 117` @ 10 s), only **82 tokens/sec**, and `MIT` licence (no attribution requirement). Slightly more subtle multi-rate coupling across the 4 sub-frames (`c2[0..3]`) within one coarse frame, which makes parallel independent masking slightly harder than Mimi's uniform grid — if your human listening MOS & speaker similarity on `snac_k7` beat or tie `mimi_k8`, choose `snac_k7` for pure `MIT` simplicity; otherwise lock **`mimi_k8`** (or **`dac_k8`** only if both low-rate codecs fail Hindi consonant clarity / listening MOS).

