import asyncio
import os
import json
import struct
from httpx import AsyncClient, ASGITransport
import app.main
from app.config import settings

AUTH_HEADERS = {
    "Authorization": f"Bearer {settings.VOICE_CORE_API_KEY}",
    "X-Tenant-ID": "test_tenant_01",
}


def _dummy_wav_bytes(duration_sec=1.0, sample_rate=16000):
    num_samples = int(sample_rate * duration_sec)
    header = bytearray(b"RIFF")
    header.extend(struct.pack("<I", 36 + num_samples * 2))
    header.extend(b"WAVEfmt ")
    header.extend(struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16))
    header.extend(b"data")
    header.extend(struct.pack("<I", num_samples * 2))
    samples = bytearray(num_samples * 2)
    return bytes(header + samples)


async def main():
    print("--- STARTING TESTS ---")
    # Initialize database tables
    from app.storage.database import init_db
    import app.storage.models  # ensure models are imported to metadata
    await init_db()
    print("✓ DB schema initialized")

    target_app = app.main.app
    transport = ASGITransport(app=target_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Health
        print("Testing /health ...")
        resp = await client.get("/health")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
        assert resp.json()["status"] == "UP"
        print("✓ Health check passed")

        # 2. Auth rejection
        print("Testing Auth rejection ...")
        resp = await client.get("/v1/providers")
        assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"
        print("✓ Auth rejection passed")

        # 3. Providers listing
        print("Testing /v1/providers ...")
        resp = await client.get("/v1/providers", headers=AUTH_HEADERS)
        assert resp.status_code == 200
        data = resp.json()
        assert "stt" in data and "tts" in data
        print("✓ Providers listing passed")

        # 4. STT transcription
        print("Testing /v1/stt ...")
        wav_data = _dummy_wav_bytes(duration_sec=1.5)
        files = {"file": ("test.wav", wav_data, "audio/wav")}
        resp = await client.post("/v1/stt", headers=AUTH_HEADERS, files=files)
        assert resp.status_code == 200
        stt_data = resp.json()
        assert "text" in stt_data and len(stt_data["text"]) > 0
        print(f"✓ STT passed (text: {stt_data['text'][:30]}...)")

        # 5. TTS synthesis
        print("Testing /v1/tts ...")
        payload = {
            "voice_id": "sarvam_default",
            "text": "नमस्ते, आपका स्वागत है",
            "language": "hi",
            "format": "ogg_opus"
        }
        resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
        assert resp.status_code == 200
        tts_data = resp.json()
        assert "audio_url" in tts_data
        print(f"✓ TTS passed (audio_url: {tts_data['audio_url']})")

        # 6. Voice cloning & consent lifecycle
        print("Testing /v1/voices lifecycle ...")
        sample_wav = _dummy_wav_bytes(duration_sec=5.0)
        consent_wav = _dummy_wav_bytes(duration_sec=5.0)
        consent_json = json.dumps({"text": "I hereby consent to VoiceFlow AI cloning my voice"})
        files = {
            "sample_audio": ("sample.wav", sample_wav, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav, "audio/wav"),
        }
        form_data = {
            "owner_id": "owner_123",
            "name": "Ramesh Store Owner",
            "consent_json": consent_json,
        }
        resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data=form_data)
        assert resp.status_code == 200
        v_data = resp.json()
        assert v_data["consent_verified"] is True
        voice_id = v_data["voice_id"]
        print(f"✓ Voice clone created (voice_id: {voice_id})")

        # List
        list_resp = await client.get("/v1/voices", headers=AUTH_HEADERS)
        assert list_resp.status_code == 200
        assert any(v["voice_id"] == voice_id for v in list_resp.json()["voices"])
        print("✓ Voice listed in catalog")

        # Synthesize with clone
        cloned_tts = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": voice_id, "text": "दुकान चालू है", "language": "hi"}
        )
        assert cloned_tts.status_code == 200
        print("✓ Synthesis with cloned voice passed")

        # Revoke & Delete
        del_resp = await client.delete(f"/v1/voices/{voice_id}", headers=AUTH_HEADERS)
        assert del_resp.status_code == 200
        assert del_resp.json()["status"] == "purged"
        print("✓ Voice purged & consent revoked")

        # Try synthesis after revocation
        forbidden_resp = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": voice_id, "text": "दुकान चालू है", "language": "hi"}
        )
        assert forbidden_resp.status_code == 403
        print("✓ Post-revocation synthesis properly blocked (403 Forbidden)")

    print("\n================ ALL 6 TEST SUITES PASSED ================")


if __name__ == "__main__":
    asyncio.run(main())
