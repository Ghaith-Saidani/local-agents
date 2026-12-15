import { useCallback, useEffect, useState } from "react";
import { api, type NightCard, type NightFix, type Nightly, type NightQuiz, type NightScore } from "../api";
import Icon from "./Icon";

const STATUS: Record<NightFix["status"], { label: string; cls: string }> = {
  kept: { label: "Kept", cls: "st-ready" },
  dropped: { label: "Dropped", cls: "st-discarded" },
  failed: { label: "Not drafted", cls: "st-discarded" },
  undone: { label: "Undone", cls: "st-untested" },
  coder: { label: "Coder task", cls: "st-running" },
};
const WHAT: Record<NightFix["target"], string> = { lesson: "Lesson", guide: "Guide", code: "Code fix" };

/** Phase 20: what Vision tried last night, what it kept or dropped, and the practice trend.
 *  Every number comes from code (core/nightly.py); kept text fixes have an Undo button. */
export default function LastNight() {
  const [data, setData] = useState<Nightly | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);

  const load = useCallback(async () => setData(await api.nightly()), []);
  useEffect(() => {
    load().catch((e) => setError(String(e)));
  }, [load]);
  useEffect(() => {  // while a night runs, follow it
    if (!data?.running) return;
    const t = setInterval(() => load().catch(() => {}), 15000);
    return () => clearInterval(t);
  }, [data?.running, load]);

  const run = async () => {
    setError("");
    try {
      await api.runNight();
      setData((d) => (d ? { ...d, running: true } : d));
    } catch (e) {
      setError(String(e).replace("Error: ", ""));
    }
  };

  const undo = async (f: NightFix) => {
    if (!confirm(`Undo this ${WHAT[f.target].toLowerCase()}? It stops being used at once.`)) return;
    try {
      await api.undoNightFix(f.id);
      await load();
    } catch (e) {
      setError(String(e).replace("Error: ", ""));
    }
  };

  if (!data) return error ? <div className="error"><Icon name="alert" /> {error}</div> : null;
  const c = data.last;
  return (
    <div className="card last-night">
      <div className="row">
        <h3><Icon name="learn" /> Last night</h3>
        {c && <span className="muted small">{c.started_at.slice(0, 16)}{c.status !== "done" && ` · ${c.status}`}</span>}
        <span className="spacer" />
        <button className="btn" disabled={data.running} onClick={run}
          title="Run a learning night now (it pauses while you use Vision)">
          <Icon name="play" /> {data.running ? "Running…" : "Run now"}
        </button>
      </div>
      {error && <div className="error"><Icon name="alert" /> {error}</div>}
      {!c ? (
        <p className="muted">
          No learning night yet. From 01:00 to 06:30 Vision reviews its own mistakes, practises coding and keeps a fix
          only if a held-out check gets better.
        </p>
      ) : (
        <NightBody c={c} chart={data.chart} quizChart={data.quiz_chart} open={open} setOpen={setOpen} undo={undo} />
      )}
      {data.in_use.length > 0 && (
        <>
          <h4 className="night-earlier">Still in use from earlier nights</h4>
          {data.in_use.map((f) => <Fix key={f.id} f={f} undo={undo} />)}
        </>
      )}
    </div>
  );
}

