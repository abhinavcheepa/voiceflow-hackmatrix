/**
 * WhatsApp Web bridge.
 *
 * Written from scratch after reading how OpenWA structures this, but kept to
 * the one job we need: connect ONE number, forward incoming messages to the
 * Python backend, and send replies back out. No multi-session, no plugins, no
 * RBAC — the backend already owns all of that.
 *
 * whatsapp-web.js (headless Chromium) rather than Baileys: heavier on RAM but
 * meaningfully lower ban risk, and this runs beside the app, not at scale.
 *
 * ⚠ This drives WhatsApp Web, which is against WhatsApp's Terms of Service.
 *   Use a dedicated number you can afford to lose. Never a personal number.
 */

import { exec, spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import fs, { existsSync } from "node:fs";
import path from "node:path";

import express from "express";
import qrcode from "qrcode";
import qrcodeTerminal from "qrcode-terminal";
import pkg from "whatsapp-web.js";

import { cleanStaleLocks, safeCompare, resolveToken, runReadinessWatchdog, isLoopbackAddress, createBridgeAuthMiddleware } from "./lock_utils.js";
import { chatPhone, createHistorySync, historyMessage, isChatAddress, listChats, threadAddress } from "./chat_history.js";

const { Client, LocalAuth, MessageMedia } = pkg;

// Load environment variables from .env, ../.env, or ../backend/.env if present
for (const envFile of [".env", "../.env", "../backend/.env"]) {
  if (existsSync(envFile)) {
    try {
      if (typeof process.loadEnvFile === "function") {
        process.loadEnvFile(envFile);
      } else {
        const content = fs.readFileSync(envFile, "utf-8");
        for (const line of content.split(/\r?\n/)) {
          const trimmed = line.trim();
          if (!trimmed || trimmed.startsWith("#")) continue;
          const eqIdx = trimmed.indexOf("=");
          if (eqIdx !== -1) {
            const key = trimmed.slice(0, eqIdx).trim();
            const val = trimmed.slice(eqIdx + 1).trim().replace(/^["']|["']$/g, "");
            if (!process.env[key]) process.env[key] = val;
          }
        }
      }
    } catch (_) {}
  }
}

const PORT = Number(process.env.BRIDGE_PORT || 8100);
// Which business this worker serves. The manager (index.js) spawns one worker
// per tenant and sets this; every message this worker forwards is tagged with
// it so the backend stores it in the right business's DB.
const TENANT = process.env.BRIDGE_TENANT || "default";
function getBackendUrl() {
  return (process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
}
const TOKEN = resolveToken(process.env);
if (!TOKEN) {
  console.error("[FATAL] WA_BRIDGE_TOKEN is unset! Bridge refuses to start without a secret (fail-closed). Set WA_BRIDGE_TOKEN in backend/.env.");
  process.exit(1);
}
if (TOKEN.length < 32) {
  console.error("[FATAL] WA_BRIDGE_TOKEN is too weak (< 32 characters)! Bridge refuses to start with an insecure token (fail-closed).");
  process.exit(1);
}

// Everything the backend needs to know about the link, in one place.
const state = {
  status: "starting",
  qr: null,
  pairingCode: null,   // 8-char code when linking by phone number
  pairingError: null,
  me: null,
  error: null,
  lastEventAt: null,   // last time WhatsApp actually told us anything
  lastCheckAt: null,   // last successful liveness poll
  recoveries: 0,
};

// Recovery hard-cap: after this many consecutive failed attempts the bridge
// enters "needs_qr" and waits for owner action. Never auto-restart from that
// state — the heartbeat and disconnect handler both check for it.
const MAX_RECOVERIES = Number(process.env.BRIDGE_MAX_RECOVERIES || 5);
// Base for exponential back-off between recovery attempts (ms). Each attempt
// waits Math.min(RECOVERY_BACKOFF_MAX, RECOVERY_BACKOFF_BASE * 2^attempt).
const RECOVERY_BACKOFF_BASE = Number(process.env.BRIDGE_BACKOFF_BASE_MS || 5_000);
const RECOVERY_BACKOFF_MAX = Number(process.env.BRIDGE_BACKOFF_MAX_MS || 120_000);

/**
 * Log to a file synchronously.
 *
 * Node block-buffers stdout when it is redirected to a file, so the log can be
 * hours behind reality — which is exactly when you need it. This appends
 * immediately.
 */
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SESSION_DIR = process.env.BRIDGE_SESSION_DIR || (existsSync(path.join(__dirname, ".session")) ? path.join(__dirname, ".session") : "./.session");
const LOG_FILE = process.env.BRIDGE_LOG || "bridge.log";
function log(...parts) {
  const line = `${new Date().toISOString()} ${parts.join(" ")}\n`;
  process.stdout.write(line);
  try {
    fs.appendFileSync(LOG_FILE, line);
  } catch {
    /* logging must never take the bridge down */
  }
}

/**
 * Puppeteer downloads its own Chromium on install, which is ~150 MB and the
 * step most likely to have failed. If a normal Chrome is already on the
 * machine, use that instead — set CHROME_PATH, or let these defaults find it.
 */
function findChrome() {
  if (process.env.PUPPETEER_EXECUTABLE_PATH) return process.env.PUPPETEER_EXECUTABLE_PATH;
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  const candidates = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    `${process.env.LOCALAPPDATA}/Google/Chrome/Application/chrome.exe`,
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ];
  return candidates.find((p) => p && existsSync(p)) || undefined;
}

const chromePath = findChrome();
if (chromePath) console.log(`Using browser: ${chromePath}`);

cleanStaleLocks(SESSION_DIR, log);

const client = new Client({
  authStrategy: new LocalAuth({ dataPath: SESSION_DIR }),
  puppeteer: {
    headless: "new",
    executablePath: chromePath, // undefined = fall back to Puppeteer's own copy
    protocolTimeout: Number(process.env.PUPPETEER_PROTOCOL_TIMEOUT_MS) || 180_000,
    args: [
      "--no-sandbox",
      "--disable-setuid-sandbox",
      "--disable-dev-shm-usage",
      "--disable-gpu",
      "--no-first-run",
      "--no-zygote",
    ],
  },
  qrMaxRetries: 0, // Keep refreshing the pairing code while waiting for the phone.
  authTimeoutMs: 120_000,
});

async function saveHistory(thread) {
  try {
    const r = await fetch(`${getBackendUrl()}/api/whatsapp/web/history`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bridge-Token": TOKEN, "X-Tenant-Id": TENANT },
      body: JSON.stringify({ threads: [thread] }),
      signal: AbortSignal.timeout(45_000),
    });
    if (!r.ok) throw new Error(`History delivery returned HTTP ${r.status}`);
    return await r.json();
  } catch (err) {
    err.deliveryFailed = true;
    throw err;
  }
}

const history = createHistorySync({
  list: () => listChats(client), addressOf: chat => threadAddress(client, chat),
  save: saveHistory, log,
});
let linkedAt = 0;
let currentQr = null;
let pendingPairPhone = null;   // digits-only number the owner wants to link by code
let pairingRequested = false;  // guard: fetch one code per /pair request
function clearPairing() {
  pendingPairPhone = null;
  pairingRequested = false;
  state.pairingCode = null;
  state.pairingError = null;
}
// After a failed pass wait longer each time: 30 s, 1 min, 2 min, up to 5 min.
let syncFailures = 0;
let nextAutoSyncAt = 0;
let autoSyncing = false;
setInterval(async () => {
  if (autoSyncing || Date.now() < nextAutoSyncAt) return;
  autoSyncing = true;
  await history.run();
  autoSyncing = false;
  syncFailures = history.state.status === "error" ? Math.min(syncFailures + 1, 5) : 0;
  nextAutoSyncAt = syncFailures ? Date.now() + Math.min(300_000, 15_000 * 2 ** syncFailures) : 0;
}, 15_000).unref();

// Watchdog: recover if bridge remains unready after deadline
const watchdog = runReadinessWatchdog({
  getState: () => state,
  recover: (reason) => {
    state.status = "error";
    state.error = "Startup deadline exceeded. Watchdog recovering...";
    return recover(reason).catch((e) => log("[watchdog] Recovery failed:", e.message));
  },
  deadlineMs: 240_000,
  log,
});
watchdog.timer.unref();

client.on("loading_screen", (percent, message) => {
  log(`WhatsApp Web Loading: ${percent}% - ${message}`);
});

client.on("qr", async (qr) => {
  if (state.status === "qr" && qr === currentQr) return;
  currentQr = qr;
  linkedAt = 0;
  if (state.status !== "qr") history.setConnected(false);
  state.status = "qr";
  state.me = null;
  const image = await qrcode.toDataURL(qr);
  if (state.status !== "qr" || qr !== currentQr) return;
  state.qr = image;
  // Phone-number pairing: if the owner asked to link by number, fetch the 8-char
  // code now that WhatsApp is waiting for auth. QR still works in parallel.
  if (pendingPairPhone && !pairingRequested) {
    pairingRequested = true;
    try {
      state.pairingCode = await client.requestPairingCode(pendingPairPhone);
      console.log("Pairing code ready: it is shown in the app.");  // whoever has the code can link this WhatsApp
    } catch (e) {
      pairingRequested = false;
      state.pairingError = e.message;
      log("[pair] requestPairingCode failed:", e.message);
    }
  }
  console.log("\nScan this with WhatsApp → Settings → Linked devices:\n");
  qrcodeTerminal.generate(qr, { small: true });
  console.log(`\nOr open http://localhost:${PORT}/qr in a browser.\n`);
});

client.on("ready", () => {
  if (state.status === "connected" && state.me === client.info?.wid?.user && linkedAt) return;
  if (!client.info?.wid?.user) return;
  linkedAt = Math.floor(Date.now() / 1000);
  currentQr = null;
  state.status = "connected";
  state.qr = null;
  state.me = client.info?.wid?.user ?? null;
  state.lastEventAt = Date.now();
  state.error = null;
  state.recoveries = 0;
  clearPairing();
  log(`Connected as ${state.me}`);
  history.setConnected(true);
});

client.on("auth_failure", (m) => {
  linkedAt = 0;
  history.setConnected(false);
  state.me = null;
  state.qr = null;
  state.status = "auth_failure";
  state.error = m;
  clearPairing();
  console.error("Auth failed:", m);
});

let loggingOut = false; // the owner unlinked this number: it must not bring itself back
let phoneUnlinked = false;

client.on("disconnected", (reason) => {
  if (loggingOut) {
    if (reason === "LOGOUT") phoneUnlinked = true;
    return;
  }
  linkedAt = 0;
  history.setConnected(false);
  state.me = null;
  state.qr = null;
  state.status = "disconnected";
  state.error = reason;
  clearPairing();
  log("Disconnected:", reason);
  // Do NOT auto-recover if we're already in needs_qr — owner must act.
  if (state.recoveries >= MAX_RECOVERIES) {
    state.status = "needs_qr";
    state.error = `Disconnected after max recoveries (${MAX_RECOVERIES}). Owner action required.`;
    log("[disconnected] cap reached — entering needs_qr, skipping auto-recover");
    return;
  }
  recover("disconnected event");
});

/**
 * Bring the session back up.
 *
 * Guarded so overlapping triggers (a disconnect event and a failed heartbeat
 * arriving together) don't start two browsers fighting over the same profile.
 */
let recovering = false;

/** Never await a hang forever — a stuck promise here freezes the watchdog. */
function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) =>
      setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms)
    ),
  ]);
}

