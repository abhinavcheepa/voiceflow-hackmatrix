from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.security import auth
from app.ai import brain
from app.speech import omnivoice_preview as bridge


def test_dashboard_local_omnivoice_enrollment_preview_and_delete(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(bridge.router)
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(auth, "ENV", "development")
    monkeypatch.setattr(auth, "IS_PROD", False)
    monkeypatch.setenv("API_TOKEN", "qa-owner")
    monkeypatch.setattr(auth, "API_TOKEN", "qa-owner")
    monkeypatch.setenv("OMNIVOICE_STORAGE_DIR", str(tmp_path / "omni"))
    monkeypatch.setattr(bridge, "find_spec", lambda name: object() if name == "omnivoice" else None)

    monkeypatch.setattr(bridge, "_convert_to_wav_16k_mono", lambda raw, max_seconds=12.1, sample_rate=16000: (b"RIFF-wav-16k", 4.5))

    def _fake_enroll(wav, ref_text, sample_path, prompt_path):
        sample_path.write_bytes(wav)
        prompt_path.write_bytes(b"pt-bytes")

    monkeypatch.setattr(bridge, "_enroll_sync", _fake_enroll)
    monkeypatch.setattr(bridge, "_preview_sync", lambda prompt_path, text, language: f"RIFF-{language}".encode())

    headers = {"Authorization": "Bearer qa-owner"}
    with TestClient(app) as dashboard:
        base = "/api/voice/omnivoice"
        ch = dashboard.post(f"{base}/challenge", json={"language": "en"}, headers=headers).json()
        monkeypatch.setattr(brain, "_transcribe_local", lambda wav, language=None: ch["phrase"])
        files = {"recording": ("owner.wav", b"recorded declaration", "audio/wav")}
        data = {"name": "Owner", "language": "en", "challenge_id": ch["challenge_id"]}
        created = dashboard.post(base, data=data, files=files, headers=headers)
        assert created.status_code == 201, created.text
        voice_id = created.json()["id"]

        preview = dashboard.post(
            f"{base}/{voice_id}/preview",
            json={"text": "प्रणाम", "language": "bho"},
            headers=headers,
        )
        assert preview.status_code == 200
        assert preview.content == b"RIFF-bho"
        assert preview.headers["content-type"] == "audio/wav"

        assert dashboard.delete(f"{base}/{voice_id}", headers=headers).json()["status"] == "purged"
        assert dashboard.post(f"{base}/{voice_id}/preview", json={"text": "hi", "language": "en"}, headers=headers).status_code == 404
