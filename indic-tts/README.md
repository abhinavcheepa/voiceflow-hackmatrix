# IndicVoice — Multilingual Zero-Shot Indic TTS (Built From Scratch)

Phase 1 implements the **config-driven data preparation pipeline** starting with **Hindi (`hi`)**. Adding Marathi (`mr`), Tamil (`ta`), and Telugu (`te`) later requires updating `active_languages` in YAML without changing pipeline code.

> See [`DATA_LICENSES.md`](DATA_LICENSES.md) for audited commercial licences (`CC-BY-4.0`, `CC0-1.0`) and [`ATTRIBUTION.md`](ATTRIBUTION.md) for required copyright notices.

## Phase 1 Pre-Download Size Estimates

| Language | Source | Licence | Quality Tier | Download Size (Full Raw Subset) | Normalized 24 kHz 16-bit WAV (~164.8 MiB/hr) |
|---|---|---|---:|---:|---:|
| **`hi` (Phase 1 Active)** | IndicVoices-R (`ai4bharat/indicvoices_r`) | `CC-BY-4.0` | `high` | ~7–12 GB (~73–110h subset) | ~3.3 GB @ `--max_hours 20` (~16.5 GB @ 100h) |
| **`hi` (Phase 1 Active)** | Mozilla Common Voice | `CC0-1.0` | `medium` | ~0.6–1.0 GB (~15.7h validated / 26.7h total) | ~1.6 GB @ `--max_hours 10` |
| `mr` (Phase 1b Hold) | IndicVoices-R + Common Voice | `CC-BY-4.0` / `CC0-1.0` | `high` / `medium` | ~7–12 GB + ~0.6–1.0 GB (18.9h val.) | Wait for `hi` approval |
| `ta` (Phase 1b Hold) | IndicVoices-R + Common Voice | `CC-BY-4.0` / `CC0-1.0` | `high` / `medium` | ~10–15 GB + ~8.58 GB (234.8h val.) | Wait for `hi` approval |
| `te` (Phase 1b Hold) | IndicVoices-R + Common Voice | `CC-BY-4.0` / `CC0-1.0` | `high` / `medium` | ~7–12 GB + <0.2 GB (0.94h val.) | Wait for `hi` approval |

## Owner Setup & Hindi Download / Prepare Commands

Install download extras alongside core audio packages (from repo root):

```powershell
.\backend\venv\Scripts\pip.exe install -r indic-tts\requirements.txt
huggingface-cli login   # required once after accepting the ai4bharat/indicvoices_r HF card
```

1. **Resumable IndicVoices-R download (`hi`, capped via `--max_hours`):**

```powershell
.\backend\venv\Scripts\python.exe indic-tts\scripts\download_indicvoices_r.py `
  --language hi `
  --config indic-tts\configs\data_hi.yaml `
  --out_dir indic-tts\data\raw\indicvoices_r `
  --max_hours 20
```

2. **Common Voice import (`hi`, extra speaker variety — download `cv-corpus-*-hi.tar.gz` from Mozilla Data Collective first, or pass `--url`):**

```powershell
.\backend\venv\Scripts\python.exe indic-tts\scripts\download_common_voice.py `
  --language hi `
  --config indic-tts\configs\data_hi.yaml `
  --archive C:\path\to\cv-corpus-hi.tar.gz `
  --out_dir indic-tts\data\raw\common_voice `
  --max_hours 10
```

3. **Run full Phase 1 preparation (24 kHz mono PCM16, VAD trim, 3–20s split, filters, speaker-disjoint splits, `stats.md`):**

```powershell
.\backend\venv\Scripts\python.exe indic-tts\scripts\prepare_data.py `
  --config indic-tts\configs\data_hi.yaml `
  --inputs indic-tts\data\raw\indicvoices_r\hi indic-tts\data\raw\common_voice\hi `
  --out_dir indic-tts\data\processed\hi `
  --stats_out indic-tts\data\stats.md
