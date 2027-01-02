import { useEffect, useRef, useState } from "react";
import { del, post, put, request, requestResponse, useApi } from "../api.js";
import { Card } from "../ui.jsx";

const path = "/api/voice/omnivoice";
const field = "mt-1 w-full rounded-lg border border-line bg-panel-2 p-2.5 text-sm";
const button = "rounded-lg border border-line px-3 py-2 text-sm disabled:opacity-50";

export default function OmniVoiceClones({ recorder }) {
  const { data, error, reload, loading } = useApi(path, null, 0);
  const { data: profileData, reload: reloadProfile } = useApi("/api/voice/profile", null, 0);
  const [name, setName] = useState("");
  const [language, setLanguage] = useState("hi");
  const [text, setText] = useState("");
  const [previewLanguage, setPreviewLanguage] = useState("hi");
  const [languageSearch, setLanguageSearch] = useState("");
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [benchResult, setBenchResult] = useState({});
  const [playback, setPlayback] = useState(null);
  const audioRef = useRef(null);
  const [fileKey, setFileKey] = useState(0);
  const clip = recorder.clips[0];
  const disabled = !!busy || !data || !!data.unavailable;
  const languages = data?.preview_languages ?? { hi: "Hindi", en: "English" };
  const query = languageSearch.trim().toLowerCase();
  const matches = Object.entries(languages).filter(([id, label]) =>
    id.includes(query) || label.toLowerCase().includes(query));
  const tenantId = data?.tenant || "default";
  const selectedVoiceId = profileData?.voiceId || data?.selected_voice || "";
  const liveCallsEnabled = !!data?.live_calls;
  const measuredLatencies = (data?.voices || [])
    .filter(v => v.status === "ready")
    .map(v => benchResult[v.id]?.median_ms ?? v.latency_ms)
    .filter(v => typeof v === "number");
  const activeOmniUuid = selectedVoiceId.startsWith("omni:") ? selectedVoiceId.split(":")[2] : null;
  const activeLatencyMs = activeOmniUuid
    ? (benchResult[activeOmniUuid]?.median_ms ?? data?.voices?.find(v => v.id === activeOmniUuid)?.latency_ms ?? null)
    : (measuredLatencies.length ? Math.max(...measuredLatencies) : null);
  const liveCallsTooSlow = typeof activeLatencyMs === "number" && activeLatencyMs > 3000;
  const omniLastError = profileData?.omniLastError || null;

  useEffect(() => {
    if (recorder.recording && recorder.seconds >= 11) recorder.stop();
  }, [recorder.recording, recorder.seconds, recorder.stop]);
  useEffect(() => {
    if (!playback) return;
    const url = URL.createObjectURL(playback.blob);
    audioRef.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [playback]);

  async function perform(action, work) {
    setBusy(action);
    setMessage("");
    try { await work(); }
    catch (err) { setMessage(err.message || "Request failed. Please try again."); }
    finally { setBusy(""); }
  }

  function clearSample() {
    setFile(null);
    setFileKey(key => key + 1);
    if (clip) recorder.remove(0);
  }

  async function enroll() {
    const form = new FormData();
    form.append("recording", file || clip.blob, "consent");
    form.append("name", name.trim());
    form.append("language", language);
    if (data?.challenges?.[language]) {
      form.append("challenge_id", data.challenges[language]);
    }
    await request(path, { method: "POST", body: form });
    clearSample();
    setName("");
    setMessage("Voice created. You can preview it below.");
    await reload();
  }

  return <div className="mt-5 space-y-4">
    <Card>
      <h2 className="font-semibold">Clone your voice with OmniVoice</h2>
      <p className="mt-1 text-sm text-dim">Record the server-issued consent phrase in your own voice. Only your own or consented voices may be enrolled — cloning arbitrary third-party, celebrity, or customer voices is prohibited.</p>
      {loading && <p role="status">Loading OmniVoice…</p>}
      <div role="note" className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-saffron/40 bg-saffron/10 px-3 py-2 text-xs font-medium text-saffron">
        <span>DEV ONLY - non-commercial model (OmniVoice CC-BY-NC weights; disabled and unmounted in production)</span>
        {data?.mode && (
          <span className="rounded bg-panel-2 px-2 py-0.5 font-mono text-[11px] text-white">
            Mode: {data.mode === "kaggle_gpu" ? "Kaggle GPU" : "Local CPU"}
          </span>
        )}
      </div>
      {(error || data?.unavailable) && (
        <div role="status" className="mt-3 flex flex-wrap items-center gap-2 text-saffron">
          <span>{error || data.unavailable}</span>
          <button className={button} onClick={reload}>Retry</button>
          {/auth|token|401/i.test(error || "") && (
            <button
              className="rounded-lg bg-violet px-3 py-2 text-sm text-white"
              onClick={() => window.dispatchEvent(new CustomEvent("voiceflow:open-auth"))}
            >
              Sign in
            </button>
          )}
        </div>
      )}
      <fieldset disabled={disabled} className="mt-4 space-y-3 disabled:opacity-60">
        <label className="block text-sm">Voice name
          <input className={field} value={name} maxLength={80} onChange={e => setName(e.target.value)} />
        </label>
        <label className="block text-sm">Consent language
          <select className={field} value={language} disabled={recorder.recording} onChange={e => { clearSample(); setLanguage(e.target.value); }}>
            <option value="hi">Hindi</option><option value="en">English</option>
          </select>
        </label>
        {data?.phrases && <blockquote className="rounded-lg bg-panel-2 p-3" lang={language}>{data.phrases[language]}</blockquote>}
        {clip || file ? <div>
          {clip ? <audio controls src={clip.url} /> : <p>{file.name}</p>}
          <button className={button} onClick={clearSample}>Replace recording</button>
        </div> : <div className="flex flex-wrap items-center gap-3">
          <button className={button} onClick={() => recorder.recording ? recorder.stop() : perform("mic", recorder.start)}>
            {recorder.recording ? `Stop recording (${recorder.seconds}s)` : "Record phrase"}
          </button>
          <label className="text-sm">Or upload a 3–12 second recording
            <input key={fileKey} type="file" accept="audio/*" disabled={recorder.recording} className="block text-xs" onChange={e => {
              const selected = e.target.files?.[0];
              if (selected?.size > 4 * 1024 * 1024) { clearSample(); setMessage("Choose a recording under 4 MB."); }
              else { setFile(selected || null); setMessage(""); }
            }} />
          </label>
        </div>}
        <button className="rounded-lg bg-violet px-4 py-2 text-white disabled:opacity-50" disabled={!name.trim() || !(clip || file) || recorder.recording} onClick={() => perform("enroll", enroll)}>
          {busy === "enroll" ? "Verifying phrase and creating voice…" : "Create preview voice"}
        </button>
        {message && <p role="status" className="text-sm text-saffron">{message}</p>}
      </fieldset>
    </Card>
    {omniLastError && (
      <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
        Last OmniVoice error: {omniLastError}
      </div>
    )}
    {!!data?.voices.length && <Card>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Your preview voices</h2>
        <label className="flex items-center gap-2 text-xs text-dim">
          <input
            type="checkbox"
            checked={liveCallsEnabled && !liveCallsTooSlow}
            disabled={!!busy || liveCallsTooSlow}
            onChange={e => perform("live-calls", async () => {
              await put(`${path}/live-calls`, { enabled: e.target.checked });
              await reload();
            })}
          />
          <span>
            {liveCallsTooSlow
              ? `Too slow for live calls (${(activeLatencyMs / 1000).toFixed(1)} s per sentence)`
              : "Use in live calls"}
          </span>
        </label>
      </div>
      <label className="mt-3 block text-sm">Find a language
        <input type="search" className={field} placeholder="Search by name or language code"
          value={languageSearch} onChange={e => setLanguageSearch(e.target.value)} />
      </label>
      <label className="mt-3 block text-sm">Preview language
        <select className={field} value={previewLanguage} onChange={e => setPreviewLanguage(e.target.value)}>
          {!matches.some(([id]) => id === previewLanguage) &&
            <option value={previewLanguage}>{languages[previewLanguage]} (selected)</option>}
          {matches.map(([id, label]) => <option key={id} value={id}>{label} ({id})</option>)}
        </select>
      </label>
      {!matches.length && <p role="status" className="mt-1 text-sm text-dim">No languages match your search.</p>}
      <label className="mt-3 block text-sm">Preview text <textarea className={field} maxLength={240}
        placeholder={`Enter text in ${languages[previewLanguage]}`} value={text} onChange={e => setText(e.target.value)} /></label>
      {data.voices.map(voice => {
        const omniVid = `omni:${tenantId}:${voice.id}`;
        const isSelected = selectedVoiceId === omniVid;
        const medianMs = benchResult[voice.id]?.median_ms ?? voice.latency_ms;
        return <div key={voice.id} className="mt-3 flex flex-wrap items-center gap-2 border-t border-line/40 pt-3">
          <div className="mr-auto">
            <span className="font-medium">{voice.name}</span>
            {isSelected && <span className="ml-2 rounded bg-aqua/20 px-2 py-0.5 text-[11px] text-aqua">Active WhatsApp voice</span>}
            {typeof medianMs === "number" && <p className="text-xs text-dim">Median speed: {medianMs} ms ({(medianMs / 1000).toFixed(2)} s/sentence)</p>}
          </div>
          <button className={button} disabled={disabled || !text.trim() || voice.status !== "ready"} onClick={() => perform(voice.id, async () => {
            const result = await requestResponse(`${path}/${voice.id}/preview`, { method: "POST",
              headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, language: previewLanguage }) });
            setPlayback({ voice: voice.id, blob: await result.blob() });
          })}>{busy === voice.id ? "Generating…" : "Preview"}</button>
          {voice.status === "ready" && (
            <button className={button} disabled={!!busy} onClick={() => perform(`select-${voice.id}`, async () => {
              await post("/api/voice/select", { voice_id: omniVid, name: voice.name });
              setMessage(`Selected ${voice.name} for WhatsApp voice notes.`);
              await Promise.all([reload(), reloadProfile()]);
            })}>Use for WhatsApp voice notes</button>
          )}
          {voice.status === "ready" && (
            <button className={button} disabled={disabled} onClick={() => perform(`bench-${voice.id}`, async () => {
              const res = await post(`${path}/${voice.id}/benchmark`, {});
              setBenchResult(prev => ({ ...prev, [voice.id]: res }));
              setMessage(`Speed test median: ${res.median_ms} ms per sentence.`);
              await reload();
            })}>{busy === `bench-${voice.id}` ? "Testing…" : "Run speed test"}</button>
          )}
          {voice.status === "ready" && (
            <button className={button} disabled={!!busy} onClick={() => perform("revoke", async () => {
              await request(`${path}/${voice.id}/revoke`, { method: "POST" });
              if (playback?.voice === voice.id) setPlayback(null);
              setMessage("Consent revoked and reference audio/prompt removed.");
              await Promise.all([reload(), reloadProfile()]);
            })}>Revoke</button>
          )}
          <button className={button} disabled={!!busy} onClick={() => {
            if (window.confirm(`Delete the recording and clone for ${voice.name}?`)) perform("delete", async () => {
              const result = await del(`${path}/${voice.id}`);
              if (playback?.voice === voice.id) setPlayback(null);
              setMessage(result.status === "purged" ? "Voice deleted." : "Voice revoked. Retry deletion to remove remaining files.");
              await Promise.all([reload(), reloadProfile()]);
            });
          }}>Delete</button>
        </div>;
      })}
      {playback && <audio controls ref={audioRef} className="mt-3 w-full" aria-label="Generated OmniVoice preview" />}
    </Card>}
  </div>;
}
