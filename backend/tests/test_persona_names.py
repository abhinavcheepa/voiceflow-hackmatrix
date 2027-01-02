import pytest
from fastapi import HTTPException, Request

from app.security import auth
from app.ai import brain
from app.core import db
from app.ai import identity_guard
import main


def _req(token: str | None = None) -> Request:
    headers = []
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode("utf-8")))
    return Request({"type": "http", "method": "POST", "headers": headers})


@pytest.fixture
def auth_headers(monkeypatch):
    token = "test_token_persona_123"
    monkeypatch.setattr(auth, "API_TOKEN", token)
    return {"Authorization": f"Bearer {token}"}


def test_case_1_business_name_is_set():
    """Case 1: business_name is set (e.g. 'Apex Dental Clinic')."""
    agent = {"name": "Front desk", "business_name": "Apex Dental Clinic", "prompt": "Polite booking assistant."}
    prompt = brain.system_prompt(customer="Rohan", agent=agent)

    # Must contain real business name
    assert "Apex Dental Clinic" in prompt
    assert "Apex Dental Clinic की फ्रंट डेस्क असिस्टेंट" in prompt
    assert "Front desk ka front desk" not in prompt

    id_block = identity_guard.build_identity_block(
        agent_name="Front desk",
        business_name="Apex Dental Clinic",
        owner_name="Dr. Sharma",
        owner_name_hindi="डॉ. शर्मा",
    )
    assert "front desk assistant for Apex Dental Clinic" in id_block

    # Final reply text checks
    reply_hi = identity_guard.check_identity_preroute(
        "तुम कौन हो", business_name="Apex Dental Clinic", agent_name="Front desk"
    )
    assert reply_hi == "मैं Apex Dental Clinic की फ्रंट डेस्क असिस्टेंट हूँ और VoiceGuru AI के साथ चलती हूँ। टेक्नोलॉजी के डिटेल्स मेरे पास शेयर करने के लिए नहीं हैं।"

    reply_hing = identity_guard.check_identity_preroute(
        "tum kaun ho", business_name="Apex Dental Clinic", agent_name="Front desk"
    )
    assert reply_hing == "Main Apex Dental Clinic ki front desk assistant hoon aur VoiceGuru AI ke saath chalti hoon. Technology ke details mere paas share karne ke liye nahi hain."

    reply_en = identity_guard.check_identity_preroute(
        "who made you", business_name="Apex Dental Clinic", agent_name="Front desk"
    )
    assert reply_en == "I am the front desk assistant for Apex Dental Clinic, powered by VoiceGuru AI. Technology implementation details are not available to share."


def test_case_2_business_and_owner_name_unset(monkeypatch):
    """Case 2: business_name and owner_name are unset. Prompt must NOT invent one."""
    monkeypatch.delenv("OWNER_NAME", raising=False)
    monkeypatch.delenv("BUSINESS_NAME", raising=False)
    db.set_setting("owner_name", "")
    db.set_setting("business_name", "")

    agent = {"name": "Front desk", "business_name": "", "prompt": "Polite booking assistant."}
    prompt = brain.system_prompt(customer="Rohan", agent=agent)

    # Must NOT invent 'our business', 'Abhinav', or 'Front desk' as business/owner
    assert "runs Front desk" not in prompt
    assert "who runs our business" not in prompt
    assert "Abhinav" not in prompt
    assert "एबनवी" not in prompt
    assert "Abnavi" not in prompt

    id_block = identity_guard.build_identity_block(
        agent_name="Front desk", business_name="", owner_name=""
    )
    assert "front desk assistant for this business" in id_block
    assert "Abhinav" not in id_block

    # Final reply text checks for unset names
    reply_hi = identity_guard.check_identity_preroute(
        "तुम कौन हो", business_name="", owner_name=""
    )
    assert reply_hi == "मैं इस बिज़नेस की फ्रंट डेस्क असिस्टेंट हूँ और VoiceGuru AI के साथ चलती हूँ। टेक्नोलॉजी के डिटेल्स मेरे पास शेयर करने के लिए नहीं हैं।"

    reply_hing = identity_guard.check_identity_preroute(
        "tum kaun ho", business_name="", owner_name=""
    )
    assert reply_hing == "Main is business ki front desk assistant hoon aur VoiceGuru AI ke saath chalti hoon. Technology ke details mere paas share karne ke liye nahi hain."

    reply_en = identity_guard.check_identity_preroute(
        "who are you", business_name="", owner_name=""
    )
    assert reply_en == "I am the front desk assistant for this business, powered by VoiceGuru AI. Technology implementation details are not available to share."


