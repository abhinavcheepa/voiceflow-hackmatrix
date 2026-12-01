import { useState } from "react";
import { Cpu, Zap, DollarSign, CheckCircle2, ShieldCheck, Sparkles, RefreshCw, AlertTriangle } from "lucide-react";
import { Card } from "../ui.jsx";
import { useApi, post } from "../api.js";

export default function ModelHub() {
  const { data: hub, reload, loading } = useApi("/api/models/hub", null, 0);
  const [tab, setTab] = useState("llm");
  const [busy, setBusy] = useState(null);
  const [notice, setNotice] = useState(null);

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
            Configure LLM, TTS and STT providers dynamically with live cost and benchmark tracking.
          </p>
        </div>
        <button
          onClick={() => reload()}
          disabled={loading}
          className="flex items-center gap-1.5 rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs font-medium text-dim hover:text-white transition"
        >
          <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh Providers
        </button>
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
              {activeLlm?.latency || "not measured"}
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-violet/10 px-2 py-0.5 text-[10px] font-medium text-violet-soft">
              <DollarSign className="size-2.5" />
              {activeLlm?.cost || "Free Tier"}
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
              {activeTts?.latency || "not measured"}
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
              {activeStt?.latency || "not measured"}
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-blue-500/10 px-2 py-0.5 text-[10px] font-medium text-blue-400">
              {activeStt?.cost || "Free Tier"}
            </span>
          </div>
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
        {currentList.map((m) => (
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
                <span className="inline-flex items-center gap-1 rounded-md bg-panel-2 border border-line px-2 py-0.5 text-[10px] font-medium text-emerald-400">
                  <Zap className="size-2.5" />
                  {m.latency}
                </span>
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

              <p className="mt-3 text-xs leading-relaxed text-dim">
                {m.description}
              </p>
            </div>

            <div className="mt-5 pt-3 border-t border-line/60 flex items-center justify-between">
              <span className="text-[11px] text-dim font-mono truncate max-w-[150px]">
                {m.id}
              </span>
              {m.is_active ? (
                <span className="text-xs text-aqua font-medium flex items-center gap-1">
                  <CheckCircle2 className="size-3.5" /> Active Provider
                </span>
              ) : !m.configured ? (
                <button
                  disabled
                  title="Configure API key in backend/.env to activate"
                  className="rounded-xl border border-line bg-panel-2 px-3 py-1.5 text-xs font-medium text-dim cursor-not-allowed opacity-50"
                >
                  Key Unconfigured
                </button>
              ) : (
                <button
                  onClick={() => handleSwitch(tab, m.id)}
                  disabled={busy === m.id}
                  className="rounded-xl border border-line bg-panel-2 hover:bg-aqua/15 hover:border-aqua/50 hover:text-aqua px-3 py-1.5 text-xs font-medium text-white transition disabled:opacity-50"
                >
                  {busy === m.id ? "Activating..." : "Switch to this"}
                </button>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
