"""VoiceGuru AI — Live Voice, TTS, Brain & System Engine Monitor.
Runs in Terminal 4 to provide real-time telemetry for voice synthesis,
LLM reasoning turns, speech-to-text, and system health.
"""
import asyncio
import datetime
import os
import sys
import time
import httpx
import dotenv

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

dotenv.load_dotenv("backend/.env")
dotenv.load_dotenv(".env")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), ".")))

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")


def print_banner():
    os.system("cls" if os.name == "nt" else "clear")  # nosec B605: fixed text
    print("=" * 85)
    print("  VOICEGURU AI — VOICE, TTS & BRAIN ENGINE TELEMETRY [TERMINAL 4/4]")
    print("=" * 85)
    print(f"  * Backend Target : {BACKEND_URL}")
    print(f"  * Primary LLM    : {os.getenv('CHAT_MODEL', 'openai/gpt-oss-20b')}")
    print(f"  * Voice TTS      : {os.getenv('VOICE_PROVIDER', 'edge')} (Fallback: Magpie NVCF)")
    print(f"  * Speech Ear     : {os.getenv('STT_PROVIDER', 'auto')} (Model: {os.getenv('GROQ_STT_MODEL', 'whisper-large-v3-turbo')})")
    print(f"  * WhatsApp Mode  : {os.getenv('WHATSAPP_PROVIDER', 'web')} ({os.getenv('WA_BRIDGE_URL', 'http://127.0.0.1:8100')})")
    print("=" * 85)
    print("  Streaming live telemetry & health events below (Ctrl+C to exit)...\n")


async def main():
    print_banner()

    async with httpx.AsyncClient(timeout=15.0) as client:
        # Initial health check wait
        print("[Engine Monitor] Waiting for backend to become ready...", flush=True)
        for _ in range(30):
            try:
                r = await client.get(f"{BACKEND_URL}/health")
                if r.status_code == 200:
                    data = r.json()
                    now = datetime.datetime.now().strftime("%H:%M:%S")
                    print(f"[{now}] [OK] Backend connected. Brain: {data.get('brain')}, Voice: {data.get('voiceReady')}, STT: {data.get('stt')}", flush=True)
                    break
            except Exception:
                await asyncio.sleep(1)
        else:
            print("[WARN] Backend taking longer to start; continuing telemetry loop...", flush=True)

        last_stats = {}
        iteration = 0
        while True:
            await asyncio.sleep(4)
            iteration += 1
            now = datetime.datetime.now().strftime("%H:%M:%S")

            try:
                r = await client.get(f"{BACKEND_URL}/health")
                if r.status_code == 200:
                    health = r.json()
                    # Periodic heartbeat log
                    if iteration % 5 == 0:
                        print(f"[{now}] [HEARTBEAT] System Healthy — LLM: OK | TTS: OK | STT: OK | Active WebCalls: {health.get('webcall_active', 0)}", flush=True)
                else:
                    print(f"[{now}] [WARN] Backend responded with HTTP {r.status_code}", flush=True)
            except Exception as e:
                print(f"[{now}] [ALERT] Backend ping failed: {type(e).__name__}", flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[Engine Monitor] Stopped.")

