/** The dashboard's logout, against a pretend whatsapp-web.js: no browser, no network, no real number. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const WORKER = fileURLToPath(new URL("./worker.js", import.meta.url));
const TOKEN = "test-token-".padEnd(40, "x");

const FAKE = `
import { EventEmitter } from "node:events";
import fs from "node:fs";
class Client extends EventEmitter {
  async initialize() {
    fs.mkdirSync(process.env.BRIDGE_SESSION_DIR + "/session", { recursive: true });
    fs.writeFileSync(process.env.BRIDGE_SESSION_DIR + "/session/login", "linked");
    this.info = { wid: { user: "910000000000" } };
    setImmediate(() => this.emit("ready"));
  }
  async logout() {
    if (process.env.PAGE_GONE) throw new Error("page gone");
    this.emit("disconnected", "LOGOUT"); // like Windows: the folder is still there afterwards
  }
  async destroy() {}
  async getState() { return "CONNECTED"; }
  async getChats() { return []; }
}
export default { Client, LocalAuth: class {}, MessageMedia: class {} };`;
const HOOK = `
import { registerHooks } from "node:module";
registerHooks({ resolve: (name, ctx, next) => name === "whatsapp-web.js"
  ? { url: new URL("./fake.mjs", import.meta.url).href, shortCircuit: true } : next(name, ctx) });`;

const freePort = () => new Promise((done) => {
  const s = net.createServer().listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => done(port)); });
});

async function logout(t, query, env = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wa-logout-"));
  fs.writeFileSync(path.join(dir, "fake.mjs"), FAKE);
  fs.writeFileSync(path.join(dir, "hook.mjs"), HOOK);
  const port = await freePort();
  const worker = spawn(process.execPath, [WORKER], {
    cwd: dir, stdio: "ignore",
    env: {
      ...process.env, ...env, NODE_OPTIONS: `--import=${pathToFileURL(path.join(dir, "hook.mjs")).href}`,
      WA_BRIDGE_TOKEN: TOKEN, BRIDGE_PORT: String(port), BRIDGE_TENANT: "t_test", BRIDGE_LOG: "test.log",
      BRIDGE_SESSION_DIR: path.join(dir, "s"), BRIDGE_BACKOFF_BASE_MS: "50", BACKEND_URL: "http://127.0.0.1:9",
    },
  });
  const ended = new Promise((done) => worker.on("exit", (code) => done(code)));
  t.after(async () => { worker.kill(); await ended; fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 }); });
  const call = (p, method) => fetch(`http://127.0.0.1:${port}${p}`, { method, headers: { "X-Bridge-Token": TOKEN } }).then((r) => r.json());
  for (let i = 0; ; i++) {
    if ((await call("/status").catch(() => ({}))).status === "connected") break;
    assert.ok(i < 100, "the worker never connected");
    await new Promise((r) => setTimeout(r, 100));
  }
  const answer = await call(`/logout${query}`, "POST");
  const code = await Promise.race([ended, new Promise((r) => setTimeout(r, 6000, "still running").unref())]);
  return { answer, code, linked: fs.existsSync(path.join(dir, "s", "session")) };
}

test("logout", { concurrency: true }, async (t) => {
  await Promise.all([
    t.test("unlink forgets the number and the worker does not start itself again", async (t) => {
      assert.deepEqual(await logout(t, "?wipe=true"), { answer: { ok: true, wiped: true, unlinked: true }, code: 0, linked: false });
    }),
    t.test("unlink says so when the phone could not be told", async (t) => {
      assert.deepEqual(await logout(t, "?wipe=true", { PAGE_GONE: "1" }), { answer: { ok: true, wiped: true, unlinked: false }, code: 0, linked: false });
    }),
    t.test("a plain logout keeps the link for the next start", async (t) => {
      assert.deepEqual(await logout(t, ""), { answer: { ok: true, wiped: false, unlinked: false }, code: 0, linked: true });
    }),
  ]);
});
