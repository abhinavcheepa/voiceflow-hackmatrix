"""Production entry point for the hosted deployment.

Safe mode: no WhatsApp bridge, no outbound sending, no background jobs but the daily backup. The
web API, the owner dashboard, the customer portal and in-browser web-calls all
work; turning on real WhatsApp + outbound phone calls is a separate, deliberate
step. Binds 0.0.0.0:$PORT (Render sets $PORT) and serves the built web UI.
"""

import os
import sys

os.environ.setdefault("WA_BRIDGE_URL", "http://127.0.0.1:9")  # dead port = bridge off
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main  # noqa: E402  (loads .env/env, imports db with DB_ENCRYPTION_KEY)
import whatsapp  # noqa: E402
import whatsapp_web  # noqa: E402
import worker  # noqa: E402
import asterisk_ari  # noqa: E402


async def _off(*a, **k):
    return None


async def _no_send(*a, **k):
    raise RuntimeError("outbound sending is switched off in this deployment")


# Applied before uvicorn starts the app, so the startup event's jobs are no-ops.
whatsapp.answer_pending = whatsapp.sweep_forever = _off
worker.run_forever = worker.backup_daily
asterisk_ari.listen = _off
whatsapp_web.send_text = whatsapp_web.send_voice = _no_send
for _n in ("send_text", "send_voice"):
    if hasattr(whatsapp, _n):
        setattr(whatsapp, _n, _no_send)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        main.app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level="warning",
    )
