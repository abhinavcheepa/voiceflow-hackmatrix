"""A newly signed-up business starts empty and only ever speaks for itself."""

import asyncio
import time
import uuid
from contextlib import contextmanager
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.speech import cloning
from app.core import db
from app.health import doctor
from app.speech import indicvoice_client
import main
from app.calls import vapi
from app.speech import voice
from app.calls import webcall
from app.security import webcall_gate


@pytest.fixture
def tenant(monkeypatch, tmp_path):
    """A fresh business 'ramesh_kumar' beside a main owner called Abhinav."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "main.db"))
    monkeypatch.setattr(db, "PLATFORM_DB_PATH", str(tmp_path / "platform.db"))
    monkeypatch.setattr(db, "_TENANTS_DIR", str(tmp_path / "tenants"))
    monkeypatch.setenv("OWNER_NAME", "Abhinav")
    monkeypatch.setenv("BUSINESS_NAME", "VoiceGuru Demo")
    db.init()
    db.init_platform()
    name = "t_" + uuid.uuid4().hex[:16]
    db.ensure_tenant_db(name)
    db.create_user("ramesh@example.com", "ramesh_kumar", "x", name, verified=1)
    return name


@contextmanager
def inside(tenant):
    tok = db.set_active_db_path(db.tenant_db_path(tenant))
    who = db.set_active_tenant(tenant)
    try:
        yield
    finally:
        db.reset_active_tenant(who)
        db.reset_active_db_path(tok)


def _agent(name="Sales"):
    return db.save_agent(None, name=name, prompt="Sell chairs.", greeting="Namaste!", language="Hinglish")


@pytest.fixture
def offline(monkeypatch):
    """No model, no speech, no rate limits: only the call plumbing is real."""
    async def reply(*_a, **_k):
        return "Namaste, boliye."

    async def stream(*_a, **_k):
        yield "Namaste, boliye."

    async def silent(*_a, **_k):
        return b""

    monkeypatch.setattr(brain, "reply", reply)
    monkeypatch.setattr(brain, "reply_stream", stream)
    monkeypatch.setattr(voice, "synthesize", silent)
    gate = webcall_gate.gate
    for history in (gate._tickets, gate._ip_history_ticket, gate._ip_history_ws, gate._active_calls,
                    gate._ip_daily_seconds_used):
        history.clear()
    gate._daily_seconds_used = 0.0
    monkeypatch.setattr(webcall_gate, "WEBCALL_PUBLIC", True)
    monkeypatch.setattr(webcall_gate, "ALLOWED_ORIGINS", [])


def test_new_business_has_no_agent_and_its_first_one_is_the_default(tenant):
    assert [a["name"] for a in db.get_agents()] == ["Front desk"]  # the main install still needs one
    with inside(tenant):
        assert db.get_agents() == []
        assert _agent()["isDefault"]
        assert not _agent("Support")["isDefault"]
    db.ensure_tenant_db(tenant)  # runs again at every login
    with inside(tenant):
        assert {a["name"] for a in db.get_agents()} == {"Sales", "Support"}


def test_names_come_from_the_business_never_from_the_main_owner(tenant):
    assert db.business_identity()[:2] == ("VoiceGuru Demo", "Abhinav")
    with inside(tenant):
        assert db.business_identity() == ("", "ramesh kumar", "")  # signup username until they give a name
        db.set_setting("owner_name", "Ramesh")
        db.set_setting("business_name", "Ramesh Furniture")
        assert db.business_identity() == ("Ramesh Furniture", "Ramesh", "")


@pytest.mark.parametrize("assistant", [False, True])
def test_every_prompt_names_the_right_owner(tenant, assistant):
    with inside(tenant):
        _agent()
        texts = [webcall.Session(assistant=assistant).prompt, brain.system_prompt(None), brain.identity_rule(),
                 brain.get_degraded_llm_reply("919999900001", "hi"),
                 vapi.assistant()["model"]["messages"][0]["content"]]
    for text in texts:
        assert "ramesh kumar" in text
        assert "Abhinav" not in text and "VoiceGuru Demo" not in text


def test_customer_call_uses_the_signed_in_business(tenant, offline):
    with inside(tenant):
        _agent()
    client = TestClient(main.app)
    client.cookies.set(auth.SESSION_COOKIE_NAME, auth.issue_session(tenant)[0])
    ticket = client.get("/api/web-call/ticket").json()["ticket"]
    with client.websocket_connect("/api/web-call/ws", subprotocols=[f"vf-ticket.{ticket}"]) as ws:
        assert ws.receive_json()["agent"] == "Sales"
    assert db.get_calls() == []
    with inside(tenant):
        assert len(db.get_calls()) == 1


def test_system_check_leaves_no_call_behind(tenant, offline):
    with inside(tenant):
        result = asyncio.run(doctor.check_webcall())
        assert result["status"] == "OK", result
        assert db.get_calls() == [] and db.get_stats()["totalCalls"] == 0


def _system_check(monkeypatch):
    """The dashboard's System Check with only the pretend web call real. Returns its row, the longest time
    nobody else was answered, and whether the shared connections stayed those of the server's own loop."""
    monkeypatch.setattr(doctor, "run_async_checks", AsyncMock(return_value=[]))
    monkeypatch.setattr(brain, "_pool", None)

    async def scenario():
        shared, waits = brain.http(), []

        async def somebody_else():
            while True:
                asked = time.perf_counter()
                await asyncio.sleep(0.02)
                waits.append(time.perf_counter() - asked)

        other = asyncio.create_task(somebody_else())
        await asyncio.sleep(0.1)
        rows = await doctor.run_doctor_checks()
        await asyncio.sleep(0.1)
        other.cancel()
        row = next(r for r in rows if r["name"] == "Web-Call WebSocket")
        return row, max(waits), brain.http() is shared, asyncio.get_running_loop()

    return asyncio.run(scenario())


