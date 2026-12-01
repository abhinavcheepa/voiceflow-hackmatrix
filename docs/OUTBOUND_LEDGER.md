# VoiceFlow Outbound Transmission Ledger

| Date (IST) | Task / Context | Endpoint / Vendor | Data Sent | Repo / Customer Data Sent? | Notes |
|---|---|---|---|---|---|
| 2026-11-29 20:26 & 21:03 | `backend/test_omnivoice_local.py` (`task-25716`, `task-25725`) | Microsoft Edge TTS (`edge-tts`, voice `en-IN-NeerjaNeural`) | Public English consent phrase (`"This is my voice and I agree to use it for this preview"`) | **No** (public test phrase only; saved transiently to pytest `tmp_path/ref_en.mp3`) | Replaced in F161 with local user-recorded fixture `tests/data/own_voice/` (git-ignored). |

