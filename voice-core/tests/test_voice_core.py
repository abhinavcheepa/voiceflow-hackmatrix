import pytest
import pytest_asyncio
import os
import json
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.config import settings

AUTH_HEADERS = {
    "Authorization": f"Bearer {settings.VOICE_CORE_API_KEY}",
    "X-Tenant-ID": "test_tenant_01",
}


def _dummy_wav_bytes(duration_sec=1.0, sample_rate=16000):
    import struct
    num_samples = int(sample_rate * duration_sec)
    header = bytearray(b"RIFF")
    header.extend(struct.pack("<I", 36 + num_samples * 2))
    header.extend(b"WAVEfmt ")
    header.extend(struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16))
    header.extend(b"data")
    header.extend(struct.pack("<I", num_samples * 2))
    samples = bytearray(num_samples * 2)
    return bytes(header + samples)


@pytest_asyncio.fixture(autouse=True)
async def ensure_db():
    orig_app_env = settings.APP_ENV
    settings.APP_ENV = "test"
    from app.storage.database import init_db, Base, engine, async_session
    from sqlalchemy import text
    if "sqlite" in str(engine.url):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await init_db()
    else:
        # On Postgres, schema is created and managed by Alembic migrations
        async with async_session() as session:
            try:
                await session.execute(text("TRUNCATE TABLE provider_calls, deletion_records, stock_voice_mappings, audio_assets, tenant_api_keys, tenants, voices, voice_consents CASCADE;"))
                await session.commit()
            except Exception:
                await session.rollback()
        # Ensure default stock mappings exist
        from app.storage.models import StockVoiceMapping, Tenant
        from sqlalchemy import select
        async with async_session() as session:
            q_t = select(Tenant).where(Tenant.id == "test_tenant_01")
            res_t = await session.execute(q_t)
            if not res_t.scalars().first():
                t1 = Tenant(id="test_tenant_01", name="Default Test Tenant")
                session.add(t1)
                await session.commit()
        async with async_session() as session:
            q = select(StockVoiceMapping).where(StockVoiceMapping.voice_id == "sarvam_default")
            res = await session.execute(q)
            if not res.scalars().first():
                m1 = StockVoiceMapping(
                    id="sm_sarvam_default_sarvam",
                    voice_id="sarvam_default",
                    provider_name="sarvam_bulbul",
                    provider_voice_id="meera",
                    is_active=True
                )
                m2 = StockVoiceMapping(
                    id="sm_sarvam_default_chatter",
                    voice_id="sarvam_default",
                    provider_name="chatterbox_gpu",
                    provider_voice_id="chatterbox_stock_1",
                    is_active=True
                )
                m3 = StockVoiceMapping(
                    id="sm_sarvam_default_eleven",
                    voice_id="sarvam_default",
                    provider_name="elevenlabs",
                    provider_voice_id="21m00Tcm4TlvDq8ikWAM",
                    is_active=True
                )
                session.add(m1)
                session.add(m2)
                session.add(m3)
                await session.commit()
        # Ensure default test tenant API key is active
        from app.storage.models import TenantApiKey
        from app.core.auth import hash_api_key
        async with async_session() as session:
            key_h = hash_api_key(settings.VOICE_CORE_API_KEY)
            q_k = select(TenantApiKey).where(TenantApiKey.key_hash == key_h)
            res_k = await session.execute(q_k)
            if not res_k.scalars().first():
                k1 = TenantApiKey(
                    id="key_test_default",
                    tenant_id="test_tenant_01",
                    key_hash=key_h,
                    name="Test Default Key",
                    is_active=True
                )
                session.add(k1)
                await session.commit()
    yield
    settings.APP_ENV = orig_app_env



@pytest.mark.asyncio
async def test_health_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "UP"


@pytest.mark.asyncio
async def test_auth_rejection_without_key():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/v1/providers")
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_providers_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/v1/providers", headers=AUTH_HEADERS)
        assert resp.status_code == 200
        data = resp.json()
        assert "stt" in data
        assert "tts" in data


@pytest.mark.asyncio
async def test_stt_transcription():
    transport = ASGITransport(app=app)
    wav_data = _dummy_wav_bytes(duration_sec=2.0)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        files = {"file": ("test.wav", wav_data, "audio/wav")}
        resp = await client.post("/v1/stt", headers=AUTH_HEADERS, files=files)
        assert resp.status_code == 200
        data = resp.json()
        assert "text" in data
        assert "language" in data
        assert isinstance(data["text"], str)


class _FakeTTSProvider:
    """Test-only fake TTS provider injected via tts_router (never shipped in app/)."""

    def __init__(self, provider_name: str = "sarvam_bulbul"):
        self._name = provider_name

    @property
    def name(self) -> str:
        return self._name

    async def delete_cloned_voice(self, voice_id: str) -> bool:
        return True

    async def synthesize(self, config):
        from app.core.audio import convert_wav_to_ogg_opus
        from app.providers.tts_base import TTSResult

        wav_bytes = _dummy_wav_bytes(duration_sec=1.5)
        output_audio = convert_wav_to_ogg_opus(wav_bytes) if config.format == "ogg_opus" else wav_bytes
        return TTSResult(
            audio_bytes=output_audio,
            format=config.format,
            duration_seconds=1.5,
            provider="mock",
            is_mock=True,
            latency_ms=1,
        )


@pytest.mark.asyncio
async def test_real_tts_providers_refuse_without_policy_even_in_test():
    """F168: app/providers/tts_providers.py must never return fake audio in APP_ENV=test."""
    from app.providers.tts_base import TTSConfig
    from app.providers.tts_providers import SarvamTTSProvider, ChatterboxTTSProvider, ElevenLabsTTSProvider
    from app.core.exceptions import ProviderUnavailable

    cfg = TTSConfig(voice_id="sarvam_default", text="नमस्ते", language="hi", format="wav")
    for prov in (SarvamTTSProvider(), ChatterboxTTSProvider(), ElevenLabsTTSProvider()):
        with pytest.raises(ProviderUnavailable):
            await prov.synthesize(cfg)


@pytest.mark.asyncio
async def test_tts_synthesis(monkeypatch):
    from app.api.v1 import tts as tts_api

    monkeypatch.setattr(tts_api.tts_router, "sarvam", _FakeTTSProvider("sarvam_bulbul"))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        payload = {
            "voice_id": "sarvam_default",
            "text": "नमस्ते, आपका स्वागत है",
            "language": "hi",
            "format": "ogg_opus"
        }
        resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert "audio_url" in data
        assert data["duration_seconds"] > 0
        assert data["format"] == "ogg_opus"


@pytest.mark.asyncio
async def test_voice_cloning_and_consent_lifecycle(monkeypatch):
    transport = ASGITransport(app=app)
    sample_wav = _dummy_wav_bytes(duration_sec=5.0)
    consent_wav = _dummy_wav_bytes(duration_sec=5.0)
    consent_json = json.dumps({"text": "I hereby consent to VoiceGuru AI cloning my voice"})

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create voice
        files = {
            "sample_audio": ("sample.wav", sample_wav, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav, "audio/wav"),
        }
        data = {
            "owner_id": "owner_123",
            "name": "Ramesh Store Owner",
            "consent_json": consent_json,
        }
        resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data=data)
        assert resp.status_code == 200
        v_data = resp.json()
        assert "voice_id" in v_data
        assert v_data["consent_verified"] is True
        voice_id = v_data["voice_id"]

        # Verify physical artifacts exist before deletion
        from app.storage.database import async_session
        from app.storage.models import Voice, VoiceConsent, DeletionRecord
        from app.storage.blob import save_audio_file
        from app.providers.tts_providers import ChatterboxTTSProvider
        from unittest.mock import patch, AsyncMock
        from sqlalchemy import select
        async with async_session() as session:
            v_rec = (await session.execute(select(Voice).where(Voice.id == voice_id))).scalars().first()
            assert v_rec is not None
            embedding_file = v_rec.embedding_path
            c_rec = (await session.execute(select(VoiceConsent).where(VoiceConsent.voice_id == voice_id))).scalars().first()
            assert c_rec is not None
            consent_file = c_rec.phrase_audio_path

        assert os.path.exists(embedding_file) is True
        assert os.path.exists(consent_file) is True

        # 2. List voices
        list_resp = await client.get("/v1/voices", headers=AUTH_HEADERS)
        assert list_resp.status_code == 200
        voices = list_resp.json()["voices"]
        assert any(v["voice_id"] == voice_id for v in voices)

        # 3. Synthesize with cloned voice - produces real TTS output (tts_<random>.ogg), indexed in audio_assets
        from app.api.v1 import tts as tts_api
        with monkeypatch.context() as m:
            m.setattr(tts_api.tts_router, "chatterbox", _FakeTTSProvider("chatterbox_gpu"))
            tts_resp = await client.post(
                "/v1/tts",
                headers=AUTH_HEADERS,
                json={"voice_id": voice_id, "text": "दुकान चालू है", "language": "hi"}
            )
        assert tts_resp.status_code == 200
        tts_url = tts_resp.json()["audio_url"]
        tts_filename = tts_url.split("/")[-1]
        real_tts_file = os.path.join(settings.LOCAL_STORAGE_DIR, tts_filename)
        assert os.path.exists(real_tts_file) is True

        # 4. Delete voice (Consent revocation, provider purge spy, & artifact deletion)
        with patch.object(ChatterboxTTSProvider, "delete_cloned_voice", new_callable=AsyncMock) as spy_provider_del:
            spy_provider_del.return_value = True

            del_resp = await client.delete(f"/v1/voices/{voice_id}", headers=AUTH_HEADERS)
            assert del_resp.status_code == 200
            del_data = del_resp.json()
            assert del_data["status"] == "purged"
            assert del_data["consent_revoked"] is True

            # Assert provider-side delete was invoked
            spy_provider_del.assert_awaited_once_with(voice_id)

        # Assert physical artifacts are gone: sample/embedding, consent, and real tts output file
        assert os.path.exists(embedding_file) is False
        assert os.path.exists(consent_file) is False
        assert os.path.exists(real_tts_file) is False

        # Assert DeletionRecord was written to database and artifacts_removed lists each
        async with async_session() as session:
            q_del = select(DeletionRecord).where(DeletionRecord.voice_id == voice_id)
            del_rec = (await session.execute(q_del)).scalars().first()
            assert del_rec is not None
            assert del_rec.voice_id == voice_id
            assert embedding_file in del_rec.artifacts_removed
            assert consent_file in del_rec.artifacts_removed
            assert real_tts_file in del_rec.artifacts_removed

        # 5. Verify subsequent synthesis is forbidden
        tts_fail_resp = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": voice_id, "text": "दुकान चालू है", "language": "hi"}
        )
        assert tts_fail_resp.status_code == 403


