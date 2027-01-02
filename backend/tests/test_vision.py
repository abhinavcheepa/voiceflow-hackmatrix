"""Tests for Part N5: WhatsApp Vision & Multimodal Image Processing.
Privacy & Security: Opt-in per agent, EXIF stripping, size limits, mocks only.
"""
import asyncio
import io
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from PIL import Image

from app.ai import vision


def _create_dummy_image_with_exif(format="JPEG", size=(100, 100), color="blue") -> bytes:
    """Generate in-memory image bytes containing synthetic EXIF metadata."""
    img = Image.new("RGB", size, color=color)
    exif = img.getexif()
    # 0x010E is ImageDescription, 0x010F is Make, 0x0110 is Model
    exif[0x010E] = "Confidential Customer Photo"
    exif[0x010F] = "TestCamera"
    exif[0x0110] = "TestModel-42"
    buf = io.BytesIO()
    img.save(buf, format=format, exif=exif)
    return buf.getvalue()


def test_vision_disabled_by_default(monkeypatch):
    """Vision must be opt-in; disabled by default."""
    monkeypatch.delenv("WHATSAPP_VISION_ENABLED", raising=False)
    assert vision.is_vision_enabled() is False
    assert vision.is_vision_enabled(agent={}) is False
    assert vision.is_vision_enabled(agent={"enable_vision": False}) is False


def test_vision_opt_in_enabled(monkeypatch):
    """Vision activates only when explicitly opted in."""
    assert vision.is_vision_enabled(agent={"enable_vision": True}) is True
    monkeypatch.setenv("WHATSAPP_VISION_ENABLED", "1")
    assert vision.is_vision_enabled() is True


def test_strip_exif_removes_all_metadata():
    """EXIF tags must be completely stripped before any cloud call."""
    raw_bytes = _create_dummy_image_with_exif()
    img_before = Image.open(io.BytesIO(raw_bytes))
    exif_before = img_before.getexif()
    assert 0x010E in exif_before, "Test setup error: EXIF description missing"

    cleaned_bytes = vision.strip_exif_and_optimize(raw_bytes)
    img_after = Image.open(io.BytesIO(cleaned_bytes))
    exif_after = img_after.getexif()
    assert len(exif_after) == 0 or 0x010E not in exif_after
    assert "Confidential Customer Photo" not in str(exif_after.items())


def test_image_size_cap_enforced():
    """Images exceeding maximum byte size must be rejected."""
    huge_bytes = b"0" * (vision.MAX_IMAGE_SIZE_BYTES + 1024)
    with pytest.raises(ValueError, match="exceeds maximum"):
        vision.strip_exif_and_optimize(huge_bytes)



def test_no_image_leaves_machine_when_disabled():
    """When disabled, describe_image must refuse and never make HTTP calls."""
    async def _test():
        raw_bytes = _create_dummy_image_with_exif()
        with patch("app.ai.vision.http") as mock_http:
            with pytest.raises(PermissionError, match="Vision is disabled"):
                await vision.describe_image(raw_bytes, agent={"enable_vision": False})
            mock_http.assert_not_called()

def test_whatsapp_handle_image_opt_out(monkeypatch):
    """WhatsApp handle drops or marks image as disabled when agent has not opted in."""
    async def _test():
        monkeypatch.setenv("WHATSAPP_VISION_ENABLED", "0")
        from app.chat import whatsapp
        from app.core import db

        def _mock_get_setting(key, default=None):
            if key == "whatsapp_agent_id":
                return None
            if key == "automation_enabled":
                return "on"
            return default

        with patch.object(db, "add_message", return_value=123) as mock_add_msg, \
             patch.object(db, "auto_reply_block", return_value="blocked_for_test"), \
             patch.object(db, "is_opted_out", return_value=False), \
             patch.object(db, "auto_reply_global", return_value=True), \
             patch.object(db, "get_setting", side_effect=_mock_get_setting), \
             patch("app.ai.vision.describe_image") as mock_desc:

            message = {
                "id": "wa_img_001",
                "from": "919876543210",
                "type": "image",
                "text": "Check this bill",
                "media_id": "media_img_999",
                "name": "Ramesh",
            }
            await whatsapp.handle(message)

            mock_desc.assert_not_called()
            # Assert incoming message text stored in DB explicitly mentions disabled
            call_args = mock_add_msg.call_args[0]
            assert "Image processing is disabled" in call_args[3]

    asyncio.run(_test())


def test_describe_image_payload_and_mock_response():
    """When enabled, image is base64 encoded and sent to the NVIDIA photo model."""
    async def _test():
        raw_bytes = _create_dummy_image_with_exif()

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [
                {"message": {"role": "assistant", "content": "A receipt from Sharma Kirana for Rs 450."}}
            ]
        }

        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=mock_resp)

        with patch("app.ai.vision.http", return_value=mock_client):
            result = await vision.describe_image(
                raw_bytes,
                caption="Customer bill",
                agent={"enable_vision": True},
                api_key="nvapi-mock-vision-key"
            )
            assert result == "A receipt from Sharma Kirana for Rs 450."
            assert mock_client.post.called

            # Inspect call arguments
            call_kwargs = mock_client.post.call_args[1]
            json_payload = call_kwargs["json"]
            assert json_payload["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
            content_items = json_payload["messages"][0]["content"]
            assert any(item.get("type") == "image_url" for item in content_items)
            assert any("data:image/jpeg;base64," in item.get("image_url", {}).get("url", "") for item in content_items)

    asyncio.run(_test())
