/**
 * The whole bridge against a pretend WhatsApp: the real worker.js, the real library and a real Chrome, no account and no internet.
 * Run it after every change of a library: a broken link, message or logout shows here and not at a shop.
 */
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";

const here = import.meta.dirname, PORT = Number(process.env.TEST_PORT || 8197), TOKEN = "pretend-bridge-token-32-characters!!";
const { DefaultOptions } = createRequire(import.meta.url)("whatsapp-web.js/src/util/Constants.js");
const headers = { "X-Bridge-Token": TOKEN, "Content-Type": "application/json" };
const call = async (method, where, body) => { const r = await fetch(`http://127.0.0.1:${PORT}${where}`, { method, headers, body: body && JSON.stringify(body) }); return { status: r.status, ...(await r.json()) }; };
const until = async (what, look, seconds = 45) => { for (const end = Date.now() + seconds * 1000; Date.now() < end; await new Promise((r) => setTimeout(r, 200))) { const found = await look().catch(() => null); if (found) return found; } assert.fail(`waited ${seconds} s for: ${what}`); };
const status = (wanted) => until(`status ${wanted}`, async () => { const s = await call("GET", "/status"); return s.status === wanted && s; });

test("link, receive, send, restart and log out", { timeout: 200_000 }, async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pretend-wa-"));
  fs.mkdirSync(path.join(dir, ".wwebjs_cache")); // the library shows this page in place of web.whatsapp.com
  fs.copyFileSync(path.join(here, "pretend_whatsapp.html"), path.join(dir, ".wwebjs_cache", `${DefaultOptions.webVersion}.html`));
  const got = { incoming: [], history: [] };
  const backend = http.createServer((req, res) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => { got[req.url.split("/").pop()]?.push(JSON.parse(b)); res.setHeader("Content-Type", "application/json"); res.end("{}"); }); });
  await new Promise((r) => backend.listen(0, "127.0.0.1", r));
  let worker, out = "";
  const start = () => {
    worker = spawn(process.execPath, [path.join(here, "worker.js")], { cwd: dir, env: { ...process.env, WA_BRIDGE_TOKEN: TOKEN, BRIDGE_PORT: PORT, BRIDGE_SESSION_DIR: path.join(dir, "session"), BACKEND_URL: `http://127.0.0.1:${backend.address().port}`, BRIDGE_LOG: path.join(dir, "log.txt") } });
    for (const s of [worker.stdout, worker.stderr]) s.on("data", (d) => (out += d));
    return new Promise((r) => worker.once("exit", r));
  };
  const allHistory = () => got.history.flatMap((h) => h.threads).flatMap((c) => c.messages.map((m) => ({ ...m, from: c.from })));
  t.after(async () => { await call("POST", "/logout?wipe=true").catch(() => {}); worker.kill(); backend.close(); await new Promise((r) => setTimeout(r, 1000)); try { fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 }); } catch {} if (process.env.SHOW_LOG) console.log(out.replace(/[█▀▄ ]{20,}\n/g, "")); });

  let ended = start();
  await until("the QR code as a picture", async () => /^data:image\/png;base64,/.test((await call("GET", "/status")).qr));
  assert.equal((await call("POST", "/pair", { phone: "910000000001" })).pairingCode, "ABCD1234", "linking by phone number gives the code");
  assert.equal((await status("connected")).me, "910000000001");

  const [text, voice] = await until("the text and the voice note", async () => got.incoming.length >= 2 && got.incoming);
  assert.deepEqual([text.from, text.type, text.text, text.name], ["910000000002", "text", "Kya dukaan khuli hai? 🙏", "Ramesh"]);
  assert.deepEqual([voice.from, voice.type, voice.audio_base64?.length], ["910000000003", "audio", 4_000_000], "the whole voice note, from the real number");
  assert.equal(got.incoming.length, 2, "each message once");

  assert.equal((await call("POST", "/send/text", { to: "910000000002", text: "Ji haan, 9 baje tak" })).receipt, true);
  assert.equal((await call("POST", "/send/audio", { to: "910000000002", audio_base64: Buffer.alloc(1_500_000, 5).toString("base64") })).receipt, true);
  await until("our own two messages in the history", async () => allHistory().filter((m) => m.sender === "us" && m.from === "910000000002").length >= 2);
  assert.ok(allHistory().some((m) => m.text === "Ji haan, 9 baje tak"));
  assert.equal((await call("POST", "/send/text", { to: "120000000000", text: "x" })).status, 502, "a number without WhatsApp is refused");
  const old = await call("POST", "/sync-chat", { phone: "910000000002" });
  assert.ok(old.threads[0].messages.some((m) => m.text === "an old message"), "older messages can be read");

  await call("POST", "/logout"); await ended; // a stop: the link stays
  ended = start();
  assert.equal((await status("connected")).me, "910000000001", "linked again without a QR code");

  assert.equal((await call("POST", "/logout?wipe=true")).unlinked, true); await ended;
  assert.ok(!fs.existsSync(path.join(dir, "session", "session")), "the link is deleted");
  start(); await status("qr");
});
