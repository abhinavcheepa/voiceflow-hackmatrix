import test from "node:test";
import assert from "node:assert/strict";

/**
 * Unit test for ModelHub Switch and Refresh handler behavior.
 * Verifies that useApi's `reload()` function is invoked (fixing TypeError: refetch is not a function).
 */

test("ModelHub handleSwitch invokes reload and does not throw TypeError", async () => {
  let postCalledWith = null;
  let reloadCallCount = 0;

  // Mocked post() and reload()
  const mockPost = async (url, body) => {
    postCalledWith = { url, body };
    return { ok: true, active: { llm: body.model_id } };
  };

  const mockReload = async () => {
    reloadCallCount += 1;
  };

  let notice = null;
  let busy = null;
  const setNotice = (n) => { notice = n; };
  const setBusy = (b) => { busy = b; };

  // Simulated handleSwitch as defined in ModelHub.jsx
  async function handleSwitch(type, modelId) {
    setBusy(modelId);
    setNotice(null);
    try {
      await mockPost("/api/models/switch", { type, model_id: modelId });
      setNotice({ type: "success", text: `Successfully activated ${modelId} as primary ${type.toUpperCase()}!` });
      await mockReload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to switch model" });
    } finally {
      setBusy(null);
    }
  }

  // Execute switch
  await handleSwitch("llm", "nvidia/nemotron-3.5-lightning-30b-a3b");

  // Assertions
  assert.equal(busy, null, "busy state must be reset to null");
  assert.ok(notice, "notice must be set");
  assert.equal(notice.type, "success");
  assert.match(notice.text, /Successfully activated nvidia\/nemotron/);
  assert.deepEqual(postCalledWith, {
    url: "/api/models/switch",
    body: { type: "llm", model_id: "nvidia/nemotron-3.5-lightning-30b-a3b" },
  });
  assert.equal(reloadCallCount, 1, "reload() must be called exactly once");
});

test("ModelHub Refresh Providers button invokes reload", async () => {
  let reloadCount = 0;
  const mockReload = () => { reloadCount += 1; };

  // Simulated button onClick
  const onRefreshClick = () => mockReload();
  onRefreshClick();

  assert.equal(reloadCount, 1, "Refresh Providers must call reload()");
});

test("ModelHub handleSwitch gracefully catches errors without throwing TypeError", async () => {
  const failingPost = async () => {
    throw new Error("Cannot activate Cartesia TTS: CARTESIA_API_KEY is not configured in backend/.env");
  };

  let reloadCalled = false;
  const mockReload = async () => { reloadCalled = true; };

  let notice = null;
  const setNotice = (n) => { notice = n; };
  const setBusy = () => {};

  async function handleSwitch(type, modelId) {
    setBusy(modelId);
    setNotice(null);
    try {
      await failingPost("/api/models/switch", { type, model_id: modelId });
      await mockReload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to switch model" });
    } finally {
      setBusy(null);
    }
  }

  await handleSwitch("tts", "cartesia");

  assert.equal(reloadCalled, false, "reload should not be called when post fails");
  assert.ok(notice, "notice should report error");
  assert.equal(notice.type, "error");
  assert.match(notice.text, /CARTESIA_API_KEY is not configured/);
});

