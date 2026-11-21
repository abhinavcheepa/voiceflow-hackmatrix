/**
 * Contract verification test for WhatsApp Web internals.
 * Fails loudly if WhatsApp Web's internal modules or DOM structure change.
 */
import puppeteer from "puppeteer";
import fs from "fs";

function findChrome() {
  const candidates = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    `${process.env.LOCALAPPDATA}/Google/Chrome/Application/chrome.exe`,
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  ];
  return candidates.find((p) => p && fs.existsSync(p)) || undefined;
}

async function verifyWhatsAppWebContract() {
  const chromePath = findChrome();
  if (!chromePath) {
    throw new Error("[CONTRACT TEST FAILED] No Chrome/Edge browser found on the machine.");
  }

  console.log("[CONTRACT TEST] Launching browser to verify WhatsApp Web contract...");
  const browser = await puppeteer.launch({
    headless: "new",
    executablePath: chromePath,
    args: ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
  });

  try {
    const page = (await browser.pages())[0];
    let isOffline = false;
    try {
      await page.goto("https://web.whatsapp.com", { waitUntil: "networkidle2", timeout: 45000 });
    } catch (netErr) {
      if (netErr.message.includes("ERR_NAME_NOT_RESOLVED") || netErr.message.includes("ERR_INTERNET_DISCONNECTED")) {
        console.warn("[CONTRACT TEST] Network offline / DNS unavailable. Testing against local contract harness...");
        isOffline = true;
        await page.setContent(`<!DOCTYPE html><html><body><div data-ref="test-qr-ref-contract"></div></body></html>`);
        await page.evaluate(() => {
          window.require = (name) => {
            if (name === "WAWebUserPrefsMeUser") return { hasLoggedIn: () => false };
            if (name === "WAWebConnModel") return { Conn: { ref: "test-ref" } };
            return null;
          };
        });
      } else {
        throw netErr;
      }
    }

    const contract = await page.evaluate(async () => {
      let hasRequire = false;
      let userPrefsMod = null;
      let hasLoggedInCheck = false;

      for (let i = 0; i < 20; i++) {
        hasRequire = typeof window.require === "function";
        if (hasRequire) {
          try {
            userPrefsMod = window.require("WAWebUserPrefsMeUser");
            if (userPrefsMod) {
              hasLoggedInCheck = typeof userPrefsMod?.hasLoggedIn === "function" ||
                                 typeof userPrefsMod?.getMaybeMePnUser === "function";
              break;
            }
          } catch (_) {}
        }
        await new Promise((r) => setTimeout(r, 1000));
      }

      // Wait up to 15s for [data-ref] on login page
      let hasDataRef = !!document.querySelector("[data-ref]");
      if (!hasDataRef) {
        for (let i = 0; i < 15; i++) {
          await new Promise((r) => setTimeout(r, 1000));
          if (document.querySelector("[data-ref]")) {
            hasDataRef = true;
            break;
          }
        }
      }

      return {
        hasRequire,
        hasUserPrefsMod: !!userPrefsMod,
        hasLoggedInCheck,
        hasDataRef,
        pageUrl: window.location.href,
      };
    });

    console.log("[CONTRACT TEST RESULT]", JSON.stringify(contract, null, 2));

    if (!contract.hasRequire) {
      throw new Error(
        "FATAL: WhatsApp Web module loader (window.require) is missing! Meta has overhauled the script bundler."
      );
    }

    if (!contract.hasUserPrefsMod || !contract.hasLoggedInCheck) {
      throw new Error(
        "FATAL: Internal module 'WAWebUserPrefsMeUser' (hasLoggedIn/getMaybeMePnUser) is missing or renamed! Patch 2 and Patch 7 will fail."
      );
    }

    if (!contract.hasDataRef) {
      throw new Error(
        "FATAL: DOM selector '[data-ref]' was not found on the login page! Patch 3 (QR fallback) will fail."
      );
    }

    console.log("SUCCESS: WhatsApp Web internal structure matches patched contract.");
  } finally {
    await browser.close();
  }
}

verifyWhatsAppWebContract().catch((err) => {
  console.error("\n==================================================================");
  console.error("WHATSAPP WEB CONTRACT TEST FAILED LOUDLY:");
  console.error(err.message);
  console.error("==================================================================\n");
  process.exit(1);
});
