/**
 * WhatsApp Web bridge — MANAGER (multi-tenant).
 *
 * One WhatsApp number per business (tenant). This process spawns one `worker.js`
 * per tenant (each the full single-session bridge, with its own Chrome, session
 * folder and recovery), and routes every HTTP call to the right worker by the
 * `X-Tenant-Id` header. The old single-session bridge now lives in worker.js,
 * unchanged except that it tags the messages it forwards with its tenant.
 *
 * Why process-per-tenant and not N clients in one process: the worker recovers
 * by restarting its own process (an in-process rebuild of whatsapp-web.js does
 * not reliably come back — see worker.js). Separate processes keep that intact
 * and isolate one business's crash from the others.
 *
 * ⚠ Driving WhatsApp Web is against WhatsApp's Terms of Service. Each business
 *   must use a dedicated number it can afford to lose, never a personal one.
 */

import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import fs, { existsSync } from "node:fs";
import path from "node:path";
import http from "node:http";

import express from "express";

import { resolveToken, createBridgeAuthMiddleware } from "./lock_utils.js";
import { makePool, safeTenant } from "./pool.js";

// Load environment from .env, ../.env, or ../backend/.env (same as the worker).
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
const CHILD_BASE_PORT = Number(process.env.BRIDGE_CHILD_BASE_PORT || 8200);
const MAX_WA_SESSIONS = Number(process.env.MAX_WA_SESSIONS || 3);
const MAX_BODY = 26_214_400; // 25 MiB, matches the worker's express.json limit

const TOKEN = resolveToken(process.env);
if (!TOKEN) {
  console.error("[FATAL] WA_BRIDGE_TOKEN is unset! Bridge refuses to start without a secret (fail-closed). Set WA_BRIDGE_TOKEN in backend/.env.");
  process.exit(1);
}
if (TOKEN.length < 32) {
  console.error("[FATAL] WA_BRIDGE_TOKEN is too weak (< 32 characters)! Bridge refuses to start with an insecure token (fail-closed).");
  process.exit(1);
}

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WORKER = path.join(__dirname, "worker.js");
const SESSION_ROOT = process.env.BRIDGE_SESSION_DIR || path.join(__dirname, ".session");
const LOG_FILE = process.env.BRIDGE_LOG || "bridge-manager.log";
function log(...parts) {
  const line = `${new Date().toISOString()} [manager] ${parts.join(" ")}\n`;
  process.stdout.write(line);
  try { fs.appendFileSync(LOG_FILE, line); } catch { /* never die on logging */ }
}

// tenant -> ChildProcess, so shutdown and unlink can kill them.
const children = new Map();

const pool = makePool({
  max: MAX_WA_SESSIONS,
  basePort: CHILD_BASE_PORT,
  spawnWorker: (safe, port) => {
    log(`spawning worker for tenant=${safe} on port ${port}`);
    const child = spawn(process.execPath, [WORKER], {
      cwd: process.cwd(),
      env: {
        ...process.env,
        BRIDGE_TENANT: safe,
        BRIDGE_PORT: String(port),
        BRIDGE_SESSION_DIR: path.join(SESSION_ROOT, safe),
        BRIDGE_LOG: `bridge-${safe}.log`,
      },
      stdio: "inherit",
    });
    children.set(safe, child);
    child.on("exit", (code) => log(`worker tenant=${safe} exited (code ${code}); it self-relaunches on the same port`));
  },
});

function killWorker(safe) {
  const child = children.get(safe);
  if (child) { try { child.kill(); } catch {} children.delete(safe); }
  pool.remove(safe); // free the session slot so the business can relink later
}

/** Forward a buffered request to a worker port, retrying while it boots. */
function proxyTo(port, req, res, attempt = 1) {
  const headers = { ...req.headers, host: `127.0.0.1:${port}` };
  headers["content-length"] = req.rawBody ? Buffer.byteLength(req.rawBody) : 0;
  const up = http.request(
    { host: "127.0.0.1", port, path: req.originalUrl, method: req.method, headers },
    (upRes) => {
      res.writeHead(upRes.statusCode, upRes.headers);
      upRes.pipe(res);
    }
  );
  up.on("error", (e) => {
    // A freshly spawned worker needs a moment to bind its port.
    if (e.code === "ECONNREFUSED" && attempt <= 12 && !res.headersSent) {
      return setTimeout(() => proxyTo(port, req, res, attempt + 1), 400);
    }
    if (!res.headersSent) res.status(502).json({ error: `worker unreachable: ${e.message}` });
  });
  if (req.rawBody && req.rawBody.length) up.write(req.rawBody);
  up.end();
}

