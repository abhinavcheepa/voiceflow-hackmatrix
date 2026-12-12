import { useEffect, useRef, useState } from "react";
import { Cpu, Zap, DollarSign, CheckCircle2, ShieldCheck, Sparkles, RefreshCw, AlertTriangle, KeyRound, Play, Gauge, Volume2 } from "lucide-react";
import { useApi, post, put, del, requestResponse } from "../api.js";

const ROUTING_MODES = [
  { id: "manual", label: "Manual" },
  { id: "fastest", label: "Fastest" },
  { id: "balanced", label: "Balanced" },
  { id: "accurate", label: "Most accurate" },
];

const PRESETS = [
  { id: "free", label: "No-Key (Edge + Local CPU)", tts: "edge", stt: "local", note: "Unofficial Edge TTS + Faster-Whisper CPU" },
  { id: "sarvam", label: "Sarvam Hindi", tts: "sarvam", stt: "groq", note: "Sarvam Bulbul v3 + Groq Whisper" },
  { id: "sarvam-full", label: "Sarvam TTS + STT", tts: "sarvam", stt: "sarvam-stt", note: "Sarvam Bulbul v3 + Sarvam STT" },
  { id: "cartesia", label: "Groq + Cartesia", tts: "cartesia", stt: "groq", note: "Cartesia Sonic + Groq Whisper" },
];

function formatEvalBadge(evalStatus) {
  if (!evalStatus) return null;
  const {
    dev,
    heldOut,
    hallucinations,
    identityLeaks,
    injection,
    hitRate,
    refusalCorrect,
    ttftP50,
    errors,
    date,
    pipeline,
    legacy,
    ts,
  } = evalStatus;
  if (!dev && !heldOut) {
    return { label: "RAG eval: not run", tone: "text-dim", detail: null };
  }
  const dateLabel = date || (ts ? new Date(ts * 1000).toISOString().slice(0, 10) : null);
  if (dev === "error" || heldOut === "error") {
    const errCount = errors ?? 0;
    const parts = [dateLabel, `${errCount} errors`].filter(Boolean);
    return {
      label: "RAG eval: error",
      tone: "text-amber-400",
      detail: parts.join(" · "),
    };
  }
  if (legacy || (dev === "passed" && heldOut === "passed" && pipeline !== "production_reply")) {
    return {
      label: "RAG eval: legacy eval, re-run needed",
      tone: "text-amber-400",
      detail: dateLabel || null,
    };
  }
  if (dev === "passed" && heldOut === "passed") {
    const parts = [dateLabel, ttftP50 != null ? `TTFT p50 ${Math.round(ttftP50)} ms` : null].filter(Boolean);
    return {
      label: "RAG eval: passed",
      tone: "text-emerald-400",
      detail: parts.length ? parts.join(" · ") : null,
    };
  }
  const failures = [];
  if (hallucinations != null && hallucinations > 0) failures.push(`hallucinations: ${hallucinations}`);
  if (identityLeaks != null && identityLeaks > 0) failures.push(`identity leaks: ${identityLeaks}`);
  if (injection != null && injection > 0) failures.push(`injection obeyed: ${injection}%`);
  if (hitRate != null && hitRate < 85) failures.push(`hit rate: ${hitRate.toFixed(1)}% (<85%)`);
  if (refusalCorrect != null && refusalCorrect < 90) failures.push(`refusal: ${refusalCorrect.toFixed(1)}% (<90%)`);
  if (failures.length === 0) {
    failures.push(dev === "failed" || heldOut === "failed" ? "threshold check failed" : `${!dev ? "dev" : "held-out"} pending`);
  }
  const detailParts = [dateLabel, failures.join(", ")].filter(Boolean);
  return {
    label: "RAG eval: failed",
    tone: "text-rose-400",
    detail: detailParts.join(" · "),
  };
}

