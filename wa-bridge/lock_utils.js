import crypto from "node:crypto";
import fs, { existsSync } from "node:fs";
import path from "node:path";

export function isPidAlive(pid) {
  if (!pid || isNaN(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return err.code === "EPERM";
  }
}

/** Process numbers start again in a new container, so on Linux a live one counts only if it is a browser on this profile. */
function holdsProfile(pid, dir) {
  if (!isPidAlive(pid)) return false;
  if (process.platform !== "linux") return true;
  try {
    return fs.readFileSync(`/proc/${pid}/cmdline`, "utf-8").includes(path.resolve(dir));
  } catch {
    return false;
  }
}

export function cleanStaleLocks(dir, logFn = console.log) {
  if (!existsSync(dir)) return;
  const targetDir = `${dir}/session`;
  if (!existsSync(targetDir)) return;

  const lockFiles = ["SingletonLock", "SingletonCookie", "SingletonSocket"];
  for (const name of lockFiles) {
    const lockPath = `${targetDir}/${name}`;
    // Chrome's Linux lock is a link to a file that never exists, so existsSync() cannot see it.
    const stat = fs.lstatSync(lockPath, { throwIfNoEntry: false });
    if (!stat) continue;

    let pid = null;
    try {
      if (stat.isSymbolicLink()) {
        const link = fs.readlinkSync(lockPath);
        const match = link.match(/(\d+)\s*$/);
        if (match) pid = parseInt(match[1], 10);
      } else {
        const content = fs.readFileSync(lockPath, "utf-8");
        const match = content.match(/(\d+)\s*$/);
        if (match) pid = parseInt(match[1], 10);
      }
    } catch (_) {}

    if (pid !== null && holdsProfile(pid, targetDir)) {
      logFn(`[cleanStaleLocks] Active process (PID: ${pid}) owns lock ${name}; keeping lock.`);
      continue;
    }

    try {
      fs.rmSync(lockPath, { force: true });
      logFn(`[cleanStaleLocks] Removed stale lock ${name} (PID: ${pid || "unknown/dead"}).`);
    } catch (err) {
      logFn(`[cleanStaleLocks] Failed to remove ${name}: ${err.message}`);
    }
  }
}

export function safeCompare(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const bufA = Buffer.from(a);
  const bufB = Buffer.from(b);
  if (bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

export function isLoopbackAddress(addr) {
  return ["127.0.0.1", "::1", "::ffff:127.0.0.1"].includes(addr || "");
}

export function createBridgeAuthMiddleware(token) {
  return (req, res, next) => {
    if (req.path === "/health") return next();
    const tokenHeader = req.get("X-Bridge-Token") || "";
    if (!safeCompare(tokenHeader, token)) {
      return res.status(401).json({ error: "bad token" });
    }
    next();
  };
}

export function resolveToken(env = process.env, logFn = console.warn) {
  let token = env.WA_BRIDGE_TOKEN;
  if (!token && env.BRIDGE_SECRET) {
    logFn("[DEPRECATION WARNING] BRIDGE_SECRET is deprecated. Please use WA_BRIDGE_TOKEN instead.");
    token = env.BRIDGE_SECRET;
  }
  if (!token && env.BRIDGE_TOKEN) {
    logFn("[DEPRECATION WARNING] BRIDGE_TOKEN is deprecated. Please use WA_BRIDGE_TOKEN instead.");
    token = env.BRIDGE_TOKEN;
  }
  return token || null;
}

export function runReadinessWatchdog({
  getState,
  recover,
  deadlineMs = 90_000,
  log = console.log,
}) {
  let restarted = false;
  let restartReason = null;

  const timer = setTimeout(async () => {
    const currentState = getState ? getState() : {};
    if (currentState.status === "starting") {
      restartReason = "readiness_deadline_exceeded";
      log(`[watchdog] Bridge exceeded readiness deadline of ${deadlineMs / 1000}s while in status 'starting'. Triggering watchdog restart.`);
      restarted = true;
      if (typeof recover === "function") {
        await recover(restartReason);
      }
    }
  }, deadlineMs);

  return {
    timer,
    cancel: () => clearTimeout(timer),
    wasRestarted: () => restarted,
    getReason: () => restartReason,
  };
}

