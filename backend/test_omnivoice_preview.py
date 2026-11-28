from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

import omnivoice_preview as bridge


def test_dashboard_forwards_enrollment_preview_and_delete(monkeypatch):
    app = FastAPI()
    app.include_router(bridge.router)
    monkeypatch.setattr(bridge, "API_TOKEN", "qa-owner")
    voice_id = str(uuid4())
    with TestClient(app) as dashboard:
        upstream = AsyncMock(side_effect=[
            httpx.Response(201, json={"id": voice_id}),
            httpx.Response(200, content=b"RIFF-wav"),
            httpx.Response(200, json={"status": "purged"}),
            httpx.Response(422, json={"detail": "Consent phrase did not match."}),
        ])
        monkeypatch.setattr(httpx.AsyncClient, "request", upstream)
        base = "/api/voice/omnivoice"
        files = {"recording": ("owner.wav", b"recorded declaration", "audio/wav")}
        data = {"name": "Owner", "language": "en"}
        assert dashboard.post(base, data=data, files=files).status_code == 201
        first = upstream.await_args_list[0]
        assert first.args == ("POST", bridge.voice_core_client.base_url + "/v1/omnivoice")
        assert first.kwargs["headers"] == bridge.voice_core_client.headers
        assert first.kwargs["files"]["recording"][1] == b"recorded declaration"
        preview = dashboard.post(f"{base}/{voice_id}/preview", json={"text": "प्रणाम", "language": "bho"})
        assert upstream.await_args.kwargs["json"]["language"] == "bho"
        assert preview.content == b"RIFF-wav" and preview.headers["content-type"] == "audio/wav"
        assert dashboard.delete(f"{base}/{voice_id}").json()["status"] == "purged"
        error = dashboard.post(base, data=data, files=files)
        assert error.status_code == 422 and error.json()["detail"] == "Consent phrase did not match."