@pytest.mark.asyncio
async def test_voice_synthesis_rejected_without_active_consent_row():
    from app.storage.database import async_session
    from app.storage.models import Voice, VoiceConsent
    import uuid
    import datetime

    fake_voice_id = f"custom_voice_{uuid.uuid4().hex[:6]}"
    # 1. Voice in DB with no consent_id
    async with async_session() as session:
        v = Voice(
            id=fake_voice_id,
            tenant_id="test_tenant_01",
            owner_id="owner_test",
            name="Unconsented Voice",
            voice_type="cloned",
            status="ready",
            provider="chatterbox",
            consent_id=None
        )
        session.add(v)
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": fake_voice_id, "text": "Testing unconsented voice", "language": "en"}
        )
        assert resp.status_code == 403
        assert "consent" in resp.json()["detail"].lower()

    # 2. Voice in DB with consent_id that points to revoked consent
    revoked_voice_id = f"revoked_voice_{uuid.uuid4().hex[:6]}"
    cst_id = f"cst_{uuid.uuid4().hex[:6]}"
    async with async_session() as session:
        v2 = Voice(
            id=revoked_voice_id,
            tenant_id="test_tenant_01",
            owner_id="owner_test",
            name="Revoked Voice",
            voice_type="cloned",
            status="ready",
            provider="chatterbox",
            consent_id=cst_id
        )
        c2 = VoiceConsent(
            id=cst_id,
            voice_id=revoked_voice_id,
            tenant_id="test_tenant_01",
            owner_id="owner_test",
            phrase_text="consent phrase",
            phrase_audio_path="dummy.wav",
            audio_hash="dummyhash",
            revoked_at=datetime.datetime.utcnow()
        )
        session.add(v2)
        session.add(c2)
        await session.commit()

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp2 = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": revoked_voice_id, "text": "Testing revoked consent", "language": "en"}
        )
        assert resp2.status_code == 403
        assert "revoked" in resp2.json()["detail"].lower()


@pytest.mark.asyncio
async def test_audit_provider_calls_rows(monkeypatch):
    from app.api.v1 import tts as tts_api
    from app.storage.database import async_session
    from app.storage.models import ProviderCall
    from sqlalchemy import select

    monkeypatch.setattr(tts_api.tts_router, "sarvam", _FakeTTSProvider("sarvam_bulbul"))

    # Perform STT, TTS, and Clone calls to generate audit rows deterministically
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # STT call
        wav_data = _dummy_wav_bytes(duration_sec=1.0)
        await client.post("/v1/stt", headers=AUTH_HEADERS, files={"file": ("test.wav", wav_data, "audio/wav")})
        # TTS call
        await client.post("/v1/tts", headers=AUTH_HEADERS, json={"voice_id": "sarvam_default", "text": "नमस्ते", "language": "hi"})
        # Clone call
        files = {
            "sample_audio": ("sample.wav", _dummy_wav_bytes(5.0), "audio/wav"),
            "consent_audio": ("consent.wav", _dummy_wav_bytes(5.0), "audio/wav"),
        }
        await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data={"owner_id": "o_audit", "consent_json": json.dumps({"text": "consent audit"})})

    async with async_session() as session:
        q = select(ProviderCall).order_by(ProviderCall.created_at.desc())
        res = await session.execute(q)
        calls = res.scalars().all()
        print("\n--- AUDIT: provider_calls table dump ---")
        for c in calls:
            print(f"ID={c.id} | TYPE={c.call_type} | PROVIDER={c.provider_name} | IS_MOCK={c.is_mock} | LATENCY={c.latency_ms}ms | UNITS={c.input_units} | SUCCESS={c.success}")
        print("--- END AUDIT ---")
        types = {c.call_type for c in calls}
        assert "stt" in types
        assert "tts" in types
        assert "clone" in types
        # Verify that all mock calls are explicitly tagged as mock
        for c in calls:
            if c.is_mock:
                assert c.provider_name == "mock"


@pytest.mark.asyncio
async def test_mock_never_active_outside_test_stt_returns_503():
    from unittest.mock import patch
    from app.api.v1.stt import stt_provider

    # Simulate production mode where faster-whisper model is unavailable/fails
    with patch.object(settings, "APP_ENV", "production"), patch.object(stt_provider, "_model", None), patch("faster_whisper.WhisperModel", side_effect=RuntimeError("weights missing")):
        transport = ASGITransport(app=app)
        wav_data = _dummy_wav_bytes(duration_sec=2.0)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            files = {"file": ("test.wav", wav_data, "audio/wav")}
            resp = await client.post("/v1/stt", headers=AUTH_HEADERS, files=files)
            assert resp.status_code == 503
            assert "unavailable" in resp.json()["detail"].lower()



@pytest.mark.asyncio
async def test_all_providers_down_returns_503():
    from unittest.mock import patch
    from app.core.exceptions import ProviderUnavailable

    # In production without any provider keys and explicitly unavailable Chatterbox
    with patch.object(settings, "APP_ENV", "production"):
        with patch.object(settings, "SARVAM_API_KEY", None), patch.object(settings, "ELEVENLABS_API_KEY", None):
            with patch("app.providers.tts_providers.ChatterboxTTSProvider.synthesize", side_effect=ProviderUnavailable("Chatterbox GPU unavailable")):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url="http://test") as client:
                    payload = {
                        "voice_id": "sarvam_default",
                        "text": "नमस्ते",
                        "language": "hi",
                        "format": "ogg_opus"
                    }
                    resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
                    assert resp.status_code == 503
                    assert "unavailable" in resp.json()["detail"].lower()



@pytest.mark.asyncio
async def test_no_key_routes_to_next_provider():
    import httpx
    from unittest.mock import patch

    # In production: Sarvam has NO key (ProviderUnavailable), but ElevenLabs has key and its HTTP endpoint returns 200
    with patch.object(settings, "APP_ENV", "production"), patch.object(settings, "ALLOW_EXTERNAL_TTS", True):
        with patch.object(settings, "SARVAM_API_KEY", None), patch.object(settings, "ELEVENLABS_API_KEY", "el_live_key_test"):
            # Stub HTTP transport for ElevenLabs API endpoint
            def eleven_transport_handler(request: httpx.Request) -> httpx.Response:
                if "api.elevenlabs.io" in str(request.url):
                    # Verify required auth header was actually sent by ElevenLabs provider code
                    assert request.headers.get("xi-api-key") == "el_live_key_test"
                    return httpx.Response(200, content=_dummy_wav_bytes(1.0))
                return httpx.Response(404)

            stubbed_transport = httpx.MockTransport(eleven_transport_handler)

            # Patch AsyncClient in tts_providers to route through the stubbed HTTP transport
            orig_client_cls = httpx.AsyncClient

            def custom_client_factory(*args, **kwargs):
                kwargs["transport"] = stubbed_transport
                return orig_client_cls(*args, **kwargs)

            with patch("app.providers.tts_providers.httpx.AsyncClient", side_effect=custom_client_factory):
                with patch("app.providers.tts_providers.ChatterboxTTSProvider.synthesize", side_effect=httpx.HTTPError("No GPU")):
                    transport = ASGITransport(app=app)
                    async with AsyncClient(transport=transport, base_url="http://test") as client:
                        payload = {
                            "voice_id": "sarvam_default",
                            "text": "नमस्ते, दुकान खुली है",
                            "language": "hi",
                            "format": "ogg_opus"
                        }
                        resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
                        assert resp.status_code == 200
                        data = resp.json()
                        # Router skipped unconfigured Sarvam & Chatterbox and executed ElevenLabs via HTTP
                        assert data["provider"] == "elevenlabs"