function NightBody({ c, chart, quizChart, open, setOpen, undo }: {
  c: NightCard; chart: string; quizChart: string; open: boolean; setOpen: (v: boolean) => void;
  undo: (f: NightFix) => void;
}) {
  const mistakes = Object.entries(c.mistakes);
  return (
    <>
      <p className="night-summary">
        Tried <b>{c.tried}</b> fix{c.tried === 1 ? "" : "es"}, kept <b>{c.kept}</b>, dropped <b>{c.dropped}</b>.
        {c.reason && <span className="muted"> Stopped: {c.reason}.</span>}
      </p>
      <div className="night-scores">
        {c.eval && <Score label="Answers (eval check half)" before={c.eval.before} after={c.eval.after} />}
        {c.practice && <Score label="Coding (practice check half)" before={c.practice.before} after={c.practice.after} />}
        {c.practice?.all && <div className="night-score"><span className="muted small">Practice, all 21 tasks</span>
          <b>{c.practice.all.score}/100</b></div>}
        {c.quiz?.before && c.quiz.after && (
          <Score label="Quiz (check half, graded)" before={c.quiz.before} after={c.quiz.after} outOf={100} />
        )}
      </div>
      {c.quiz && <Quiz q={c.quiz} />}
      {c.fixes.map((f) => <Fix key={f.id} f={f} undo={undo} />)}
      {c.proposed && (
        <p className="muted small">
          New kind of mistake: <b>{c.proposed.kind}</b> ({c.proposed.count}×). Approve the card in Approvals to watch it
          every night.
        </p>
      )}
      {quizChart && <div className="recap-chart" dangerouslySetInnerHTML={{ __html: quizChart }} />}
      {chart && <div className="recap-chart" dangerouslySetInnerHTML={{ __html: chart }} />}
      <button className="link-btn small" onClick={() => setOpen(!open)}>
        {open ? "Hide" : "Show"} the mistakes and steps
      </button>
      {open && (
        <div className="night-details small">
          <div><b>Mistakes in the logs</b>{mistakes.length ? mistakes.map(([k, n]) => <div key={k}>{k}: {n}</div>)
            : <div className="muted">none</div>}</div>
          <div><b>Steps</b>{c.steps.map((s, i) => <div key={i} className="muted">{s}</div>)}</div>
        </div>
      )}
    </>
  );
}

function Fix({ f, undo }: { f: NightFix; undo: (f: NightFix) => void }) {
  return (
    <div className="night-fix">
      <div className="row">
        <span className={STATUS[f.status].cls}>{STATUS[f.status].label}</span>
        <b>{WHAT[f.target]}</b>
        <span className="muted small">for {f.kind} · {f.reason}</span>
        <span className="spacer" />
        {f.status === "kept" && f.target !== "code" && (
          <button className="btn" onClick={() => undo(f)}><Icon name="refresh" /> Undo</button>
        )}
      </div>
      {f.text && <pre className="night-text">{f.text}</pre>}
    </div>
  );
}

function Score({ label, before, after, outOf }: {
  label: string; before: NightScore; after: NightScore; outOf?: number;
}) {
  const total = outOf ? `/${outOf}` : before.total ? `/${before.total}` : "";
  const up = after.score > before.score;
  return (
    <div className="night-score">
      <span className="muted small">{label}</span>
      <b>
        {before.score}{total} → <span className={up ? "st-ready" : ""}>{after.score}{total}</span>
      </b>
    </div>
  );
}

const TOPIC: Record<string, string> = {
  python: "Python", languages: "Other languages", debugging: "Debugging", concepts: "Concepts",
  secure_coding: "Secure coding", web_security: "Web flaws", network: "Network", docker: "Docker",
  french: "In French", trick: "Trick questions",
};

/** Phase 21: the quiz graded by a free cloud model, by topic, and the worst real answers. */
function Quiz({ q }: { q: NightQuiz }) {
  if (!q.all?.total) return <p className="muted small">Quiz: {q.status}.</p>;
  const topics = Object.entries(q.all.by_kind);
  return (
    <div className="night-quiz">
      <div className="row">
        <b>Quiz grades by topic</b>
        <span className="muted small">
          {q.all.score}/100 over {q.all.total} questions · graded by {q.grader} · anchors {q.anchors}
          {q.status !== "graded" && ` · ${q.status}`}
        </span>
      </div>
      <div className="quiz-topics">
        {topics.map(([t, v]) => (
          <div key={t} className="quiz-topic">
            <span className="small">{TOPIC[t] ?? t}</span>
            <div className="quiz-bar"><div style={{ width: `${v}%` }} className={v < 60 ? "low" : ""} /></div>
            <b className="small">{Math.round(v)}</b>
          </div>
        ))}
      </div>
      {q.real && q.real.length > 0 && (
        <>
          <b className="small">Your answers graded ({q.real_count}), lowest first</b>
          {q.real.map((r) => (
            <div key={r.key} className="quiz-real small">
              <div className="row"><b>{Math.round(r.score)}/100</b><span className="muted">{r.question}</span></div>
              <div className="muted">Grader: {r.comment}</div>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
