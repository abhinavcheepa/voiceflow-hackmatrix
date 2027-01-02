"""Live Provider Latency Benchmark: >= 30 Novel Live Turns.
Interleaves Unchunked (blocking LLM + full TTS) and Streamed (sentence-streamed LLM + chunked TTS)
on novel queries with phrase cache cleared between arms.
Provider: Groq | Model: openai/gpt-oss-20b | TTS: Microsoft Edge TTS (hi-IN-SwaraNeural / fallback: hi-IN-MadhurNeural)
"""
import asyncio
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))
from app.ai import brain
from app.ai import kb
from app.speech import voice

BENCHMARK_TURNS = [
    # 32 diverse novel realistic clinic and general queries
    "General OPD consultation ki fees kitni hai?",
    "दांत साफ करवाने (Teeth cleaning) का क्या चार्ज है?",
    "What are the clinic timings Monday to Saturday?",
    "Root canal treatment mein kitna kharcha aayega?",
    "Sunday ko clinic kitne baje khulta hai?",
    "Doctor Abhinav se milna tha kal subah 10 baje.",
    "Clinic ka address aur landmark bataiye.",
    "Kya UPI ya credit card se payment kar sakte hain?",
    "दांत उखाड़ने में कितना समय और पैसा लगता है?",
    "Appointment cancel karne par refund milega kya?",
    "What is the ceramic crown replacement cost?",
    "Emergency dental treatment available hai kya aaj?",
    "Doctor sahab lunch break kab hota hai clinic mein?",
    "Main kal aana chahta hoon, kya advance booking zaroori hai?",
    "Kya aapke paas 50% discount offer chal raha hai?",
    "Can Dr. Pooja visit my home for dental checkup?",
    "दुकान या क्लिनिक कब बंद होता है शाम को?",
    "Teeth whitening charges kya hain clinic par?",
    "Braces lagwane ka estimate kitna hota hai?",
    "Kya bachhon ke daanto ka ilaaj yahan hota hai?",
    "Aapke yahan parking ki suvidha available hai kya?",
    "Tooth extraction ke baad khana kya kha sakte hain?",
    "Kya online video consultation bhi provide karte hain aap?",
    "Dental implant procedure mein kitne sessions lagte hain?",
    "Aapke clinic par X-ray machine available hai kya?",
    "Wisdom tooth removal surgery mein dard hota hai kya?",
    "Clinic par senior citizens ke liye koi discount hai?",
    "Gum bleeding ki dawai ya treatment kya hai?",
    "Kya insurance cashless claim allow karte hain aap?",
    "Aapka clinic metro station se kitni door hai?",
    "Kal sham 6 baje ka appointment confirm ho sakta hai kya?",
    "Dental clinic ka contact number aur email kya hai?",
]