/**
 * Kill the headless browser for real.
 *
 * `client.destroy()` does not reliably kill Chrome once the page has detached —
 * the processes survive, keep the lock on .session, and every later
 * `initialize()` dies with "The browser is already running". That loop ran 15
 * times here before anyone noticed. So: ask nicely, then kill the process tree.
 */
async function killBrowser() {
  const browser = client.pupBrowser;
  const pid = browser?.process?.()?.pid;

  await withTimeout(Promise.resolve(client.destroy()), 15_000, "destroy").catch(() => {});
  await withTimeout(Promise.resolve(browser?.close?.()), 10_000, "close").catch(() => {});

  if (pid) {
    // Chrome spawns renderers and GPU helpers; killing the parent alone leaves
    // them holding the profile. /T takes the whole tree.
    const cmd =
      process.platform === "win32"
        ? `taskkill /PID ${pid} /T /F`
        : `kill -9 -${pid} 2>/dev/null || kill -9 ${pid}`;
    await new Promise((resolve) => exec(cmd, () => resolve()));
    log(`Killed browser process tree (pid ${pid})`);
  }

  // Chrome leaves these behind on an unclean exit and refuses to start again.
  for (const name of ["SingletonLock", "SingletonCookie", "SingletonSocket"]) {
    try {
      fs.rmSync(`${SESSION_DIR}/session/${name}`, { force: true });
    } catch {
      /* best effort */
    }
  }
  await new Promise((r) => setTimeout(r, 2000)); // let the OS release the handles
}

