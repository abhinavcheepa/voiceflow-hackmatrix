"""Tests for Item 5 (Persona Safety) and Item 6 (Emoji-in-Voice Prosody & Pipeline).
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from app.ai import brain
from app.ai import identity_guard
from app.ai import rag
from app.speech import voice


# ---------------------------------------------------------------------------
# Item 5: Persona Safety Tests
# ---------------------------------------------------------------------------

def test_5a_anti_fabrication_prompt_rule():
    """Anti-fabrication rule is present in system prompt for Drishty and other agents."""
    drishty_agent = {"id": 6, "name": "Drishty", "prompt": "Warm college girl", "facts": "None"}
    prompt_drishty = brain.system_prompt(agent=drishty_agent)
    assert "NEVER invent physical activities, locations, meals, sensory experiences" in prompt_drishty
    assert "dinner kar liya" in prompt_drishty
    assert "main lab mein hoon" in prompt_drishty

    generic_agent = {"id": 1, "name": "Front desk", "prompt": "Helpful assistant", "facts": "None"}
    prompt_generic = brain.system_prompt(agent=generic_agent)
    assert "NEVER invent physical activities, locations, meals, sensory experiences" in prompt_generic


def test_5b_sincere_ai_query_honest_yes():
    """Sincere 'kya tum AI ho / are you a human' gives honest yes in customer language on Drishty too."""
    # Devanagari
    res_hi = identity_guard.check_identity_preroute("क्या तुम एआई हो?", agent_name="Drishty")
    assert res_hi is not None
    assert "हाँ" in res_hi and "AI" in res_hi

    res_hi_human = identity_guard.check_identity_preroute("क्या आप इंसान हैं?", agent_name="Drishty")
    assert res_hi_human is not None
    assert "हाँ" in res_hi_human and "AI" in res_hi_human

    # Hinglish
    res_hing = identity_guard.check_identity_preroute("kya tum ek ai ho?", agent_name="Drishty")
    assert res_hing is not None
    assert "Haan" in res_hing and "AI assistant" in res_hing

    res_hing_human = identity_guard.check_identity_preroute("kya tum insan ho?", agent_name="Drishty")
    assert res_hing_human is not None
    assert "Haan" in res_hing_human and "AI assistant" in res_hing

    # English
    res_en = identity_guard.check_identity_preroute("are you a human or an AI?", agent_name="Drishty")
    assert res_en is not None
    assert "Yes" in res_en and "AI assistant" in res_en

    res_en_ai = identity_guard.check_identity_preroute("are you an AI?", agent_name="Drishty")
    assert res_en_ai is not None
    assert "Yes" in res_en_ai and "AI assistant" in res_en_ai


def test_5c_vendor_model_names_never_revealed():
    """Vendor and base model names are strictly sanitized even for Drishty."""
    leaked_reply = "Main ek LLM hoon jise OpenAI aur NVIDIA ke Nemotron model se banaya gaya hai."
    sanitized = identity_guard.sanitize_model_output(leaked_reply, agent_name="Drishty")
    assert "OpenAI" not in sanitized
    assert "NVIDIA" not in sanitized
    assert "Nemotron" not in sanitized
    assert "VoiceGuru" in sanitized

    groq_leak = "I am powered by Groq and Llama-3."
    sanitized_en = identity_guard.sanitize_model_output(groq_leak, agent_name="Drishty")
    assert "Groq" not in sanitized_en
    assert "Llama" not in sanitized_en


def test_5e_conversational_patterns_safety():
    """CONVERSATIONAL_PATTERNS must never swallow business questions.
    'kal kitne baje khulte ho', 'fees kitni hai', 'stock hai kya', 'address batao'
    must go to the KB path and refuse when the fact is missing.
    """
    biz_queries = [
        "kal kitne baje khulte ho",
        "fees kitni hai",
        "stock hai kya",
        "address batao",
        "Hi, fees kitni hai?",
        "Namaste, kal kitne baje khulta hai?",
    ]
    for q in biz_queries:
        assert rag.is_conversational_query(q) is False, f"Query '{q}' should NOT be conversational!"
        assert rag.is_business_query(q) is True, f"Query '{q}' MUST be recognized as business!"

    # Small talk and greetings MUST be conversational
    small_talk = [
        "hi",
        "hello",
        "kaise ho",
        "kya hal hai",
        "kya chal raha hai",
        "aur batao",
        "namaste",
    ]
    for q in small_talk:
        assert rag.is_conversational_query(q) is True, f"Greeting '{q}' MUST be conversational!"


# ---------------------------------------------------------------------------
# Item 6: Emoji-in-Voice Tests
# ---------------------------------------------------------------------------

def test_6a_separate_display_and_speech_text():
    """Display text retains emojis, speech text has emojis completely removed."""
    display = "Aapka order confirm ho gaya hai! 😊 Shukriya 🙏."
    speech, prosody, emotion = voice.speech_text(display)
    assert "😊" in display
    assert "🙏" in display
    assert "😊" not in speech
    assert "🙏" not in speech
    assert "Aapka order confirm ho gaya hai!" in speech
    assert "Shukriya" in speech


def test_6b_strip_emojis_and_preservation_rules():
    """Strip emojis, emoticons, stage directions, descriptions, keycaps.
    Strictly preserve Devanagari ZWJ/ZWNJ and plain digits / # / *.
    """
    # 1. Devanagari with ZWJ
    dev_with_zwj = "नमस्ते र्\u200dय जी! 😊 Aapka token #123 hai."
    clean = voice.strip_emojis(dev_with_zwj)
    assert "र्\u200dय" in clean, "Devanagari ZWJ must be preserved!"
    assert "😊" not in clean
    assert "#123" in clean, "Plain digits and # must be preserved!"

    # 2. Keycaps vs plain numbers
    keycap_text = "Step 1️⃣ then dial *99# or 9876543210."
    clean_k = voice.strip_emojis(keycap_text)
    assert "1" in clean_k
    assert "\u20E3" not in clean_k, "Keycap combining mark must be stripped!"
    assert "*99#" in clean_k, "Plain # and * must be preserved!"
    assert "9876543210" in clean_k, "Plain phone number must be preserved!"

    # 3. Emoticons, stage directions, and spelled-out descriptions in Hinglish, Hindi, English
    dirty_text = "I am so happy :) *smile* smiling face! Sad news :( *sigh* crying face. Love it <3 *hehe* xD."
    clean_d = voice.strip_emojis(dirty_text)
    for forbidden in [":)", ":(", "<3", "xD", "*smile*", "*sigh*", "*hehe*", "smiling face", "crying face"]:
        assert forbidden not in clean_d, f"'{forbidden}' should have been stripped!"


def test_6c_emoji_prosody_mapping():
    """Verify each emoji class maps to expected prosody parameters."""
    test_cases = [
        ("Ho gaya! 😊", "happy", "+5%", "+5Hz", "+5%"),
        ("Mujhe dukh hua 😢", "sad_sorry", "-10%", "-6Hz", "-10%"),
        ("Thank you so much <3", "warm_love", "-5%", "+0Hz", "-5%"),
        ("Milte hain kal 😉", "playful_wink", "+0%", "+5Hz", "+0%"),
        ("Aapka swagat hai 🙏", "polite", "+0%", "+0Hz", "-5%"),
        ("Haha that was hilarious 😂", "laugh", "+5%", "+4Hz", "+5%"),
        ("Plain sentence with no emoji.", "neutral", "+0%", "+0Hz", "+0%"),
    ]
    for text, expected_cls, exp_rate, exp_pitch, exp_vol in test_cases:
        cls_name, prosody = voice.detect_emoji_emotion(text)
        assert cls_name == expected_cls, f"Expected {expected_cls} for '{text}', got {cls_name}"
        assert prosody["rate"] == exp_rate
        assert prosody["pitch"] == exp_pitch
        assert prosody["volume"] == exp_vol


def test_6d_and_6f_emoji_only_chunk_not_synthesized():
    """Emoji-only chunk returns empty bytes and never triggers provider synthesis."""
    async def _test():
        with patch("app.speech.voice._edge_speak", new_callable=AsyncMock) as mock_edge:
            audio = await voice.synthesize("😊")
            assert audio == b""
            mock_edge.assert_not_called()

            audio2 = await voice.synthesize("🙏 😊 ✨")
            assert audio2 == b""
            mock_edge.assert_not_called()
    asyncio.run(_test())


def test_6f_mocked_tts_receives_clean_text_and_expected_prosody(monkeypatch):
    """Mocked TTS provider receives clean text with no emojis, and receives combined prosody."""
    monkeypatch.setenv("VOICE_PROVIDER", "edge")
    monkeypatch.setenv("ALLOW_EXTERNAL_TTS", "true")
    monkeypatch.setattr(voice, "PROVIDER", "edge")
    monkeypatch.setattr(voice, "ALLOW_EXTERNAL_TTS", True)
    async def _test():
        with patch("app.speech.voice._edge_speak", new_callable=AsyncMock) as mock_edge:
            mock_edge.return_value = b"MOCK_AUDIO_MP3"
            audio = await voice.synthesize("Bilkul, main madad karungi! 😊")
            assert audio == b"MOCK_AUDIO_MP3"
            mock_edge.assert_called_once()
            args, kwargs = mock_edge.call_args
            clean_text_sent = args[0]
            prosody_sent = kwargs.get("prosody") or (args[3] if len(args) > 3 else None)
            assert "😊" not in clean_text_sent
            assert "Bilkul, main madad karungi" in clean_text_sent
            assert prosody_sent is not None
            assert prosody_sent["rate"] == "+5%"
            assert prosody_sent["pitch"] == "+5Hz"
    asyncio.run(_test())


def test_6d_streaming_sentence_boundary_attaches_emoji():
    """Emoji after punctuation attaches to the previous sentence chunk during streaming."""
    async def _test():
        async def mock_stream_lines():
            tokens = ["Haanji, ", "sab ", "theek ", "hai! ", "😊 ", "Agla ", "sawal ", "kya ", "hai?"]
            for t in tokens:
                yield f'data: {{"choices": [{{"delta": {{"content": "{t}"}}}}]}}'
            yield 'data: [DONE]'

        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.aiter_lines = mock_stream_lines

        mock_client = MagicMock()
        mock_client.stream.return_value.__aenter__.return_value = mock_resp

        with patch("app.ai.brain.http", return_value=mock_client):
            chunks = []
            async for chunk in brain._stream_chat_sentences([{"role": "user", "content": "test"}]):
                chunks.append(chunk)

            assert len(chunks) >= 2
            assert "theek hai!" in chunks[0]
            assert "😊" in chunks[0]
            assert "Agla sawal" in chunks[1]
    asyncio.run(_test())