def test_system_check_lets_everybody_else_be_answered(tenant, offline, monkeypatch):
    loops = set()

    async def slow_reply(*_a, **_k):
        brain.http()
        loops.add(asyncio.get_running_loop())
        await asyncio.sleep(1.2)
        yield "Namaste, boliye."

    async def slow_sound(*_a, **_k):
        loops.add(asyncio.get_running_loop())
        await asyncio.sleep(1.2)
        return b"sound"

    monkeypatch.setattr(brain, "reply_stream", slow_reply)
    monkeypatch.setattr(voice, "synthesize", slow_sound)
    row, longest_wait, same_pool, server_loop = _system_check(monkeypatch)
    assert row["status"] == "OK" and set(row) == {"name", "status", "message", "fix"}, row
    assert longest_wait < 1, f"everybody else waited {longest_wait:.1f} s"
    assert same_pool and loops == {server_loop}
    assert db.get_calls() == []


def test_system_check_gives_up_on_a_pretend_call_without_an_answer(tenant, offline, monkeypatch):
    async def never(*_a, **_k):
        await asyncio.sleep(3600)
        yield ""

    monkeypatch.setattr(brain, "reply_stream", never)
    monkeypatch.setattr(doctor, "WEBCALL_SECONDS", 0.5)
    row, longest_wait, same_pool, _ = _system_check(monkeypatch)
    assert row["status"] == "WARN" and set(row) == {"name", "status", "message", "fix"}, row
    assert longest_wait < 1 and same_pool
    assert webcall_gate.gate.active_count == 0 and db.get_calls() == []  # the line is free again


def test_a_cloned_voice_stays_with_the_business_that_recorded_it(tenant, tmp_path, monkeypatch):
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")
    monkeypatch.setattr(voice, "PROVIDER", "sarvam")
    monkeypatch.setattr(voice, "circuit_breaker", voice.TTSCircuitBreaker())
    monkeypatch.setattr(voice, "_sarvam_clones", lambda: False)
    monkeypatch.setattr(cloning, "missing", lambda: None)
    monkeypatch.setattr(cloning, "_CLONES_DIR", tmp_path)
    monkeypatch.setattr(cloning, "_normalize_audio_to_wav", lambda clip: clip)
    monkeypatch.setattr(cloning, "enroll_samples", lambda _paths, cid: cloning._path(cid).write_bytes(b"x"))
    samples = [("a.webm", b"same recording", "audio/webm")]

    def cloned():
        return [v["id"] for v in asyncio.run(voice.library()) if v["id"].startswith("clone:")]

    owners = asyncio.run(voice.clone("Owner", samples))
    with inside(tenant):
        assert cloned() == []
        with pytest.raises(ValueError):
            voice.select(owners, "Owner")
        with pytest.raises(RuntimeError):
            asyncio.run(voice.synthesize("Namaste", "Hindi", as_voice=owners))
        # Chosen before this rule existed: the shop goes back to a ready-made voice.
        db.set_setting(voice.VOICE_ID_KEY, owners)
        assert voice.voice_id() == voice.SARVAM_DEFAULT_VOICE
        assert not voice.profile()["cloned"]
        # Deleting or replacing it must not touch the owner's recording either.
        db.set_setting(voice.VOICE_ID_KEY, owners)
        asyncio.run(voice.delete_clone())
        db.set_setting(voice.VOICE_ID_KEY, owners)
        shops = asyncio.run(voice.clone("Ramesh", samples))
        assert shops != owners and cloned() == [shops] and voice.voice_id() == shops
    assert cloned() == [owners] and voice.voice_id() == owners


def test_voice_library_page_lists_only_the_signed_in_business(tenant, monkeypatch):
    asked = []
    monkeypatch.setattr("app.speech.omnivoice_preview.list_usable_voices", lambda who: asked.append(who) or [])
    monkeypatch.setattr(voice, "PROVIDER", "sarvam")
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")
    token = auth.issue_session(tenant)[0]
    with TestClient(main.app) as client:
        r = client.get("/api/voice/library", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and asked == [tenant]


def test_an_indic_voice_stays_with_the_business_that_recorded_it(tenant, monkeypatch):
    owners = {"mine": tenant, "theirs": "default"}
    deleted = []

    class VoiceCore:  # one key for the whole app, so it answers for every business
        async def list_voices(self, provider):
            return {"voices": [{"voice_id": v, "owner_id": o} for v, o in owners.items()]}

        async def get_voice(self, voice_id):
            return {"voice_id": voice_id, "owner_id": owners[voice_id]}

        async def delete_voice(self, voice_id):
            deleted.append(voice_id)
            return {"voice_id": voice_id}

    monkeypatch.setattr(indicvoice_client, "voice_core_client", VoiceCore())
    token = auth.issue_session(tenant)[0]
    with TestClient(main.app, headers={"Authorization": f"Bearer {token}"}) as client:
        assert [v["voice_id"] for v in client.get("/api/voice/indic").json()["voices"]] == ["mine"]
        assert client.delete("/api/voice/indic/theirs").status_code == 404
        assert client.delete("/api/voice/indic/mine").status_code == 200
    assert deleted == ["mine"]
    monkeypatch.setattr(voice, "PROVIDER", "sarvam")
    with inside(tenant):
        voice.select(f"indic:{tenant}:mine", "Mine")
        for other in ("indic:default:theirs", "indic:theirs"):
            with pytest.raises(ValueError):
                voice.select(other, "Theirs")