```

## Offline Unit Tests

```powershell
.\backend\venv\Scripts\python.exe -m pytest indic-tts\tests -v
```


## Phase 2: Config-Driven Text Frontend (`hi`, `mr`, `ta`, `te`)

- Config: `indic-tts/configs/frontend.yaml` (NFC normalization, script detection, Indian number/date/time/currency/%/unit expansion, grapheme vocabulary generated deterministically from Unicode script blocks + punctuation, optional `espeak-ng` subprocess wrapper).
- Adding a new language requires editing only `indic-tts/configs/frontend.yaml`.

## Cloud GPU Workflow (Kaggle & Colab)

See [`../docs/voice-experiments/GPU_RUNBOOK.md`](../docs/voice-experiments/GPU_RUNBOOK.md) for step-by-step instructions covering private dataset upload, secrets (`HF_TOKEN`, `GITHUB_TOKEN`), `--smoke` checks, `precision: auto` (`bf16` or `fp16 + GradScaler`), `--resume auto`, and the notebooks under `indic-tts/notebooks/`.

## Phase 3b: Full Dataset Tokenization (`mimi_k8`, Resumable Shards)

Locked configuration: `indic-tts/configs/codec_mimi_k8.yaml` (`kyutai/mimi`, 12.5 Hz, `K = 8`, `codebook_size = 2048`, `CC-BY-4.0`).

- **Kaggle/Colab:** Run `indic-tts/notebooks/01_codec_encode.ipynb` (`SMOKE_TEST = True` first, then `False`).
- **CLI:**
  ```powershell
  python indic-tts/scripts/encode_audio.py `
    --config indic-tts/configs/codec_mimi_k8.yaml `
    --data-dir indic-tts/data/processed/hi `
    --out-dir indic-tts/data/tokens/hi `
    --shard-size 500 `
    --resume auto
  ```

## Phase 4: Model Training (~100M Params, Masked Discrete-Diffusion)

Architecture & hyperparams: `indic-tts/configs/small.yaml` (`d_model=768`, `12` layers, `12` heads, SwiGLU + RoPE + RMSNorm, Mimi `K=8` @ 12.5 Hz).

- **Kaggle/Colab:** Run `indic-tts/notebooks/02_train.ipynb` (`SMOKE_TEST = True` first to verify 50 steps in <10 min, then `False`).
- **Full Training CLI (with `precision: auto`, EMA, 15m/val checkpoints keeping last 3 + best):**
  ```powershell
  python indic-tts/scripts/train.py `
    --config indic-tts/configs/small.yaml `
    --runtime-config indic-tts/configs/gpu_16gb.yaml `
    --tokens-dir indic-tts/data/tokens/hi `
    --run-dir indic-tts/checkpoints/indicvoice_small_hi `
    --resume auto
  ```
- **50-Step Smoke Run CLI:** Add `--smoke` to the command above.

## Phase 5: Inference, Streaming & Measured Latency Benchmarks

Sentence-split cross-faded synthesis (`IndicVoiceSynthesizer.generate`) and low-latency sentence-level streaming (`generate_stream`).

- **CLI Synthesis:**
  ```powershell
  python indic-tts/scripts/synth.py `
    --checkpoint indic-tts/checkpoints/indicvoice_small_hi/best.pt `
    --text "नमस्ते! कुल बिल ₹1,500 हुआ है।" `
    --language hi `
    --ref-audio path/to/ref.wav `
    --out output.wav `
    --steps 24 --cfg-scale 2.0 --temperature 0.7 --speed 1.0
  ```
- **Latency Benchmark (Kaggle/Colab GPU via `03_eval_bench.ipynb` or CLI):**
  ```powershell
  python indic-tts/scripts/bench_latency.py `
    --checkpoint indic-tts/checkpoints/indicvoice_small_hi/best.pt `
    --steps 8,16,24 `
    --out indic-tts/data/latency_bench_gpu.json
  ```

### Observed Latency Table (`configs/small.yaml`, `106,166,273` params, `cfg_scale = 2.0`, 4.0 s first sentence / 8.0 s total)

