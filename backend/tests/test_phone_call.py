"""A shop's calls reach its own agent, only while that agent is switched on."""

import array
import asyncio
import audioop
import base64
import hashlib
import hmac
import json
import math
import re
import time

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.ai import adaptive
from app.security import auth
from app.ai import brain
from app.core import db
from app.calls import live_call
import main
from app.calls import phone_call
from app.ai import tools
from app.speech import voice
from app.security import webcall_gate
from test_new_user_workspace import _agent, inside, offline, tenant  # noqa: F401

BOUGHT, OWN, CALLER = "918045678901", "919811111111", "919822222222"
QUIET = b"\xff" * 160


def _voice(seconds: float) -> bytes:
    """Something as loud as a person on a phone line."""
    wave = array.array("h", (int(6000 * math.sin(i / 5)) for i in range(int(8000 * seconds))))
    return audioop.lin2ulaw(wave.tobytes(), 2)


@pytest.fixture
def shop(tenant, offline, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "test-token")
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setattr("app.speech.recording.REC_DIR", str(tmp_path / "recordings"))
    db.set_own_number(tenant, OWN)
    db.assign_phone_number(tenant, BOUGHT)
    with inside(tenant):
        agent = _agent()
        db.set_answers_calls(agent["id"], True)
    return tenant


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


def _ring(client, to=BOUGHT, caller=CALLER, token="test-token"):
    form = {"To": to, "From": "+" + caller, "CallUUID": "abc-1", "Direction": "inbound"}
    text = "http://testserver/api/phone/answer?" + "".join(k + form[k] for k in sorted(form)) + ".n0nce"
    signature = base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha256).digest()).decode()
    return client.post("/api/phone/answer", data=form, headers={
        "X-Plivo-Signature-V3-Nonce": "n0nce", "X-Plivo-Signature-Ma-V3": signature})


def _pick_up(client, **kw):
    path = re.search(r"ws://testserver(/api/phone/stream/[^<]+)<", _ring(client, **kw).text).group(1)
    return client.websocket_connect(path)


def _say(ws, sound: bytes):
    for i in range(0, len(sound), 160):
        ws.send_json({"event": "media", "media": {
            "track": "inbound", "payload": base64.b64encode(sound[i:i + 160]).decode()}})


def _calls(client):
    for task in list(main._finalizing):
        client.portal.call(asyncio.wait, {task})
    return db.get_calls()


def test_signature_is_the_one_plivos_own_library_makes(monkeypatch):
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "test-token")
    params = {"To": BOUGHT, "From": "+919812345678", "CallUUID": "abc-1", "Direction": "inbound",
              "CallerName": "रमेश & Co"}
    url, theirs = "https://shop.example/api/phone/answer", "90Ixh0dSB4Z2TonGm2A5rfIYlgoX14hby1EnCFqKjm0="
    assert phone_call.signed_by_plivo(url, params, "n0nce", "old-token-signature, " + theirs)
    assert not phone_call.signed_by_plivo(url, {**params, "To": OWN}, "n0nce", theirs)
    assert not phone_call.signed_by_plivo(url, params, "n0nce", "")
    monkeypatch.delenv("PLIVO_AUTH_TOKEN")
    assert not phone_call.signed_by_plivo(url, params, "n0nce", theirs)


def test_call_is_answered_only_while_an_agent_is_switched_on(shop, client):
    assert "<Stream" in _ring(client).text
    assert _ring(client, token="somebody-else").status_code == 403
    assert _ring(client, to="918099999999").text == phone_call.HANG_UP
    with inside(shop):
        db.set_answers_calls(db.answering_agent(), False)
    assert _ring(client).text == phone_call.HANG_UP


def test_a_shop_without_credits_does_not_pick_up(shop, client):
    db.change_credits(shop, {"limit": 1})
    assert "<Stream" in _ring(client).text
    db.record_usage_event(shop, "call", "Phone call", 5)
    assert _ring(client).text == phone_call.HANG_UP


