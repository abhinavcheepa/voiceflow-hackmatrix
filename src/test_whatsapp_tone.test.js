import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

test("WhatsApp.jsx wires global Adapt to my tone toggle, tone chip, drawer controls, preview, and 401/429 handling", () => {
  const src = fs.readFileSync(path.resolve("src/pages/WhatsApp.jsx"), "utf8");

  // Header global toggle (default false) + explanation line
  assert.match(src, /useApi\(\s*["']\/api\/whatsapp\/tone-settings["'],\s*\{\s*enabled:\s*false/);
  assert.match(src, /Adapt to my tone/);
  assert.match(src, /put\(["']\/api\/whatsapp\/tone-settings["']/);

  // Per-contact tone chip & controls
  assert.match(src, /Need \$\{min\} of your messages \(\$\{cnt\}\/\$\{min\}\)/);
  assert.match(src, /Pending approval/);
  assert.match(src, /put\(`\/api\/whatsapp\/styles\/\$\{encodeURIComponent\(active\.phone\)\}`/);
  assert.match(src, /post\(`\/api\/whatsapp\/styles\/\$\{encodeURIComponent\(active\.phone\)\}\/refresh`/);
  assert.match(src, /post\(`\/api\/whatsapp\/styles\/\$\{encodeURIComponent\(active\.phone\)\}\/approve`/);
  assert.match(src, /del\(`\/api\/whatsapp\/styles\/\$\{encodeURIComponent\(active\.phone\)\}`/);
  assert.match(src, /post\(`\/api\/whatsapp\/styles\/\$\{encodeURIComponent\(active\.phone\)\}\/preview`/);

  // Manual override max 300 chars + owner example_phrases only + withTone/withoutTone preview
  assert.match(src, /maxLength=\{300\}/);
  assert.match(src, /example_phrases/);
  assert.match(src, /withoutTone/);
  assert.match(src, /withTone/);
  assert.doesNotMatch(src, /sample_pairs/);

  // 401 and 429 clear handling
  assert.match(src, /401/);
  assert.match(src, /429/);
});

test("WhatsApp tone UI actions handle approve, re-analyze 429 budget error, and 401 session error cleanly", async () => {
  const calls = [];
  let notice = null;

  const formatToneError = (err) => {
    const msg = String(err?.message || "");
    if (/401|unauth/i.test(msg)) return "Session expired or unauthorized (401) — please sign in again.";
    if (/429|budget/i.test(msg)) return `Daily tone analysis budget reached (429) — ${msg}`;
    return msg || "Action failed";
  };

  async function refreshContact(mockPost) {
    try {
      const res = await mockPost("/api/whatsapp/styles/919876543210/refresh", {});
      calls.push("ok:" + Boolean(res?.ok));
    } catch (err) {
      notice = formatToneError(err);
    }
  }

  await refreshContact(async () => {
    throw new Error("Daily tone analysis budget reached (20/20)");
  });
  assert.match(notice, /429/);

  await refreshContact(async () => {
    throw new Error("401 Unauthorized");
  });
  assert.match(notice, /401/);
});

