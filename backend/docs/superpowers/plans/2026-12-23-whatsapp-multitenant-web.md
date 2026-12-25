# Per-business WhatsApp (web / wa-bridge) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let each business (tenant) link its own WhatsApp number via its own wa-bridge session, so incoming messages and replies stay isolated per business — no collision into the owner's inbox.

**Architecture:** The app is already DB-per-tenant (`db.tenant_db_path` + a per-request `set_active_db_path`). The fix has two halves: (1) the Node bridge runs one whatsapp-web.js client **per tenant** (own session folder, own QR/pairing), keyed by an `X-Tenant-Id` header; (2) the backend tags every bridge call with the logged-in tenant, and wraps each **incoming** webhook in that tenant's active DB — so `whatsapp.handle` writes conversations/settings/agent into the right business's file automatically.

**Tech Stack:** Node (Express, whatsapp-web.js v1.34.7, LocalAuth), Python (FastAPI, httpx, SQLCipher-per-tenant), React (Vite) frontend already in place.

**Spec:** this file's design was approved in-chat (2026-12-23). Summary: "Per-business WhatsApp (Chrome/web)" — bridge multi-session, incoming routed to the receiving business, reply from that business's number, hard cap of N live sessions on the laptop, official-API / hosting / autoscale explicitly out of scope.

## Global Constraints

- whatsapp-web.js stays at the installed **1.34.7** (`requestPairingCode(phone)` already used); no bridge dependency bumps.
- Bridge auth unchanged: global `X-Bridge-Token` middleware, only `/health` open. The new `X-Tenant-Id` is **in addition**, never replaces the token.
- Tenant id format is already sanitised by `db.tenant_db_path` (`[^A-Za-z0-9_-]` stripped); the bridge must apply the **same** sanitisation before using it as a LocalAuth `clientId` / folder name.
- Hard cap live sessions: env `MAX_WA_SESSIONS`, default **3**. Beyond it, a new link request is refused with a clear message, not a crash.
- No live-WhatsApp test runs from the assistant (ban/safety). WhatsApp-dependent steps are verified by the user on their phone; everything else gets a compile/`node --check`/assert self-check.
- Backend restart is the user's action (auto-mode). Bridge is started by the user (`npm start`).

## Review Focus

1. **Missing `X-Tenant-Id` on a bridge call** → must 400 at the bridge (not silently act on a default session). Pinned in Task 1.
2. **Incoming POST with an unknown/empty tenant** → backend must drop it, not write to the owner's DB. Pinned in Task 4.
3. **Reply going out from the wrong number** (handle() outbound not carrying the tenant) → pinned in Task 2 (contextvar) + Task 4 self-check asserts the send targets the same tenant.
4. **4th business linking while 3 are live** → refused with a readable error, existing 3 unaffected. Pinned in Task 1.
5. **Tenant id with path characters** (`../`) reaching the bridge filesystem → sanitisation self-check in Task 1.

---

### Task 1: Bridge — one whatsapp-web.js client per tenant

**Files:**
- Modify: `wa-bridge/index.js`

**Interfaces:**
- Produces: every HTTP route now requires header `X-Tenant-Id: <tenant>` (except `/health`). `onIncoming`/`saveHistory` POST to the backend with `X-Tenant-Id` set to that session's tenant.
- Consumes: nothing new.

- [ ] **Step 1:** Replace the module-level `client`, `state`, `currentQr`, `history`, `seen`, `inFlight`, `pendingPairPhone`, `pairingRequested`, `linkedAt`, `watchdog` with a `sessions = new Map()` and a `getSession(tenant)` that lazily builds one record per tenant: its own `Client({ authStrategy: new LocalAuth({ clientId: safeTenant }) })`, own `state`/`currentQr`/`history`/`seen`/`inFlight`, and wires the same `client.on(...)` handlers (qr, ready, auth_failure, disconnected, message, message_create) scoped to that record. `safeTenant = tenant.replace(/[^A-Za-z0-9_-]/g, "")`; reject empty.
- [ ] **Step 2:** `getSession` refuses to create a new client once `sessions.size >= MAX_WA_SESSIONS` (env, default 3) — throw a typed error carrying a readable message.
- [ ] **Step 3:** Add an Express middleware (after the token middleware, before routes, skipping `/health`) that reads `X-Tenant-Id`, 400s if missing/blank, and attaches the sanitised tenant to `req`. Each route uses `getSession(req.tenant)` instead of the old globals; a route that must not auto-create (e.g. `/send/*`, `/logout`, `/sync`) uses an existing session only and 409s if none/!connected (the cap error from Step 2 surfaces here for `/pair` and `/status`).
- [ ] **Step 4:** In `onIncoming` and `saveHistory`, include the session's tenant as `X-Tenant-Id` on the POST to `/api/whatsapp/web/incoming` and `/api/whatsapp/web/history`.
- [ ] **Step 5 (check):** `node --check wa-bridge/index.js`. Then a throwaway node self-check (no WhatsApp connect) that calls `getSession("a")`, `getSession("b")` → 2 distinct records; `getSession("../x")` → folder id has no `.`/`/`; creating a 4th distinct tenant with `MAX_WA_SESSIONS=3` throws the cap error. Expected: all assertions pass.
- [ ] **Step 6:** Commit.

