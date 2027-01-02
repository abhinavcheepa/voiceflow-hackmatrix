"""Explicit Provider & Model Registry for VoiceGuru AI.

Eliminates substring-based routing and guarantees strict configuration,
failover chaining, and security checks before model activation.
"""
import os
from typing import Any, Dict


PROVIDER_REGISTRY: Dict[str, Dict[str, Any]] = {
    # -------------------------------------------------------------------------
    # Large Language Models (LLM)
    # -------------------------------------------------------------------------
    "openai/gpt-oss-20b": {
        "id": "openai/gpt-oss-20b",
        "type": "llm",
        "provider": "groq",
        "name": "Groq Llama 3.3 / GPT-OSS 20B",
        "provider_display": "Groq Cloud",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "requires_nvidia": False,
        "badge": "Measured p50: 422.5ms",
        "latency": "indicative: p50: 422.5ms | p95: 548.8ms TTFT (N=32 live turns, 2026-11-06)",
        "indicative": True,
        "cost": "Groq developer tier (see console.groq.com)",
        "description": "Low-latency conversational model for phone and web calls.",
        "eval_gate_required": False,
    },
    "sarvam-105b-conversations": {
        "id": "sarvam-105b-conversations",
        "type": "llm",
        "provider": "sarvam",
        "name": "Sarvam 105B Conversations",
        "provider_display": "Sarvam AI",
        "base_url": "https://api.sarvam.ai/v1",
        "key_env": "SARVAM_API_KEY",
        "requires_nvidia": False,
        "badge": "Fastest on calls",
        "latency": "indicative: first words in 0.2-0.4 s (web calls, 2026-12-28)",
        "indicative": True,
        "cost": "Pay-as-you-go, about Rs 0.02 an answer (see sarvam.ai/api-pricing)",
        "description": "Indian-language chat model. Web calls use it by default.",
        "eval_gate_required": False,
    },
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {
        "id": "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "type": "llm",
        "provider": "nvidia",
        "name": "NVIDIA Nemotron Super 120B",
        "provider_display": "NVIDIA NIM",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "key_env": "NVIDIA_KEY_LLM_1",
        "requires_nvidia": True,
        "badge": "Backup model",
        "latency": "indicative: 1-5 s an answer (2026-12-25)",
        "indicative": True,
        "cost": "NVIDIA Build tier (see build.nvidia.com)",
        "description": "Slower, but answers when Groq's free limit is used up. Also reads WhatsApp photos.",
        "eval_gate_required": False,
    },
    "nvidia/nemotron-3.5-lightning-30b-a3b": {
        "id": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "type": "llm",
        "provider": "nvidia",
        "name": "NVIDIA Nemotron 30B Lightning",
        "provider_display": "NVIDIA NIM",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "key_env": "NVIDIA_KEY_LLM_1",
        "requires_nvidia": True,
        "badge": "Measured p50: 1012.4ms",
        "latency": "indicative: p50: 1012.4ms | p95: 1184.2ms TTFT (indicative, N=5 turns, 2026-11-06)",
        "indicative": True,
        "cost": "NVIDIA Build tier (see build.nvidia.com)",
        "description": "30B parameter model with thinking suppression for voice and strict refusal obedience.",
        "eval_gate_required": True,
    },
    "deepseek-ai/deepseek-v4.1-flash": {
        "id": "deepseek-ai/deepseek-v4.1-flash",
        "type": "llm",
        "provider": "nvidia",
        "name": "DeepSeek V4.1 Flash (Multimodal)",
        "provider_display": "NVIDIA NIM",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "key_env": "NVIDIA_KEY_LLM_1",
        "requires_nvidia": True,
        "retired": "NVIDIA ne ye model 16 November 2026 ko band kar diya. Nemotron Super 120B chunein.",
        "badge": "Closed by NVIDIA",
        "latency": "indicative: not measured (voice disabled, multimodal WhatsApp vision only)",
        "indicative": True,
        "cost": "NVIDIA Build tier (see build.nvidia.com)",
        "description": "NVIDIA closed this model on 16 November 2026. Nemotron Super 120B reads WhatsApp photos now.",
        "eval_gate_required": False,
    },

    # -------------------------------------------------------------------------
    # Text-to-Speech (TTS)
    # -------------------------------------------------------------------------
    "voicestudio": {
        "id": "voicestudio", "type": "tts", "provider": "voicestudio",
        "name": "VoiceStudio speech", "provider_display": "VoiceStudio",
        "badge": "Local studio", "latency": "indicative: Depends on the selected engine and device",
        "indicative": True,
        "cost": "Local compute", "description": "Use the active studio engine and a saved voice profile for agent speech.",
    },
    "voicestudio-asr": {
        "id": "voicestudio-asr", "type": "stt", "provider": "voicestudio",
        "name": "VoiceStudio transcription", "provider_display": "VoiceStudio",
        "model_name": "Active studio ASR engine", "badge": "Local studio",
        "latency": "indicative: Depends on the selected engine and device",
        "indicative": True,
        "cost": "Local compute",
        "description": "Transcribe web calls and WhatsApp voice notes with the studio's selected speech recognizer.",
    },
    "sarvam": {
        "id": "sarvam",
        "type": "tts",
        "provider": "sarvam",
        "name": "Sarvam AI Bulbul v3",
        "provider_display": "Sarvam AI",
        "base_url": "https://api.sarvam.ai",
        "key_env": "SARVAM_API_KEY",
        "requires_nvidia": False,
        "languages": ["hi", "en", "mr", "ta", "te"],
        "badge": "Fluent Hindi & Indic",
        "latency": "indicative: measured per call",
        "indicative": True,
        "cost": "Pay-as-you-go (see sarvam.ai/api-pricing)",
        "description": "Natural Indian voices (Ritu, Priya, Shubh, etc.) across Hindi, Hinglish, Marathi, Tamil & Telugu.",
        "eval_gate_required": False,
    },
    "edge": {
        "id": "edge",
        "type": "tts",
        "provider": "microsoft",
        "name": "Microsoft Edge Neural TTS",
        "provider_display": "Microsoft Azure",
        "base_url": "https://speech.platform.bing.com",
        "key_env": None,
        "requires_nvidia": False,
        "languages": ["hi", "en", "mr", "ta", "te", "bn", "gu", "kn", "ml"],
        "badge": "Zero Setup Required",
        "latency": "indicative: p50: 1948.2ms | p95: 4972.1ms (indicative, N=10 phrases, 2026-11-06) | Failures: 2/10 (20%)",
        "indicative": True,
        "cost": "Unofficial free endpoint (no commercial licence guarantee)",
        "description": "Natural sounding multilingual voices with zero API key requirement.",
        "eval_gate_required": False,
    },
    "magpie": {
        "id": "magpie",
        "type": "tts",
        "provider": "nvidia",
        "name": "NVIDIA Magpie Multilingual TTS",
        "provider_display": "NVIDIA NVCF",
        "base_url": "https://877104f7-e885-42b9-8de8-f6e4c6303969.invocation.api.nvcf.nvidia.com/v1/audio/synthesize",
        "key_env": "NVIDIA_KEY_TTS",
        "requires_nvidia": True,
        "languages": ["hi", "en"],
        "badge": "Not answering (30 Dec 2026)",
        "latency": "indicative: p50: 2108.5ms | p95: 2696.3ms (indicative, N=10 phrases, 2026-11-06) | Failures: 0/10 (0%)",
        "indicative": True,
        "cost": "NVIDIA NVCF tier (see build.nvidia.com)",
        "description": "Cloud NVCF multilingual speech synthesis. NVIDIA's server took the key but sent no speech on 28 and 30 December 2026.",
        "eval_gate_required": False,
    },
    "cartesia": {
        "id": "cartesia",
        "type": "tts",
        "provider": "cartesia",
        "name": "Cartesia Sonic Ultra-Fast",
        "provider_display": "Cartesia AI",
        "base_url": "https://api.cartesia.ai",
        "key_env": "CARTESIA_API_KEY",
        "requires_nvidia": False,
        "languages": ["hi", "en", "ta", "te"],
        "badge": "Voice streaming API",
        "latency": "indicative: not measured (API key unconfigured)",
        "indicative": True,
        "cost": "Paid (see cartesia.ai/pricing)",
        "description": "Streaming multilingual speech synthesis via Cartesia API.",
        "eval_gate_required": False,
    },
    "indicvoice": {
        "id": "indicvoice",
        "type": "tts",
        "provider": "indicvoice",
        "name": "IndicVoice Multilingual Clone",
        "provider_display": "VoiceGuru IndicVoice",
        "base_url": os.getenv("INDIC_TTS_URL", "").strip() or "http://indic-tts:8300",
        "key_env": "INDIC_TTS_TOKEN",
        "requires_nvidia": False,
        "languages": ["hi", "mr", "ta", "te"],
        "badge": "Consent-verified zero-shot",
        "latency": "indicative: GPU <= 3000ms target (unavailable without checkpoint)",
        "indicative": True,
        "cost": "Self-hosted GPU compute",
        "description": "Multilingual Indian zero-shot voice cloning trained from scratch, gated by voice-core consent.",
        "eval_gate_required": False,
    },

    # -------------------------------------------------------------------------
    # Speech-to-Text (STT)
    # -------------------------------------------------------------------------
    "groq": {
        "id": "groq",
        "type": "stt",
        "provider": "groq",
        "name": "Groq Whisper Large V3 Turbo",
        "provider_display": "Groq Cloud",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "model_name": "whisper-large-v3-turbo",
        "requires_nvidia": False,
        "languages": ["hi", "en", "ur", "mr", "ta", "te", "bn", "gu", "kn", "ml"],
        "badge": "Cloud Turbo STT",
        "latency": "indicative: p50: ~320ms (N=32 live turns, 2026-11-06)",
        "indicative": True,
        "cost": "Groq developer tier (see console.groq.com)",
        "description": "Hosted Hindi/English/Hinglish Whisper speech-to-text recognition with punctuation.",
        "eval_gate_required": False,
    },
    "local": {
        "id": "local",
        "type": "stt",
        "provider": "local",
        "name": "Faster-Whisper CPU",
        "provider_display": "Local Device",
        "base_url": "local://faster-whisper",
        "key_env": None,
        "model_name": "faster-whisper-base-int8",
        "requires_nvidia": False,
        "languages": ["hi", "en", "ur", "mr", "ta", "te", "bn", "gu", "kn", "ml"],
        "badge": "100% Offline",
        "latency": "indicative: p50: ~3.5s (measured on local CPU, 2026-11-06)",
        "indicative": True,
        "cost": "Local compute",
        "description": "On-device CPU inference without sending audio outside your server.",
        "eval_gate_required": False,
    },
    "sarvam-stt": {
        "id": "sarvam-stt",
        "type": "stt",
        "provider": "sarvam",
        "name": "Sarvam AI Saaras STT",
        "provider_display": "Sarvam AI",
        "base_url": "https://api.sarvam.ai",
        "key_env": "SARVAM_API_KEY",
        "model_name": "saaras:v4",
        "requires_nvidia": False,
        "languages": [
            "hi", "en", "bn", "ta", "te", "gu", "kn", "ml", "mr", "pa", "or",
            "as", "ur", "ne", "kok", "ks", "sd", "sa", "sat", "mni", "brx", "mai", "doi",
        ],
        "badge": "Indic + English STT",
        "latency": "indicative: not measured",
        "indicative": True,
        "cost": "Pay-as-you-go (see sarvam.ai/api-pricing)",
        "description": "Speech-to-text transcription for 22 Indian languages and English via Sarvam AI.",
        "eval_gate_required": False,
    },
}


