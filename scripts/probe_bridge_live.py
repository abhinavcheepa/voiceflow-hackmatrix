import os
import subprocess
import sys
import time
import httpx
from dotenv import load_dotenv

load_dotenv("backend/.env")
token = os.getenv("WA_BRIDGE_TOKEN") or os.getenv("BRIDGE_SECRET")
print(f"Loaded token (length: {len(token) if token else 0})", flush=True)

bridge_dir = os.path.abspath("wa-bridge")
proc = subprocess.Popen(
    ["node", "index.js"],
    cwd=bridge_dir,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    bufsize=1
)

print(f"Bridge process started with PID {proc.pid}", flush=True)

max_wait = 60
status_data = None

try:
    for i in range(max_wait):
        time.sleep(1)
        try:
            r = httpx.get("http://127.0.0.1:8100/status", headers={"X-Bridge-Token": token}, timeout=1.5)
            if r.status_code == 200:
                status_data = r.json()
                print(f"[{i+1}s] GET /status -> 200 OK: status={status_data.get('status')} me={status_data.get('me')}", flush=True)
                if status_data.get("status") in ("qr", "ready", "connected"):
                    print("RAW STATUS JSON:", status_data, flush=True)
                    break
            else:
                print(f"[{i+1}s] GET /status -> {r.status_code}: {r.text}", flush=True)
        except Exception as e:
            print(f"[{i+1}s] waiting for bridge HTTP... ({type(e).__name__})", flush=True)
            if proc.poll() is not None:
                print(f"Bridge exited with code {proc.returncode}!", flush=True)
                out, _ = proc.communicate()
                print("Bridge Output:\n", out, flush=True)
                break
finally:
    print("Terminating bridge probe process...", flush=True)
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()

print("PROBE FINISHED.", flush=True)
