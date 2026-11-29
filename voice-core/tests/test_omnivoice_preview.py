import io
import os
from pathlib import Path
import wave

from fastapi import HTTPException
import httpx
import pytest
from sqlalchemy import select

from app.api.v1 import omnivoice
from app.config import settings
from app.core.auth import verify_api_key
from app.main import app
from app.providers import omnivoice_preview as engine
from app.storage.database import async_session, init_db
from app.storage.models import Voice, VoiceConsent


def silence():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(4 * 32000))
    return buf.getvalue()


@pytest.mark.asyncio
async def test_preview_lifecycle(monkeypatch, tmp_path):
    await init_db()
    monkeypatch.setattr(settings, "LOCAL_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ENABLE_OMNIVOICE_PREVIEW", True)
    monkeypatch.setattr(omnivoice, "find_spec", lambda name: True)
    tenant = "test_tenant_01"

    def auth(request: omnivoice.Request):
        request.state.tenant_id = tenant

    monkeypatch.setitem(app.dependency_overrides, verify_api_key, auth)
    wav = silence()
    def fake_enroll(raw, language, sample, prompt):
        sample.write_bytes(wav)
        prompt.write_bytes(b"test prompt")
        return wav, 4
    monkeypatch.setattr(engine, "enroll", fake_enroll)
    routed_languages = []
    def test_preview(prompt, text, language):
        routed_languages.append(language)
        return wav
    monkeypatch.setattr(engine, "preview", test_preview)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        params = {"name": "Owner", "language": "en"}
        files = {"recording": ("clip.wav", wav, "audio/wav")}
        resp = await client.post("/v1/omnivoice", data=params, files=files)
        assert resp.status_code == 201, resp.text
        voice_id = resp.json()["id"]
        path = f"/v1/omnivoice/{voice_id}"
        payload = {"text": "A preview", "language": "en"}
        assert voice_id in (await client.get("/v1/omnivoice")).text
        assert voice_id not in (await client.get("/v1/voices")).text
        assert (await client.post("/v1/tts", json={**payload, "voice_id": voice_id})).status_code == 403
        assert (await client.get(f"/v1/audio/{voice_id}.pt")).status_code == 404
        response = await client.post(path + "/preview", json=payload)
        assert response.content == wav and response.headers["cache-control"] == "no-store"
        catalog = (await client.get("/v1/omnivoice")).json()["preview_languages"]
        assert len(catalog) == 646 and catalog["ta"] == "Tamil" and catalog["bho"] == "Bhojpuri"
        for code in catalog:
            response = await client.post(path + "/preview", json={**payload, "language": code})
            assert response.status_code == 200, code
        assert routed_languages[1:] == list(catalog)
        assert (await client.post(path + "/preview", json={**payload, "language": "zzz"})).status_code == 422
        assert (await client.post("/v1/omnivoice", data={**params, "language": "ta"}, files=files)).status_code == 422
        tenant = "other_tenant"
        assert voice_id not in (await client.get("/v1/omnivoice")).text
        assert (await client.post(path + "/preview", json=payload)).status_code == 404
        assert (await client.delete(path)).status_code == 404
        tenant = "test_tenant_01"
        with monkeypatch.context() as patch:
            patch.setattr(settings, "APP_ENV", "production")
            assert (await client.post(path + "/preview", json=payload)).status_code == 403
            assert (await client.post("/v1/omnivoice", data=params, files=files)).status_code == 403
        assert (await client.delete(path)).json()["status"] == "purged"
        assert not list((tmp_path / "omnivoice-private").iterdir())
        assert (await client.post(path + "/preview", json=payload)).status_code == 403
        assert voice_id not in (await client.get("/v1/omnivoice")).text
        async with async_session() as db:
            assert (await db.get(Voice, voice_id)).status == "purged"
            consent = await db.scalar(select(VoiceConsent).where(VoiceConsent.voice_id == voice_id))
            assert consent.revoked_at is not None

        def fail_after_write(raw, language, sample, prompt):
            sample.write_bytes(wav)
            prompt.write_bytes(b"partial")
            raise HTTPException(503, "model unavailable")
        monkeypatch.setattr(engine, "enroll", fail_after_write)
        assert (await client.post("/v1/omnivoice", data=params, files=files)).status_code == 503
        assert not list((tmp_path / "omnivoice-private").iterdir())


@pytest.mark.parametrize("text,is_mock,code", [
    ("This is my voice and I do not agree to use it for this preview", False, 422),
    (engine.PHRASES["en"], True, 503),
])
def test_consent_rejects_wrong_phrase_or_mock(monkeypatch, tmp_path, text, is_mock, code):
    from types import SimpleNamespace
    monkeypatch.setattr(engine.stt_provider, "transcribe_sync", lambda *a: SimpleNamespace(text=text, is_mock=is_mock))
    with pytest.raises(HTTPException) as caught:
        engine.enroll(silence(), "en", tmp_path / "sample", tmp_path / "prompt")
    assert caught.value.status_code == code
    assert not list(tmp_path.iterdir())