/**
 * Rebuild in a brand new process.
 *
 * whatsapp-web.js does not survive re-initialization once its browser has been
 * killed. The socket comes back — getState() reports CONNECTED, the heartbeat
 * looks fine — but `ready` never fires again, so client.info stays empty and
 * not one message is ever delivered. Measured here: an in-process rebuild sat
 * that way for 6+ minutes; a fresh process was ready in seconds.
 *
 * Nothing supervises this process, so it relaunches itself. log() writes
 * straight to the log file, so the replacement keeps logging even detached.
 */
async function relaunch(why) {
  if (loggingOut) return;
  log(`Relaunching in a fresh process (${why})`);

  // Leave nothing behind for the replacement to trip over: a surviving Chrome
  // keeps the lock on .session and the new process dies with "the browser is
  // already running", and a held port 8100 stops it binding at all.
  await killBrowser().catch(() => {});
  await new Promise((done) => (server ? server.close(done) : done()));

  try {
    spawn(process.execPath, [fileURLToPath(import.meta.url)], {
      cwd: process.cwd(),
      env: process.env,
      detached: true,
      stdio: "ignore",
    }).unref();
  } catch (e) {
    log("Relaunch failed — the bridge stays down until it is started again:", e.message);
    return;
  }
  setTimeout(() => process.exit(0), 500);
}

