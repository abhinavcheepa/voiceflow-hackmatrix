"""Secret material for calling. Keys come from deployment secrets, never dashboard input."""
import base64
import hashlib
import hmac
import os
import secrets

from Crypto.Cipher import AES


def _key(name: str) -> bytes:
    try:
        key = base64.b64decode(os.environ[name], validate=True)
    except (KeyError, ValueError):
        raise RuntimeError(f"{name} requires a random 32-byte base64 deployment secret") from None
    if len(key) != 32 or len(set(key)) < 8:
        raise RuntimeError(f"{name} requires a random 32-byte base64 deployment secret")
    return key


def seal(tenant: str, reference: str, secret: bytes) -> bytes:
    key = _key("CALLING_ENCRYPTION_KEY")
    nonce = secrets.token_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    cipher.update(f"{tenant}/{reference}".encode())
    ciphertext, tag = cipher.encrypt_and_digest(secret)
    return nonce + tag + ciphertext


def unseal(tenant: str, reference: str, envelope: bytes) -> bytes:
    cipher = AES.new(_key("CALLING_ENCRYPTION_KEY"), AES.MODE_GCM, nonce=envelope[:12])
    cipher.update(f"{tenant}/{reference}".encode())
    return cipher.decrypt_and_verify(envelope[28:], envelope[12:28])


def caller_identity(tenant: str, number: str | None) -> tuple[str | None, str | None]:
    if not number:
        return None, None
    digest = hmac.new(_key("CALLING_CALLER_HASH_KEY"), f"{tenant}/{number}".encode(), hashlib.sha256).hexdigest()
    return "***" + number[-4:], digest
