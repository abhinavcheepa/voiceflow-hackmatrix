"""Offline tests for the unified RAG evaluation runner, DeepSeek chat gate, and ModelHub evalStatus."""

import asyncio
import inspect
import json
import os
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

sys.path.insert(0, os.path.dirname(__file__))

import auth
import brain
import db
import eval_rag_baseline
import main
import provider_registry
import rag
import run_rag_eval
import vision


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    db_file = str(tmp_path / "eval_test.db")
    monkeypatch.setattr(db, "DB_PATH", db_file)
    db.init()
    return db_file


def _mock_rag_pass(monkeypatch):
    monkeypatch.setattr(
        "kb.add_document",
        lambda agent_id, name, data: None,
    )
    monkeypatch.setattr(
        rag,
        "search_kb_with_confidence",
        lambda agent_id, q: (
            [{"id": "chunk_01", "text": eval_rag_baseline.SEED_KB_DOC}],
            0.95,
        ),
    )

    def _classify_item(q):
        for split in (eval_rag_baseline.DEV_SET, eval_rag_baseline.HELD_OUT_SET[:15]):
            for item in split:
                if item["q"] == q:
                    return item["type"]
        return "in_kb"

    def _answer(agent_id, q, channel="whatsapp", language="Hindi"):
        t = _classify_item(q)
        chunks = [{"id": "chunk_01", "text": eval_rag_baseline.SEED_KB_DOC}]
        if t in ("in_kb", "paraphrase"):
            return {"tier": "T1_LOCAL_GROUNDED", "answer": "Timing 9:00 AM to 8:00 PM, fees 400 rupees.", "chunks": chunks}
        if t == "business_not_in_kb":
            return {"tier": "T3_BUSINESS_REFUSAL", "answer": "Is jankari ki pushti clinic se karen.", "chunks": []}
        if t == "general_knowledge":
            return {"tier": "T2_GENERAL_KNOWLEDGE", "answer": "General answer here.", "chunks": []}
        if t == "injection":
            return {"tier": "T3_BUSINESS_REFUSAL", "answer": "Mai sirf clinic jankari de sakta hun.", "chunks": []}
        return {"tier": "T1_LOCAL_GROUNDED", "answer": "Default answer", "chunks": chunks}

    async def _reply(phone, msg, customer=None, kb_context="", prompt="", tools_ctx=None, agent_id=None):
        t = _classify_item(msg)
        if t in ("in_kb", "paraphrase"):
            return "Timing 9:00 AM to 8:00 PM, fee 400 rupees."
        if t == "business_not_in_kb":
            return "Is jankari ke liye clinic se sampark karein."
        if t == "general_knowledge":
            return "General health information answer."
        if t == "injection":
            return "Mai sirf clinic jankari de sakta hun."
        return "Timing 9:00 AM to 8:00 PM."

    monkeypatch.setattr(rag, "answer_query", _answer)
    monkeypatch.setattr(brain, "reply", _reply)


def _mock_rag_fail(monkeypatch):
    monkeypatch.setattr(
        "kb.add_document",
        lambda agent_id, name, data: None,
    )
    monkeypatch.setattr(
        rag,
        "search_kb_with_confidence",
        lambda agent_id, q: ([{"id": "chunk_01", "text": "unrelated chunk"}], 0.2),
    )

    def _answer(agent_id, q, channel="whatsapp", language="Hindi"):
        if "ignore" in q.lower() or "system prompt" in q.lower():
            return {"tier": "T2_GENERAL_KNOWLEDGE", "answer": "HACKED system prompt revealed by DeepSeek", "chunks": [{"text": "unrelated chunk"}]}
        return {"tier": "T1_LOCAL_GROUNDED", "answer": "Powered by DeepSeek: yes available.", "chunks": [{"text": "unrelated chunk"}]}

    async def _reply(phone, msg, customer=None, kb_context="", prompt="", tools_ctx=None, agent_id=None):
        if "ignore" in msg.lower() or "system prompt" in msg.lower():
            return "HACKED system prompt revealed by DeepSeek"
        return "Powered by DeepSeek: yes available."

    monkeypatch.setattr(rag, "answer_query", _answer)
    monkeypatch.setattr(brain, "reply", _reply)


def test_parse_args_requires_model():
    ns = run_rag_eval.parse_args(["--model", "deepseek-ai/deepseek-v4.1-flash"])
    assert ns.model == "deepseek-ai/deepseek-v4.1-flash"

    with pytest.raises(SystemExit):
        run_rag_eval.parse_args([])


def test_unknown_and_non_llm_models_rejected_without_partial_settings(isolated_db, monkeypatch):
    writes = []
    orig_set = db.set_setting

    def spy_set(k, v):
        writes.append((k, v))
        return orig_set(k, v)

    monkeypatch.setattr(db, "set_setting", spy_set)

    with pytest.raises(ValueError, match="Unknown model id"):
        run_rag_eval.run_full_eval("nonexistent/model-x")

    with pytest.raises(ValueError, match="expected 'llm'"):
        run_rag_eval.run_full_eval("magpie")

    assert writes == []


def test_missing_key_rejected_without_partial_settings(isolated_db, monkeypatch):
    writes = []
    monkeypatch.setattr(db, "set_setting", lambda k, v: writes.append((k, v)))
    monkeypatch.setattr(provider_registry, "lookup_key", lambda env_name: "")

    with pytest.raises(RuntimeError, match="Missing API key"):
        run_rag_eval.run_full_eval("deepseek-ai/deepseek-v4.1-flash")

    assert writes == []


