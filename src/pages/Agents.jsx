import { useState } from "react";
import { Bot, FileText, Plus, Star, Trash2, Upload, X } from "lucide-react";
import { Card, EmptyState, ErrorNote } from "../ui.jsx";
import { del, request, useApi, post, put } from "../api.js";

const BLANK = {
  name: "",
  prompt: "",
  facts: "",
  greeting: "Namaste! Main aapki kya madad kar sakti hoon?",
  language: "Hindi",
  is_default: false,
};

const LANGUAGES = ["Hindi", "Hinglish", "English", "Marathi", "Tamil"];
const DOCUMENT_TYPES = ".pdf,.txt,.md,.csv,.tsv,.json,.yaml,.yml";
const fileKey = (file) => [file.name, file.size, file.lastModified].join("/");

function DocumentRow({ name, status, onRemove, marked = false }) {
  return (
    <li className="flex items-center gap-2 rounded-lg bg-panel px-3 py-2">
      <FileText aria-hidden="true" className="size-4 shrink-0 text-violet-soft" />
      <span className={`min-w-0 flex-1 truncate text-sm ${marked ? "text-dim line-through" : "text-white"}`} title={name}>
        {name}
      </span>
      <span className="text-xs text-dim">{status}</span>
      <button type="button" onClick={onRemove} aria-label={marked ? `Undo removal of ${name}` : `Remove ${name}`}
        className="shrink-0 rounded p-1 text-xs text-dim hover:text-white focus-visible:ring-2 focus-visible:ring-violet">
        {marked ? "Undo" : <X className="size-4" />}
      </button>
    </li>
  );
}

function SavedDocuments({ agentId, removed, onToggle }) {
  const { data, loading, error, reload } = useApi(`/api/kb?agent_id=${agentId}`, [], 0);
  if (loading) return <p className="mt-2 text-xs text-dim">Loading attachments…</p>;
  if (error) return (
    <p role="alert" className="mt-2 text-xs text-saffron">
      Couldn’t load attachments. <button type="button" onClick={reload} className="underline">Retry</button>
    </p>
  );
  const documents = data.filter((doc) => doc.agentId === agentId);
  if (!documents.length) return null;
  return (
    <ul className="mt-3 space-y-1.5" aria-label="Saved documents">
      {documents.map((doc) => (
        <DocumentRow key={doc.id} name={doc.filename} marked={removed.includes(doc.id)}
          status={removed.includes(doc.id) ? "Removing on save" : "Attached"} onRemove={() => onToggle(doc.id)} />
      ))}
    </ul>
  );
}