### Task 2: Backend `whatsapp_web.py` — carry the tenant to the bridge

**Files:**
- Modify: `backend/whatsapp_web.py`
- Modify: `backend/db.py` (add a `current_tenant` contextvar next to `_active_db_path`)

**Interfaces:**
- Produces: `db.set_active_tenant(tenant)` / `db.current_tenant() -> str` (contextvar, default "default"); `whatsapp_web._headers()` adds `X-Tenant-Id: db.current_tenant()`.
- Consumes: Task 1's `X-Tenant-Id` requirement.

- [ ] **Step 1:** In `db.py`, add `_active_tenant: ContextVar[str] = ContextVar(..., default="default")` with `set_active_tenant` / `reset_active_tenant` / `current_tenant`, mirroring the existing `_active_db_path` helpers.
- [ ] **Step 2:** In `whatsapp_web.py`, change `_headers()` to also set `"X-Tenant-Id": db.current_tenant()` (import db). Every existing function already routes through `_headers()`, so all bridge calls inherit it — no per-function signature change.
- [ ] **Step 3 (check):** `py_compile` both files. Assert self-check: with `db.set_active_tenant("t_abc")`, `whatsapp_web._headers()["X-Tenant-Id"] == "t_abc"`; default is "default". Expected: pass.
- [ ] **Step 4:** Commit.

### Task 3: Backend request path — set the tenant from the logged-in session

**Files:**
- Modify: `backend/auth.py` (the middleware at ~L504 that already sets `active_db_path`)

**Interfaces:**
- Consumes: `db.set_active_tenant` (Task 2).
- Produces: during any authenticated request, `db.current_tenant()` == the caller's tenant, so the WhatsApp API endpoints (`/link`, `/pair`, `/logout`, `/send`, `/status`, `/sync`) already thread the right tenant to the bridge with no per-endpoint edit.

- [ ] **Step 1:** Where the middleware does `tok = db.set_active_db_path(db.tenant_db_path(tenant))`, also `ttok = db.set_active_tenant(tenant)`; reset both in the `finally`.
- [ ] **Step 2 (check):** `py_compile`. Confirm (grep) no WhatsApp endpoint still relies on a hard-coded tenant. Expected: clean.
- [ ] **Step 3:** Commit.

### Task 4: Backend incoming — route each message to its business (the collision fix)

**Files:**
- Modify: `backend/main.py` (`whatsapp_web_incoming`, `whatsapp_web_history`)

**Interfaces:**
- Consumes: Task 1's `X-Tenant-Id` on the POST; `db.set_active_db_path` / `db.set_active_tenant`; a tenant-exists check.
- Produces: `whatsapp.handle` runs with the receiving business's DB + tenant active.