def test_one_agent_at_a_time_answers(shop):
    with inside(shop):
        first, second = db.answering_agent(), _agent("Support")["id"]
        db.set_answers_calls(second, True)
        assert db.answering_agent() == second
        db.set_answers_calls(first, False)  # already off: must not switch the other one off
        assert db.answering_agent() == second
        with pytest.raises(LookupError):
            db.set_answers_calls(9999, True)
        assert db.answering_agent() == second
    assert db.answering_agent() is None  # the main owner's agents are untouched


def test_shop_gives_its_number_and_only_the_owner_hands_out_bought_ones(shop, client):
    def call(who, method, path, **body):
        token = auth.issue_session(who)[0]
        return client.request(method, path, json=body or None, headers={"Authorization": f"Bearer {token}"})

    assert call(shop, "GET", "/api/phone/line").json() == {"ownNumber": OWN, "number": BOUGHT}
    assert call(shop, "PUT", "/api/phone/line", own_number="98333 33333").json()["ownNumber"] == "919833333333"
    assert call(shop, "PUT", "/api/phone/line", own_number="12").status_code == 422
    assert call(shop, "GET", "/api/admin/phone-lines").status_code == 403
    assert call(shop, "PUT", f"/api/admin/phone-lines/{shop}", number="8011111111").status_code == 403

    assert call("default", "GET", "/api/admin/phone-lines").json()["lines"] == [
        {"tenantId": shop, "name": "ramesh_kumar", "ownNumber": "919833333333", "number": BOUGHT}]
    db.set_own_number("default", OWN)
    assert call("default", "PUT", "/api/admin/phone-lines/default", number=BOUGHT).status_code == 409  # taken
    assert call("default", "PUT", "/api/admin/phone-lines/default", number=OWN).status_code == 422  # would loop
    assert call("default", "PUT", f"/api/admin/phone-lines/{shop}", number="").status_code == 200
    assert call("default", "PUT", "/api/admin/phone-lines/default", number=BOUGHT).status_code == 200
    assert db.business_for_number(BOUGHT) == "default"


def test_line_noise_is_not_speech_and_a_sentence_is_one_turn():
    listener = phone_call.Listener()

    def feed(sound, talking=False):
        return [t for i in range(0, len(sound), 160) if (t := listener.feed(sound[i:i + 160], talking))]

    hum = audioop.lin2ulaw(audioop.mul(audioop.ulaw2lin(_voice(5), 2), 2, 0.12), 2)
    assert feed(hum) == [] and not listener.turn  # a steady 500-loud hum
    listener.__init__()
    # A breath inside the sentence does not end it.
    turns = feed(QUIET * 50 + _voice(1) + QUIET * 15 + _voice(1) + QUIET * 40)
    assert len(turns) == 1 and _voice(1) in turns[0]
    assert feed(_voice(0.2) + QUIET * 40, talking=True) == []  # a click does not stop the agent


@pytest.fixture
def talk(monkeypatch):
    """The model and the voices, as sound the phone can carry."""
    heard = []

    async def transcribe(audio, *_a, language=None, **_k):
        assert audio.startswith(b"RIFF") and brain.to_iso_lang(language) == "hi"  # never left to guess
        heard.append(audio)
        return "Table ka rate kya hai"

    async def synthesize(text, *_a, **_k):
        return phone_call.to_wav(_voice(0.2 if text == "Namaste!" else 3))

    async def analyse(*_a, **_k):
        return {"summary": "Rate poocha", "name": "Sita"}

    monkeypatch.setattr(brain, "transcribe", transcribe)
    monkeypatch.setattr(brain, "analyse_call", analyse)
    monkeypatch.setattr(adaptive, "extract_learnings", analyse)
    monkeypatch.setattr(voice, "synthesize", synthesize)
    monkeypatch.setattr(live_call, "available", lambda: False)  # the older way, unless a test says otherwise
    return heard


def _next(ws, event):
    while (message := ws.receive_json())["event"] != event:
        pass
    return message