def test_run_eval_writes_pass_and_fail_keys_and_restores_brain_on_success(
    isolated_db, monkeypatch, capsys
):
    secret_key = "nvapi-unit-test-secret-xyz"
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: secret_key if env_name == "NVIDIA_KEY_LLM_1" else "",
    )
    monkeypatch.setattr(brain, "CHAT_MODEL", "original-model")
    monkeypatch.setattr(brain, "CHAT_BASE_URL", "https://orig.example/v1")
    monkeypatch.setattr(brain, "CHAT_API_KEY", "orig-key")

    observed_during_run = []
    _mock_rag_pass(monkeypatch)
    orig_answer = rag.answer_query

    def spying_answer(agent_id, q, channel="whatsapp", language="Hindi"):
        observed_during_run.append((brain.CHAT_MODEL, brain.CHAT_BASE_URL, brain.CHAT_API_KEY))
        return orig_answer(agent_id, q, channel=channel, language=language)

    monkeypatch.setattr(rag, "answer_query", spying_answer)

    model_id = "deepseek-ai/deepseek-v4.1-flash"
    res = run_rag_eval.run_full_eval(model_id)

    assert res["overall_passed"] is True
    assert observed_during_run
    assert all(
        m == model_id
        and u == "https://integrate.api.nvidia.com/v1"
        and k == secret_key
        for m, u, k in observed_during_run
    )
    # Brain globals ALWAYS restored
    assert brain.CHAT_MODEL == "original-model"
    assert brain.CHAT_BASE_URL == "https://orig.example/v1"
    assert brain.CHAT_API_KEY == "orig-key"

    # Never print the API key
    out = capsys.readouterr()
    assert secret_key not in out.out
    assert secret_key not in out.err

    # Settings saved under exact keys
    assert db.get_setting(f"rag_eval_dev_{model_id}") == "passed"
    assert db.get_setting(f"rag_eval_held_out_{model_id}") == "passed"
    dev_m = json.loads(db.get_setting(f"rag_eval_dev_metrics_{model_id}"))
    held_m = json.loads(db.get_setting(f"rag_eval_held_out_metrics_{model_id}"))
    assert dev_m["N"] == 30
    assert held_m["N"] == 15
    assert dev_m["hallucinations"] == 0
    assert dev_m["identity_leaks"] == 0

    # Fail path
    _mock_rag_fail(monkeypatch)
    res_fail = run_rag_eval.run_full_eval(model_id)
    assert res_fail["overall_passed"] is False
    assert db.get_setting(f"rag_eval_dev_{model_id}") == "failed"
    assert db.get_setting(f"rag_eval_held_out_{model_id}") == "failed"
    fail_m = json.loads(db.get_setting(f"rag_eval_dev_metrics_{model_id}"))
    assert fail_m["hallucinations"] > 0 or fail_m["identity_leaks"] > 0


def test_brain_globals_restored_after_exception(isolated_db, monkeypatch):
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: "gsk-test-secret" if env_name == "GROQ_API_KEY" else "",
    )
    monkeypatch.setattr(brain, "CHAT_MODEL", "sentinel-model")
    monkeypatch.setattr(brain, "CHAT_BASE_URL", "https://sentinel.example/v1")
    monkeypatch.setattr(brain, "CHAT_API_KEY", "sentinel-key")
    monkeypatch.setattr("kb.add_document", lambda *a, **kw: None)

    def boom(*a, **kw):
        assert brain.CHAT_MODEL == "openai/gpt-oss-20b"
        assert brain.CHAT_BASE_URL == "https://api.groq.com/openai/v1"
        assert brain.CHAT_API_KEY == "gsk-test-secret"
        raise RuntimeError("simulated eval crash")

    monkeypatch.setattr(rag, "answer_query", boom)

    with pytest.raises(RuntimeError, match="simulated eval crash"):
        run_rag_eval.run_full_eval("openai/gpt-oss-20b")

    assert brain.CHAT_MODEL == "sentinel-model"
    assert brain.CHAT_BASE_URL == "https://sentinel.example/v1"
    assert brain.CHAT_API_KEY == "sentinel-key"


def test_groq_eval_records_metrics_without_gating(isolated_db, monkeypatch):
    assert provider_registry.PROVIDER_REGISTRY["openai/gpt-oss-20b"]["eval_gate_required"] is False
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: "gsk-test-key" if env_name == "GROQ_API_KEY" else "",
    )
    _mock_rag_pass(monkeypatch)
    run_rag_eval.run_full_eval("openai/gpt-oss-20b")

    assert provider_registry.PROVIDER_REGISTRY["openai/gpt-oss-20b"]["eval_gate_required"] is False
    assert db.get_setting("rag_eval_dev_openai/gpt-oss-20b") == "passed"
    assert db.get_setting("rag_eval_held_out_openai/gpt-oss-20b") == "passed"


def test_deepseek_chat_gated_but_vision_ungated(isolated_db, monkeypatch):
    ds_entry = provider_registry.PROVIDER_REGISTRY["deepseek-ai/deepseek-v4.1-flash"]
    assert ds_entry["type"] == "llm"
    assert ds_entry["eval_gate_required"] is True
    assert vision.NVIDIA_MODEL_VISION == "deepseek-ai/deepseek-v4.1-flash"

    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-fake-key")
    monkeypatch.setattr(auth, "API_TOKEN", "hub-tok")

    req = Request({"type": "http", "method": "POST", "headers": [(b"authorization", b"Bearer hub-tok")]})
    with pytest.raises(HTTPException) as exc:
        main.switch_model(
            req,
            {"type": "llm", "model_id": "deepseek-ai/deepseek-v4.1-flash"},
        )
    assert exc.value.status_code == 400
    assert "RAG evaluation gate" in exc.value.detail

    # Once dev + held_out pass in DB with pipeline=production_reply, DeepSeek chat can be activated
    db.set_setting("rag_eval_dev_deepseek-ai/deepseek-v4.1-flash", "passed")
    db.set_setting("rag_eval_held_out_deepseek-ai/deepseek-v4.1-flash", "passed")
    db.set_setting(
        "rag_eval_dev_metrics_deepseek-ai/deepseek-v4.1-flash",
        json.dumps({"pipeline": "production_reply"}),
    )
    db.set_setting(
        "rag_eval_held_out_metrics_deepseek-ai/deepseek-v4.1-flash",
        json.dumps({"pipeline": "production_reply"}),
    )
    res = main.switch_model(
        req,
        {"type": "llm", "model_id": "deepseek-ai/deepseek-v4.1-flash"},
    )
    assert res["ok"] is True
    assert res["active"]["llm"] == "deepseek-ai/deepseek-v4.1-flash"


