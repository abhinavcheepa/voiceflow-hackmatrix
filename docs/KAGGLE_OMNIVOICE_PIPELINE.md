# Connecting VoiceFlow to Kaggle GPU OmniVoice (DEV ONLY)

> **Non-commercial R&D only**: OmniVoice pretrained weights are `CC-BY-NC`. Never enable `ALLOW_EXTERNAL_OMNIVOICE_KAGGLE` in `ENV=production` (`backend/main.py` unmounts OmniVoice routes in production).

## 1. Run the GPU worker on Kaggle (T4 x2)
In your Kaggle notebook (after `pip install omnivoice==0.2.1 transformers==5.3.0 fastapi uvicorn python-multipart soundfile`):

```python
import os, subprocess, threading, uvicorn
os.environ["OMNIVOICE_KAGGLE_TOKEN"] = "<generate-random-32-char-secret>"
# Copy scripts/kaggle_omnivoice_server.py into /kaggle/working/kaggle_omnivoice_server.py
threading.Thread(
    target=lambda: uvicorn.run("kaggle_omnivoice_server:app", host="127.0.0.1", port=8765),
    daemon=True,
).start()
# Expose 127.0.0.1:8765 via ngrok or cloudflared quick tunnel
```

## 2. Connect VoiceFlow Backend (Development only)
Add to `backend/.env`:
```env
ALLOW_EXTERNAL_OMNIVOICE_KAGGLE=true
OMNIVOICE_KAGGLE_URL=https://<your-tunnel-url>
OMNIVOICE_KAGGLE_TOKEN=<same-32-char-secret>
```
Restart the backend and open `http://127.0.0.1:5174/app/voice-studio?tab=omnivoice`.
The dashboard will display **`Mode: Kaggle GPU`** and route 24 kHz consented voice enrollment & multilingual previews (`en`, `hi`, `mr`, `ta`, `hinglish`, and 640+ OmniVoice languages) to your Kaggle T4 GPU while keeping local consent verification, SHA-256 audio hashing, tenant isolation, and revoke/purge enforced in the VoiceFlow backend.

