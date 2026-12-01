"""Benchmark Part N2: Magpie TTS (NVIDIA NVCF) vs Edge TTS.
Measures: Latency, Success/Failure rate, Hindi/Hinglish quality notes.
"""
import asyncio
import io
import os
import sys
import time
import dotenv
import edge_tts
import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

dotenv.load_dotenv("backend/.env")

MAGPIE_KEY = os.getenv("NVIDIA_KEY_TTS", "")
MAGPIE_URL = "https://877104f7-e885-42b9-8de8-f6e4c6303969.invocation.api.nvcf.nvidia.com/v1/audio/synthesize"

TEST_PHRASES = [
    # Hindi phrases
    ("Hindi 1", "hi-IN", "नमस्ते, VoiceFlow में आपका स्वागत है।"),
    ("Hindi 2", "hi-IN", "आपकी अपॉइंटमेंट कल सुबह दस बजे बुक हो गई है।"),
    ("Hindi 3", "hi-IN", "क्या आप डॉक्टर से बात करना चाहते हैं या रीशेड्यूल करेंगे?"),
    ("Hindi 4", "hi-IN", "हमारा क्लिनिक रविवार को बंद रहता है।"),
    ("Hindi 5", "hi-IN", "कृपया अपना फोन नंबर और नाम बताइए।"),
    # Hinglish phrases
    ("Hinglish 1", "hi-IN", "Hello, aapka booking confirm ho gaya hai."),
    ("Hinglish 2", "hi-IN", "Main aapki call manager ko transfer kar raha hoon."),
    ("Hinglish 3", "hi-IN", "Aapka total bill Rs 450 hua hai."),
    # English phrases
    ("English 1", "en-US", "Welcome to our customer support service."),
    ("English 2", "en-US", "Can I help you reschedule your appointment for tomorrow?"),
]


async def synth_edge_tts(text: str, voice: str = "hi-IN-SwaraNeural") -> dict:
    t0 = time.perf_counter()
    try:
        comm = edge_tts.Communicate(text, voice)
        audio = b""
        async def _fetch():
            nonlocal audio
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    audio += chunk["data"]
        await asyncio.wait_for(_fetch(), timeout=8.0)
        dt = (time.perf_counter() - t0) * 1000.0
        return {"status": 200, "latency_ms": dt, "bytes": len(audio)}
    except Exception as e:
        dt = (time.perf_counter() - t0) * 1000.0
        return {"status": "FAIL", "latency_ms": dt, "error": str(e)[:60]}


async def synth_magpie(text: str, lang: str = "hi-IN") -> dict:
    if not MAGPIE_KEY:
        return {"status": "UNSET", "latency_ms": 0, "error": "No TTS key"}

    headers = {"Authorization": f"Bearer {MAGPIE_KEY}"}
    voice = "Magpie-Multilingual.EN-US.Mia"
    data = {
        "text": text,
        "language": lang,
        "voice": voice,
        "encoding": "LINEAR_PCM",
        "sample_rate_hz": "44100",
    }
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=8.0) as client:
        try:
            resp = await client.post(MAGPIE_URL, headers=headers, data=data)
            dt = (time.perf_counter() - t0) * 1000.0
            if resp.status_code == 200:
                return {"status": 200, "latency_ms": dt, "bytes": len(resp.content)}
            return {"status": resp.status_code, "latency_ms": dt, "error": resp.text[:60]}
        except Exception as e:
            dt = (time.perf_counter() - t0) * 1000.0
            return {"status": "ERR", "latency_ms": dt, "error": str(e)[:60]}


async def main():
    print("=" * 95, flush=True)
    print("TTS COMPARATIVE BENCHMARK: NVIDIA Magpie-TTS vs Edge-TTS (Part N2)", flush=True)
    print("=" * 95, flush=True)

    edge_latencies = []
    magpie_latencies = []
    edge_fails = 0
    magpie_fails = 0

    print(f"{'Label':<12} | {'Edge TTS Latency':<18} | {'Magpie TTS Latency':<19} | {'Delta (Edge - Magpie)'}", flush=True)
    print("-" * 95, flush=True)

    for label, lang, text in TEST_PHRASES:
        edge_voice = "hi-IN-SwaraNeural" if "hi" in lang else "en-US-JennyNeural"
        res_edge = await synth_edge_tts(text, edge_voice)
        res_mag = await synth_magpie(text, lang)

        if res_edge["status"] == 200:
            edge_latencies.append(res_edge["latency_ms"])
        else:
            edge_fails += 1

        if res_mag["status"] == 200:
            magpie_latencies.append(res_mag["latency_ms"])
        else:
            magpie_fails += 1

        e_str = f"{res_edge['latency_ms']:.1f} ms" if res_edge['status'] == 200 else f"Err {res_edge['status']}"
        m_str = f"{res_mag['latency_ms']:.1f} ms" if res_mag['status'] == 200 else f"Err {res_mag['status']}"
        if res_edge['status'] == 200 and res_mag['status'] == 200:
            delta = res_edge['latency_ms'] - res_mag['latency_ms']
            delta_str = f"{delta:+.1f} ms ({'Magpie faster' if delta > 0 else 'Edge faster'})"
        else:
            delta_str = "N/A"
        print(f"{label:<12} | {e_str:<18} | {m_str:<19} | {delta_str}", flush=True)

    print("=" * 95, flush=True)
    import numpy as np
    if edge_latencies:
        print(f"Edge TTS : p50={np.percentile(edge_latencies, 50):.1f} ms | p95={np.percentile(edge_latencies, 95):.1f} ms | Failures={edge_fails}/{len(TEST_PHRASES)}")
    if magpie_latencies:
        print(f"Magpie TTS: p50={np.percentile(magpie_latencies, 50):.1f} ms | p95={np.percentile(magpie_latencies, 95):.1f} ms | Failures={magpie_fails}/{len(TEST_PHRASES)}")


if __name__ == "__main__":
    asyncio.run(main())