def test_adapter_encodes_and_reloads_prompt(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import sys

    import numpy as np

    phrase = engine.PHRASES["en"]
    transcript = SimpleNamespace(text=phrase + ".", is_mock=False)
    monkeypatch.setattr(engine.stt_provider, "transcribe_sync", lambda *_: transcript)
    prompt = Mock()
    prompt.save.side_effect = lambda name: Path(name).write_bytes(b"encoded")
    sdk = Mock(sampling_rate=24000)
    sdk.create_voice_clone_prompt.return_value = prompt
    sdk.generate.return_value = [np.full(24000, 0.1, dtype=np.float32)]
    monkeypatch.setattr(engine, "_engine", lambda: sdk)
    loader = Mock()
    loader.load.return_value = prompt
    monkeypatch.setitem(sys.modules, "omnivoice", SimpleNamespace(VoiceClonePrompt=loader))

    reference, saved = tmp_path / "ref.wav", tmp_path / "voice.pt"
    normalized, duration = engine.enroll(silence(), "en", reference, saved)
    assert duration == 4 and reference.read_bytes() == normalized
    sdk.create_voice_clone_prompt.assert_called_once_with(ref_audio=str(reference), ref_text=phrase + ".")
    assert saved.read_bytes() == b"encoded"
    audio = engine.preview(str(saved), "Hello", "en")
    loader.load.assert_called_once_with(str(saved))
    sdk.generate.assert_called_once_with(text="Hello", language="en", voice_clone_prompt=prompt)
    with wave.open(io.BytesIO(audio)) as reader:
        assert reader.getnframes() == 24000
        assert reader.getframerate() == 24000 and reader.getnchannels() == 1
        assert any(reader.readframes(100))


@pytest.mark.asyncio
@pytest.mark.timeout(3600)
@pytest.mark.skipif(not os.environ.get("OMNIVOICE_QA_CONSENT_WAV"), reason="requires an opt-in local reference and actual model weights")
async def test_real_enrollment_and_preview(monkeypatch, tmp_path):
    """Run with an isolated test DB, a real local Whisper model and a consent-phrase recording."""
    assert settings.is_test and settings.VOICE_CORE_API_KEY
    monkeypatch.setattr(settings, "LOCAL_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ENABLE_OMNIVOICE_PREVIEW", True)
    await init_db()
    wav = Path(os.environ["OMNIVOICE_QA_CONSENT_WAV"]).read_bytes()
    headers = {"Authorization": f"Bearer {settings.VOICE_CORE_API_KEY}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers=headers) as client:
        response = await client.post("/v1/omnivoice", data={"name": "QA reference", "language": "en"},
                                     files={"recording": ("declaration.wav", wav, "audio/wav")})
        assert response.status_code == 201, response.text
        path = "/v1/omnivoice/" + response.json()["id"]
        try:
            from omnivoice.utils.lang_map import LANG_IDS
            import numpy as np
            assert set(engine.PREVIEW_LANGUAGES) == LANG_IDS
            samples = {
                "hi": "नमस्ते, आपका स्वागत है।",
                "bn": "নমস্কার, আপনার নাম কী?",
                "ta": "வணக்கம், உங்களுக்கு எப்படி உதவலாம்?",
                "mr": "नमस्कार, आज दुकान उघडे आहे.",
                "es": "Hola, la tienda abre a las nueve.",
                "bho": "प्रणाम, रउआ के का चाहीं?",
            }
            seen = set()
            for code, text in samples.items():
                response = await client.post(path + "/preview", json={"language": code, "text": text})
                assert response.status_code == 200, (code, response.text[:300] if response.is_error else "")
                with wave.open(io.BytesIO(response.content)) as reader:
                    assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (24000, 1, 2)
                    frames = reader.readframes(reader.getnframes())
                pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768
                assert pcm.size >= 12000 and pcm.std() > 0.001, f"{code}: silent or too short"
                assert np.mean(np.abs(pcm) >= 0.9999) < 0.05, f"{code}: excessive clipping"
                assert frames not in seen
                seen.add(frames)
                if output_dir := os.environ.get("OMNIVOICE_QA_OUTPUT_DIR"):
                    target = Path(output_dir)
                    target.mkdir(parents=True, exist_ok=True)
                    (target / f"{code}.wav").write_bytes(response.content)
        finally:
            assert (await client.delete(path)).json()["status"] == "purged"
        assert not list((tmp_path / "omnivoice-private").iterdir())