const app = express();

// Token check (same rule as the worker): only /health is open.
app.use(createBridgeAuthMiddleware(TOKEN));

app.get("/health", (_req, res) => {
  res.json({ ok: true, role: "manager", sessions: pool.size(), max: MAX_WA_SESSIONS });
});

// Buffer the raw body so a proxy retry can resend it (bodies are small JSON).
app.use((req, res, next) => {
  const chunks = [];
  let size = 0;
  let killed = false;
  req.on("data", (c) => {
    size += c.length;
    if (size > MAX_BODY) { killed = true; req.destroy(); return; }
    chunks.push(c);
  });
  req.on("end", () => { if (!killed) { req.rawBody = Buffer.concat(chunks); next(); } });
  req.on("error", () => { if (!res.headersSent) res.status(400).json({ error: "bad request body" }); });
});

// Everything else is per-tenant and routed to that tenant's worker.
app.use((req, res) => {
  const tenant = req.headers["x-tenant-id"];
  const safe = safeTenant(tenant);
  if (!safe) return res.status(400).json({ error: "X-Tenant-Id required" });

  const live = pool.get(safe);

  // Dashboards poll /status (and /qr) constantly — do NOT spawn a Chrome just
  // for a poll. Report offline until the business actually starts linking.
  if (!live && req.method === "GET" && (req.path === "/status" || req.path === "/qr")) {
    return res.json({ status: "offline", qr: null, pairingCode: null, pairingError: null, me: null });
  }
  // Nothing to log out if no worker is running.
  if (!live && req.path === "/logout") {
    return res.json({ ok: true, wiped: false });
  }
  // Explicit "connect" (QR flow): spawn the worker, then the client's /status
  // polls will show its QR. Not proxied — the worker has no /start route.
  if (req.path === "/start") {
    try { pool.ensure(safe); } catch (e) { return res.status(e.code || 502).json({ error: e.message }); }
    return res.json({ ok: true, status: "starting" });
  }

  let w;
  try { w = pool.ensure(safe); } catch (e) { return res.status(e.code || 502).json({ error: e.message }); }

  // Unlink frees a session slot: proxy the logout, then drop the worker.
  if (req.path === "/logout") {
    proxyTo(w.port, req, res);
    res.on("finish", () => killWorker(safe));
    return;
  }
  proxyTo(w.port, req, res);
});

const server = app.listen(PORT, "127.0.0.1", () =>
  log(`Manager listening on http://127.0.0.1:${PORT} (max ${MAX_WA_SESSIONS} sessions, workers from port ${CHILD_BASE_PORT})`)
);

// Bring back businesses that were already linked (each left a session folder
// at <SESSION_ROOT>/<tenant>/session), so they reconnect without someone
// clicking Connect again after a restart. Skips the legacy single-bridge dir.
try {
  for (const ent of fs.readdirSync(SESSION_ROOT, { withFileTypes: true })) {
    if (!ent.isDirectory() || ent.name === "session") continue;
    const t = safeTenant(ent.name);
    if (!t || !existsSync(path.join(SESSION_ROOT, ent.name, "session"))) continue;
    try {
      pool.ensure(t);
      log(`auto-reconnecting linked tenant=${t}`);
    } catch (e) {
      log(`auto-reconnect skipped ${t}: ${e.message}`);
      if (e.code === 429) break; // cap reached — leave the rest for manual Connect
    }
  }
} catch { /* no sessions yet — nothing to revive */ }

let closing = false;
function shutdown(signal) {
  if (closing) return;
  closing = true;
  log(`${signal} — stopping ${children.size} worker(s)…`);
  server.close();
  // Leave only when every browser has closed: one cut off mid-write can lose its WhatsApp link.
  const open = new Set([...children.values()].filter((c) => c.exitCode === null && c.signalCode === null));
  if (!open.size) process.exit(0);
  for (const child of open) {
    child.on("exit", () => { open.delete(child); if (!open.size) process.exit(0); });
    try { child.kill(); } catch {}
  }
  setTimeout(() => process.exit(0), 8000); // Docker cuts everything off after 10 s
}
for (const sig of ["SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"]) {
  process.on(sig, () => shutdown(sig));
}
process.on("unhandledRejection", (e) => log("Unhandled rejection:", e?.message ?? e));
process.on("uncaughtException", (e) => log("Uncaught exception:", e?.message ?? e));
