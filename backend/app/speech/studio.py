"""VoiceStudio's local production workspace and speech API."""
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.security import webcall_gate

router = APIRouter(prefix="/api/studio")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
TTS = "voicestudio"
ASR = "voicestudio-asr"


def _url(variable: str, default: str = "") -> str:
    value = (os.getenv(variable) or default).rstrip("/")
    parts = urlsplit(value)
    if value and (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
                  or parts.password or parts.query or parts.fragment):
        raise ValueError(f"{variable} must be an HTTP(S) service URL without credentials or a query.")
    return value


def _service_url() -> str:
    configured = _url("VOICESTUDIO_URL")
    if configured:
        return configured
    record_dir = os.getenv("VOICESTUDIO_USER_DATA")
    if not record_dir and os.name == "nt" and os.getenv("APPDATA"):
        record_dir = Path(os.environ["APPDATA"]) / "VoiceStudio"
    if record_dir:
        # The desktop supervisor publishes its actual port. Only a local
        # desktop record can override the loopback default automatically.
        try:
            record = json.loads((Path(record_dir) / "backend.json").read_text(encoding="utf-8"))
            url = urlsplit(record["url"])
            if (record.get("schema") == 1 and not record.get("remote") and url.scheme == "http"
                    and url.hostname in LOOPBACK and not url.username and not url.password and url.port):
                return f"http://{url.netloc}"
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return "http://127.0.0.1:3900"


def _client(timeout: float) -> httpx.AsyncClient:
    token = os.getenv("VOICESTUDIO_API_KEY", "")
    return httpx.AsyncClient(base_url=_service_url(),
                             headers={"Authorization": f"Bearer {token}"} if token else {},
                             timeout=httpx.Timeout(timeout, connect=3), trust_env=False)


class StudioError(RuntimeError):
    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def _object(response) -> dict:
    try:
        value = response.json()
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise StudioError("VoiceStudio returned an invalid API response.", 502)
    return value


async def _request(client, method, path, **kwargs):
    try:
        response = await client.request(method, path, **kwargs)
    except httpx.TimeoutException as e:
        raise StudioError("VoiceStudio timed out. Check its job queue and model status.", 504) from e
    except httpx.RequestError as e:
        raise StudioError("VoiceStudio is offline. Start the desktop app or its local service.") from e
    if not response.is_success:
        try:
            body = response.json()
            detail = body.get("detail") or body.get("error", {}).get("message")
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("code")
        except (ValueError, AttributeError):
            detail = None
        raise StudioError(str(detail or f"VoiceStudio returned HTTP {response.status_code}")[:400], response.status_code)
    return response


async def models() -> list[dict]:
    # The first inventory probes the installed native engines on CPU hosts.
    async with _client(90) as client:
        _, response = await asyncio.gather(_identity(client), _request(client, "GET", "/v1/models"))
    payload = _object(response)
    if payload.get("object") != "list" or not isinstance(payload.get("data"), list):
        raise StudioError("The configured service did not return a VoiceStudio model list.")
    return payload["data"]


async def _identity(client) -> dict:
    response = await _request(client, "GET", "/.well-known/voicestudio-speech")
    identity = _object(response)
    if identity.get("protocol") != "voicestudio.speech.v1":
        raise StudioError("The configured service did not identify itself as VoiceStudio.")
    return identity


async def voices() -> list[dict]:
    async with _client(90) as client:
        response = await _request(client, "GET", "/v1/audio/voices")
    result = [{"id": "default", "name": "Engine default", "language": "engine", "description": "Uses the active VoiceStudio engine"}]
    profiles = _object(response).get("voices")
    if not isinstance(profiles, list):
        raise StudioError("VoiceStudio returned an invalid voice library.", 502)
    for item in profiles:
        if isinstance(item, dict) and item.get("type") == "profile" and item.get("voice_id") and item.get("name"):
            result.append({"id": item["voice_id"], "name": item["name"], "language": item.get("language") or "multi",
                           "description": "VoiceStudio profile"})
    return result


