"""Owner-dashboard bridge for the tenant-scoped voice-core preview workspace."""
from uuid import UUID

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from typing import Literal

from auth import API_TOKEN
from upload_security import read_bounded
from voice_core_client import voice_core_client

router = APIRouter(prefix="/api/voice/omnivoice")


async def _core(method, path="", **kwargs):
    if not API_TOKEN:
        raise HTTPException(503, "Set a dashboard API_TOKEN before managing personal voice recordings.")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(240.0, connect=5.0)) as client:
            response = await client.request(
                method, f"{voice_core_client.base_url}/v1/omnivoice{path}",
                headers=voice_core_client.headers, **kwargs,
            )
    except httpx.RequestError as exc:
        raise HTTPException(503, "Cannot reach the voice-core preview service.") from exc
    if response.is_error:
        if response.status_code == 401:
            raise HTTPException(503, "Configure the dashboard's voice-core tenant key.")
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = None
        raise HTTPException(response.status_code, detail if isinstance(detail, str) else "Voice-core rejected the preview request.")
    return response


@router.get("")
async def workspace():
    return (await _core("GET")).json()


@router.post("", status_code=201)
async def enroll(name: str = Form(..., min_length=1, max_length=80),
                 language: Literal["hi", "en"] = Form(...), recording: UploadFile = File(...)):
    content = await read_bounded(recording, 4 * 1024 * 1024)
    result = await _core("POST", data={"name": name, "language": language},
                         files={"recording": ("consent", content, "application/octet-stream")})
    return result.json()


class Preview(BaseModel):
    text: str = Field(min_length=1, max_length=240)
    language: str = Field(default="hi", pattern=r"^[a-z]{2,3}$")


@router.post("/{voice_id}/preview")
async def preview(voice_id: UUID, payload: Preview):
    result = await _core("POST", f"/{voice_id}/preview", json=payload.model_dump())
    return Response(result.content, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/{voice_id}")
async def remove(voice_id: UUID):
    return (await _core("DELETE", f"/{voice_id}")).json()