// How long after a rebuild to keep waiting for `ready` before giving up on this
// process. Generous on purpose: a slow sync is normal, and relaunching a
// session that was about to come back costs another two-minute outage.
const READY_GRACE_MS = 120_000;

// When the current attempt to become ready began — process start, or the last
// recovery. Without it the first heartbeat would call a normal, still-syncing
// startup "degraded".
let initStartedAt = Date.now();

async function recover(why) {
  if (recovering || loggingOut) return;

  // Hard cap: once we hit needs_qr, never auto-recover again. The owner must
  // click "Unlink" in the dashboard and re-scan. This prevents the 32-restart
  // cascade that caused the last session wipe.
  if (state.status === "needs_qr") {
    log(`[recover] blocked — already in needs_qr (${why}). Owner action required.`);
    return;
  }

  recovering = true;
  history.setConnected(false);
  state.recoveries += 1;
  state.me = null; // stale until `ready` fires again — the degraded check reads this
  initStartedAt = Date.now();
  log(`Recovering (${why}) — attempt ${state.recoveries}/${MAX_RECOVERIES}`);

  if (state.recoveries > MAX_RECOVERIES) {
    state.status = "needs_qr";
    state.error =
      `Recovery cap (${MAX_RECOVERIES}) exceeded after "${why}". ` +
      "Session may be invalidated. Owner must unlink and re-scan QR.";
    log(`[recover] CAP EXCEEDED — entering needs_qr. Bridge will not auto-restart.`);
    recovering = false;
    return;
  }

  // Exponential back-off: 5s, 10s, 20s, 40s, 80s (capped at RECOVERY_BACKOFF_MAX)
  const backoffMs = Math.min(RECOVERY_BACKOFF_MAX, RECOVERY_BACKOFF_BASE * Math.pow(2, state.recoveries - 1));
  if (backoffMs > 0) {
    log(`[recover] back-off ${backoffMs}ms before attempt ${state.recoveries}`);
    await new Promise((r) => setTimeout(r, backoffMs));
  }

  // Check again after back-off: a parallel trigger could have flipped needs_qr.
  if (loggingOut || state.status === "needs_qr") {
    recovering = false;
    return;
  }

  try {
    await killBrowser();
    // Loading a ~270 MB session profile and waiting for WhatsApp Web to finish
    // syncing takes well over two minutes on a busy machine. 120s was timing
    // out mid-rebuild and leaving the bridge stuck in "error".
    await withTimeout(client.initialize(), 300_000, "initialize");
    state.lastCheckAt = Date.now();
    state.error = null;
    log("Recovery finished");

    // initialize() resolving is not the same as being usable — `ready` lands a
    // little afterwards (12s, measured here). Wait for it before concluding
    // anything: relaunching on the gap would kill recoveries that were working.
    const readyBy = Date.now() + READY_GRACE_MS;
    while (!state.me && state.status !== "qr" && Date.now() < readyBy) {
      await new Promise((r) => setTimeout(r, 2000));
    }
    if (!state.me && state.status !== "qr") return relaunch("ready never fired after recovery");
  } catch (e) {
    state.status = "error";
    state.error = e.message;
    log("Recovery failed:", e.message);
    return relaunch("recovery threw");
  } finally {
    // Always released, even on timeout. Leaving this true would silently
    // disable every future heartbeat — the exact failure we are fixing.
    recovering = false;
  }
}

/**
 * Ask WhatsApp whether it is really there.
 *
 * The `disconnected` event is not reliable — the page can die, or WhatsApp can
 * stop delivering, while the library still believes it is connected. That is
 * how this bridge sat "connected" for nearly three hours without receiving a
 * single message. getState() round-trips to the page, so it fails when the
 * session is actually gone.
 */
const HEARTBEAT_MS = Number(process.env.BRIDGE_HEARTBEAT_MS || 60_000);

// NOTE: there is deliberately no "silent for too long, rebuild anyway" check.
// One existed and it was harmful: a quiet half hour is completely normal on a
// WhatsApp account, and rebuilding on that killed healthy sessions — losing
// every message that arrived during the ~2 minute restart.
//
// getState() is the authoritative signal. The failure the staleness check was
// meant to catch (a dead page) already surfaces there as a thrown
// "detached Frame", so the heuristic added risk without adding detection.

