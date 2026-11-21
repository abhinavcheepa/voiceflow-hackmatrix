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
  Search,
  ChevronDown,
  ChevronUp,
  Check,
  Shield,
  Database,
  GitCommit,
  Bot,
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
  degraded: "Bridge degraded — recovering…",
  needs_qr: "⛔ Max retries hit — owner action required",
};

/**
 * Shown until a number is linked. Only relevant for the WhatsApp Web provider —
 * the Meta Cloud API has no QR step.
 */
function LinkPanel({ link, onChanged }) {
  if (!link || link.provider !== "web" || link.status === "connected") return null;

  return (
    <div className="border-b border-line p-4">
      <p className="flex items-center gap-2 text-sm font-medium">
        <QrCode className="size-4 text-violet-soft" />
        {LINK_TEXT[link.status] ?? link.status}
      </p>

      {link.qr ? (
        <>
          <img
            src={link.qr}
            alt="WhatsApp QR code"
            className="mt-3 w-full max-w-[180px] rounded-xl bg-white p-2"
          />
          <p className="mt-2 text-xs leading-relaxed text-dim">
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

      <p className="mt-2.5 rounded-lg border border-saffron/25 bg-saffron/5 px-2.5 py-1.5 text-[11px] leading-relaxed text-saffron">
        Use a dedicated number. Driving WhatsApp Web is against WhatsApp's terms
        and numbers can be banned.
      </p>
      {link.status === "connected" && (
        <button
          onClick={() => post("/api/whatsapp/logout", {}).then(onChanged)}
          className="mt-2.5 flex items-center gap-1.5 text-xs text-dim transition hover:text-white"
        >
          <LogOut className="size-3" /> Unlink
        </button>
      )}
    </div>
  );
}

function getDateLabel(iso) {
  if (!iso) return "Earlier";
  try {
    const raw = iso.includes("T") ? iso : iso.replace(" ", "T");
    const d = new Date(raw);
    if (isNaN(d.getTime())) return "Earlier";
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const target = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    const diffDays = Math.round((today - target) / (1000 * 60 * 60 * 24));
    if (diffDays === 0) return "Today";
    if (diffDays === 1) return "Yesterday";
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  } catch {
    return "Earlier";
  }
}

function Bubble({ m }) {
  const mine = m.from === "us";
  const isFailed = Boolean(m.failed || m.replyStatus === "failed");
  const isSkipped = m.replyStatus === "skipped_not_allowed";
  const isSent = m.replyStatus === "sent";

  return (
    <div className={`flex ${mine ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[78%] rounded-2xl px-3.5 py-2.5 text-sm ${
          isFailed
            ? "rounded-tr-sm bg-rose-500/10 ring-1 ring-rose-500/30"
            : isSkipped
              ? "rounded-tr-sm bg-slate-500/10 ring-1 ring-slate-500/30"
              : mine
                ? "rounded-tr-sm bg-violet/20 ring-1 ring-violet/30"
                : "rounded-tl-sm bg-panel-2 ring-1 ring-line"
        }`}
      >
        {m.type === "voice" && !isFailed && (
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
            isFailed
              ? "flex items-start gap-2 text-rose-300"
              : isSkipped
                ? "text-slate-400 italic"
                : m.type === "voice"
                  ? "text-dim italic"
                  : ""
          }
        >
          {isFailed && <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-rose-400" />}
          {m.text}
        </p>
        <div className="mt-1 flex items-center justify-end gap-1.5 text-[10px] text-dim">
          <span>{m.time}</span>
          {mine && m.type === "voice" && !isFailed && <span>· cloned voice</span>}
          {mine && isSent && (
            <span className="text-emerald-400 font-semibold" title="Sent">✓</span>
          )}
          {mine && isSkipped && (
            <span className="rounded bg-slate-500/20 px-1 text-[9px] text-slate-400" title="Auto-reply skipped: number not allowed">
              skipped
            </span>
          )}
          {mine && isFailed && (
            <span className="rounded bg-rose-500/20 px-1 text-[9px] text-rose-400 font-medium" title="Send failed">
              failed
            </span>
          )}
        </div>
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
  const { data: sysInfo } = useApi("/api/system/info", null, 30000);
  const { data: agents = [], reload: reloadAgents } = useApi("/api/agents", [], 0);

  const [selectedAgentId, setSelectedAgentId] = useState(null);
  const [agentSaving, setAgentSaving] = useState(false);

  const [search, setSearch] = useState("");
  const [showSettings, setShowSettings] = useState(false);
  const [showDecisions, setShowDecisions] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [activeId, setActiveId] = useState(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [importing, setImporting] = useState(false);
  const [imported, setImported] = useState(null);
  const [allowlist, setAllowlist] = useState("");
  const [allowlistSaved, setAllowlistSaved] = useState(false);
  const saveTimerRef = useRef(null);

  // Clear the import result on its own
  useEffect(() => {
    if (!imported) return;
    const t = setTimeout(() => setImported(null), imported.ok ? 5000 : 10000);
    return () => clearTimeout(t);
  }, [imported]);

  // Keep local textarea in sync with server allowlist
  useEffect(() => {
    if (autoReply?.allowlist) {
      setAllowlist(autoReply.allowlist.join("\n"));
    }
    if (autoReply?.agent_id) {
      setSelectedAgentId(autoReply.agent_id);
    }
  }, [autoReply?.allowlist, autoReply?.agent_id]);

  // Debounced save: 800ms after typing stops, persist allowlist. NO beforeunload XHR!
  const saveAllowlist = useCallback((value) => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      put("/api/whatsapp/allowlist", { numbers: value })
        .then(() => {
          setAllowlistSaved(true);
          setTimeout(() => setAllowlistSaved(false), 2000);
          reloadAuto();
          reload();
          reloadDecisions();
        })
        .catch(() => {});
    }, 800);
  }, [reloadAuto, reload, reloadDecisions]);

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

  // Filter conversations by search term
  const filteredConvs = (conversations || []).filter((c) => {
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    const nameMatch = (c.name || "").toLowerCase().includes(q);
    const phoneMatch = (c.phone || "").toLowerCase().includes(q);
    return nameMatch || phoneMatch;
  });

  const active =
    (conversations || []).find((c) => c.id === activeId) ??
    filteredConvs[0] ??
    (conversations || [])[0] ??
    null;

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
      {/* LEFT SIDEBAR: Always shows conversations at the top */}
      <div className="flex shrink-0 flex-col border-b border-line md:h-full md:w-80 md:border-r md:border-b-0 bg-panel/20">
        {/* Header */}
        <div className="border-b border-line p-4">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h1 className="text-base font-semibold tracking-tight">WhatsApp</h1>
              <p className="mt-0.5 truncate text-xs text-dim">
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
                className="shrink-0 rounded-lg border border-line p-1.5 text-dim transition hover:text-white disabled:opacity-40"
              >
                <RefreshCw className={`size-3.5 ${importing ? "animate-spin" : ""}`} />
              </button>
            )}
          </div>

          {/* Bridge offline alert banner */}
          {(!waStatus?.bridge_reachable || waStatus?.bridge_state === "offline") && (
            <div className="mt-2.5 flex items-center justify-between rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-300">
              <span className="flex items-center gap-1.5 font-medium">
                <AlertTriangle className="size-3 text-rose-400" /> Bridge offline
              </span>
              <span className="font-mono text-[10px] text-dim">start.ps1</span>
            </div>
          )}

          {/* Bridge degraded alert banner */}
          {(waStatus?.bridge_state === "degraded" || link?.status === "degraded") && (
            <div className="mt-2.5 flex items-center justify-between rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-300">
              <span className="flex items-center gap-1.5 font-medium">
                <AlertTriangle className="size-3 text-amber-400" /> Bridge degraded
              </span>
              <span className="font-mono text-[10px] text-amber-200/70">reconnecting…</span>
            </div>
          )}

          {/* needs_qr — recovery cap hit, owner must act */}
          {(waStatus?.bridge_state === "needs_qr" || link?.status === "needs_qr") && (
            <div className="mt-2.5 flex items-center justify-between rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-[11px] text-rose-300">
              <span className="flex items-center gap-1.5 font-medium">
                <AlertTriangle className="size-3 text-rose-400" /> Recovery cap exceeded
              </span>
              <span className="font-mono text-[10px] text-rose-200/70">Unlink → re-scan QR</span>
            </div>
          )}

          {/* WhatsApp Replying Agent Selector */}
          <div className="mt-2.5 flex items-center justify-between gap-2 rounded-lg border border-line bg-panel/60 px-2.5 py-1.5">
            <span className="text-[11px] text-dim flex items-center gap-1 font-medium">
              <Bot className="size-3 text-aqua" /> Agent:
            </span>
            <select
              value={selectedAgentId || autoReply?.agent_id || ""}
              onChange={async (e) => {
                const id = Number(e.target.value);
                setSelectedAgentId(id);
                setAgentSaving(true);
                try {
                  await put("/api/whatsapp/agent", { agent_id: id });
                  await reloadAuto();
                } catch (err) {
                  alert("Could not switch agent: " + err.message);
                } finally {
                  setAgentSaving(false);
                }
              }}
              disabled={agentSaving || agents.length === 0}
              className="max-w-[170px] truncate rounded bg-panel-2 border border-line/60 px-2 py-0.5 text-[11px] text-white outline-none focus:border-violet"
              title="Select which AI agent answers WhatsApp messages"
            >
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} ({a.language || "Hindi"})
                </option>
              ))}
            </select>
          </div>

          {/* Search bar */}
          <div className="relative mt-3">
            <Search className="absolute left-2.5 top-2.5 size-3.5 text-dim" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search chats by name or phone…"
              className="w-full rounded-lg border border-line bg-panel-2 py-1.5 pl-8 pr-7 text-xs outline-none placeholder:text-dim focus:border-violet/50"
            />
            {search && (
              <button
                onClick={() => setSearch("")}
                className="absolute right-2 top-2 text-dim hover:text-white"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* CONVERSATION LIST (flex-1 min-h-0: always prominent & scrollable) */}
        <div className="flex-1 min-h-0 overflow-y-auto divide-y divide-line/40">
          {filteredConvs.length === 0 ? (
            <div className="p-6 text-center text-xs text-dim">
              {search ? "No matching conversations" : "No conversations yet"}
            </div>
          ) : (
            filteredConvs.map((c) => {
              const isSelected = c.id === active?.id;
              const badgeStyle = {
                allowed: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
                not_allowed: "bg-slate-500/15 text-slate-400 border-slate-500/30",
                opted_out: "bg-rose-500/15 text-rose-400 border-rose-500/30",
                group_denied: "bg-amber-500/15 text-amber-400 border-amber-500/30",
              }[c.badge] || "bg-slate-500/15 text-slate-400 border-slate-500/30";

              const badgeText = {
                allowed: "Allowed",
                not_allowed: "Not allowed",
                opted_out: "Opted out",
                group_denied: "Group",
              }[c.badge] || "Not allowed";

              return (
                <button
                  key={c.id}
                  onClick={() => setActiveId(c.id)}
                  className={`flex w-full items-start gap-2.5 p-3 text-left transition ${
                    isSelected ? "bg-violet/15 ring-1 ring-inset ring-violet/30" : "hover:bg-panel-2/50"
                  }`}
                >
                  <span className="grid size-8 shrink-0 place-items-center rounded-full bg-panel-2 text-xs font-semibold uppercase ring-1 ring-line">
                    {c.name ? c.name[0] : "?"}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-1.5">
                      <p className="truncate text-xs font-semibold text-white" title={c.name}>
                        {c.name}
                      </p>
                      <span className="shrink-0 text-[10px] text-dim">{c.time}</span>
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5">
                      <span className={`inline-block rounded px-1.5 py-0.2 text-[9px] font-medium border ${badgeStyle}`}>
                        {badgeText}
                      </span>
                      <span className="truncate font-mono text-[10px] text-dim" title={c.phone}>
                        {c.phone}
                      </span>
                    </div>
                    <p className="mt-1 truncate text-xs text-dim">{c.last || "No messages"}</p>
                  </div>
                  {c.unread > 0 && (
                    <span className="mt-1 grid size-4 shrink-0 place-items-center rounded-full bg-aqua text-[9px] font-bold text-ink">
                      {c.unread}
                    </span>
                  )}
                </button>
              );
            })
          )}
        </div>

        {/* SETTINGS & ALLOWLIST COLLAPSIBLE DRAWER */}
        <div className="shrink-0 border-t border-line bg-panel-2/40">
          <button
            type="button"
            onClick={() => setShowSettings(!showSettings)}
            className="flex w-full items-center justify-between px-4 py-2.5 text-xs text-dim hover:text-white transition"
          >
            <div className="flex items-center gap-2">
              <Shield className="size-3.5 text-aqua" />
              <span className="font-medium text-white">Settings & Allowlist</span>
              <span className={`px-1.5 py-0.2 rounded text-[9px] font-semibold ${
                autoReply?.enabled ? "bg-aqua/20 text-aqua" : "bg-panel text-dim"
              }`}>
                {autoReply?.enabled ? "Master ON" : "Master OFF"}
              </span>
            </div>
            {showSettings ? <ChevronDown className="size-3.5" /> : <ChevronUp className="size-3.5" />}
          </button>

          {showSettings && (
            <div className="max-h-72 overflow-y-auto border-t border-line/60 p-3.5 space-y-3 text-xs">
              {/* Master switch */}
              <div className="flex items-center justify-between gap-2 rounded-lg border border-line bg-panel p-2.5">
                <div className="min-w-0">
                  <p className="font-medium">Master Auto-reply</p>
                  <p className="text-[10px] text-dim">
                    {autoReply?.enabled ? "Answers allowed numbers" : "Silent mode for all"}
                  </p>
                </div>
                <Toggle
                  on={!!autoReply?.enabled}
                  onChange={(v) => put("/api/whatsapp/auto-reply", { enabled: v }).then(reloadAuto)}
                  title="Turn the agent on or off globally"
                />
              </div>

              {/* Allowlist Editor */}
              <div className="rounded-lg border border-line bg-panel p-2.5">
                <div className="flex items-center justify-between">
                  <p className="font-medium">
                    Allowed Numbers ({autoReply?.allowlist?.length || 0})
                  </p>
                  {allowlistSaved && (
                    <span className="text-[10px] text-aqua animate-pulse">Saved ✓</span>
                  )}
                </div>
                <p className="mt-0.5 text-[10px] text-dim leading-tight">
                  Only these numbers receive replies. Everyone else is stored without reply.
                </p>
                <textarea
                  value={allowlist}
                  onChange={(e) => {
                    setAllowlist(e.target.value);
                    saveAllowlist(e.target.value);
                  }}
                  rows={3}
                  placeholder="One number per line: 919812345678"
                  className="mt-2 w-full resize-none rounded border border-line bg-panel-2 px-2 py-1.5 font-mono text-[10px] outline-none focus:border-violet/50"
                />
                <div className="mt-2 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10px] text-amber-300 leading-tight">
                  <span className="font-bold">🚫 Groups Denied: </span>
                  <span>Group chats (@g.us), broadcasts and status updates are strictly denied by design.</span>
                </div>
                <div className="mt-1 text-[9px] text-dim">
                  Privacy Retention: non-allowed message bodies purged after 7 days
                </div>
              </div>

              {/* Recent Decisions Viewer */}
              <div className="rounded-lg border border-line bg-panel p-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setShowDecisions(!showDecisions);
                    if (!showDecisions) reloadDecisions();
                  }}
                  className="flex w-full items-center justify-between text-left font-medium text-dim hover:text-white"
                >
                  <span>Recent Decisions ({decisions?.length || 0})</span>
                  <span className="text-[10px]">{showDecisions ? "Hide ▲" : "Show ▼"}</span>
                </button>
                {showDecisions && (
                  <div className="mt-2 max-h-36 overflow-y-auto space-y-1.5 border-t border-line/40 pt-2 text-[10px]">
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
                          <span className={`shrink-0 px-1 py-0.2 rounded text-[9px] font-semibold uppercase ${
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

              <LinkPanel link={link} onChanged={reloadLink} />
            </div>
          )}

          {/* System info footer */}
          <div className="flex items-center justify-between px-3.5 py-2 border-t border-line/50 text-[10px] text-dim bg-panel-2/20">
            <span className="flex items-center gap-1 font-mono" title={sysInfo?.db_path ?? "voiceflow.db"}>
              <Database className="size-3 text-aqua" />
              {sysInfo?.db_path ?? "voiceflow.db"}
            </span>
            <span className="flex items-center gap-1.5 font-mono">
              <span className={`rounded px-1 text-[9px] font-semibold uppercase ${sysInfo?.instance === "docker" ? "bg-blue-500/15 text-blue-400" : "bg-emerald-500/15 text-emerald-400"}`}>
                {sysInfo?.instance || "local"}
              </span>
              <span className="flex items-center gap-1">
                <GitCommit className="size-3 text-violet-soft" />
                <span className={sysInfo?.dirty ? "text-amber-400" : undefined}>
                  {sysInfo?.commit_hash || "..."}
                </span>
                {sysInfo?.dirty && <span className="rounded bg-amber-500/15 px-0.5 text-[8px] font-semibold text-amber-400">dirty</span>}
              </span>
            </span>
          </div>
        </div>
      </div>

      {/* RIGHT PANE: Selected conversation thread */}
      <div className="flex min-h-0 flex-1 flex-col">
        {!active ? (
          <div className="grid flex-1 place-items-center p-6">
            {error ? (
              <ErrorNote error={error} />
            ) : (
              <EmptyState
                icon={MessageSquare}
                title="No conversations yet"
                sub="Once your WhatsApp number is connected, incoming messages appear here."
              />
            )}
          </div>
        ) : (
          <>
            {/* Thread Header */}
            <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
              <div className="min-w-0">
                <p className="text-sm font-semibold truncate text-white">{active.name}</p>
                <p className="text-xs text-dim truncate flex items-center gap-1.5 mt-0.5">
                  <span className="font-mono">{active.phone}</span> · replying in {active.language}
                  {autoReply?.agent_name && (
                    <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-violet/15 text-violet-300 border border-violet/30 font-medium">
                      <Bot className="size-2.5" /> {autoReply.agent_name}
                    </span>
                  )}
                  {active.lastInboundTime && (
                    <span className="ml-1 text-aqua font-medium">
                      · Last In: {active.lastInboundTime}
                    </span>
                  )}
                </p>
              </div>

              {/* Per-thread toggle */}
              {(() => {
                const isGroup = Boolean(active.isGroup);
                const isOptedOut = Boolean(active.isOptedOut);
                const isAllowlisted = Boolean(
                  active.isAllowlisted ||
                  autoReply?.allowlist?.includes(active.phone) ||
                  autoReply?.allowlist?.some((a) => a.slice(-10) === active.phone?.slice(-10))
                );
                const masterOn = Boolean(autoReply?.enabled);
                const isReplying = Boolean(masterOn && isAllowlisted && active.autoReply && !isGroup && !isOptedOut);

                let statusLabel = "Manual only";
                let statusColor = "text-dim";
                if (isGroup) {
                  statusLabel = "Group (denied)";
                  statusColor = "text-amber-400";
                } else if (isOptedOut) {
                  statusLabel = "Opted out";
                  statusColor = "text-rose-400";
                } else if (!masterOn) {
                  statusLabel = "Master OFF";
                  statusColor = "text-dim";
                } else if (isReplying) {
                  statusLabel = "Agent replying";
                  statusColor = "text-aqua font-medium";
                }

                return (
                  <div className="flex shrink-0 items-center gap-3">
                    {/* Separate Allowed state badge */}
                    {isAllowlisted ? (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30" title="This number is present in the auto-reply allowlist">
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                        Allowed
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium bg-white/5 text-dim border border-white/10" title="This number is NOT in the auto-reply allowlist (replies blocked)">
                        <span className="w-1.5 h-1.5 rounded-full bg-slate-500"></span>
                        Not Allowed
                      </span>
                    )}

                    {/* Agent on toggle with explicit confirmation when adding new number */}
                    <div className="flex items-center gap-1.5">
                      <span className="text-xs text-dim">Agent on:</span>
                      <Toggle
                        on={isReplying}
                        disabled={!masterOn || isGroup || isOptedOut || toggling}
                        onChange={async (v) => {
                          if (v && !isAllowlisted) {
                            const masked = (active.phone || "").replace(/^(\d{2})\d+(\d{4})$/, "$1****$2");
                            const ok = window.confirm(
                              `Add ${masked} to the auto-reply allowlist?\n\nThis will allow the AI agent to automatically reply to incoming messages from this number.`
                            );
                            if (!ok) return;
                          }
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
                          isGroup
                            ? "Groups are strictly denied by design"
                            : isOptedOut
                              ? "Contact opted out"
                              : !masterOn
                                ? "Auto-reply is off globally"
                                : isReplying
                                  ? "Agent is replying. Click to switch to manual only."
                                  : isAllowlisted
                                    ? "Turn agent reply on for this allowed contact."
                                    : "Click to add to allowlist and enable agent auto-reply."
                        }
                      />
                    </div>
                  </div>
                );
              })()}
            </div>

            {/* Messages Thread with Date Separators */}
            <div className="flex-1 space-y-3 overflow-y-auto p-5">
              {active.messages.map((m, i) => {
                const dateLabel = getDateLabel(m.isoTime);
                const prevDateLabel = i > 0 ? getDateLabel(active.messages[i - 1].isoTime) : null;
                const showDate = dateLabel !== prevDateLabel;

                return (
                  <div key={m.id || i} className="space-y-3">
                    {showDate && (
                      <div className="flex justify-center my-3">
                        <span className="rounded-full border border-line bg-panel-2 px-3 py-0.5 text-[10px] font-medium text-dim shadow-xs">
                          {dateLabel}
                        </span>
                      </div>
                    )}
                    <Bubble m={m} />
                  </div>
                );
              })}
            </div>

            {/* Input bar */}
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
