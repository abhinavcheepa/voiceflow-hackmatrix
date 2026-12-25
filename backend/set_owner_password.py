"""Set a new password for the main owner's login. Run it on the machine the app runs on."""
from getpass import getpass

from dotenv import load_dotenv

load_dotenv()

import auth  # noqa: E402
import db  # noqa: E402


def set_password(password: str) -> str:
    """Save the password and return the login ID it belongs to."""
    if len(password) < 8:
        raise SystemExit("Password kam se kam 8 akshar ka rakhein. Kuch nahi badla.")
    with db._platform_connect() as conn:
        row = conn.execute("UPDATE users SET password_hash = ? WHERE tenant_id = 'default' RETURNING username",
                           (auth.hash_passphrase(password),)).fetchone()
    if row is None:
        raise SystemExit("Main owner ka account nahi mila. Kuch nahi badla.")
    return row["username"]


if __name__ == "__main__":
    print("Likhte waqt password screen par nahi dikhega, ye normal hai.")
    first = getpass("Naya password: ").strip()
    if first != getpass("Wahi password dobara: ").strip():
        raise SystemExit("Dono password alag hain. Kuch nahi badla, dobara chalayein.")
    print(f"Ho gaya. Login ID: {set_password(first)}")
