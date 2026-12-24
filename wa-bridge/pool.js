/**
 * Per-tenant worker tracking for the multi-session manager.
 *
 * One WhatsApp number per worker process. This just maps a tenant to its
 * worker's port and enforces the machine-wide session cap; the manager owns
 * the actual spawning. Pure and injectable so it can be tested without Chrome.
 */

/** Strip a tenant id to a safe filename/clientId — same rule as the backend's
 *  db.tenant_db_path, so a tenant with path characters can never escape. */
export function safeTenant(t) {
  return String(t || "").replace(/[^A-Za-z0-9_-]/g, "");
}

/**
 * @param max       most workers allowed live at once (the laptop limit)
 * @param basePort  first worker port; each new tenant gets the next one
 * @param spawnWorker (safeTenant, port) => void — called once per new tenant
 */
export function makePool({ max, basePort, spawnWorker }) {
  const workers = new Map(); // safeTenant -> { port }
  let nextPort = basePort;

  return {
    size: () => workers.size,
    get: (tenant) => workers.get(safeTenant(tenant)),

    /** Drop a tenant (e.g. after unlink) so its session slot is freed and a
     *  later ensure() spawns a fresh worker instead of reusing a dead port. */
    remove: (tenant) => workers.delete(safeTenant(tenant)),

    /** Return this tenant's worker, spawning it if new. Throws {code} on a bad
     *  tenant (400) or when the cap is already reached (429). */
    ensure(tenant) {
      const safe = safeTenant(tenant);
      if (!safe) throw Object.assign(new Error("X-Tenant-Id required"), { code: 400 });
      const existing = workers.get(safe);
      if (existing) return existing;
      if (workers.size >= max) {
        throw Object.assign(
          new Error(`Is machine par ek saath sirf ${max} WhatsApp chal sakte hain. Kisi ko unlink karein ya hosting par shift karein.`),
          { code: 429 }
        );
      }
      const port = nextPort++;
      const w = { port };
      workers.set(safe, w);
      spawnWorker(safe, port);
      return w;
    },
  };
}