def test_a_call_from_greeting_to_record(shop, client, talk):
    with _pick_up(client) as ws:
        ws.send_json({"event": "start", "start": {"streamId": "s-1"}})
        greeting = base64.b64decode(_next(ws, "playAudio")["media"]["payload"])
        assert len(greeting) == pytest.approx(1600, abs=200)  # 0.2 s of telephone sound
        _say(ws, QUIET * 60 + _voice(1) + QUIET * 40)
        assert len(base64.b64decode(_next(ws, "playAudio")["media"]["payload"])) > 20000
        # The caller talks over the answer: what is still queued at Plivo is thrown away.
        _say(ws, _voice(1))
        assert _next(ws, "clearAudio")["streamId"] == "s-1"
        ws.send_json({"event": "stop"})
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_json()
    assert len(talk) == 2  # the last words before hanging up were still listened to
    with inside(shop):
        [call] = _calls(client)
        assert (call["phone"], call["outcome"], call["name"]) == (CALLER, "Answered", "Sita")
        assert call["recordingUrl"]
        with db.connect() as conn:
            assert "Table ka rate kya hai" in conn.execute("SELECT transcript FROM calls").fetchone()[0]
        assert [c["phone"] for c in db.get_contacts()] == [CALLER]
    assert db.get_calls() == [] and db.get_contacts() == []  # nothing leaks to the main owner


def test_a_call_is_heard_by_the_live_line_when_there_is_one(shop, client, talk, monkeypatch):
    lines = []

    class Ears(live_call.Ears):
        def __init__(self, *args):
            super().__init__(*args)
            lines.append(self.url)

        async def run(self):
            await asyncio.sleep(60)

        def stop(self):
            super().stop()
            self.heard[self.begun - 1], self.finished = "Table ka rate kya hai", self.begun

    async def nothing():
        pass

    monkeypatch.setattr(live_call, "available", lambda: True)
    monkeypatch.setattr(live_call, "Ears", Ears)
    monkeypatch.setattr(live_call, "_shake_hands", nothing)
    monkeypatch.setattr(voice, "sarvam_voice", lambda *_: None)  # synthesize() speaks instead
    with _pick_up(client) as ws:
        ws.send_json({"event": "start", "start": {"streamId": "s-1"}})
        assert len(base64.b64decode(_next(ws, "playAudio")["media"]["payload"])) == pytest.approx(1600, abs=200)
        _say(ws, QUIET * 60 + _voice(1) + QUIET * 45)
        assert len(base64.b64decode(_next(ws, "playAudio")["media"]["payload"])) > 20000
        _say(ws, _voice(1) + QUIET * 45)
        assert _next(ws, "clearAudio")["streamId"] == "s-1"
        ws.send_json({"event": "stop"})
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_json()
    assert "sample_rate=8000" in lines[0] and not talk  # Whisper, which heard Hindi as Czech, was not asked
    with inside(shop):
        [call] = _calls(client)
        assert (call["phone"], call["outcome"]) == (CALLER, "Answered")
        with db.connect() as conn:
            assert "Table ka rate kya hai" in conn.execute("SELECT transcript FROM calls").fetchone()[0]


def test_a_silent_phone_call_is_hung_up(shop, client, talk, monkeypatch):
    monkeypatch.setattr(live_call, "available", lambda: True)
    monkeypatch.setattr(live_call.Ears, "run", lambda self: asyncio.sleep(60))
    monkeypatch.setattr(live_call, "_shake_hands", lambda: asyncio.sleep(0))
    monkeypatch.setattr(voice, "sarvam_voice", lambda *_: None)
    monkeypatch.setattr(webcall_gate, "WEBCALL_IDLE_TIMEOUT_SECONDS", 0.5)
    with _pick_up(client) as ws:
        ws.send_json({"event": "start", "start": {"streamId": "s-1"}})
        _next(ws, "playAudio")
        assert webcall_gate.gate.active_count == 1
        for _ in range(30):
            _say(ws, QUIET * 5)
            time.sleep(0.05)
        assert webcall_gate.gate.active_count == 0


