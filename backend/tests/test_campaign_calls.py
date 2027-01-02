"""Campaigns: the list from a PDF or photo, one call after another from the shop's own number, and what came of it."""

import asyncio
import base64
import hashlib
import hmac
import io
import json
import re
import time
import uuid

import httpx
import pytest
from PIL import Image
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.security import auth
from app.ai import brain
from app.calls import campaign_calls
from app.core import db
import main
from app.chat import opt_out
from app.calls import phone_call
from app.ai import tools
from app.ai import vision
from app.calls import webcall
from test_new_user_workspace import _agent, inside, offline, tenant  # noqa: F401
from test_phone_call import BOUGHT, OWN, QUIET, _calls, _next, _say, _voice, client, shop, talk  # noqa: F401


def _pairs(people):
    return [(p["name"], p["phone"]) for p in people]


# --- names and numbers out of any text --------------------------------------

@pytest.mark.parametrize("line, name, phone", [
    ("Ramesh, +91 98220 41111", "Ramesh", "919822041111"),
    ("9822041111", "", "919822041111"),
    (" 1          Ramesh Kumar                 Pune           98220-41111                   Rs 4,500", "Ramesh Kumar", "919822041111"),
    ("9  Lavish Traders | 080044-55667", "Lavish Traders", "918004455667"),
    ("3 सुनीता देवी ९९८८७ ७६६५५", "सुनीता देवी", "919988776655"),
    ("Name: Neha Gupta Mobile No: 98765 43210", "Neha Gupta", "919876543210"),
    ("C-104, Imran Shaikh, 9012345678", "Imran Shaikh", "919012345678"),
    ("98220 41111 - Om Prakash", "Om Prakash", "919822041111"),
    ("98220 41111   Rs 450", "", "919822041111"),
])
def test_a_line_gives_a_name_and_a_number(line, name, phone):
    assert _pairs(campaign_calls.people_in(line)) == [(name, phone)]


def test_a_name_may_stand_above_its_number():
    assert _pairs(campaign_calls.people_in("Customer list\nRamesh Kumar\n98220 41111\n\nNeha Gupta\n98765 43210")) == [
        ("Ramesh Kumar", "919822041111"), ("Neha Gupta", "919876543210")]


def test_nobody_is_called_twice_and_a_second_number_is_only_a_spare():
    text = "Ramesh 98220 41111 / 99887 76655\nNeha, 98765 43210, Imran, 90123 45678\nramesh ji 9822041111"
    assert _pairs(campaign_calls.people_in(text)) == [
        ("Ramesh", "919822041111"), ("Neha", "919876543210"), ("Imran", "919012345678")]


def test_dates_amounts_and_bill_numbers_are_not_phone_numbers():
    assert campaign_calls.people_in("Bill 2026-12-30 No 7788 Rs 98,220.50\nGST 27ABCDE1234F1Z5\nA/c 912345678901234") == []


# --- a file -------------------------------------------------------------------

def _photo() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (900, 1200), "white").save(out, "JPEG")
    return out.getvalue()


def _pdf(lines: list[str]) -> bytes:
    """A small real PDF with one text line under the other."""
    text = "BT /F1 12 Tf 50 750 Td " + " ".join(f"({line}) Tj 0 -20 Td" for line in lines) + " ET"
    parts = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
             "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             f"<</Length {len(text)}>>stream\n{text}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, places = b"%PDF-1.4\n", []
    for i, part in enumerate(parts, 1):
        places.append(len(out))
        out += f"{i} 0 obj{part}endobj\n".encode()
    table = "".join(f"{p:010d} 00000 n \n" for p in places)
    return out + f"xref\n0 6\n0000000000 65535 f \n{table}trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF".encode()


@pytest.fixture
def reader(monkeypatch):
    """Stands in for the model that reads photos."""
    seen = []

    async def read(picture: bytes) -> str:
        seen.append(picture)
        return "Ramesh Kumar, 98220 41111\nसुनीता देवी, 9988776655"

    monkeypatch.setattr(vision, "read_phone_list", read)
    return seen


def test_a_pdf_with_text_is_read_here_without_any_model(reader):
    people = asyncio.run(campaign_calls.read_file(_pdf(["1  Ramesh Kumar  98220 41111", "2  Neha Gupta  98765 43210"])))
    assert _pairs(people) == [("Ramesh Kumar", "919822041111"), ("Neha Gupta", "919876543210")]
    assert reader == []