def is_nvidia_enabled() -> bool:
    """Check if NVIDIA-hosted endpoints are explicitly enabled via NVIDIA_ENABLED=1 (read-only, no env mutation)."""
    return os.getenv("NVIDIA_ENABLED", "0").strip().lower() in ("1", "true", "yes")


def lookup_key(env_name: str) -> str:
    try:
        from app.security import secrets_store
        val = secrets_store.get(env_name)
        if val:
            return val
    except Exception:
        pass
    return os.getenv(env_name, "").strip()


_lookup_key = lookup_key


def is_provider_configured(entry: Dict[str, Any]) -> bool:
    """Check if the provider entry has all mandatory credentials and feature flags."""
    if entry.get("id") == "indicvoice":
        if not os.getenv("INDIC_TTS_URL", "").strip():
            return False
    if entry.get("requires_nvidia") and not is_nvidia_enabled():
        return False
    key_env = entry.get("key_env")
    if key_env:
        val = lookup_key(key_env)
        if not val:
            # Fallback check for CHAT_API_KEY when key_env is GROQ_API_KEY / NVIDIA_KEY
            if key_env in ("GROQ_API_KEY", "NVIDIA_KEY_LLM_1") and lookup_key("CHAT_API_KEY"):
                return True
            if entry.get("requires_nvidia"):
                for alt in ("NVIDIA_KEY_LLM_1", "NVIDIA_KEY_TTS", "NVIDIA_KEY_VISION", "NVIDIA_API_KEY", "NVIDIA_KEY_SPARE_1"):
                    if lookup_key(alt):
                        return True
            return False
    return True


def check_rag_eval_gate(model_id: str) -> bool:
    """Check if the model has passed RAG evaluation (dev eval + held-out run in DB)."""
    try:
        from app.core import db
        dev_res = db.get_setting(f"rag_eval_dev_{model_id}")
        held_res = db.get_setting(f"rag_eval_held_out_{model_id}")
        return dev_res == "passed" and held_res == "passed"
    except Exception:
        return False

