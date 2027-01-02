"""Agent form attachments, including their lifetime and scope in real retrieval."""
import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.core import db
from app.ai import kb
import main
from app.ai import rag
from app.security import upload_security
from app.calls import webcall
from app.chat import whatsapp


PROFILE = {"name": "Reception", "prompt": "Answer from the clinic handbook.", "greeting": "Hello"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "agents.db"))
    monkeypatch.setattr(auth, "API_TOKEN", "attachment-test")
    monkeypatch.setenv("VF_OFFLINE", "1")
    monkeypatch.setattr(upload_security, "quota_manager", upload_security.UploadQuotaManager())
    db.init()
    rag.clear_rag_cache()
    # Skip the app lifespan, which runs the real automation worker.
    client = TestClient(main.app, headers={"Authorization": "Bearer attachment-test"})
    yield client
    client.close()
    rag.clear_rag_cache()


def save(client, files=(), *, agent_id=None, remove_ids=(), profile=PROFILE):
    data = {"profile": json.dumps(profile), "remove_ids": list(remove_ids)}
    if agent_id is not None:
        data["agent_id"] = agent_id
    return client.post("/api/agents/with-documents", data=data,
                       files=[("files", (name, content)) for name, content in files])


def test_documents_follow_the_saved_agent_through_retrieval_edit_and_delete(client):
    shared = client.post("/api/kb", files={"file": ("shared.txt", b"Parking entrance on North Road.")}).json()
    other = client.post("/api/agents", json={**PROFILE, "name": "Other desk"}).json()["id"]
    res = save(client, [("prices.csv", b"Service,Price\nZephyr fitting,725"),
                        ("hours.md", b"Reception opens at 9am.")])
    assert res.status_code == 200, res.text
    agent_id = res.json()["id"]

    def documents():
        return {d["filename"]: d["id"] for d in client.get("/api/kb", params={"agent_id": agent_id}).json()}

    docs = documents()
    assert set(docs) == {"shared.txt", "prices.csv", "hours.md"}
    assert [d["id"] for d in client.get("/api/kb").json()] == [shared["id"]]
    query = "Zephyr fitting price"
    assert "725" in rag.rag_context_block(agent_id, query, channel="whatsapp")
    assert rag.answer_query(agent_id, query)["cached"]
    assert "725" not in rag.rag_context_block(other, query, channel="whatsapp")
    assert not kb.search(other, "Zephyr")
    assert kb.search(other, "Parking entrance")

    res = save(client, [("updated.txt", b"Zephyr fitting price is 810.")], agent_id=agent_id,
               remove_ids=[docs["prices.csv"], shared["id"]], profile={**PROFILE, "name": "Updated reception"})
    assert res.status_code == 200 and res.json()["id"] == agent_id
    assert db.get_agent(agent_id)["name"] == "Updated reception"
    assert set(documents()) == {"shared.txt", "updated.txt", "hours.md"}
    answer = rag.answer_query(agent_id, query)
    assert not answer["cached"] and "810" in answer["answer"] and "725" not in answer["answer"]

    res = save(client, agent_id=agent_id, remove_ids=[docs["hours.md"]])
    assert res.status_code == 200
    assert set(documents()) == {"shared.txt", "updated.txt"}
    assert client.delete(f"/api/agents/{agent_id}").status_code == 200
    assert set(documents()) == {"shared.txt"}
    assert not kb.search(agent_id, "Zephyr")


def test_invalid_selection_preserves_profile_and_documents_for_retry(client):
    before = db.get_agents()
    files = [("valid.txt", b"Zephyr fitting costs 725."), ("broken.pdf", b"Invalid PDF")]
    response = save(client, files, profile={**PROFILE, "is_default": True})
    assert response.status_code == 400 and "broken.pdf" in response.json()["detail"]
    assert db.get_agents() == before
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM kb_docs").fetchone()[0] == 0

    saved = save(client, files[:1])
    assert saved.status_code == 200
    agent_id = saved.json()["id"]
    [doc] = db.list_kb_docs(agent_id)
    response = save(client, files, agent_id=agent_id, remove_ids=[doc["id"]],
                    profile={**PROFILE, "name": "Rejected edit", "is_default": True})
    assert response.status_code == 400
    assert db.get_agent(agent_id)["name"] == PROFILE["name"]
    assert db.list_kb_docs(agent_id) == [doc]
    assert db.get_agent()["id"] == before[0]["id"]


def test_missing_or_different_agent_cannot_claim_attachments(client):
    existing = db.get_agent()["id"]
    saved = save(client, [("private.txt", b"Confidential propeller chart.")])
    agent_id = saved.json()["id"]
    [doc] = db.list_kb_docs(agent_id)
    assert save(client, agent_id=existing, remove_ids=[doc["id"]]).status_code == 200
    assert db.list_kb_docs(agent_id) == [doc]
    assert save(client, [("orphan.txt", b"unclaimed")], agent_id=99999).status_code == 404
    assert db.list_kb_docs(99999) == []


def test_text_only_attachment_is_searchable_beside_embedded_shared_files(client, monkeypatch):
    shared = "Parking entrance on North Road."
    db.add_kb_document(None, "shared.txt", [shared], embeddings=[b"existing-vector"])
    response = save(client, [("fittings.txt", b"Zephyr fitting price is 725.")])
    agent_id = response.json()["id"]
    # The only semantic score belongs to the unrelated shared file.
    monkeypatch.setattr(kb, "_semantic_scored", lambda *args: [(shared, 0.12)])
    answer = rag.answer_query(agent_id, "Zephyr fitting price")
    assert answer["tier"] == "T1_LOCAL_GROUNDED"
    assert "725" in answer["answer"] and shared not in answer["answer"]


def test_selected_agents_documents_reach_the_call_and_whatsapp_reply_prompts(client, monkeypatch):
    saved = save(client, [("catalogue.txt", b"Zephyr fitting price is 725 rupees.")])
    agent_id = saved.json()["id"]
    query = "What is the Zephyr fitting price?"
    stream = Mock()
    monkeypatch.setattr(brain, "reply_stream", stream)
    monkeypatch.setattr(webcall, "speak_stream", AsyncMock())
    monkeypatch.setattr(webcall, "speak", AsyncMock())
    asyncio.run(webcall.respond(AsyncMock(), webcall.Session(agent_id), query))
    assert stream.call_args.kwargs["agent_id"] == agent_id
    assert "725 rupees" in stream.call_args.kwargs["kb_context"]

    phone = "12025550146"
    db.set_auto_reply_for(phone, True)
    db.set_setting("whatsapp_agent_id", str(agent_id))
    monkeypatch.setenv("TYPING_DELAY_MAX", "0")
    reply = AsyncMock(return_value="725 rupees.")
    monkeypatch.setattr(brain, "reply", reply)
    monkeypatch.setattr(whatsapp, "rate_limiter", whatsapp.WhatsAppRateLimiter())
    monkeypatch.setattr(whatsapp, "send_text", AsyncMock(return_value={}))
    asyncio.run(whatsapp.reply_to(phone, "Test caller", query, False, "English"))
    assert reply.await_args.kwargs["agent_id"] == agent_id
    assert "725 rupees" in reply.await_args.kwargs["kb_context"]

