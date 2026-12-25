import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  Mic,
  Send,
  Play,
  MessageSquare,
  AlertTriangle,
  QrCode,
  RefreshCw,
  X,
  Search,
  ChevronDown,
  ChevronUp,
  Shield,
  Database,
  GitCommit,
  Bot,
} from "lucide-react";
import { EmptyState, ErrorNote, Waveform } from "../ui.jsx";
import { useApi, get, post, put, del } from "../api.js";

function formatLanguageMix(mix) {
  const map = {
    hinglish_latin: "Hinglish",
    hindi_devanagari: "Hindi",
    english: "English",
    mixed: "Mixed",
  };
  return map[mix] || "";
}

function formatToneError(err, fallback = "Action failed") {
  const msg = String(err?.message || "");
  if (/401|unauth|not authenticated|missing or invalid api token/i.test(msg)) {
    return "Session expired or unauthorized (401) — please sign in again.";
  }
  if (/404|not found/i.test(msg)) {
    return "Backend tone API not loaded (404) — restart the backend server.";
  }
  if (/429|budget|limit/i.test(msg)) {
    return `Daily tone analysis budget reached (429) — ${msg}`;
  }
  return msg || fallback;
}

function toneChipLabel(toneData) {
  if (!toneData) return "Tone";
  const p = toneData.profile;
  const cnt = toneData.owner_message_count ?? 0;
  const min = toneData.min_owner_messages ?? 5;
  if (!p) {
    return `Need ${min} of your messages (${cnt}/${min})`;
  }
  const parts = [];
  if (p.formality) {
    parts.push(p.formality.charAt(0).toUpperCase() + p.formality.slice(1).replace(/_/g, " "));
  }
  if (p.address_form) parts.push(p.address_form);
  const lang = formatLanguageMix(p.language_mix);
  if (lang) parts.push(lang);
  const base = parts.join(" · ") || "Tone profile";
  return p.status === "pending" ? `${base} · Pending approval` : base;
}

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
  needs_qr: "Restart the bridge to pair WhatsApp",
};

/**
 * Shown until a number is linked. Only relevant for the WhatsApp Web provider —
 * the Meta Cloud API has no QR step.
 */
