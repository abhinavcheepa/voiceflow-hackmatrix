import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import OmniVoiceClones from "./OmniVoiceClones.jsx";
import IndicVoicePanel from "./IndicVoicePanel.jsx";
import { Mic, Square, Check, Play, Trash2, Loader2, Lock, ChevronDown, Download, Volume2, RefreshCw } from "lucide-react";
import { Card, Waveform } from "../ui.jsx";
import { API, getApiToken, getCsrfToken, useApi, post, put, requestResponse } from "../api.js";

const PROMPTS = [
  "Namaste! VoiceFlow clinic mein aapka swagat hai. Main aapki kaise madad kar sakta hoon?",
  "Aapka appointment kal subah gyarah baje confirm kar diya hai.",
  "Sorry, abhi wo item stock mein nahi hai — main aapko kal update kar dunga.",
];

const LANG_LABEL = { hi: "Hindi", mr: "Marathi", ta: "Tamil", te: "Telugu", en: "English", multi: "Multilingual", engine: "Studio engine" };
const STUDIO_SAMPLES = {
  en: "Hello! How can I help you today?",
  hi: "नमस्ते! मैं आपकी क्या मदद कर सकती हूँ?",
  mr: "नमस्कार! मी तुमची कशी मदत करू शकते?",
  ta: "வணக்கம்! உங்களுக்கு எப்படி உதவலாம்?",
  te: "నమస్కారం! మీకు ఎలా సహాయం చేయగలను?",
};

/** Pick a ready-made voice. This is the default path without cloning setup. */
function VoicePicker({ profile, onPicked }) {
  const { data: voices, error } = useApi("/api/voice/library", [], 0);
  const [lang, setLang] = useState("hi");
  const [busy, setBusy] = useState(null);
  const [chooseError, setChooseError] = useState("");
  const [playing, setPlaying] = useState(null);
  const audio = useRef(null);

  const languages = [...new Set(voices.map((v) => v.language))];
  const selectedLanguage = languages.includes(lang) ? lang : languages[0];
  const shown = voices.filter((v) => v.language === selectedLanguage);

  async function preview(v) {
    setPlaying(v.id);
    try {
      // Audition only — previewing must NOT change which voice the agent uses.
      // Listening to six voices should not leave you on the last one you played.
      const token = getApiToken();
      const csrf = getCsrfToken();
      const language = ["multi", "engine"].includes(v.language) ? "en" : v.language;
      const sample = profile?.provider === "voicestudio" ? (STUDIO_SAMPLES[language] || STUDIO_SAMPLES.en) : PROMPTS[0];
      const r = await fetch(`${API}/api/voice/preview`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        body: JSON.stringify({ text: sample, voice_id: v.id, language }),
      });
      if (!r.ok) throw new Error((await r.json()).detail);
      audio.current?.pause();
      audio.current = new Audio(URL.createObjectURL(await r.blob()));
      audio.current.play();
    } catch (e) {
      setChooseError(e.message);
    } finally {
      setPlaying(null);
    }
  }

  async function choose(v) {
    setBusy(v.id);
    setChooseError("");
    try {
      await post("/api/voice/select", { voice_id: v.id, name: v.name });
      await onPicked();
    } catch (e) {
      setChooseError(e.message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card>
      <h2 className="text-[15px] font-semibold">Choose a voice</h2>
      <p className="mt-1 text-xs text-dim">
        This is the voice every call and WhatsApp voice note will use.
      </p>

      {(error || chooseError) && <p role="alert" className="mt-4 text-xs text-saffron">{error || chooseError}</p>}

      <div className="mt-4 flex flex-wrap gap-2">
        {languages.map((l) => (
          <button
            key={l}
            onClick={() => setLang(l)}
            className={`rounded-full px-3.5 py-1.5 text-xs transition ${
              selectedLanguage === l
                ? "bg-violet text-white"
                : "border border-line bg-panel-2 text-dim hover:text-white"
            }`}
          >
            {LANG_LABEL[l] ?? l}
          </button>
        ))}
      </div>

      <div className="mt-4 max-h-80 space-y-2 overflow-y-auto pr-1">
        {shown.map((v) => {
          const active = profile?.voiceId === v.id;
          return (
            <div
              key={v.id}
              className={`flex items-center gap-3 rounded-xl border p-3 transition ${
                active ? "border-violet/40 bg-violet/10" : "border-line bg-panel-2"
              }`}
            >
              <button
                onClick={() => preview(v)}
                disabled={playing === v.id}
                title="Hear this voice"
                className="grid size-9 shrink-0 place-items-center rounded-full bg-violet/15 text-violet-soft ring-1 ring-violet/30 transition hover:bg-violet/25 disabled:opacity-50"
              >
                {playing === v.id ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <Play className="size-4" />
                )}
              </button>
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm">{v.name}</p>
                {v.description && (
                  <p className="truncate text-xs text-dim">{v.description}</p>
                )}
              </div>
              {active ? (
                <span className="flex shrink-0 items-center gap-1 rounded-full bg-aqua/10 px-2.5 py-1 text-xs text-aqua ring-1 ring-aqua/25">
                  <Check className="size-3" /> in use
                </span>
              ) : (
                <button
                  onClick={() => choose(v)}
                  disabled={busy === v.id}
                  className="shrink-0 rounded-lg border border-line px-3 py-1.5 text-xs text-dim transition hover:text-white"
                >
                  {busy === v.id ? "…" : "Use"}
                </button>
              )}
            </div>
          );
        })}
        {shown.length === 0 && !error && (
          <p className="py-8 text-center text-xs text-dim">Loading voices…</p>
        )}
      </div>
    </Card>
  );
}

