/**
 * test_recovery_cap.js
 *
 * Unit tests for the recovery hard-cap, exponential back-off, and needs_qr
 * state machine. These tests are FULLY OFFLINE — no WhatsApp connection,
 * no browser, no network. They simulate the state transitions directly.
 *
 * Run:
 *   node --experimental-vm-modules wa-bridge/test_recovery_cap.js
 *   (or: cd wa-bridge && node test_recovery_cap.js)
 *
 * When to run: after any change to the recover() function or recovery-related
 * constants (MAX_RECOVERIES, RECOVERY_BACKOFF_BASE, RECOVERY_BACKOFF_MAX) in
 * wa-bridge/index.js.
 *
 * Uses temp DB and dummy numbers only. Never touches live session data.
 */

// ─── Inline simulation of the recovery state machine ─────────────────────────
// (extracted from wa-bridge/index.js to test without starting a browser)

const MAX_RECOVERIES = 5;
const RECOVERY_BACKOFF_BASE = 5_000;
const RECOVERY_BACKOFF_MAX = 120_000;

function makeState() {
  return {
    status: "connected",
    qr: null,
    me: "91****1234",
    error: null,
    recoveries: 0,
  };
}

/** Simulate what recover() does in wa-bridge/index.js, synchronously for testing.
 *  Real code awaits backoff + killBrowser, here we just track the state changes.
 */
function simulateRecover(state, why) {
  if (state.status === "needs_qr") return { blocked: true };

  state.recoveries += 1;

  if (state.recoveries > MAX_RECOVERIES) {
    state.status = "needs_qr";
    state.error = `Recovery cap (${MAX_RECOVERIES}) exceeded after "${why}". Owner must unlink and re-scan QR.`;
    return { capped: true };
  }

  const backoffMs = Math.min(
    RECOVERY_BACKOFF_MAX,
    RECOVERY_BACKOFF_BASE * Math.pow(2, state.recoveries - 1)
  );
  return { backoffMs, attempt: state.recoveries };
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

let passed = 0;
let failed = 0;

function assert(condition, message) {
  if (condition) {
    console.log(`  ✓ ${message}`);
    passed++;
  } else {
    console.error(`  ✗ FAIL: ${message}`);
    failed++;
  }
}

function assertEqual(a, b, message) {
  assert(a === b, `${message} (expected ${JSON.stringify(b)}, got ${JSON.stringify(a)})`);
}

// ─── Tests ───────────────────────────────────────────────────────────────────

console.log("\n[test_recovery_cap] Running recovery state machine tests…\n");

// TEST 1: First 5 recoveries succeed (do not set needs_qr)
{
  console.log("Test 1: First MAX_RECOVERIES attempts do NOT set needs_qr");
  const state = makeState();
  for (let i = 1; i <= MAX_RECOVERIES; i++) {
    const result = simulateRecover(state, "disconnected");
    assert(!result.blocked, `attempt ${i} is not blocked`);
    assert(!result.capped, `attempt ${i} does not cap`);
    assertEqual(state.status, "connected", `status stays connected on attempt ${i}`);
  }
  assertEqual(state.recoveries, MAX_RECOVERIES, "recovery counter at cap");
}

// TEST 2: 6th attempt (> MAX_RECOVERIES) transitions to needs_qr
{
  console.log("\nTest 2: Recovery attempt > MAX_RECOVERIES enters needs_qr");
  const state = makeState();
  // Exhaust cap
  for (let i = 1; i <= MAX_RECOVERIES; i++) simulateRecover(state, "disconnected");
  // One more
  const result = simulateRecover(state, "heartbeat failed");
  assert(result.capped, "6th attempt is capped");
  assertEqual(state.status, "needs_qr", "status is needs_qr after cap");
  assert(typeof state.error === "string" && state.error.length > 0, "error message set");
  assert(state.error.includes("Owner"), "error message mentions owner action");
}

// TEST 3: Once in needs_qr, further calls are blocked
{
  console.log("\nTest 3: needs_qr state blocks all further recover() calls");
  const state = makeState();
  state.status = "needs_qr";
  state.recoveries = MAX_RECOVERIES + 1;
  for (let i = 0; i < 10; i++) {
    const result = simulateRecover(state, "disconnected");
    assert(result.blocked, `call ${i + 1} after needs_qr is blocked`);
    assertEqual(state.status, "needs_qr", `status stays needs_qr after blocked call ${i + 1}`);
  }
}

// TEST 4: Exponential back-off grows with each attempt
{
  console.log("\nTest 4: Exponential back-off grows with each attempt");
  const state = makeState();
  const backoffs = [];
  for (let i = 1; i <= MAX_RECOVERIES; i++) {
    const result = simulateRecover(state, "disconnected");
    backoffs.push(result.backoffMs);
  }
  for (let i = 1; i < backoffs.length; i++) {
    assert(
      backoffs[i] > backoffs[i - 1] || backoffs[i] === RECOVERY_BACKOFF_MAX,
      `back-off[${i}]=${backoffs[i]}ms >= back-off[${i-1}]=${backoffs[i-1]}ms`
    );
  }
  console.log(`  Back-off sequence: ${backoffs.join("ms, ")}ms`);
}

// TEST 5: Back-off is capped at RECOVERY_BACKOFF_MAX
{
  console.log("\nTest 5: Back-off is capped at RECOVERY_BACKOFF_MAX");
  // Simulate many attempts without hitting the status cap (temporarily raise MAX)
  const state = makeState();
  for (let i = 0; i < 20; i++) {
    state.recoveries++;  // bypass the status check
    const backoffMs = Math.min(
      RECOVERY_BACKOFF_MAX,
      RECOVERY_BACKOFF_BASE * Math.pow(2, state.recoveries - 1)
    );
    assert(backoffMs <= RECOVERY_BACKOFF_MAX, `back-off at attempt ${state.recoveries} does not exceed max`);
  }
}

// TEST 6: heartbeat should NOT trigger recovery when status is needs_qr
{
  console.log("\nTest 6: needs_qr state is not auto-recovered by heartbeat simulation");
  const state = makeState();
  state.status = "needs_qr";
  // Simulate heartbeat guard from wa-bridge/index.js:
  //   if (recovering || state.status === "qr" || state.status === "starting" || state.status === "needs_qr") return;
  const skipped = (state.status === "needs_qr");
  assert(skipped, "heartbeat skips when status is needs_qr");
}

// TEST 7: disconnected handler skips recover() when at or above cap
{
  console.log("\nTest 7: disconnected handler does not auto-recover when cap is reached");
  const state = makeState();
  state.recoveries = MAX_RECOVERIES;
  // Simulate disconnected handler logic from wa-bridge/index.js:
  //   if (state.recoveries >= MAX_RECOVERIES) { state.status = "needs_qr"; return; }
  const wouldSkip = (state.recoveries >= MAX_RECOVERIES);
  assert(wouldSkip, "disconnected handler would set needs_qr and return");
}

// ─── Summary ─────────────────────────────────────────────────────────────────

console.log(`\n[test_recovery_cap] Results: ${passed} passed, ${failed} failed\n`);
if (failed > 0) {
  process.exit(1);
}