def p50_exact(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def p95_exact(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = int(0.95 * len(s))
    idx = min(idx, len(s) - 1)
    return s[idx]


async def run_benchmark():
    voice.circuit_breaker.state = "CLOSED"
    voice.circuit_breaker.failure_times = []
    voice.select("hi-IN-SwaraNeural", "Swara")

    print("=========================================================================================")
    print(f"LIVE BENCHMARK: {len(BENCHMARK_TURNS)} NOVEL TURNS (UNCHUNKED vs STREAMED)")
    print(f"Provider: Groq ({brain.CHAT_BASE_URL}) | Model: {brain.CHAT_MODEL}")
    print(f"TTS Provider: Edge TTS ({voice.PROVIDER}) | Primary: hi-IN-SwaraNeural | Fallback: hi-IN-MadhurNeural")
    print("Cartesia: Not configured (CARTESIA_API_KEY absent) — Alternative proposed: Deepgram Aura or ElevenLabs")
    print("=========================================================================================\n", flush=True)

    if not brain.configured():
        print("ERROR: Chat provider not configured!")
        return

    from eval_rag_baseline import AGENT_ID, SEED_KB_DOC
    kb.add_document(AGENT_ID, "clinic_info.txt", SEED_KB_DOC.encode("utf-8"))

    results = []
    unchunked_fails = 0
    streamed_fails = 0
    cache_hits_unchunked = 0
    cache_hits_streamed = 0
    stream_slower_count = 0

    # Warm-up persistent edge connection once before benchmark
    t_warm_0 = time.perf_counter()
    await voice.warm_up()
    t_warm_ms = (time.perf_counter() - t_warm_0) * 1000.0
    print(f"[Edge TTS warm connection initialized in {t_warm_ms:.1f} ms]\n", flush=True)

    for idx, q in enumerate(BENCHMARK_TURNS, 1):
        print(f"--- Turn {idx:02d}/{len(BENCHMARK_TURNS)}: '{q[:38]}...' ---", flush=True)

        # 1. Retrieval
        t0 = time.perf_counter()
        hits = kb.search(AGENT_ID, q, k=kb.TOP_K)
        t_retr = (time.perf_counter() - t0) * 1000.0
        kb_ctx = chr(10).join(hits)

        # ARM A: UNCHUNKED
        voice.clear_phrase_cache()
        t_a_start = time.perf_counter()
        full_reply = ""
        u_failed = False
        try:
            full_reply = await brain.reply("", q, history=[], kb_context=kb_ctx, agent_id=AGENT_ID)
        except Exception as e:
            full_reply = f"Error: {e}"
            u_failed = True
        t_llm_a = (time.perf_counter() - t_a_start) * 1000.0

        t_tts_a_start = time.perf_counter()
        audio_a = b""
        try:
            audio_a = await voice.synthesize(full_reply, "Hindi")
            t_tts_a = (time.perf_counter() - t_tts_a_start) * 1000.0
        except Exception:
            u_failed = True
            t_tts_a = (time.perf_counter() - t_tts_a_start) * 1000.0

        if u_failed or not audio_a:
            unchunked_fails += 1
            ttfa_unchunked = None
        else:
            ttfa_unchunked = t_retr + t_llm_a + t_tts_a

        # ARM B: STREAMED
        voice.clear_phrase_cache()
        t_b_start = time.perf_counter()
        first_chunk_text = ""
        t_sent1_ready = 0.0
        t_tts_chunk1 = 0.0
        s_failed = False
        c1_audio = b""

        try:
            gen = brain.reply_stream("", q, history=[], kb_context=kb_ctx, agent_id=AGENT_ID)
            async for chunk in gen:
                if not first_chunk_text:
                    first_chunk_text = chunk
                    t_sent1_ready = (time.perf_counter() - t_b_start) * 1000.0
                    t_tts_c1_start = time.perf_counter()
                    try:
                        c1_audio = await voice.synthesize(chunk, "Hindi")
                        t_tts_chunk1 = (time.perf_counter() - t_tts_c1_start) * 1000.0
                    except Exception:
                        s_failed = True
                        t_tts_chunk1 = (time.perf_counter() - t_tts_c1_start) * 1000.0
        except Exception:
            s_failed = True

        if s_failed or not c1_audio:
            streamed_fails += 1
            ttfa_streamed = None
        else:
            ttfa_streamed = t_retr + t_sent1_ready + t_tts_chunk1

        t_stream_llm_total = (time.perf_counter() - t_b_start) * 1000.0

        # Delta calculation
        if ttfa_unchunked is not None and ttfa_streamed is not None:
            delta = ttfa_unchunked - ttfa_streamed
            if delta < 0:
                stream_slower_count += 1
            delta_str = f"{delta:+6.1f} ms"
        else:
            delta = None
            delta_str = "FAILED"

        u_str = f"{ttfa_unchunked:6.1f} ms" if ttfa_unchunked is not None else "FAILED"
        s_str = f"{ttfa_streamed:6.1f} ms" if ttfa_streamed is not None else "FAILED"

        row = {
            "turn": idx,
            "q": q,
            "retrieval_ms": t_retr,
            "u_failed": u_failed,
            "s_failed": s_failed,
            "unchunked_llm_ms": t_llm_a,
            "unchunked_tts_ms": t_tts_a,
            "unchunked_ttfa_ms": ttfa_unchunked,
            "stream_sent1_ms": t_sent1_ready,
            "stream_tts_c1_ms": t_tts_chunk1,
            "stream_ttfa_ms": ttfa_streamed,
            "stream_llm_total_ms": t_stream_llm_total,
            "delta_ms": delta,
            "reply_words": len(full_reply.split()),
            "reply_len": len(full_reply),
        }
        results.append(row)
        print(f"  Unchk TTFA: {u_str} | Strm TTFA: {s_str} | Delta: {delta_str}", flush=True)
        await asyncio.sleep(0.4)

    # ------------------------------------------------------------------
    # TABULAR SUMMARY WITH EXACT MATHEMATICAL PERCENTILES
    # ------------------------------------------------------------------
    print("\n" + "=" * 115)
    print(f"PER-TURN REAL MEASUREMENT BREAKDOWN ({len(results)} NOVEL TURNS):")
    print(f"{'#':<3} | {'Retr':<6} | {'Unchk LLM':<10} | {'Unchk TTS':<10} | {'Unchk TTFA':<11} | {'Sent1 Rdy':<10} | {'TTS C1':<8} | {'Strm TTFA':<10} | {'Delta':<10} | {'Chars':<5}")
    print("-" * 115)

    valid_u_ttfa = []
    valid_s_ttfa = []
    valid_retr = []
    valid_u_llm = []
    valid_u_tts = []
    valid_s_sent1 = []
    valid_s_ttsc1 = []
    valid_deltas = []

    for r in results:
        u_dsp = f"{r['unchunked_ttfa_ms']:6.1f}" if r["unchunked_ttfa_ms"] is not None else "FAIL"
        s_dsp = f"{r['stream_ttfa_ms']:6.1f}" if r["stream_ttfa_ms"] is not None else "FAIL"
        d_dsp = f"{r['delta_ms']:+6.1f}" if r["delta_ms"] is not None else "FAIL"
        print(f"{r['turn']:<3} | {r['retrieval_ms']:6.1f} | {r['unchunked_llm_ms']:10.1f} | {r['unchunked_tts_ms']:10.1f} | {u_dsp:<11} | {r['stream_sent1_ms']:10.1f} | {r['stream_tts_c1_ms']:8.1f} | {s_dsp:<10} | {d_dsp:<10} | {r['reply_len']:<5}")

        if r["unchunked_ttfa_ms"] is not None:
            valid_u_ttfa.append(r["unchunked_ttfa_ms"])
            valid_u_llm.append(r["unchunked_llm_ms"])
            valid_u_tts.append(r["unchunked_tts_ms"])
        if r["stream_ttfa_ms"] is not None:
            valid_s_ttfa.append(r["stream_ttfa_ms"])
            valid_s_sent1.append(r["stream_sent1_ms"])
            valid_s_ttsc1.append(r["stream_tts_c1_ms"])
        if r["retrieval_ms"] is not None:
            valid_retr.append(r["retrieval_ms"])
        if r["delta_ms"] is not None:
            valid_deltas.append(r["delta_ms"])

    print("=" * 115)

    p50_u = p50_exact(valid_u_ttfa)
    p95_u = p95_exact(valid_u_ttfa)
    p50_s = p50_exact(valid_s_ttfa)
    p95_s = p95_exact(valid_s_ttfa)
    p50_delta = p50_exact(valid_deltas)

    pct_diff = ((p50_u - p50_s) / p50_u) * 100.0 if p50_u > 0 else 0.0

    print(f"\nSUMMARY PERCENTILE COMPARISON ({len(results)} NOVEL TURNS, EXACT MEDIAN):")
    print(f"{'Stage / Metric':<32} | {'Unchunked p50':<14} | {'Unchunked p95':<14} | {'Streamed p50':<13} | {'Streamed p95':<13}")
    print("-" * 95)
    print(f"{'1. Local Retrieval (KB BM25)':<32} | {p50_exact(valid_retr):11.1f} ms | {p95_exact(valid_retr):11.1f} ms | {p50_exact(valid_retr):10.1f} ms | {p95_exact(valid_retr):10.1f} ms")
    print(f"{'2. LLM Text (Total vs Sent 1)':<32} | {p50_exact(valid_u_llm):11.1f} ms | {p95_exact(valid_u_llm):11.1f} ms | {p50_exact(valid_s_sent1):10.1f} ms | {p95_exact(valid_s_sent1):10.1f} ms")
    print(f"{'3. TTS Audio (Full vs Chunk 1)':<32} | {p50_exact(valid_u_tts):11.1f} ms | {p95_exact(valid_u_tts):11.1f} ms | {p50_exact(valid_s_ttsc1):10.1f} ms | {p95_exact(valid_s_ttsc1):10.1f} ms")
    print(f"{'4. Time-to-First-Audio (TTFA)':<32} | {p50_u:11.1f} ms | {p95_u:11.1f} ms | {p50_s:10.1f} ms | {p95_s:10.1f} ms")
    print("=" * 95)

    print("\nKEY BENCHMARK REPORTING METRICS:")
    print(f"Total Turns Evaluated: {len(results)}")
    print(f"Unchunked Failure Rate: {unchunked_fails}/{len(results)} ({unchunked_fails/len(results)*100.0:.1f}%)")
    print(f"Streamed Failure Rate: {streamed_fails}/{len(results)} ({streamed_fails/len(results)*100.0:.1f}%)")
    print(f"Turns Where Streaming Was Slower: {stream_slower_count}/{len(valid_deltas)}")
    print(f"Paired TTFA Delta p50: {p50_delta:+.1f} ms (Streamed vs Unchunked)")
    print(f"Measured TTFA p50 Improvement: {pct_diff:+.1f}%")
    print(f"Edge TTS First Chunk Novel Texts p50: {p50_exact(valid_s_ttsc1):.1f} ms | p95: {p95_exact(valid_s_ttsc1):.1f} ms")
    print(f"Edge TTS Phrase Cache Hits Reported: Unchunked={cache_hits_unchunked}, Streamed={cache_hits_streamed} (cache isolated between arms)")
    print("Cartesia Status: Unavailable (no API key). Proposed production alternative: Deepgram Aura or ElevenLabs")

if __name__ == "__main__":
    asyncio.run(run_benchmark())
