import sqlite3

conn = sqlite3.connect("backend/voiceflow.db")
print("bookings columns:", [c[1] for c in conn.execute("PRAGMA table_info(bookings)").fetchall()])
conn.close()