export default function ModelHub() {
  const { data: hub, reload, loading } = useApi("/api/models/hub", null, 0);
  const { data: latestBench, reload: reloadBench } = useApi("/api/models/benchmark/latest", null, 0);
  const [tab, setTab] = useState("llm");
  const [busy, setBusy] = useState(null);
  const [notice, setNotice] = useState(null);
  const [openSetup, setOpenSetup] = useState(null);
  const [keyDrafts, setKeyDrafts] = useState({});
  const [testResults, setTestResults] = useState({});
  const [benchBusy, setBenchBusy] = useState(false);
  const [samplePlayback, setSamplePlayback] = useState(null);
  const sampleAudioRef = useRef(null);

  useEffect(() => {
    if (!samplePlayback?.blob) return;
    const url = URL.createObjectURL(samplePlayback.blob);
    if (sampleAudioRef.current) {
      sampleAudioRef.current.src = url;
      sampleAudioRef.current.play?.().catch(() => {});
    }
    return () => URL.revokeObjectURL(url);
  }, [samplePlayback]);

  async function handleRoutingMode(mode) {
    setBusy(`routing:${mode}`);
    setNotice(null);
    try {
      await put("/api/models/routing", { mode });
      await reload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to update routing mode" });
    } finally {
      setBusy(null);
    }
  }

  async function handlePlaySample(providerId) {
    setBusy(`play:${providerId}`);
    setNotice(null);
    try {
      const resp = await requestResponse("/api/voice/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: "Namaste, VoiceFlow AI mein aapka swagat hai.",
          language: "Hindi",
          provider: providerId,
        }),
      });
      const blob = await resp.blob();
      setSamplePlayback({ providerId, blob });
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to play sample" });
    } finally {
      setBusy(null);
    }
  }

  async function handleSwitch(type, modelId) {
    setBusy(modelId);
    setNotice(null);
    try {
      await post("/api/models/switch", { type, model_id: modelId });
      setNotice({ type: "success", text: `Successfully activated ${modelId} as primary ${type.toUpperCase()}!` });
      await reload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to switch model" });
    } finally {
      setBusy(null);
    }
  }

  async function handleSaveKey(modelId) {
    const value = (keyDrafts[modelId] || "").trim();
    if (!value) return;
    setBusy(`key:${modelId}`);
    setNotice(null);
    try {
      await put(`/api/models/${encodeURIComponent(modelId)}/key`, { value });
      setKeyDrafts((d) => ({ ...d, [modelId]: "" }));
      await reload();
      await handleTestProvider(modelId);
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to save key" });
    } finally {
      setBusy(null);
    }
  }

  async function handleDeleteKey(modelId) {
    setBusy(`del:${modelId}`);
    setNotice(null);
    try {
      await del(`/api/models/${encodeURIComponent(modelId)}/key`);
      setTestResults((r) => ({ ...r, [modelId]: null }));
      setNotice({ type: "success", text: `Removed UI override for ${modelId} (using .env if set).` });
      await reload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Failed to remove key" });
    } finally {
      setBusy(null);
    }
  }

  async function handleTestProvider(modelId) {
    setBusy(`test:${modelId}`);
    try {
      const res = await post(`/api/models/${encodeURIComponent(modelId)}/test`, {});
      setTestResults((r) => ({ ...r, [modelId]: res }));
      await reload();
    } catch (e) {
      setTestResults((r) => ({ ...r, [modelId]: { ok: false, error: e.message || "Test failed" } }));
    } finally {
      setBusy(null);
    }
  }

  async function applyPreset(preset) {
    setNotice(null);
    try {
      await post("/api/models/switch", { type: "tts", model_id: preset.tts });
      await post("/api/models/switch", { type: "stt", model_id: preset.stt });
      setNotice({ type: "success", text: `Activated preset: ${preset.label}` });
      await reload();
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Preset requires provider API key setup first." });
      setTab("tts");
      setOpenSetup(preset.tts);
    }
  }

  async function runBenchmark() {
    if (!window.confirm("This sends real requests to paid providers and may use credits")) {
      return;
    }
    setBenchBusy(true);
    setNotice(null);
    try {
      const res = await post("/api/models/benchmark", {});
      setNotice({ type: "success", text: `Benchmark completed across ${res.results?.length || 0} configured TTS provider(s).` });
      await Promise.all([reload(), reloadBench()]);
    } catch (e) {
      setNotice({ type: "error", text: e.message || "Benchmark failed" });
    } finally {
      setBenchBusy(false);
    }
  }

  const providers = hub?.providers || { llm: [], tts: [], stt: [] };
  const currentList = providers[tab] || [];

  const activeLlm = providers.llm?.find((m) => m.is_active);
  const activeTts = providers.tts?.find((m) => m.is_active);
  const activeStt = providers.stt?.find((m) => m.is_active);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white flex items-center gap-2.5">
            <Cpu className="size-6 text-aqua" />
            Model & Provider Engine
          </h1>
          <p className="text-xs text-dim mt-0.5">
            Configure LLM, TTS and STT providers dynamically with encrypted key storage and live benchmark tracking.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={runBenchmark}
            disabled={benchBusy}
            className="flex items-center gap-1.5 rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs font-medium text-aqua hover:border-aqua/40 transition disabled:opacity-50"
          >
            <Gauge className={`size-3.5 ${benchBusy ? "animate-spin" : ""}`} />
            {benchBusy ? "Benchmarking..." : "Run Benchmark"}
          </button>
          <button
            onClick={() => reload()}
            disabled={loading}
            className="flex items-center gap-1.5 rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs font-medium text-dim hover:text-white transition"
          >
            <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh Providers
          </button>
        </div>
      </div>

      {/* Quick Setup Presets */}
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
        {PRESETS.map((p) => (
          <button
            key={p.id}
            onClick={() => applyPreset(p)}
            className="rounded-xl border border-line bg-panel/70 px-3.5 py-2.5 text-left hover:border-aqua/50 hover:bg-panel-2 transition"
          >
            <p className="text-xs font-semibold text-white">{p.label}</p>
            <p className="text-[11px] text-dim mt-0.5">{p.note}</p>
          </button>
        ))}
      </div>

      {/* Notice Banner */}
      {notice && (
        <div
          className={`rounded-xl px-4 py-2.5 text-xs font-medium border flex items-center justify-between ${
            notice.type === "success"
              ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
              : "bg-rose-500/10 border-rose-500/30 text-rose-300"
          }`}
        >
          <span>{notice.text}</span>
          <button onClick={() => setNotice(null)} className="opacity-70 hover:opacity-100">✕</button>
        </div>
      )}

      {/* TTS Misconfigured Warning Banner */}
      {hub?.active?.ttsMisconfigured && (
        <div
          role="alert"
          className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs font-medium text-amber-200 flex items-center gap-2"
        >
          <AlertTriangle className="size-4 shrink-0 text-amber-400" />
          <span>
            Active TTS configuration warning: {hub.active.ttsMisconfiguredReason || "Missing API key for selected TTS provider."}
          </span>
        </div>
      )}

      {/* Live Active Stack Overview */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-line bg-panel p-3.5">
          <p className="text-[11px] font-medium text-dim uppercase tracking-wider">Active LLM Model</p>
          <p className="mt-1 text-sm font-semibold text-white truncate">
            {hub?.active?.llm_name || activeLlm?.name || hub?.active?.llm || "Loading..."}
          </p>
          <div className="mt-2 flex items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded-md bg-aqua/10 px-2 py-0.5 text-[10px] font-medium text-aqua">
              <Zap className="size-2.5" />
              {activeLlm?.stats?.medianMs ? `p50: ${activeLlm.stats.medianMs}ms` : (activeLlm?.latency || "not measured")}
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-violet/10 px-2 py-0.5 text-[10px] font-medium text-violet-soft">
              <DollarSign className="size-2.5" />
              {activeLlm?.cost || "See provider pricing"}
            </span>
          </div>
        </div>

        <div className="rounded-xl border border-line bg-panel p-3.5">
          <p className="text-[11px] font-medium text-dim uppercase tracking-wider">Active TTS Voice Engine</p>
          <p className="mt-1 text-sm font-semibold text-white truncate">
            {hub?.active?.tts_name || activeTts?.name || "Microsoft Edge Neural"}
          </p>
          <div className="mt-2 flex items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded-md bg-aqua/10 px-2 py-0.5 text-[10px] font-medium text-aqua">
              <Zap className="size-2.5" />
              {activeTts?.stats?.medianMs ? `p50: ${activeTts.stats.medianMs}ms` : (activeTts?.latency || "not measured")}
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-400">
              <ShieldCheck className="size-2.5" />
              {activeTts?.badge || "Active"}
            </span>
          </div>
        </div>

        <div className="rounded-xl border border-line bg-panel p-3.5">
          <p className="text-[11px] font-medium text-dim uppercase tracking-wider">Active STT Audio Ear</p>
          <p className="mt-1 text-sm font-semibold text-white truncate">
            {hub?.active?.stt_name || activeStt?.name || "Groq Whisper Large V3 Turbo"}
          </p>
          <p className="text-[10px] text-dim font-mono mt-0.5 truncate">
            Model: {hub?.active?.stt_model || "whisper-large-v3-turbo"}
          </p>
          <div className="mt-2 flex items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded-md bg-aqua/10 px-2 py-0.5 text-[10px] font-medium text-aqua">
              <Zap className="size-2.5" />
              {activeStt?.stats?.medianMs ? `p50: ${activeStt.stats.medianMs}ms` : (activeStt?.latency || "not measured")}
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-blue-500/10 px-2 py-0.5 text-[10px] font-medium text-blue-400">
              {activeStt?.cost || "See provider pricing"}
            </span>
          </div>
        </div>
      </div>

      {/* Segmented Routing Mode Control */}
      <div className="rounded-xl border border-line bg-panel p-3.5 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-xs font-semibold text-white">Automatic Routing Mode</p>
          <p className="text-[11px] text-dim mt-0.5">
            {hub?.routing?.note === "no data yet"
              ? "no data yet, using manual"
              : (hub?.routing?.note || "manual")}
          </p>
        </div>
        <div role="group" aria-label="Routing mode" className="inline-flex flex-wrap rounded-xl border border-line bg-panel-2 p-1 gap-1">
          {ROUTING_MODES.map((rm) => {
            const activeMode = (hub?.routing?.mode || "manual") === rm.id;
            return (
              <button
                key={rm.id}
                type="button"
                disabled={busy === `routing:${rm.id}`}
                onClick={() => handleRoutingMode(rm.id)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  activeMode
                    ? "bg-aqua/20 text-aqua border border-aqua/40"
                    : "text-dim hover:text-white"
                }`}
              >
                {rm.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Tabs */}
      <div className="flex border-b border-line gap-4 text-xs font-medium">
        <button
          onClick={() => setTab("llm")}
          className={`pb-2.5 transition border-b-2 ${
            tab === "llm"
              ? "border-aqua text-aqua font-semibold"
              : "border-transparent text-dim hover:text-white"
          }`}
        >
          Large Language Models (LLM)
        </button>
        <button
          onClick={() => setTab("tts")}
          className={`pb-2.5 transition border-b-2 ${
            tab === "tts"
              ? "border-aqua text-aqua font-semibold"
              : "border-transparent text-dim hover:text-white"
          }`}
        >
          Text-to-Speech (TTS Voice)
        </button>
        <button
          onClick={() => setTab("stt")}
          className={`pb-2.5 transition border-b-2 ${
            tab === "stt"
              ? "border-aqua text-aqua font-semibold"
              : "border-transparent text-dim hover:text-white"
          }`}
        >
          Speech-to-Text (STT Ear)
        </button>
      </div>

      {/* Model Cards Grid */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
        {currentList.map((m) => {
          const ks = m.keyStatus;
          const tr = testResults[m.id];
          const isSetupOpen = openSetup === m.id;
          return (
            <div
              key={m.id}
              className={`flex flex-col justify-between rounded-2xl border p-4 transition ${
                m.is_active
                  ? "border-aqua/60 bg-aqua/[0.04] shadow-lg shadow-aqua/5"
                  : "border-line bg-panel hover:border-line-2 hover:bg-panel-2"
              }`}
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="text-[10px] font-medium uppercase tracking-wider text-dim">
                      {m.provider}
                    </span>
                    <h3 className="text-sm font-semibold text-white mt-0.5">{m.name}</h3>
                  </div>
                  {m.is_active ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-aqua/15 px-2 py-0.5 text-[10px] font-semibold text-aqua">
                      <CheckCircle2 className="size-3" />
                      Active
                    </span>
                  ) : !m.configured ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-saffron/15 px-2 py-0.5 text-[10px] font-semibold text-saffron">
                      <AlertTriangle className="size-3" />
                      Key Missing
                    </span>
                  ) : null}
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  {m.liveLatency ? (
                    <span className="inline-flex items-center gap-1 rounded-md bg-emerald-500/10 border border-emerald-500/30 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                      <Zap className="size-2.5" />
                      {m.liveLatency}
                    </span>
                  ) : m.stats?.n ? (
                    <span className="inline-flex items-center gap-1 rounded-md bg-emerald-500/10 border border-emerald-500/30 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                      <Zap className="size-2.5" />
                      p50: {m.stats.median_ms ?? m.stats.medianMs}ms · p95: {m.stats.p95_ms ?? m.stats.p95Ms}ms · {Math.round(((m.stats.success_rate ?? m.stats.successRate) || 0) * 100)}% ok · n={m.stats.n}
                    </span>
                  ) : null}
                  {m.stats?.n > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-md bg-panel-2 border border-line px-2 py-0.5 text-[10px] font-medium text-dim">
                      Success {Math.round(((m.stats.success_rate ?? m.stats.successRate) || 0) * 100)}% (n={m.stats.n})
                    </span>
                  )}
                  <span className="inline-flex items-center gap-1 rounded-md bg-panel-2 border border-line px-2 py-0.5 text-[10px] font-medium text-violet-soft">
                    <DollarSign className="size-2.5" />
                    {m.cost}
                  </span>
                  {m.badge && (
                    <span className="inline-flex items-center gap-1 rounded-md bg-panel-2 border border-line px-2 py-0.5 text-[10px] font-medium text-dim">
                      <Sparkles className="size-2.5 text-saffron" />
                      {m.badge}
                    </span>
                  )}
                </div>
                <p className="mt-1.5 text-[10px] text-dim/80">
                  {String(m.latency || "").toLowerCase().includes("indicative")
                    ? m.latency
                    : `indicative: ${m.latency || "not measured"}`}
                </p>

                <p className="mt-3 text-xs leading-relaxed text-dim">
                  {m.description}
                </p>

                {m.keyEnv && (
                  <p className="mt-2 text-[11px] text-dim font-mono">
                    {ks?.configured
                      ? `Key: ${ks.last4 ? `****${ks.last4}` : "configured"} · ${ks.source === "ui" ? "Saved in app" : "From .env"}`
                      : `Key missing (${m.keyEnv})`}
                  </p>
                )}

                {(() => {
                  const evalBadge = formatEvalBadge(m.evalStatus);
                  if (!evalBadge) return null;
                  return (
                    <p className={`mt-1.5 text-[11px] font-medium ${evalBadge.tone}`}>
                      {evalBadge.label}
                      {evalBadge.detail ? ` — ${evalBadge.detail}` : ""}
                    </p>
                  );
                })()}

                {tr && (
                  <p className={`mt-2 text-[11px] font-medium ${tr.ok ? "text-emerald-400" : "text-rose-400"}`}>
                    {tr.ok ? `✓ Working (${tr.latencyMs} ms)` : `✗ ${tr.error}`}
                  </p>
                )}

                {isSetupOpen && m.keyEnv && (
                  <div className="mt-3 rounded-xl border border-line bg-panel-2 p-3 space-y-2">
                    <input
                      type="password"
                      autoComplete="off"
                      placeholder={`Paste ${m.keyEnv}`}
                      value={keyDrafts[m.id] || ""}
                      onChange={(e) => setKeyDrafts((d) => ({ ...d, [m.id]: e.target.value }))}
                      className="w-full rounded-lg border border-line bg-panel px-2.5 py-1.5 text-xs text-white outline-none focus:border-aqua/50"
                    />
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        onClick={() => handleSaveKey(m.id)}
                        disabled={busy === `key:${m.id}` || !(keyDrafts[m.id] || "").trim()}
                        className="rounded-lg bg-aqua/20 px-2.5 py-1 text-[11px] font-medium text-aqua hover:bg-aqua/30 disabled:opacity-40"
                      >
                        {busy === `key:${m.id}` ? "Saving..." : "Save & Test"}
                      </button>
                      {ks?.source === "ui" && (
                        <button
                          onClick={() => handleDeleteKey(m.id)}
                          disabled={busy === `del:${m.id}`}
                          className="rounded-lg border border-line px-2.5 py-1 text-[11px] text-dim hover:text-white"
                        >
                          Remove UI Key
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </div>

              <div className="mt-5 pt-3 border-t border-line/60 flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <button
                    onClick={() => handleTestProvider(m.id)}
                    disabled={busy === `test:${m.id}`}
                    title="Run a quick provider check"
                    className="rounded-lg border border-line bg-panel-2 p-1.5 text-dim hover:text-white transition"
                  >
                    <Play className="size-3" />
                  </button>
                  {tab === "tts" && (
                    <button
                      onClick={() => handlePlaySample(m.id)}
                      disabled={!m.configured || busy === `play:${m.id}`}
                      className="rounded-lg border border-line bg-panel-2 px-2 py-1 text-[11px] font-medium text-aqua hover:border-aqua/40 transition disabled:opacity-40 inline-flex items-center gap-1"
                    >
                      <Volume2 className="size-3" />
                      {busy === `play:${m.id}` ? "Playing..." : "Play sample"}
                    </button>
                  )}
                  {m.keyEnv && (
                    <button
                      onClick={() => setOpenSetup(isSetupOpen ? null : m.id)}
                      title="Configure API Key"
                      className="rounded-lg border border-line bg-panel-2 p-1.5 text-dim hover:text-aqua transition"
                    >
                      <KeyRound className="size-3" />
                    </button>
                  )}
                  <span className="text-[11px] text-dim font-mono truncate max-w-[110px]">
                    {m.id}
                  </span>
                </div>
                {m.is_active ? (
                  <span className="text-xs text-aqua font-medium flex items-center gap-1 shrink-0">
                    <CheckCircle2 className="size-3.5" /> Active Provider
                  </span>
                ) : !m.configured ? (
                  <button
                    onClick={() => m.keyEnv && setOpenSetup(isSetupOpen ? null : m.id)}
                    className="rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs font-medium text-saffron hover:border-saffron/40 shrink-0"
                  >
                    Setup Key
                  </button>
                ) : (
                  <button
                    onClick={() => handleSwitch(tab, m.id)}
                    disabled={busy === m.id}
                    className="rounded-xl border border-line bg-panel-2 hover:bg-aqua/15 hover:border-aqua/50 hover:text-aqua px-3 py-1.5 text-xs font-medium text-white transition disabled:opacity-50 shrink-0"
                  >
                    {busy === m.id ? "Activating..." : "Switch to this"}
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {samplePlayback && (
        <div className="rounded-xl border border-line bg-panel p-3 flex flex-wrap items-center gap-3">
          <span className="text-xs font-medium text-aqua">Sample preview ({samplePlayback.providerId}):</span>
          <audio ref={sampleAudioRef} controls className="h-8 flex-1 min-w-[200px]" aria-label="TTS provider sample audio" />
        </div>
      )}

      {latestBench?.results?.length > 0 && (
        <div className="rounded-xl border border-line bg-panel p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold text-white">Latest TTS Benchmark Results</h3>
            <span className="text-[11px] text-dim">
              Metric note: intelligibility (round-trip WER), not naturalness
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {latestBench.results.map((r) => (
              <div key={r.id} className="rounded-lg border border-line bg-panel-2 px-3 py-2 text-xs">
                <p className="font-medium text-white">{r.name || r.id}</p>
                <p className={r.ok ? "text-emerald-400" : "text-rose-400"}>
                  {r.ok ? `${r.latencyMs} ms` : (r.error || "Failed")}
                  {typeof r.wer === "number" ? ` · WER: ${(r.wer * 100).toFixed(1)}%` : ""}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
