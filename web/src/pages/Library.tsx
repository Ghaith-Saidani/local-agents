import { useCallback, useEffect, useState } from "react";
import { api, streamResearch, type ChatEvent, type ResearchItem } from "../api";
import RichText from "../components/RichText";
import Steps from "../components/Steps";
import Icon from "../components/Icon";
import RecapExtras from "../components/Recap";

const KIND_LABEL: Record<string, string> = {
  quick: "Answer", deep: "Report", digest: "News", briefing: "Briefing", recap: "Recap",
};

export default function LibraryPage({ cloudReady }: { cloudReady: boolean }) {
  const [items, setItems] = useState<ResearchItem[]>([]);
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<string>("");
  const [open, setOpen] = useState<ResearchItem | null>(null);
  const [question, setQuestion] = useState("");
  const [deep, setDeep] = useState(false);
  const [cloud, setCloud] = useState(false);
  const [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setItems(await api.library(query.trim() || undefined, kind || undefined));
  }, [query, kind]);

  useEffect(() => {
    const t = setTimeout(() => load().catch((e) => setError(String(e))), 250);
    return () => clearTimeout(t);
  }, [load]);

  const show = async (id: string) => setOpen(await api.libraryItem(id));

  const research = async () => {
    const q = question.trim();
    if (q.length < 3 || busy) return;
    setBusy(true);
    setError("");
    setEvents([]);
    const seen: ChatEvent[] = [];
    let savedId = "";
    try {
      await streamResearch({ question: q, deep, allow_cloud: cloud }, (e) => {
        if (e.type === "error") setError(e.message);
        if (e.type === "research_saved") savedId = e.id;
        seen.push(e);
        setEvents([...seen]);
      });
      setQuestion("");
      await load();
      if (savedId) await show(savedId);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (it: ResearchItem) => {
    if (!confirm(`Delete "${it.title}" from the library?`)) return;
    await api.deleteResearch(it.id);
    if (open?.id === it.id) setOpen(null);
    load();
  };

  return (
    <div className="page wide">
      <h2>Library</h2>
      <p className="muted">
        Web research with sources. Every answer, report and news digest is saved here and Vision reuses it in chat.
        Searches go to DuckDuckGo and Wikipedia; nothing from your memory is sent.
      </p>

      <div className="card research-box">
        <textarea value={question} rows={2} disabled={busy}
          placeholder="What do you want to research? e.g. “What's new in Qt 6.10?”"
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              research();
            }
          }} />
        <div className="row">
          <div className="tabs">
            <button className={!deep ? "active" : ""} onClick={() => setDeep(false)} disabled={busy}>
              <Icon name="bolt" /> Quick answer <span className="muted small">~40 s</span>
            </button>
            <button className={deep ? "active" : ""} onClick={() => setDeep(true)} disabled={busy}>
              <Icon name="file" /> Deep report <span className="muted small">~2–4 min</span>
            </button>
          </div>
          <label className={`cloud-toggle ${cloud ? "on" : ""}`}
            title={cloudReady ? "Use free cloud models to write (faster, smarter)" : "No cloud keys in .env"}>
            <input type="checkbox" checked={cloud} disabled={busy || !cloudReady} onChange={(e) => setCloud(e.target.checked)} />
            <Icon name="cloud" /> Cloud
          </label>
          <span className="spacer" />
          <button className="btn primary" onClick={research} disabled={busy || question.trim().length < 3}>
            {busy ? "Researching…" : "Research"}
          </button>
        </div>
        {(busy || events.length > 0) && <Steps events={events} live={busy} />}
        {error && <div className="error"><Icon name="alert" /> {error}</div>}
      </div>

      <div className="library-layout">
        <div className="library-list">
          <div className="toolbar">
            <div className="tabs">
              {["", "quick", "deep", "digest", "briefing", "recap"].map((k) => (
                <button key={k} className={kind === k ? "active" : ""} onClick={() => setKind(k)}>
                  {k ? KIND_LABEL[k] : "All"}
                </button>
              ))}
            </div>
            <input className="search" value={query} placeholder="Search the library…" onChange={(e) => setQuery(e.target.value)} />
          </div>
          {items.length === 0 && <p className="muted">Nothing here yet.</p>}
          {items.map((it) => (
            <div key={it.id} className={`card lib-item ${open?.id === it.id ? "active" : ""} ${!it.read && it.kind === "digest" ? "unread" : ""}`}
              onClick={() => show(it.id)}>
              <div className="row">
                <span className={`kind kind-${it.kind}`}>{KIND_LABEL[it.kind]}</span>
                <b className="grow ellipsis">{it.title}</b>
                <button className="icon-btn" title="Delete" onClick={(e) => { e.stopPropagation(); remove(it); }}><Icon name="trash" /></button>
              </div>
              {it.snippet && <div className="muted small">{it.snippet}</div>}
              <div className="muted small">{it.created_at.slice(0, 16)} · {it.sources.length} sources</div>
            </div>
          ))}
        </div>

        <div className="library-view">
          {!open ? (
            <p className="muted">Select an item to read it.</p>
          ) : (
            <article className="card report">
              <div className="muted small">
                {KIND_LABEL[open.kind]} · {open.created_at.slice(0, 16)} · {open.seconds}s
              </div>
              {open.kind !== "deep" && <h3>{open.title}</h3>}
              {open.kind === "recap" && <RecapExtras key={open.id} id={open.id} />}
              <RichText text={open.answer ?? ""} sources={open.sources} />
              {open.sources.length > 0 && <h4>Sources</h4>}
              <ol className="sources">
                {open.sources.map((s) => (
                  <li key={s.n} value={s.n}>
                    <a href={s.url} target="_blank" rel="noopener noreferrer">{s.title}</a>
                    <span className="muted small"> {new URL(s.url).hostname.replace(/^www\./, "")}{s.date ? ` · ${s.date}` : ""}</span>
                  </li>
                ))}
              </ol>
            </article>
          )}
        </div>
      </div>
    </div>
  );
}
