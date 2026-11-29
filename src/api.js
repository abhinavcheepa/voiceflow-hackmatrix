import { useCallback, useEffect, useRef, useState } from "react";

// Empty = same origin: Vite proxies /api to the backend (vite.config.js). That
// is what lets a phone on the Wi-Fi use the app — "localhost:8000" on a phone
// is the phone. Set VITE_API_URL only to point at a backend elsewhere.
export const API = import.meta.env.VITE_API_URL ?? "";

// In-memory short-lived session token (never persisted in localStorage or VITE_* bundle).
// Primary session persistence uses the HttpOnly vf_session cookie set by POST /api/auth/login.
let _memoryToken = "";

export function getApiToken() {
  return _memoryToken;
}

export function setApiToken(token) {
  _memoryToken = token || "";
  window.dispatchEvent(new CustomEvent("voiceflow:token-change"));
}

export async function login(token, tenantId = "default") {
  const r = await fetch(`${API}/api/auth/login`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, tenant_id: tenantId }),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => null);
    throw new Error(detail?.detail ?? `${r.status} ${r.statusText}`);
  }
  const data = await r.json();
  setApiToken(data.sessionToken || "");
  window.dispatchEvent(new CustomEvent("voiceflow:refresh"));
  return data;
}

export async function logout() {
  _memoryToken = "";
  await fetch(`${API}/api/auth/logout`, { method: "POST", credentials: "include" }).catch(() => {});
  window.dispatchEvent(new CustomEvent("voiceflow:token-change"));
}

export async function requestResponse(path, options = {}) {
  const token = getApiToken();
  const headers = { ...options.headers };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const r = await fetch(`${API}${path}`, { credentials: "include", ...options, headers });
  if (r.status === 401) {
    window.dispatchEvent(new CustomEvent("voiceflow:unauthorized"));
  }
  if (!r.ok) {
    const detail = await r.json().catch(() => null);
    throw new Error(detail?.detail ?? `${r.status} ${r.statusText}`);
  }
  return r;
}

export async function request(path, options = {}) {
  const r = await requestResponse(path, options);
  return r.status === 204 ? null : r.json();
}

export const get = (path) => request(path);

export const post = (path, body) =>
  request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const put = (path, body) =>
  request(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const del = (path) =>
  request(path, {
    method: "DELETE",
  });

/**
 * GET `path`, polling every `pollMs` or reacting to SSE events and tab visibility.
 * Immediately refetches on reconnect or visibilitychange.
 */
export function useApi(path, initial, pollMs = 15000) {
  const [data, setData] = useState(initial);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const sequence = useRef(0);
  const applied = useRef(0);

  const load = useCallback(
    (signal) => {
      const version = ++sequence.current;
      return request(path, { signal })
        .then((d) => {
          if (signal?.aborted || version < applied.current) return;
          applied.current = version;
          setData(d);
          setError(null);
        })
        .catch((e) => {
          if (!signal?.aborted && version >= applied.current && e.name !== "AbortError") {
            applied.current = version;
            setError(e.message);
          }
        })
        .finally(() => {
          if (!signal?.aborted && version >= applied.current) setLoading(false);
        });
    },
    [path],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    load(ctrl.signal);

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        load(ctrl.signal);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    const onRefresh = () => {
      load(ctrl.signal);
    };
    window.addEventListener("voiceflow:refresh", onRefresh);

    let timer = null;
    if (pollMs) {
      timer = setInterval(() => {
        if (document.visibilityState === "visible") {
          load(ctrl.signal);
        }
      }, pollMs);
    }

    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("voiceflow:refresh", onRefresh);
      if (timer) clearInterval(timer);
      ctrl.abort();
      applied.current = ++sequence.current;
    };
  }, [load, pollMs]);

  const reload = useCallback(() => load(), [load]);
  return { data, error, loading, reload };
}