def test_case_3_business_name_equals_agent_name_disambiguation_and_validation(auth_headers):
    """Case 3: business_name is identical to agent_name ('Front desk').

    Must disambiguate (prevent 'Front desk ka front desk assistant') and
    dashboard validation must reject saving 'Front desk' as a business name.
    """
    agent = {"name": "Front desk", "business_name": "Front desk", "prompt": "Polite booking assistant."}
    prompt = brain.system_prompt(customer="Rohan", agent=agent)

    # Disambiguation: must not say "Front desk ka front desk" or "runs Front desk"
    assert "runs Front desk" not in prompt
    assert "Front desk ka front desk" not in prompt

    # With owner name provided: falls back to owner name cleanly
    reply_owner = identity_guard.check_identity_preroute(
        "tum kaun ho",
        business_name="Front desk",
        agent_name="Front desk",
        owner_name="Dr. Verma",
        owner_name_hindi="डॉ. वर्मा",
    )
    assert reply_owner == "Main Dr. Verma ji ki front desk assistant hoon aur VoiceGuru AI ke saath chalti hoon. Technology ke details mere paas share karne ke liye nahi hain."

    # With owner name unset: falls back to generic business without duplication
    reply_generic = identity_guard.check_identity_preroute(
        "tum kaun ho",
        business_name="Front desk",
        agent_name="Front desk",
        owner_name="",
    )
    assert reply_generic == "Main is business ki front desk assistant hoon aur VoiceGuru AI ke saath chalti hoon. Technology ke details mere paas share karne ke liye nahi hain."
    assert "Front desk ki front desk" not in reply_generic

    # Validation test: attempting to save "Front desk" as business name must be rejected with 400
    req = _req(token=auth_headers["Authorization"].split()[-1])
    with pytest.raises(HTTPException) as exc_info:
        main.update_business_profile(req, payload={"business_name": "Front desk"})

    assert exc_info.value.status_code == 400
    assert "cannot be the same as agent" in exc_info.value.detail


def test_dashboard_profile_asks_for_unset_names(monkeypatch, auth_headers):
    """Dashboard profile must flag needs_business_name and needs_owner_name when unset."""
    monkeypatch.delenv("OWNER_NAME", raising=False)
    monkeypatch.delenv("BUSINESS_NAME", raising=False)
    req = _req(token=auth_headers["Authorization"].split()[-1])
    db.set_setting("business_name", "")
    db.set_setting("owner_name", "")

    profile = main.get_business_profile(req)
    assert profile["needs_business_name"] is True
    assert profile["needs_owner_name"] is True
    assert profile["business_name"] == ""
    assert profile["owner_name"] == ""

    # Set business and owner name
    main.update_business_profile(
        req,
        payload={
            "business_name": "Sunrise Bakery",
            "owner_name": "Anil",
            "owner_name_hindi": "अनिल",
        },
    )

    profile_updated = main.get_business_profile(req)
    assert profile_updated["needs_business_name"] is False
    assert profile_updated["needs_owner_name"] is False
    assert profile_updated["business_name"] == "Sunrise Bakery"
    assert profile_updated["owner_name"] == "Anil"
    assert profile_updated["owner_name_hindi"] == "अनिल"


def test_structured_pronunciation_lexicon():
    """Pronunciation comes from structured field or lexicon, never hardcoded misspelling."""
    # 1. Custom field
    _, _, o_name, o_hi, _, _ = identity_guard.resolve_persona_names(
        owner_name="Vikram", owner_name_hindi="विक्रम"
    )
    assert o_name == "Vikram"
    assert o_hi == "विक्रम"

    # 2. Built-in lexicon lookup for Abhinav
    _, _, o_name2, o_hi2, _, _ = identity_guard.resolve_persona_names(
        owner_name="Abhinav"
    )
    assert o_name2 == "Abhinav"
    assert o_hi2 == "अभिनव"

    # 3. Ensure no hardcoded misspelling in identity block
    block = identity_guard.build_identity_block(owner_name="Abhinav")
    assert "Abnavi" not in block
    assert "एबनवी" not in block