def test_default_app_env_is_production():
    from app.config import Settings
    from unittest.mock import patch
    env = dict(os.environ)
    env.pop("APP_ENV", None)
    with patch.dict(os.environ, env, clear=True):
        s = Settings(_env_file=None)
        assert s.APP_ENV == "production"
        assert s.is_test is False


def test_app_refuses_to_start_in_test_with_prod_db_or_storage():
    from app.config import Settings, validate_environment_safety

    # 1. Reject prod Postgres URL when APP_ENV=test
    prod_db_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+asyncpg://admin:secret@prod-rds.amazonaws.com:5432/voice_core_test", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed DB host"):
        validate_environment_safety(prod_db_cfg)

    # 2. Reject 'postgres' compose service as DB host
    postgres_host_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+asyncpg://admin:secret@postgres:5432/voice_core_test", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed DB host: 'postgres'"):
        validate_environment_safety(postgres_host_cfg)

    # 3. Reject 'prod-test-db.example.com' (must be rejected)
    sneaky_host_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+asyncpg://admin:secret@prod-test-db.example.com:5432/voice_core_test", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed DB host"):
        validate_environment_safety(sneaky_host_cfg)

    # 4. Reject 'localhost.evil.com' for DB host (must be rejected)
    evil_db_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+asyncpg://admin:secret@localhost.evil.com:5432/voice_core_test", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed DB host"):
        validate_environment_safety(evil_db_cfg)

    # 5. Reject DB not ending with '_test' (e.g. 'voice_core')
    not_ending_test_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+asyncpg://admin:secret@localhost:5432/voice_core", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*must end with '_test'"):
        validate_environment_safety(not_ending_test_cfg)

    # 6. Reject 'minio' compose service as storage host
    minio_host_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///./voice_core_test.db", S3_ENDPOINT="http://minio:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed storage host: 'minio'"):
        validate_environment_safety(minio_host_cfg)

    # 7. Reject 'localhost.evil.com' for storage endpoint (must be rejected)
    evil_s3_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///./voice_core_test.db", S3_ENDPOINT="http://localhost.evil.com:9000", S3_BUCKET="test-bucket-test")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed storage host"):
        validate_environment_safety(evil_s3_cfg)

    # 8. Reject bucket not ending with '-test'
    bad_bucket_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///./voice_core_test.db", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="voiceflow-assets")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*Bucket name must end with '-test'"):
        validate_environment_safety(bad_bucket_cfg)

    # 9. Reject 'redis' compose service as Redis host
    redis_host_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///./voice_core_test.db", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test", REDIS_URL="redis://redis:6379/0")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed Redis host: 'redis'"):
        validate_environment_safety(redis_host_cfg)

    # 10. Reject SQLite database not ending with '_test' or '_test.db'
    bad_sqlite_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///./prod_database.db", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="test-bucket-test", REDIS_URL="redis://localhost:6379/0")
    with pytest.raises(RuntimeError, match="SAFETY GUARD.*SQLite database 'prod_database.db'"):
        validate_environment_safety(bad_sqlite_cfg)

    # 11. Allow valid test configuration (localhost, postgres-test, redis-test, bucket ending with -test)
    safe_test_cfg = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="sqlite+aiosqlite:///./voice_core_test.db", S3_ENDPOINT="http://localhost:9000", S3_BUCKET="assets-test", REDIS_URL="redis://localhost:6379/0")
    validate_environment_safety(safe_test_cfg)


VALID_PROD_OVERRIDES = {
    "APP_ENV": "production",
    "VOICE_CORE_API_KEY": "prod_secure_random_api_key_32_characters_long_val!",
    "DATABASE_URL": "postgresql+asyncpg://voiceflow:voiceflow@postgres:5432/voice_core",
    "REDIS_URL": "redis://redis:6379/0",
    "S3_ENDPOINT": "http://minio:9000",
    "S3_ACCESS_KEY": "prod_access_key_1234",
    "S3_SECRET_KEY": "prod_secret_key_5678",
    "S3_BUCKET": "voiceflow-production-assets",
    "STT_MODEL_SIZE": "small",
    "STT_DEVICE": "cuda"
}


@pytest.mark.asyncio
async def test_app_lifespan_startup_fails_with_invalid_test_db():
    from app.main import app
    from unittest.mock import patch

    with patch.object(settings, "APP_ENV", "test"), patch.object(settings, "DATABASE_URL", "postgresql+asyncpg://u:p@prod-db.example.com:5432/voice_core"):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*disallowed DB host"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_missing_api_key():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, VOICE_CORE_API_KEY="")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*without VOICE_CORE_API_KEY"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_default_repo_api_key():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, VOICE_CORE_API_KEY="vc_test_secret_key_12345678901234567890")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*default repo test API key"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_short_api_key():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, VOICE_CORE_API_KEY="short_insecure_key")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*insecure API key"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_sqlite_database():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, DATABASE_URL="sqlite+aiosqlite:///./prod.db")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*SQLite database"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_test_database_name():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, DATABASE_URL="postgresql+asyncpg://u:p@pg:5432/voice_core_test")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*test database name"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_missing_s3_credentials():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, S3_ACCESS_KEY="", S3_SECRET_KEY="")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*without S3 credentials"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_minioadmin_s3_credentials():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, S3_ACCESS_KEY="minioadmin", S3_SECRET_KEY="minioadmin")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*'minioadmin'"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_test_bucket_name():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, S3_BUCKET="my-assets-test")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*test bucket name"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_redis_test_service():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, REDIS_URL="redis://redis-test:6379/0")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*test Redis service 'redis-test'"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_missing_stt_model_size():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, STT_MODEL_SIZE="")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*without explicit STT_MODEL_SIZE"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_missing_stt_device():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, STT_DEVICE="")
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*without explicit STT_DEVICE"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_lifespan_refuses_omnivoice_preview():
    from app.main import app
    from unittest.mock import patch
    cfg = dict(VALID_PROD_OVERRIDES, ENABLE_OMNIVOICE_PREVIEW=True)
    with patch.multiple(settings, **cfg):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*ENABLE_OMNIVOICE_PREVIEW"):
            async with app.router.lifespan_context(app):
                pass


@pytest.mark.asyncio
async def test_prod_app_omits_omnivoice_routes():
    from app.main import create_app
    from unittest.mock import patch
    with patch.object(settings, "APP_ENV", "production"):
        prod_app = create_app()
        paths = {route.path for route in prod_app.routes}
        assert "/v1/omnivoice" not in paths
        assert "/v1/omnivoice/{voice_id}/preview" not in paths
        async with AsyncClient(transport=ASGITransport(app=prod_app), base_url="http://test") as client:
            resp = await client.get("/v1/omnivoice", headers=AUTH_HEADERS)
            assert resp.status_code == 404


@pytest_asyncio.fixture
async def cloned_voice_fixture():
    from app.storage.database import async_session
    from app.storage.models import Voice, VoiceConsent
    import uuid

    cloned_id = f"v_clone_fix_{uuid.uuid4().hex[:6]}"
    cst_id = f"cst_fix_{uuid.uuid4().hex[:6]}"
    async with async_session() as session:
        v = Voice(
            id=cloned_id,
            tenant_id="test_tenant_01",
            owner_id="owner_fixture",
            name="Strict Cloned Voice Fixture",
            voice_type="cloned",
            status="ready",
            provider="chatterbox_gpu",
            consent_id=cst_id
        )
        c = VoiceConsent(
            id=cst_id,
            voice_id=cloned_id,
            tenant_id="test_tenant_01",
            owner_id="owner_fixture",
            phrase_text="consent phrase fixture",
            phrase_audio_path="dummy.wav",
            audio_hash="dummyhash_fixture"
        )
        session.add(v)
        session.add(c)
        await session.commit()
    yield cloned_id