function useRecorder() {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [clips, setClips] = useState([]);
  const recorder = useRef(null);
  const chunks = useRef([]);
  const startedAt = useRef(0);
  const mounted = useRef(false);
  const urls = useRef(new Set());

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      const active = recorder.current;
      if (active?.state === "recording") active.stop();
      active?.stream.getTracks().forEach((track) => track.stop());
      for (const url of urls.current) URL.revokeObjectURL(url);
      urls.current.clear();
    };
  }, []);

  useEffect(() => {
    if (!recording) return;
    const t = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [recording]);

  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (!mounted.current) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    chunks.current = [];
    const mr = new MediaRecorder(stream);
    mr.ondataavailable = (e) => e.data.size && chunks.current.push(e.data);
    mr.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      if (!mounted.current) return;
      const blob = new Blob(chunks.current, { type: mr.mimeType });
      const elapsed = Math.round((Date.now() - startedAt.current) / 1000);
      const url = URL.createObjectURL(blob);
      urls.current.add(url);
      setClips((c) => [...c, { blob, url, seconds: elapsed }]);
    };
    mr.start();
    recorder.current = mr;
    startedAt.current = Date.now();
    setSeconds(0);
    setRecording(true);
  }

  function stop() {
    recorder.current?.stop();
    setRecording(false);
  }

  return {
    recording,
    seconds,
    clips,
    start,
    stop,
    remove: (i) => {
      if (clips[i]) {
        URL.revokeObjectURL(clips[i].url);
        urls.current.delete(clips[i].url);
      }
      setClips((c) => c.filter((_, j) => j !== i));
    },
    total: clips.reduce((a, c) => a + c.seconds, 0),
  };
}