- [ ] **Step 1 (test first):** In an in-process test (no live WhatsApp), post two fake incoming payloads with `X-Tenant-Id` of two tenants; assert each tenant's own DB file has exactly its own conversation and the other's is absent. Also assert an incoming with a blank/unknown tenant is dropped (no write to the owner's DB).
- [ ] **Step 2:** Run it → FAIL (handler ignores tenant today).
- [ ] **Step 3:** In `whatsapp_web_incoming`/`whatsapp_web_history`, read `X-Tenant-Id`; reject (204/400, no write) if blank or not a known tenant (`db.tenant_exists(tenant)` — add a tiny helper querying platform.db `users`, cache not needed). Wrap the `whatsapp.handle` task so it runs with `set_active_db_path(tenant_db_path(tenant))` + `set_active_tenant(tenant)` and resets after. (Because `tasks.add_task` runs after the request context, set the context *inside* a small async wrapper, not via the request middleware.)
- [ ] **Step 4:** Run the test → PASS.
- [ ] **Step 5:** Commit.

### Task 5: Frontend — confirm per-business linking surfaces correctly

**Files:**
- Verify (likely no change): `voiceflow-webapp/src/pages/WhatsApp.jsx`

**Interfaces:**
- Consumes: the API already sends the session token, so `/api/whatsapp/*` now act on the caller's tenant automatically.

- [ ] **Step 1:** Read the WhatsApp page's link/status/pair calls; confirm none hard-code a tenant or assume a single global session. If any does, fix minimally.
- [ ] **Step 2 (check):** `npm run build`; copy to `backend/webui`. Expected: build OK.
- [ ] **Step 3:** Commit.

### Task 6: Live verification (user) — the part only the phone can prove

- [ ] **Step 1:** User starts the bridge (`npm start`) with `MAX_WA_SESSIONS` set, backend restarted.
- [ ] **Step 2:** Log in as business A, link number A (QR or pairing). Log in as business B (different account), link number B.
- [ ] **Step 3:** Message number A from an outside phone → appears only in A's dashboard; reply comes from number A. Repeat for B. Confirm no cross-over.

## Known limits (intentional)

- `shortcut:` `whatsapp.rate_limiter` is a single in-memory object → send-rate counters are shared across tenants. Upgrade: key it by tenant when more than one business sends heavily.
- Hard cap `MAX_WA_SESSIONS` (3) — the laptop constraint the user accepted; raise only on real hosting.
- Official Cloud API path, autoscaling, and hosting are out of scope.

## Execution ledger

- **Pre-flight:** shared interfaces — Task 2 produces `X-Tenant-Id`/`current_tenant` consumed by Tasks 1,3,4; Task 1 produces the `X-Tenant-Id` requirement consumed by Task 4's incoming. Checked consistent.
- **Ruling R1 (Task 1):** process-per-tenant (new `index.js` manager + `worker.js` = the old bridge) instead of one process with an in-process client map. Why: the bridge recovers by restarting its own process; an in-process whatsapp-web.js rebuild does not reliably recover (worker.js comments). Cost if wrong: more node processes (light vs Chrome), and a worker that self-relaunches becomes detached from the manager (orphan on manager restart) — acceptable for ≤3 sessions.
- **Ruling R2 (Task 1):** added manager-handled `POST /start` and made plain `GET /status`/`/qr` NOT spawn a worker. Why: dashboards poll /status constantly; spawning Chrome on a poll would hit the 3-session cap just from people viewing the page (and worsen the slowness we just fixed). Needs a backend `/api/whatsapp/start` (Task 3/4) + a frontend "Connect" button (Task 5). Cost if wrong: one extra endpoint + button.
- **Ruling R3 (Task 1):** `wa-bridge/` is not a git repo, so Task 1 produces no commit — files changed on disk (index.js→worker.js copy, new index.js manager, new pool.js). Offer a bridge backup (git init + push) at the end.
- **Task 1: complete** — files: wa-bridge/{index.js (manager), worker.js (ex-bridge, +X-Tenant-Id tagging), pool.js (new)}. Checks: `node --check` on all three OK; pool self-check (distinct ports, reuse, cap→429, sanitise `../x`→`x`, blank→400) all passed. No commit (R3).
- **Task 2: complete** — db.current_tenant contextvar; whatsapp_web._headers() sends X-Tenant-Id. py_compile OK; self-check (header threads to "t_abc"/"default") passed. Commit 5d5d111.
- **Task 3: complete** — auth middleware sets current_tenant per request (owner included). py_compile OK. Commit (phase3).
- **Task 4: complete** — db.tenant_exists(); /web/incoming + /web/history read X-Tenant-Id, reject unknown, run under the tenant's DB. test_wa_multitenant.py RED (tenant_exists missing) → GREEN (isolation + validation). Commit (phase4).
- **Ruling R4 (Task 5):** manager auto-reconnects already-linked tenants on boot (scans `<SESSION_ROOT>/<tenant>/session`, skips legacy `.session/session`). Why: otherwise every restart shows all businesses offline until manual Connect. Cost if wrong: re-spawns up to the cap on boot.
- **Task 5: complete** — backend /api/whatsapp/start + whatsapp_web.start_link(); web UI "Connect" button (number form also works from offline); R4 auto-reconnect; rebuilt webui. node --check + py_compile + npm build OK; phase4 test re-passed. Commit (phase5).
- **Final review: self-review (no subagent — native execution, not requested).**
- **Final: fixed** manager /logout killed the worker but not its pool entry → slot leaked + relink broke. Added pool.remove(), called from killWorker. pool remove self-check (cap holds, remove frees slot, relink works) passed. Bridge not in repo → on disk (R3).
- **Final: Ruling R6 (deferred)** — the reply sweep (whatsapp.answer_pending / sweep_forever, retries failed/unanswered replies) runs with no tenant context → only the owner DB. Non-owner businesses' *failed* replies won't auto-retry (normal replies are fine; this is only the retry safety-net, and only in full-live mode, not safe mode). Why deferred: it's a pre-existing single-tenant design, not the collision bug, and the live test doesn't depend on it. Cost if wrong: a non-owner business's failed auto-reply stays "failed" instead of being retried. Follow-up: loop answer_pending over all tenants (platform users + default) with each tenant's context set.
- **Review Focus recheck:** (1) missing X-Tenant-Id → manager 400 ✓; (2) unknown tenant incoming → _bridge_tenant 400, tested ✓; (3) reply from right number → _handle_in_tenant sets current_tenant across awaits ✓; (4) 4th over cap → 429, tested ✓; (5) path chars in tenant → safeTenant strips, tested ✓.
- **Task 6:** user live-test only (cannot run live WhatsApp here).