// WhatsApp Web passes through these on its own during a normal reconnect.
// Treating them as a fault is how the heartbeat ended up killing healthy
// sessions and causing the very disconnects it was meant to fix.
const TRANSIENT_STATES = new Set(["OPENING", "PAIRING", "TIMEOUT", "UNPAIRED_IDLE"]);

// How many consecutive bad beats before rebuilding. One bad reading is noise;
// three in a row (three minutes) is a real problem.
const STRIKES_BEFORE_RECOVERY = 3;
let strikes = 0;

async function heartbeat() {
  if (recovering || state.status === "qr" || state.status === "starting" || state.status === "needs_qr") return;
  try {
    const reported = await withTimeout(client.getState(), 20_000, "getState");

    if (reported !== "CONNECTED") {
      strikes += 1;
      const transient = TRANSIENT_STATES.has(reported);
      log(
        `Heartbeat: WhatsApp reports ${reported} ` +
          `(strike ${strikes}/${STRIKES_BEFORE_RECOVERY}${transient ? ", transient" : ""})`
      );
      if (strikes < STRIKES_BEFORE_RECOVERY) return; // give it time to settle
      state.status = "disconnected";
      strikes = 0;
      return await recover(`state ${reported}`);
    }

    strikes = 0;
    state.lastCheckAt = Date.now();

    // getState() only proves the socket is up. Until `ready` has fired there is
    // no client.info, no chat list, and no message delivery: whatsapp-web.js
    // reads WhatsApp Web's own internal modules, and those break whenever
    // WhatsApp ships a new web build (the "getChats failed: r: r" in this log).
    // Calling that "connected" is how the bridge sat green for hours while
    // nothing arrived and nothing could be answered.
    if (!state.me) {
      if (Date.now() - initStartedAt <= READY_GRACE_MS) return;
      if (state.status !== "degraded") {
        state.status = "degraded";
        state.error =
          "WhatsApp Web is reachable but whatsapp-web.js never became ready — " +
          "usually a WhatsApp web-build change. Messages will not arrive.";
        log(`Degraded: ${state.error}`);
      }
      return;
    }

    if (state.status !== "connected") {
      state.status = "connected";
      state.error = null;
      log("Session healthy again");
    }

  } catch (e) {
    // A thrown getState is a harder signal than a transient state, but still
    // worth one retry — a single slow beat under load is not a dead session.
    strikes += 1;
    log(`Heartbeat failed (strike ${strikes}/2): ${e.message}`);
    if (strikes < 2) return;
    state.status = "disconnected";
    state.error = e.message;
    strikes = 0;
    await recover("heartbeat failed");
  }
}

// `await` inside setInterval doesn't chain, so a slow beat could overlap the
// next — the `recovering` guard and the timeouts above keep that harmless.
setInterval(() => {
  heartbeat().catch((e) => log("Heartbeat threw:", e.message));
}, HEARTBEAT_MS);

// A crash anywhere else must not take the bridge down silently. Log it and
// keep running; the heartbeat repairs whatever broke.
process.on("unhandledRejection", (e) => log("Unhandled rejection:", e?.message ?? e));
process.on("uncaughtException", (e) => log("Uncaught exception:", e?.message ?? e));

// The library emits both message and message_create for an incoming message.
const seen = new Set();
const inFlight = new Set();

async function onIncoming(msg, source) {
  // Log before filtering: when "the agent isn't replying", the first thing you
  // need to know is whether the event fired at all.
  state.lastEventAt = Date.now();
  log(
    `[whatsapp:trace] bridge received: from=${msg.from} type=${msg.type} fromMe=${msg.fromMe} status=${msg.isStatus} (event=${source})`
  );

  const address = msg.fromMe ? msg.to : msg.from;
  if (msg.isStatus || !isChatAddress(address)) return;
  const row = historyMessage(msg);
  if (!row || seen.has(row.id) || inFlight.has(row.id)) return;
  inFlight.add(row.id);
  try {
    const group = address.endsWith("@g.us");
    const contact = group ? null : await client.getContactById(address).catch(() => null);
    const from = await chatPhone(client, address, contact);
    const name = group ? (await msg.getChat().catch(() => null))?.name : contact?.name || contact?.pushname;
    const historical = !linkedAt || msg.timestamp < linkedAt;
    if (msg.fromMe || group || historical || (!msg.body && row.type !== "audio")) {
      await saveHistory({ from, name, messages: [row] });
    } else {
      const media = row.type === "audio" && msg.hasMedia ? await msg.downloadMedia().catch(() => null) : null;
      if (row.type === "audio" && !media?.data) {
        await saveHistory({ from, name, messages: [row] });
      } else {
        await forward({ id: row.id, from, name, type: row.type, text: row.text, at: row.at, audio_base64: media?.data });
      }
    }
    seen.add(row.id);
    if (seen.size > 1000) seen.delete(seen.values().next().value);
  } catch (err) {
    log(`[msg:${source}] delivery failed; history sync will retry:`, err.message);
  } finally {
    inFlight.delete(row.id);
  }
}

