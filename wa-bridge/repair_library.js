// npm brings whatsapp-web.js as it was published. Our repairs to it (PATCHES.md) go over it after every install;
// without them the QR code never appears.
import fs from "node:fs";
import path from "node:path";

const WRITTEN_FOR = "1.34.7";
const library = path.join(import.meta.dirname, "node_modules", "whatsapp-web.js");
const { version } = JSON.parse(fs.readFileSync(path.join(library, "package.json"), "utf-8"));
if (version !== WRITTEN_FOR) throw new Error(`The repairs are for whatsapp-web.js ${WRITTEN_FOR}, not ${version}: check them first (PATCHES.md)`);
fs.cpSync(path.join(import.meta.dirname, "repairs"), library, { recursive: true });
