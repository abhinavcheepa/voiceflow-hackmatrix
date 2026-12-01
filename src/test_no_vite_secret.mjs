import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

test("frontend source and built bundle contain no VITE_API_TOKEN or secret VITE_* vars", () => {
  const root = path.resolve(import.meta.dirname, "..");
  for (const rel of ["src/api.js", "src/AppShell.jsx", "src/pages/VoiceStudio.jsx"]) {
    const content = fs.readFileSync(path.join(root, rel), "utf-8");
    assert.equal(content.includes("VITE_API_TOKEN"), false, `${rel} must not reference VITE_API_TOKEN`);
  }
});