async def speak(text: str, voice: str, language: str) -> bytes:
    async with _client(300) as client:
        response = await _request(client, "POST", "/v1/audio/speech", json={
            "model": "tts-1", "input": text, "voice": voice or "default",
            "language": language, "response_format": "mp3",
        })
    if not response.content or not response.headers.get("content-type", "").startswith("audio/"):
        raise StudioError("VoiceStudio returned no playable audio.", 502)
    return response.content


async def transcribe(audio: bytes, filename: str, language: str | None, prompt: str) -> str:
    data = {"model": "whisper-1", "response_format": "json"}
    if language:
        data["language"] = language
    if prompt:
        data["prompt"] = prompt
    async with _client(180) as client:
        response = await _request(client, "POST", "/v1/audio/transcriptions", data=data,
                                  files={"file": (filename, audio, "application/octet-stream")})
    text = _object(response).get("text")
    if not isinstance(text, str):
        raise StudioError("VoiceStudio returned an invalid transcript.", 502)
    return text


def _desktop_exe() -> Path | None:
    if os.name != "nt":
        return None
    local = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    candidates = [local / "VoiceStudio" / "VoiceStudio.exe",
                  Path(os.environ["ProgramFiles"]) / "VoiceStudio" / "VoiceStudio.exe"]
    if custom := os.getenv("VOICESTUDIO_DESKTOP_EXE"):
        candidates.insert(0, Path(custom))
    return next((p for p in candidates if p.is_absolute() and p.is_file()), None)


def _on_desktop(request: Request) -> bool:
    origin = request.headers.get("origin")
    peer = webcall_gate.get_real_client_ip(request)
    if peer.lower().startswith("::ffff:"):
        try:
            peer = str(ipaddress.IPv6Address(peer).ipv4_mapped)
        except ValueError:
            return False
    try:
        local_origin = not origin or urlsplit(origin).hostname in LOOPBACK
        return request.url.hostname in LOOPBACK and peer in LOOPBACK and local_origin
    except ValueError:
        return False


@router.get("/status")
async def status(request: Request) -> dict:
    local = _on_desktop(request)
    state = {"online": False, "web": False, "embeddable": False, "workspaceUrl": None, "version": None,
             "desktop": local and _desktop_exe() is not None, "detail": ""}
    try:
        public_url = _url("VOICESTUDIO_PUBLIC_URL")
        if not public_url and local and urlsplit(_service_url()).hostname in LOOPBACK:
            public_url = _service_url()
        if urlsplit(public_url).hostname in LOOPBACK and request.url.hostname not in LOOPBACK:
            public_url = ""
        state["workspaceUrl"] = public_url or None
        async with _client(6) as client:
            identity = await _identity(client)
            state["online"] = True
            state["version"] = identity.get("service_version")
            if not public_url:
                state["detail"] = "Set VOICESTUDIO_PUBLIC_URL to open this studio from the dashboard."
                return state
            root = await _request(client, "GET", "/")
        state["web"] = "text/html" in root.headers.get("content-type", "") and 'id="root"' in root.text
        if not state["web"]:
            state["detail"] = "This service needs the VoiceStudio web editor or desktop app for production tools."
        csp = root.headers.get("content-security-policy", "").lower()
        state["embeddable"] = state["web"] and not root.headers.get("x-frame-options") and "frame-ancestors" not in csp
    except (StudioError, ValueError) as e:
        state["detail"] = str(e)
    return state


@router.post("/desktop")
def open_desktop(request: Request) -> dict:
    if not _on_desktop(request):
        raise HTTPException(403, "Open desktop tools on the VoiceGuru host.")
    exe = _desktop_exe()
    if not exe:
        raise HTTPException(404, "VoiceStudio Desktop is not installed on this computer.")
    # A user gesture opens the interactive workspace. No URL, command or desktop
    # arguments are accepted from the browser.
    subprocess.Popen([str(exe)], cwd=exe.parent, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"opened": True}