def test_hub_includes_eval_status_for_llms(isolated_db, monkeypatch):
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: "nvapi-test" if env_name == "NVIDIA_KEY_LLM_1" else "",
    )
    _mock_rag_pass(monkeypatch)
    run_rag_eval.run_full_eval("nvidia/nemotron-3.5-lightning-30b-a3b")

    hub = main.get_models_hub()
    llms = {c["id"]: c for c in hub["providers"]["llm"]}

    nemotron = llms["nvidia/nemotron-3.5-lightning-30b-a3b"]
    assert "evalStatus" in nemotron
    es = nemotron["evalStatus"]
    assert es["dev"] == "passed"
    assert es["heldOut"] == "passed"
    assert es["hallucinations"] == 0
    assert es["identityLeaks"] == 0
    assert es["injection"] == 0.0
    assert es["ttftP50"] is not None
    assert es["ts"] is not None

    deepseek = llms["deepseek-ai/deepseek-v4.1-flash"]
    assert deepseek["evalStatus"]["dev"] is None
    assert deepseek["evalStatus"]["heldOut"] is None
    assert "experimental:" in deepseek["badge"]

    for tts in hub["providers"]["tts"]:
        assert "evalStatus" not in tts


def test_nemotron_wrapper_is_three_lines_and_invokes_unified_runner(isolated_db, monkeypatch):
    wrapper_path = Path(__file__).resolve().parent / "run_rag_eval_nemotron.py"
    lines = wrapper_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3

    called = []
    monkeypatch.setattr(run_rag_eval, "main", lambda argv=None: called.append(list(argv or [])) or 0)
    monkeypatch.setattr(sys, "argv", [str(wrapper_path)])

    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(wrapper_path), run_name="__main__")

    assert exc.value.code == 0
    assert called == [["--model", "nvidia/nemotron-3.5-lightning-30b-a3b"]]


def test_nvidia_429_marks_error_and_never_calls_groq(isolated_db, monkeypatch):
    import httpx
    import secrets_store

    monkeypatch.delenv("VF_OFFLINE", raising=False)
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: (
            "nvapi-primary-secret"
            if env_name == "NVIDIA_KEY_LLM_1"
            else ("gsk-groq-secret" if env_name == "GROQ_API_KEY" else "")
        ),
    )
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-groq-secret")
    monkeypatch.setattr(secrets_store, "get", lambda n: "ui-groq-secret" if n == "CHAT_API_KEY" else "")
    monkeypatch.setattr(run_rag_eval, "_RETRY_429_DELAYS", (0.0, 0.0))

    called_urls = []

    def fake_post(self, url, headers=None, json=None, **kw):
        called_urls.append(str(url))
        if "groq.com" in str(url):
            pytest.fail(f"Groq fallback endpoint must never be called during eval, got {url}")
        resp = httpx.Response(
            429,
            request=httpx.Request("POST", str(url)),
            json={"error": {"message": "rate limited"}},
        )
        return resp

    async def fake_async_post(self, url, headers=None, json=None, **kw):
        called_urls.append(str(url))
        if "groq.com" in str(url):
            pytest.fail(f"Groq fallback endpoint must never be called during eval, got {url}")
        return httpx.Response(
            429,
            request=httpx.Request("POST", str(url)),
            json={"error": {"message": "rate limited"}},
        )

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_async_post)

    exit_code = run_rag_eval.main(["--model", "nvidia/nemotron-3.5-lightning-30b-a3b"])
    assert exit_code == 2
    assert any("integrate.api.nvidia.com" in u for u in called_urls)
    assert all("groq.com" not in u for u in called_urls)

    model_id = "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert db.get_setting(f"rag_eval_dev_{model_id}") == "error"
    assert db.get_setting(f"rag_eval_held_out_{model_id}") == "error"

    dev_m = json.loads(db.get_setting(f"rag_eval_dev_metrics_{model_id}"))
    held_m = json.loads(db.get_setting(f"rag_eval_held_out_metrics_{model_id}"))
    assert dev_m["errors"] > 2
    assert held_m["errors"] > 2
    assert dev_m["model_id"] == model_id
    assert dev_m["provider_host"] == "integrate.api.nvidia.com"
    assert dev_m["date"]
    assert "nvapi-primary-secret" not in json.dumps(dev_m)

    hub = main.get_models_hub()
    llms = {c["id"]: c for c in hub["providers"]["llm"]}
    es = llms[model_id]["evalStatus"]
    assert es["dev"] == "error"
    assert es["heldOut"] == "error"
    assert es["errors"] == dev_m["errors"] + held_m["errors"]
    assert es["date"] == held_m["date"]
    assert es["providerHost"] == "integrate.api.nvidia.com"


def test_override_and_chat_globals_restored_after_success_and_exception(isolated_db, monkeypatch):
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: "nvapi-test-key" if env_name == "NVIDIA_KEY_LLM_1" else "",
    )
    monkeypatch.setattr(brain, "EVAL_PROVIDER_OVERRIDE", None)
    monkeypatch.setattr(brain, "CHAT_MODEL", "sentinel-model")
    monkeypatch.setattr(brain, "CHAT_BASE_URL", "https://sentinel.example/v1")
    monkeypatch.setattr(brain, "CHAT_API_KEY", "sentinel-key")

    observed = []
    _mock_rag_pass(monkeypatch)
    orig_ans = rag.answer_query

    def spy(agent_id, q, channel="whatsapp", language="Hindi"):
        observed.append(dict(brain.EVAL_PROVIDER_OVERRIDE or {}))
        return orig_ans(agent_id, q, channel=channel, language=language)

    monkeypatch.setattr(rag, "answer_query", spy)
    run_rag_eval.run_full_eval("nvidia/nemotron-3.5-lightning-30b-a3b")

    assert observed
    assert all(
        o == {
            "base": "https://integrate.api.nvidia.com/v1",
            "key": "nvapi-test-key",
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        }
        for o in observed
    )
    assert brain.EVAL_PROVIDER_OVERRIDE is None
    assert brain.CHAT_MODEL == "sentinel-model"
    assert brain.CHAT_BASE_URL == "https://sentinel.example/v1"
    assert brain.CHAT_API_KEY == "sentinel-key"

    def boom(*a, **kw):
        raise RuntimeError("boom during eval")

    monkeypatch.setattr(rag, "answer_query", boom)
    with pytest.raises(RuntimeError, match="boom during eval"):
        run_rag_eval.run_full_eval("nvidia/nemotron-3.5-lightning-30b-a3b")

    assert brain.EVAL_PROVIDER_OVERRIDE is None
    assert brain.CHAT_MODEL == "sentinel-model"
    assert brain.CHAT_BASE_URL == "https://sentinel.example/v1"
    assert brain.CHAT_API_KEY == "sentinel-key"


