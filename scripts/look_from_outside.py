"""Looks at the live site the way a visitor does. Run by .github/workflows/watch.yml, and by hand:
    python scripts/look_from_outside.py https://voiceguru-ai.up.railway.app
Exits with 1 when something is wrong, and GitHub then e-mails the owner."""

import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

SITE = sys.argv[1].rstrip("/")
# address, expected answer, words that must be in it
VISIT = [("/", 200, "VoiceGuru"), ("/app", 200, "VoiceGuru"), ("/pricing", 200, "VoiceGuru"), ("/health/ready", 200, '"db":true'),
         ("/api/stats", 401, ""), ("/api/admin/overview", 401, "")]
ROBOT_NEEDS = 90  # seconds after a start until the app's own robot (watch.py) has looked at everything


def ask(path):
    began = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(SITE + path, headers={"User-Agent": "VoiceGuru robot"}), timeout=40) as r:
            return r.status, r.read().decode("utf-8", "replace"), time.time() - began
    except urllib.error.HTTPError as e:
        return e.code, "", time.time() - began
    except OSError as e:
        return 0, str(e), time.time() - began


for _ in range(6):  # a sleeping site needs some seconds to wake up
    if ask("/health/ready")[0] == 200:
        break
    time.sleep(10)

wrong = []
for path, status, words in VISIT:
    got, text, took = ask(path)
    fine = got == status and words in text and took < 8
    print(f"{'ok   ' if fine else 'WRONG'} {path} {got} in {took:.1f} s")
    if not fine:
        wrong.append(path)

if urlsplit(SITE).scheme == "https":
    host = urlsplit(SITE).hostname
    with ssl.create_default_context().wrap_socket(socket.create_connection((host, 443), 20), server_hostname=host) as s:
        days = (ssl.cert_time_to_seconds(s.getpeercert()["notAfter"]) - time.time()) / 86400
    print(f"{'ok   ' if days > 10 else 'WRONG'} certificate, {days:.0f} days left")
    if days <= 10:
        wrong.append("certificate")

if not wrong:
    time.sleep(ROBOT_NEEDS)
    if json.loads(ask("/health/ready")[1] or "{}").get("checks") is False:
        print("WRONG the app's own robot found something: admin panel, Speed")
        wrong.append("robot")

sys.exit(bool(wrong))