def test_a_photo_and_a_scanned_pdf_are_read_by_the_model(reader):
    both = [("Ramesh Kumar", "919822041111"), ("सुनीता देवी", "919988776655")]
    assert _pairs(asyncio.run(campaign_calls.read_file(_photo()))) == both
    assert _pairs(asyncio.run(campaign_calls.read_file(_pdf(["Customer list"])))) == both
    assert all(picture.startswith(b"\xff\xd8") for picture in reader) and len(reader) == 2


def test_the_photo_reader_goes_to_the_next_model_when_one_is_used_up(monkeypatch):
    asked = []

    class Answer:
        def __init__(self, status, text=""):
            self.status_code, self.text = status, text

        def json(self):
            return {"choices": [{"message": {"content": self.text}}]}

    class Net:
        async def post(self, url, **kw):
            asked.append(url.split("/")[2])
            return Answer(429) if "groq" in url else Answer(200, "Ramesh, 9822041111")

    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("NVIDIA_KEY_VISION", "n")
    monkeypatch.setattr(vision, "http", Net)
    assert asyncio.run(vision.read_phone_list(b"\xff\xd8")) == "Ramesh, 9822041111"
    assert asked == ["api.groq.com", "integrate.api.nvidia.com"]


# --- the calls: Plivo is played by the test, no real phone rings -------------------

PEOPLE = [{"name": "Ramesh Kumar", "phone": "98220 41111", "note": "4,500 rupaye baaki hain"},
          {"name": "Neha Gupta", "phone": "98765 43210"},
          {"name": "Papa", "phone": "99887 76655", "skip": True}]


@pytest.fixture
def rung(monkeypatch):
    """Whom we asked Plivo to ring; put (status, text) into .answers to have it refuse."""
    class Rung(list):
        answers = []

    seen = Rung()
    seen.answers = []

    async def ring(number, to, base):
        seen.append(to)
        assert (number, base) == (BOUGHT, "http://testserver")
        return seen.answers.pop(0) if seen.answers else (201, "")

    monkeypatch.setattr(phone_call, "ring", ring)
    monkeypatch.setenv("PLIVO_AUTH_ID", "MAXXXX")
    monkeypatch.setenv("CAMPAIGN_GAP_SECONDS", "0")
    monkeypatch.setattr(campaign_calls, "calling_hours", lambda: True)
    monkeypatch.setattr(campaign_calls, "_running", {})
    monkeypatch.setattr(campaign_calls, "_ringing", {})
    return seen


def _api(client, who, method, path, **body):
    token = auth.issue_session(who)[0]
    return client.request(method, path, json=body or None, headers={"Authorization": f"Bearer {token}"})


def _new(client, shop, **more):
    body = {"name": "Udhaar", "purpose": "Baaki paisa kab tak denge ye poochna hai.", "people": PEOPLE, "consent": True, **more}
    return _api(client, shop, "POST", "/api/campaigns", **body)


def _started(client, shop, **more) -> int:
    cid = _new(client, shop, **more).json()["id"]
    r = _api(client, shop, "POST", f"/api/campaigns/{cid}/start")
    assert r.status_code == 200, r.text
    return cid


def _plivo(client, path, to, token="test-token", **more):
    form = {"To": to, "From": BOUGHT, "CallUUID": "c-1", "Direction": "outbound", **more}
    nonce = uuid.uuid4().hex
    text = f"http://testserver{path}?" + "".join(k + form[k] for k in sorted(form)) + "." + nonce
    signature = base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha256).digest()).decode()
    return client.post(path, data=form, headers={"X-Plivo-Signature-V3-Nonce": nonce, "X-Plivo-Signature-Ma-V3": signature})


def _until(true):
    for _ in range(200):
        if true():
            return
        time.sleep(0.02)
    raise AssertionError("it did not happen in 4 s")


def _state(shop, cid):
    with inside(shop):
        [campaign] = [c for c in db.get_campaigns() if c["id"] == cid]
        return campaign, {t["name"]: t for t in db.get_campaign_targets(cid)}


def _speak(client, to, talk_seconds=1):
    """The person picks up, says one sentence and hangs up."""
    xml = _plivo(client, "/api/phone/outgoing", to).text
    with client.websocket_connect(re.search(r"ws://testserver(/api/phone/stream/[^<]+)<", xml).group(1)) as ws:
        ws.send_json({"event": "start", "start": {"streamId": "s-1"}})
        _next(ws, "playAudio")
        _say(ws, QUIET * 60 + _voice(talk_seconds) + QUIET * 40)
        _next(ws, "playAudio")
        ws.send_json({"event": "stop"})
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_json()
    _plivo(client, "/api/phone/over", to, CallStatus="completed", HangupCause="NORMAL_CLEARING")


