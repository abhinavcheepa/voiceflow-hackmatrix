import { useEffect, useRef, useState } from "react";
import { ShieldAlert, Mic, Square, Play, Trash2, Volume2, BookOpen, RefreshCw } from "lucide-react";
import { Card, Waveform } from "../ui.jsx";
import { del, getApiToken, getCsrfToken, post, put, request, requestResponse, useApi, API } from "../api.js";

const SAMPLE_SENTENCES = {
  hi: "नमस्ते, मैं आपकी कैसे मदद कर सकता हूँ?",
  mr: "नमस्कार, मी तुमची कशी मदत करू शकतो?",
  ta: "வணக்கம், நான் உங்களுக்கு எப்படி உதவ முடியும்?",
  te: "నమస్కారం, నేను మీకు ఎలా సహాయం చేయగలను?",
};

const STATUS_BADGE_CLASS = {
  stable: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  experimental: "bg-saffron/15 text-saffron border-saffron/30",
  unavailable: "bg-zinc-700/40 text-dim border-line",
};

const field = "mt-1 w-full rounded-xl border border-line bg-panel-2 px-3 py-2 text-sm outline-none focus:border-violet/50";
const btn = "rounded-xl border border-line bg-panel-2 px-3.5 py-2 text-sm text-white hover:border-violet/50 disabled:opacity-40 transition";