@pytest.mark.asyncio
async def test_cloned_voice_fallback_policy_and_stock_mapping(cloned_voice_fixture):
    from app.storage.database import async_session
    from app.storage.models import StockVoiceMapping
    from app.providers.tts_base import TTSResult
    from app.core.exceptions import ProviderUnavailable
    from unittest.mock import patch, AsyncMock
    import uuid

    cloned_id = cloned_voice_fixture

    # Insert a StockVoiceMapping row mapping stock_custom_voice to elevenlabs provider voice ID 'el_voice_123'
    mapping_id = f"sm_{uuid.uuid4().hex[:6]}"
    async with async_session() as session:
        stock_map = StockVoiceMapping(
            id=mapping_id,
            voice_id="stock_custom_voice",
            provider_name="elevenlabs",
            provider_voice_id="el_voice_123",
            is_active=True
        )
        session.add(stock_map)
        await session.commit()

    # 1. Cloned voice ONLY attempts provisioned provider (chatterbox_gpu). If unavailable, NEVER fall back to other providers!
    with patch("app.providers.tts_providers.ChatterboxTTSProvider.synthesize", side_effect=ProviderUnavailable("GPU worker offline")):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            payload = {"voice_id": cloned_id, "text": "Testing policy", "language": "hi"}
            resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
            # Must return 503 so caller sends a text reply!
            assert resp.status_code == 503
            assert "unavailable" in resp.json()["detail"].lower()

    # 2. Stock voice mapped to elevenlabs only routes to elevenlabs and uses routed provider_voice_id 'el_voice_123'
    with patch("app.providers.tts_providers.ElevenLabsTTSProvider.synthesize", new_callable=AsyncMock) as mock_el:
        mock_el.return_value = TTSResult(
            audio_bytes=_dummy_wav_bytes(1.0),
            format="ogg_opus",
            duration_seconds=1.0,
            provider="elevenlabs",
            latency_ms=100
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            payload = {"voice_id": "stock_custom_voice", "text": "Hello", "language": "en"}
            resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
            assert resp.status_code == 200
            assert resp.json()["provider"] == "elevenlabs"
            mock_el.assert_called_once()
            # Assert the routed provider_voice_id 'el_voice_123' was actually passed to the provider
            called_config = mock_el.call_args[0][0]
            assert called_config.voice_id == "el_voice_123"


@pytest.mark.asyncio
async def test_circuit_breaker_full_recovery_lifecycle_through_router():
    import httpx
    from unittest.mock import patch
    from app.providers.tts_base import TTSConfig
    from app.providers.tts_router import TTSRouter

    router = TTSRouter()
    breaker = router.breakers[router.sarvam.name]
    breaker.reset_timeout_sec = 10.0
    cfg = TTSConfig(voice_id="sarvam_default", text="test timeout", language="hi")

    # 1. Trip breaker from CLOSED -> OPEN using real adapter raising httpx.ConnectTimeout through router
    with patch.object(settings, "SARVAM_API_KEY", "real_key_for_timeout"), patch.object(settings, "ALLOW_EXTERNAL_TTS", True):
        with patch("app.providers.tts_providers.httpx.AsyncClient.post", side_effect=httpx.ConnectTimeout("Connect timeout")):
            for _ in range(3):
                try:
                    await router.route_synthesis(cfg, allowed_providers=[router.sarvam.name])
                except Exception:
                    pass

            assert breaker.state == "OPEN"
            assert breaker.can_attempt() is False

        # 2. Before timeout: router skips provider due to OPEN breaker
        with patch("app.providers.tts_providers.httpx.AsyncClient.post", side_effect=httpx.ConnectTimeout("Timeout")):
            try:
                await router.route_synthesis(cfg, allowed_providers=[router.sarvam.name])
            except Exception:
                pass
            assert breaker.state == "OPEN"

        # 3. After timeout window: transitions to HALF_OPEN (probing)
        import time
        breaker.last_failure_time = time.time() - 15.0
        assert breaker.can_attempt() is True
        assert breaker.state == "HALF_OPEN"

        # 4a. If probe fails: transitions back to OPEN
        with patch("app.providers.tts_providers.httpx.AsyncClient.post", side_effect=httpx.ConnectTimeout("Timeout")):
            try:
                await router.route_synthesis(cfg, allowed_providers=[router.sarvam.name])
            except Exception:
                pass
            assert breaker.state == "OPEN"

        # 4b. Advance past cooldown again, probe succeeds -> transitions to CLOSED
        breaker.last_failure_time = time.time() - 15.0
        assert breaker.can_attempt() is True
        assert breaker.state == "HALF_OPEN"

        # Patch successful response for probe
        def ok_handler(request: httpx.Request) -> httpx.Response:
            import base64
            import json
            payload = {"audios": [base64.b64encode(_dummy_wav_bytes(1.0)).decode()]}
            return httpx.Response(200, text=json.dumps(payload))

        orig_client = httpx.AsyncClient

        def probe_ok_factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(ok_handler)
            return orig_client(*args, **kwargs)

        with patch("app.providers.tts_providers.httpx.AsyncClient", side_effect=probe_ok_factory):
            res = await router.route_synthesis(cfg, allowed_providers=[router.sarvam.name])
            assert breaker.state == "CLOSED"
            assert breaker.failure_count == 0



@pytest.mark.asyncio
async def test_circuit_breaker_tripped_by_runtime_errors_not_missing_keys():
    from app.providers.tts_base import TTSConfig
    from app.providers.tts_router import TTSRouter
    from app.core.exceptions import ProviderUnavailable
    from unittest.mock import patch, AsyncMock
    import httpx

    router = TTSRouter()
    cfg = TTSConfig(voice_id="test_voice", text="test text", language="hi")

    # Case 1: Provider raises ProviderUnavailable (missing key) -> breaker is NOT tripped
    breaker = router.breakers[router.sarvam.name]
    breaker.record_success()  # Ensure initial clean state
    assert breaker.failure_count == 0
    assert breaker.state == "CLOSED"

    with patch.object(router.sarvam, "synthesize", side_effect=ProviderUnavailable("No key")):
        with patch.object(router.chatterbox, "synthesize", side_effect=ProviderUnavailable("No GPU")):
            with patch.object(router.elevenlabs, "synthesize", side_effect=ProviderUnavailable("No key")):
                try:
                    await router.route_synthesis(cfg)
                except Exception:
                    pass
                # ProviderUnavailable should NOT increment failure count
                assert breaker.failure_count == 0
                assert breaker.state == "CLOSED"

    # Case 2: Provider raises runtime errors (5xx / Timeout) -> breaker counts failure and trips to OPEN after threshold
    breaker.record_success()
    assert breaker.failure_count == 0

    with patch.object(router.sarvam, "synthesize", side_effect=httpx.ConnectTimeout("Connection timed out")):
        for i in range(1, 4):
            try:
                await router.route_synthesis(cfg)
            except Exception:
                pass
            assert breaker.failure_count == i

        # After 3 failures (threshold = 3), breaker must be TRIPPED to OPEN
        assert breaker.state == "OPEN"
        assert breaker.can_attempt() is False


@pytest.mark.asyncio
async def test_voice_creation_and_deletion_failure_paths():
    transport = ASGITransport(app=app)
    sample_wav = _dummy_wav_bytes(duration_sec=5.0)
    consent_wav = _dummy_wav_bytes(duration_sec=5.0)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Invalid consent JSON -> 400
        files = {
            "sample_audio": ("sample.wav", sample_wav, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav, "audio/wav"),
        }
        resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data={"owner_id": "o1", "consent_json": "invalid-json"})
        assert resp.status_code == 400
        assert "valid json" in resp.json()["detail"].lower()

        # 2. Empty phrase text -> 400
        files = {
            "sample_audio": ("sample.wav", sample_wav, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav, "audio/wav"),
        }
        resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data={"owner_id": "o1", "consent_json": json.dumps({"text": "   "})})
        assert resp.status_code == 400
        assert "phrase is mandatory" in resp.json()["detail"].lower()

        # 3. Sample audio too short (< 8000 bytes) -> 422
        short_audio = b"RIFF" + b"\x00" * 100
        files = {
            "sample_audio": ("sample.wav", short_audio, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav, "audio/wav"),
        }
        resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data={"owner_id": "o1", "consent_json": json.dumps({"text": "consent"})})
        assert resp.status_code == 422
        assert "too short" in resp.json()["detail"].lower()

        # 4. Consent audio too short (< 8000 bytes) -> 422
        files = {
            "sample_audio": ("sample.wav", sample_wav, "audio/wav"),
            "consent_audio": ("consent.wav", short_audio, "audio/wav"),
        }
        resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data={"owner_id": "o1", "consent_json": json.dumps({"text": "consent"})})
        assert resp.status_code == 422
        assert "too short" in resp.json()["detail"].lower()

        # 5. Delete non-existent voice ID -> 404
        resp = await client.delete("/v1/voices/non_existent_voice_999", headers=AUTH_HEADERS)
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_stt_and_tts_validation_failure_paths():
    import httpx
    from unittest.mock import patch
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. STT: neither file nor audio_url -> 400
        resp = await client.post("/v1/stt", headers=AUTH_HEADERS, data={})
        assert resp.status_code == 400
        assert "must be provided" in resp.json()["detail"].lower()

        # 2. STT: audio_url with invalid scheme (SSRF guard) -> 400
        resp = await client.post("/v1/stt", headers=AUTH_HEADERS, data={"audio_url": "ftp://example.com/audio.wav"})
        assert resp.status_code == 400
        assert "must be http or https" in resp.json()["detail"].lower()

        # 3. STT: audio_url network download failure -> 400
        with patch("app.api.v1.stt.httpx.AsyncClient.get", side_effect=httpx.ConnectError("Connection refused")):
            resp = await client.post("/v1/stt", headers=AUTH_HEADERS, data={"audio_url": "http://127.0.0.1:9999/audio.wav"})
            assert resp.status_code == 400
            assert "error downloading" in resp.json()["detail"].lower()

        # 4. STT: empty audio file -> 400
        files = {"file": ("empty.wav", b"", "audio/wav")}
        resp = await client.post("/v1/stt", headers=AUTH_HEADERS, files=files)
        assert resp.status_code == 400
        assert "empty" in resp.json()["detail"].lower()

        # 5. STT: audio payload exceeding limit -> 413
        with patch.object(settings, "STT_MAX_AUDIO_BYTES", 500):
            files = {"file": ("toolarge.wav", b"\x00" * 1000, "audio/wav")}
            resp = await client.post("/v1/stt", headers=AUTH_HEADERS, files=files)
            assert resp.status_code == 413
            assert "exceeds" in resp.json()["detail"].lower()

        # 6. TTS: empty text -> 400
        resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json={"voice_id": "sarvam_default", "text": "   ", "language": "hi"})
        assert resp.status_code == 400
        assert "cannot be empty" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_stock_voice_fallback_uses_target_provider_voice_id():
    from app.storage.database import async_session
    from app.storage.models import StockVoiceMapping
    from app.providers.tts_base import TTSResult
    from app.core.exceptions import ProviderUnavailable
    from unittest.mock import patch, AsyncMock
    import uuid

    stock_id = f"stock_fallback_{uuid.uuid4().hex[:6]}"
    sarvam_vid = "sarvam_voice_xyz"
    eleven_vid = "eleven_voice_abc"

    # Insert two mappings for the same stock voice: sarvam_bulbul and elevenlabs
    async with async_session() as session:
        m1 = StockVoiceMapping(
            id=f"sm1_{uuid.uuid4().hex[:6]}",
            voice_id=stock_id,
            provider_name="sarvam_bulbul",
            provider_voice_id=sarvam_vid,
            is_active=True
        )
        m2 = StockVoiceMapping(
            id=f"sm2_{uuid.uuid4().hex[:6]}",
            voice_id=stock_id,
            provider_name="elevenlabs",
            provider_voice_id=eleven_vid,
            is_active=True
        )
        session.add(m1)
        session.add(m2)
        await session.commit()

    # Sarvam fails with ProviderUnavailable; ElevenLabs succeeds
    with patch("app.providers.tts_providers.SarvamTTSProvider.synthesize", side_effect=ProviderUnavailable("Sarvam down")), \
         patch("app.providers.tts_providers.ElevenLabsTTSProvider.synthesize", new_callable=AsyncMock) as mock_el:

        mock_el.return_value = TTSResult(
            audio_bytes=_dummy_wav_bytes(1.0),
            format="ogg_opus",
            duration_seconds=1.0,
            provider="elevenlabs",
            latency_ms=120
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json={"voice_id": stock_id, "text": "Testing fallback", "language": "hi"})
            assert resp.status_code == 200
            assert resp.json()["provider"] == "elevenlabs"
            mock_el.assert_called_once()
            called_config = mock_el.call_args[0][0]
            # Crucial assertion: ElevenLabs receives its own mapped voice id, NEVER Sarvam's!
            assert called_config.voice_id == eleven_vid