/**
 * Hand a message to the backend, retrying briefly.
 *
 * The backend restarts on every code change, and a customer message that lands
 * in that window used to be dropped with one line in the log. A few spaced
 * retries cover a restart without holding the message forever.
 */
async function forward(payload, attempt = 1) {
  const MAX = 5;
  try {
    const r = await fetch(`${getBackendUrl()}/api/whatsapp/web/incoming`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bridge-Token": TOKEN, "X-Tenant-Id": TENANT },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(20_000),
    });
    log(`[whatsapp:trace] POST status=${r.status} id=${payload.id} from=${payload.from} (attempt=${attempt})`);
    if (r.ok) {
      if (attempt > 1) log(`Forwarded on attempt ${attempt}`);
      return;
    }
    // A 4xx is our bug, not a blip — retrying can't fix a rejected payload.
    if (r.status < 500) throw Object.assign(new Error(`Backend rejected message (HTTP ${r.status})`), { permanent: true });
    throw new Error(`backend returned ${r.status}`);
  } catch (e) {
    if (e.permanent || attempt >= MAX) throw e;
    const wait = attempt * 3000;
    log(`Backend unreachable (${e.message}) — retry ${attempt + 1}/${MAX} in ${wait / 1000}s`);
    await new Promise(resolve => setTimeout(resolve, wait));
    return forward(payload, attempt + 1);
  }
}

// Two listeners on purpose. `message` is the documented one, but this version
// of whatsapp-web.js is already broken in other places against the current
// WhatsApp Web, so `message_create` (a superset, includes our own sends) is
// wired up as a fallback. Duplicates are filtered above, not here.
client.on("message", (msg) => onIncoming(msg, "message"));
client.on("message_create", (msg) => onIncoming(msg, "create"));

// --- HTTP API the backend calls -----------------------------------------

const app = express();
app.use(express.json({ limit: "25mb" }));

/** Shared-secret check. Only /health is open; /status, /qr, and all mutating routes require X-Bridge-Token. */
app.use(createBridgeAuthMiddleware(TOKEN));

app.get("/health", (_req, res) => {
  res.json({ ok: true, status: state.status });
});

/**
 * Owner action: reset the recovery counter so the bridge will attempt to
 * reconnect again after hitting needs_qr. The owner should re-scan the QR
 * code after calling this. Requires the bridge token.
 */
app.post("/reset-recoveries", (_req, res) => {
  log(`[reset-recoveries] Owner reset recovery counter (was ${state.recoveries})`);
  state.recoveries = 0;
  if (state.status === "needs_qr") {
    state.status = "starting";
    state.error = null;
    client.initialize().catch((e) => {
      state.status = "error";
      state.error = e.message;
      log("Re-initialize after reset failed:", e.message);
    });
  }
  res.json({ ok: true, recoveries: state.recoveries });
});

app.get("/status", (_req, res) => {
  state.lastCheckAt = Date.now();
  res.json({ ...state, sync: history.state });
});

/** QR as an image or HTML page (loopback-only + X-Bridge-Token). */
app.get("/qr", (req, res) => {
  const remote = req.socket?.remoteAddress || req.ip || "";
  if (!isLoopbackAddress(remote)) {
    return res.status(403).json({ error: "qr is loopback-only" });
  }
  state.lastCheckAt = Date.now();
  res.set("Cache-Control", "no-store");
  const acceptsHtml = (req.get("accept") || "").includes("text/html");
  if (!state.qr) {
    if (acceptsHtml) {
      return res.send(`<!DOCTYPE html>
<html><head><title>WhatsApp Bridge QR</title><meta http-equiv="refresh" content="3"></head>
<body style="font-family:sans-serif;text-align:center;padding:50px;">
  <h2>Status: ${state.status}</h2>
  <p>${state.status === "connected" ? "WhatsApp is connected." : "Waiting for QR code... page will auto-refresh."}</p>
</body></html>`);
    }
    return res.status(200).json({ status: state.status, qr: null });
  }
  if (acceptsHtml) {
    return res.send(`<!DOCTYPE html>
<html><head><title>Scan WhatsApp QR</title><meta http-equiv="refresh" content="5"></head>
<body style="font-family:sans-serif;text-align:center;padding:40px;">
  <h2>Scan with WhatsApp</h2>
  <p>Open WhatsApp &rarr; Settings &rarr; Linked Devices &rarr; Link a device</p>
  <img src="${state.qr}" alt="WhatsApp QR Code" style="border:1px solid #ddd;padding:10px;border-radius:8px;"/>
</body></html>`);
  }
  res.type("png").send(Buffer.from(state.qr.split(",")[1], "base64"));
});

