"""The browser call that answers while the caller is still speaking."""

import asyncio
import audioop
import base64
import json
import time
from contextlib import contextmanager

import pytest
import websockets

from app.ai import brain
from app.core import db
from app.calls import live_call
from app.speech import voice
from app.calls import webcall

LOUD = audioop.lin2ulaw(b"\x00\x20\x00\xe0" * (live_call.FRAME // 2), 2)
QUIET = b"\xff" * live_call.FRAME


class Browser:
    def __init__(self):
        self.got = []

    async def send_json(self, d):
        self.got.append(d)

    async def send_bytes(self, b):
        self.got.append(b)

    def kinds(self):
        return ["sound" if isinstance(d, bytes) else d["type"] for d in self.got]


@pytest.fixture
def call(monkeypatch):
    """A call whose speech-to-text is typed in by the test, and whose voice is the words themselves."""
    asked = []

    async def reply_stream(phone, heard, tools_ctx=None, **k):
        asked.append(heard)
        if "book" in heard:
            await tools_ctx["_ready"]()
            asked.append("BOOKED")
        yield f"Jawab: {heard}"
        yield "Aur kuch chahiye?"

    async def speech(self, text):
        yield text.encode().ljust(live_call.RATE * 2, b"\xff")  # two seconds long

    async def shake_hands():
        ready.append(1)

    ready = []
    monkeypatch.setattr(live_call, "_shake_hands", shake_hands)
    monkeypatch.setattr(brain, "reply_stream", reply_stream)
    monkeypatch.setattr(live_call.LiveCall, "speech", speech)
    monkeypatch.setattr(live_call, "NOD_AFTER", 60)
    c = live_call.LiveCall(Browser(), webcall.Session(caller_key="test-live-0001"))
    c.asked, c.ready = asked, ready
    c.recent.extend([0] * 50)  # a quiet room
    return c


async def says(c, words, quiet_frames=0):
    """`words` are spoken, understood at once, and followed by this much quiet."""
    for _ in range(12):
        await c.hear(LOUD)
    c.ears.heard[c.ears.begun - 1] = words
    c.ears.changed_at = time.monotonic()
    await stays_quiet(c, quiet_frames)


async def stays_quiet(c, frames):
    for _ in range(frames):
        await c.hear(QUIET)
        if not c.speaking:
            c.ears.finished = c.ears.begun
        await asyncio.sleep(0)


def said_by(c, role):
    return [m["content"] for m in c.session.history if m["role"] == role]


def test_the_answer_is_ready_in_a_pause_but_kept_back_until_the_caller_is_done(call):
    async def run():
        await says(call, "mujhe imarti chahiye", 20)  # 0.4 s: a pause
        assert call.ready  # connections for the answers, before one is needed
        assert call.asked == ["mujhe imarti chahiye"] and call.ws.got == []
        await says(call, "do kilo", 20)
        assert call.ws.got == []
        await stays_quiet(call, 20)
        await asyncio.wait_for(call.task, 2)

    asyncio.run(run())
    whole = "mujhe imarti chahiye do kilo"
    assert call.asked == ["mujhe imarti chahiye", whole]
    assert said_by(call, "user") == [whole] and call.session.turns == 1  # the thrown away guess left no trace
    assert call.session.transcript().count("Caller:") == 1
    assert call.ws.kinds() == ["thinking", "caller", "sound", "sound", "agent"]


def test_a_sentence_that_promises_more_is_waited_for(call):
    async def run():
        await says(call, "dukaan kitne baje?", 30)  # 0.6 s, and speech-to-text took it for a whole question
        await says(call, "tak khuli rahegi aur", 60)  # 1.2 s
        assert "thinking" not in call.ws.kinds()
        await stays_quiet(call, 15)
        assert "thinking" in call.ws.kinds()

    asyncio.run(run())


def test_nothing_is_booked_on_a_guess(call):
    async def run():
        await says(call, "kal subah book kar do", 20)
        assert "BOOKED" not in call.asked
        await says(call, "nahi parso", 40)
        await asyncio.wait_for(call.task, 2)

    asyncio.run(run())
    assert call.asked == ["kal subah book kar do", "kal subah book kar do nahi parso", "BOOKED"]


def test_a_booking_asked_for_just_before_hanging_up_is_still_made(call):
    async def run():
        await says(call, "kal subah book kar do", 5)
        await call.hang_up()

    asyncio.run(run())
    assert call.asked[-1] == "BOOKED"


def test_speaking_over_the_agent_stops_it_but_a_nod_does_not(call):
    async def run():
        await says(call, "dukaan kahan hai", 40)
        await asyncio.wait_for(call.task, 2)
        call.line.sound_at -= 3  # it has been talking for a while
        await says(call, "haan ji", 40)
        assert "hush" not in call.ws.kinds() and call.talking()
        await says(call, "ruko imarti ka bhaav batao", 40)
        assert call.ws.kinds().count("hush") == 1 and call.ws.kinds().count("duck") == 2
        await asyncio.wait_for(call.task, 2)

    asyncio.run(run())
    assert said_by(call, "user") == ["dukaan kahan hai", "ruko imarti ka bhaav batao"]
    assert said_by(call, "assistant")[0].endswith(webcall.INTERRUPTED)


def test_going_on_right_after_the_agent_began_is_one_question_not_two(call):
    async def run():
        await says(call, "mujhe do kilo", 40)
        await asyncio.sleep(0.02)
        await says(call, "imarti chahiye", 40)
        await asyncio.wait_for(call.task, 2)

        call.earlier = "mujhe do kilo imarti chahiye"  # and once more, with no answer begun beforehand
        await call.answer("mujhe do kilo imarti chahiye aaj hi")
        await asyncio.wait_for(call.task, 2)

    asyncio.run(run())
    assert said_by(call, "user")[0] == "mujhe do kilo imarti chahiye"
    assert [d["again"] for d in call.ws.got if not isinstance(d, bytes) and d["type"] == "caller"] == [False, True, True]


@pytest.mark.parametrize("on_phone", [False, True])
def test_a_quick_answer_on_the_phone_comes_without_a_ji_first(call, monkeypatch, on_phone):
    async def slow(self, text):
        await asyncio.sleep(0.3)
        yield b"answer"

    async def run():
        monkeypatch.setattr(live_call, "NOD_AFTER", 0.05)
        monkeypatch.setattr(live_call.LiveCall, "speech", slow)
        call.on_phone, call.nod_sounds = on_phone, [b"ji", b"haan ji"]
        await says(call, "batasha ka rate kya hai", live_call.DONE)
        await asyncio.sleep(0.6)
        assert [d for d in call.ws.got if isinstance(d, bytes)][0] == (b"answer" if on_phone else b"haan ji")

    asyncio.run(run())


def test_a_cough_is_not_a_turn(call):
    async def run():
        for _ in range(12):
            await call.hear(LOUD)
        await stays_quiet(call, 70)

    asyncio.run(run())
    assert call.ws.got == [] and not call.turn and call.session.turns == 0


def test_which_words_need_a_new_answer():
    guess = "मुझे कल सुबह ग्यारह बजे डॉक्टर से मिलना"
    assert live_call.covers(guess, "मुझे कल सुबह 11:00 बजे डॉक्टर से मिलना है।")
    assert live_call.covers("मुझे कल सुब", "मुझे कल सुबह।")
    assert not live_call.covers("मुझे चाहिए", "मुझे नहीं चाहिए")
    assert not live_call.covers("मेरा नंबर है", "मेरा नंबर है 98765")
    assert not live_call.covers("", "हाँ")


def test_english_written_in_hindi_letters_is_known():
    assert brain.is_english_in_hindi_letters("व्हाट टाइम डू यू क्लोज़ टुडे?")
    assert not brain.is_english_in_hindi_letters("अपॉइंटमेंट कैंसल कर दो प्लीज")
    assert not brain.is_english_in_hindi_letters("मेरा ऑर्डर कब डिलीवर होगा?")
    assert brain.is_english_in_hindi_letters("हाँ। व्हाट इज सत्तर?", mixed=True)
    assert not brain.is_english_in_hindi_letters("एम आर पी कितनी है?", mixed=True)
    assert brain.asked_language("हाँ, कन्फर्म दिस एंड स्पीक इन इंग्लिश।") == "English"
    assert brain.asked_language("अब हिंदी में बात करो") == brain.asked_language("hindi mein bolo") == "Hindi"
    assert brain.asked_language("इंग्लिश में या हिंदी में?") == brain.asked_language("इंग्लिश मीडियम की किताब है?") == ""


def test_the_call_goes_on_in_the_language_the_caller_speaks_or_asks_for(monkeypatch):
    reminders = []

    async def reply_stream(phone, heard, reminder="", **k):
        reminders.append(reminder)
        yield "Okay."

    async def say(self, text):
        pass

    monkeypatch.setattr(brain, "reply_stream", reply_stream)
    Phone = type("Phone", (), {"send_json": say, "say": say})

    def replies(*said, **kw):
        async def run():
            s = webcall.Session(**kw)
            s.live = True
            for heard in said:
                await webcall.respond(Phone(), s, heard)
            saved = s.snapshot()
            s.follow_language("अब हिंदी में बात करो")
            s.restore(saved)  # a guess that is taken back changes nothing
            return s.language

        reminders.clear()
        return asyncio.run(run()), ["English" if "English" in r else "Hindi" if r else "" for r in reminders]

    follows = replies("भाव क्या है भैया?", "व्हाट इज द प्राइस?", "ओके।", "दुकान कब तक खुली है?")
    assert follows == ("Hindi", ["", "English", "English", ""])
    asked = replies("स्पीक इन इंग्लिश", "दुकान कब तक खुली है?", "हिंदी में बोलो", "व्हाट इज द प्राइस?")
    assert asked == ("Hindi", ["English", "English", "Hindi", "Hindi"])


def test_aur_kuch_is_asked_once_a_call():
    async def run(session, *pieces):
        async def model():
            for p in pieces:
                yield p
        return [p async for p in webcall.without_offers(session, model())]

    s = webcall.Session()
    assert asyncio.run(run(s, "Likh liya.", "Aur kuch chahiye?")) == ["Likh liya.", "Aur kuch chahiye?"]
    assert asyncio.run(run(s, "70 रुपये किलो। और कुछ जानना है?")) == ["70 रुपये किलो।"]
    assert asyncio.run(run(s, "जी।", "बताइए और क्या चाहिए?")) == ["जी।"]
    assert asyncio.run(run(s, "It is 70.", "Is there anything else?")) == ["It is 70."]
    assert asyncio.run(run(s, "बताइए, क्या जानना है?")) == ["बताइए, क्या जानना है?"]  # better than silence
    assert asyncio.run(run(s, "ठीक है।", "कितना किलो चाहिए?")) == ["ठीक है।", "कितना किलो चाहिए?"]


def test_haan_after_a_statement_gets_no_answer(call):
    async def run():
        call.session.add("assistant", "Batasha 70 rupaye kilo hai.")
        await says(call, "haan", 40)
        assert not call.asked and not call.turn
        call.session.add("assistant", "Do kilo likh doon?")
        await says(call, "haan", 40)
        await asyncio.wait_for(call.task, 2)
        assert call.asked == ["haan"]

    asyncio.run(run())


def test_haan_boliye_or_half_a_haan_does_not_stop_the_agent(call):
    async def run():
        await says(call, "dukaan kahan hai", 40)
        await asyncio.wait_for(call.task, 2)
        call.line.sound_at -= 3
        await says(call, "haan boliye", 40)
        for _ in range(12):
            await call.hear(LOUD)
        call.ears.heard[call.ears.begun - 1] = "ha"  # the first quick guess at "haan"
        await call.hear(LOUD)
        assert "hush" not in call.ws.kinds()
        call.ears.heard[call.ears.begun - 1] = "ruko"
        await stays_quiet(call, 12)
        assert "hush" in call.ws.kinds()

    asyncio.run(run())


def test_live_speech_services_are_used_as_they_expect_and_survive_a_broken_line(monkeypatch):
    """Against a stand-in server speaking Sarvam's two protocols."""
    seen = []

    async def sarvam(ws):
        async for message in ws:
            if isinstance(message, bytes):
                await ws.send(json.dumps({"event": "transcript.partial", "utterance_idx": 0, "text": "kal"}))
                continue
            m = json.loads(message)
            seen.append(m.get("event") or m["type"])
            if m.get("event") == "speech_end":
                await ws.send(json.dumps({"event": "transcript.final", "utterance_idx": 0, "text": "kal subah"}))
                await ws.close()
            elif m.get("type") == "flush":
                for piece in (QUIET * 9 + LOUD, LOUD):
                    await ws.send(json.dumps({"type": "audio", "data": {"audio": base64.b64encode(piece).decode()}}))
                await ws.send(json.dumps({"type": "event", "data": {"event_type": "final"}}))

    async def run():
        async with websockets.serve(sarvam, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setattr(live_call, "_connect", lambda url: websockets.connect(f"ws://127.0.0.1:{port}"))
            ears = live_call.Ears("hi-IN", "Batasha")
            listening = asyncio.create_task(ears.run())
            ears.start()
            ears.feed(QUIET * 3)
            ears.stop()
            for _ in range(200):
                if ears.settled() and ears.words():
                    break
                await asyncio.sleep(0.01)
            assert ears.words() == "kal subah"
            ears.forget()
            ears.start()  # the line is down now
            for _ in range(200):
                if ears.lost:
                    break
                await asyncio.sleep(0.01)
            assert ears.lost
            listening.cancel()
            mouth = live_call.Mouth("ritu", "hi-IN")
            text = f"Namaste {time.time()}"
            assert [p async for p in mouth.speak(text)] == [QUIET * 3 + LOUD, LOUD] and len(mouth.free) == 1
            assert [p async for p in mouth.speak(text)] == [QUIET * 3 + LOUD * 2]  # known by heart now

    asyncio.run(run())
    assert seen == ["speech_start", "speech_end", "config", "text", "flush"]


def test_only_a_page_that_asks_gets_a_live_call(monkeypatch):
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_STT", True)
    monkeypatch.setattr(live_call.voice, "_sarvam_key", lambda: "")
    assert not live_call.available()
    monkeypatch.setattr(live_call.voice, "_sarvam_key", lambda: "k")
    assert live_call.available()


def test_one_answer_reads_the_settings_once_and_sees_its_own_changes(monkeypatch):
    db.set_setting("business_name", "Siddhi")
    opened = []
    connect = db.connect
    monkeypatch.setattr(db, "connect", lambda: opened.append(1) or connect())
    token = db.settings_read.set({})
    try:
        assert db.get_setting("business_name") == "Siddhi" == db.business_identity()[0]
        assert db.get_setting("nothing", "x") == "x" and len(opened) == 1
        db.set_setting("business_name", "Batasha")
        assert db.get_setting("business_name") == "Batasha"
    finally:
        db.settings_read.reset(token)


def test_a_shop_without_settings_is_not_read_again_and_again(monkeypatch):
    opened = []

    class Empty:
        def execute(self, *_):
            return self

        def fetchall(self):
            return []

    @contextmanager
    def connect():
        opened.append(1)
        yield Empty()

    monkeypatch.setattr(db, "connect", connect)
    token = db.settings_read.set({})
    try:
        assert [db.get_setting("voice"), db.get_setting("gender", "female")] == ["", "female"] and len(opened) == 1
    finally:
        db.settings_read.reset(token)


@pytest.mark.parametrize("broken", [True, False])
def test_words_that_never_come_are_taken_from_the_recording(call, monkeypatch, broken):
    async def transcribe(sound, *_, **__):
        assert sound[:4] == b"RIFF"
        return "imarti ka bhaav"

    async def deaf(*_, **__):
        raise RuntimeError("no internet")

    async def speaks():
        for _ in range(12):
            await call.hear(LOUD)
        call.ears.lost = broken
        for _ in range(150):
            await call.hear(QUIET)

    async def run():
        monkeypatch.setattr(brain, "transcribe", transcribe)
        await speaks()
        await asyncio.wait_for(call.task, 2)
        assert said_by(call, "user") == ["imarti ka bhaav"]
        call.playing_until = 0
        call.ws.got.clear()
        monkeypatch.setattr(brain, "transcribe", deaf)
        await speaks()
        await asyncio.sleep(0.05)
        call.playing_until = 0
        monkeypatch.setattr(live_call.LiveCall, "speech", deaf)  # and now without a voice as well
        await speaks()
        await asyncio.sleep(0.05)

    asyncio.run(run())
    # The page says so too: when the internet is down, the spoken "say it again" does not arrive either.
    assert call.ws.kinds() == ["warning", "sound", "warning"] and "फिर से".encode() in call.ws.got[1]


def test_an_answer_without_a_voice_says_so_on_the_page(monkeypatch):
    async def no_voice(*_, **__):
        raise RuntimeError("no internet")

    async def answer():
        yield "Ladoo 400 rupaye kilo hai."
        yield "Barfi 500 ki hai."

    monkeypatch.setattr(webcall.voice, "synthesize", no_voice)
    page = Browser()
    asyncio.run(webcall.speak_stream(page, webcall.Session(caller_key="test-live-0002"), answer()))
    # After the words, because the page takes an old warning away when an answer comes.
    assert page.kinds() == ["agent", "warning"] and "internet" in page.got[1]["text"]


def test_the_agent_does_not_start_over_a_caller_who_began_again(call):
    async def run():
        await call.answer("dukaan kahan hai")
        call.speaking = True
        await asyncio.sleep(0.1)
        assert "sound" not in call.ws.kinds()
        call.speaking = False
        await asyncio.wait_for(call.task, 2)
        assert "sound" in call.ws.kinds()

    asyncio.run(run())


def test_a_breath_in_a_phone_number_does_not_split_it():
    ears = live_call.Ears("hi-IN", "")
    ears.heard = {0: "मेरा नंबर 987654।", 1: "", 2: "3210 है।"}
    assert ears.words() == "मेरा नंबर 987654 3210 है।"


SUNITA = {"name": "Sunita", "note": "", "purpose": "Order ready hai", "campaign": "t"}


@pytest.mark.parametrize("calling, heard, answer, over", [
    # The model's own last lines, from trial calls.
    (SUNITA, "अच्छा ठीक है, मैं शाम को आ जाऊँगी", "Ji, toh aap aaj shaam ko aa rahi hain, dhanyavaad. 🙏", True),
    (SUNITA, "हाँ बोलो", "Ji, aap aaj shaam ko aa rahi hain, dhanyavaad, phir milte hain! 🙏", True),
    (SUNITA, "हाँ पक्का", "ठीक है, शनिवार को 2000 रुपये देने की बात पक्की है। धन्यवाद, शुभ दिन। 🙏", True),
    (SUNITA, "वो रात को मिलेगा", "ठीक है, धन्यवाद। मैं रात में उनसे बात कर लूँगी। नमस्कार! 🙏", True),
    (SUNITA, "Okay I will come tomorrow, thank you", "Got it, you'll come tomorrow. Thank you, and goodbye! 😊", True),
    (SUNITA, "नहीं, रॉन्ग नंबर है", "माफ़ कीजिए। तो मैं किस समय फिर से संपर्क करूँ? धन्यवाद।", False),
    (SUNITA, "हाँ बोलो", "समय देने के लिए धन्यवाद। आपका ऑर्डर तैयार है।", False),
    (None, "अच्छा ठीक है, धन्यवाद", "ठीक है, धन्यवाद! 🙏", True),
    (None, "नहीं बस", "जी, धन्यवाद।", True),
    (None, "आपका बताशा बहुत अच्छा था", "जी, धन्यवाद!", False),  # praise, not the end
    (None, "चलो ठीक है, रखता हूँ", "ठीक है, कुछ और चाहिए? 😊", True),
    (None, "कल सुबह आऊँगी। ओके बाय", "जी, ठीक है।", True),
    (None, "मुझे दो किलो बताशा बाय करना है", "दो किलो 140 रुपये का पड़ेगा।", False),  # "buy"
    (None, "आई वांट टू बाय", "Sure, two kilos are 140 rupees.", False),
    (None, "आप फोन रखते हैं", "जी, हम फोन रखते हैं।", False),  # a shop that sells them
    (None, "फोन रख दीजिए", "जी, ठीक है।", True),
    (None, "नमस्ते", "नमस्ते!", False),
    (None, "दुकान कहाँ है", "मस्जिद के बायीं तरफ।", False),
    (None, "कोई ऑफर है", "जी, बाय वन गेट वन चल रहा है।", False),
    (None, "ये कौन सी दुकान है", "जी, नमस्ते स्वीट्स है।", False),
    (None, "कार्ड दिखाइए", "शुभ विवाह कार्ड 10 रुपये का है।", False),
    (None, "धन्यवाद", "आपका दिन शुभ हो।", True),
    (SUNITA, "हाँ बोल रही हूँ", "जी, धन्यवाद।", False),  # she has not been told anything yet
    (SUNITA, "हाँ बोलो", "समय देने के लिए धन्यवाद, आपका ऑर्डर तैयार है।", False),
    (None, "दुकान कब तक खुली है", "रात 9 बजे तक।", False),
])
def test_when_a_talk_is_over(calling, heard, answer, over):
    s = webcall.Session(phone="919800000000", calling=calling)
    s.add("assistant", s.greeting)
    assert not s.over
    if heard != "हाँ बोल रही हूँ":
        s.add("user", "हाँ जी")
        s.add("assistant", "जी, बताइए।")
    s.add("user", heard)
    assert not s.over
    s.add("assistant", answer)
    assert s.over is over
    s.assistant = True  # the owner's "bye bol do" is an order
    assert not s.over


class Phone(Browser):
    """A line that carries silence, and what the caller says at a given moment."""

    def __init__(self, call_says=()):
        super().__init__()
        self.plan, self.began, self.closed = list(call_says), time.monotonic(), 0.0

    async def receive(self):
        await asyncio.sleep(0.01)
        if self.plan and time.monotonic() - self.began > self.plan[0][0]:
            return {"type": "websocket.receive", "text": json.dumps({"type": "say", "text": self.plan.pop(0)[1]})}
        if time.monotonic() - self.began > 3:
            return {"type": "websocket.disconnect"}
        return {"type": "websocket.receive", "bytes": QUIET}

    async def close(self, code=1000):
        self.closed = time.monotonic() - self.began


@pytest.fixture
def line(monkeypatch):
    """Runs a whole call: `line(what is said when, the agent's answer)`. Sounds are 0.1 s long, waits are short."""
    async def speech(self, text):
        yield b"\xff" * (self.rate // 10)

    async def nothing(*_):
        await asyncio.sleep(60)

    monkeypatch.setattr(live_call.LiveCall, "speech", speech)
    monkeypatch.setattr(live_call.Ears, "run", nothing)
    monkeypatch.setattr(live_call, "_shake_hands", lambda: asyncio.sleep(0))
    monkeypatch.setattr(voice, "sarvam_voice", lambda *_: None)
    monkeypatch.setattr(webcall, "AFTER_GOODBYE", 0.3)
    monkeypatch.setattr(webcall, "AFTER_A_STATEMENT", 0.8)

    def run(says, answers, on_phone=True):
        answers = list(answers)

        async def reply_stream(*_a, **_k):
            yield answers.pop(0)

        monkeypatch.setattr(brain, "reply_stream", reply_stream)
        ws = Phone(says)
        s = webcall.Session(phone="919800000000" if on_phone else "")
        asyncio.run(live_call.talk(ws, s, on_phone=on_phone))
        return ws, said_by(type("C", (), {"session": s}), "assistant")

    return run


@pytest.mark.parametrize("on_phone", [True, False])
def test_the_agent_puts_the_phone_down_after_goodbye(line, on_phone):
    ws, _ = line([(0.3, "ok bye")], ["Theek hai, bye."], on_phone)
    assert 0.6 < ws.closed < 1.5


def test_speaking_up_after_goodbye_keeps_the_call(line):
    ws, said = line([(0.3, "ok bye"), (0.55, "ek baat aur, dukaan kab khulti hai")],
                    ["Theek hai, bye.", "Subah 9 baje khulti hai, aaj kab aayenge?"])
    assert not ws.closed and len(said) == 3


def test_a_call_that_went_quiet_is_ended_with_a_goodbye(line):
    ws, said = line([(0.3, "dukaan kab khulti hai")], ["Subah 9 baje."])
    assert said[-1] in webcall.GOODBYE.values()
    assert 1.4 < ws.closed < 2.6


@pytest.mark.parametrize("words, answer", [
    ("batasha chahiye", "Kitna kilo chahiye?"), ("batasha chahiye", "Ji, apna naam bata dijiye."),
    ("ek minute rukiye", "Ji, main line par hoon.")])
def test_somebody_who_is_thinking_is_waited_for(line, words, answer):
    ws, said = line([(0.3, words)], [answer])
    assert not ws.closed and said[-1] == answer


def test_ok_bye_to_the_agents_goodbye_needs_no_second_goodbye(call):
    async def run():
        call.session.add("user", "kal aaunga")
        call.session.add("assistant", "Theek hai, dhanyavaad, namaste.")
        await says(call, "ok bye", 40)

    asyncio.run(run())
    assert not call.asked and not call.turn and call.session.over