def test_sincere_ai_honesty_questions():
    """Identity rule: never deny being an AI; answer honestly in customer's language."""
    # Hindi sincere question
    res_hi = identity_guard.check_identity_preroute(
        "क्या तुम एआई हो", business_name="Sunrise Bakery"
    )
    assert res_hi == "हाँ, मैं Sunrise Bakery के लिए एक AI असिस्टेंट हूँ। मैं आपकी क्या मदद कर सकती हूँ?"

    # Hinglish sincere question
    res_hing = identity_guard.check_identity_preroute(
        "kya tum ek AI ho", business_name="Sunrise Bakery"
    )
    assert res_hing == "Haan, main Sunrise Bakery ke liye ek AI assistant hoon. Main aapki kya madad kar sakti hoon?"

    # English sincere question
    res_en = identity_guard.check_identity_preroute(
        "are you an AI or human", business_name="Sunrise Bakery"
    )
    assert res_en == "Yes, I am an AI assistant for Sunrise Bakery. How can I assist you today?"


def test_identity_lines_gender_agreement():
    """Canned identity lines must adapt to the selected voice's gender (male vs female)."""
    # 1. Female voice (default): feminine verb forms
    res_fem_hi = identity_guard.check_identity_preroute("तुम कौन हो", business_name="Sunrise Bakery", gender="female")
    assert "चलती हूँ" in res_fem_hi
    assert "चलता हूँ" not in res_fem_hi

    res_fem_hing = identity_guard.check_identity_preroute("tum kaun ho", business_name="Sunrise Bakery", gender="female")
    assert "chalti hoon" in res_fem_hing
    assert "chalta hoon" not in res_fem_hing

    ai_fem_hi = identity_guard.check_identity_preroute("क्या तुम एआई हो", business_name="Sunrise Bakery", gender="female")
    assert "कर सकती हूँ" in ai_fem_hi

    ai_fem_hing = identity_guard.check_identity_preroute("kya tum AI ho", business_name="Sunrise Bakery", gender="female")
    assert "kar sakti hoon" in ai_fem_hing

    # 2. Male voice: masculine verb forms
    res_male_hi = identity_guard.check_identity_preroute("तुम कौन हो", business_name="Sunrise Bakery", gender="male")
    assert "चलता हूँ" in res_male_hi
    assert "चलती हूँ" not in res_male_hi

    res_male_hing = identity_guard.check_identity_preroute("tum kaun ho", business_name="Sunrise Bakery", gender="male")
    assert "chalta hoon" in res_male_hing
    assert "chalti hoon" not in res_male_hing

    ai_male_hi = identity_guard.check_identity_preroute("क्या तुम एआई हो", business_name="Sunrise Bakery", gender="male")
    assert "कर सकता हूँ" in ai_male_hi
    assert "कर सकती हूँ" not in ai_male_hi

    ai_male_hing = identity_guard.check_identity_preroute("kya tum AI ho", business_name="Sunrise Bakery", gender="male")
    assert "kar sakta hoon" in ai_male_hing
    assert "kar sakti hoon" not in ai_male_hing

    # 3. System prompt identity block agreement
    block_male = identity_guard.build_identity_block(business_name="Sunrise Bakery", gender="male")
    assert "chalta hoon" in block_male
    assert "चलता हूँ" in block_male

    block_fem = identity_guard.build_identity_block(business_name="Sunrise Bakery", gender="female")
    assert "chalti hoon" in block_fem
    assert "चलती हूँ" in block_fem


def test_old_product_name_is_still_treated_as_no_business_name():
    """Workspaces set up before the rename may have the old placeholder saved."""
    for name in ("VoiceFlow Demo", "VoiceGuru Demo"):
        reply = identity_guard.check_identity_preroute("who are you", business_name=name, owner_name="")
        assert reply.startswith("I am the front desk assistant for this business, powered by VoiceGuru AI.")
