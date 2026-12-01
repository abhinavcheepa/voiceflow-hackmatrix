import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8")

conn = sqlite3.connect("backend/voiceflow.db")
print("=== Settings Allowlist ===")
for row in conn.execute("SELECT key, value FROM settings WHERE key='allowlist'"):
    print(row)

print("\n=== All Conversations ===")
for row in conn.execute("SELECT id, name, phone, language, updated_at, agent_id, goal FROM conversations"):
    print(row)

print("\n=== Contacts ===")
for row in conn.execute("SELECT id, name, phone FROM contacts"):
    print(row)

print("\n=== Messages (recent 25) ===")
for row in conn.execute("SELECT id, conversation_id, sender, body, created_at FROM messages ORDER BY id DESC LIMIT 25"):
    print(row)