export default function IndicVoicePanel({ recorder }) {
  const { data: ws, reload: reloadWs } = useApi("/api/voice/indic", null, 0);
  const { data: langData, reload: reloadLangs } = useApi("/api/voices/languages", null, 0);
  const { data: profile, reload: reloadProfile } = useApi("/api/voice/profile", null, 0);

  const [name, setName] = useState("");
  const [consentLang, setConsentLang] = useState("hi");
  const [challenge, setChallenge] = useState(null);
  const [file, setFile] = useState(null);
  const [previewLang, setPreviewLang] = useState("hi");
  const [previewText, setPreviewText] = useState(SAMPLE_SENTENCES.hi);
  const [busy, setBusy] = useState(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [playbackUrl, setPlaybackUrl] = useState(null);
  const [showLicences, setShowLicences] = useState(false);
  const audioRef = useRef(null);

  const languages = langData?.languages || ws?.languages || [
    { code: "hi", name: "Hindi", status: "unavailable" },
    { code: "mr", name: "Marathi", status: "unavailable" },
    { code: "ta", name: "Tamil", status: "unavailable" },
    { code: "te", name: "Telugu", status: "unavailable" },
  ];

  const activeClip = recorder.clips[recorder.clips.length - 1];
  const recordedAudio = activeClip?.blob || file;

  useEffect(() => {
    if (ws?.challenges?.[consentLang] && !challenge) {
      setChallenge({
        challenge_id: ws.challenges[consentLang].challenge_id,
        phrase: ws.challenges[consentLang].phrase,
        language: consentLang,
      });
    }
  }, [ws, consentLang, challenge]);

  useEffect(() => {
    return () => {
      if (playbackUrl) URL.revokeObjectURL(playbackUrl);
    };
  }, [playbackUrl]);

  async function refreshChallenge(targetLang = consentLang) {
    setError("");
    try {
      const next = await post("/api/voice/indic/challenge", { language: targetLang });
      setChallenge(next);
    } catch (e) {
      setError(e.message || "Could not refresh consent phrase.");
    }
  }

  async function enrollVoice() {
    if (!name.trim() || !recordedAudio || !challenge?.challenge_id) return;
    setBusy("enroll");
    setError("");
    setMessage("");
    try {
      const form = new FormData();
      form.append("name", name.trim());
      form.append("language", consentLang);
      form.append("challenge_id", challenge.challenge_id);
      form.append("recording", recordedAudio, recordedAudio.name || "consent.webm");
      const token = getApiToken();
      const csrf = getCsrfToken();
      const resp = await fetch(`${API}/api/voice/indic/enroll`, {
        method: "POST",
        credentials: "include",
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        body: form,
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(body.detail || resp.statusText);
      setName("");
      setFile(null);
      setChallenge(null);
      setMessage(`Enrolled consented voice "${body.name || name.trim()}".`);
      await Promise.all([reloadWs(), reloadLangs()]);
    } catch (e) {
      setError(e.message || "Enrollment failed.");
    } finally {
      setBusy(null);
    }
  }

  async function previewVoice(voiceId) {
    setBusy(`preview:${voiceId}`);
    setError("");
    try {
      const resp = await requestResponse(`/api/voice/indic/${voiceId}/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: previewText.trim(), language: previewLang }),
      });
      const nextUrl = URL.createObjectURL(await resp.blob());
      setPlaybackUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return nextUrl;
      });
    } catch (e) {
      setError(e.message || "Preview failed.");
    } finally {
      setBusy(null);
    }
  }

  async function selectVoice(voice) {
    setBusy(`select:${voice.voice_id}`);
    setError("");
    try {
      const tenant = voice.tenant_id || "default";
      await post("/api/voice/select", {
        voice_id: `indic:${tenant}:${voice.voice_id}`,
        name: voice.name,
      });
      setMessage(`Selected "${voice.name}" for VoiceFlow calls & WhatsApp replies.`);
      await Promise.all([reloadWs(), reloadProfile()]);
    } catch (e) {
      setError(e.message || "Could not select voice.");
    } finally {
      setBusy(null);
    }
  }

  async function revokeVoice(voice) {
    if (!window.confirm(`Revoke consent and delete "${voice.name}"?`)) return;
    setBusy(`revoke:${voice.voice_id}`);
    setError("");
    try {
      await del(`/api/voice/indic/${voice.voice_id}`);
      setMessage(`Consent revoked and voice "${voice.name}" deleted from voice-core.`);
      await Promise.all([reloadWs(), reloadProfile()]);
    } catch (e) {
      setError(e.message || "Could not revoke voice.");
    } finally {
      setBusy(null);
    }
  }

  async function toggleExperimental(nextVal) {
    setBusy("exp");
    setError("");
    try {
      await put("/api/voice/indic/experimental", { enabled: nextVal });
      await Promise.all([reloadWs(), reloadLangs()]);
    } catch (e) {
      setError(e.message || "Failed to update experimental setting.");
    } finally {
      setBusy(null);
    }
  }

  const selectedLangObj = languages.find((l) => l.code === previewLang) || languages[0];

  return (
    <div className="mt-4 space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-semibold">IndicVoice Cloning (From Scratch)</h2>
            <p className="mt-1 text-xs text-dim">
              Cloned voices are synthetic and require explicit consent from the speaker before creation or use.
            </p>
          </div>
          <label className="flex items-center gap-2 text-xs text-dim cursor-pointer">
            <input
              type="checkbox"
              checked={!!(langData?.experimental_enabled ?? ws?.experimental_enabled)}
              disabled={busy === "exp"}
              onChange={(e) => toggleExperimental(e.target.checked)}
            />
            <span>Enable experimental languages</span>
          </label>
        </div>

        <div role="note" className="mt-3 flex items-start gap-2 rounded-xl border border-saffron/30 bg-saffron/10 px-3.5 py-2.5 text-xs text-saffron">
          <ShieldAlert className="mt-0.5 size-4 shrink-0" />
          <span>
            Notice: Synthesized speech produced by IndicVoice is AI-generated synthetic audio and must only be created with the speaker&apos;s recorded consent stored in voice-core.
          </span>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-dim">Model status:</span>
          <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
            langData?.model_status === "ready" ? STATUS_BADGE_CLASS.stable : STATUS_BADGE_CLASS.unavailable
          }`}>
            {langData?.model_status || ws?.model_status || "unavailable"}
          </span>
          {languages.map((lang) => (
            <span
              key={lang.code}
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                STATUS_BADGE_CLASS[lang.status] || STATUS_BADGE_CLASS.unavailable
              }`}
            >
              {lang.name} ({lang.code}): {lang.status}
            </span>
          ))}
        </div>
      </Card>

      <Card>
        <h3 className="text-sm font-semibold">Enroll consented voice</h3>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <label className="block text-xs text-dim">
            Voice name
            <input
              className={field}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Clinic Owner Hindi"
              maxLength={80}
            />
          </label>
          <label className="block text-xs text-dim">
            Consent recording language
            <select
              className={field}
              value={consentLang}
              onChange={(e) => {
                setConsentLang(e.target.value);
                refreshChallenge(e.target.value);
              }}
            >
              {languages.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.name} ({lang.code}) — {lang.status}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="mt-3 rounded-xl border border-line bg-panel-2 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-dim">Read this server-issued phrase &amp; OTP aloud:</span>
            <button
              type="button"
              onClick={() => refreshChallenge(consentLang)}
              className="inline-flex items-center gap-1 text-xs text-aqua hover:underline"
            >
              <RefreshCw className="size-3" /> New OTP phrase
            </button>
          </div>
          <p className="mt-1.5 text-sm font-medium text-white select-all">
            {challenge?.phrase || "Loading consent phrase..."}
          </p>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={recorder.recording ? recorder.stop : recorder.start}
            className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-medium transition ${
              recorder.recording ? "bg-saffron text-ink" : "bg-violet text-white hover:bg-violet-soft"
            }`}
          >
            {recorder.recording ? <Square className="size-4" /> : <Mic className="size-4" />}
            {recorder.recording ? `Stop (${recorder.seconds}s)` : "Record consent phrase"}
          </button>
          <label className="text-xs text-dim">
            Or upload WAV/WebM:
            <input
              type="file"
              accept="audio/*"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
              className="ml-2 text-xs text-white"
            />
          </label>
        </div>
        {recorder.recording && <Waveform bars={24} active className="mt-3 h-8" />}
        {activeClip && <audio controls src={activeClip.url} className="mt-3 h-9 w-full" />}

        <div className="mt-4">
          <button
            type="button"
            disabled={busy === "enroll" || !name.trim() || !recordedAudio || !challenge?.challenge_id}
            onClick={enrollVoice}
            className="rounded-xl bg-violet px-4 py-2 text-sm font-medium text-white hover:bg-violet-soft disabled:opacity-40"
          >
            {busy === "enroll" ? "Verifying & enrolling..." : "Verify consent & enroll voice"}
          </button>
        </div>
      </Card>

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">Consented IndicVoice library &amp; preview</h3>
          {selectedLangObj && (
            <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
              STATUS_BADGE_CLASS[selectedLangObj.status] || STATUS_BADGE_CLASS.unavailable
            }`}>
              Selected language: {selectedLangObj.name} ({selectedLangObj.status})
            </span>
          )}
        </div>

        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <label className="block text-xs text-dim">
            Target language
            <select
              className={field}
              value={previewLang}
              onChange={(e) => {
                const next = e.target.value;
                if (previewText === SAMPLE_SENTENCES[previewLang]) {
                  setPreviewText(SAMPLE_SENTENCES[next] || SAMPLE_SENTENCES.hi);
                }
                setPreviewLang(next);
              }}
            >
              {languages.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.name} ({lang.code}) [{lang.status}]
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs text-dim">
            Sample sentence (max 1000 chars)
            <input
              className={field}
              value={previewText}
              onChange={(e) => setPreviewText(e.target.value)}
              maxLength={1000}
            />
          </label>
        </div>

        {(ws?.voices || []).length === 0 ? (
          <p className="mt-4 text-xs text-dim">No consented IndicVoice clones enrolled yet.</p>
        ) : (
          <div className="mt-4 divide-y divide-line">
            {(ws?.voices || []).map((v) => {
              const isSelected = String(profile?.voiceId || "").endsWith(`:${v.voice_id}`);
              return (
                <div key={v.voice_id} className="flex flex-wrap items-center gap-2 py-3">
                  <div className="mr-auto">
                    <span className="text-sm font-medium text-white">{v.name}</span>
                    {isSelected && (
                      <span className="ml-2 rounded bg-aqua/15 px-2 py-0.5 text-[10px] font-medium text-aqua">
                        Active
                      </span>
                    )}
                    <p className="text-[11px] text-dim font-mono">{v.voice_id}</p>
                  </div>
                  <button
                    type="button"
                    disabled={!!busy || !previewText.trim()}
                    onClick={() => previewVoice(v.voice_id)}
                    className={btn}
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <Volume2 className="size-3.5" />
                      {busy === `preview:${v.voice_id}` ? "Synthesizing..." : "Preview"}
                    </span>
                  </button>
                  <button
                    type="button"
                    disabled={!!busy}
                    onClick={() => selectVoice(v)}
                    className={btn}
                  >
                    Use for calls &amp; WhatsApp
                  </button>
                  <button
                    type="button"
                    disabled={!!busy}
                    onClick={() => revokeVoice(v)}
                    className={btn}
                  >
                    <span className="inline-flex items-center gap-1 text-rose">
                      <Trash2 className="size-3.5" /> Revoke
                    </span>
                  </button>
                </div>
              );
            })}
          </div>
        )}

        {playbackUrl && (
          <audio ref={audioRef} controls autoPlay src={playbackUrl} className="mt-3 w-full" aria-label="IndicVoice preview player" />
        )}
      </Card>

      {message && (
        <p role="status" className="rounded-xl border border-aqua/30 bg-aqua/10 px-4 py-2.5 text-xs text-aqua">
          {message}
        </p>
      )}
      {error && (
        <p role="alert" className="rounded-xl border border-saffron/30 bg-saffron/10 px-4 py-2.5 text-xs text-saffron">
          {error}
        </p>
      )}

      <Card>
        <button
          type="button"
          onClick={() => setShowLicences((s) => !s)}
          className="flex w-full items-center justify-between text-left text-sm font-semibold"
        >
          <span className="inline-flex items-center gap-2">
            <BookOpen className="size-4 text-aqua" /> About &amp; Dataset Licences (IndicVoice Attribution)
          </span>
          <span className="text-xs text-dim">{showLicences ? "Hide" : "Show"}</span>
        </button>
        {showLicences && (
          <pre className="mt-3 whitespace-pre-wrap rounded-xl border border-line bg-panel-2 p-3 text-xs text-dim leading-relaxed">
            {ws?.attribution ||
              "Contains speech representations derived from IndicVoices-R by AI4Bharat (CC BY 4.0), Mozilla Common Voice (CC0 1.0), and Kyutai Mimi (CC BY 4.0)."}
          </pre>
        )}
      </Card>
    </div>
  );
}

