# WhatsApp-Web.js Patch Manifest & Fragility Analysis

## Pinned Package Version
- **Package**: `whatsapp-web.js`
- **Pinned Version**: `1.34.7` (enforced as exact version without caret `^` in `wa-bridge/package.json`)

## How the repairs get in
- The repaired files are kept in `wa-bridge/repairs/`. After every `npm install` or `npm ci`, `repair_library.js` copies them over the library. Do not edit `node_modules`: change the file in `repairs/` and run `npm install`.
- If the library has another version than `1.34.7`, the install stops with a message. Take the new version's files, put the repairs in again, then change the version in `repair_library.js`.
- To see exactly what we changed: `npm pack whatsapp-web.js@1.34.7`, unpack it, and compare its `src` with `repairs/src`. The library is under the Apache 2.0 licence.

## Newer versions of the libraries underneath
`whatsapp-web.js` 1.34.7 asks for old versions of `puppeteer`, `unzipper`, `archiver` and `minimatch` with known security holes. `overrides` in `package.json` brings the safe ones. `puppeteer` 26 needs Node.js 22.12 or newer and has no `browser.isConnected()` any more, so our `Client.js` reads `browser.connected`.

After any change of a library run `node --test test_pretend_whatsapp.test.js`. It starts the real bridge with a real Chrome in front of a pretend WhatsApp page: QR code, linking, messages, voice notes, sending, restart and logout, without an account or the internet.

---

## Patches Applied to Support Modern WhatsApp Web (2.3000.x+)

### Patch 1: Modern Headless Mode (`headless: "new"`)
- **File**: `wa-bridge/index.js` (line 127)
- **Problem**: Legacy Chromium headless (`headless: true`) fails to execute modern WebCrypto and GPU canvas operations on updated WhatsApp Web bundles, keeping the login page permanently stuck on `loading-spinner`.
- **Fix**: Configured Puppeteer with `headless: "new"` to run the modern Chrome headless runtime.

### Patch 2: Authentication Detection via `WAWebUserPrefsMeUser`
- **File**: `wa-bridge/node_modules/whatsapp-web.js/src/Client.js` (lines 146–186)
- **Problem**: Modern WhatsApp Web (version 2.3000.x+) removed or renamed `WAWebSocketModel`. Because `Client.js` checked `if (!wsModel || !wsModel.Socket) return false;`, `needAuthentication` evaluated to `false`. As a result, the QR code generation was completely skipped, and the client hung waiting for a sync event that would never arrive.
- **Fix**: Query `window.require('WAWebUserPrefsMeUser')`. Check if `hasLoggedIn()` returns true or if `getMaybeMePnUser()` / `getMaybeMeLidUser()` return an active identity. If none is present, `needAuthentication` returns `true` (needs QR code).

### Patch 3: QR Pairing String Extraction Fallback via DOM `[data-ref]`
- **File**: `wa-bridge/node_modules/whatsapp-web.js/src/Client.js` (lines 255–290)
- **Problem**: Internal call `window.AuthStore.RegistrationUtils.waSignalStore.getRegistrationInfo()` threw `Invariant Violation: Minified invariant #56356` because WhatsApp Web's internal signal tables are uninitialized when the landing page loads.
- **Fix**: Modern WhatsApp Web renders the raw QR data URI / ref directly in the DOM on `document.querySelector('[data-ref]').getAttribute('data-ref')`. Added a DOM poller and MutationObserver that reads `[data-ref]` and dispatches `window.onQRChangedEvent(ref)`.

### Patch 4: Safe Module Resolution in `AuthStore.js`
- **File**: `wa-bridge/node_modules/whatsapp-web.js/src/util/Injected/AuthStore/AuthStore.js`
- **Problem**: Direct call `window.require('WAWebSocketModel').Socket` threw `TypeError: Cannot read properties of null (reading 'Socket')`.
- **Fix**: Wrapped in a safe module resolver `getMod(name)` with null guards across internal exports.

### Patch 5: `getState()` Crash Guard
- **File**: `wa-bridge/node_modules/whatsapp-web.js/src/Client.js` (lines 1991–2015)
- **Problem**: Calling `client.getState()` while the page is navigating or when `Socket` is uninitialized threw unhandled exceptions, triggering watchdog kills.
- **Fix**: Protected with try/catch and optional chaining to safely return `null` during transient states.

### Patch 6: Watchdog & Recovery QR-State Exemption
- **File**: `wa-bridge/index.js` (lines 310–315, line 358)
- **Problem**: During startup, if the bridge transitioned to status `"qr"`, `recover()` was waiting for `state.me` to be populated within `READY_GRACE_MS` (120s). Because the user has not yet scanned the QR code, `state.me` is null, causing `recover()` to log `"ready never fired after recovery"` and kill the browser in an endless restart loop.
- **Fix**: Exempted `state.status === "qr"` and `state.status === "starting"` from watchdog heartbeat failure and recovery relaunch. The bridge stays alive waiting for the QR code to be scanned.

### Patch 7: Post-Scan Sync Detection via `WAWebUserPrefsMeUser`
- **File**: `wa-bridge/node_modules/whatsapp-web.js/src/Client.js` (lines 450–470)
- **Problem**: `sock.on('change:hasSynced')` does not fire if `sock` is missing.
- **Fix**: Added an interval polling `window.require('WAWebUserPrefsMeUser')` for `hasLoggedIn()` or truthy `getMaybeMePnUser()` / `getMaybeMeLidUser()`. When the user scans the QR code and login succeeds, it dispatches `window.onAppStateHasSyncedEvent()` immediately.

---

## Fragility Warning

> [!WARNING]
> **THESE PATCHES ARE INHERENTLY FRAGILE.**
> WhatsApp Web is a closed, proprietary single-page application that Meta actively updates weekly without a public API or stability guarantees. Any future bundle release by Meta that renames `WAWebUserPrefsMeUser`, modifies the DOM attribute `[data-ref]`, or alters internal login redirects will cause these hooks to fail.
> For production environments requiring guaranteed zero-maintenance uptime, use the official Meta Cloud API (`WHATSAPP_PROVIDER=meta`).
