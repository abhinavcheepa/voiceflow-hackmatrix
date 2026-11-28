import test from "node:test";
import assert from "node:assert/strict";
import express from "express";
import { createBridgeAuthMiddleware, isLoopbackAddress } from "./lock_utils.js";

const SECRET = "test-bridge-secret-32-chars-minimum!";

function buildApp() {
  const app = express();
  app.use(express.json());
  app.use(createBridgeAuthMiddleware(SECRET));
  app.get("/health", (_req, res) => res.json({ ok: true }));
  app.get("/status", (_req, res) => res.json({ status: "connected" }));
  app.get("/qr", (req, res) => {
    const remote = req.get("x-test-remote") || req.socket?.remoteAddress || "";
    if (!isLoopbackAddress(remote)) return res.status(403).json({ error: "qr is loopback-only" });
    res.json({ qr: "data:image/png;base64,abc" });
  });
  app.post("/send/text", (_req, res) => res.json({ ok: true }));
  app.post("/send/audio", (_req, res) => res.json({ ok: true }));
  app.post("/sync", (_req, res) => res.json({ ok: true }));
  app.post("/logout", (_req, res) => res.json({ ok: true }));
  app.post("/reset-recoveries", (_req, res) => res.json({ ok: true }));
  return app;
}

test("all protected wa-bridge endpoints reject missing or bad X-Bridge-Token", async () => {
  const app = buildApp();
  const server = app.listen(0, "127.0.0.1");
  await new Promise((resolve) => server.once("listening", resolve));
  const { port } = server.address();
  try {
    const health = await fetch(`http://127.0.0.1:${port}/health`);
    assert.equal(health.status, 200);

    for (const [method, path] of [
      ["GET", "/status"],
      ["GET", "/qr"],
      ["POST", "/send/text"],
      ["POST", "/send/audio"],
      ["POST", "/sync"],
      ["POST", "/logout"],
      ["POST", "/reset-recoveries"],
    ]) {
      const noTok = await fetch(`http://127.0.0.1:${port}${path}`, { method });
      assert.equal(noTok.status, 401, `${method} ${path} without token must be 401`);

      const badTok = await fetch(`http://127.0.0.1:${port}${path}`, {
        method,
        headers: { "X-Bridge-Token": "wrong" },
      });
      assert.equal(badTok.status, 401, `${method} ${path} with bad token must be 401`);

      const okTok = await fetch(`http://127.0.0.1:${port}${path}`, {
        method,
        headers: { "X-Bridge-Token": SECRET },
      });
      assert.equal(okTok.status, 200, `${method} ${path} with valid token must be 200`);
    }

    const nonLoopbackQr = await fetch(`http://127.0.0.1:${port}/qr`, {
      headers: { "X-Bridge-Token": SECRET, "x-test-remote": "10.0.0.5" },
    });
    assert.equal(nonLoopbackQr.status, 403);
  } finally {
    server.close();
  }
});
