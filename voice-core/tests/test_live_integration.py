import os
import re
import time
import pytest
import pytest_asyncio
from pathlib import Path
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.config import settings

RUN_LIVE = os.getenv("RUN_LIVE_TESTS", "0") == "1"
skip_unless_live = pytest.mark.skipif(
    not RUN_LIVE,
    reason="Live integration tests skipped unless RUN_LIVE_TESTS=1 environment variable is set."
)

OUTPUT_DIR = Path("/app/tests/outputs") if Path("/app").exists() else Path(__file__).parent / "outputs"
DATA_DIR = Path("/app/tests/data") if Path("/app").exists() else Path(__file__).parent / "data"

AUTH_HEADERS = {
    "Authorization": f"Bearer {settings.VOICE_CORE_API_KEY}",
    "X-Tenant-ID": "live_test_tenant",
}


def compute_wer(reference: str, hypothesis: str) -> float:
    """Calculates Word Error Rate (WER) using Levenshtein distance over words."""
    ref_words = re.sub(r"[^\w\s]", "", reference.strip().lower()).split()
    hyp_words = re.sub(r"[^\w\s]", "", hypothesis.strip().lower()).split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0

    d = [[0] * (len(hyp_words) + 1) for _ in range(len(ref_words) + 1)]
    for i in range(len(ref_words) + 1):
        d[i][0] = i
    for j in range(len(hyp_words) + 1):
        d[0][j] = j
    for i in range(1, len(ref_words) + 1):
        for j in range(1, len(hyp_words) + 1):
            if ref_words[i - 1] == hyp_words[j - 1]:
                d[i][j] = d[i - 1][j - 1]
            else:
                d[i][j] = min(
                    d[i - 1][j] + 1,      # deletion
                    d[i][j - 1] + 1,      # insertion
                    d[i - 1][j - 1] + 1   # substitution
                )
    return round(d[len(ref_words)][len(hyp_words)] / len(ref_words), 4)