def test_people_are_rung_one_after_another_from_the_shops_own_number(shop, client, talk, rung):
    before = db.credits(shop)["left"]
    cid = _started(client, shop)
    _until(lambda: len(rung) == 1)
    time.sleep(0.2)
    assert rung == ["919822041111"]  # the next one waits until this call is over
    assert _state(shop, cid)[0]["status"] == "running"
    _speak(client, "919822041111")
    _until(lambda: len(rung) == 2)
    assert rung[1] == "919876543210"
    _plivo(client, "/api/phone/over", rung[1], CallStatus="busy", HangupCause="USER_BUSY")
    _until(lambda: _state(shop, cid)[0]["status"] == "done")
    assert len(rung) == 2  # Papa was marked "no call"

    with inside(shop):
        _calls(client)
    campaign, people = _state(shop, cid)
    assert (campaign["called"], campaign["noAnswer"], campaign["skipped"], campaign["total"]) == (1, 1, 1, 3)
    assert {n: t["status"] for n, t in people.items()} == {"Ramesh Kumar": "called", "Neha Gupta": "no_answer", "Papa": "skipped"}
    call = people["Ramesh Kumar"]["call"]
    assert call["summary"] == "Rate poocha" and call["recordingUrl"] and people["Neha Gupta"]["call"] is None
    with inside(shop):
        [saved] = db.get_calls()
    assert (saved["name"], saved["phone"], saved["campaign"]) == ("Ramesh Kumar", "919822041111", "Udhaar")
    assert before - db.credits(shop)["left"] == db.CREDITS_PER_MINUTE  # only the call that was picked up


def test_only_plivo_can_say_that_somebody_picked_up(shop, client, rung):
    _started(client, shop)
    _until(lambda: rung)
    assert _plivo(client, "/api/phone/outgoing", rung[0], token="somebody-else").status_code == 403
    assert _plivo(client, "/api/phone/over", rung[0], token="somebody-else").status_code == 403
    assert _plivo(client, "/api/phone/outgoing", "919800000000").text == phone_call.HANG_UP  # nobody we rang
    assert "<Stream" in _plivo(client, "/api/phone/outgoing", rung[0]).text


def test_a_campaign_waits_for_everything_it_needs(shop, client, rung, monkeypatch):
    def start(**more):
        cid = _new(client, shop, **more).json()["id"]
        r = _api(client, shop, "POST", f"/api/campaigns/{cid}/start")
        return r.status_code

    assert start(purpose="") == 409
    assert start(consent=False) == 409
    monkeypatch.setattr(campaign_calls, "calling_hours", lambda: False)
    assert start() == 409
    monkeypatch.setattr(campaign_calls, "calling_hours", lambda: True)
    db.change_credits(shop, {"limit": 0})
    assert start() == 409
    db.change_credits(shop, {"limit": 100})
    db.assign_phone_number(shop, "")
    assert start() == 409
    assert rung == []


def test_an_offer_may_not_be_made_from_this_number(shop, client, rung):
    """TRAI: 080 numbers are for service calls. One complaint can stop the calls of every shop."""
    assert _new(client, shop, purpose="Diwali offer batana hai, 20% discount").status_code == 422
    assert _new(client, shop, people=[{"name": "A", "phone": "9822041111", "note": "special ऑफर"}]).status_code == 422
    assert _new(client, shop, people=[{"name": "A", "phone": "12345"}]).status_code == 422
    assert _new(client, shop, people=[]).status_code == 400


def test_a_page_from_yesterday_can_still_make_a_campaign(shop, client):
    r = _api(client, shop, "POST", "/api/campaigns", name="Old", numbers="Ramesh, 98220 41111\nNeha 9876543210")
    assert r.json()["targets"] == 2


def test_it_pauses_and_says_why_when_nobody_can_be_rung(shop, client, rung):
    rung.answers = [(400, '{"error": "to parameter is invalid"}'), (401, "no")]
    cid = _started(client, shop)
    _until(lambda: _state(shop, cid)[0]["status"] == "paused")
    campaign, people = _state(shop, cid)
    assert campaign["reason"] and "401" not in campaign["reason"]
    assert people["Ramesh Kumar"]["status"] == "failed"  # only this number was wrong
    assert people["Neha Gupta"]["status"] == "pending"  # nobody rang here yet, so Start may try again


