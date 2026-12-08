import { useCallback, useEffect, useState } from "react";
import { api, streamReview, type ChatEvent, type Review, type ReviewComment } from "../api";
import Icon from "../components/Icon";
import RichText from "../components/RichText";
import Steps from "../components/Steps";

const STATUS: Record<string, { label: string; cls: string }> = {
  running: { label: "Reviewing", cls: "st-running" },
  draft: { label: "Draft", cls: "st-untested" },
  posting: { label: "Waiting for approval", cls: "st-running" },
  posted: { label: "Posted", cls: "st-ready" },
  failed: { label: "Failed", cls: "st-failed" },
};
const KIND: Record<string, string> = {
  bug: "st-failed", risk: "st-untested", unclear: "st-pushed", style: "st-discarded",
};

export default function ReviewsPage() {
  const [repo, setRepo] = useState("");
  const [number, setNumber] = useState("");
  const [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [items, setItems] = useState<Review[]>([]);
  const [open, setOpen] = useState<Review | null>(null);
  const [summary, setSummary] = useState("");
  const [comments, setComments] = useState<ReviewComment[]>([]);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => setItems(await api.prReviews()), []);
  const show = useCallback(async (id: string) => {
    const r = await api.prReview(id);
    setOpen(r);
    setSummary(r.summary);
    setComments(r.comments);
    setDirty(false);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e)));
  }, [load]);

  // a draft being posted waits for the approval card: follow it until it is decided
  useEffect(() => {
    if (!open || !["running", "posting"].includes(open.status)) return;
    const t = setInterval(() => {
      show(open.id).catch(() => {});
      load().catch(() => {});
    }, 4000);
    return () => clearInterval(t);
  }, [open, show, load]);

  const start = async () => {
    const n = parseInt(number, 10);
    if (!n || busy) return;
    setBusy(true);
    setError("");
    setEvents([]);
    const seen: ChatEvent[] = [];
    let id = "";
    try {
      await streamReview({ number: n, repo: repo.trim() }, (e) => {
        if (e.type === "error") setError(e.message);
        if (e.type === "review_started") id = e.id;
        seen.push(e);
        setEvents([...seen]);
      });
      await load();
      if (id) await show(id);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!open) return;
    const r = await api.editReview(open.id, {
      summary,
      comments: comments.map((c) => ({ id: c.id, comment: c.comment })),
    });
    setOpen(r);
    setComments(r.comments);
    setDirty(false);
    return r;
  };

  const act = async (what: "post" | "discard") => {
    if (!open) return;
    const ask = {
      post: `Post this review on ${open.repo}#${open.number} as a comment review? An approval card will show exactly what is posted; nothing goes to GitHub before you approve it.`,
      discard: "Delete this draft? Nothing on GitHub changes.",
    }[what];
    if (!confirm(ask)) return;
    setError("");
    try {
      if (what === "post") {
        if (dirty) await save();
        await api.postReview(open.id);
        await show(open.id);
      } else {
        await api.discardReview(open.id);
        setOpen(null);
      }
      await load();
    } catch (err) {
      setError(String(err));
    }
  };

  const editable = open?.status === "draft";
  const setComment = (id: string, text: string | null) => {
    setComments((cs) => (text === null ? cs.filter((c) => c.id !== id) : cs.map((c) => (c.id === id ? { ...c, comment: text } : c))));
    setDirty(true);
  };
  const files = [...new Set(comments.map((c) => c.path))];

  return (
    <div className="page wide">
      <h2>Reviews</h2>
      <p className="muted">
        Vision checks a pull request in code (tests and lint in Docker, without network) and drafts a review one file at a
        time. You edit the draft; <b>Post</b> asks for your approval and posts a comment review. Vision never approves or
        merges a pull request.
      </p>

      <div className="card research-box">
        <div className="row">
          <input value={repo} disabled={busy} placeholder="owner/repo (empty: your project)" onChange={(e) => setRepo(e.target.value)} />
          <input value={number} disabled={busy} placeholder="PR number" inputMode="numeric" style={{ width: "9em" }}
            onChange={(e) => setNumber(e.target.value.replace(/\D/g, ""))}
            onKeyDown={(e) => e.key === "Enter" && start()} />
          <span className="spacer" />
          <button className="btn primary" onClick={start} disabled={busy || !number}>
            {busy ? "Reviewing…" : <><Icon name="merge" /> Review</>}
          </button>
        </div>
        <p className="muted small">Or in the chat: “review PR 12”. Takes a few minutes on the local model.</p>
        {(busy || events.length > 0) && <Steps events={events} live={busy} />}
        {error && <div className="error"><Icon name="alert" /> {error}</div>}
      </div>

      <div className="library-layout">
        <div className="library-list">
          <h3>Drafts</h3>
          {items.length === 0 && <p className="muted">No reviews yet.</p>}
          {items.map((r) => (
            <div key={r.id} className={`card lib-item ${open?.id === r.id ? "active" : ""}`} onClick={() => show(r.id)}>
              <div className="row">
                <span className={`kind ${STATUS[r.status]?.cls}`}>{STATUS[r.status]?.label ?? r.status}</span>
                <b className="grow ellipsis">#{r.number} {r.title}</b>
              </div>
              <div className="muted small">
                {r.created_at.slice(0, 16)} · {r.repo} · {r.comments.length} remark{r.comments.length === 1 ? "" : "s"}
              </div>
            </div>
          ))}
        </div>

        <div className="library-view">
          {!open ? (
            <p className="muted">Select a review.</p>
          ) : (
            <article className="card report">
              <div className="row">
                <span className={`kind ${STATUS[open.status]?.cls}`}>{STATUS[open.status]?.label ?? open.status}</span>
                <b className="grow">#{open.number} {open.title}</b>
              </div>
              <p className="muted small">
                {open.repo} · by {open.author || "?"}
                {open.outside && <> · <span className="warn-text">outside contributor</span></>}
                {open.url && <> · <a href={open.url} target="_blank" rel="noopener noreferrer">open on GitHub</a></>}
                {open.models && <> · {open.models}</>}
              </p>
              {open.local && (
                <p className="warn-text"><Icon name="alert" /> Reviewed by the local model: lower confidence. Check each remark.</p>
              )}
              {open.error && <p className="error-text"><Icon name="alert" /> {open.error}</p>}
              {open.posted_url && (
                <p><Icon name="link" /> <a href={open.posted_url} target="_blank" rel="noopener noreferrer">Posted review</a></p>
              )}
              {open.status === "posting" && (
                <p className="muted"><Icon name="shield" /> Waiting for your decision in Approvals.</p>
              )}

              <h4>Checklist</h4>
              <ul className="checklist">
                {open.checks.map((c) => (
                  <li key={c.name} className={c.ok ? "ok-text" : "error-text"}>
                    <Icon name={c.ok ? "checkCircle" : "xCircle"} /> <b>{c.name}</b> <span className="muted small">{c.detail}</span>
                  </li>
                ))}
              </ul>

              <h4>Summary</h4>
              {editable ? (
                <textarea rows={6} value={summary} onChange={(e) => { setSummary(e.target.value); setDirty(true); }} />
              ) : (
                <RichText text={open.summary} />
              )}

              <h4>Remarks</h4>
              {comments.length === 0 && <p className="muted">No remarks.</p>}
              {files.map((f) => (
                <div key={f}>
                  <p><Icon name="file" /> <code>{f}</code></p>
                  {comments.filter((c) => c.path === f).map((c) => (
                    <div key={c.id} className="card remark">
                      <div className="row">
                        <span className={`kind ${KIND[c.kind]}`}>{c.kind}</span>
                        <span className="muted small">line {c.line}</span>
                        <span className="spacer" />
                        {editable && (
                          <button className="btn small danger" title="Delete this remark" onClick={() => setComment(c.id, null)}>
                            <Icon name="trash" />
                          </button>
                        )}
                      </div>
                      {editable ? (
                        <textarea rows={2} value={c.comment} onChange={(e) => setComment(c.id, e.target.value)} />
                      ) : (
                        <p>{c.comment}</p>
                      )}
                    </div>
                  ))}
                </div>
              ))}
              {open.not_reviewed.length > 0 && (
                <p className="muted small">Not reviewed: {open.not_reviewed.join(", ")}</p>
              )}

              <div className="row">
                <button className="btn" onClick={() => save().catch((e) => setError(String(e)))} disabled={!editable || !dirty}>
                  <Icon name="save" /> Save
                </button>
                <button className="btn primary" onClick={() => act("post")} disabled={!editable}>
                  <Icon name="upload" /> Post review…
                </button>
                <span className="spacer" />
                <button className="btn danger" onClick={() => act("discard")} disabled={open.status === "posting" || open.status === "running"}>
                  <Icon name="trash" /> Discard
                </button>
              </div>
            </article>
          )}
        </div>
      </div>
    </div>
  );
}