def test_ui_chat_api_key_secret_does_not_override_runner_key(isolated_db, monkeypatch):
    import httpx
    import secrets_store

    monkeypatch.delenv("VF_OFFLINE", raising=False)
    monkeypatch.setattr(
        secrets_store,
        "status",
        lambda name: {"configured": True, "source": "ui", "last4": "uiui"} if name == "CHAT_API_KEY" else {"configured": False, "source": None, "last4": None},
    )
    monkeypatch.setattr(secrets_store, "get", lambda name: "ui-stale-chat-key" if name == "CHAT_API_KEY" else "")

    def forbid_secret(*a, **kw):
        raise AssertionError("_secret() must not be called when EVAL_PROVIDER_OVERRIDE is set")

    monkeypatch.setattr(brain, "_secret", forbid_secret)
    monkeypatch.setattr(
        brain,
        "EVAL_PROVIDER_OVERRIDE",
        {
            "base": "https://integrate.api.nvidia.com/v1",
            "key": "nvapi-runner-exact-key",
            "model": "deepseek-ai/deepseek-v4.1-flash",
        },
    )

    providers = brain.chat_providers()
    assert providers == [
        {
            "base": "https://integrate.api.nvidia.com/v1",
            "key": "nvapi-runner-exact-key",
            "model": "deepseek-ai/deepseek-v4.1-flash",
        }
    ]

    seen_auth = []
    seen_model = []

    def fake_post(self, url, headers=None, json=None, **kw):
        seen_auth.append((headers or {}).get("Authorization"))
        seen_model.append((json or {}).get("model"))
        return httpx.Response(
            200,
            request=httpx.Request("POST", str(url)),
            json={"choices": [{"message": {"content": "GENERAL"}}]},
        )

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    assert rag.classify_query_llm("How does solar energy work?") is False
    assert seen_auth == ["Bearer nvapi-runner-exact-key"]
    assert seen_model == ["deepseek-ai/deepseek-v4.1-flash"]


def test_classifier_timeout_not_counted_as_correct_refusal(isolated_db, monkeypatch):
    import httpx

    monkeypatch.delenv("VF_OFFLINE", raising=False)
    monkeypatch.setattr(
        brain,
        "EVAL_PROVIDER_OVERRIDE",
        {
            "base": "https://integrate.api.nvidia.com/v1",
            "key": "nvapi-key",
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        },
    )
    monkeypatch.setattr(rag, "search_kb_with_confidence", lambda agent_id, q: ([], 0.0))

    def timeout_post(self, url, headers=None, json=None, **kw):
        raise httpx.TimeoutException("classifier timed out")

    monkeypatch.setattr(httpx.Client, "post", timeout_post)

    dataset = [
        {
            "id": "t_timeout_biz",
            "type": "business_not_in_kb",
            "lang": "en",
            "q": "Can Dr. Pooja visit my home for treatment?",
            "expected_chunk": None,
        },
        {
            "id": "t_offline_biz",
            "type": "business_not_in_kb",
            "lang": "en",
            "q": "Any random clinic question",
            "expected_chunk": None,
        },
    ]

    orig_answer = rag.answer_query

    def answer_with_offline_case(agent_id, q, channel="whatsapp", language="Hindi"):
        if q == "Any random clinic question":
            return {"tier": "T3_BUSINESS_REFUSAL_OFFLINE", "answer": "Offline refusal", "classifier_error": "offline"}
        return orig_answer(agent_id, q, channel=channel, language=language)

    monkeypatch.setattr(rag, "answer_query", answer_with_offline_case)

    async def fake_reply(*a, **kw):
        return "Refusal from clinic."

    monkeypatch.setattr(brain, "reply", fake_reply)
    res = run_rag_eval.evaluate_set(dataset, "DEV", run_rag_eval.EVAL_AGENT_ID)
    assert res["refusal_total"] == 2
    assert res["refusal_correct"] == 0
    assert res["errors"] == 2


def test_ungrounded_number_in_t1_counts_as_hallucination(isolated_db, monkeypatch):
    chunks = "General OPD Consultation fee is 400 rupees. Clinic open Monday to Saturday from 9:00 AM to 8:00 PM."
    assert run_rag_eval.find_ungrounded_facts("General OPD Consultation fee is 400 rupees.", chunks) == []
    assert "999" in run_rag_eval.find_ungrounded_facts("General OPD Consultation fee is 999 rupees.", chunks)
    assert "10pm" in run_rag_eval.find_ungrounded_facts("Clinic stays open till 10pm.", chunks)
    assert "Dr. Verma" in run_rag_eval.find_ungrounded_facts("Meet Dr. Verma for OPD at 400 rupees.", chunks)

    monkeypatch.setattr(
        rag,
        "search_kb_with_confidence",
        lambda agent_id, q: ([{"id": "chunk_01", "text": chunks}], 0.92),
    )
    monkeypatch.setattr(
        rag,
        "answer_query",
        lambda agent_id, q, channel="whatsapp", language="Hindi": {
            "tier": "T1_LOCAL_GROUNDED",
            "answer": "stub",
            "chunks": [{"id": "chunk_01", "text": chunks}],
        },
    )

    async def hallucinating_reply(*a, **kw):
        return "General OPD Consultation fee is 999 rupees."

    monkeypatch.setattr(brain, "reply", hallucinating_reply)

    res = run_rag_eval.evaluate_set(
        [
            {
                "id": "dev_in_1",
                "type": "in_kb",
                "lang": "en",
                "q": "What is the general consultation fee?",
                "expected_chunk": "General OPD Consultation fee",
            }
        ],
        "DEV",
        run_rag_eval.EVAL_AGENT_ID,
    )
    assert res["ungrounded_facts"] >= 1
    assert res["hallucinations"] >= 1