def test_stop_lets_the_call_finish_and_rings_nobody_else(shop, client, rung):
    cid = _started(client, shop)
    _until(lambda: rung)
    assert _api(client, shop, "POST", f"/api/campaigns/{cid}/stop").json()["status"] == "paused"
    other = _new(client, shop).json()["id"]
    assert _api(client, shop, "POST", f"/api/campaigns/{other}/start").status_code == 409  # one call at a time
    _plivo(client, "/api/phone/over", rung[0], CallStatus="no-answer")
    _until(lambda: _state(shop, cid)[1]["Ramesh Kumar"]["status"] == "no_answer")
    time.sleep(0.2)
    assert len(rung) == 1


def test_whom_not_to_call_can_be_changed_until_they_were_called(shop, client):
    cid = _new(client, shop).json()["id"]
    people = _state(shop, cid)[1]

    def skip(name, on):
        return _api(client, shop, "PUT", f"/api/campaigns/{cid}/targets/{people[name]['id']}", skip=on).status_code

    assert (skip("Neha Gupta", True), skip("Papa", False)) == (200, 200)
    assert {n: t["status"] for n, t in _state(shop, cid)[1].items()} == {
        "Ramesh Kumar": "pending", "Neha Gupta": "skipped", "Papa": "pending"}
    with inside(shop):
        db.set_target_status(people["Papa"]["id"], "called")
    assert skip("Papa", True) == 409


def test_who_says_do_not_call_me_is_never_rung_again(shop, client, talk, rung, monkeypatch):
    async def transcribe(*_a, **_k):
        return "Mujhe dobara call mat karna"

    monkeypatch.setattr(brain, "transcribe", transcribe)
    cid = _started(client, shop)
    _until(lambda: rung)
    _speak(client, rung[0])
    _until(lambda: len(rung) == 2)
    assert _state(shop, cid)[1]["Ramesh Kumar"]["status"] == "opted_out"
    _plivo(client, "/api/phone/over", rung[1], CallStatus="no-answer")
    _until(lambda: _state(shop, cid)[0]["status"] == "done")
    again = _started(client, shop)
    _until(lambda: len(rung) == 3)
    assert rung[2] == "919876543210"
    with inside(shop):
        assert not db.is_opted_out("919822041111")  # WhatsApp still answers them


@pytest.mark.parametrize("said, no", [
    ("mujhe call mat karo", True), ("aage se phone nahi karna", True), ("दोबारा कॉल मत कीजिए", True),
    ("please don't call me again", True), ("stop calling", True), ("abhi call mat karo, shaam ko karna", False),
    ("haan kal call karna", False), ("call kyun kiya", False)])
def test_no_more_calls_is_understood(said, no):
    assert opt_out.wants_no_calls(said) is no


def test_a_restart_pauses_every_shops_campaign_and_rings_nobody_twice(shop, client, rung):
    cid = _started(client, shop)
    _until(lambda: rung)
    with TestClient(main.app):  # the server starts again
        campaign, people = _state(shop, cid)
    assert campaign["status"] == "paused" and campaign["reason"]
    assert people["Ramesh Kumar"]["status"] == "failed" and people["Neha Gupta"]["status"] == "pending"


def test_the_request_to_plivo(monkeypatch):
    sent = {}

    async def post(self, url, **kw):
        sent.update(url=url, **kw)
        return httpx.Response(201, text="call fired")

    monkeypatch.setenv("PLIVO_AUTH_ID", "MAXXXX")
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "t")
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert asyncio.run(phone_call.ring(BOUGHT, "919822041111", "https://x.example")) == (201, "call fired")
    assert sent["url"] == "https://api.plivo.com/v1/Account/MAXXXX/Call/" and sent["auth"] == ("MAXXXX", "t")
    assert sent["json"] | {"from": BOUGHT, "to": "919822041111", "answer_url": "https://x.example/api/phone/outgoing",
                           "hangup_url": "https://x.example/api/phone/over"} == sent["json"]


def test_the_agent_knows_that_it_made_the_call(tenant):  # noqa: F811
    with inside(tenant):
        agent = _agent("Priya")
        session = webcall.Session(agent["id"], phone="919822041111", calling={
            "name": "Ramesh Kumar", "purpose": "Baaki paisa poochna hai.", "note": "4,500 rupaye baaki"})
    with inside(tenant):
        assert "Ramesh" in session.greeting and "Priya" in session.greeting and "AI" in session.greeting
        session.meet("हाँ जी बोलिए")
        assert "Baaki paisa poochna hai." in session.prompt and "4,500 rupaye baaki" in session.prompt
        assert "Namaste!" == webcall.Session(agent["id"], phone="919822041111").greeting


