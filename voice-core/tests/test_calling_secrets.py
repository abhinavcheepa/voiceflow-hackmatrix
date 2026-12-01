import base64

import pytest

from app.core.calling_secrets import caller_identity, seal, unseal


def test_tenant_bound_encryption_and_minimised_caller(monkeypatch):
    from secrets import token_bytes
    for name in ("CALLING_ENCRYPTION_KEY", "CALLING_CALLER_HASH_KEY"):
        monkeypatch.setenv(name, base64.b64encode(token_bytes(32)).decode())
    sample = b"synthetic-trunk-test-key"
    encrypted = seal("shop-a", "trunk-a", sample)
    assert sample not in encrypted
    assert unseal("shop-a", "trunk-a", encrypted) == sample
    with pytest.raises(ValueError):
        unseal("shop-b", "trunk-a", encrypted)
    with pytest.raises(ValueError):
        unseal("shop-a", "trunk-b", encrypted)
    masked, digest = caller_identity("shop-a", "+12025550123")
    assert masked == "***0123"
    assert digest != caller_identity("shop-b", "+12025550123")[1]
    assert caller_identity("shop-a", None) == (None, None)
    for bad in ("not-valid-base64", base64.b64encode(bytes(32)).decode()):
        monkeypatch.setenv("CALLING_ENCRYPTION_KEY", bad)
        with pytest.raises(RuntimeError, match="32-byte"):
            seal("shop-a", "trunk-a", sample)
