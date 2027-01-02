"""Checks for the local voice-cloning pipeline wiring (voice.py <-> cloning.py).

The converter itself needs torch + OpenVoice; these tests swap it for a fake
so the routing — enrol, speak through the clone, fall back, delete — is checked
on any machine.

    python -m pytest test_cloning.py
"""

import asyncio
import io
import os
import tempfile
import wave

os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("VOICE_GENDER", None)
os.environ["VOICE_PROVIDER"] = "edge"

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.speech import cloning  # noqa: E402
from app.core import db  # noqa: E402
from app.calls import live_call  # noqa: E402
from app.speech import recording  # noqa: E402
from app.speech import voice  # noqa: E402

db.init()

calls: dict = {}


def _fake(monkeypatch, convert_ok=True):
    calls.clear()
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    monkeypatch.setattr(voice, "circuit_breaker", voice.TTSCircuitBreaker())
    monkeypatch.setattr(voice, "_sarvam_clones", lambda: False)
    monkeypatch.setattr(cloning, "missing", lambda: None)
    monkeypatch.setattr(cloning, "enroll", lambda clips, _owner="": calls.setdefault("enroll", clips) and "abc123")
    monkeypatch.setattr(cloning, "delete", lambda cid: calls.setdefault("deleted", cid))

    def convert(base, cid, tau=0.20, text="", cache=True):
        if not convert_ok:
            raise RuntimeError("torch exploded")
        calls["convert"] = (base, cid, tau, text, cache)
        return b"CLONED"

    monkeypatch.setattr(cloning, "convert", convert)

    async def edge(text, vid, locale, prosody=None):
        calls["edge"] = vid
        return b"BASE"

    monkeypatch.setattr(voice, "_edge_speak", edge)


def test_clone_enrols_every_clip_and_speaks_through_the_converter(monkeypatch):
    _fake(monkeypatch)
    vid = asyncio.run(voice.clone("Owner", [("a.webm", b"1", "audio/webm"),
                                            ("b.webm", b"2", "audio/webm")], gender_="male"))
    assert vid == "clone:abc123"
    assert calls["enroll"] == [b"1", b"2"]
    assert voice.profile()["cloned"] and voice.gender() == "male"

    assert asyncio.run(voice.synthesize("Namaste", "Hindi")) == b"CLONED"
    # Base voice matches the owner's gender and the caller's language.
    assert calls["edge"] == "hi-IN-MadhurNeural"
    assert calls["convert"] == (b"BASE", "abc123", 0.20, "Namaste,", True)
    asyncio.run(voice.synthesize("Hello", "English"))
    assert calls["edge"] == "en-IN-PrabhatNeural"


def test_a_failed_conversion_still_speaks(monkeypatch):
    _fake(monkeypatch, convert_ok=False)
    asyncio.run(voice.clone("Owner", [("a.webm", b"1", "audio/webm")]))
    assert asyncio.run(voice.synthesize("Namaste", "Hindi")) == b"BASE"


def test_deleting_the_clone_removes_its_embedding(monkeypatch):
    _fake(monkeypatch)
    asyncio.run(voice.clone("Owner", [("a.webm", b"1", "audio/webm")]))
    asyncio.run(voice.delete_clone())
    assert calls["deleted"] == "abc123"
    assert not voice.profile()["cloned"]


def test_clone_explains_what_to_install(monkeypatch):
    monkeypatch.setattr(cloning, "missing", lambda: "torch is not installed")
    try:
        asyncio.run(voice.clone("Owner", [("a.webm", b"1", "audio/webm")]))
    except RuntimeError as e:
        assert "torch is not installed" in str(e)
    else:
        raise AssertionError("must refuse with the install hint")
    assert voice.profile()["cloneMissing"] == "torch is not installed"


def test_clone_ids_cannot_escape_the_voices_folder():
    try:
        cloning._path("../../etc/passwd")
    except ValueError:
        pass
    else:
        raise AssertionError("path traversal must be rejected")