/** Cloning runs locally (OpenVoice v2) on top of Edge base voices — optional install. */
function CloneYourVoice({ profile, onCloned }) {
  const [open, setOpen] = useState(false);
  const { recording, seconds, clips, start, stop, remove, total } = useRecorder();
  const [name, setName] = useState("My voice");
  // Hindi verbs follow the speaker's gender ("sakti/sakta hoon"), so replies
  // must know who the cloned voice belongs to.
  const [consentPhrase, setConsentPhrase] = useState(
    "Main VoiceFlow AI ko meri aawaaz clone karne aur automated WhatsApp replies va customer calls par bolne ki anumati deta hoon."
  );
  const [consentRecorded, setConsentRecorded] = useState(false);
  const [consentBlob, setConsentBlob] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(false);

  async function upload() {
    setBusy(true);
    setError(null);
    setSuccess(false);
    const form = new FormData();
    form.append("name", name);
    form.append("gender", gender);
    clips.forEach((c, i) => form.append("samples", c.blob, `sample-${i}.webm`));
    try {
      const token = getApiToken();
      const csrf = getCsrfToken();
      const r = await fetch(`${API}/api/voice/clone`, {
        method: "POST",
        credentials: "include",
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        body: form,
      });
      const body = await r.json();
      if (!r.ok) throw new Error(body.detail ?? r.statusText);
      setSuccess(true);
      onCloned();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="mt-4">
      <button
        onClick={() => setOpen(!open)}
        className="flex w-full items-center justify-between text-left"
      >
        <div>
          <h2 className="flex items-center gap-2 text-[15px] font-semibold">
            <Lock className="size-3.5 text-dim" /> Clone your own voice
          </h2>
          <p className="mt-1 text-xs text-dim">
            Record yourself and tone-convert locally on this machine using OpenVoice v2 (on top of Edge base TTS).
          </p>
          {profile?.cloned ? (
            <p className="mt-1 text-xs text-aqua font-medium">
              Active: {profile.name}
              {profile.cloneLastError ? ` (last conversion fell back: ${profile.cloneLastError})` : ""}
            </p>
          ) : profile?.cloneMissing ? (
            <p className="mt-1 text-xs text-saffron font-medium">
              Clone not active: {profile.cloneMissing}, using default voice
            </p>
          ) : null}
        </div>
        <ChevronDown className={`size-4 shrink-0 text-dim transition ${open ? "rotate-180" : ""}`} />
      </button>

      {open && (
        <>
          {profile?.cloneMissing && (
            <p className="mt-4 rounded-xl border border-saffron/30 bg-saffron/5 px-4 py-3 text-xs text-saffron font-medium">
              Clone not active: {profile.cloneMissing}, using default voice
            </p>
          )}
          <div className="mt-6 flex flex-col items-center">
            <button
              onClick={recording ? stop : start}
              className={`grid size-16 place-items-center rounded-full transition ${
                recording ? "bg-saffron text-ink" : "bg-violet text-white hover:bg-violet-soft"
              }`}
            >
              {recording ? <Square className="size-6" /> : <Mic className="size-6" />}
            </button>
            <p className="mt-3 text-xs text-dim">
              {recording ? `Recording… ${seconds}s` : "Tap and read the lines below"}
            </p>
            <Waveform bars={30} active={recording} className="mt-4 h-10" />
          </div>

          <div className="mt-5 space-y-2">
            {PROMPTS.map((p, i) => (
              <p
                key={i}
                className="rounded-xl border border-line bg-panel-2 px-3.5 py-2.5 text-sm text-dim"
              >
                {p}
              </p>
            ))}
          </div>

          {clips.length > 0 && (
            <div className="mt-5 space-y-2">
              {clips.map((c, i) => (
                <div
                  key={i}
                  className="flex items-center gap-3 rounded-xl border border-line bg-panel-2 p-3"
                >
                  <audio controls src={c.url} className="h-8 flex-1" />
                  <button onClick={() => remove(i)} className="text-dim transition hover:text-rose">
                    <Trash2 className="size-4" />
                  </button>
                </div>
              ))}
              <div className="mt-4 rounded-xl border border-violet/30 bg-violet/5 p-3.5">
                <p className="text-xs font-semibold text-violet-soft flex items-center gap-1.5">
                  <Lock className="size-3" /> Mandatory Recorded Consent Declaration (DPDP Act Compliance)
                </p>
                <p className="mt-1 text-xs text-dim italic">"{consentPhrase}"</p>
                <div className="mt-2.5 flex items-center gap-2">
                  <input
                    type="checkbox"
                    id="consent_check"
                    checked={consentRecorded}
                    onChange={(e) => setConsentRecorded(e.target.checked)}
                    className="rounded border-line"
                  />
                  <label htmlFor="consent_check" className="text-xs text-dim">
                    I confirm I have read and spoken this statutory declaration into the microphone.
                  </label>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 pt-2">
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Voice Name"
                  className="flex-1 rounded-xl border border-line bg-panel-2 px-3.5 py-2.5 text-sm outline-none focus:border-violet/50"
                />
                <button
                  onClick={upload}
                  disabled={busy || total < 10 || !consentRecorded}
                  className="flex items-center gap-2 rounded-xl bg-violet px-4 py-2.5 text-sm font-medium text-white transition hover:bg-violet-soft disabled:opacity-40"
                >
                  {busy && <Loader2 className="size-4 animate-spin" />}
                  {busy ? "Cloning…" : `Clone & Verify Consent (${total}s)`}
                </button>
              </div>
              {total < 25 && <p className="text-xs text-dim">Record at least 25 seconds.</p>}
            </div>
          )}

          {success && (
            <p className="mt-4 rounded-xl border border-aqua/30 bg-aqua/10 px-4 py-3 text-xs text-aqua font-medium">
              ✓ Voice cloned and activated successfully! You can test it in “Try it” below.
            </p>
          )}

          {error && (
            <p className="mt-4 rounded-xl border border-saffron/30 bg-saffron/5 px-4 py-3 text-xs text-saffron">
              {error}
            </p>
          )}
        </>
      )}
    </Card>
  );
}

function Preview({ studio }) {
  const [language, setLanguage] = useState("en");
  const [text, setText] = useState(studio ? STUDIO_SAMPLES.en : PROMPTS[1]);
  const [url, setUrl] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function speak() {
    setBusy(true);
    setError(null);
    try {
      const token = getApiToken();
      const csrf = getCsrfToken();
      const r = await fetch(`${API}/api/voice/preview`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        body: JSON.stringify(studio ? { text, language } : { text }),
      });
      if (!r.ok) throw new Error((await r.json()).detail ?? r.statusText);
      setUrl(URL.createObjectURL(await r.blob()));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="mt-4">
      <h2 className="text-[15px] font-semibold">Try it</h2>
      <p className="mt-1 text-xs text-dim">Type anything and hear it in the selected voice</p>
      {studio && (
        <label className="mt-3 flex items-center gap-2 text-xs text-dim">Preview language
          <select className="rounded border border-line bg-panel-2 px-2 py-1 text-white" value={language}
            onChange={(e) => {
              if (text === STUDIO_SAMPLES[language]) setText(STUDIO_SAMPLES[e.target.value]);
              setLanguage(e.target.value);
            }}>
            {Object.keys(STUDIO_SAMPLES).map((code) => <option key={code} value={code}>{LANG_LABEL[code]}</option>)}
          </select>
        </label>
      )}
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={3}
        className="mt-4 w-full resize-none rounded-xl border border-line bg-panel-2 p-3.5 text-sm outline-none focus:border-violet/50"
      />
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button
          onClick={speak}
          disabled={busy}
          className="flex items-center gap-2 rounded-xl bg-violet px-4 py-2.5 text-sm font-medium text-white transition hover:bg-violet-soft disabled:opacity-40"
        >
          {busy ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
          {busy ? "Generating…" : "Speak it"}
        </button>
        {url && <audio controls autoPlay src={url} className="h-9 flex-1" />}
      </div>
      {error && <p className="mt-3 text-xs text-saffron">{error}</p>}
    </Card>
  );
}

/** Speaking speed and pitch. Applies to calls and WhatsApp voice notes alike. */
function SpeakingVoice({ profile, onSaved }) {
  const [rate, setRate] = useState(15);
  const [pitch, setPitch] = useState(0);

  useEffect(() => {
    if (!profile) return;
    setRate(parseInt(profile.rate ?? "+15%", 10) || 0);
    setPitch(parseInt(profile.pitch ?? "+0Hz", 10) || 0);
  }, [profile?.rate, profile?.pitch]);

  // Save when the slider is released, not on every pixel of the drag — a PUT
  // per frame would hammer the backend for no benefit.
  async function save() {
    await put("/api/voice/tuning", {
      rate: `${rate >= 0 ? "+" : ""}${rate}%`,
      pitch: `${pitch >= 0 ? "+" : ""}${pitch}Hz`,
    });
    onSaved?.();
  }

  return (
    <Card>
      <h2 className="text-[15px] font-semibold">Speaking voice</h2>
      <p className="mt-1 text-xs text-dim">
        Edge ships one female and one male voice per Indian language, so pitch is what
        makes two agents sound like different people.
      </p>

      <label className="mt-4 block text-xs text-dim">
        <span className="flex justify-between">
          Speed <span className="font-mono text-white">{rate > 0 ? "+" : ""}{rate}%</span>
        </span>
        <input
          type="range" min={-30} max={50} step={5} value={rate}
          onChange={(e) => setRate(Number(e.target.value))}
          onPointerUp={save}
          onKeyUp={save}
          className="mt-2 w-full accent-violet"
        />
      </label>

      <label className="mt-4 block text-xs text-dim">
        <span className="flex justify-between">
          Pitch <span className="font-mono text-white">{pitch > 0 ? "+" : ""}{pitch}Hz</span>
        </span>
        <input
          type="range" min={-40} max={40} step={5} value={pitch}
          onChange={(e) => setPitch(Number(e.target.value))}
          onPointerUp={save}
          onKeyUp={save}
          className="mt-2 w-full accent-violet"
        />
      </label>

      <p className="mt-3 text-[11px] text-dim">
        Use “Hear it” below to check a change before a real call.
      </p>
    </Card>
  );
}


function SavedClonedAudios() {
  const { data: audios, reload, loading } = useApi("/api/voice/cloned-audios", [], 0);
  const [playingId, setPlayingId] = useState(null);
  const audioRef = useRef(null);

  function play(item) {
    if (playingId === item.id) {
      audioRef.current?.pause();
      setPlayingId(null);
      return;
    }
    audioRef.current?.pause();
    const url = `${API}${item.playUrl || `/api/voice/cloned-audios/play/${encodeURIComponent(item.filename)}`}`;
    audioRef.current = new Audio(url);
    audioRef.current.onended = () => setPlayingId(null);
    audioRef.current.play();
    setPlayingId(item.id);
  }

  async function remove(id) {
    if (!confirm("Are you sure you want to delete this cloned audio?")) return;
    try {
      const token = getApiToken();
      const csrf = getCsrfToken();
      await fetch(`${API}/api/voice/cloned-audios/${id}`, {
        method: "DELETE",
        credentials: "include",
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
      });
      reload();
    } catch (e) {
      alert("Failed to delete audio");
    }
  }

  return (
    <Card className="mt-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-[15px] font-semibold flex items-center gap-2">
            <Volume2 className="size-4 text-violet" /> Saved Cloned Audio Recordings
          </h2>
          <p className="mt-1 text-xs text-dim">
            All audio generated by the cloned voice pipeline (previews, calls, voice notes) are saved persistently.
          </p>
        </div>
        <button
          onClick={reload}
          className="flex items-center gap-1.5 rounded-lg border border-line bg-panel-2 px-3 py-1.5 text-xs text-dim transition hover:text-white"
        >
          <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} /> Refresh
        </button>
      </div>

      {(!audios || audios.length === 0) ? (
        <div className="mt-4 rounded-xl border border-line/60 bg-panel-2/40 p-6 text-center text-xs text-dim">
          No cloned audios generated yet. Test a clone in the Preview or Voice Note to see saved recordings here.
        </div>
      ) : (
        <div className="mt-4 divide-y divide-line/60 overflow-hidden rounded-xl border border-line bg-panel-2">
          {audios.map((item) => (
            <div key={item.id} className="flex flex-col sm:flex-row sm:items-center justify-between p-3 gap-2 hover:bg-panel-1/30 transition">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-medium text-white">Clone: {item.clone_id}</span>
                  <span className="text-[11px] text-dim">· {new Date(item.created_at).toLocaleString()}</span>
                  {item.duration_sec ? (
                    <span className="rounded bg-violet/20 px-1.5 py-0.5 text-[10px] text-violet font-mono">{item.duration_sec}s</span>
                  ) : null}
                </div>
                {item.text && (
                  <p className="mt-1 truncate text-xs text-dim italic">"{item.text}"</p>
                )}
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={() => play(item)}
                  className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    playingId === item.id
                      ? "bg-violet text-white"
                      : "border border-line bg-panel-1 text-dim hover:text-white"
                  }`}
                >
                  {playingId === item.id ? <Square className="size-3.5 fill-current" /> : <Play className="size-3.5 fill-current" />}
                  {playingId === item.id ? "Pause" : "Play"}
                </button>
                <a
                  href={`${API}${item.playUrl || `/api/voice/cloned-audios/play/${encodeURIComponent(item.filename)}`}`}
                  download={item.filename}
                  className="flex items-center gap-1.5 rounded-lg border border-line bg-panel-1 px-3 py-1.5 text-xs text-dim hover:text-white transition"
                  title="Download MP3"
                >
                  <Download className="size-3.5" />
                </a>
                <button
                  onClick={() => remove(item.id)}
                  className="rounded-lg border border-line bg-panel-1 p-1.5 text-dim hover:text-saffron transition"
                  title="Delete"
                >
                  <Trash2 className="size-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

export default function VoiceStudio() {
  const [params, setParams] = useSearchParams();
  const rawTab = params.get("tab");
  const tab = rawTab === "omnivoice" ? "omnivoice" : rawTab === "indicvoice" ? "indicvoice" : "agent";
  return (
    <div className="mx-auto max-w-5xl p-6 lg:p-8">
      <h1 className="text-2xl font-semibold tracking-tight">Voice Studio</h1>
      <nav aria-label="Voice Studio views" className="mt-4 inline-flex flex-wrap gap-1 rounded-xl border border-line bg-panel p-1">
        {[
          ["Agent voice", "agent"],
          ["IndicVoice cloning", "indicvoice"],
          ["OmniVoice cloning", "omnivoice"],
        ].map(([label, value]) => (
          <button key={label} aria-pressed={tab === value}
            onClick={() => setParams(value === "agent" ? {} : { tab: value })}
            className={`rounded-lg px-3.5 py-2 text-sm ${tab === value ? "bg-violet text-white" : "text-dim hover:text-white"}`}>
            {label}
          </button>
        ))}
      </nav>
      {tab === "omnivoice" ? <OmniVoiceRecorder /> : tab === "indicvoice" ? <IndicVoiceTab /> : <AgentVoice />}
    </div>
  );
}

function IndicVoiceTab() {
  const recorder = useRecorder();
  return <IndicVoicePanel recorder={recorder} />;
}

function OmniVoiceRecorder() {
  const recorder = useRecorder();
  return <OmniVoiceClones recorder={recorder} />;
}

function AgentVoice() {
  const { data: profile, reload } = useApi("/api/voice/profile", null, 0);
  const [style, setStyle] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (profile?.style) setStyle(profile.style);
  }, [profile?.style]);

  async function saveStyle() {
    await put("/api/voice/style", { style });
    setSaved(true);
    setTimeout(() => setSaved(false), 1800);
  }

  return (
    <div>

      {profile && !profile.configured && (
        <p className="mt-5 rounded-xl border border-saffron/30 bg-saffron/5 px-4 py-3 text-xs text-saffron">
          Add <code className="font-mono">CARTESIA_API_KEY</code> to{" "}
          <code className="font-mono">backend/.env</code> to enable voices.
        </p>
      )}

      {profile?.ready && (
        <p className="mt-5 flex items-center gap-2 rounded-xl border border-aqua/25 bg-aqua/5 px-4 py-3 text-xs text-aqua">
          <Check className="size-3.5 shrink-0" />
          Using <span className="font-medium">{profile.name}</span>
          {profile.source === "library" && " · ready-made voice"}
        </p>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <VoicePicker profile={profile} onPicked={reload} />
        </div>

        <div className="space-y-4">
          {profile?.provider !== "voicestudio" && <SpeakingVoice profile={profile} onSaved={reload} />}

          <Card>
          <h2 className="text-[15px] font-semibold">Writing style</h2>
          <p className="mt-1 text-xs text-dim">
            How WhatsApp text replies should sound. Describe it the way you'd brief a new
            employee.
          </p>
          <textarea
            value={style}
            onChange={(e) => setStyle(e.target.value)}
            rows={9}
            className="mt-4 w-full resize-none rounded-xl border border-line bg-panel-2 p-3.5 text-sm outline-none focus:border-violet/50"
          />
          <button
            onClick={saveStyle}
            className="mt-4 w-full rounded-xl bg-violet py-2.5 text-sm font-medium text-white transition hover:bg-violet-soft"
          >
            {saved ? "Saved ✓" : "Save style"}
          </button>
          </Card>
        </div>
      </div>

      <Preview key={profile?.provider} studio={profile?.provider === "voicestudio"} />
      {profile?.provider !== "voicestudio" && <CloneYourVoice profile={profile} onCloned={reload} />}
      <SavedClonedAudios />
    </div>
  );
}
