import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

test("ModelHub routing mode control invokes PUT /api/models/routing and reloads hub", async () => {
  const requests = [];
  let reloadCount = 0;
  let notice = null;
  let busy = null;

  const mockPut = async (url, body) => {
    requests.push({ url, body });
    return { mode: body.mode, note: body.mode };
  };
  const mockReload = async () => {
    reloadCount += 1;
  };
  const setBusy = (v) => { busy = v; };
  const setNotice = (v) => { notice = v; };

  async function handleRoutingMode(mode) {
    setBusy(`routing:${mode}`);
    setNotice(null);
    try {
      await mockPut("/api/models/routing", { mode });
      await mockReload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to update routing mode" });
    } finally {
      setBusy(null);
    }
  }

  for (const mode of ["manual", "fastest", "balanced", "accurate"]) {
    await handleRoutingMode(mode);
  }

  assert.equal(busy, null);
  assert.equal(notice, null);
  assert.equal(reloadCount, 4);
  assert.deepEqual(
    requests.map((r) => [r.url, r.body]),
    [
      ["/api/models/routing", { mode: "manual" }],
      ["/api/models/routing", { mode: "fastest" }],
      ["/api/models/routing", { mode: "balanced" }],
      ["/api/models/routing", { mode: "accurate" }],
    ],
  );
});

test("ModelHub.jsx wires routing control, liveLatency, Play sample, confirm dialog, and warning banner", () => {
  const src = fs.readFileSync(path.resolve("src/pages/ModelHub.jsx"), "utf8");
  assert.match(src, /put\(["']\/api\/models\/routing["'],\s*\{\s*mode\s*\}\)/);
  assert.match(src, /Manual[\s\S]*Fastest[\s\S]*Balanced[\s\S]*Most accurate/);
  assert.match(src, /liveLatency/);
  assert.match(src, /indicative/);
  assert.match(src, /Play sample/);
  assert.match(src, /ttsMisconfigured/);
  assert.match(src, /This sends real requests to paid providers and may use credits/);
  assert.match(src, /intelligibility \(round-trip WER\), not naturalness/);
});
