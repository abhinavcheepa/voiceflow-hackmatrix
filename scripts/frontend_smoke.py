"""Documented frontend/proxy smoke script (F147) when Playwright is unavailable.

Covers against the running Vite (:5174) -> Backend (:8000) proxy:
  1. Direct URL without credentials -> 401
  2. Login via POST /api/auth/login -> HttpOnly vf_session cookie
  3. Calls list via GET /api/calls
  4. Play recording via signed URL -> 200
  5. Play cloned audio via signed URL -> 200
  6. Expired signed link -> 401
"""
import argparse
import os
import sys
from pathlib import Path
import httpx

BASE_URL = os.environ.get("VF_FRONTEND_URL", "http://127.0.0.1:5174")
TOKEN = os.environ.get("VF_SMOKE_TOKEN", "")


def seed_smoke_env(smoke_dir: str) -> None:
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / "backend"))
    sdir = Path(smoke_dir)
    rec_dir = sdir / "rec"
    clone_dir = sdir / "clones"
    rec_dir.mkdir(parents=True, exist_ok=True)
    clone_dir.mkdir(parents=True, exist_ok=True)
    os.environ["DB_PATH"] = str(sdir / "smoke.db")
    os.environ["RECORDINGS_DIR"] = str(rec_dir)
    import cloning
    import db
    db.DB_PATH = str(sdir / "smoke.db")
    cloning.CLONED_AUDIO_DIR = clone_dir
    db.init()
    with db.connect() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO calls
               (id, name, phone, language, intent, duration_sec, outcome, status,
                recording_url, record_url, tenant_id, started_at)
               VALUES ('CALL-SMK', 'Smoke', '919999900000', 'Hindi', 'Support', 10,
                       'Answered', 'ended', '/api/calls/CALL-SMK/recording',
                       '/api/calls/CALL-SMK/record.txt', 'tenant_a', '2026-11-29T00:00:00Z')"""
        )
    (rec_dir / "CALL-SMK.mp3").write_bytes(b"ID3-SMOKE-MP3")
    (rec_dir / "CALL-SMK.txt").write_text("Smoke transcript", encoding="utf-8")
    (clone_dir / "smk.mp3").write_bytes(b"ID3-CLONE-MP3")
    db.save_cloned_audio("c1", "hi", "smk.mp3", str(clone_dir / "smk.mp3"), 13, tenant_id="tenant_a")
    print(f"[SEED] Isolated smoke DB & media created in {sdir}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", help="Seed isolated smoke DB and media directory then exit")
    args = parser.parse_args()
    if args.seed:
        seed_smoke_env(args.seed)
        return 0
    if not TOKEN:
        print("Set VF_SMOKE_TOKEN to run smoke test", file=sys.stderr)
        return 2

    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        # 1. Direct URL without credentials -> 401
        r_unauth = client.get("/api/calls")
        assert r_unauth.status_code == 401, f"Expected 401 unauth /api/calls, got {r_unauth.status_code}"
        print("[PASS] 1. Direct /api/calls without credentials -> 401")

        # 2. Login via Vite proxy -> sets vf_session HttpOnly cookie
        r_login = client.post("/api/auth/login", json={"token": TOKEN, "tenant_id": "tenant_a"})
        assert r_login.status_code == 200, f"Login failed: {r_login.status_code} {r_login.text}"
        assert "vf_session" in client.cookies, "vf_session cookie not set"
        print("[PASS] 2. Login via POST /api/auth/login -> 200 (vf_session cookie set)")

        # 3. Calls list using session cookie
        r_calls = client.get("/api/calls")
        assert r_calls.status_code == 200, f"GET /api/calls failed: {r_calls.status_code}"
        calls = r_calls.json()
        assert len(calls) >= 1 and calls[0].get("recordingUrl"), "Expected at least 1 call with signed recordingUrl"
        rec_url = calls[0]["recordingUrl"]
        print(f"[PASS] 3. GET /api/calls -> 200 ({len(calls)} call(s))")

        # 4. Play recording through signed URL (fresh unauthenticated client!)
        with httpx.Client(base_url=BASE_URL, timeout=10.0) as media_client:
            r_rec = media_client.get(rec_url)
            assert r_rec.status_code == 200 and r_rec.content.startswith(b"ID3"), f"Signed recording failed: {r_rec.status_code}"
            print("[PASS] 4. Play recording via signed URL -> 200")

            # 5. Play cloned audio through signed URL
            r_clones = client.get("/api/voice/cloned-audios")
            assert r_clones.status_code == 200 and len(r_clones.json()) >= 1
            play_url = r_clones.json()[0]["playUrl"]
            r_play = media_client.get(play_url)
            assert r_play.status_code == 200 and r_play.content.startswith(b"ID3"), f"Signed clone play failed: {r_play.status_code}"
            print("[PASS] 5. Play cloned audio via signed URL -> 200")

            # 6. Tampered / expired signed URL rejected -> 401
            bad_url = rec_url.replace("exp=", "exp=1000000&orig_exp=")
            r_exp = media_client.get(bad_url)
            assert r_exp.status_code == 401, f"Expected 401 for expired/tampered link, got {r_exp.status_code}"
            print("[PASS] 6. Expired/tampered signed link rejected -> 401")

            # 7. Direct recording URL without credentials or signature rejected -> 401
            bare_path = rec_url.split("?", 1)[0]
            r_bare = media_client.get(bare_path)
            assert r_bare.status_code == 401, f"Expected 401 for unsigned recording URL, got {r_bare.status_code}"
            print("[PASS] 7. Direct unsigned recording URL rejected -> 401")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
