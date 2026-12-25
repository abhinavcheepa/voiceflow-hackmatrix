"""One-time: give the existing business a multi-user login WITHOUT moving its data.

The original business keeps tenant_id "default", which the auth middleware does
NOT redirect — so it goes on using the existing voiceflow.db (all 400+ calls and
conversations, AND the live WhatsApp/voice pipeline, which runs without a session
and therefore also uses the default DB). Every NEW signup instead gets its own
"t_..." tenant with a fresh, physically separate DB file.

So this script only creates the owner's user row in the central platform DB; it
does not touch voiceflow.db, and it is safe to run while the backend is running.
It prints the owner login once.
"""
import secrets
import sys
from pathlib import Path

from dotenv import load_dotenv

# Load the same .env the backend uses, so DB_ENCRYPTION_KEY is set before db imports.
_base = Path(__file__).resolve().parent
if (_base / ".env").is_file():
    load_dotenv(_base / ".env")
if (_base.parent / ".env").is_file():
    load_dotenv(_base.parent / ".env")
load_dotenv()

import auth
import db


def _default_owner_exists() -> bool:
    with db._platform_connect() as c:
        return bool(c.execute("SELECT 1 FROM users WHERE tenant_id = 'default'").fetchone())


def main() -> None:
    db.init_platform()

    if _default_owner_exists():
        print("The existing business already has an owner login — nothing to do.")
        return

    username = "owner"
    email = "owner@voiceflow.local"
    password = secrets.token_urlsafe(9)  # ~12 chars, strong
    if not db.create_user(email, username, auth.hash_passphrase(password), "default", verified=1):
        print("Could not create owner user ('owner' / that email may be taken). Aborting.")
        sys.exit(1)

    bar = "=" * 54
    print(bar)
    print("DONE — your existing business now logs in with:")
    print(f"  Username : {username}")
    print(f"  Email    : {email}")
    print(f"  Password : {password}")
    print(bar)
    print("Login with EITHER the username or the email, plus the password.")


if __name__ == "__main__":
    main()
