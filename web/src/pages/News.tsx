import { useCallback, useEffect, useState } from "react";
import { api, type ResearchItem, type Watch } from "../api";
import RichText from "../components/RichText";
import Icon from "../components/Icon";

const INTERVALS = [
  { hours: 6, label: "every 6 hours" },
  { hours: 12, label: "twice a day" },
  { hours: 24, label: "daily" },
  { hours: 168, label: "weekly" },
];

export default function NewsPage({ onRead }: { onRead: () => void }) {
  const [watches, setWatches] = useState<Watch[]>([]);
  const [running, setRunning] = useState<string[]>([]);
  const [digests, setDigests] = useState<ResearchItem[]>([]);
  const [open, setOpen] = useState<Record<string, ResearchItem>>({});
  const [topic, setTopic] = useState("");
  const [hours, setHours] = useState(24);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const [w, d] = await Promise.all([api.watches(), api.library(undefined, "digest")]);
    setWatches(w.watches);
    setRunning(w.running);
    setDigests(d);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e)));
    const t = setInterval(() => load().catch(() => {}), 5000);
    return () => clearInterval(t);
  }, [load]);

  const add = async () => {
    if (topic.trim().length < 2) return;
    try {
      const w = await api.addWatch(topic.trim(), hours);
      setTopic("");
      await api.runWatch(w.id); // first digest right away
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  const toggle = async (d: ResearchItem) => {
    if (open[d.id]) {
      const { [d.id]: _, ...rest } = open;
      setOpen(rest);
      return;
    }
    const full = await api.libraryItem(d.id);
    setOpen({ ...open, [d.id]: full });
    setDigests((ds) => ds.map((x) => (x.id === d.id ? { ...x, read: true } : x)));
    onRead();
  };

  const topicOf = (d: ResearchItem) => watches.find((w) => w.id === d.watch_id)?.topic ?? d.question;

  return (
    <div className="page">
      <h2>News</h2>
      <p className="muted">
        Follow topics and Vision checks the news for you, keeping only articles you haven't seen yet. Digests are
        written locally and saved in the Library.
      </p>
      {error && <div className="error"><Icon name="alert" /> {error}</div>}

      <div className="card add-memory">
        <input value={topic} placeholder="Follow a topic, e.g. “Qt 6 releases” or “AI agents”"
          onChange={(e) => setTopic(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} />
        <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {INTERVALS.map((i) => <option key={i.hours} value={i.hours}>{i.label}</option>)}
        </select>
        <button className="btn primary" disabled={topic.trim().length < 2} onClick={add}>Follow</button>
      </div>

      <h3>Followed topics</h3>
      {watches.length === 0 && <p className="muted">No topics yet.</p>}
      <div className="memory-list">
        {watches.map((w) => (
          <div key={w.id} className={`card memory ${w.enabled ? "" : "disabled"}`}>
            <span className="grow"><b>{w.topic}</b></span>
            <select value={w.interval_hours} onChange={async (e) => { await api.patchWatch(w.id, { interval_hours: Number(e.target.value) }); load(); }}>
              {INTERVALS.map((i) => <option key={i.hours} value={i.hours}>{i.label}</option>)}
            </select>
            <span className="muted small">
              {running.includes(w.id) ? <span className="pulse">checking…</span> : w.last_run ? `checked ${w.last_run.slice(5, 16)}` : "never checked"}
            </span>
            <button className="btn" disabled={running.includes(w.id)} onClick={async () => { await api.runWatch(w.id); load(); }}>Check now</button>
            <button className="icon-btn" title={w.enabled ? "Pause" : "Resume"} onClick={async () => { await api.patchWatch(w.id, { enabled: !w.enabled }); load(); }}>
              <Icon name={w.enabled ? "pause" : "play"} />
            </button>
            <button className="icon-btn" title="Stop following" onClick={async () => {
              if (confirm(`Stop following "${w.topic}"? Past digests stay in the Library.`)) { await api.deleteWatch(w.id); load(); }
            }}><Icon name="trash" /></button>
          </div>
        ))}
      </div>

      <h3>Latest digests</h3>
      {digests.length === 0 && <p className="muted">No digests yet.</p>}
      {digests.map((d) => (
        <div key={d.id} className={`card digest ${d.read ? "" : "unread"}`}>
          <div className="row clickable" onClick={() => toggle(d)}>
            {!d.read && <span className="badge-dot" title="new" />}
            <b className="grow">{topicOf(d)}</b>
            <span className="muted small">{d.created_at.slice(0, 16)} · {d.sources.length} articles</span>
            <Icon name={open[d.id] ? "chevronDown" : "chevronRight"} />
          </div>
          {open[d.id] && (
            <div className="digest-body">
              <RichText text={open[d.id].answer ?? ""} sources={open[d.id].sources} />
              <ol className="sources">
                {open[d.id].sources.map((s) => (
                  <li key={s.n} value={s.n}>
                    <a href={s.url} target="_blank" rel="noopener noreferrer">{s.title}</a>
                    {s.date && <span className="muted small"> · {s.date}</span>}
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