def test_convert_missing_converter_records_last_result(monkeypatch):
    """S4: Silent fallback when ToneColorConverter is unavailable must record failure in last_result."""
    monkeypatch.setattr(cloning, "_CONVERTER", None)
    monkeypatch.setattr(cloning, "_init_models", lambda: None)
    out = cloning.convert(b"BASE_AUDIO", "test_id")
    assert out == b"BASE_AUDIO"
    assert cloning.last_result["ok"] is False
    assert cloning.last_result["error"] == "ToneColorConverter unavailable"


def test_enroll_processes_all_clips(monkeypatch, tmp_path):
    """S5: enrolling 3 clips forwards all 3 normalized clip files to enroll_samples."""
    captured = []
    monkeypatch.setattr(cloning, "_normalize_audio_to_wav", lambda b: b"RIFF" + b)

    def fake_enroll_samples(paths, cid):
        captured.extend(paths)
        return {"id": cid, "path": str(tmp_path / f"{cid}.pt"), "size_bytes": 12}

    monkeypatch.setattr(cloning, "enroll_samples", fake_enroll_samples)
    cid = cloning.enroll([b"clip1", b"clip2", b"clip3"])
    assert len(cid) == 16
    assert len(captured) == 3


# ── cloned at Sarvam: what the hosted site uses ──

SAID = "यह मेरी आवाज़ है और मैं इस आवाज़ क्लोनिंग की अनुमति देता हूँ। नमस्ते।"


