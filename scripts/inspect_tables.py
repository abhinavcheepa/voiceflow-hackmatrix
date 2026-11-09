import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8")
conn = sqlite3.connect("backend/voiceflow.db")

tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' and name not like 'sqlite_%'").fetchall()]
print("Tables:", tables)

for t in tables:
    count = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"\n--- Table {t} ({count} rows) ---")
    rows = conn.execute(f"SELECT * FROM {t} LIMIT 10").fetchall()
    for r in rows:
        print(r)

