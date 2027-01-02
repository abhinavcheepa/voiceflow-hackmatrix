# IndicVoice GPU Execution Runbook (Kaggle & Google Colab)

IndicVoice Phase 1 (data prep) and Phase 2 (text frontend) run locally on CPU. Phase 3 codec encoding, Phase 4 model training, and Phase 5–6 benchmarks/evaluation run on a cloud GPU (Kaggle or Google Colab) without touching any tokens locally in git.

> **Important Quota & Session Notice:** Kaggle and Colab weekly GPU hours, continuous per-session runtime limits, and idle timeouts change periodically. Always check the current limits displayed inside your **Kaggle Accelerator / Quota panel** (or Colab Runtime limits) before starting a long run, and test with `--smoke` first.

---

## Which Phase Needs a GPU?

| Phase | Step | Needs GPU? | Where It Runs | Notebook |
|---|---|---|---|---|
| **Phase 1** | Hindi data download, VAD trim, filtering, splits | **No (CPU)** | Local machine | — (`scripts/prepare_data.py`) |
| **Phase 2** | Text frontend (`hi`, `mr`, `ta`, `te` normalization, tokenizer, tests) | **No (CPU)** | Local machine | — (`pytest indic-tts/tests`) |
| **Phase 3** | Neural audio codec encoding to discrete tokens | **Yes (GPU)** | Kaggle / Colab | `indic-tts/notebooks/01_codec_encode.ipynb` |
| **Phase 4** | Masked discrete-diffusion transformer training | **Yes (GPU)** | Kaggle / Colab | `indic-tts/notebooks/02_train.ipynb` |
| **Phase 5–6** | RTF / TTFA latency benchmark (8, 16, 24 steps) & test-set eval | **Yes (GPU, + CPU ref)** | Kaggle / Colab | `indic-tts/notebooks/03_eval_bench.ipynb` |

---

## Precision & Memory Policy (12–16 GB GPUs)

- Config sets **`precision: auto`** in `indic-tts/configs/gpu_16gb.yaml`:
  - Uses **`bf16`** only when `torch.cuda.is_bf16_supported()` is `True` (e.g., L4 / A100).
  - Automatically falls back to **`fp16` with `torch.amp.GradScaler`** on **T4 (16 GB)** and **P100 (16 GB)** GPUs where native `bf16` is unavailable or slow.
- **`--smoke` flag:** Every GPU training/encoding/eval notebook supports a smoke mode (**50 training steps** or tiny shard subset, finishes in **< 10 minutes**) so you can verify paths, secrets, VRAM, and checkpoint resume before spending GPU quota.
- **Checkpointing & Survival:** Training saves a checkpoint **every 15 minutes** and **at every validation step**, keeping the **last 3 recent checkpoints plus the best validation checkpoint**. Running with `--resume auto` detects the newest checkpoint automatically and prints the exact resume command.

---

## Step-by-Step Guide: Kaggle (Recommended Free GPU Workflow)

### (a) Create a Private Kaggle Dataset for Processed Data
1. On your local PC, finish Phase 1 (`prepare_data.py`) so `indic-tts/data/processed/hi/` contains `train.jsonl`, `val.jsonl`, `test.jsonl`, and `wavs/`.
2. Pack `indic-tts/data/processed/hi/` cleanly (tar/zip or direct folder upload; never upload secrets or `.env`).
3. Open **kaggle.com/datasets** → **New Dataset**.
4. Give it a name such as `indicvoice-hi-processed`.
5. Under visibility, choose **Private** (required so speaker/consent audio and internal manifests stay private) and click **Create**.

### (b) Upload a Notebook
1. Open **kaggle.com/code** → **New Notebook**.
2. Click **File → Import Notebook** and upload one of the notebooks from `indic-tts/notebooks/`:
   - Start with `00_gpu_check.ipynb` (sanity check)
   - Then `01_codec_encode.ipynb` (Phase 3)
   - Then `02_train.ipynb` (Phase 4)
   - Then `03_eval_bench.ipynb` (Phase 5–6)