| Hardware | Codec | Steps | Median TTFA (ms) | Median RTF | Notes |
|---|---|---:|---:|---:|---|
| Local CPU (`dummy` codec timing) | `dummy_mimi_timing` | `8` | `3217.4` | `0.7416` | Transformer-only CPU ref (excludes Mimi encode/decode) |
| Local CPU (`dummy` codec timing) | `dummy_mimi_timing` | `16` | `6390.6` | `1.5280` | Linear ~2× step scaling |
| Local CPU (`dummy` codec timing) | `dummy_mimi_timing` | `24` | `9860.7` | `2.4558` | Confirms GPU microservice is required for `<= 3s` live-call TTFA |
| Cloud GPU (`T4` / `P100` / `L4`) | `mimi` (`K=8`) | `8, 16, 24` | *pending `03_eval_bench.ipynb`* | *pending* | Run after Phase 4 checkpoint |

## Phase 6: Consented Enrollment, Safeguards & Evaluation Gates

- Consent manager & safeguards: `indic-tts/indic_tts/consent.py` (per-request random phrase + digits verified with ASR + speaker similarity, owner-only access, `audit_log.jsonl`, hourly rate limits, RIFF `LIST/INFO` synthetic metadata tags, and commercial-safe audio watermark hook).
- Evaluation & release gates: `indic-tts/configs/eval_gates.yaml` and `indic-tts/scripts/evaluate.py` (computes held-out WER vs real ASR baseline, same-language + cross-lingual speaker cosine, generates 10×20 MOS rating CSV, and emits `language_status.json` marking each language `stable` or `experimental`).

```powershell
python indic-tts/scripts/evaluate.py `
  --checkpoint indic-tts/checkpoints/indicvoice_small_hi/best.pt `
  --test-manifest indic-tts/data/processed/hi/test.jsonl `
  --gates-config indic-tts/configs/eval_gates.yaml `
  --out-dir indic-tts/data/eval `
  --languages hi,mr,ta,te
```

## Phase 7: VoiceGuru Microservice & Integration

IndicVoice runs as an internal FastAPI microservice (`indic-tts/service/app.py`) consumed by VoiceGuru's `backend/app/speech/indicvoice_client.py` and `backend/app/speech/voice.py` (`VOICE_PROVIDER=indicvoice`, OFF by default). Voices and consent are stored exclusively in `voice-core` Postgres (`voices`, `voice_consents`, `deletion_records`, `audio_assets`, `provider_calls`).

### Run Locally Without a Checkpoint / Mock Model (Dev & Tests)

- **Start the service without a checkpoint** (reports `model_status: "unavailable"` on `/healthz` and marks every language `"unavailable"` on `GET /v1/languages`):
  ```powershell
  $env:INDIC_TTS_TOKEN = "local_dev_service_token"
  .\backend\venv\Scripts\python.exe -m uvicorn service.app:get_app --factory --app-dir indic-tts --host 127.0.0.1 --port 8300
  ```
- **Run the offline mock-synthesizer integration suite (no GPU, no network):**
  ```powershell
  .\backend\venv\Scripts\python.exe -m pytest indic-tts\tests\test_phase7_service.py -v
  ```

### Run on GPU via Docker Compose (`gpu` Profile, Internal Network Only)

1. Set a strong token in the environment (compose fails closed without it):
   ```powershell
   $env:INDIC_TTS_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. Validate compose config (exits non-zero when unset, `0` when set):
   ```powershell
   docker compose -f indic-tts/compose.indic.yml config -q
   ```
3. Launch on GPU host (binds internally on `indic_internal`, no public host ports):
   ```powershell
   docker compose -f indic-tts/compose.indic.yml --profile gpu up -d --build
   ```
4. Wire main VoiceGuru backend (`backend/.env`, optional, OFF by default):
   - `INDIC_TTS_URL=http://indic-tts:8300`
   - `INDIC_TTS_TOKEN=<same secret>`
   - `INDIC_TTS_TIMEOUT_MS=3000` (default for live calls)
   - `INDIC_TTS_STEPS=8` (override; defaults to `8` for calls, `16` for WhatsApp voice notes)
   - Set `VOICE_PROVIDER=indicvoice` (or select on ModelHub) to enable. Languages without a `stable` evaluation badge remain gated (owners may opt in to `experimental` languages in Voice Studio).