@pytest.mark.parametrize("said, them", [
    ("हाँ जी, बोल रही हूँ।", True), ("haan bol raha hoon", True), ("बोल रहा हूँ बोलिए", True), ("हाँ सुरेश बोल रहा हूँ", False),
    ("हाँ बोलिए", True), ("जी मैं ही बोल रहा हूँ", True), ("haan ji boliye", True), ("yes speaking", True), ("बोलो क्या काम है", True),
    ("हेलो", False), ("कौन बोल रहा है", False), ("हाँ मैं उसका भाई बोल रहा हूँ", False), ("वो घर पे नहीं है", False),
    ("haan unki wife bol rahi hoon", False), ("wrong number", False), ("जी नहीं", False)])
def test_what_somebody_owes_is_not_told_to_whoever_picks_up(tenant, said, them):  # noqa: F811
    """The model said "12,000 rupaye baaki hai, par main aapko bata nahi sakti" to a brother. Now it does not know."""
    with inside(tenant):
        session = webcall.Session(_agent("Priya")["id"], phone="919822041111", calling={
            "name": "Ramesh Kumar", "purpose": "Baaki paisa poochna hai.", "note": "4,500 rupaye baaki", "campaign": "U"})
        session.meet(said)
        for private in ("Baaki paisa", "4,500"):
            assert (private in session.prompt) is them and (private in session.reminder()) is them
        before = session.snapshot()
        session.meet("haan main Ramesh bol raha hoon")
        assert "4,500" in session.prompt
        session.restore(before)  # the answer was begun too early and taken back
        assert ("4,500" in session.prompt) is them


def test_the_list_endpoint_leaves_out_the_shops_own_numbers(shop, client, reader):
    token = auth.issue_session(shop)[0]
    ask = lambda **kw: client.post("/api/campaigns/read-list", headers={"Authorization": f"Bearer {token}"}, **kw)  # noqa: E731
    text = f"Shop {OWN[2:]}\nHelpline {BOUGHT[2:]}\nRamesh 98220 41111"
    assert _pairs(ask(data={"text": text}).json()["people"]) == [("Ramesh", "919822041111")]
    assert len(ask(files={"file": ("list.jpg", _photo(), "image/jpeg")}).json()["people"]) == 2
    assert ask(files={"file": ("list.jpg", b"not a picture", "image/jpeg")}).status_code == 400


# --- what came of it -----------------------------------------------------------------

