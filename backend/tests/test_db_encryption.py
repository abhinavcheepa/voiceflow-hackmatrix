"""At-rest encryption: when DB_ENCRYPTION_KEY is set, db.py opens the DB with
SQLCipher. Runs in a subprocess because db reads the key at import time."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap

from app import BACKEND


def test_encrypted_db_roundtrip_and_opacity():
    d = tempfile.mkdtemp()
    dbp = os.path.join(d, "enc.db")
    key = "a" * 64

    script = textwrap.dedent(
        f"""
        import os
        os.environ["DB_ENCRYPTION_KEY"] = {key!r}
        os.environ["DB_PATH"] = {dbp!r}
        os.environ["VF_TEST_MODE"] = "1"
        from app.core import db
        db.init()
        db.customer_account_login("enc@example.com", "Enc User", phone="9000000123")
        rows = db.customer_accounts_list()
        assert len(rows) == 1 and rows[0]["email"] == "enc@example.com", rows
        print("ROUNDTRIP_OK")
        """
    )
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=BACKEND)
    assert "ROUNDTRIP_OK" in r.stdout, f"stdout={r.stdout!r} stderr={r.stderr!r}"

    # The file must be unreadable by plain sqlite3 and must not leak the phone.
    try:
        sqlite3.connect(dbp).execute("SELECT * FROM customer_accounts").fetchall()
        raise AssertionError("plain sqlite3 read the encrypted DB")
    except sqlite3.DatabaseError:
        pass
    assert b"9000000123" not in open(dbp, "rb").read()
