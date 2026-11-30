# OmniVoice Accent & Similarity Evaluation Harness (F164)

## Scope & License Notice
- **Non-commercial dev only**: OmniVoice weights (`CC-BY-NC`) are evaluated strictly offline using the owner's own recorded reference fixture in `tests/data/own_voice/` (`sample.wav`, `transcript.txt`, `consent.txt`).
- **Accent quality status**: **NOT VERIFIED** until native-speaker scores (1–5) are filled in by the owner in `eval_outputs/listening_sheet.csv`.
- **Speaker similarity status**: **NOT VERIFIED** unless a local, licence-checked speaker-embedding model (e.g., SpeechBrain ECAPA-TDNN Apache-2.0 or Resemblyzer Apache-2.0) is explicitly installed offline; no network calls are made during evaluation.

## Fixed 12-Sentence Set per Language (48 sentences)
Each language (`hi`, `mr`, `ta`, `en`) evaluates 12 fixed sentences covering greetings, numbers, personal/business names, currency, and time/weight/distance units under both:
- **(a) Cloning**: `OmniVoice.generate(..., voice_clone_prompt=prompt)`
- **(b) Voice Design with accent instruction**: `OmniVoice.generate(..., instruct=...)`

## Running
```powershell
# Dry-run (generates sentence manifest & blank native-speaker listening sheet)
backend\venv\Scripts\python.exe scripts\eval_omnivoice_accents.py --dry-run

# Full local CPU evaluation (requires tests/data/own_voice/sample.wav + transcript.txt + consent.txt)
backend\venv\Scripts\python.exe scripts\eval_omnivoice_accents.py --device cpu
```