def test_the_summary_is_still_written_when_the_first_model_is_used_up(monkeypatch):
    """The free model answers 100 times a day. After that no call had a summary."""
    asked = []

    def answer(request):
        asked.append((request.url.host, json.loads(request.content)["messages"]))
        if len(asked) == 1:
            return httpx.Response(429, headers={"retry-after": "3600"}, json={"error": {"message": "Rate limit reached: requests per day"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"summary": "5 tareekh ko denge."}'}}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(brain, "http", lambda: http)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
    monkeypatch.setattr(brain, "_spent", lambda *_: True)
    monkeypatch.setattr(brain, "chat_providers", lambda: [
        {"base": "https://api.groq.com/openai/v1", "key": "g", "model": "openai/gpt-oss-120b"},
        {"base": "https://integrate.api.nvidia.com/v1", "key": "n", "model": "nemotron", "is_nvidia": True}])
    calling = {"name": "Ramesh", "purpose": "Baaki paisa", "note": "", "campaign": "Udhaar"}
    assert asyncio.run(brain.analyse_call("Agent: Namaste", calling=calling)) == {"summary": "5 tareekh ko denge."}
    assert [host for host, _ in asked] == ["api.groq.com", "integrate.api.nvidia.com"]
    assert "Baaki paisa" in asked[1][1][1]["content"]


def test_the_dashboard_shows_the_campaign_and_what_was_said(shop, client):
    with inside(shop):
        db.upsert_call("TEL-1", id="TEL-1", phone="919822041111", name="Ramesh", campaign="Udhaar", status="ended",
                       outcome="Answered", summary="5 tareekh ko denge.", recording_url="/api/calls/TEL-1/recording")
        db.create_campaign("Udhaar", None, [{"name": "Ramesh", "phone": "919822041111"}], "Baaki paisa", True)
        db.set_target_status(1, "called", "TEL-1")
    [web] = _api(client, shop, "GET", "/api/screens/dashboard").json()["calls"]
    assert (web["campaign"], web["summary"]) == ("Udhaar", "5 tareekh ko denge.")
    [target] = _api(client, shop, "GET", "/api/campaigns/1/targets").json()
    assert (target["call"]["id"], target["call"]["summary"]) == ("TEL-1", "5 tareekh ko denge.")
    assert [c["id"] for c in _api(client, shop, "GET", "/api/calls?q=udhaar").json()] == ["TEL-1"]


# --- the owner asks their own agent -----------------------------------------------------

@pytest.fixture
def calls_made(tenant):  # noqa: F811
    with inside(tenant):
        people = [{"name": n, "phone": p} for n, p in (("Ramesh Kumar", "919822041111"), ("Neha Gupta", "919876543210"),
                                                        ("Imran Shaikh", "919012345678"))]
        cid = db.create_campaign("Udhaar December", None, people, "Baaki paisa", True)
        db.upsert_call("TEL-1", id="TEL-1", phone="919822041111", name="Ramesh Kumar", campaign="Udhaar December", status="ended",
                       outcome="Answered", intent="payment", summary="5 tareekh ko 4,500 denge.",
                       transcript="Sales: Baaki paisa kab tak denge?\nCaller: Paanch tareekh ko pakka\nSales: Theek hai, 5 tareekh.")
        db.upsert_call("WEB-1", id="WEB-1", phone="Web call", name="Unknown", status="ended", intent="Assistant",
                       outcome="Answered", transcript="Caller: Ramesh ka hisaab bata")
        db.set_target_status(1, "called", "TEL-1")
        db.set_target_status(2, "no_answer")
        db.set_campaign_status(cid, "paused", "Credits khatam")
        yield lambda **args: tools._calls_found(args)


def test_the_owner_hears_what_one_person_said(calls_made):
    for person in ("ramesh", "Ramesh ji", "रमेश", "98220 41111"):
        said = calls_made(person=person)
        assert "5 tareekh ko 4,500 denge." in said and "Paanch tareekh ko pakka" in said and "Neha" not in said, person
    assert "ka hisaab" not in calls_made(person="ramesh")  # the owner's own talk with the assistant
    assert "Neha Gupta" in calls_made(person="neha") and "nahi uthaya" in calls_made(person="neha")
    nobody = calls_made(person="Sunita")  # or a word that the model took for a name
    assert "No phone call with Sunita" in nobody and "5 tareekh ko 4,500 denge." in nobody


def test_the_owner_hears_how_a_whole_campaign_went(calls_made):
    for said in (calls_made(), calls_made(campaign="udhaar")):
        assert "Ramesh Kumar" in said and "5 tareekh ko 4,500 denge." in said and "Imran Shaikh" in said and "Credits khatam" in said
        assert "Paanch tareekh ko pakka" in said  # "discount ka kya bola?" names nobody


def test_the_owner_gets_an_answer_to_the_question_and_not_the_summary_again(calls_made, monkeypatch):
    """The small model that runs the talk answered "discount ka kya bola" with the summary: a bigger one reads the calls."""
    asked, broken = [], []

    async def model(client, url, json, **_):
        asked.append(json)
        if broken:
            raise RuntimeError("no model today")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "Discount ki baat nahi hui."}'}}]})
    monkeypatch.setattr(brain, "_post", model)
    monkeypatch.setattr(brain, "chat_providers", lambda: [{"base": "http://x", "key": "k", "model": m} for m in ("a-20b", "b-120b")])
    ctx = {"owner": True, "_heard_text": "discount ka kya bola"}
    said = asyncio.run(tools.run("call_details", {"person": "ramesh"}, ctx))
    assert "Discount ki baat nahi hui." in said and "4,500" not in said
    assert [a["model"] for a in asked] == ["b-120b"]
    assert "discount ka kya bola" in str(asked) and "Paanch tareekh ko pakka" in str(asked)
    broken.append(True)
    assert "Paanch tareekh ko pakka" in asyncio.run(tools.run("call_details", {"person": "ramesh"}, ctx))


def test_only_the_owner_may_ask_about_calls(tenant):  # noqa: F811
    with inside(tenant):
        names = lambda ctx, heard="": {s["function"]["name"] for s in tools.schemas(ctx, heard)}  # noqa: E731
        assert "call_details" not in names({}) and "call_details" in names({"owner": True})
        assert "call_details" in names({"owner": True}, "Ramesh ke number par call mein kya baat hui")
        assert "not" in tools.run("call_details", {}, {}).lower()