3. Click **Add Input** in the right sidebar and attach your private dataset (`indicvoice-hi-processed`) so it mounts under `/kaggle/input/<dataset-slug>`.

### (c) Turn On GPU Accelerator and Internet
1. Open the right-hand **Notebook Options / Settings** pane.
2. Under **Accelerator**, select a GPU (**GPU T4 x2**, **GPU P100**, or current available GPU — single-GPU training works out of the box).
3. Switch **Internet** to **On** (required so Cell 1 can clone `feature/indic-tts-scratch` and install pinned packages).

### (d) Add Secrets Safely (`HF_TOKEN`, `GITHUB_TOKEN`)
1. In the Kaggle notebook top bar, open **Add-ons → Secrets**.
2. Add the secrets you need (checked only at runtime inside Kaggle Secrets):
   - `HF_TOKEN`: Hugging Face token (needed for gated models/datasets such as codec weights).
   - `GITHUB_TOKEN`: Fine-grained read-only GitHub PAT if the repository is private (leave blank if public).
3. Enable both toggles so they are attached to this notebook. **Never paste tokens into notebook cells or print them.**

### (e) Run (`--smoke` First!)
1. First run **`00_gpu_check.ipynb`** (via **Run All**) to verify GPU model, VRAM, `bf16` support, free disk, and 30-second matmul throughput.
2. Before any full run of `01_codec_encode.ipynb` or `02_train.ipynb`, set `SMOKE_TEST = True` (runs `--smoke`, ~50 steps / tiny subset, finishes in under 10 minutes).
3. Once smoke succeeds, set `SMOKE_TEST = False` and use **Save Version → Save & Run All (Commit)** so Kaggle runs non-interactively in the background.

### (f) Where Checkpoints and Logs Are Saved
- Inside Kaggle, everything written to **`/kaggle/working/indic_tts_runs/`** is preserved in that notebook version's **Output** tab when **Save & Run All** completes (up to Kaggle's output disk limit; because we retain only **last 3 + best**, storage stays bounded).
- Inside Google Colab, notebooks mount Google Drive and persist checkpoints/logs directly under **`/content/drive/MyDrive/indic_tts_runs/`**.

### (g) How to Resume After a Session Ends
1. In Kaggle, open your last completed/stopped notebook version → click **Output** → create a Dataset (or **Add Input → Your Work → Notebook Output**) to attach the previous run's `/kaggle/working/indic_tts_runs/` folder as an input (`/kaggle/input/<prev-run-output>`).
2. On the next run, set `PREV_RUN_DIR = "/kaggle/input/<prev-run-output>"` (or keep Google Drive mounted on Colab) and run with **`--resume auto`**.
3. The training script copies or reads the newest `ckpt_step_*.pt` / `latest.pt` into the active output directory and prints the exact continuation step and command.

### (h) How to Download Results
- **Kaggle UI:** Open the notebook **Version → Output** tab → click **Download All** (or download `stats.md`, `eval_results.json`, `mos_sheet.csv`, or `best.pt`).
- **Kaggle CLI (optional):**
  ```powershell
  kaggle kernels output <your-kaggle-username>/indicvoice-02-train -p .\indic-tts\checkpoints\kaggle_out
  ```
- **Colab:** Copy from Google Drive (`/content/drive/MyDrive/indic_tts_runs/`) or download directly from the Drive web UI.

---

## Optional: Kaggle CLI Metadata Workflow

Pre-generated `kernel-metadata.json` templates live under `indic-tts/notebooks/kaggle/<notebook-name>/kernel-metadata.json`. Replace `<YOUR_KAGGLE_USERNAME>` and attach your private dataset slug if you choose to push from CLI later:

```powershell
# Only run if you explicitly want CLI management (make sure your local Kaggle auth is configured separately)
kaggle kernels push -p indic-tts\notebooks\kaggle\00_gpu_check
kaggle kernels status <your-kaggle-username>/indicvoice-00-gpu-check
kaggle kernels output <your-kaggle-username>/indicvoice-00-gpu-check -p .\tmp_kaggle_out
```
