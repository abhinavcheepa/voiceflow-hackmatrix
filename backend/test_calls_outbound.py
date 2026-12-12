"""Offline tests for POST /api/calls/outbound E.164 validation, opt-out check, and hourly rate limiting."""
from __future__ import annotations

import os
import sys
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(__file__))

import auth
import db
import main
import opt_out
import vapi


@pytest.fixture
def calls_client(tmp_path, monkeypatch):
    db_file = str(tmp_path / "calls_outbound.db")
    monkeypatch.setattr(db, "DB_PATH", db_file)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setattr(auth, "API_TOKEN", "")
    vapi.outbound_rate_limiter.reset()
    db.init()
    return TestClient(main.app)


@pytest.mark.parametrize(
    "bad_number",
    [
        "9812345678",
        "+0123456789",
        "+91123",
        "+1234567890123456",
        "",
        "   ",
        "+91abcdefgh",
        "+919812345678\n",
    ],
)
def test_outbound_rejects_invalid_e164_without_calling_vapi(calls_client, monkeypatch, bad_number):
    mock_create = AsyncMock(return_value={"id": "call-should-not-happen"})
    monkeypatch.setattr(vapi, "create_call", mock_create)

    resp = calls_client.post("/api/calls/outbound", json={"number": bad_number})
    assert resp.status_code == 422
    assert "E.164" in resp.json()["detail"]
    assert mock_create.await_count == 0


def test_outbound_blocks_opted_out_number_without_calling_vapi(calls_client, monkeypatch):
    # Customer opted out via WhatsApp STOP -> stored in opt_outs normalized as digits
    db.opt_out("+919812345678", reason="user_requested")
    assert opt_out.is_number_opted_out("+91 98123-45678", channel="voice") is True

    mock_create = AsyncMock(return_value={"id": "call-should-not-happen"})
    monkeypatch.setattr(vapi, "create_call", mock_create)

    resp = calls_client.post("/api/calls/outbound", json={"number": "+91 98123-45678"})
    assert resp.status_code in (403, 409)
    assert mock_create.await_count == 0


def test_outbound_allows_valid_e164_and_strips_spaces_and_dashes(calls_client, monkeypatch):
    mock_create = AsyncMock(return_value={"id": "call-ok-1", "status": "queued"})
    monkeypatch.setattr(vapi, "create_call", mock_create)

    resp = calls_client.post("/api/calls/outbound", json={"number": "+91 98123-45678"})
    assert resp.status_code == 200
    assert resp.json()["id"] == "call-ok-1"
    mock_create.assert_awaited_once_with("+919812345678")


def test_outbound_hourly_rate_limit_blocks_21st_call_and_sets_retry_after(calls_client, monkeypatch):
    monkeypatch.delenv("OUTBOUND_CALLS_PER_HOUR", raising=False)
    mock_create = AsyncMock(return_value={"id": "call-ok"})
    monkeypatch.setattr(vapi, "create_call", mock_create)

    # Rejected inputs must not consume hourly quota
    assert calls_client.post("/api/calls/outbound", json={"number": "invalid"}).status_code == 422
    db.opt_out("+919800000099")
    assert calls_client.post("/api/calls/outbound", json={"number": "+919800000099"}).status_code in (403, 409)

    for i in range(20):
        resp = calls_client.post("/api/calls/outbound", json={"number": f"+919812345{i:03d}"})
        assert resp.status_code == 200, f"call {i + 1} unexpectedly failed: {resp.text}"

    # Call #21 within the hour hits 429 + Retry-After header and never calls Vapi
    blocked = calls_client.post("/api/calls/outbound", json={"number": "+919812345999"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    assert int(blocked.headers["Retry-After"]) >= 1
    assert mock_create.await_count == 20


def test_outbound_rate_limiter_sliding_window_expires(monkeypatch):
    limiter = vapi.OutboundCallRateLimiter(window_seconds=3600.0)
    monkeypatch.setenv("OUTBOUND_CALLS_PER_HOUR", "2")

    assert limiter.check_and_record(now=1000.0) is None
    assert limiter.check_and_record(now=1100.0) is None
    retry = limiter.check_and_record(now=1200.0)
    assert retry == 3400

    # Once first timestamp (1000.0) slides out of the 3600s window, call succeeds again
    assert limiter.check_and_record(now=4600.1) is None
