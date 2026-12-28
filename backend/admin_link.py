"""Lets the owner's laptop, and nothing else, use the admin panel of the public server.

The laptop keeps a private key that never leaves it. The public server knows only the other half
(ADMIN_PUBLIC_KEY), which can check a signature but never make one, so nobody who gets into the
server's settings, the repo or the owner's login can open the panel from somewhere else.
"""

import base64
import hashlib
import os
import time

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".admin_key")
GOOD_FOR_SECONDS = 60
MAX_BODY = 100_000
_seen: dict[str, float] = {}  # signatures already used, so a copied request cannot be sent again


def _signed_text(when: str, method: str, target: str, body: bytes) -> bytes:
    return "\n".join((when, method, target, hashlib.sha256(body).hexdigest())).encode()


def _private_key() -> Ed25519PrivateKey:
    if not os.path.exists(KEY_FILE):
        with open(os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(base64.b64encode(Ed25519PrivateKey.generate().private_bytes_raw()))
    with open(KEY_FILE, "rb") as f:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(f.read()))


def public_key() -> str:
    return base64.b64encode(_private_key().public_key().public_bytes_raw()).decode()


def headers(method: str, target: str, body: bytes = b"") -> dict[str, str]:
    when = f"{time.time():.3f}"
    signature = _private_key().sign(_signed_text(when, method, target, body))
    return {"X-Admin-Time": when, "X-Admin-Signature": base64.b64encode(signature).decode()}


async def ask_live(http: httpx.AsyncClient, method: str, target: str, body: bytes = b"") -> httpx.Response:
    return await http.request(method, os.environ["LIVE_ADMIN_URL"].rstrip("/") + target, content=body, timeout=25,
                              headers={**headers(method, target, body), "Content-Type": "application/json"})


async def from_the_owner(request) -> bool:
    """True if the owner's laptop signed exactly this request within the last minute, and it is new."""
    signature, when = request.headers.get("x-admin-signature", ""), request.headers.get("x-admin-time", "")
    trusted = os.getenv("ADMIN_PUBLIC_KEY", "").strip()
    if not (signature and when and trusted):
        return False
    try:
        if abs(time.time() - float(when)) > GOOD_FOR_SECONDS or int(request.headers.get("content-length") or 0) > MAX_BODY:
            return False
        query = request.url.query
        target = request.scope["path"] + (f"?{query}" if query else "")
        Ed25519PublicKey.from_public_bytes(base64.b64decode(trusted)).verify(
            base64.b64decode(signature), _signed_text(when, request.method, target, await request.body()))
    except (InvalidSignature, ValueError):
        return False
    for old in [s for s, t in _seen.items() if t < time.time() - 2 * GOOD_FOR_SECONDS]:
        del _seen[old]
    if signature in _seen:
        return False
    _seen[signature] = time.time()
    return True


if __name__ == "__main__":  # what to put in ADMIN_PUBLIC_KEY on the public server; it is not a secret
    print(public_key())
