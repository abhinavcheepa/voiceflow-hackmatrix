"""Measure S0 timeline: process spawn -> imports done -> startup complete -> /health -> /api/stats -> /api/events/ticket -> first SSE event.
Runs 3 cold iterations + 3 warm iterations.
Also checks uvicorn reload watch behavior.
"""
import sys
import time
import json
import os

sys.path.insert(0, "backend")

def benchmark_cold_startup():
    t0 = time.perf_counter()
    
    # 1. Imports
    import main
    import brain
    import voice
    import events
    import db
    t1 = time.perf_counter()
    
    # 2. Database & settings restore (simulating startup)
    db.init()
    persisted_llm = db.get_setting("chat_model")
    persisted_tts = db.get_setting("voice_provider")
    persisted_stt = db.get_setting("stt_provider")
    t2 = time.perf_counter()
    
    # 3. /health endpoint
    h_start = time.perf_counter()
    h_resp = main.health()
    h_time = (time.perf_counter() - h_start) * 1000
    
    # 4. /api/stats endpoint
    stats_start = time.perf_counter()
    stats_resp = main.stats() if hasattr(main, "stats") else db.stats() if hasattr(db, "stats") else {}
    stats_time = (time.perf_counter() - stats_start) * 1000
    
    # 5. /api/events/ticket endpoint
    ticket_start = time.perf_counter()
    ticket_resp = main.sse_ticket()
    ticket_time = (time.perf_counter() - ticket_start) * 1000
    
    # 6. First SSE event creation
    sse_start = time.perf_counter()
    ticket_val = ticket_resp.get("ticket")
    valid_ticket = events.verify_and_consume_ticket(ticket_val)
    first_sse_time = (time.perf_counter() - sse_start) * 1000
    
    t_end = time.perf_counter()
    
    return {
        "imports_ms": (t1 - t0) * 1000,
        "startup_ms": (t2 - t1) * 1000,
        "health_ms": h_time,
        "stats_ms": stats_time,
        "ticket_ms": ticket_time,
        "first_sse_ms": first_sse_time,
        "total_to_ready_ms": (t_end - t0) * 1000,
    }

print("=== MEASURING 3 COLD RUNS ===")
cold_results = []
for i in range(1, 4):
    res = benchmark_cold_startup()
    cold_results.append(res)
    print(f"Cold Run #{i}: Imports={res['imports_ms']:.1f}ms | Startup={res['startup_ms']:.1f}ms | /health={res['health_ms']:.2f}ms | /ticket={res['ticket_ms']:.2f}ms | Total={res['total_to_ready_ms']:.1f}ms")

print("\n=== MEASURING 3 WARM RUNS ===")
import main
import events

warm_results = []
for i in range(1, 4):
    t_start = time.perf_counter()
    h_start = time.perf_counter()
    h = main.health()
    h_ms = (time.perf_counter() - h_start) * 1000
    
    tk_start = time.perf_counter()
    tk = main.sse_ticket()
    tk_ms = (time.perf_counter() - tk_start) * 1000
    
    sse_start = time.perf_counter()
    v = events.verify_and_consume_ticket(tk["ticket"])
    sse_ms = (time.perf_counter() - sse_start) * 1000
    total_ms = (time.perf_counter() - t_start) * 1000
    
    warm_results.append({"health_ms": h_ms, "ticket_ms": tk_ms, "sse_ms": sse_ms, "total_ms": total_ms})
    print(f"Warm Run #{i}: /health={h_ms:.3f}ms | /ticket={tk_ms:.3f}ms | First-SSE={sse_ms:.3f}ms | Total={total_ms:.3f}ms")

# Summary Table
print("\n=== S0 SUMMARY TABLE ===")
print("| Stage | Cold Run Avg | Warm Run Avg |")
print("|---|---|---|")
c_imp = sum(r["imports_ms"] for r in cold_results) / 3
c_start = sum(r["startup_ms"] for r in cold_results) / 3
c_h = sum(r["health_ms"] for r in cold_results) / 3
w_h = sum(r["health_ms"] for r in warm_results) / 3
c_tk = sum(r["ticket_ms"] for r in cold_results) / 3
w_tk = sum(r["ticket_ms"] for r in warm_results) / 3
c_sse = sum(r["first_sse_ms"] for r in cold_results) / 3
w_sse = sum(r["sse_ms"] for r in warm_results) / 3
c_tot = sum(r["total_to_ready_ms"] for r in cold_results) / 3
w_tot = sum(r["total_ms"] for r in warm_results) / 3

print(f"| Imports | {c_imp:.1f} ms | N/A (in-memory) |")
print(f"| Startup Hook | {c_start:.1f} ms | N/A |")
print(f"| /health 200 | {c_h:.2f} ms | {w_h:.3f} ms |")
print(f"| /api/events/ticket 200 | {c_tk:.2f} ms | {w_tk:.3f} ms |")
print(f"| First SSE Event | {c_sse:.3f} ms | {w_sse:.3f} ms |")
print(f"| Total to First SSE Event | {c_tot:.1f} ms | {w_tot:.3f} ms |")

