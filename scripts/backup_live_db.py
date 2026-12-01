import os
import sqlite3
from datetime import datetime, timezone

src_path = "backend/voiceflow.db"
timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
dst_path = f"backend/voiceflow.db.backup_{timestamp}"

src = sqlite3.connect(src_path)
dst = sqlite3.connect(dst_path)
with dst:
    src.backup(dst)
dst.close()
src.close()

print(f"SUCCESS: Backup created at {dst_path} (size: {os.path.getsize(dst_path)} bytes)")

