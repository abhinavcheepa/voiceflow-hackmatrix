"""A call must not go silent between sentences, lose one, or wait on an AI whose quota is gone."""
import asyncio
import time

import httpx
import pytest

from app.ai import brain
from app.speech import voice
from app.calls import webcall


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_bytes(self, b):
        self.sent.append(b.decode())

    async def send_json(self, d):
        self.sent.append(d["type"])


async def _sentences(*lines, fail=None):
    for line in lines:
        yield line
    if fail:
        raise fail


def _slow_voice(monkeypatch):
    # The first line takes longest, so only sending in order can put it first.
    async def make(text, *a, **k):
        await asyncio.sleep(0.4 if text.startswith("Pehla") else 0.2)
        if "toota" in text:
            raise RuntimeError("voice down")
        return text.encode()

    monkeypatch.setattr(voice, "synthesize", make)


@pytest.mark.parametrize("streamed", [True, False])
def test_sentences_are_made_together_and_spoken_in_order(monkeypatch, streamed):
    _slow_voice(monkeypatch)
    s, ws = webcall.Session(caller_key="test-caller-0002"), FakeWS()
    lines = ["Pehla vaakya hai.", "Doosra vaakya hai.", "Teesra vaakya hai."]
    t = time.perf_counter()
    asyncio.run(webcall.speak_stream(ws, s, _sentences(*lines)) if streamed else webcall.speak(ws, s, " ".join(lines)))
    assert [x for x in ws.sent if x != "agent"] == lines
    assert time.perf_counter() - t < 0.7  # one after the other would be 0.8


def test_one_lost_sentence_does_not_stop_the_rest_and_an_ai_failure_is_reported(monkeypatch):
    _slow_voice(monkeypatch)
    s, ws = webcall.Session(caller_key="test-caller-0003"), FakeWS()
    text = asyncio.run(webcall.speak_stream(ws, s, _sentences("Ye toota hai.", "Ye theek hai.")))
    assert ws.sent == ["Ye theek hai.", "agent"] and text == "Ye toota hai. Ye theek hai."
    with pytest.raises(RuntimeError, match="AI down"):
        asyncio.run(webcall.speak_stream(FakeWS(), s, _sentences("Haan ji.", fail=RuntimeError("AI down"))))


def test_a_model_with_no_quota_left_is_asked_last_and_never_waited_for(monkeypatch):
    monkeypatch.setattr(brain, "_spent_until", {})
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
    monkeypatch.setattr(brain, "CHAT_API_KEY", "test-key")
    monkeypatch.setattr(brain, "GROQ_KEY", "test-key")
    for name in ("CHAT_API_KEY", "GROQ_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    first, second = brain.CHAT_MODEL, "a-second-model"
    monkeypatch.setattr(brain, "CHAT_FALLBACK_MODEL", second)
    assert [p["model"] for p in brain.chat_providers()][:2] == [first, second]

    async def ask(retry_after):
        busy = httpx.MockTransport(lambda r: httpx.Response(429, headers={"retry-after": retry_after}, json={}))
        async with httpx.AsyncClient(transport=busy) as c:
            await brain._post(c, "https://stub/chat/completions", json={"model": first}, headers={"Authorization": "Bearer test-key"})

    with pytest.raises(RuntimeError, match="Rate limited"):
        asyncio.run(ask("0"))
    assert brain.chat_providers()[0]["model"] == first  # a burst: still the first choice

    t = time.perf_counter()
    with pytest.raises(RuntimeError, match="Rate limited after 1 tries"):
        asyncio.run(ask("864"))
    assert time.perf_counter() - t < 2
    models = [p["model"] for p in brain.chat_providers()]
    assert models[0] == second and models[-1] == first  # still there if all the others fail
