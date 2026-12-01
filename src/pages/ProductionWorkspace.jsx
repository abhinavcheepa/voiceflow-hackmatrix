import { useState } from "react";
import { ExternalLink, Monitor, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { useApi, post } from "../api.js";
import { Card } from "../ui.jsx";

const TOOLS = [
  ["Workspace home", "/"], ["Voice cloning and speech", "/clone"], ["Voice design", "/design"],
  ["Saved voices", "/personas"], ["Voice gallery", "/gallery"], ["Video dubbing", "/dub"],
  ["Transcription", "/transcriptions"], ["Stories", "/stories"], ["Audiobooks", "/audiobook"],
  ["Projects", "/projects"], ["Audio tools", "/tools"], ["Batch queue", "/batch"],
  ["Workflows", "/workflows"], ["Calls", "/calls"], ["Integrations", "/integrations"],
  ["Model manager", "/settings/models"], ["Pronunciation", "/settings/pronunciation"],
  ["Workspace settings", "/settings/general"],
];

export default function ProductionWorkspace() {
  const { data, error, loading, reload } = useApi("/api/studio/status", null, 60000);
  const [tool, setTool] = useState("/");
  const [launching, setLaunching] = useState(false);
  const [message, setMessage] = useState("");
  const workspace = data?.web && data.workspaceUrl ? `${data.workspaceUrl}/#${tool}` : null;

  async function openDesktop() {
    setLaunching(true);
    setMessage("");
    try {
      await post("/api/studio/desktop", {});
      setMessage("VoiceStudio Desktop is opening.");
      await reload();
    } catch (e) {
      setMessage(e.message);
    } finally {
      setLaunching(false);
    }
  }

  return (
    <section className="mt-4 space-y-3" aria-label="Production workspace">
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold">Production workspace</h2>
            <p role="status" className="mt-1 text-xs text-dim">
              {loading ? "Checking VoiceStudio…" : error || (data?.online
                ? `VoiceStudio ${data.version || ""} connected`.trim() : data?.detail || "VoiceStudio is offline.")}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {data?.desktop && (
              <button onClick={openDesktop} disabled={launching}
                className="flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm disabled:opacity-50">
                <Monitor className="size-4" /> Open desktop studio
              </button>
            )}
            <button onClick={reload} aria-label="Refresh studio connection" title="Refresh connection"
              className="rounded-lg border border-line p-2 text-dim hover:text-white"><RefreshCw className="size-4" /></button>
          </div>
        </div>
        {message && <p role="status" className="mt-2 text-xs text-dim">{message}</p>}
        {workspace ? (
          <div className="mt-4 flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1 text-xs text-dim">Studio tool
              <select value={tool} onChange={(e) => setTool(e.target.value)}
                className="rounded-lg border border-line bg-panel-2 px-3 py-2 text-sm text-white">
                {TOOLS.map(([label, path]) => <option value={path} key={path}>{label}</option>)}
              </select>
            </label>
            <a href={workspace} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-2 rounded-lg bg-violet px-3 py-2 text-sm font-medium text-white">
              Open in new tab <ExternalLink className="size-3.5" />
            </a>
          </div>
        ) : !loading && (
          <p className="mt-4 text-sm text-dim">
            {data?.online && data.detail ? data.detail : data?.desktop ? "Use the desktop studio for production tools and system-wide dictation." :
              "Start VoiceStudio on the host to use its production tools."}{" "}
            <a className="text-violet-soft underline" href="https://github.com/debpalash/VoiceStudio/releases/tag/v0.5.8"
              target="_blank" rel="noreferrer">VoiceStudio download</a>
          </p>
        )}
        <p className="mt-3 text-xs text-dim">
          To use a studio voice or speech recognizer for VoiceFlow calls and WhatsApp, select its provider in{" "}
          <Link to="/app/models" className="text-violet-soft underline">Model Engine</Link>.
        </p>
      </Card>
      {workspace && data.embeddable && (
        <iframe title="VoiceStudio production tools" src={workspace} allow="microphone; fullscreen; clipboard-write"
          referrerPolicy="no-referrer" className="h-[78vh] min-h-[480px] w-full rounded-2xl border border-line bg-panel" />
      )}
    </section>
  );
}