@pytest.mark.asyncio
async def test_stock_voice_mismatch_skips_provider_without_mapping():
    from app.storage.database import async_session
    from app.storage.models import StockVoiceMapping
    from app.providers.tts_base import TTSResult
    from unittest.mock import patch, AsyncMock
    import uuid

    stock_id = f"stock_mismatch_{uuid.uuid4().hex[:6]}"
    eleven_vid = "eleven_voice_mismatch_target"

    # Mapping row has 'sarvam' which does NOT match provider.name 'sarvam_bulbul'
    # Mapping row for 'elevenlabs' matches provider.name 'elevenlabs'
    async with async_session() as session:
        m1 = StockVoiceMapping(
            id=f"sm_mismatch_{uuid.uuid4().hex[:6]}",
            voice_id=stock_id,
            provider_name="sarvam",  # Mismatch: does NOT match provider.name 'sarvam_bulbul'
            provider_voice_id="sarvam_voice_unmatched",
            is_active=True
        )
        m2 = StockVoiceMapping(
            id=f"sm_match_{uuid.uuid4().hex[:6]}",
            voice_id=stock_id,
            provider_name="elevenlabs",
            provider_voice_id=eleven_vid,
            is_active=True
        )
        session.add(m1)
        session.add(m2)
        await session.commit()

    with patch("app.providers.tts_providers.SarvamTTSProvider.synthesize", new_callable=AsyncMock) as mock_sarvam, \
         patch("app.providers.tts_providers.ElevenLabsTTSProvider.synthesize", new_callable=AsyncMock) as mock_el:

        mock_el.return_value = TTSResult(
            audio_bytes=_dummy_wav_bytes(1.0),
            format="ogg_opus",
            duration_seconds=1.0,
            provider="elevenlabs",
            latency_ms=95
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/v1/tts",
                headers=AUTH_HEADERS,
                json={"voice_id": stock_id, "text": "Testing provider name mismatch", "language": "hi"}
            )
            assert resp.status_code == 200
            assert resp.json()["provider"] == "elevenlabs"
            # Crucial assertion: Sarvam was SKIPPED due to name mismatch and never called with stock_id
            mock_sarvam.assert_not_called()
            mock_el.assert_called_once()
            assert mock_el.call_args[0][0].voice_id == eleven_vid


@pytest.mark.asyncio
async def test_unknown_voice_id_returns_404():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": "non_existent_unregistered_voice", "text": "Testing unknown", "language": "hi"}
        )
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()


def test_audio_ffmpeg_failure_paths():
    from app.core.audio import convert_to_wav_16k_mono

    # 1. Zero-length input -> raises ValueError
    with pytest.raises(ValueError, match="zero bytes"):
        convert_to_wav_16k_mono(b"")

    # 2. Corrupt/invalid non-audio bytes -> raises RuntimeError
    with pytest.raises(RuntimeError, match="ffmpeg conversion failed"):
        convert_to_wav_16k_mono(b"this_is_not_an_audio_file_garbage_bytes_12345")


def test_audio_ffmpeg_unsupported_codec_fails():
    from app.core.audio import convert_to_wav_16k_mono

    # Header claiming unsupported/corrupted format tag 0xFFFF
    unsupported_codec_bytes = b"RIFF\x28\x00\x00\x00WAVEfmt \x10\x00\x00\x00\xff\xff\x01\x00\x44\xac\x00\x00\x88\x58\x01\x00\x02\x00\x10\x00data\x04\x00\x00\x00\x00\x00\x00\x00"
    with pytest.raises(RuntimeError, match="ffmpeg conversion failed"):
        convert_to_wav_16k_mono(unsupported_codec_bytes)


@pytest.mark.skip(reason="Pending human ground-truth fixture recordings (NOT VERIFIED)")
@pytest.mark.slow
@pytest.mark.asyncio
async def test_real_faster_whisper_tiny_code_path():
    from app.providers.stt_whisper import FasterWhisperSTTProvider
    from app.core.audio import convert_to_wav_16k_mono

    # Provider's own loader _get_model() is tested: DO NOT inject _model by hand
    provider = FasterWhisperSTTProvider(model_size="tiny", device="cpu")
    clip_path = "tests/data/WEB-01268C20.mp3"
    if not os.path.exists(clip_path):
        pytest.skip("Customer test audio clip purged from repository")
    with open(clip_path, "rb") as f:
        clip_bytes = f.read()
    wav_bytes = convert_to_wav_16k_mono(clip_bytes)

    # Invokes provider._get_model() -> loads WhisperModel and transcribes real audio
    res = await provider.transcribe(wav_bytes, language="en")
    assert res is not None
    assert res.provider == "faster-whisper"
    assert res.is_mock is False
    assert len(res.text.strip()) > 0
    assert res.latency_ms > 0


@pytest.mark.asyncio
async def test_production_lifespan_against_postgres():
    import uuid
    import asyncio
    import asyncpg
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
    from alembic.config import Config
    from alembic import command
    from unittest.mock import patch
    import app.storage.database as db_mod
    from app.main import app

    from urllib.parse import urlparse, urlunparse
    parsed_db = urlparse(settings.DATABASE_URL or "")
    base_sync_netloc = parsed_db.netloc
    fresh_db_name = f"voice_core_fresh_{uuid.uuid4().hex[:8]}"
    admin_conn_str = urlunparse(("postgresql", base_sync_netloc, "/postgres", "", "", ""))
    conn = await asyncpg.connect(admin_conn_str)
    try:
        await conn.execute(f'CREATE DATABASE "{fresh_db_name}";')
    finally:
        await conn.close()

    fresh_sync_url = urlunparse(("postgresql", base_sync_netloc, f"/{fresh_db_name}", "", "", ""))
    fresh_async_url = urlunparse(("postgresql+asyncpg", base_sync_netloc, f"/{fresh_db_name}", "", "", ""))

    # Run alembic upgrade head against fresh DB in a separate thread so asyncio.run in env.py works
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("custom_db_url", fresh_sync_url)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    # Build fresh async engine and sessionmaker from fresh DB URL
    fresh_engine = create_async_engine(fresh_async_url, echo=False)
    fresh_sessionmaker = async_sessionmaker(fresh_engine, expire_on_commit=False, class_=AsyncSession)

    prod_patches = {
        "APP_ENV": "production",
        "VOICE_CORE_API_KEY": "prod_secure_random_api_key_32_characters_long_val!",
        "DATABASE_URL": fresh_async_url,
        "REDIS_URL": "redis://redis:6379/0",
        "S3_ENDPOINT": "http://minio:9000",
        "S3_ACCESS_KEY": "prod_access_key_1234",
        "S3_SECRET_KEY": "prod_secret_key_5678",
        "S3_BUCKET": "voiceflow-production-assets",
        "STT_MODEL_SIZE": "small",
        "STT_DEVICE": "cuda"
    }

    with patch.multiple(settings, **prod_patches), \
         patch.object(db_mod, "engine", fresh_engine), \
         patch.object(db_mod, "async_session", fresh_sessionmaker):
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.get("/health")
                assert resp.status_code == 200
                data = resp.json()
                assert data["status"] == "UP"
                assert data["database"] == "connected"
                assert data["app_env"] == "production"

    await fresh_engine.dispose()
    conn2 = await asyncpg.connect(admin_conn_str)
    try:
        await conn2.execute(f'DROP DATABASE "{fresh_db_name}";')
    finally:
        await conn2.close()