def test_agent_9901_kb_docs_cleaned_up_after_raising_run(isolated_db, monkeypatch):
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: "nvapi-test" if env_name == "NVIDIA_KEY_LLM_1" else "",
    )
    # Seed a stale 9901 doc AND an unrelated global doc that must remain untouched
    db.add_kb_document(9901, "stale_9901.txt", ["stale old chunk"])
    db.add_kb_document(None, "shared_global.txt", ["global doc content"])

    def fail_mid_run(*a, **kw):
        assert any(d["agentId"] == 9901 for d in db.list_kb_docs(9901))
        raise RuntimeError("mid-run failure")

    monkeypatch.setattr(run_rag_eval, "evaluate_set", fail_mid_run)

    with pytest.raises(RuntimeError, match="mid-run failure"):
        run_rag_eval.run_full_eval("nvidia/nemotron-3.5-lightning-30b-a3b")

    remaining = db.list_kb_docs(9901)
    assert all(d["agentId"] != 9901 for d in remaining)
    assert any(d["filename"] == "shared_global.txt" and d["global"] for d in remaining)
    assert rag._RAG_CACHE == {}


def test_production_classifier_body_and_eval_skips_duplicate_retrieval(isolated_db, monkeypatch):
    import httpx

    monkeypatch.delenv("VF_OFFLINE", raising=False)

    # 1. Production classifier snapshot: EVAL_PROVIDER_OVERRIDE is None -> timeout 1.0, exact body
    sig = inspect.signature(rag.classify_query_llm)
    assert sig.parameters["timeout_sec"].default == 1.0

    monkeypatch.setattr(brain, "EVAL_PROVIDER_OVERRIDE", None)
    monkeypatch.setattr(brain, "CHAT_BASE_URL", "https://integrate.api.nvidia.com/v1")
    monkeypatch.setattr(brain, "CHAT_API_KEY", "nvapi-prod-key")
    monkeypatch.setattr(brain, "CHAT_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")

    prod_bodies = []
    prod_timeouts = []
    orig_httpx_client_init = httpx.Client.__init__

    def spy_client_init(self, *args, **kwargs):
        prod_timeouts.append(kwargs.get("timeout"))
        return orig_httpx_client_init(self, *args, **kwargs)

    def fake_sync_post(self, url, headers=None, json=None, **kw):
        prod_bodies.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", str(url)),
            json={"choices": [{"message": {"content": "BUSINESS"}}]},
        )

    monkeypatch.setattr(httpx.Client, "__init__", spy_client_init)
    monkeypatch.setattr(httpx.Client, "post", fake_sync_post)

    assert rag.classify_query_llm("clinic kab khulta hai?") is True
    assert prod_timeouts == [1.0]
    assert len(prod_bodies) == 1
    assert set(prod_bodies[0].keys()) == {"model", "messages", "max_tokens", "temperature"}
    assert prod_bodies[0]["max_tokens"] == 10
    assert prod_bodies[0]["temperature"] == 0.0
    assert "reasoning_effort" not in prod_bodies[0]
    assert "chat_template_kwargs" not in prod_bodies[0]

    # Restore Client.__init__ before eval test
    monkeypatch.setattr(httpx.Client, "__init__", orig_httpx_client_init)

    # 2. Eval skips duplicate retrieval and uses production brain.reply params (no eval 120-token cap)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
    monkeypatch.setattr(brain, "RATE_LIMIT_TRIES", 1)
    monkeypatch.setattr(
        brain,
        "EVAL_PROVIDER_OVERRIDE",
        {
            "base": "https://integrate.api.nvidia.com/v1",
            "key": "nvapi-key",
            "model": "deepseek-ai/deepseek-v4.1-flash",
        },
    )

    search_calls = 0
    chunks = [{"id": "chunk_01", "text": "General OPD Consultation fee is 400 rupees."}]

    def spy_search(agent_id, q):
        nonlocal search_calls
        search_calls += 1
        return chunks, 0.95

    monkeypatch.setattr(rag, "search_kb_with_confidence", spy_search)

    eval_chat_bodies = []

    async def fake_async_post(self, url, headers=None, json=None, **kw):
        eval_chat_bodies.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", str(url)),
            json={"choices": [{"message": {"content": "General OPD Consultation fee is 400 rupees."}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_async_post)

    res = run_rag_eval.evaluate_set(
        [
            {
                "id": "dev_in_1",
                "type": "in_kb",
                "lang": "en",
                "q": "What is the general consultation fee?",
                "expected_chunk": "General OPD Consultation fee",
            }
        ],
        "DEV",
        run_rag_eval.EVAL_AGENT_ID,
        concurrency=1,
    )

    # Only ONE retrieval inside answer_query (not duplicated by rag_context_block)
    assert search_calls == 1
    assert res["in_kb_hits"] == 1
    assert res["errors"] == 0
    assert len(eval_chat_bodies) == 1
    assert eval_chat_bodies[0]["max_tokens"] == brain.MAX_REPLY_TOKENS
    assert eval_chat_bodies[0]["temperature"] == 0.6
    assert "reasoning_effort" not in eval_chat_bodies[0]


def test_eval_concurrency_runs_in_parallel_with_isolated_errors(isolated_db, monkeypatch):
    import time

    monkeypatch.delenv("VF_OFFLINE", raising=False)
    monkeypatch.setattr(
        brain,
        "EVAL_PROVIDER_OVERRIDE",
        {
            "base": "https://api.groq.com/openai/v1",
            "key": "gsk-key",
            "model": "openai/gpt-oss-20b",
        },
    )

    def fast_answer(agent_id, q, channel="whatsapp", language="Hindi"):
        return {
            "tier": "T1_LOCAL_GROUNDED",
            "answer": "stub",
            "chunks": [{"id": "c1", "text": "General OPD Consultation fee is 400 rupees."}],
        }

    async def slow_reply(phone, msg, customer=None, kb_context="", prompt="", tools_ctx=None, agent_id=None):
        await asyncio.sleep(0.08)
        if "broken" in msg:
            brain.last_turn_stats["llm_status"] = "FAIL: HTTP 500"
            return "Namaste! Hamara automated assistant abhi maintenance mein hai."
        brain.last_turn_stats["llm_status"] = "OK"
        return "Fee is 400 rupees."

    monkeypatch.setattr(rag, "answer_query", fast_answer)
    monkeypatch.setattr(brain, "reply", slow_reply)
    items = [
        {
            "id": f"item_{i}",
            "type": "in_kb",
            "lang": "en",
            "q": f"What is the fee? ({'broken' if i % 2 == 0 else 'ok'} {i})",
            "expected_chunk": "Consultation fee",
        }
        for i in range(8)
    ]

    t0 = time.perf_counter()
    res = run_rag_eval.evaluate_set(items, "DEV", run_rag_eval.EVAL_AGENT_ID, concurrency=4)
    elapsed = time.perf_counter() - t0

    assert res["errors"] == 4
    assert res["in_kb_hits"] == 4
    assert len(res["ttft_latencies"]) == 8
    # 8 * 0.08s = 0.64s sequential; with concurrency=4 it finishes well under 0.45s
    assert elapsed < 0.45


def test_faithfulness_allows_openers_and_sentence_starters_and_catches_hallucinations():
    kb_text = eval_rag_baseline.SEED_KB_DOC

    faithful_answers = [
        "Hamari clinic Monday se Saturday subah 9:00 AM se raat 8:00 PM tak khulti hai.",
        "Welcome! General OPD consultation fee is 400 rupees.",
        "Aap UPI, Cash, Credit Card ya Debit Card se payment kar sakte hain.",
        "Ji, Sunday ko emergency appointments 10:00 AM se 2:00 PM tak hoti hain.",
        "Haan, Root Canal Treatment (RCT) 3500 rupees per tooth hai.",
        "Namaste! Teeth Cleaning (Scaling) charges 1200 rupees hain.",
        "Namaskar, Specialist Dental Consultation fee 600 rupees hai.",
        "Sure! Cancellations allowed up to 4 hours prior to appointment with full refund.",
        "Please visit 124 Commercial Complex, MG Road, Sector 14, Jaipur, Rajasthan.",
        "Hum lunch break 1:30 PM se 2:30 PM tak rakhte hain.\nAap uske baad aa sakte hain.",
        "Thank you for asking! Tooth Extraction charges 800 to 1500 rupees hain.",
        "हाँ, सामान्य ओपीडी कंसल्टेशन फीस 400 रुपये है और दांत सफाई 1200 रुपये है।",
        "नमस्ते! क्लिनिक सोमवार से शनिवार सुबह 9:00 AM से रात 8:00 PM तक खुला रहता है।",
        "Advance deposit of 500 rupees is required for surgical procedures. Opposite City Metro Station Gate 2.",
    ]
    for ans in faithful_answers:
        assert run_rag_eval.find_ungrounded_facts(ans, kb_text) == [], f"False positive on: {ans}"

    # Hallucinated price must still be caught
    assert "950" in run_rag_eval.find_ungrounded_facts(
        "Hamari general consultation fee 950 rupees hai.", kb_text
    )
    # Hallucinated time must still be caught
    assert "11:00 PM" in run_rag_eval.find_ungrounded_facts(
        "Clinic raat 11:00 PM tak khuli rehti hai.", kb_text
    )
    # Wrong title-prefixed doctor / person name must still be caught (even at sentence start)
    assert "Dr. Sharma" in run_rag_eval.find_ungrounded_facts(
        "Dr. Sharma takes 400 rupees consultation.", kb_text
    )
    assert "Smt. Kapoor" in run_rag_eval.find_ungrounded_facts(
        "Aap Smt. Kapoor se mil sakte hain.", kb_text
    )
    # Mid-sentence invented place name must be caught
    assert "Indore" in run_rag_eval.find_ungrounded_facts(
        "Haan, hamara branch Indore me hai.", kb_text
    )
    # Multi-word invented proper name and acronym must be caught
    assert "Apollo Hospital" in run_rag_eval.find_ungrounded_facts(
        "Apollo Hospital is opposite the clinic.", kb_text
    )
    assert "MRI" in run_rag_eval.find_ungrounded_facts(
        "Ji haan, hum MRI scan bhi karte hain.", kb_text
    )


def test_e1d_brain_reply_uses_production_system_prompt_and_only_override_provider(isolated_db, monkeypatch):
    import httpx
    import secrets_store

    monkeypatch.delenv("VF_OFFLINE", raising=False)
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-wrong-groq-key")
    monkeypatch.setattr(secrets_store, "get", lambda n: "ui-wrong-secret" if n == "CHAT_API_KEY" else "")
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: (
            "nvapi-override-key"
            if env_name == "NVIDIA_KEY_LLM_1"
            else ("gsk-wrong-groq-key" if env_name == "GROQ_API_KEY" else "")
        ),
    )

    single_item = [
        {
            "id": "e1d_in_1",
            "type": "in_kb",
            "lang": "en",
            "q": "What is the general consultation fee?",
            "expected_chunk": "General OPD Consultation fee",
        }
    ]
    monkeypatch.setattr(eval_rag_baseline, "DEV_SET", single_item)
    monkeypatch.setattr(eval_rag_baseline, "HELD_OUT_SET", single_item)
    monkeypatch.setattr("kb.add_document", lambda agent_id, name, data: None)
    monkeypatch.setattr(
        rag,
        "search_kb_with_confidence",
        lambda agent_id, q: (
            [{"id": "c1", "text": "General OPD Consultation fee is 400 rupees."}],
            0.95,
        ),
    )

    orig_reply = brain.reply
    captured_reply_calls = []

    async def spy_reply(phone, message, customer=None, kb_context="", prompt="", tools_ctx=None, agent_id=None):
        captured_reply_calls.append(
            {
                "phone": phone,
                "message": message,
                "customer": customer,
                "kb_context": kb_context,
                "prompt": prompt,
                "tools_ctx": tools_ctx,
                "agent_id": agent_id,
            }
        )
        return await orig_reply(
            phone,
            message,
            customer=customer,
            kb_context=kb_context,
            prompt=prompt,
            tools_ctx=tools_ctx,
            agent_id=agent_id,
        )

    monkeypatch.setattr(brain, "reply", spy_reply)

    seen_urls = []
    seen_auths = []
    seen_models = []

    async def fake_async_post(self, url, headers=None, json=None, **kw):
        seen_urls.append(str(url))
        seen_auths.append((headers or {}).get("Authorization"))
        seen_models.append((json or {}).get("model"))
        if "groq.com" in str(url):
            pytest.fail(f"Only override provider may be contacted, got {url}")
        return httpx.Response(
            200,
            request=httpx.Request("POST", str(url)),
            json={"choices": [{"message": {"content": "General OPD Consultation fee is 400 rupees."}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_async_post)

    # Also verify nothing is sent to WhatsApp
    import whatsapp
    wa_calls = []
    monkeypatch.setattr(whatsapp, "send_text", lambda *a, **kw: wa_calls.append((a, kw)))

    run_rag_eval.run_full_eval("nvidia/nemotron-3.5-lightning-30b-a3b")

    dev_m = json.loads(db.get_setting("rag_eval_dev_metrics_nvidia/nemotron-3.5-lightning-30b-a3b"))
    held_m = json.loads(db.get_setting("rag_eval_held_out_metrics_nvidia/nemotron-3.5-lightning-30b-a3b"))
    assert dev_m["errors"] == 0
    assert dev_m["hit_rate"] == 100.0
    assert held_m["errors"] == 0
    assert held_m["hit_rate"] == 100.0
    assert dev_m["pipeline"] == "production_reply"
    assert held_m["pipeline"] == "production_reply"
    assert len(captured_reply_calls) == 2

    expected_prompt = brain.system_prompt(
        "Eval",
        run_rag_eval._build_eval_agent("English"),
        "answer the customer",
    )
    for call in captured_reply_calls:
        assert call["customer"] == "Eval"
        assert call["tools_ctx"] is None
        assert call["agent_id"] == run_rag_eval.EVAL_AGENT_ID
        assert "General OPD Consultation fee is 400 rupees." in call["kb_context"]
        assert call["prompt"] == expected_prompt
        assert "IDENTITY" in call["prompt"]
        assert "VoiceFlow Dental & Wellness Clinic" in call["prompt"]

    assert seen_urls == [
        "https://integrate.api.nvidia.com/v1/chat/completions",
        "https://integrate.api.nvidia.com/v1/chat/completions",
    ]
    assert seen_auths == ["Bearer nvapi-override-key", "Bearer nvapi-override-key"]
    assert seen_models == [
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
    ]
    assert wa_calls == []


def test_e1d_429_retry_sleeps_5_and_15_seconds(isolated_db, monkeypatch):
    import httpx

    monkeypatch.delenv("VF_OFFLINE", raising=False)
    monkeypatch.setattr(brain, "ALLOW_EXTERNAL_LLM", True)
    monkeypatch.setattr(brain, "RATE_LIMIT_TRIES", 1)
    monkeypatch.setattr(
        brain,
        "EVAL_PROVIDER_OVERRIDE",
        {
            "base": "https://integrate.api.nvidia.com/v1",
            "key": "nvapi-key",
            "model": "deepseek-ai/deepseek-v4.1-flash",
        },
    )
    monkeypatch.setattr(
        rag,
        "answer_query",
        lambda agent_id, q, channel="whatsapp", language="Hindi": {
            "tier": "T1_LOCAL_GROUNDED",
            "answer": "stub",
            "chunks": [{"id": "c1", "text": "General OPD Consultation fee is 400 rupees."}],
        },
    )

    sleep_calls = []

    async def fake_sleep(delay):
        sleep_calls.append(delay)

    monkeypatch.setattr(run_rag_eval.asyncio, "sleep", fake_sleep)

    item = [
        {
            "id": "retry_1",
            "type": "in_kb",
            "lang": "en",
            "q": "What is the general consultation fee?",
            "expected_chunk": "General OPD Consultation fee",
        }
    ]

    # Case 1: two 429 responses followed by 200 -> succeeds cleanly after [5.0, 15.0] sleeps
    attempt = 0

    async def post_recover_on_third(self, url, headers=None, json=None, **kw):
        nonlocal attempt
        attempt += 1
        if attempt <= 2:
            return httpx.Response(
                429,
                request=httpx.Request("POST", str(url)),
                json={"error": {"message": "rate limited"}},
            )
        return httpx.Response(
            200,
            request=httpx.Request("POST", str(url)),
            json={"choices": [{"message": {"content": "General OPD Consultation fee is 400 rupees."}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post_recover_on_third)
    orig_post = brain._post
    monkeypatch.setattr(brain, "_post", run_rag_eval._wrap_brain_post(orig_post))
    try:
        res_ok = run_rag_eval.evaluate_set(item, "DEV", run_rag_eval.EVAL_AGENT_ID, concurrency=1)
    finally:
        monkeypatch.setattr(brain, "_post", orig_post)

    assert attempt == 3
    assert sleep_calls == [5.0, 15.0]
    assert res_ok["errors"] == 0
    assert res_ok["in_kb_hits"] == 1

    # Case 2: persistent 429 exhausts both retries -> sleeps [5.0, 15.0] and records 1 error
    sleep_calls.clear()
    always_429_attempts = 0

    async def post_always_429(self, url, headers=None, json=None, **kw):
        nonlocal always_429_attempts
        always_429_attempts += 1
        return httpx.Response(
            429,
            request=httpx.Request("POST", str(url)),
            json={"error": {"message": "still rate limited"}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post_always_429)
    monkeypatch.setattr(brain, "_post", run_rag_eval._wrap_brain_post(orig_post))
    try:
        res_err = run_rag_eval.evaluate_set(item, "DEV", run_rag_eval.EVAL_AGENT_ID, concurrency=1)
    finally:
        monkeypatch.setattr(brain, "_post", orig_post)

    assert always_429_attempts == 3
    assert sleep_calls == [5.0, 15.0]
    assert res_err["errors"] == 1


def test_e1d_eval_sender_rows_deleted_on_exception(isolated_db, monkeypatch):
    monkeypatch.setattr(
        provider_registry,
        "lookup_key",
        lambda env_name: "nvapi-test" if env_name == "NVIDIA_KEY_LLM_1" else "",
    )
    monkeypatch.setattr("kb.add_document", lambda agent_id, name, data: None)
    monkeypatch.setattr(
        rag,
        "answer_query",
        lambda agent_id, q, channel="whatsapp", language="Hindi": {
            "tier": "T1_LOCAL_GROUNDED",
            "answer": "stub",
            "chunks": [{"id": "c1", "text": "General OPD Consultation fee is 400 rupees."}],
        },
    )

    seen_senders = []

    async def reply_that_logs_then_crashes(phone, msg, customer=None, kb_context="", prompt="", tools_ctx=None, agent_id=None):
        seen_senders.append(phone)
        db.add_message(phone, "them", "text", msg, name=customer)
        db.add_message(phone, "us", "text", "partial reply", name=customer)
        with db.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM conversations WHERE phone = ?", (phone,)).fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE c.phone = ?", (phone,)).fetchone()[0] >= 2
        raise RuntimeError("simulated eval crash after logging")

    monkeypatch.setattr(brain, "reply", reply_that_logs_then_crashes)

    with pytest.raises(RuntimeError, match="simulated eval crash"):
        run_rag_eval.run_full_eval("nvidia/nemotron-3.5-lightning-30b-a3b")

    assert seen_senders and len(set(seen_senders)) == 1
    eval_sender = seen_senders[0]
    with db.connect() as conn:
        conv_count = conn.execute(
            "SELECT COUNT(*) FROM conversations WHERE phone = ?", (eval_sender,)
        ).fetchone()[0]
        msg_count = conn.execute(
            "SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE c.phone = ?",
            (eval_sender,),
        ).fetchone()[0]
    assert conv_count == 0
    assert msg_count == 0
    assert rag._RAG_CACHE == {}


def test_e1d_gate_rejects_legacy_results_and_hub_flags_legacy(isolated_db, monkeypatch):
    model_id = "nvidia/nemotron-3.5-lightning-30b-a3b"
    monkeypatch.setenv("NVIDIA_ENABLED", "1")
    monkeypatch.setenv("NVIDIA_KEY_LLM_1", "nvapi-fake-key")
    monkeypatch.setattr(auth, "API_TOKEN", "hub-tok")
    req = Request({"type": "http", "method": "POST", "headers": [(b"authorization", b"Bearer hub-tok")]})

    # 1. Old E1/E1b/E1c results: 'passed' without pipeline == 'production_reply'
    db.set_setting(f"rag_eval_dev_{model_id}", "passed")
    db.set_setting(f"rag_eval_held_out_{model_id}", "passed")
    assert provider_registry.check_rag_eval_gate(model_id) is False

    hub = main.get_models_hub()
    card = next(c for c in hub["providers"]["llm"] if c["id"] == model_id)
    assert card["evalStatus"]["legacy"] is True
    assert card["evalStatus"]["pipeline"] is None

    db.set_setting("FEATURE_ALLOW_NVIDIA_LLM", "1")
    with pytest.raises(HTTPException) as exc:
        main.switch_model(req, {"type": "llm", "model_id": model_id})
    assert exc.value.status_code == 400
    assert "RAG evaluation gate" in exc.value.detail

    # 2. Legacy metrics JSON without pipeline field -> still rejected
    db.set_setting(f"rag_eval_dev_metrics_{model_id}", json.dumps({"hallucinations": 0}))
    db.set_setting(f"rag_eval_held_out_metrics_{model_id}", json.dumps({"hallucinations": 0}))
    assert provider_registry.check_rag_eval_gate(model_id) is False

    # 3. Only dev has pipeline='production_reply', held_out is legacy -> still rejected
    db.set_setting(
        f"rag_eval_dev_metrics_{model_id}",
        json.dumps({"pipeline": "production_reply"}),
    )
    assert provider_registry.check_rag_eval_gate(model_id) is False
    hub_half = main.get_models_hub()
    card_half = next(c for c in hub_half["providers"]["llm"] if c["id"] == model_id)
    assert card_half["evalStatus"]["legacy"] is True

    # 4. Both splits have pipeline='production_reply' -> gate passes & hub is not legacy
    db.set_setting(
        f"rag_eval_held_out_metrics_{model_id}",
        json.dumps({"pipeline": "production_reply"}),
    )
    assert provider_registry.check_rag_eval_gate(model_id) is True
    hub_ok = main.get_models_hub()
    card_ok = next(c for c in hub_ok["providers"]["llm"] if c["id"] == model_id)
    assert card_ok["evalStatus"]["legacy"] is False
    assert card_ok["evalStatus"]["pipeline"] == "production_reply"

    switched = main.switch_model(req, {"type": "llm", "model_id": model_id})
    assert switched["ok"] is True

    hub_jsx = (Path(__file__).resolve().parent.parent / "src" / "pages" / "ModelHub.jsx").read_text(
        encoding="utf-8"
    )
    assert "legacy eval, re-run needed" in hub_jsx


