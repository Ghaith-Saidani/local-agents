import { useCallback, useEffect, useState } from "react";
import { api, KINDS, type Kind, type Memory } from "../api";
import Icon from "../components/Icon";

const KIND_HELP: Record<Kind, string> = {
  profile: "Facts about you",
  episode: "Things done or decided",
  lesson: "Rules learned from your corrections",
  skill: "Saved procedures (phase 6)",
};

export default function MemoryPage() {
  const [kind, setKind] = useState<Kind | undefined>();
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Memory[]>([]);
  const [draft, setDraft] = useState({ kind: "profile" as Kind, content: "", pinned: false });
  const [msg, setMsg] = useState("");

  const load = useCallback(async () => {
    setItems(await api.memories(kind, query.trim() || undefined));
  }, [kind, query]);

  useEffect(() => {
    const t = setTimeout(() => load().catch((e) => setMsg(String(e))), 250);
    return () => clearTimeout(t);
  }, [load]);

  const add = async () => {
    try {
      await api.addMemory(draft);
      setDraft({ ...draft, content: "" });
      setMsg("Saved.");
      load();
    } catch (e) {
      setMsg(String(e).replace("Error: ", ""));
    }
  };

  return (
    <div className="page">
      <h2>Memory</h2>
      <p className="muted">
        Everything Vision knows about you, stored only on this PC. Edit or delete anything. Pinned memories are
        always included in every conversation.
      </p>

      <div className="card add-memory">
        <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as Kind })}>
          {KINDS.map((k) => <option key={k} value={k}>{k}</option>)}
        </select>
        <input value={draft.content} placeholder="Teach Vision something, e.g. “I prefer answers in French”"
          onChange={(e) => setDraft({ ...draft, content: e.target.value })}
          onKeyDown={(e) => e.key === "Enter" && draft.content.trim() && add()} />
        <label className="check">
          <input type="checkbox" checked={draft.pinned} onChange={(e) => setDraft({ ...draft, pinned: e.target.checked })} /> <Icon name="pin" />
        </label>
        <button className="btn primary" disabled={!draft.content.trim()} onClick={add}>Add</button>
      </div>
      {msg && <div className="note">{msg}</div>}

      <div className="toolbar">
        <div className="tabs">
          <button className={!kind ? "active" : ""} onClick={() => setKind(undefined)}>All</button>
          {KINDS.map((k) => (
            <button key={k} className={kind === k ? "active" : ""} title={KIND_HELP[k]} onClick={() => setKind(k)}>
              {k}
            </button>
          ))}
        </div>
        <input className="search" value={query} placeholder="Search by meaning…" onChange={(e) => setQuery(e.target.value)} />
      </div>

      {items.length === 0 && <p className="muted">No memories yet. Chat with Vision and it will start remembering.</p>}
      <div className="memory-list">
        {items.map((m) => <MemoryRow key={m.id} m={m} onChange={load} />)}
      </div>
    </div>
  );
}

function MemoryRow({ m, onChange }: { m: Memory; onChange: () => void }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(m.content);

  const save = async (patch: Partial<Pick<Memory, "kind" | "content" | "pinned">>) => {
    await api.patchMemory(m.id, patch);
    setEditing(false);
    onChange();
  };
  const remove = async () => {
    if (!confirm(`Forget this memory permanently?\n\n${m.content}`)) return;
    await api.deleteMemory(m.id);
    onChange();
  };

  return (
    <div className="card memory">
      <span className={`kind kind-${m.kind}`}>{m.kind}</span>
      {editing ? (
        <input className="grow" value={text} autoFocus onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && text.trim()) save({ content: text });
            if (e.key === "Escape") setEditing(false);
          }} />
      ) : (
        <span className="grow" onDoubleClick={() => setEditing(true)}>{m.content}</span>
      )}
      <span className="muted small" title={`source: ${m.source ?? "?"}`}>
        {m.distance !== undefined ? `match ${(100 * (1 - m.distance)).toFixed(0)}% · ` : ""}
        {m.updated_at.slice(0, 10)}
      </span>
      <button className={`icon-btn ${m.pinned ? "chosen" : ""}`} title={m.pinned ? "Unpin" : "Pin (always include)"}
        onClick={() => save({ pinned: !m.pinned })}><Icon name="pin" /></button>
      {editing ? (
        <button className="icon-btn" title="Save" onClick={() => text.trim() && save({ content: text })}><Icon name="check" /></button>
      ) : (
        <button className="icon-btn" title="Edit" onClick={() => setEditing(true)}><Icon name="edit" /></button>
      )}
      <button className="icon-btn" title="Forget" onClick={remove}><Icon name="trash" /></button>
    </div>
  );
}
