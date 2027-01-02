import httpx
import pytest

from app.speech import voice


class _FailTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected outbound HTTP request to {request.url}")


@pytest.mark.parametrize("provider_val", ["edge", "", "none", "cartesia", "magpie", "unexpected_provider"])
@pytest.mark.anyio
async def test_no_external_tts_request_when_disabled(monkeypatch, provider_val):
    """With ALLOW_EXTERNAL_TTS=false, no external TTS request is attempted for any VOICE_PROVIDER."""
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "false")
    if provider_val:
        monkeypatch.setenv("VOICE_PROVIDER", provider_val)
    else:
        monkeypatch.delenv("VOICE_PROVIDER", raising=False)

    monkeypatch.setattr(voice, "voice_id", lambda: "hi-IN-SwaraNeural")

    # Fail-fast transport if httpx is ever invoked
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        voice.httpx,
        "AsyncClient",
        lambda *a, **kw: real_async_client(transport=_FailTransport()),
    )

    # Also fail if edge_tts.Communicate is ever instantiated
    import edge_tts

    def _forbid_edge(*args, **kwargs):
        raise AssertionError("edge_tts.Communicate must not be called when ALLOW_EXTERNAL_TTS=false")

    monkeypatch.setattr(edge_tts, "Communicate", _forbid_edge)

    with pytest.raises(RuntimeError):
        await voice.synthesize("Hello, how can I help you today?", language="Hindi")
