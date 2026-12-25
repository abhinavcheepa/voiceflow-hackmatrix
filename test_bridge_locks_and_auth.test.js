import test from "node:test";
import { spawn } from "node:child_process";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { cleanStaleLocks, isPidAlive, safeCompare, resolveToken, runReadinessWatchdog } from "./wa-bridge/lock_utils.js";

test("W3. cleanStaleLocks keeps lock held by live process (live-holder fake)", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "wa_lock_test_live_"));
  const sessionDir = path.join(tmpDir, "session");
  fs.mkdirSync(sessionDir, { recursive: true });

  const lockFile = path.join(sessionDir, "SingletonLock");
  // Live-holder: a running process with this profile on its command line, as Chrome has
  const holder = spawn(process.execPath, ["-e", "setTimeout(() => {}, 60000)", sessionDir]);
  fs.writeFileSync(lockFile, `hostname-${holder.pid}`);

  const logs = [];
  cleanStaleLocks(tmpDir, (msg) => logs.push(msg));

  // Assert lock was NOT deleted
  assert.equal(fs.existsSync(lockFile), true, "Lock held by active process must NOT be deleted");
  assert.equal(logs.some((l) => l.includes("Active process") && l.includes(String(holder.pid))), true);

  holder.kill();

  fs.rmSync(tmpDir, { recursive: true, force: true });
});

test("W3. cleanStaleLocks deletes lock held by dead process (dead-holder fake)", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "wa_lock_test_dead_"));
  const sessionDir = path.join(tmpDir, "session");
  fs.mkdirSync(sessionDir, { recursive: true });

  const lockFile = path.join(sessionDir, "SingletonLock");
  // Dead-holder: non-existent PID (9999999)
  const deadPid = 9999999;
  assert.equal(isPidAlive(deadPid), false, "PID 9999999 should not be alive");
  fs.writeFileSync(lockFile, `hostname-${deadPid}`);

  const logs = [];
  cleanStaleLocks(tmpDir, (msg) => logs.push(msg));

  // Assert lock was deleted
  assert.equal(fs.existsSync(lockFile), false, "Stale lock must be deleted");
  assert.equal(logs.some((l) => l.includes("Removed stale lock") && l.includes(String(deadPid))), true);

  fs.rmSync(tmpDir, { recursive: true, force: true });
});

test("cleanStaleLocks removes the lock an earlier container left", { skip: process.platform !== "linux" }, () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "wa_lock_test_container_"));
  fs.mkdirSync(path.join(tmpDir, "session"));
  const lockFile = path.join(tmpDir, "session", "SingletonLock");
  // Chrome's own form: a link to nowhere. Its number is in use again, but not by a browser on this profile.
  fs.symlinkSync(`old-container-${process.pid}`, lockFile);

  cleanStaleLocks(tmpDir, () => {});

  assert.equal(fs.lstatSync(lockFile, { throwIfNoEntry: false }), undefined);
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

test("W4. safeCompare constant-time token comparison", () => {
  assert.equal(safeCompare("secret_token_123", "secret_token_123"), true);
  assert.equal(safeCompare("secret_token_123", "secret_token_456"), false);
  assert.equal(safeCompare("secret_token_123", "short"), false);
  assert.equal(safeCompare("", "secret_token_123"), false);
  assert.equal(safeCompare("secret_token_123", ""), false);
  assert.equal(safeCompare(null, "secret_token_123"), false);
});

test("W4. resolveToken canonical name WA_BRIDGE_TOKEN and deprecated BRIDGE_SECRET alias", () => {
  const warnings = [];
  const logWarn = (msg) => warnings.push(msg);

  // 1. Primary canonical WA_BRIDGE_TOKEN
  const env1 = { WA_BRIDGE_TOKEN: "canonical_token" };
  assert.equal(resolveToken(env1, logWarn), "canonical_token");
  assert.equal(warnings.length, 0);

  // 2. Deprecated alias BRIDGE_SECRET emits warning
  const env2 = { BRIDGE_SECRET: "legacy_secret" };
  assert.equal(resolveToken(env2, logWarn), "legacy_secret");
  assert.equal(warnings.some((w) => w.includes("BRIDGE_SECRET is deprecated")), true);

  // 3. Fail-closed: both unset returns null (triggering fatal exit)
  const env3 = {};
  assert.equal(resolveToken(env3, logWarn), null);
});

test("W3/W5. Watchdog fault-injection: status stuck in 'starting' past deadline triggers restart and logs reason", async () => {
  const logs = [];
  let recoveryCalled = false;
  let recoveryReason = null;

  // Fake bridge state stuck in 'starting'
  let fakeState = { status: "starting" };

  const watchdog = runReadinessWatchdog({
    getState: () => fakeState,
    recover: async (reason) => {
      recoveryCalled = true;
      recoveryReason = reason;
    },
    deadlineMs: 50, // fast deadline for test
    log: (msg) => logs.push(msg),
  });

  // Wait for watchdog deadline to fire
  await new Promise((r) => setTimeout(r, 80));

  assert.equal(watchdog.wasRestarted(), true, "Watchdog must flag restart");
  assert.equal(recoveryCalled, true, "Recover callback must be invoked");
  assert.equal(recoveryReason, "readiness_deadline_exceeded");
  assert.equal(logs.some((l) => l.includes("readiness_deadline_exceeded") || l.includes("exceeded readiness deadline")), true);

  watchdog.cancel();
});

test("W3/W5. Watchdog fault-injection: healthy bridge transitioning to ready/connected is NOT restarted", async () => {
  const logs = [];
  let recoveryCalled = false;

  // Fake bridge state that transitions to 'connected'
  let fakeState = { status: "starting" };

  const watchdog = runReadinessWatchdog({
    getState: () => fakeState,
    recover: async () => {
      recoveryCalled = true;
    },
    deadlineMs: 50,
    log: (msg) => logs.push(msg),
  });

  // Healthy transition within 20ms
  fakeState.status = "connected";

  await new Promise((r) => setTimeout(r, 80));

  assert.equal(watchdog.wasRestarted(), false, "Watchdog must NOT restart healthy bridge");
  assert.equal(recoveryCalled, false, "Recover callback must NOT be invoked for healthy bridge");
  assert.equal(logs.length, 0, "No warning logs for healthy bridge");

  watchdog.cancel();
});


