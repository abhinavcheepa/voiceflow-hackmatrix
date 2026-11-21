import sqlite3
c = sqlite3.connect('voiceflow.db')
tbls = c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
for n in tbls:
    cnt = c.execute('SELECT COUNT(*) FROM [{}]'.format(n[0])).fetchone()[0]
    print(n[0], cnt)
c.close()

