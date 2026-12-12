import os
import logging
import urllib.parse
from typing import Any, Optional
import httpx

log = logging.getLogger("voiceflow.outbound_http")

# Policy switches from environment
ALLOW_EXTERNAL_STT = os.getenv("ALLOW_EXTERNAL_STT", "false").lower() in ("true", "1", "yes")
ALLOW_EXTERNAL_LLM = os.getenv("ALLOW_EXTERNAL_LLM", "false").lower() in ("true", "1", "yes")
ALLOW_EXTERNAL_TTS = os.getenv("ALLOW_EXTERNAL_TTS", "false").lower() in ("true", "1", "yes")
ALLOW_EXTERNAL_TELEPHONY = os.getenv("ALLOW_EXTERNAL_TELEPHONY", "false").lower() in ("true", "1", "yes")
ALLOW_EXTERNAL_WEB_CRAWL = os.getenv("ALLOW_EXTERNAL_WEB_CRAWL", "false").lower() in ("true", "1", "yes")

LOCAL_ALLOWED_HOSTS = {
    "localhost",
    "127.0.0.1",
    "::1",
    "voice-core-api",
    "voice-core-worker",
    "voice-core-postgres",
    "voice-core-redis",
    "voice-core-minio",
    "postgres",
    "redis",
    "minio",
    "ollama",
    "vllm",
    "host.docker.internal",
    "wa-bridge",
}


def check_outbound_url_policy(url: str, purpose: str = "general") -> None:
    """Validates that destination URL conforms to outbound policy switches."""
    if purpose == "crawl":
        if not ALLOW_EXTERNAL_WEB_CRAWL:
            raise RuntimeError("Website crawling blocked by policy (ALLOW_EXTERNAL_WEB_CRAWL=false).")
        return  # site_fetch validates and pins the destination before connecting.

    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()

    if host in LOCAL_ALLOWED_HOSTS:
        return

    # Check specific purpose or external switches
    if purpose == "stt" and not ALLOW_EXTERNAL_STT:
        raise RuntimeError(f"Outbound STT to external host '{host}' blocked by policy (ALLOW_EXTERNAL_STT=false).")
    elif purpose == "llm" and not ALLOW_EXTERNAL_LLM:
        raise RuntimeError(f"Outbound LLM to external host '{host}' blocked by policy (ALLOW_EXTERNAL_LLM=false).")
    elif purpose == "tts" and not ALLOW_EXTERNAL_TTS:
        raise RuntimeError(f"Outbound TTS to external host '{host}' blocked by policy (ALLOW_EXTERNAL_TTS=false).")
    elif purpose in ("telephony", "vapi") and not ALLOW_EXTERNAL_TELEPHONY:
        raise RuntimeError(f"Outbound Telephony to external host '{host}' blocked by policy (ALLOW_EXTERNAL_TELEPHONY=false).")
    elif not (ALLOW_EXTERNAL_STT or ALLOW_EXTERNAL_LLM or ALLOW_EXTERNAL_TTS or ALLOW_EXTERNAL_TELEPHONY):
        raise RuntimeError(f"Outbound HTTP to external host '{host}' blocked by strict offline policy.")


class PolicyTransport(httpx.AsyncBaseTransport):
    """Async transport wrapper enforcing policy checks on all outgoing HTTP requests."""
    def __init__(self, wrapped_transport: Optional[httpx.AsyncBaseTransport] = None, purpose: str = "general"):
        self.wrapped = wrapped_transport or httpx.AsyncHTTPTransport()
        self.purpose = purpose

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        check_outbound_url_policy(str(request.url), purpose=self.purpose)
        return await self.wrapped.handle_async_request(request)

    async def aclose(self) -> None:
        await self.wrapped.aclose()


def get_policy_client(purpose: str = "general", **kwargs) -> httpx.AsyncClient:
    """Creates an httpx.AsyncClient equipped with policy-enforcing transport."""
    transport = kwargs.pop("transport", None)
    policy_transport = PolicyTransport(wrapped_transport=transport, purpose=purpose)
    return httpx.AsyncClient(transport=policy_transport, **kwargs)