/** Link by phone number: returns an 8-char code to type into WhatsApp. */
app.post("/pair", async (req, res) => {
  if (state.status === "connected") {
    return res.status(409).json({ error: "WhatsApp pehle se linked hai" });
  }
  const phone = String(req.body?.phone || "").replace(/\D/g, "");
  if (phone.length < 8 || phone.length > 15) {
    return res.status(400).json({ error: "Country code ke saath sahi number daalein (jaise 9198XXXXXXXX)" });
  }
  pendingPairPhone = phone;
  pairingRequested = false;
  state.pairingCode = null;
  state.pairingError = null;
  // If WhatsApp is already waiting for auth, fetch the code now; otherwise the
  // qr handler fetches it as soon as the client is ready to authenticate.
  if (state.status === "qr") {
    try {
      pairingRequested = true;
      state.pairingCode = await client.requestPairingCode(phone);
      return res.json({ pairingCode: state.pairingCode, phone });
    } catch (e) {
      pairingRequested = false;
      state.pairingError = e.message;
      return res.status(502).json({ error: e.message });
    }
  }
  return res.json({ pending: true, phone, status: state.status });
});

app.post("/send/text", async (req, res) => {
  const { to, text } = req.body;
  try {
    const sent = await client.sendMessage(await resolveChatId(to), text);
    // sendMessage can return undefined on some whatsapp-web.js/WhatsApp Web
    // combinations even when the message goes out. Don't fail the send over a
    // missing receipt.
    res.json({ id: sent?.id?._serialized ?? null, receipt: Boolean(sent) });
  } catch (e) {
    log("send/text failed:", e);
    res.status(502).json({ error: e.message, stack: String(e.stack || "").slice(0, 600) });
  }
});

app.post("/send/audio", async (req, res) => {
  const { to, audio_base64, mime } = req.body;
  try {
    const media = new MessageMedia(mime || "audio/mpeg", audio_base64, "reply.mp3");
    // sendAudioAsVoice renders it as a voice note rather than a file card.
    const sent = await client.sendMessage(await resolveChatId(to), media, {
      sendAudioAsVoice: true,
    });
    // sendMessage can return undefined on some whatsapp-web.js/WhatsApp Web
    // combinations even when the message goes out. Don't fail the send over a
    // missing receipt.
    res.json({ id: sent?.id?._serialized ?? null, receipt: Boolean(sent) });
  } catch (e) {
    log("send/audio failed:", e);
    res.status(502).json({ error: e.message, stack: String(e.stack || "").slice(0, 600) });
  }
});

/**
 * Start a full background scan or return a bounded snapshot for older clients.
 *
 * Read-only history so the dashboard isn't empty before the first new message
 * arrives. The backend stores these directly — it does NOT run them through
 * the agent, so importing never fires replies at old conversations.
 */
app.post("/sync", async (req, res) => {
  if (state.status !== "connected") return res.status(503).json({ error: "Link WhatsApp to sync chats." });
  if (req.body?.full) {
    history.run(true);
    return res.status(202).json({ status: "syncing" });
  }
  const chatLimit = Number(req.body?.chats || 20);
  const msgLimit = Number(req.body?.messages || 10);
  try {
    const chats = (await listChats(client)).slice(0, chatLimit);
    const threads = [];
    for (const chat of chats) {
      const msgs = await chat.fetchMessages({ limit: msgLimit });
      threads.push({
        ...await threadAddress(client, chat),
        messages: msgs.map(historyMessage).filter(Boolean),
      });
    }
    res.json({ threads });
  } catch (e) {
    // whatsapp-web.js surfaces errors from WhatsApp's own minified bundle, so
    // e.message is often a single letter. Log the stack or it's undebuggable.
    log("sync failed:", e);
    res.status(502).json({ error: e.message, stack: String(e.stack || "").slice(0, 800) });
  }
});

/** Deeper single-chat history pull (bounded <= 40 messages, direct chats only). */
app.post("/sync-chat", async (req, res) => {
  if (state.status !== "connected") return res.status(503).json({ error: "Link WhatsApp to sync chats." });
  const rawPhone = String(req.body?.phone || "").trim();
  if (!rawPhone || rawPhone.includes("@")) {
    return res.status(400).json({ error: "Direct individual phone number is required" });
  }
  const parsedLimit = Number(req.body?.limit ?? 40);
  const msgLimit = Math.min(40, Math.max(1, Number.isFinite(parsedLimit) ? Math.trunc(parsedLimit) : 40));
  try {
    const chatId = await resolveChatId(rawPhone);
    const chat = await client.getChatById(chatId);
    if (!chat) return res.status(404).json({ error: "Chat not found" });
    const msgs = await chat.fetchMessages({ limit: msgLimit });
    res.json({
      threads: [{
        ...await threadAddress(client, chat),
        messages: msgs.map(historyMessage).filter(Boolean),
      }],
    });
  } catch (e) {
    log("sync-chat failed:", e);
    res.status(502).json({ error: e.message, stack: String(e.stack || "").slice(0, 800) });
  }
});

