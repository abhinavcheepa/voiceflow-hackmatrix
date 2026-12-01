import sys
import time
import redis
from app.config import settings


def check_health():
    try:
        r = redis.from_url(settings.REDIS_URL, socket_timeout=3.0)
        val = r.get("voice_core:worker:heartbeat")
        if not val:
            print("Worker health check failed: heartbeat key not found")
            sys.exit(1)
        last_t = float(val)
        delta = time.time() - last_t
        if delta > 15.0:
            print(f"Worker health check failed: heartbeat is stale ({delta:.1f}s ago)")
            sys.exit(1)
        print(f"Worker healthy: last heartbeat {delta:.1f}s ago")
        sys.exit(0)
    except Exception as e:
        print(f"Worker health check exception: {e}")
        sys.exit(1)


if __name__ == "__main__":
    check_health()