@pytest.mark.asyncio
async def test_health_returns_503_when_database_is_down():
    from unittest.mock import patch
    import app.storage.database as db_mod
    from app.main import app

    class FailingSessionContext:
        async def __aenter__(self):
            raise ConnectionRefusedError("Database connection refused")
        async def __aexit__(self, exc_type, exc, tb):
            pass

    with patch.object(db_mod, "async_session", return_value=FailingSessionContext()):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/health")
            assert resp.status_code == 503
            data = resp.json()
            assert data["status"] == "DOWN"
            assert data["database"] == "unhealthy"


@pytest.mark.asyncio
async def test_voice_purge_failure_returns_purge_pending():
    from app.main import app
    from unittest.mock import patch

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        consent_payload = {"text": "Consent phrase test for purge retry"}
        form_data = {
            "owner_id": "owner_purge_fail_test",
            "name": "Purge Retry Voice",
            "consent_json": json.dumps(consent_payload),
        }
        files = {
            "sample_audio": ("sample.wav", _dummy_wav_bytes(6.0), "audio/wav"),
            "consent_audio": ("consent.wav", _dummy_wav_bytes(6.0), "audio/wav"),
        }
        create_resp = await client.post("/v1/voices", headers=AUTH_HEADERS, data=form_data, files=files)
        assert create_resp.status_code == 200
        vid = create_resp.json()["voice_id"]

        with patch("app.api.v1.voices.delete_audio_file", return_value=False):
            del_resp = await client.delete(f"/v1/voices/{vid}", headers=AUTH_HEADERS)
            assert del_resp.status_code == 200
            del_data = del_resp.json()
            assert del_data["status"] == "purge_pending"


def test_alembic_upgrade_and_check_no_drift(tmp_path):
    from alembic.config import Config
    from alembic import command
    test_db = tmp_path / "alembic_drift_test.db"
    test_url = f"sqlite+aiosqlite:///{test_db}"
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("custom_db_url", test_url)
    alembic_cfg.set_main_option("sqlalchemy.url", test_url)
    command.upgrade(alembic_cfg, "head")
    command.check(alembic_cfg)


@pytest.mark.asyncio
async def test_two_tenant_isolation_and_cross_tenant_rejection(monkeypatch):
    """W2 Proof: Two-tenant isolation test.
    Tenant A creates voice & audio; Tenant B attempts cross-tenant list, synth, audio fetch,
    and delete, all returning 404 or 403. Client-supplied X-Tenant-ID header is ignored.
    """
    from app.api.v1 import tts as tts_api
    from app.main import app
    from app.storage.database import async_session
    from app.storage.models import TenantApiKey
    from app.core.auth import hash_api_key

    monkeypatch.setattr(tts_api.tts_router, "sarvam", _FakeTTSProvider("sarvam_bulbul"))

    token_a = "secret_api_key_tenant_alpha_12345"
    token_b = "secret_api_key_tenant_beta_67890"

    # Seed hashed API keys for Tenant A and Tenant B
    async with async_session() as session:
        key_a = TenantApiKey(
            id="key_tenant_a",
            tenant_id="tenant_alpha",
            key_hash=hash_api_key(token_a),
            name="Tenant Alpha Key",
            is_active=True
        )
        key_b = TenantApiKey(
            id="key_tenant_b",
            tenant_id="tenant_beta",
            key_hash=hash_api_key(token_b),
            name="Tenant Beta Key",
            is_active=True
        )
        session.add(key_a)
        session.add(key_b)
        await session.commit()

    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Tenant A creates a cloned voice
        consent_payload = {"text": "Consent phrase for Tenant A voice clone"}
        form_data = {
            "owner_id": "owner_alpha",
            "name": "Alpha Voice",
            "consent_json": json.dumps(consent_payload),
        }
        files = {
            "sample_audio": ("sample_a.wav", _dummy_wav_bytes(6.0), "audio/wav"),
            "consent_audio": ("consent_a.wav", _dummy_wav_bytes(6.0), "audio/wav"),
        }
        res_create = await client.post("/v1/voices", headers=headers_a, data=form_data, files=files)
        assert res_create.status_code == 200, res_create.text
        voice_a_id = res_create.json()["voice_id"]

        # 2. List voices scoping:
        # Tenant A sees voice_a_id
        res_list_a = await client.get("/v1/voices", headers=headers_a)
        assert res_list_a.status_code == 200
        assert any(v["voice_id"] == voice_a_id for v in res_list_a.json()["voices"])

        # Tenant B does NOT see voice_a_id
        res_list_b = await client.get("/v1/voices", headers=headers_b)
        assert res_list_b.status_code == 200
        assert not any(v["voice_id"] == voice_a_id for v in res_list_b.json()["voices"])

        # Spoofing X-Tenant-ID as tenant_alpha while using token_b is strictly IGNORED
        res_list_b_spoof = await client.get("/v1/voices", headers={**headers_b, "X-Tenant-ID": "tenant_alpha"})
        assert res_list_b_spoof.status_code == 200
        assert not any(v["voice_id"] == voice_a_id for v in res_list_b_spoof.json()["voices"])

        # 3. Cross-tenant synthesis rejection: Tenant B tries to synthesize using Tenant A's cloned voice
        res_synth_b = await client.post(
            "/v1/tts",
            headers=headers_b,
            json={"voice_id": voice_a_id, "text": "Namaste cross tenant test"}
        )
        assert res_synth_b.status_code == 404
        assert "not found" in res_synth_b.json()["detail"].lower()

        # 4. Audio fetch isolation:
        # Tenant A generates TTS with stock voice
        res_synth_a = await client.post(
            "/v1/tts",
            headers=headers_a,
            json={"voice_id": "sarvam_default", "text": "Namaste tenant alpha audio asset test"}
        )
        assert res_synth_a.status_code == 200
        audio_url_a = res_synth_a.json()["audio_url"]
        assert audio_url_a.startswith("/v1/audio/")

        # Tenant A fetches own audio: returns 200 OK
        res_audio_a = await client.get(audio_url_a, headers=headers_a)
        assert res_audio_a.status_code == 200
        assert len(res_audio_a.content) > 0

        # Tenant B tries to fetch Tenant A's audio asset: returns 404 Not Found (tenant scoped)
        res_audio_b = await client.get(audio_url_a, headers=headers_b)
        assert res_audio_b.status_code == 404

        # Path traversal rejection on /v1/audio/
        res_traversal1 = await client.get("/v1/audio/.._secret.wav", headers=headers_a)
        assert res_traversal1.status_code == 400
        assert "path traversal" in res_traversal1.json()["detail"].lower()

        res_traversal2 = await client.get("/v1/audio/subdir/secret.wav", headers=headers_a)
        assert res_traversal2.status_code == 400
        assert "path traversal" in res_traversal2.json()["detail"].lower()

        # 5. Cross-tenant deletion rejection:
        # Tenant B attempts to delete Tenant A's voice -> 404
        res_del_b = await client.delete(f"/v1/voices/{voice_a_id}", headers=headers_b)
        assert res_del_b.status_code == 404

        # Tenant A deletes own voice -> 200 OK
        res_del_a = await client.delete(f"/v1/voices/{voice_a_id}", headers=headers_a)
        assert res_del_a.status_code == 200
        assert res_del_a.json()["status"] in ("purged", "purge_pending")