function LinkPanel({ link }) {
  if (!link || link.provider !== "web" || link.status === "connected") return null;

  return (
    <div className="mt-2 rounded-lg border border-line bg-panel/60 p-2.5">
      <p className="flex items-center gap-2 text-sm font-medium">
        <QrCode className="size-4 text-violet-soft" />
        {LINK_TEXT[link.status] ?? link.status}
      </p>

      {link.status === "qr" && link.qr ? (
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

function localTime(iso, fallback) {
  const date = new Date(iso);
  return iso && !Number.isNaN(date.getTime())
    ? date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : fallback;
}

function Bubble({ m }) {
  const mine = m.from === "us" || m.from === "owner";
  const isFailed = Boolean(m.failed || m.replyStatus === "failed");
  const isSkipped = m.from === "us" && m.replyStatus === "skipped_not_allowed";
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
          <span>{localTime(m.isoTime, m.time)}</span>
          {m.from === "us" && m.type === "voice" && !isFailed && <span>· cloned voice</span>}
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

function ThreadMessages({ id }) {
  const [limit, setLimit] = useState(50);
  const { data, error } = useApi(`/api/conversations/${id}/messages?limit=${limit}`, null, 5000);
  const pane = useRef(null);
  const followLatest = useRef(true);
  const anchor = useRef(null);
  const first = data?.messages[0]?.id;
  const last = data?.messages.at(-1)?.id;

  useLayoutEffect(() => {
    const el = pane.current;
    if (anchor.current && first !== anchor.current.first) {
      el.scrollTop += el.scrollHeight - anchor.current.height;
      anchor.current = null;
    } else if (followLatest.current && !anchor.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [first, last]);

  return (
    <div ref={pane} className="min-h-0 flex-1 space-y-3 overflow-y-auto p-5 [overflow-anchor:none]"
      onScroll={e => {
        const el = e.currentTarget;
        followLatest.current = el.scrollHeight - el.scrollTop - el.clientHeight < 64;
      }}>
      {error && <ErrorNote error={error} />}
      {!data && !error && <p className="text-center text-xs text-dim">Loading messages…</p>}
      {data?.hasOlder && (
        <button className="mx-auto block text-xs text-violet-soft" onClick={() => {
          anchor.current = { first, height: pane.current.scrollHeight };
          followLatest.current = false;
          setLimit(n => n + 50);
        }}>Load earlier messages</button>
      )}
      {data?.messages.map((m, i, messages) => {
        const day = getDateLabel(m.isoTime);
        return (
          <div key={m.id} className="space-y-3">
            {(i === 0 || day !== getDateLabel(messages[i - 1].isoTime)) && (
              <div className="my-3 flex justify-center">
                <span className="rounded-full border border-line bg-panel-2 px-3 py-0.5 text-[10px] font-medium text-dim">{day}</span>
              </div>
            )}
            <Bubble m={m} />
          </div>
        );
      })}
    </div>
  );
}

export default function WhatsApp() {
  const { data: conversations, error, reload } = useApi("/api/conversations?summary=true", [], 5000);
  const { data: link, error: linkError, reload: reloadLink } = useApi("/api/whatsapp/link", null, 5000);
  const { data: autoReply, reload: reloadAuto } = useApi("/api/whatsapp/auto-reply", null, 0);
  const { data: decisions, reload: reloadDecisions } = useApi("/api/whatsapp/decisions", [], 5000);
  const { data: sysInfo } = useApi("/api/system/info", null, 30000);
  const { data: agents = [] } = useApi("/api/agents", [], 0);
  const { data: toneSettings, reload: reloadToneSettings } = useApi(
    "/api/whatsapp/tone-settings",
    { enabled: false, min_owner_messages: 5 },
    0,
  );

  const [selectedAgentId, setSelectedAgentId] = useState(null);
  const [agentSaving, setAgentSaving] = useState(false);

  const [showTonePanel, setShowTonePanel] = useState(false);
  const [toneData, setToneData] = useState(null);
  const [toneNote, setToneNote] = useState("");
  const [toneBusy, setToneBusy] = useState("");
  const [toneSettingBusy, setToneSettingBusy] = useState(false);
  const [toneHeaderError, setToneHeaderError] = useState("");
  const [toneNotice, setToneNotice] = useState(null);
  const [previewInput, setPreviewInput] = useState("");
  const [previewOut, setPreviewOut] = useState(null);

  const [search, setSearch] = useState("");
  const [showSettings, setShowSettings] = useState(false);
  const [showDecisions, setShowDecisions] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [activeId, setActiveId] = useState(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState("");
  const [allowlist, setAllowlist] = useState("");
  const [allowlistSaved, setAllowlistSaved] = useState(false);
  const saveTimerRef = useRef(null);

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
    setImportError("");
    try {
      await post("/api/whatsapp/sync", { full: true });
      await reloadLink();
    } catch (e) {
      setImportError(e.message);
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
  const readOnly = active?.isGroup || active?.phone?.endsWith("@lid");
  const syncing = importing || link?.sync?.status === "syncing";

  const loadContactTone = useCallback(async (phone) => {
    if (!phone || phone.includes("@")) {
      setToneData(null);
      setToneNote("");
      return;
    }
    try {
      const res = await get(`/api/whatsapp/styles/${encodeURIComponent(phone)}`);
      setToneData(res);
      setToneNote(res?.profile?.manual_override || "");
    } catch (err) {
      setToneData(null);
      setToneNotice({ type: "error", text: formatToneError(err, "Could not load contact tone") });
    }
  }, []);

  useEffect(() => {
    setShowTonePanel(false);
    setToneNotice(null);
    setPreviewInput("");
    setPreviewOut(null);
    if (active?.phone && !readOnly) {
      loadContactTone(active.phone);
    } else {
      setToneData(null);
      setToneNote("");
    }
  }, [active?.phone, readOnly, loadContactTone]);

  async function send() {
    if (!draft.trim() || !active || readOnly) return;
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
    <div className="flex h-[calc(100dvh-7rem)] flex-col md:h-[calc(100dvh-3.5rem)] md:flex-row">
      {/* LEFT SIDEBAR: Always shows conversations at the top */}
      <div className="flex max-h-[48%] shrink-0 flex-col overflow-y-auto border-b border-line bg-panel/20 md:h-full md:max-h-none md:w-80 md:border-r md:border-b-0">
        {/* Header */}
        <div className="border-b border-line p-4">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h1 className="text-base font-semibold tracking-tight">WhatsApp</h1>
              <p className="mt-0.5 truncate text-xs text-dim">
                {linkError ? "WhatsApp connection status unavailable" : link?.status === "connected"
                  ? (link.number ? `Connected as ${link.number}` : "WhatsApp connected")
                  : link ? "Showing saved conversations" : "Checking WhatsApp connection…"}
              </p>
            </div>
            {link?.provider === "web" && link.status === "connected" && (
              <button
                onClick={importChats}
                disabled={syncing}
                title="Pull your existing WhatsApp chats into the dashboard"
                className="shrink-0 rounded-lg border border-line p-1.5 text-dim transition hover:text-white disabled:opacity-40"
              >
                <RefreshCw className={`size-3.5 ${syncing ? "animate-spin" : ""}`} />
              </button>
            )}
          </div>

          <LinkPanel link={link} />
          {link?.status === "connected" && link.sync && (
            <p role="status" className={`mt-1.5 text-xs ${link.sync.error ? "text-amber-300" : "text-dim"}`}>
              {link.sync.error || (syncing
                ? `Syncing chats… ${link.sync.total ? `${link.sync.chats}/${link.sync.total}` : ""}`
                : link.sync.status === "synced" ? "Chat history synced" : "Waiting for chat history…")}
            </p>
          )}
          {importError && <p role="alert" className="mt-1.5 text-xs text-amber-300">{importError}</p>}
          {error && <ErrorNote error={error} />}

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

          {/* Global Adapt to my tone toggle (default OFF) */}
          <div className="mt-2 rounded-lg border border-line bg-panel/60 px-2.5 py-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-medium text-white">Adapt to my tone</span>
              <Toggle
                on={Boolean(toneSettings?.enabled)}
                disabled={toneSettingBusy}
                onChange={async (v) => {
                  setToneSettingBusy(true);
                  setToneHeaderError("");
                  try {
                    await put("/api/whatsapp/tone-settings", { enabled: v });
                    await reloadToneSettings();
                    if (active?.phone && !readOnly) await loadContactTone(active.phone);
                  } catch (err) {
                    setToneHeaderError(formatToneError(err, "Could not update tone setting"));
                  } finally {
                    setToneSettingBusy(false);
                  }
                }}
                title="Adapt WhatsApp replies to how you personally chat with each approved contact"
              />
            </div>
            <p className="mt-1 text-[10px] leading-tight text-dim">
              Learns your greeting, formality, and Hinglish/English style per contact from your own texts (after your approval).
            </p>
            {toneHeaderError && (
              <p role="alert" className="mt-1.5 rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[10px] text-rose-300">
                {toneHeaderError}
              </p>
            )}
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
                  <span>Group chats appear read-only. Auto-replies apply to individual chats.</span>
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
                      · Last In: {localTime(active.lastInboundIso, active.lastInboundTime)}
                    </span>
                  )}
                </p>
              </div>

              {/* Per-thread toggle */}
              {(() => {
                const isGroup = Boolean(active.isGroup);
                const isOptedOut = Boolean(active.isOptedOut);
                const isAllowlisted = !readOnly && Boolean(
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
                    {/* Per-contact Tone Chip */}
                    {!readOnly && (
                      <button
                        type="button"
                        onClick={() => setShowTonePanel((v) => !v)}
                        className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium border transition ${
                          toneData?.profile?.status === "approved"
                            ? "border-violet/40 bg-violet/15 text-violet-200 hover:bg-violet/25"
                            : toneData?.profile?.status === "pending"
                              ? "border-amber-500/40 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                              : "border-line bg-panel text-dim hover:text-white"
                        }`}
                        title="View, customize, preview, or approve how the agent adapts to your tone for this contact"
                      >
                        {toneChipLabel(toneData)}
                      </button>
                    )}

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
                        disabled={!masterOn || readOnly || isOptedOut || toggling}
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

            {showTonePanel && !readOnly && (
              <div className="max-h-80 overflow-y-auto border-b border-line bg-panel/70 px-5 py-3 text-xs space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-white">Adaptive Tone · {active.name}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                        toneData?.profile?.status === "approved"
                          ? "bg-emerald-500/20 text-emerald-300"
                          : toneData?.profile?.status === "pending"
                            ? "bg-amber-500/20 text-amber-300"
                            : "bg-white/10 text-dim"
                      }`}
                    >
                      {toneData?.profile?.status || "unlearned"}
                    </span>
                    <span className="text-[11px] text-dim">
                      {toneData?.owner_message_count ?? 0}/{toneData?.min_owner_messages ?? 5} owner texts
                    </span>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-1.5 text-[11px] text-dim cursor-pointer">
                      <span>Enable</span>
                      <Toggle
                        on={toneData?.profile ? toneData.profile.enabled !== false : true}
                        disabled={Boolean(toneBusy)}
                        onChange={async (v) => {
                          setToneBusy("enable");
                          setToneNotice(null);
                          try {
                            await put(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}`, { enabled: v });
                            await loadContactTone(active.phone);
                          } catch (err) {
                            setToneNotice({ type: "error", text: formatToneError(err) });
                          } finally {
                            setToneBusy("");
                          }
                        }}
                      />
                    </label>
                    <label className="flex items-center gap-1.5 text-[11px] text-dim cursor-pointer" title="Lock profile so automatic refreshes keep your edits">
                      <input
                        type="checkbox"
                        checked={Boolean(toneData?.profile?.locked)}
                        disabled={Boolean(toneBusy)}
                        onChange={async (e) => {
                          setToneBusy("lock");
                          setToneNotice(null);
                          try {
                            await put(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}`, { locked: e.target.checked });
                            await loadContactTone(active.phone);
                          } catch (err) {
                            setToneNotice({ type: "error", text: formatToneError(err) });
                          } finally {
                            setToneBusy("");
                          }
                        }}
                        className="rounded border-line bg-panel-2 accent-violet"
                      />
                      <span>Lock</span>
                    </label>
                    <button
                      type="button"
                      disabled={Boolean(toneBusy)}
                      onClick={async () => {
                        setToneBusy("refresh");
                        setToneNotice(null);
                        try {
                          const res = await post(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}/refresh`, {});
                          await loadContactTone(active.phone);
                          if (!res?.ok && res?.detail) {
                            setToneNotice({ type: "info", text: res.detail });
                          } else {
                            setToneNotice({ type: "ok", text: "Tone re-analyzed (pending approval)." });
                          }
                        } catch (err) {
                          setToneNotice({ type: "error", text: formatToneError(err, "Re-analyze failed") });
                        } finally {
                          setToneBusy("");
                        }
                      }}
                      className="inline-flex items-center gap-1 rounded border border-aqua/40 bg-aqua/10 px-2 py-1 text-[11px] font-medium text-aqua hover:bg-aqua/20 disabled:opacity-40"
                    >
                      <RefreshCw className={`size-3 ${toneBusy === "refresh" ? "animate-spin" : ""}`} />
                      Re-analyze
                    </button>
                    {toneData?.profile && toneData.profile.status !== "approved" && (
                      <button
                        type="button"
                        disabled={Boolean(toneBusy)}
                        onClick={async () => {
                          setToneBusy("approve");
                          setToneNotice(null);
                          try {
                            await post(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}/approve`, {});
                            await loadContactTone(active.phone);
                            setToneNotice({ type: "ok", text: "Approved for live replies." });
                          } catch (err) {
                            setToneNotice({ type: "error", text: formatToneError(err, "Approve failed") });
                          } finally {
                            setToneBusy("");
                          }
                        }}
                        className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-40"
                      >
                        Approve
                      </button>
                    )}
                    {toneData?.profile && (
                      <button
                        type="button"
                        disabled={Boolean(toneBusy)}
                        onClick={async () => {
                          setToneBusy("reset");
                          setToneNotice(null);
                          try {
                            await del(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}`);
                            setPreviewOut(null);
                            await loadContactTone(active.phone);
                            setToneNotice({ type: "ok", text: "Contact tone profile reset." });
                          } catch (err) {
                            setToneNotice({ type: "error", text: formatToneError(err, "Reset failed") });
                          } finally {
                            setToneBusy("");
                          }
                        }}
                        className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/20 disabled:opacity-40"
                      >
                        Reset
                      </button>
                    )}
                  </div>
                </div>

                {toneNotice && (
                  <p
                    role="status"
                    className={`rounded px-2.5 py-1.5 text-[11px] ${
                      toneNotice.type === "error"
                        ? "border border-rose-500/30 bg-rose-500/10 text-rose-300"
                        : "border border-aqua/30 bg-aqua/10 text-aqua"
                    }`}
                  >
                    {toneNotice.text}
                  </p>
                )}

                {toneData?.profile && (
                  <div className="rounded-lg border border-line bg-panel-2/60 p-2.5 space-y-1.5">
                    {toneData.profile.style_summary && (
                      <p className="text-[11px] text-slate-200 leading-relaxed">{toneData.profile.style_summary}</p>
                    )}
                    {toneData.profile.slang_phrases?.length > 0 && (
                      <p className="text-[10px] text-dim">
                        Expressions: {toneData.profile.slang_phrases.map((s) => `"${s}"`).join(" · ")}
                      </p>
                    )}
                    {toneData.profile.example_phrases?.length > 0 && (
                      <div className="space-y-0.5 text-[10px] text-dim">
                        <p className="font-medium text-slate-300">Your sample phrases:</p>
                        {toneData.profile.example_phrases.map((p, idx) => (
                          <p key={idx} className="truncate font-mono text-[10px] text-slate-300">
                            “{p}”
                          </p>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                <div className="space-y-1">
                  <div className="flex items-center justify-between text-[10px] text-dim">
                    <span>Manual override (wording guidance only)</span>
                    <span>{toneNote.length}/300</span>
                  </div>
                  <div className="flex items-start gap-2">
                    <textarea
                      rows={2}
                      maxLength={300}
                      value={toneNote}
                      onChange={(e) => setToneNote(e.target.value)}
                      placeholder="Optional tone note for this contact (max 300 chars)…"
                      className="flex-1 resize-none rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-[11px] text-white outline-none placeholder:text-dim focus:border-violet/50"
                    />
                    <button
                      type="button"
                      disabled={Boolean(toneBusy)}
                      onClick={async () => {
                        setToneBusy("save_note");
                        setToneNotice(null);
                        try {
                          await put(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}`, {
                            manual_override: toneNote.trim(),
                          });
                          await loadContactTone(active.phone);
                          setToneNotice({ type: "ok", text: "Manual override saved." });
                        } catch (err) {
                          setToneNotice({ type: "error", text: formatToneError(err, "Save failed") });
                        } finally {
                          setToneBusy("");
                        }
                      }}
                      className="rounded-lg bg-violet px-3 py-1.5 text-[11px] font-medium text-white hover:bg-violet-soft disabled:opacity-40"
                    >
                      Save
                    </button>
                  </div>
                </div>

                {/* Preview Box: compare withoutTone vs withTone */}
                <div className="space-y-1.5 border-t border-line/50 pt-2">
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={previewInput}
                      onChange={(e) => setPreviewInput(e.target.value)}
                      placeholder="Preview: type a sample customer message…"
                      className="flex-1 rounded-lg border border-line bg-panel-2 px-2.5 py-1.5 text-[11px] text-white outline-none placeholder:text-dim focus:border-violet/50"
                    />
                    <button
                      type="button"
                      disabled={Boolean(toneBusy) || !previewInput.trim()}
                      onClick={async () => {
                        setToneBusy("preview");
                        setToneNotice(null);
                        try {
                          const res = await post(`/api/whatsapp/styles/${encodeURIComponent(active.phone)}/preview`, {
                            message: previewInput.trim(),
                          });
                          setPreviewOut(res);
                        } catch (err) {
                          setToneNotice({ type: "error", text: formatToneError(err, "Preview failed") });
                        } finally {
                          setToneBusy("");
                        }
                      }}
                      className="rounded-lg border border-violet/40 bg-violet/15 px-3 py-1.5 text-[11px] font-medium text-violet-200 hover:bg-violet/25 disabled:opacity-40"
                    >
                      {toneBusy === "preview" ? "Testing…" : "Preview"}
                    </button>
                  </div>
                  {previewOut && (
                    <div className="grid gap-2 md:grid-cols-2">
                      <div className="rounded border border-line bg-panel-2 p-2">
                        <p className="text-[10px] font-semibold text-dim">Without tone</p>
                        <p className="mt-1 text-[11px] text-slate-200">{previewOut.withoutTone}</p>
                      </div>
                      <div className="rounded border border-violet/40 bg-violet/10 p-2">
                        <p className="text-[10px] font-semibold text-violet-200">With tone</p>
                        <p className="mt-1 text-[11px] text-white">{previewOut.withTone}</p>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            <ThreadMessages key={active.id} id={active.id} />

            {/* Input bar */}
            <div className="flex items-center gap-3 border-t border-line p-4">
              <input
                value={draft}
                disabled={readOnly}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && send()}
                placeholder={readOnly ? "Read-only conversation" : "Type a message"}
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
                disabled={readOnly || sending || !draft.trim()}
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
