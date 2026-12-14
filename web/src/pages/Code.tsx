import { useCallback, useEffect, useState } from "react";
import { api, streamCode, type ChatEvent, type CodeTask, type Project } from "../api";
import RichText from "../components/RichText";
import Steps from "../components/Steps";
import Icon from "../components/Icon";

const STATUS: Record<string, { label: string; cls: string }> = {
  running: { label: "Running", cls: "st-running" },
  ready: { label: "Tests pass", cls: "st-ready" },
  failed: { label: "Failed", cls: "st-failed" },
  untested: { label: "Not tested", cls: "st-untested" },
  pushed: { label: "Pushed", cls: "st-pushed" },
  pr: { label: "Pull request", cls: "st-pushed" },
  discarded: { label: "Discarded", cls: "st-discarded" },
  merged: { label: "Merged", cls: "st-pushed" },
};

export default function CodePage({ cloudReady }: { cloudReady: boolean }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [docker, setDocker] = useState<boolean | null>(null);
  const [project, setProject] = useState("");
  const [mode, setMode] = useState<"change" | "ask">("change");
  const [text, setText] = useState("");
  const [cloud, setCloud] = useState(false);
  const [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [answer, setAnswer] = useState("");
  const [tasks, setTasks] = useState<CodeTask[]>([]);
  const [open, setOpen] = useState<CodeTask | null>(null);
  const [error, setError] = useState("");
  const [acting, setActing] = useState("");

  const load = useCallback(async () => setTasks(await api.codeTasks()), []);

  useEffect(() => {
    api
      .projects()
      .then((r) => {
        setProjects(r.projects);
        setDocker(r.docker);
        setProject((p) => p || r.projects[0]?.name || "");
      })
      .catch((e) => setError(String(e)));
    load().catch((e) => setError(String(e)));
  }, [load]);

  const show = async (id: string) => setOpen(await api.codeTask(id));

  const run = async () => {
    const t = text.trim();
    if (t.length < 5 || busy) return;
    setBusy(true);
    setError("");
    setAnswer("");
    setEvents([]);
    const seen: ChatEvent[] = [];
    let taskId = "";
    let asked = false; // a vague request: Vision asked a question instead (Phase 18)
    try {
      const body = mode === "change" ? { task: t } : { question: t };
      await streamCode({ ...body, project, allow_cloud: cloud }, (e) => {
        if (e.type === "error") setError(e.message);
        if (e.type === "code_answer") setAnswer(e.content);
        if (e.type === "code_task") taskId = e.id;
        if (e.type === "code_clarify") {
          asked = true;
          setAnswer(`**Vision asks:** ${e.question}\n\nAdd the answer to your request and run it again.`);
        }
        seen.push(e);
        setEvents([...seen]);
      });
      if (mode === "change" && !asked) {
        setText("");
        await load();
        if (taskId) await show(taskId);
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const act = async (what: "push" | "pr" | "discard" | "merge") => {
    if (!open) return;
    const ask = {
      push: `Push branch "${open.branch}" to GitHub?`,
      pr: `Push "${open.branch}" and open a pull request into ${projects.find((p) => p.name === open.project)?.base ?? "main"}?`,
      discard: "Delete this task's working copy and its branch? This can't be undone.",
      merge: `Merge "${open.branch}" into ${projects.find((p) => p.name === open.project)?.base ?? "main"} of ${open.project}, on this PC?`,
    }[what];
    if (!confirm(ask)) return;
    setActing(what);
    setError("");
    try {
      if (what === "push") await api.pushTask(open.id);
      if (what === "pr") await api.openPr(open.id);
      if (what === "discard") await api.discardTask(open.id);
      if (what === "merge") await api.mergeTask(open.id);
      await load();
      await show(open.id);
    } catch (err) {
      setError(String(err));
    } finally {
      setActing("");
    }
  };

  const canShip = open && ["ready", "untested", "pushed"].includes(open.status);

  return (
    <div className="page wide">
      <h2>Code</h2>
      <p className="muted">
        Vision works in its own copy of the project, on a new branch, and runs the tests in Docker.
        Your files are never touched. Pushing and pull requests only happen when you click.
      </p>

      <div className="card research-box">
        <div className="row">
          <div className="tabs">
            <button className={mode === "change" ? "active" : ""} onClick={() => setMode("change")} disabled={busy}>
              <Icon name="tool" /> Change code <span className="muted small">~1–3 min</span>
            </button>
            <button className={mode === "ask" ? "active" : ""} onClick={() => setMode("ask")} disabled={busy}>
              <Icon name="chat" /> Ask about code <span className="muted small">~30 s</span>
            </button>
          </div>
          <span className="spacer" />
          <select value={project} onChange={(e) => setProject(e.target.value)} disabled={busy}>
            {projects.map((p) => (
              <option key={p.name} value={p.name}>{p.name}</option>
            ))}
          </select>
          <span className={`chip ${docker ? "ok" : "warn"}`}
            title={docker ? "Tests run in a throwaway container" : "Start Docker Desktop; otherwise Vision asks before running tests on this PC"}>
            <Icon name="box" /> {docker === null ? "…" : docker ? "Docker ready" : "Docker off"}
          </span>
        </div>
        <textarea value={text} rows={3} disabled={busy}
          placeholder={mode === "change"
            ? "What should change? e.g. “The test test_workspace_escape_blocked fails on Linux; fix safe_path.”"
            : "What do you want to know? e.g. “How are approvals handled?”"}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) run();
          }} />
        <div className="row">
          <label className={`cloud-toggle ${cloud ? "on" : ""}`}
            title={cloudReady ? "Use free cloud models (much stronger at code)" : "No cloud keys in .env"}>
            <input type="checkbox" checked={cloud} disabled={busy || !cloudReady} onChange={(e) => setCloud(e.target.checked)} />
            <Icon name="cloud" /> Cloud
          </label>
          <span className="muted small">Ctrl+Enter to run</span>
          <span className="spacer" />
          <button className="btn primary" onClick={run} disabled={busy || text.trim().length < 5 || !project}>
            {busy ? "Working…" : mode === "change" ? "Start task" : "Ask"}
          </button>
        </div>
        {(busy || events.length > 0) && <Steps events={events} live={busy} />}
        {answer && <div className="card report"><RichText text={answer} /></div>}
        {error && <div className="error"><Icon name="alert" /> {error}</div>}
      </div>

      <div className="library-layout">
        <div className="library-list">
          <h3>Tasks</h3>
          {tasks.length === 0 && <p className="muted">No coding tasks yet.</p>}
          {tasks.map((t) => (
            <div key={t.id} className={`card lib-item ${open?.id === t.id ? "active" : ""}`} onClick={() => show(t.id)}>
              <div className="row">
                <span className={`kind ${STATUS[t.status]?.cls}`}>{STATUS[t.status]?.label ?? t.status}</span>
                <b className="grow ellipsis">{t.summary || t.task}</b>
              </div>
              <div className="muted small">
                {t.created_at.slice(0, 16)} · {t.project} · {t.diff_stat || "no changes"}
              </div>
            </div>
          ))}
        </div>

        <div className="library-view">
          {!open ? (
            <p className="muted">Select a task to review its changes.</p>
          ) : (
            <article className="card report">
              <div className="row">
                <span className={`kind ${STATUS[open.status]?.cls}`}>{STATUS[open.status]?.label}</span>
                <b className="grow">{open.summary || open.task}</b>
              </div>
              <p className="muted small">
                Task: {open.task}
                <br />
                Branch <code>{open.branch}</code> · {open.attempts} attempt{open.attempts === 1 ? "" : "s"}
                {open.commit_sha && <> · commit <code>{open.commit_sha}</code></>}
                {open.where_run && <> · tests in {open.where_run === "docker" ? "Docker" : "this PC"}</>}
              </p>
              {open.pr_url && (
                <p>
                  <Icon name="link" /> <a href={open.pr_url} target="_blank" rel="noopener noreferrer">{open.pr_url}</a>
                </p>
              )}
              <div className="row">
                {open.local ? (
                  <button className="btn primary" onClick={() => act("merge")} disabled={!canShip || !!acting}
                    title="This project has no GitHub repo: merge the change into its main branch, on this PC">
                    {acting === "merge" ? "Merging…" : <><Icon name="merge" /> Merge into main</>}
                  </button>
                ) : (
                  <>
                    <button className="btn" onClick={() => act("push")} disabled={!canShip || !!acting || open.status === "pushed"}>
                      {acting === "push" ? "Pushing…" : <><Icon name="upload" /> Push branch</>}
                    </button>
                    <button className="btn primary" onClick={() => act("pr")} disabled={!canShip || !!acting}>
                      {acting === "pr" ? "Opening…" : <><Icon name="merge" /> Open pull request</>}
                    </button>
                  </>
                )}
                <span className="spacer" />
                <button className="btn danger" onClick={() => act("discard")} disabled={["discarded", "merged"].includes(open.status) || !!acting}>
                  <Icon name="trash" /> Discard
                </button>
              </div>
              {open.status === "untested" && (
                <p className="warn-text"><Icon name="alert" /> The tests did not run (Docker was off and running on this PC was not approved).</p>
              )}
              {open.tests && (
                <details className="test-result">
                  <summary><Icon name="flask" /> Last test output</summary>
                  <pre>{open.tests}</pre>
                </details>
              )}
              <h4>Changes</h4>
              <Diff text={open.diff ?? ""} />
            </article>
          )}
        </div>
      </div>
    </div>
  );
}

function Diff({ text }: { text: string }) {
  if (!text.trim()) return <p className="muted">No changes.</p>;
  return (
    <pre className="diff">
      {text.split("\n").map((line, i) => {
        const cls = line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ")
          ? "d-file"
          : line.startsWith("@@") ? "d-hunk"
          : line.startsWith("+") ? "d-add"
          : line.startsWith("-") ? "d-del" : "";
        return <div key={i} className={cls}>{line || " "}</div>;
      })}
    </pre>
  );
}