def test_speech_starts_playing_before_it_is_finished(tenant, monkeypatch):  # noqa: F811
    asked = []

    def sarvam(request):
        asked.append(json.loads(request.content))
        return httpx.Response(200 if len(asked) == 1 else 500, content=b"\x7f" * 4000)

    http = httpx.AsyncClient(transport=httpx.MockTransport(sarvam))
    monkeypatch.setattr(voice, "_tts_http", lambda: http)
    monkeypatch.setattr(voice, "_sarvam_key", lambda: "k")
    monkeypatch.setattr(voice, "_allow_external_tts", lambda: True)
    monkeypatch.setattr("app.security.outbound_http.check_outbound_url_policy", lambda *_a, **_k: None)
    monkeypatch.setattr(voice, "_current_provider", lambda: "sarvam")
    monkeypatch.setattr(voice, "_PHRASE_CACHE", {})

    async def pieces(text):
        return [len(p) async for p in voice.phone_stream(text, "Hindi")]

    with inside(tenant):
        assert asyncio.run(pieces("Namaste!")) == [1600, 1600, 800]
        assert (asked[0]["output_audio_codec"], asked[0]["speech_sample_rate"]) == ("mulaw", 8000)
        assert asyncio.run(pieces("Namaste!")) == [4000] and len(asked) == 1  # said before: no second request
        assert asyncio.run(pieces("Kal aaiye.")) == []  # Sarvam is down: synthesize() takes over
        monkeypatch.setattr(voice, "voice_id", lambda: "clone:abc")
        assert asyncio.run(pieces("Namaste!")) == [] and len(asked) == 2  # a cloned voice cannot stream


def test_a_ticket_opens_one_call(shop, client):
    path = re.search(r"testserver(/api/phone/stream/[^<]+)<", _ring(client).text).group(1)
    phone_call.take_ticket(path.rsplit("/", 1)[1])
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(path):
        pass


def test_a_forwarded_call_that_hides_the_caller_is_nobodys(shop, client):
    _ring(client, caller=OWN)
    assert [c["caller"] for c in phone_call._tickets.values()][-1] == "unknown"


def test_caller_number_is_enough_to_book_but_not_to_hear_records(tenant):  # noqa: F811
    ctx = {"channel": "call", "phone": CALLER}
    with inside(tenant):
        assert "saved" in tools.run("book_appointment", {"item": "Haircut", "when": "kal"}, ctx)
        assert db.bookings_for(CALLER)
        assert "not identified" in tools.run("search_knowledge", {"query": "haircut", "source": "bookings"}, ctx)


@pytest.fixture
def plivo(monkeypatch):
    """What Plivo is told to hang up."""
    asked, real = [], httpx.AsyncClient

    def answer(request):
        asked.append((request.method, str(request.url)))
        return httpx.Response(204)

    monkeypatch.setenv("PLIVO_AUTH_ID", "MATEST")
    monkeypatch.setattr(phone_call.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(answer)))
    return asked


@pytest.mark.parametrize("live", [True, False])
def test_after_goodbye_plivo_is_told_to_end_this_call(shop, client, talk, plivo, monkeypatch, live):
    call_id = "3a2e4c90-dcee-4931-8a59-f123ab507e60"

    monkeypatch.setattr(live_call, "available", lambda: live)
    monkeypatch.setattr(live_call.Ears, "run", lambda self: asyncio.sleep(60))
    monkeypatch.setattr(live_call, "_shake_hands", lambda: asyncio.sleep(0))
    monkeypatch.setattr(voice, "sarvam_voice", lambda *_: None)
    monkeypatch.setattr(main.webcall, "AFTER_GOODBYE", 0.2)
    monkeypatch.setattr(main.webcall.Session, "over", property(lambda self: bool(self.history)))
    with _pick_up(client) as ws:
        ws.send_json({"event": "start", "start": {"streamId": "s-1", "callId": call_id}})
        _next(ws, "playAudio")
        for _ in range(20):
            _say(ws, QUIET * 5)
            time.sleep(0.05)
        assert webcall_gate.gate.active_count == 0
    assert plivo == [("DELETE", f"https://api.plivo.com/v1/Account/MATEST/Call/{call_id}/")]


@pytest.mark.parametrize("call_id", ["", "/", "..", "3a2e4c90-dcee-4931-8a59-f123ab507e60/../"])
def test_no_call_is_ended_without_its_own_id(plivo, monkeypatch, call_id):
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "test-token")
    asyncio.run(phone_call.hang_up(call_id))
    assert plivo == []  # Plivo ends every call of the account when the id is missing