@pytest.fixture(scope="session", autouse=True)
def setup_output_dir():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_faster_whisper_mounted_weights():
    """Live STT benchmark through voice-core /v1/stt on repo recordings with ground truth."""
    if not RUN_LIVE:
        pytest.skip("RUN_LIVE_TESTS not enabled")

    # Verify faster-whisper weights or model
    try:
        import faster_whisper
    except ImportError:
        pytest.skip("faster_whisper package not installed in environment")

    audio_files = list(DATA_DIR.glob("*.mp3"))
    if not audio_files:
        pytest.skip("No test audio files found in tests/data")

    print(f"\n================ LIVE STT BENCHMARK ({len(audio_files)} files) ================")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for audio_path in audio_files:
            txt_path = audio_path.with_suffix(".txt")
            if not txt_path.exists():
                continue
            ground_truth = txt_path.read_text(encoding="utf-8").strip()

            t0 = time.perf_counter()
            with open(audio_path, "rb") as f:
                audio_bytes = f.read()

            files = {"file": (audio_path.name, audio_bytes, "audio/mpeg")}
            data = {"language": "hi"}

            t_send = time.perf_counter()
            resp = await client.post("/v1/stt", headers=AUTH_HEADERS, files=files, data=data)
            total_latency_ms = int((time.perf_counter() - t0) * 1000)

            assert resp.status_code == 200
            res_data = resp.json()
            hypothesis = res_data.get("text", "")
            first_byte_ms = res_data.get("latency_ms", total_latency_ms)

            wer = compute_wer(ground_truth, hypothesis)

            print(f"File: {audio_path.name}")
            print(f"  Ground Truth : {ground_truth}")
            print(f"  Hypothesis   : {hypothesis}")
            print(f"  WER          : {wer * 100:.1f}%")
            print(f"  First-Byte   : {first_byte_ms}ms")
            print(f"  Total Latency: {total_latency_ms}ms")
            print("----------------------------------------------------------------")


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_sarvam_tts():
    """Live Sarvam Bulbul TTS synthesis with real API subscription key."""
    if not RUN_LIVE:
        pytest.skip("RUN_LIVE_TESTS not enabled")

    sarvam_key = os.getenv("SARVAM_API_KEY")
    if not sarvam_key:
        pytest.skip("SARVAM_API_KEY environment variable not set")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "SARVAM_API_KEY", sarvam_key)
        mp.setattr(settings, "APP_ENV", "production")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            payload = {
                "voice_id": "sarvam_default",
                "text": "नमस्ते, वॉइसफ़्लो एआई में आपका स्वागत है।",
                "language": "hi",
                "format": "ogg_opus"
            }

            t0 = time.perf_counter()
            resp = await client.post("/v1/tts", headers=AUTH_HEADERS, json=payload)
            total_latency_ms = int((time.perf_counter() - t0) * 1000)

            assert resp.status_code == 200
            data = resp.json()
            assert data["provider"] == "sarvam_bulbul"

            # Download audio and store for listening
            audio_url = data["audio_url"]
            audio_resp = await client.get(audio_url, headers=AUTH_HEADERS)
            assert audio_resp.status_code == 200

            out_file = OUTPUT_DIR / "sarvam_live_output.ogg"
            out_file.write_bytes(audio_resp.content)

            print(f"\n================ LIVE SARVAM TTS BENCHMARK ================")
            print(f"  Total Latency   : {total_latency_ms}ms")
            print(f"  Reported Latency: {data.get('latency_ms')}ms")
            print(f"  Duration        : {data.get('duration_seconds')}s")
            print(f"  Audio Output    : {out_file} ({len(audio_resp.content)} bytes)")
            print("============================================================")


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_chatterbox_gpu():
    """Live Chatterbox on GPU with reference audio clip."""
    if not RUN_LIVE:
        pytest.skip("RUN_LIVE_TESTS not enabled")

    try:
        import torch
        if not torch.cuda.is_available():
            pytest.skip("CUDA device not available (requires docker --gpus all)")
    except ImportError:
        pytest.skip("torch with CUDA support not installed")

    # Measure GPU memory before and after
    torch.cuda.reset_peak_memory_stats()
    mem_before_mb = torch.cuda.memory_allocated() / (1024 * 1024)

    # Use first reference clip from tests/data
    ref_clips = list(DATA_DIR.glob("*.mp3")) + list(DATA_DIR.glob("*.wav"))
    if not ref_clips:
        pytest.skip("No reference audio clip available in tests/data")
    ref_clip = ref_clips[0]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Clone voice with reference clip
        with open(ref_clip, "rb") as f:
            ref_bytes = f.read()

        import json
        files = {
            "sample_audio": ("ref.wav", ref_bytes, "audio/wav"),
            "consent_audio": ("consent.wav", ref_bytes, "audio/wav"),
        }
        form_data = {
            "owner_id": "owner_live_gpu",
            "name": "Live GPU Voice",
            "consent_json": json.dumps({"text": "Consent phrase for GPU testing"}),
        }
        create_resp = await client.post("/v1/voices", headers=AUTH_HEADERS, files=files, data=form_data)
        assert create_resp.status_code == 200
        voice_id = create_resp.json()["voice_id"]

        # Synthesize via Chatterbox GPU
        t0 = time.perf_counter()
        synth_resp = await client.post(
            "/v1/tts",
            headers=AUTH_HEADERS,
            json={"voice_id": voice_id, "text": "दुकान आज शाम तक खुली रहेगी।", "language": "hi"}
        )
        total_latency_ms = int((time.perf_counter() - t0) * 1000)

        assert synth_resp.status_code == 200
        data = synth_resp.json()

        mem_peak_mb = torch.cuda.max_memory_allocated() / (1024 * 1024)

        # Save output audio
        audio_url = data["audio_url"]
        audio_resp = await client.get(audio_url, headers=AUTH_HEADERS)
        out_file = OUTPUT_DIR / "chatterbox_gpu_output.ogg"
        out_file.write_bytes(audio_resp.content)

        print(f"\n================ LIVE CHATTERBOX GPU BENCHMARK ================")
        print(f"  Device Name     : {torch.cuda.get_device_name(0)}")
        print(f"  Total Latency   : {total_latency_ms}ms")
        print(f"  GPU Memory Peak : {mem_peak_mb:.1f} MB (Baseline: {mem_before_mb:.1f} MB)")
        print(f"  Audio Output    : {out_file} ({len(audio_resp.content)} bytes)")
        print("================================================================")

