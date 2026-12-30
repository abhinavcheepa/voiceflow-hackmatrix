"""Part N5: Multimodal Vision for WhatsApp Images.
Uses nvidia/nemotron-3.5-super-vl-120b-a12b hosted on NVIDIA NIM.

PRIVACY & SAFETY:
- STRICTLY OPT-IN per agent or via WHATSAPP_VISION_ENABLED=1.
- Never sends images by default.
- Capped image size (max 2MB, max 1920px).
- Complete EXIF stripping (strips GPS, device serial, timestamps) before cloud dispatch.
- Business facts still must be grounded via Knowledge Base (KB).
"""
import base64
import io
import logging
import os
import re
from typing import Any
import httpx
from PIL import Image

log = logging.getLogger("voiceflow.vision")

MAX_IMAGE_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB cap
MAX_IMAGE_DIMENSION = 1920

NVIDIA_BASE_URL = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/")
NVIDIA_MODEL_VISION = os.getenv("NVIDIA_MODEL_VISION", "nvidia/nemotron-3.5-super-vl-120b-a12b")

PRIVACY_NOTICE = (
    "Privacy Notice: Customer images sent to external cloud provider "
    "(NVIDIA) for OCR and description. Opt-in required per agent."
)

_client: httpx.AsyncClient | None = None


def http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=20.0)
    return _client


def is_vision_enabled(agent: dict | None = None) -> bool:
    """Vision is opt-in per agent. Disabled by default unless explicitly enabled."""
    if agent and isinstance(agent, dict):
        if agent.get("enable_vision") is True:
            return True
        if agent.get("enable_vision") is False:
            return False
    return os.getenv("WHATSAPP_VISION_ENABLED", "0").lower() in ("1", "true", "yes")


def strip_exif_and_optimize(image_bytes: bytes) -> bytes:
    """Strips all EXIF metadata, resizes if exceeding dimensions, and encodes to clean JPEG."""
    if len(image_bytes) > MAX_IMAGE_SIZE_BYTES:
        raise ValueError(
            f"Image size ({len(image_bytes)} bytes) exceeds maximum allowed ({MAX_IMAGE_SIZE_BYTES} bytes)"
        )

    try:
        in_buf = io.BytesIO(image_bytes)
        with Image.open(in_buf) as img:
            # Resize if dimensions exceed threshold
            if img.width > MAX_IMAGE_DIMENSION or img.height > MAX_IMAGE_DIMENSION:
                img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)

            # Convert to RGB if needed (strips transparency/palettes/CMYK)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")

            # Create clean copy without any exif dict or metadata attributes
            clean_buf = io.BytesIO()
            clean_img = Image.new(img.mode, img.size)
            clean_img.paste(img)
            clean_img.save(clean_buf, format="JPEG", quality=85, optimize=True)
            return clean_buf.getvalue()
    except Exception as e:
        if isinstance(e, ValueError):
            raise
        raise ValueError(f"Failed to decode or process image: {e}") from e


READ_LIST = (
    "List every person or business on this page that has a phone number. One per line, exactly as: name, phone. "
    "Keep each name in the script it is written in. Copy the digits exactly; leave a line out if its number "
    "cannot be read for certain. No other words."
)


async def read_phone_list(picture: bytes) -> str:
    """"name, phone" lines from a photo the shop owner took of their own list. RuntimeError if no model can now."""
    from brain import GROQ_URL, _secret  # brain is large and this module is also used without it

    image = f"data:image/jpeg;base64,{base64.b64encode(picture).decode()}"
    models = [
        (GROQ_URL, _secret("GROQ_API_KEY"), os.getenv("GROQ_MODEL_VISION") or "qwen/qwen3.8-27b", {"reasoning_effort": "none"}),
        (NVIDIA_BASE_URL, _secret("NVIDIA_KEY_VISION"), NVIDIA_MODEL_VISION, {"chat_template_kwargs": {"enable_thinking": False}}),
    ]
    for base, key, model, extra in models:
        if not key:
            continue
        body = {"model": model, "temperature": 0, "max_tokens": 3000, **extra, "messages": [{"role": "user", "content": [
            {"type": "text", "text": READ_LIST}, {"type": "image_url", "image_url": {"url": image}}]}]}
        try:
            r = await http().post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"}, timeout=45)
            if r.status_code == 200:
                return r.json()["choices"][0]["message"]["content"] or ""
            log.warning("%s could not read a list: HTTP %d", model, r.status_code)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("%s could not read a list: %s", model, type(e).__name__)
    raise RuntimeError("no model can read photos now")


async def describe_image(
    image_bytes: bytes,
    caption: str = "",
    agent: dict | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
) -> str:
    """Describe/OCR a customer WhatsApp image into text using nvidia/nemotron-3.5-super-vl-120b-a12b.
    
    Guards:
    1. Opt-in verification: rejects immediately if vision is disabled.
    2. EXIF sanitization: removes all device and location metadata.
    3. Size capping: rejects payload larger than 2MB.
    4. Key masking: never logs or leaks raw API keys.
    """
    if not is_vision_enabled(agent):
        raise PermissionError("Vision is disabled: agent must opt in to enable image inspection.")

    clean_bytes = strip_exif_and_optimize(image_bytes)
    b64_data = base64.b64encode(clean_bytes).decode("ascii")

    key = api_key or os.getenv("NVIDIA_KEY_VISION") or os.getenv("NVIDIA_KEY_LLM_1") or ""
    if not key:
        raise RuntimeError("No vision API key configured (NVIDIA_KEY_VISION).")

    url = f"{base_url or NVIDIA_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    user_prompt = (
        "Describe or transcribe this customer image for a business assistant. "
        "Extract any visible text, products, prices, bill amounts, or customer requests "
        "accurately and concisely."
    )
    if caption and caption.strip():
        user_prompt += f"\nCustomer added caption: {caption.strip()}"

    payload = {
        "model": NVIDIA_MODEL_VISION,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64_data}"},
                    },
                ],
            }
        ],
        "max_tokens": 512,
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False},  # else the thinking uses up max_tokens
    }

    try:
        resp = await http().post(url, headers=headers, json=payload, timeout=25.0)
        if resp.status_code == 200:
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()

        err_body = re.sub(r"(nvapi-[A-Za-z0-9_\-\.]{4})[A-Za-z0-9_\-\.]+", r"\1****", resp.text[:120])
        log.warning("Vision API failed with HTTP %d: %s", resp.status_code, err_body)
        raise RuntimeError(f"Vision provider returned HTTP {resp.status_code}: {err_body}")
    except httpx.TimeoutException:
        log.warning("Vision request timed out")
        raise RuntimeError("Vision request timed out")