@pytest.mark.asyncio
async def test_tenant_key_rotation_and_revocation():
    """W2 Proof: Tenant key rotation, listing, and revocation lifecycle.
    Revoked keys return 401 Unauthorized immediately.
    """
    from app.main import app
    from app.storage.database import async_session
    from app.storage.models import TenantApiKey
    from app.core.auth import hash_api_key

    root_token = "root_token_tenant_gamma_11111"
    async with async_session() as session:
        key_root = TenantApiKey(
            id="key_root_gamma",
            tenant_id="tenant_gamma",
            key_hash=hash_api_key(root_token),
            name="Gamma Primary Key",
            is_active=True
        )
        session.add(key_root)
        await session.commit()

    headers_gamma = {"Authorization": f"Bearer {root_token}"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Rotate / create new key for tenant_gamma
        res_new_key = await client.post(
            "/v1/tenants/keys",
            headers=headers_gamma,
            json={"name": "Gamma Secondary Key"}
        )
        assert res_new_key.status_code == 200
        key_data = res_new_key.json()
        assert key_data["tenant_id"] == "tenant_gamma"
        new_key_id = key_data["id"]
        new_token = key_data["api_key"]
        assert new_token.startswith("vk_")

        # 2. Authenticate using new token
        headers_new = {"Authorization": f"Bearer {new_token}"}
        res_list = await client.get("/v1/voices", headers=headers_new)
        assert res_list.status_code == 200

        # 3. List keys for tenant
        res_keys = await client.get("/v1/tenants/keys", headers=headers_new)
        assert res_keys.status_code == 200
        key_ids = [k["id"] for k in res_keys.json()["keys"]]
        assert new_key_id in key_ids

        # 4. Revoke new key
        res_revoke = await client.post(f"/v1/tenants/keys/{new_key_id}/revoke", headers=headers_gamma)
        assert res_revoke.status_code == 200
        assert res_revoke.json()["status"] == "revoked"

        # 5. Authenticate with revoked key -> 401 UNAUTHORIZED
        res_revoked_call = await client.get("/v1/voices", headers=headers_new)
        assert res_revoked_call.status_code == 401

        # 6. Forged key -> 401 UNAUTHORIZED
        res_forged = await client.get("/v1/voices", headers={"Authorization": "Bearer forged_token_invalid"})
        assert res_forged.status_code == 401


@pytest.mark.asyncio
async def test_production_bootstrap_cli_and_tenant_isolation_lifecycle():
    """F51 Proof: CLI-driven production tenant bootstrap path.
    1. CLI bootstraps Tenant 1, returns key once.
    2. Tenant 1 key works on protected routes and creates voice.
    3. Revoking key returns 401.
    4. CLI bootstraps Tenant 2.
    5. Tenant 2 cannot see Tenant 1's voice or synthesize with it.
    6. Tenant 2 cannot create a key for Tenant 1 (returns 403).
    """
    from app.main import app
    from app.cli import async_create_tenant
    from httpx import AsyncClient, ASGITransport
    import json

    # 1. Bootstrap Tenant 1 via CLI logic
    t1_data = await async_create_tenant(name="Acme Corp", tenant_id="tenant_acme")
    key_t1 = t1_data["api_key"]
    headers_t1 = {"Authorization": f"Bearer {key_t1}"}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 2. Key works on protected routes
        res_list = await client.get("/v1/voices", headers=headers_t1)
        assert res_list.status_code == 200

        # Tenant 1 creates a voice
        consent_payload = {"text": "Consent phrase for Acme Corp"}
        form_data = {
            "owner_id": "owner_acme",
            "name": "Acme Voice",
            "consent_json": json.dumps(consent_payload),
        }
        files = {
            "sample_audio": ("sample_acme.wav", _dummy_wav_bytes(5.0), "audio/wav"),
            "consent_audio": ("consent_acme.wav", _dummy_wav_bytes(5.0), "audio/wav"),
        }
        res_create = await client.post("/v1/voices", headers=headers_t1, data=form_data, files=files)
        assert res_create.status_code == 200
        voice_acme_id = res_create.json()["voice_id"]

        # 3. Revoke Tenant 1 key
        res_revoke = await client.post(f"/v1/tenants/keys/{t1_data['key_id']}/revoke", headers=headers_t1)
        assert res_revoke.status_code == 200

        # Revoked key immediately receives 401
        res_revoked = await client.get("/v1/voices", headers=headers_t1)
        assert res_revoked.status_code == 401

        # 4. Bootstrap Tenant 2 via CLI logic
        t2_data = await async_create_tenant(name="Beta LLC", tenant_id="tenant_beta")
        key_t2 = t2_data["api_key"]
        headers_t2 = {"Authorization": f"Bearer {key_t2}"}

        # 5. Tenant 2 cannot see Tenant 1 voices
        res_list_t2 = await client.get("/v1/voices", headers=headers_t2)
        assert res_list_t2.status_code == 200
        voices_t2 = [v["voice_id"] for v in res_list_t2.json()["voices"]]
        assert voice_acme_id not in voices_t2

        # Cross-tenant delete -> 404
        res_del = await client.delete(f"/v1/voices/{voice_acme_id}", headers=headers_t2)
        assert res_del.status_code == 404

        # Cross-tenant synthesis -> 404
        res_synth = await client.post(
            "/v1/tts",
            headers=headers_t2,
            json={"voice_id": voice_acme_id, "text": "Test"}
        )
        assert res_synth.status_code == 404

        # 6. Tenant 2 cannot provision keys for Tenant 1 -> 403 Forbidden
        res_cross_key = await client.post(
            "/v1/tenants/keys",
            headers=headers_t2,
            json={"name": "Spoofed Key", "tenant_id": "tenant_acme"}
        )
        assert res_cross_key.status_code == 403


@pytest.mark.asyncio
async def test_external_data_leak_switches_prevent_outbound_calls():
    """W3/W3b Proof: External data leak switches (F35, F60, F61).
    1. Production guard refuses to start if external switches are True without explicit acknowledgement.
    2. Real path execution tests with failing HTTP transport assert ZERO external requests when switches are False:
       - brain.transcribe_detailed: switch OFF -> zero Groq calls; local faster-whisper / voice-core route used.
       - brain._post (LLM path): switch OFF -> non-allowlisted host raises RuntimeError before network call.
       - backend voice synthesis: switch OFF -> Edge TTS and Cartesia raise RuntimeError.
       - voice-core tts_providers: switch OFF -> Sarvam and ElevenLabs raise ProviderUnavailable (outside test mode) or mock tone without HTTP.
    3. Positive controls: switch ON plus ACK -> network requests ARE attempted (and intercepted by transport).
    """
    import sys
    from pathlib import Path
    backend_dir = str(Path(__file__).resolve().parent.parent.parent / "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    from app.main import app
    from unittest.mock import patch
    import httpx

    # 1. Production safety guard refuses to start if external switches are True without ACK
    cfg_leak = dict(VALID_PROD_OVERRIDES, ALLOW_EXTERNAL_STT=True, ALLOW_EXTERNAL_DATA_LEAK_ACK=False)
    with patch.multiple(settings, **cfg_leak):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*external data transmission enabled"):
            async with app.router.lifespan_context(app):
                pass

    cfg_leak_llm = dict(VALID_PROD_OVERRIDES, ALLOW_EXTERNAL_LLM=True, ALLOW_EXTERNAL_DATA_LEAK_ACK=False)
    with patch.multiple(settings, **cfg_leak_llm):
        with pytest.raises(RuntimeError, match="SAFETY GUARD.*external data transmission enabled"):
            async with app.router.lifespan_context(app):
                pass

    outbound_requests = []

    def failing_send(request: httpx.Request, *args, **kwargs):
        outbound_requests.append(str(request.url))
        raise RuntimeError(f"OUTBOUND CALL ATTEMPTED TO: {request.url}")

    # 2. Real path execution tests with failing HTTP transport assert ZERO external requests when switches are False
    # If backend module is available in python path, test backend real paths; otherwise test voice-core providers
    try:
        import brain
        import voice
        has_backend = True
    except ImportError:
        has_backend = False

    if has_backend:
        # 2a. Real path: brain.transcribe_detailed with ALLOW_EXTERNAL_STT=False
        with patch.object(brain, "ALLOW_EXTERNAL_STT", False), \
             patch.object(brain, "check_audio_loudness", return_value=(True, "ok")), \
             patch.object(httpx.AsyncClient, "send", side_effect=failing_send):
            # Transcribe should use local STT or voice-core, never Groq
            with patch.object(brain, "_local_stt_available", return_value=True), \
                 patch.object(brain, "_transcribe_local", return_value="namaste test"):
                text, status, reason = await brain.transcribe_detailed(_dummy_wav_bytes(1.0))
                assert text == "namaste test"
                assert status == "valid"
                assert "local" in reason
                # Assert zero Groq outbound requests
                groq_requests = [r for r in outbound_requests if "api.groq.com" in r]
                assert len(groq_requests) == 0

        # 2b. Real path: brain._post (LLM path) with ALLOW_EXTERNAL_LLM=False
        outbound_requests.clear()
        with patch.object(brain, "ALLOW_EXTERNAL_LLM", False):
            async with httpx.AsyncClient(transport=httpx.MockTransport(failing_send)) as client:
                with pytest.raises(RuntimeError, match="External LLM host 'api.groq.com' disabled by policy"):
                    await brain._post(client, "https://api.groq.com/openai/v1/chat/completions", json={})
                assert len(outbound_requests) == 0

                with pytest.raises(RuntimeError, match="External LLM host 'api.openai.com' disabled by policy"):
                    await brain._post(client, "https://api.openai.com/v1/chat/completions", json={})
                assert len(outbound_requests) == 0

                with pytest.raises(RuntimeError, match="External LLM host 'openrouter.ai' disabled by policy"):
                    await brain._post(client, "https://openrouter.ai/api/v1/chat/completions", json={})
                assert len(outbound_requests) == 0

        # 2c. Real path: backend voice TTS with ALLOW_EXTERNAL_TTS=False
        with patch.object(voice, "ALLOW_EXTERNAL_TTS", False):
            with pytest.raises(RuntimeError, match="External TTS disabled by policy"):
                await voice._edge_speak("Hello world test voice", "hi-IN-SwaraNeural", "hi")
            with patch.object(voice.db, "get_setting", return_value=None):
                with pytest.raises(RuntimeError, match="External TTS disabled by policy"):
                    await voice.synthesize("Hello world test voice", language="hi", as_voice="hi-IN-SwaraNeural")

    # 2d. Real path: voice-core TTS providers with ALLOW_EXTERNAL_TTS=False
    from app.providers.tts_providers import SarvamTTSProvider, ElevenLabsTTSProvider
    from app.providers.tts_base import TTSConfig
    from app.core.exceptions import ProviderUnavailable
    sarvam = SarvamTTSProvider()
    eleven = ElevenLabsTTSProvider()
    cfg = TTSConfig(text="Namaste", voice_id="v_test", language="hi")
    with patch.object(settings, "ALLOW_EXTERNAL_TTS", False), \
         patch.object(settings, "APP_ENV", "production"):
        with pytest.raises(ProviderUnavailable, match="External TTS disabled by policy"):
            await sarvam.synthesize(cfg)
        with pytest.raises(ProviderUnavailable, match="External TTS disabled by policy"):
            await eleven.synthesize(cfg)

    # 3. Positive control: switch ON plus ACK -> outbound request IS attempted
    if has_backend:
        outbound_requests.clear()
        with patch.object(brain, "ALLOW_EXTERNAL_LLM", True), \
             patch.object(httpx.AsyncClient, "send", side_effect=failing_send):
            async with httpx.AsyncClient() as client:
                with pytest.raises(RuntimeError, match="OUTBOUND CALL ATTEMPTED TO: https://api.groq.com"):
                    await brain._post(client, "https://api.groq.com/openai/v1/chat/completions", json={})
                assert len(outbound_requests) == 1
                assert "api.groq.com" in outbound_requests[0]


@pytest.mark.asyncio
async def test_stock_voice_mapping_validation_fails_on_unknown_provider():
    """W3b Proof (F10/F38): Derives REGISTERED_TTS_PROVIDERS from TTSRouter and fails fast on unknown provider."""
    from app.storage.database import validate_stock_mappings, get_registered_tts_providers, async_session
    from app.storage.models import StockVoiceMapping

    registered = get_registered_tts_providers()
    assert "sarvam_bulbul" in registered
    assert "chatterbox_gpu" in registered
    assert "elevenlabs" in registered

    # Insert an unknown provider mapping and verify validate_stock_mappings raises ValueError
    async with async_session() as session:
        bad_m = StockVoiceMapping(
            id="sm_test_unknown_provider",
            voice_id="unknown_voice_id",
            provider_name="unregistered_provider_xyz",
            provider_voice_id="xyz_123",
            is_active=True
        )
        session.add(bad_m)
        await session.commit()

    try:
        with pytest.raises(ValueError, match="is not in registered providers"):
            await validate_stock_mappings()
    finally:
        # Cleanup
        async with async_session() as session:
            from sqlalchemy import delete
            await session.execute(delete(StockVoiceMapping).where(StockVoiceMapping.id == "sm_test_unknown_provider"))
            await session.commit()


@pytest.mark.asyncio
async def test_production_mode_tenant_isolation_without_test_fallback():
    """W3b Proof (F69): Tenant isolation in production mode (APP_ENV=production) without test-key fallback."""
    import uuid
    from app.main import app
    from app.cli import async_create_tenant
    from httpx import AsyncClient, ASGITransport
    from unittest.mock import patch

    unique_id = uuid.uuid4().hex[:8]
    with patch.object(settings, "APP_ENV", "production"):
        # Create tenant via real CLI logic
        t_data = await async_create_tenant(name=f"Strict Prod Tenant {unique_id}", tenant_id=f"tenant_prod_{unique_id}")
        real_key = t_data["api_key"]
        headers = {"Authorization": f"Bearer {real_key}"}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Valid real tenant key succeeds
            res = await client.get("/v1/voices", headers=headers)
            assert res.status_code == 200

            # 2. Test fallback key (unhashed or non-provisioned arbitrary key) MUST fail with 401 in production mode
            res_bad = await client.get("/v1/voices", headers={"Authorization": "Bearer vc_unprovisioned_dummy_test_key_12345"})
            assert res_bad.status_code == 401


@pytest.mark.asyncio
async def test_consent_verified_and_wer_score_require_trusted_service(monkeypatch):
    """Only trusted VoiceGuru backend service identity may supply consent_verified or wer_score."""
    from unittest.mock import patch

    monkeypatch.setattr(settings, "VOICEFLOW_SERVICE_TOKEN", "vf_trusted_service_tok_32chars_00")
    sample_wav = _dummy_wav_bytes(1.0)
    consent_wav = _dummy_wav_bytes(1.0)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        files = {
            "sample_audio": ("sample.wav", sample_wav, "audio/wav"),
            "consent_audio": ("consent.wav", consent_wav, "audio/wav"),
        }

        # 1. Valid tenant API key WITHOUT X-VoiceFlow-Service-Token setting consent_verified=true -> 403
        r_no_svc = await client.post(
            "/v1/voices",
            headers=AUTH_HEADERS,
            files=files,
            data={
                "owner_id": "attacker_1",
                "name": "Forged Consent",
                "consent_json": json.dumps({"text": "यह मेरी आवाज़ है", "consent_verified": True}),
            },
        )
        assert r_no_svc.status_code == 403

        # 2. Valid tenant API key with WRONG X-VoiceFlow-Service-Token setting wer_score -> 403
        r_bad_svc = await client.post(
            "/v1/voices",
            headers={**AUTH_HEADERS, "X-VoiceFlow-Service-Token": "wrong-service-token"},
            files=files,
            data={
                "owner_id": "attacker_2",
                "name": "Forged WER",
                "consent_json": json.dumps({"text": "यह मेरी आवाज़ है", "wer_score": 0.01}),
            },
        )
        assert r_bad_svc.status_code == 403

        # 3. Direct indicvoice enrollment without service identity -> 403
        r_indic_untrusted = await client.post(
            "/v1/voices",
            headers=AUTH_HEADERS,
            files=files,
            data={
                "owner_id": "attacker_3",
                "name": "Untrusted Indic",
                "provider": "indicvoice",
                "consent_json": json.dumps({"text": "यह मेरी आवाज़ है"}),
            },
        )
        assert r_indic_untrusted.status_code == 403

        # 4. Trusted backend service identity IS allowed to set consent_verified & wer_score + inspect GET/provider-call
        svc_headers = {**AUTH_HEADERS, "X-VoiceFlow-Service-Token": "vf_trusted_service_tok_32chars_00"}
        r_ok = await client.post(
            "/v1/voices",
            headers=svc_headers,
            files=files,
            data={
                "owner_id": "owner_trusted",
                "name": "Trusted Indic",
                "provider": "indicvoice",
                "consent_json": json.dumps({"text": "यह मेरी आवाज़ है", "consent_verified": True, "wer_score": 0.02}),
            },
        )
        assert r_ok.status_code == 200
        vid = r_ok.json()["voice_id"]

        # GET /v1/voices/{id} & POST /v1/voices/{id}/provider-call enforce tenant auth & cross-tenant 403
        assert (await client.get(f"/v1/voices/{vid}")).status_code == 401
        r_get = await client.get(f"/v1/voices/{vid}", headers=AUTH_HEADERS)
        assert r_get.status_code == 200
        assert r_get.json()["consent_active"] is True

        r_pc = await client.post(
            f"/v1/voices/{vid}/provider-call",
            headers=AUTH_HEADERS,
            json={"call_type": "tts", "provider_name": "indicvoice", "latency_ms": 120, "input_units": 12, "success": True},
        )
        assert r_pc.status_code == 200
        assert r_pc.json()["recorded"] is True

        # Cross-tenant caller on GET & provider-call -> 403
        from app.cli import async_create_tenant
        other_t = await async_create_tenant(name="Other Tenant", tenant_id="other_tenant_neg")
        other_hdrs = {"Authorization": f"Bearer {other_t['api_key']}"}
        assert (await client.get(f"/v1/voices/{vid}", headers=other_hdrs)).status_code == 403
        assert (await client.post(
            f"/v1/voices/{vid}/provider-call",
            headers=other_hdrs,
            json={"call_type": "tts", "provider_name": "indicvoice", "latency_ms": 10, "input_units": 5, "success": True},
        )).status_code == 403

        # Revoke/delete cleans up and flips consent_active to False
        assert (await client.delete(f"/v1/voices/{vid}", headers=AUTH_HEADERS)).status_code == 200
        r_after = await client.get(f"/v1/voices/{vid}", headers=AUTH_HEADERS)
        assert r_after.status_code == 200
        assert r_after.json()["consent_active"] is False









