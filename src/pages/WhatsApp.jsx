import { useCallback, useEffect, useRef, useState } from "react";
import {
  Mic,
  Send,
  Play,
  MessageSquare,
  AlertTriangle,
  QrCode,
  LogOut,
  RefreshCw,
  X,
} from "lucide-react";
import { Card, EmptyState, ErrorNote, Waveform } from "../ui.jsx";
import { API, useApi, post, put } from "../api.js";

/** Small switch. `on` drives the colour; the label sits outside. */
function Toggle({ on, onChange, disabled, title }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      title={title}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className={`relative h-5 w-9 shrink-0 rounded-full transition disabled:opacity-40 ${
        on ? "bg-aqua" : "bg-panel-2 ring-1 ring-line"
      }`}
    >
      <span
        className={`absolute top-0.5 size-4 rounded-full bg-white transition-all ${
          on ? "left-[1.125rem]" : "left-0.5"
        }`}
      />
    </button>
  );
}

const LINK_TEXT = {
  starting: "Bridge starting…",
  qr: "Scan to connect",
  connected: "Connected",
  disconnected: "Disconnected — restart the bridge",
  auth_failure: "WhatsApp rejected the login",
  offline: "Bridge not running",
};

/**
 * Shown until a number is linked. Only relevant for the WhatsApp Web provider —
 * the Meta Cloud API has no QR step.
 */
function LinkPanel({ link, onChanged }) {
  if (!link || link.provider !== "web" || link.status === "connected") return null;

  return (
    <div className="border-b border-line p-5">
      <p className="flex items-center gap-2 text-sm font-medium">
        <QrCode className="size-4 text-violet-soft" />
        {LINK_TEXT[link.status] ?? link.status}
      </p>

      {link.qr ? (
        <>
          <img
            src={link.qr}
            alt="WhatsApp QR code"
            className="mt-4 w-full max-w-[200px] rounded-xl bg-white p-2"
          />
          <p className="mt-3 text-xs leading-relaxed text-dim">
            WhatsApp → Settings → Linked devices → Link a device
          </p>
        </>
      ) : (
        <p className="mt-2 text-xs leading-relaxed text-dim">
          {link.status === "offline" ? (
            <>
              Start it with <code className="font-mono">npm start</code> in{" "}
              <code className="font-mono">wa-bridge/</code>.
            </>
          ) : (
            link.error || "Waiting for the bridge…"
          )}
        </p>
      )}

      <p className="mt-3 rounded-lg border border-saffron/25 bg-saffron/5 px-3 py-2 text-[11px] leading-relaxed text-saffron">
        Use a dedicated number. Driving WhatsApp Web is against WhatsApp's terms
        and numbers can be banned.
      </p>
      {link.status === "connected" && (
        <button
          onClick={() => post("/api/whatsapp/logout", {}).then(onChanged)}
          className="mt-3 flex items-center gap-1.5 text-xs text-dim transition hover:text-white"
        >
          <LogOut className="size-3" /> Unlink
        </button>
      )}
    </div>
  );
}

function Bubble({ m }) {
  const mine = m.from === "us";
  return (
    <div className={`flex ${mine ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[78%] rounded-2xl px-3.5 py-2.5 text-sm ${
          m.failed
            ? "rounded-tr-sm bg-saffron/10 ring-1 ring-saffron/30"
            : mine
              ? "rounded-tr-sm bg-violet/20 ring-1 ring-violet/30"
              : "rounded-tl-sm bg-panel-2 ring-1 ring-line"
        }`}
      >
        {m.type === "voice" && !m.failed && (
          <div className="mb-2 flex items-center gap-2.5">
            <Play className="size-3.5 shrink-0 text-violet-soft" />
            <Waveform bars={14} active={false} className="h-4" />
            <span className="shrink-0 text-xs text-dim">
              0:{String(m.seconds ?? 0).padStart(2, "0")}
            </span>
          </div>
        )}
        <p
          className={
            m.failed
              ? "flex items-start gap-2 text-saffron"
              : m.type === "voice"
                ? "text-dim italic"
                : ""
          }
        >
          {m.failed && <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />}
          {m.text}
        </p>
        <p className="mt-1 text-right text-[10px] text-dim">
          {m.time}
          {mine && m.type === "voice" && !m.failed && " · cloned voice"}
        </p>
      </div>
    </div>
  );
}