function AgentForm({ agent, busy, setBusy, onSaved, onCancel }) {
  const [form, setForm] = useState(agent ? { ...agent, is_default: agent.isDefault } : BLANK);
  const [files, setFiles] = useState([]);
  const [removeIds, setRemoveIds] = useState([]);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  function chooseFiles(e) {
    const selection = Array.from(e.target.files);
    e.target.value = "";
    setFiles((previous) => {
      const unique = new Map(previous.map((file) => [fileKey(file), file]));
      for (const file of selection) unique.set(fileKey(file), file);
      return [...unique.values()];
    });
    setError(null);
  }

  function toggleRemoval(id) {
    setRemoveIds((ids) => ids.includes(id) ? ids.filter((docId) => docId !== id) : [...ids, id]);
  }

  async function save() {
    const oversized = files.find((file) => file.size > 2_000_000);
    if (oversized) {
      setError(`${oversized.name} exceeds the 2 MB limit. Remove it or choose a smaller file.`);
      return;
    }
    setBusy(true);
    setError(null);
    const body = {
      name: form.name,
      prompt: form.prompt,
      facts: form.facts,
      greeting: form.greeting,
      language: form.language,
      is_default: form.is_default,
    };
    try {
      if (files.length || removeIds.length) {
        const upload = new FormData();
        upload.append("profile", JSON.stringify(body));
        if (agent) upload.append("agent_id", agent.id);
        files.forEach((file) => upload.append("files", file));
        removeIds.forEach((id) => upload.append("remove_ids", id));
        await request("/api/agents/with-documents", { method: "POST", body: upload });
      } else {
        await (agent ? put(`/api/agents/${agent.id}`, body) : post("/api/agents", body));
      }
      const attached = files.length === 1 ? "1 new document" : `${files.length} new documents`;
      onSaved(files.length ? `${form.name} saved with ${attached}.` : `${form.name} saved.`);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <fieldset disabled={busy} aria-busy={busy} aria-label={agent ? "Edit agent" : "New agent"}
      className="mt-4 min-w-0 rounded-2xl border border-line bg-panel p-5">
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium">{agent ? `Edit ${agent.name}` : "New agent"}</p>
        <button type="button" aria-label="Close agent form" onClick={onCancel} className="text-dim transition hover:text-white">
          <X className="size-4" />
        </button>
      </div>

      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <label className="text-xs text-dim">
          Name
          <input
            value={form.name}
            onChange={set("name")}
            placeholder="Clinic reception"
            className="mt-1.5 w-full rounded-xl border border-line bg-panel-2 px-3.5 py-2.5 text-sm text-white outline-none focus:border-violet/50"
          />
        </label>
        <label className="text-xs text-dim">
          Primary language
          <select
            value={form.language}
            onChange={set("language")}
            className="mt-1.5 w-full rounded-xl border border-line bg-panel-2 px-3.5 py-2.5 text-sm text-white outline-none focus:border-violet/50"
          >
            {LANGUAGES.map((l) => (
              <option key={l}>{l}</option>
            ))}
          </select>
        </label>
      </div>

      <label className="mt-3 block text-xs text-dim">
        Greeting — the first thing a caller hears
        <input
          value={form.greeting}
          onChange={set("greeting")}
          className="mt-1.5 w-full rounded-xl border border-line bg-panel-2 px-3.5 py-2.5 text-sm text-white outline-none focus:border-violet/50"
        />
      </label>

      <label className="mt-3 block text-xs text-dim">
        Instructions — how this agent behaves
        <textarea
          value={form.prompt}
          onChange={set("prompt")}
          rows={5}
          placeholder="You book dental appointments. Be warm and brief. Confirm the patient's name and preferred time."
          className="mt-1.5 w-full resize-none rounded-xl border border-line bg-panel-2 p-3.5 text-sm text-white outline-none focus:border-violet/50"
        />
      </label>

      <section aria-label="Reference documents" className="mt-4 rounded-xl border border-line bg-panel-2 p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-medium text-white">Reference documents</h3>
            <p className="mt-1 text-xs text-dim">Only this agent uses these files to answer questions.</p>
          </div>
          <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-violet/50 px-3 py-2 text-xs font-medium text-white hover:bg-violet/10 focus-within:ring-2 focus-within:ring-violet">
            <Upload aria-hidden="true" className="size-4" />
            Attach documents
            <input type="file" multiple accept={DOCUMENT_TYPES} onChange={chooseFiles}
              className="sr-only" aria-describedby="agent-document-formats" />
          </label>
        </div>
        <p id="agent-document-formats" className="mt-2 text-xs text-dim">PDF with selectable text, TXT, MD, CSV, TSV, JSON or YAML. Up to 2 MB per file.</p>
        {agent && <SavedDocuments agentId={agent.id} removed={removeIds} onToggle={toggleRemoval} />}
        {files.length > 0 && (
          <ul className="mt-3 space-y-1.5" aria-label="Selected documents">
            {files.map((file) => (
              <DocumentRow key={fileKey(file)} name={file.name} status="Selected" onRemove={() => {
                setFiles((previous) => previous.filter((f) => f !== file));
                setError(null);
              }} />
            ))}
          </ul>
        )}
      </section>

      <label className="mt-3 block text-xs text-dim">
        Business facts
        <textarea
          value={form.facts}
          onChange={set("facts")}
          rows={5}
          placeholder={"Study table: ₹4,800\nOffice chair: ₹1,200\nOpen: Mon-Sat, 10am-7pm\nAddress: MG Road, Indore\nDelivery: free within city, 3-4 days"}
          className="mt-1.5 w-full resize-none rounded-xl border border-line bg-panel-2 p-3.5 text-sm text-white outline-none focus:border-violet/50"
        />
        <span className="mt-1 block text-[11px] text-dim/70">
          Add prices, opening hours or other details the agent can quote alongside its documents.
        </span>
      </label>

      <label className="mt-3 flex items-center gap-2 text-xs text-dim">
        <input
          type="checkbox"
          checked={form.is_default}
          onChange={(e) => setForm({ ...form, is_default: e.target.checked })}
          className="size-4 accent-violet"
        />
        Use this agent by default for new calls
      </label>

      {error && <p role="alert" className="mt-3 text-xs text-saffron">{error}</p>}

      <button
        onClick={save}
        disabled={busy || !form.name.trim() || !form.prompt.trim()}
        className="mt-4 rounded-xl bg-violet px-4 py-2.5 text-sm font-medium text-white transition hover:bg-violet-soft disabled:opacity-40"
      >
        {busy && files.length ? "Saving agent and indexing documents…" : busy ? "Saving…" : "Save agent"}
      </button>
    </fieldset>
  );
}

function KnowledgeBase() {
  const { data: docs, reload } = useApi("/api/kb", [], 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function upload(file) {
    if (!file) return;
    setBusy(true);
    setError(null);
    const body = new FormData();
    body.append("file", file);
    try {
      await request("/api/kb", { method: "POST", body });
      reload();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(id) {
    await del(`/api/kb/${id}`);
    reload();
  }

  return (
    <Card className="mt-6">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold">Shared knowledge base</h2>
          <p className="mt-1 text-xs text-dim">
            Upload a price list, catalogue or FAQ. Every agent answers customer
            questions from these files — and quotes their figures instead of
            guessing.
          </p>
        </div>
        <label className="flex shrink-0 cursor-pointer items-center gap-2 rounded-xl bg-violet px-4 py-2.5 text-sm font-medium text-white transition hover:bg-violet-soft">
          <Upload className="size-4" />
          {busy ? "Uploading…" : "Upload file"}
          <input
            type="file"
            className="hidden"
            accept={DOCUMENT_TYPES}
            disabled={busy}
            onChange={(e) => {
              upload(e.target.files[0]);
              e.target.value = "";
            }}
          />
        </label>
      </div>

      {error && (
        <p className="mt-3 rounded-xl border border-rose/30 bg-rose/5 px-4 py-3 text-xs text-rose">
          {error}
        </p>
      )}

      <div className="mt-4 space-y-2">
        {docs.length === 0 && (
          <p className="text-xs text-dim/70">
            No documents yet. PDF, TXT, MD, CSV, JSON or YAML — up to 2 MB.
          </p>
        )}
        {docs.map((d) => (
          <div
            key={d.id}
            className="flex items-center justify-between gap-3 rounded-xl border border-line bg-panel-2 px-3.5 py-2.5"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <FileText className="size-4 shrink-0 text-violet-soft" />
              <span className="truncate text-sm">{d.filename}</span>
              <span className="shrink-0 rounded-full bg-panel px-2 py-0.5 text-[10px] text-dim ring-1 ring-line">
                {d.chunks} chunk{d.chunks === 1 ? "" : "s"}
              </span>
            </div>
            <button
              onClick={() => remove(d.id)}
              className="shrink-0 rounded-lg border border-line px-2 py-1.5 text-dim transition hover:text-rose"
              aria-label={`Delete ${d.filename}`}
            >
              <Trash2 className="size-3.5" />
            </button>
          </div>
        ))}
      </div>
    </Card>
  );
}

export default function Agents() {
  const { data: agents, error, reload } = useApi("/api/agents", [], 0);
  const [editing, setEditing] = useState(null); // null | "new" | agent
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");

  function edit(agent) {
    setNotice("");
    setEditing(agent);
  }

  async function remove(agent) {
    if (!confirm(`Delete "${agent.name}"?`)) return;
    try {
      await del(`/api/agents/${agent.id}`);
      if (editing?.id === agent.id) setEditing(null);
      setNotice("");
      reload();
    } catch (e) {
      alert(e.message);
    }
  }

  return (
    <div className="mx-auto max-w-4xl p-6 lg:p-8">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Agents</h1>
          <p className="mt-1 text-sm text-dim">
            Different personas for different jobs — bookings, sales, support.
          </p>
        </div>
        <button
          disabled={saving}
          onClick={() => edit("new")}
          className="flex items-center gap-2 rounded-xl bg-violet px-4 py-2.5 text-sm font-medium text-white transition hover:bg-violet-soft"
        >
          <Plus className="size-4" /> New agent
        </button>
      </header>

      {error && (
        <div className="mt-5">
          <ErrorNote error={error} />
        </div>
      )}

      {notice && <p role="status" className="mt-4 text-sm text-aqua">{notice}</p>}
      {editing && (
        <AgentForm
          key={editing === "new" ? "new" : editing.id}
          agent={editing === "new" ? null : editing}
          busy={saving}
          setBusy={setSaving}
          onCancel={() => setEditing(null)}
          onSaved={(message) => {
            setNotice(message);
            setEditing(null);
            reload();
          }}
        />
      )}

      <div className="mt-4 space-y-3">
        {agents.length === 0 && !error && (
          <Card>
            <EmptyState icon={Bot} title="No agents yet" sub="Create one to answer calls." />
          </Card>
        )}
        {agents.map((a) => (
          <Card key={a.id}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <p className="text-sm font-medium">{a.name}</p>
                  {a.isDefault && (
                    <span className="flex items-center gap-1 rounded-full bg-aqua/10 px-2 py-0.5 text-[10px] text-aqua ring-1 ring-aqua/25">
                      <Star className="size-2.5" /> default
                    </span>
                  )}
                  <span className="rounded-full bg-panel-2 px-2 py-0.5 text-[10px] text-dim ring-1 ring-line">
                    {a.language}
                  </span>
                </div>
                <p className="mt-2 text-xs text-dim">“{a.greeting}”</p>
                <p className="mt-2 line-clamp-2 text-xs text-dim/70">{a.prompt}</p>
              </div>
              <div className="flex shrink-0 gap-2">
                <button
                  disabled={saving}
                  onClick={() => edit(a)}
                  className="rounded-lg border border-line px-3 py-1.5 text-xs text-dim transition hover:text-white"
                >
                  Edit
                </button>
                <button
                  disabled={saving}
                  onClick={() => remove(a)}
                  className="rounded-lg border border-line px-2 py-1.5 text-dim transition hover:text-rose"
                >
                  <Trash2 className="size-3.5" />
                </button>
              </div>
            </div>
          </Card>
        ))}
      </div>

      <KnowledgeBase />
    </div>
  );
}
