"""Set a new password for the main owner's login. Run it on the machine the app runs on."""
from getpass import getpass

from dotenv import load_dotenv

load_dotenv()

from app.security import auth  # noqa: E402
from app.core import db  # noqa: E402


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


def ask() -> str:
    """Ask in a small window that shows the typing: hidden typing saved a wrong password unnoticed."""
    try:
        import tkinter
        from tkinter import messagebox, simpledialog
        root = tkinter.Tk()
    except Exception:  # a server has no screen
        first = getpass("Naya password (likhte waqt nahi dikhega): ").strip()
        if first != getpass("Wahi password dobara: ").strip():
            raise SystemExit("Dono password alag hain. Kuch nahi badla, dobara chalayein.")
        return first
    root.withdraw()
    root.after(300, lambda: [w.attributes("-topmost", True) for w in root.winfo_children()])
    text = "Admin panel ka naya password likhein (kam se kam 8 akshar).\nJo likhenge wo yahan dikhega. Yaad rakhein, phir OK dabayein."
    while (answer := simpledialog.askstring("VoiceGuru", text, parent=root)) is not None and len(answer.strip()) < 8:
        messagebox.showwarning("VoiceGuru", "Password kam se kam 8 akshar ka rakhein.", parent=root)
    root.destroy()
    if answer is None:
        raise SystemExit("Kuch nahi badla.")
    return answer.strip()


if __name__ == "__main__":
    print(f"Ho gaya. Login ID: {set_password(ask())}")