/** Diagnostic: what does WhatsApp actually give us for a given id? */
app.get("/debug/contact/:id", async (req, res) => {
  try {
    const raw = req.params.id;
    const id = raw.includes("@") ? raw : `${raw}@lid`;
    const contact = await client.getContactById(id);
    let mapped = null;
    try {
      // WhatsApp keeps a LID -> phone-number mapping in its own store.
      mapped = await client.pupPage.evaluate((lid) => {
        const s = window.Store;
        const wid = s?.WidFactory?.createWid?.(lid);
        const pn =
          s?.LidUtils?.getPhoneNumber?.(wid) ??
          s?.LidUtils?.getCurrentLid?.(wid) ??
          null;
        return pn ? (pn._serialized ?? String(pn)) : null;
      }, id);
    } catch (e) {
      mapped = `evaluate failed: ${e.message}`;
    }
    res.json({
      queried: id,
      number: contact?.number ?? null,
      pushname: contact?.pushname ?? null,
      name: contact?.name ?? null,
      idUser: contact?.id?.user ?? null,
      idServer: contact?.id?.server ?? null,
      formatted: await contact?.getFormattedNumber?.().catch(() => null),
      lidMapped: mapped,
      keys: contact ? Object.keys(contact).slice(0, 30) : [],
    });
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.post("/logout", async (req, res) => {
  // Safety: session wipe is irreversible. Only proceed when the owner
  // explicitly passes ?wipe=true (dashboard "Unlink" button). A plain
  // /logout (e.g. from a restart script) disconnects the socket cleanly
  // WITHOUT deleting the session directory, so the next start re-uses it.
  // Either way this worker ends: the manager has given its slot away.
  const wipe = req.query.wipe === "true";
  const session = `${SESSION_DIR}/session`;
  loggingOut = true;
  history.setConnected(false);
  log(wipe ? "[logout] unlinking the number and deleting its session" : "[logout] stopping, session preserved");
  res.on("finish", () => setTimeout(() => process.exit(0), 500));
  if (wipe) {
    await withTimeout(client.logout(), 20_000, "logout")
      .then(() => { phoneUnlinked = true; })
      .catch((e) => log("[logout] logout() error:", e.message));
  }
  await killBrowser().catch(() => {});
  try {
    // logout() deletes this too, but fails on Windows while Chrome still holds a file.
    if (wipe) fs.rmSync(session, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  } catch (e) {
    log("[logout] session not deleted:", e.message);
    return res.status(500).json({ error: "session not deleted" });
  }
  state.status = "disconnected";
  state.me = null;
  clearPairing();
  res.json({ ok: true, wiped: wipe, unlinked: phoneUnlinked });
});

/**
 * Resolve a plain number to the id WhatsApp actually wants.
 *
 * Building "<digits>@c.us" by hand used to work, but WhatsApp has been moving
 * accounts to LID addressing (@lid), and a hand-built c.us id fails with an
 * unhelpful "cannot read properties of undefined". getNumberId asks WhatsApp
 * for the real id, which also tells us whether the number exists at all.
 */
async function resolveChatId(number) {
  if (String(number).includes("@")) throw new Error("Sending requires a resolved individual phone number");
  const digits = String(number).replace(/\D/g, "");
  const info = await client.getNumberId(digits);
  if (!info) throw new Error(`${digits} is not registered on WhatsApp`);
  return info._serialized;
}

const server = app.listen(PORT, "127.0.0.1", () =>
  console.log(`Bridge listening on http://127.0.0.1:${PORT}`)
);

/**
 * Shut the headless browser down with us.
 *
 * Killing the node process alone leaves Chrome running and holding a lock on
 * .session — the next start then hangs in "starting" forever with no error.
 * A handful of restarts is enough to wedge it completely.
 */
let closing = false;
async function shutdown(signal) {
  if (closing) return;
  closing = true;
  console.log(`\n${signal} — closing browser…`);
  server.close();
  await client.destroy().catch((e) => console.error("destroy failed:", e.message));
  process.exit(0);
}
for (const sig of ["SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"]) {
  process.on(sig, () => shutdown(sig));
}

client.initialize().catch((e) => {
  state.status = "error";
  state.error = e.message;
  console.error("Failed to start:", e);
});