export default function WhatsApp() {
  const { data: conversations, error, reload } = useApi("/api/conversations", [], 5000);
  const { data: link, reload: reloadLink } = useApi("/api/whatsapp/link", null, 5000);
  const { data: waStatus, reload: reloadWaStatus } = useApi("/api/whatsapp/status", null, 5000);
  const { data: autoReply, reload: reloadAuto } = useApi("/api/whatsapp/auto-reply", null, 0);
  const { data: decisions, reload: reloadDecisions } = useApi("/api/whatsapp/decisions", [], 5000);
  const [showDecisions, setShowDecisions] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [activeId, setActiveId] = useState(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [importing, setImporting] = useState(false);
  const [imported, setImported] = useState(null);
  const [allowlist, setAllowlist] = useState("");
  const [allowlistSaved, setAllowlistSaved] = useState(false);
  const [dismissedError, setDismissedError] = useState(null);
  const allowlistRef = useRef(allowlist); // latest value for unload handler
  const saveTimerRef = useRef(null);

  // Keep the ref in sync so the unload handler always has the latest value.
  useEffect(() => { allowlistRef.current = allowlist; }, [allowlist]);

  // Clear the import result on its own — it used to sit there until a reload,
  // which made a one-off message look like a permanent fault.
  useEffect(() => {
    if (!imported) return;
    const t = setTimeout(() => setImported(null), imported.ok ? 5000 : 10000);
    return () => clearTimeout(t);
  }, [imported]);

  useEffect(() => {
    if (autoReply?.allowlist) setAllowlist(autoReply.allowlist.join("\n"));
  }, [autoReply?.allowlist]);

  // Debounced save: 800ms after the user stops typing, persist the allowlist.
  const saveAllowlist = useCallback((value) => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      put("/api/whatsapp/allowlist", { numbers: value })
        .then(() => {
          setAllowlistSaved(true);
          setTimeout(() => setAllowlistSaved(false), 2000);
          reloadAuto();
        })
        .catch(() => {});
    }, 800);
  }, [reloadAuto]);

  // Save on page close/refresh so edits are never lost.
  useEffect(() => {
    const onUnload = () => {
      // navigator.sendBeacon doesn't support PUT, so use a sync XHR.
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `${API}/api/whatsapp/allowlist`, false);
      xhr.setRequestHeader("Content-Type", "application/json");
      xhr.send(JSON.stringify({ numbers: allowlistRef.current }));
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, []);

  /** History only — the backend stores these without running the agent. */
  async function importChats() {
    setImporting(true);
    setImported(null);
    try {
      const r = await post("/api/whatsapp/sync", { chats: 25, messages: 15 });
      setImported({ ok: true, text: `Imported ${r.messages} messages from ${r.threads} chats` });
      reload();
    } catch (e) {
      setImported({ ok: false, text: e.message });
    } finally {
      setImporting(false);
    }
  }

  const active = conversations.find((c) => c.id === activeId) ?? conversations[0];

  async function send() {
    if (!draft.trim() || !active) return;
    setSending(true);
    try {
      await post("/api/whatsapp/send", { to: active.phone, text: draft.trim() });
      setDraft("");
      reload();
    } catch (e) {
      alert(`Could not send: ${e.message}`);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="flex h-screen flex-col md:flex-row">
      <div className="shrink-0 overflow-y-auto border-b border-line md:h-full md:w-80 md:border-r md:border-b-0">
        <div className="border-b border-line p-5">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h1 className="text-lg font-semibold tracking-tight">WhatsApp</h1>
              <p className="mt-1 truncate text-xs text-dim">
                {link?.status === "connected" && link.number
                  ? `Connected as ${link.number}`
                  : "Auto-replied by your agent, in your style"}
              </p>
            </div>
            {link?.status === "connected" && (
              <button
                onClick={importChats}
                disabled={importing}
                title="Pull your existing WhatsApp chats into the dashboard"
                className="shrink-0 rounded-lg border border-line px-2.5 py-1.5 text-dim transition hover:text-white disabled:opacity-40"
              >
                <RefreshCw className={`size-3.5 ${importing ? "animate-spin" : ""}`} />
              </button>
            )}
          </div>
          {/* Bridge & Provider Status */}
          <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[10px]">
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-medium ${
              waStatus?.bridge_reachable ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20" : "bg-rose-500/10 text-rose-400 border border-rose-500/20"
            }`}>
              <span className={`size-1.5 rounded-full ${waStatus?.bridge_reachable ? "bg-emerald-400" : "bg-rose-400"}`} />
              Bridge: {waStatus?.bridge_state || (waStatus?.bridge_reachable ? "Online" : "Offline")}
            </span>
            <span className="px-2 py-0.5 rounded-full bg-panel-2 text-dim border border-line">
              Provider: {waStatus?.provider || "web"}
            </span>
            <span className={`px-2 py-0.5 rounded-full border border-line ${waStatus?.qr_state === "waiting" ? "bg-saffron/10 text-saffron border-saffron/30" : "bg-panel-2 text-dim"}`}>
              QR: {waStatus?.qr_state || "none"}
            </span>
            {waStatus?.last_incoming && (
              <span className="px-2 py-0.5 rounded-full bg-panel-2 text-dim border border-line" title={`${waStatus.last_incoming.phone}: ${waStatus.last_incoming.text}`}>
                Last In: {new Date(waStatus.last_incoming.time).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} ({waStatus.last_incoming.name || waStatus.last_incoming.phone})
              </span>
            )}
          </div>
          {waStatus?.last_error && waStatus.last_error !== dismissedError && (
            <div className="mt-2.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-300 flex items-start justify-between gap-1.5">
              <div className="flex items-start gap-1.5 min-w-0 flex-1">
                <AlertTriangle className="size-3.5 shrink-0 mt-0.5 text-rose-400" />
                <div className="min-w-0 flex-1">
                  <span className="font-semibold text-rose-200">Last Error: </span>
                  <span className="font-mono text-[10px] break-all">{waStatus.last_error}</span>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setDismissedError(waStatus.last_error);
                  post("/api/whatsapp/clear-error", {}).catch(() => {});
                }}
                className="text-rose-400 hover:text-white px-1 leading-none text-xs ml-1"
                title="Dismiss error"
              >
                ✕
              </button>
            </div>
          )}
          {waStatus?.qr && waStatus?.qr_state === "waiting" && (
            <div className="mt-3 rounded-xl border border-line bg-panel-2 p-3 text-center">
              <p className="text-xs font-semibold text-white">Scan WhatsApp Web QR</p>
              <img src={waStatus.qr} alt="WhatsApp QR" className="mx-auto mt-2 max-w-[160px] rounded-lg bg-white p-1.5" />
            </div>
          )}
          {imported && (
            <div
              className={`mt-2 flex items-start gap-2 text-[11px] leading-relaxed ${
                imported.ok ? "text-aqua" : "text-saffron"
              }`}
            >
              <span className="min-w-0 flex-1">{imported.text}</span>
              <button
                onClick={() => setImported(null)}
                title="Dismiss"
                className="shrink-0 opacity-60 transition hover:opacity-100"
              >
                <X className="size-3" />
              </button>
            </div>
          )}

          {/* Master switch. Off means nobody gets an automatic answer. */}
          <div className="mt-4 flex items-center justify-between gap-3 rounded-xl border border-line bg-panel-2 px-3 py-2.5">
            <div className="min-w-0">
              <p className="text-xs font-medium">Auto-reply</p>
              <p className="mt-0.5 text-[11px] leading-tight text-dim">
                {autoReply?.enabled
                  ? "Agent answers every new message"
                  : "Messages arrive but go unanswered"}
              </p>
            </div>
            <Toggle
              on={!!autoReply?.enabled}
              onChange={(v) => put("/api/whatsapp/auto-reply", { enabled: v }).then(reloadAuto)}
              title="Turn the agent on or off for every conversation"
            />
          </div>

          {/* Essential when the agent runs on a number that also carries
              personal chats — otherwise friends get answered by a bot. */}
          <div className="mt-2 rounded-xl border border-line bg-panel-2 px-3 py-2.5">
            <div className="flex items-center justify-between">
              <p className="text-xs font-medium">
                {waStatus?.auto_reply_mode === "all"
                  ? "Allowed numbers (Optional Filter)"
                  : "Only reply to these numbers (Allowlist Mode)"}
              </p>
              {allowlistSaved && (
                <span className="text-[10px] text-aqua animate-pulse">Saved ✓</span>
              )}
            </div>
            <p className="mt-0.5 text-[11px] leading-tight text-dim">
              {allowlist.trim()
                ? "Only these numbers receive automated replies. Everyone else is stored without replying."
                : (waStatus?.auto_reply_mode === "all"
                    ? "Empty = the agent answers everyone who messages this number."
                    : "Empty = no one receives automated replies (silent mode).")}
            </p>
            <textarea
              value={allowlist}
              onChange={(e) => {
                setAllowlist(e.target.value);
                saveAllowlist(e.target.value);
              }}
              rows={2}
              placeholder={waStatus?.auto_reply_mode === "all" ? "Optional: 919812345678\n919876543210" : "Required: 919812345678\n919876543210"}
              className="mt-2 w-full resize-none rounded-lg border border-line bg-panel px-2.5 py-2 font-mono text-[11px] outline-none focus:border-violet/50"
            />
            <div className="mt-2 flex items-center gap-1.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10px] text-amber-300">
              <span className="font-bold">🚫 Groups Denied:</span>
              <span>Group chats (@g.us), broadcasts and status updates are strictly denied by design. The agent will never auto-reply to groups.</span>
            </div>
            <div className="mt-1 flex items-center justify-between px-1 text-[10px] text-dim">
              <span>Privacy Retention: non-allowed message bodies purged after 7 days</span>
            </div>
          </div>

          {/* Recent auto-reply decisions for audit / transparency */}
          <div className="mt-2 rounded-xl border border-line bg-panel-2 px-3 py-2">
            <button
              type="button"
              onClick={() => {
                setShowDecisions(!showDecisions);
                if (!showDecisions) reloadDecisions();
              }}
              className="flex w-full items-center justify-between text-left text-xs text-dim hover:text-white transition"
            >
              <span className="font-medium">Recent Decisions ({decisions?.length || 0})</span>
              <span className="text-[10px] text-dim">{showDecisions ? "Hide ▲" : "Show ▼"}</span>
            </button>
            {showDecisions && (
              <div className="mt-2 max-h-48 overflow-y-auto space-y-1.5 border-t border-line/60 pt-2 text-[10px]">
                {(!decisions || decisions.length === 0) ? (
                  <p className="text-dim italic">No decisions recorded yet</p>
                ) : (
                  decisions.slice(0, 50).map((d) => (
                    <div key={d.id} className="flex items-start justify-between gap-1 border-b border-line/30 pb-1">
                      <div className="min-w-0 flex-1">
                        <span className="font-mono text-white">{d.masked_phone}</span>
                        <span className="ml-1 text-dim">({d.path})</span>
                        <p className="truncate text-dim" title={d.reason}>{d.reason}</p>
                      </div>
                      <span className={`shrink-0 px-1.5 py-0.2 rounded text-[9px] font-semibold uppercase ${
                        d.decision === "allowed" ? "bg-emerald-500/20 text-emerald-300" : "bg-rose-500/20 text-rose-300"
                      }`}>
                        {d.decision}
                      </span>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </div>
        <LinkPanel link={link} onChanged={reloadLink} />
        {conversations.map((c) => (
          <button
            key={c.id}
            onClick={() => setActiveId(c.id)}
            className={`flex w-full items-start gap-3 border-b border-line/50 p-4 text-left transition ${
              c.id === active?.id ? "bg-violet/10" : "hover:bg-panel"
            }`}
          >
            <span className="grid size-10 shrink-0 place-items-center rounded-full bg-panel-2 text-sm font-medium ring-1 ring-line">
              {c.name[0]}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline justify-between gap-2">
                <p className="truncate text-sm font-medium">{c.name}</p>
                <span className="shrink-0 text-[10px] text-dim">{c.time}</span>
              </div>
              <p className="mt-0.5 truncate text-xs text-dim">{c.last}</p>
              <span className="mt-1.5 inline-block rounded-full bg-panel-2 px-2 py-0.5 text-[10px] text-dim ring-1 ring-line">
                {c.language}
              </span>
            </div>
            {c.unread > 0 && (
              <span className="mt-1 grid size-5 shrink-0 place-items-center rounded-full bg-aqua text-[10px] font-semibold text-ink">
                {c.unread}
              </span>
            )}
          </button>
        ))}
      </div>

      <div className="flex min-h-0 flex-1 flex-col">
        {!active ? (
          <div className="grid flex-1 place-items-center p-6">
            {error ? (
              <ErrorNote error={error} />
            ) : (
              <EmptyState
                icon={MessageSquare}
                title="No conversations yet"
                sub="Once your WhatsApp number is connected, incoming messages appear here and the agent replies on its own."
              />
            )}
          </div>
        ) : (
          <>
            <div className="flex items-center justify-between border-b border-line px-5 py-4">
              <div>
                <p className="text-sm font-medium">{active.name}</p>
                <p className="text-xs text-dim">
                  {active.phone} · replying in {active.language}
                </p>
              </div>
              {/* Per-thread override: single source of truth, synchronized with allowlist */}
              {(() => {
                const isAllowlisted = Boolean(
                  active && (
                    active.isAllowlisted ||
                    autoReply?.allowlist?.includes(active.phone) ||
                    autoReply?.allowlist?.some((a) => a.slice(-10) === active.phone?.slice(-10))
                  )
                );
                const isReplying = Boolean(autoReply?.enabled && isAllowlisted && active.autoReply);
                return (
                  <div className="flex shrink-0 items-center gap-2.5">
                    <span
                      className={`text-xs ${
                        !autoReply?.enabled
                          ? "text-dim"
                          : isReplying
                            ? "text-aqua font-medium"
                            : "text-dim"
                      }`}
                    >
                      {!autoReply?.enabled
                        ? "Master OFF"
                        : isReplying
                          ? "Agent replying"
                          : "Manual only"}
                    </span>
                    <Toggle
                      on={isReplying}
                      disabled={!autoReply?.enabled || toggling}
                      onChange={async (v) => {
                        setToggling(true);
                        try {
                          const res = await put(`/api/conversations/${active.phone}/auto-reply`, { enabled: v });
                          if (res?.allowlist) {
                            setAllowlist(res.allowlist.join("\n"));
                          }
                          await Promise.all([reloadAuto(), reload(), reloadDecisions()]);
                        } catch (err) {
                          alert(`Could not toggle auto-reply: ${err.message}`);
                        } finally {
                          setToggling(false);
                        }
                      }}
                      title={
                        !autoReply?.enabled
                          ? "Auto-reply is off globally"
                          : isReplying
                            ? "Agent is replying. Click to switch to manual only."
                            : "Manual only. Click to add to allowlist and enable auto-reply."
                      }
                    />
                  </div>
                );
              })()}
            </div>

            <div className="flex-1 space-y-3 overflow-y-auto p-5">
              {active.messages.map((m, i) => (
                <Bubble key={i} m={m} />
              ))}
            </div>

            {/* The agent replies on its own; this is the owner taking over. */}
            <div className="flex items-center gap-3 border-t border-line p-4">
              <input
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && send()}
                placeholder="The agent replies automatically — type to take over"
                className="flex-1 rounded-xl border border-line bg-panel px-4 py-2.5 text-sm outline-none placeholder:text-dim focus:border-violet/50"
              />
              <button
                disabled
                title="Voice replies are sent automatically when the customer sends a voice note"
                className="grid size-10 shrink-0 place-items-center rounded-xl border border-line bg-panel text-dim opacity-40"
              >
                <Mic className="size-4" />
              </button>
              <button
                onClick={send}
                disabled={sending || !draft.trim()}
                className="grid size-10 shrink-0 place-items-center rounded-xl bg-violet text-white transition hover:bg-violet-soft disabled:opacity-40"
              >
                <Send className="size-4" />
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