@pytest.fixture
def sarvam(monkeypatch):
    """A pretend Sarvam. `sarvam.asked` has every request, `sarvam.heard` is what it hears in a recording."""
    class Sarvam:
        asked, heard, voices, broken = [], SAID, 0, False

    here = Sarvam()
    here.asked = []

    def answer(request):
        here.asked.append((request.method, request.url.path, request.read()))
        if request.url.path == "/voices/create":
            here.voices += 1
            return httpx.Response(201, json={"data": {"voice_id": f"svc-{here.voices}", "reference_text": here.heard}})
        if request.method == "DELETE":
            return httpx.Response(204)
        if here.broken and request.url.path == "/voices/clone/stream":
            return httpx.Response(400, text="gone")
        return httpx.Response(200, content=b"SOUND")

    for name, value in {"ALLOW_EXTERNAL_TTS": "true", "VOICE_PROVIDER": "sarvam", "SARVAM_API_KEY": "k"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("app.security.outbound_http.ALLOW_EXTERNAL_TTS", True)
    client = httpx.AsyncClient
    monkeypatch.setattr(voice.httpx, "AsyncClient", lambda **k: client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(voice, "_tts_http", lambda: voice.httpx.AsyncClient())
    monkeypatch.setattr(voice, "_sarvam_key", lambda: "k")
    monkeypatch.setattr(voice, "_allow_external_tts", lambda: True)
    monkeypatch.setattr(voice, "_current_provider", lambda: "sarvam")
    monkeypatch.setattr(voice, "PROVIDER", "sarvam")
    monkeypatch.setattr(voice, "circuit_breaker", voice.TTSCircuitBreaker())
    monkeypatch.setattr(recording, "one_wav", b"".join)
    voice.clear_phrase_cache()
    yield here
    for key in (voice.SARVAM_CLONE_KEY, voice.VOICE_ID_KEY, voice.VOICE_NAME_KEY, voice.VOICE_SOURCE_KEY, voice.VOICE_GENDER_KEY):
        db.set_setting(key, "")


CLIPS = [("a.webm", b"1", "audio/webm")]


def test_a_voice_cloned_at_sarvam_speaks_everywhere(sarvam):
    assert voice.profile()["canClone"] and voice.profile()["cloneConsent"] in SAID
    mine = asyncio.run(voice.clone("Ramesh", CLIPS, gender_="male"))
    assert mine == "clone:svc-1" == voice.voice_id() and voice.profile()["cloned"] and voice.gender() == "male"
    assert b"Ramesh" not in sarvam.asked[0][2]  # Sarvam gets no person's name
    assert voice.sarvam_voice("Hindi") == ("svc-1", "hi-IN")  # live calls
    assert asyncio.run(voice.synthesize("Namaste ji", "Hindi")) == b"SOUND"  # WhatsApp voice notes
    assert sarvam.asked[-1][1] == "/voices/clone/stream" and b"svc-1" in sarvam.asked[-1][2]

    voice.select("ritu", "Ritu")  # another voice for a while: the clone stays in the list
    assert [v["id"] for v in asyncio.run(voice.library())][0] == mine
    assert voice.profile()["myClone"] == "Ramesh" and voice.gender() == "female"
    voice.select(mine, "Ramesh")
    assert voice.gender() == "male"
    assert not voice._usable_here("clone:svc-of-another-shop")

    assert asyncio.run(voice.clone("Ramesh 2", CLIPS)) == "clone:svc-2" == voice.voice_id()
    assert sarvam.asked[-1][:2] == ("DELETE", "/voices/delete/svc-1")  # one voice a shop
    asyncio.run(voice.delete_clone())
    assert sarvam.asked[-1][:2] == ("DELETE", "/voices/delete/svc-2")
    assert voice.voice_id() == "ritu" and not voice.profile()["myClone"]


@pytest.mark.parametrize("heard", ["", "नमस्ते, हमारी दुकान सुबह नौ बजे खुलती है।",
                                   "यह मेरी आवाज़ है और मैं इस की बात करता हूँ, यह दुकान है"])
def test_no_clone_without_spoken_consent(sarvam, heard):
    sarvam.heard = heard
    with pytest.raises(ValueError, match="Anumati"):
        asyncio.run(voice.clone("Someone", CLIPS))
    assert sarvam.asked[-1][:2] == ("DELETE", "/voices/delete/svc-1")
    assert voice.voice_id() == "ritu" and not voice.profile()["myClone"]


def test_a_ready_made_voice_speaks_when_the_clone_cannot(sarvam):
    asyncio.run(voice.clone("Ramesh", CLIPS, gender_="male"))
    sarvam.broken = True
    assert asyncio.run(voice.synthesize("Namaste ji", "Hindi")) == b"SOUND"
    assert sarvam.asked[-1][1] == "/text-to-speech/stream" and b"shubh" in sarvam.asked[-1][2]


def test_live_calls_ask_for_the_cloned_voice(monkeypatch):
    sent = []

    class Socket:
        async def send(self, m):
            sent.append(m)

    async def connect(url):
        sent.append(url)
        return Socket()

    monkeypatch.setattr(live_call, "_connect", connect)
    asyncio.run(live_call.Mouth("svc-1", "hi-IN", 8000)._connect())
    assert "/voices/clone/ws?" in sent[0] and '"voice_id": "svc-1"' in sent[1] and "speaker" not in sent[1]
    asyncio.run(live_call.Mouth("ritu", "hi-IN", 8000)._connect())
    assert "/text-to-speech/ws?model=bulbul:v3&" in sent[2] and '"speaker": "ritu"' in sent[3]


def test_recordings_become_one_wav():
    def clip(rate, seconds):
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setparams((1, 2, rate, 0, "NONE", ""))
            w.writeframes(b"\1\0" * int(rate * seconds))
        return b.getvalue()

    with wave.open(io.BytesIO(recording.one_wav([clip(48000, 1), clip(16000, 2)]))) as w:
        assert (w.getframerate(), w.getnchannels()) == (24000, 1)
    assert 2.9 < (len(recording.one_wav([clip(48000, 1), clip(16000, 2)])) / 48000) < 3.1
    assert recording.one_wav([b"not a sound"]) == b""
