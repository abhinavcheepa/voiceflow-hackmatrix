import sqlite3

conn = sqlite3.connect("backend/voiceflow.db")
print("All settings:")
for r in conn.execute("SELECT key, value FROM settings"):
    print(r)
conn.close()

