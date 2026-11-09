import sqlite3

conn = sqlite3.connect("backend/voiceflow.db")
row = conn.execute("SELECT value FROM settings WHERE key='auto_reply_allowlist'").fetchone()
print("Before:", row)

conn.execute("UPDATE settings SET value='918815380060' WHERE key='auto_reply_allowlist'")
conn.commit()

row_after = conn.execute("SELECT value FROM settings WHERE key='auto_reply_allowlist'").fetchone()
print("After:", row_after)
conn.close()
