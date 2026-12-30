"""Part N0: NVIDIA Key and Endpoint Preflight Check (Read-Only).
Tests configured NVIDIA API key slots against https://integrate.api.nvidia.com/v1.
Prints ONLY: slot name, masked key (first 6 chars + ****), HTTP status, latency, model access, rate limit notes.
NEVER prints raw secrets or response payloads.
"""
import os
import sys
import time
import re
import httpx
import dotenv

# Load environment from backend/.env first, then root .env
dotenv.load_dotenv("backend/.env")
dotenv.load_dotenv(".env")

BASE_URL = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/")

SLOTS = [
    ("NVIDIA_KEY_LLM_1", "Primary LLM Slot"),
    ("NVIDIA_KEY_LLM_2", "Failover LLM Slot"),
    ("NVIDIA_KEY_VISION", "Vision Multimodal Slot"),
    ("NVIDIA_KEY_STT", "Whisper STT Slot"),
    ("NVIDIA_KEY_TTS", "Magpie TTS Slot"),
    ("NVIDIA_KEY_SPARE_1", "Spare Pool 1"),
    ("NVIDIA_KEY_SPARE_2", "Spare Pool 2"),
    ("NVIDIA_KEY_SPARE_3", "Spare Pool 3"),
    ("NVIDIA_KEY_SPARE_4", "Spare Pool 4"),
]

TARGET_MODELS = [
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "whisper-large-v3",
    "magpie-tts-multilingual",
]


def mask_key(key: str | None) -> str:
    """Mask key strictly to first 6 chars + ****."""
    if not key or not key.strip():
        return "[NOT SET]"
    k = key.strip()
    prefix = k[:6]
    return f"{prefix}****"


def mask_error_text(text: str) -> str:
    """Mask any leaked tokens or sensitive patterns from error messages."""
    return re.sub(r"(nvapi-[A-Za-z0-9_\-\.]{4})[A-Za-z0-9_\-\.]+", r"\1****", str(text))


def test_slot(slot_name: str, description: str) -> dict:
    raw_key = os.getenv(slot_name, "").strip()
    masked = mask_key(raw_key)

    if not raw_key:
        return {
            "slot": slot_name,
            "description": description,
            "masked_key": masked,
            "status": "UNSET",
            "latency_ms": 0.0,
            "models_found": [],
            "rate_limits": "Key not configured in .env",
            "error": "Missing key",
        }

    headers = {
        "Authorization": f"Bearer {raw_key}",
        "Accept": "application/json",
        "User-Agent": "VoiceGuru-Preflight/1.0",
    }

    t0 = time.perf_counter()
    status_code = None
    rate_limits = []
    error_msg = ""
    models_found = []
    available_catalog = []

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{BASE_URL}/models", headers=headers)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            status_code = resp.status_code

            # Extract rate-limit headers
            for h in ["x-ratelimit-limit-requests", "x-ratelimit-remaining-requests",
                      "x-ratelimit-reset-requests", "retry-after", "x-ratelimit-limit-tokens"]:
                if h in resp.headers:
                    rate_limits.append(f"{h}={resp.headers[h]}")

            if resp.status_code == 200:
                data = resp.json()
                catalog_ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
                available_catalog = catalog_ids
                for target in TARGET_MODELS:
                    if target in catalog_ids:
                        models_found.append(target)
                    elif any(target.split("/")[-1].lower() in cid.lower() for cid in catalog_ids):
                        matches = [cid for cid in catalog_ids if target.split("/")[-1].lower() in cid.lower()]
                        models_found.extend(matches)
            else:
                error_body = resp.text[:120].replace("\n", " ")
                error_msg = mask_error_text(f"HTTP {resp.status_code}: {error_body}")

    except Exception as e:
        latency_ms = (time.perf_counter() - t0) * 1000.0
        status_code = "ERR"
        error_msg = mask_error_text(f"{type(e).__name__}: {str(e)[:80]}")

    rate_str = "; ".join(rate_limits) if rate_limits else (error_msg or "None reported")

    return {
        "slot": slot_name,
        "description": description,
        "masked_key": masked,
        "status": str(status_code),
        "latency_ms": latency_ms,
        "models_found": models_found,
        "available_catalog": available_catalog,
        "rate_limits": rate_str,
        "error": error_msg,
    }


def main():
    print("=" * 110)
    print("NVIDIA PREFLIGHT SLOT AND ENDPOINT CHECK (Part N0)")
    print(f"Base URL: {BASE_URL}")
    print("=" * 110)

    # 1. Unauthenticated /models catalog probe to check target model availability on integrate.api.nvidia.com
    catalog_snapshot = []
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(f"{BASE_URL}/models")
            if resp.status_code == 200:
                data = resp.json()
                catalog_snapshot = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
    except Exception as e:
        print(f"Warning: Public catalog probe failed: {e}")

    results = []
    for slot, desc in SLOTS:
        res = test_slot(slot, desc)
        results.append(res)
        if res.get("available_catalog") and not catalog_snapshot:
            catalog_snapshot = res["available_catalog"]

    print(f"\n{'Slot Name':<20} | {'Masked Key':<12} | {'Status':<7} | {'Latency':<9} | {'Access / Target Models Found':<32} | {'Rate Limits / Error'}")
    print("-" * 110)

    for r in results:
        lat_str = f"{r['latency_ms']:.1f} ms" if r['latency_ms'] > 0 else "N/A"
        models_str = ", ".join(r['models_found']) if r['models_found'] else ("Catalog OK" if r['status'] == "200" else "None")
        print(f"{r['slot']:<20} | {r['masked_key']:<12} | {r['status']:<7} | {lat_str:<9} | {models_str:<32} | {r['rate_limits']}")

    print("=" * 110)

    # Catalog inspection for target models
    if catalog_snapshot:
        print(f"\nLive /v1/models Catalog Inspection ({len(catalog_snapshot)} models available on endpoint):")
        for target in TARGET_MODELS:
            matches = [m for m in catalog_snapshot if target.lower() == m.lower()]
            if not matches:
                matches = [m for m in catalog_snapshot if target.split("/")[-1].lower() in m.lower()]
            status_txt = f"FOUND (ID: {', '.join(matches)})" if matches else "NOT FOUND in /v1/models (Requires Downloadable NIM / Riva gRPC)"
            print(f"  - Target '{target}': {status_txt}")

        audio_models = [m for m in catalog_snapshot if any(x in m.lower() for x in ["whisper", "tts", "speech", "audio", "magpie", "riva"])]
        print(f"\nAudio-related models in /v1/models ({len(audio_models)}):")
        if audio_models:
            for m in audio_models:
                print(f"    * {m}")
        else:
            print("    * None (integrate.api.nvidia.com only hosts LLM/VLM text chat models; STT/TTS are NIM containers)")



if __name__ == "__main__":
    main()
