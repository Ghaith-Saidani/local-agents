import { useCallback, useEffect, useState } from "react";
import { api, streamSkill, type ChatEvent, type Skill, type Training } from "../api";
import Steps from "../components/Steps";
import Icon from "../components/Icon";

const STATUS: Record<Skill["status"], { label: string; cls: string }> = {
  approved: { label: "In use", cls: "st-ready" },
  pending: { label: "Waiting for you", cls: "st-untested" },
  rejected: { label: "Not approved", cls: "st-discarded" },
  failed: { label: "Failed", cls: "st-failed" },
  draft: { label: "Draft", cls: "st-running" },
};

/** Phase 6: tools Vision wrote itself, and the data / model it learns from. */
export default function LearnPage({ cloudReady }: { cloudReady: boolean }) {
  const [tab, setTab] = useState<"skills" | "training">("skills");
  return (
    <div className="page wide">
      <h2>Learn</h2>
      <div className="tabs">
        <button className={tab === "skills" ? "active" : ""} onClick={() => setTab("skills")}><Icon name="puzzle" /> Skills</button>
        <button className={tab === "training" ? "active" : ""} onClick={() => setTab("training")}><Icon name="learn" /> Training</button>
      </div>
      {tab === "skills" ? <Skills cloudReady={cloudReady} /> : <TrainingView />}
    </div>
  );
}

function Skills({ cloudReady }: { cloudReady: boolean }) {
  const [skills, setSkills] = useState<Skill[]>([]);
  const [docker, setDocker] = useState<boolean | null>(null);
  const [request, setRequest] = useState("");
  const [cloud, setCloud] = useState(false);
  const [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [open, setOpen] = useState<string>("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const r = await api.skills();
    setSkills(r.skills);
    setDocker(r.docker);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e)));
  }, [load]);

  const stream = async (body: Parameters<typeof streamSkill>[0]) => {
    setBusy(true);
    setError("");
    setEvents([]);
    const seen: ChatEvent[] = [];
    try {
      await streamSkill(body, (e) => {
        if (e.type === "error") setError(e.message);
        if (e.type === "skill_done") setOpen(e.skill.name);
        seen.push(e);
        setEvents([...seen]);
      });
      setRequest("");
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
      load();
    }
  };

  const remove = async (name: string) => {
    if (!confirm(`Delete the skill "${name}"? Vision will no longer be able to use it.`)) return;
    await api.deleteSkill(name);
    load();
  };

  return (
    <>
      <p className="muted">
        Tools Vision writes itself. It writes the code and a test, runs them in Docker (no network, no access to
        your files), and saves a tool only after you approve its code. You can also just say “make a tool that…”
        in Chat; and when you ask for the same kind of thing several times, Vision offers to write one.
      </p>
      <div className="card research-box">
        <div className="row">
          <b>New skill</b>
          <span className="spacer" />
          <span className={`chip ${docker ? "ok" : "warn"}`} title="Skills are tested and run only in Docker">
            <Icon name="box" /> {docker === null ? "…" : docker ? "Docker ready" : "Docker off: skills can't run"}
          </span>
        </div>
        <textarea value={request} rows={2} disabled={busy}
          placeholder="Make a tool that… e.g. “converts a temperature between Celsius and Fahrenheit”"
          onChange={(e) => setRequest(e.target.value)} />
        <div className="row">
          <label className={`cloud-toggle ${cloud ? "on" : ""}`}
            title={cloudReady ? "Use free cloud models (stronger at code)" : "No cloud keys in .env"}>
            <input type="checkbox" checked={cloud} disabled={busy || !cloudReady} onChange={(e) => setCloud(e.target.checked)} />
            <Icon name="cloud" /> Cloud
          </label>
          <span className="muted small">~30 s per attempt with the local model, up to 4 attempts</span>
          <span className="spacer" />
          <button className="btn primary" disabled={busy || request.trim().length < 8 || !docker}
            onClick={() => stream({ request: request.trim(), allow_cloud: cloud })}>
            {busy ? "Working…" : "Write it"}
          </button>
        </div>
        {(busy || events.length > 0) && <Steps events={events} live={busy} />}
        {error && <div className="error"><Icon name="alert" /> {error}</div>}
      </div>

      <h3>Skills ({skills.filter((s) => s.status === "approved").length} in use)</h3>
      {skills.length === 0 && <p className="muted">No skills yet.</p>}
      {skills.map((s) => (
        <div key={s.name} className="card skill">
          <div className="row" onClick={() => setOpen(open === s.name ? "" : s.name)} style={{ cursor: "pointer" }}>
            <span className={`kind ${STATUS[s.status]?.cls}`}>{STATUS[s.status]?.label ?? s.status}</span>
            <code>{s.name}</code>
            <span className="grow ellipsis muted">{s.description}</span>
            <span className="muted small">used {s.uses}×</span>
          </div>
          {open === s.name && (
            <div className="skill-body">
              {s.request && <p className="muted small">Asked: “{s.request}” · {s.attempts} attempt{s.attempts === 1 ? "" : "s"}</p>}
              {s.status === "approved" && <TryIt skill={s} onRan={load} />}
              <details open={s.status !== "approved"} className="test-result">
                <summary>skill.py</summary>
                <pre>{s.code}</pre>
              </details>
              <details className="test-result">
                <summary>test_skill.py · {s.test_output?.trim().endsWith("ok") ? "passes" : "result"}</summary>
                <pre>{s.test}</pre>
                {s.test_output && <pre className="muted">{s.test_output}</pre>}
              </details>
              <div className="row">
                {(s.status === "pending" || s.status === "rejected") && (
                  <button className="btn primary" disabled={busy} onClick={() => stream({ review: s.name })}>
                    <Icon name="shield" /> Review again
                  </button>
                )}
                <span className="spacer" />
                <button className="btn danger" onClick={() => remove(s.name)}><Icon name="trash" /> Delete</button>
              </div>
            </div>
          )}
        </div>
      ))}
    </>
  );
}

function TryIt({ skill, onRan }: { skill: Skill; onRan: () => void }) {
  const props = skill.params.properties;
  const [values, setValues] = useState<Record<string, string>>({});
  const [result, setResult] = useState("");
  const [running, setRunning] = useState(false);

  const run = async () => {
    const args: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(values)) {
      if (v === "") continue;
      const t = props[k]?.type;
      args[k] = t === "integer" || t === "number" ? Number(v)
        : t === "boolean" ? v === "true"
        : t === "array" || t === "object" ? JSON.parse(v) : v;
    }
    setRunning(true);
    try {
      const r = await api.runSkill(skill.name, args);
      setResult(typeof r.result === "string" ? r.result : JSON.stringify(r.result, null, 2));
      onRan();
    } catch (e) {
      setResult(`⚠ ${e}`);
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="try-it">
      {Object.entries(props).map(([k, p]) => (
        <label key={k}>
          <span className="small">{k}{skill.params.required.includes(k) ? "" : " (optional)"}</span>
          {p.enum ? (
            <select value={values[k] ?? ""} onChange={(e) => setValues({ ...values, [k]: e.target.value })}>
              <option value="">–</option>
              {p.enum.map((v) => <option key={String(v)} value={String(v)}>{String(v)}</option>)}
            </select>
          ) : (
            <input value={values[k] ?? ""} placeholder={p.type}
              onChange={(e) => setValues({ ...values, [k]: e.target.value })} />
          )}
        </label>
      ))}
      <button className="btn" onClick={run} disabled={running}>{running ? "Running…" : <><Icon name="play" /> Try it</>}</button>
      {result && <pre className="result">{result}</pre>}
    </div>
  );
}

function TrainingView() {
  const [t, setT] = useState<Training | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => setT(await api.training()), []);
  useEffect(() => {
    load().catch((e) => setError(String(e)));
  }, [load]);

  const tick = async (id: string, include: boolean) => {
    await api.setTrainingItem(id, include);
    load();
  };

  if (error) return <div className="error"><Icon name="alert" /> {error}</div>;
  if (!t) return <p className="muted">Loading…</p>;
  const ticked = t.items.filter((i) => i.include).length;
  const steps = [
    { label: "Examples written", done: !!t.generated, detail: t.generated ? `${t.generated.train} train · ${t.generated.eval} test` : "" },
    { label: "LoRA trained", done: !!t.trained, detail: t.trained ? `${t.trained.minutes} min · loss ${t.trained.eval_loss?.toFixed(2)}` : "" },
    { label: "Downloaded", done: !!t.gguf_mb, detail: t.gguf_mb ? `${(t.gguf_mb / 1000).toFixed(1)} GB` : "" },
    { label: `In Ollama as ${t.model}`, done: t.in_ollama, detail: "" },
    { label: "Compared", done: t.eval.length > 1, detail: "" },
  ];

  return (
    <>
      <p className="muted">
        Vision's own model: Qwen3-4B-Instruct fine-tuned (LoRA) on free Kaggle GPUs, with examples written there by a bigger
        open model, plus the rated answers you tick below. Your memories are never uploaded. The model in use today is{" "}
        <code>{t.default_model}</code>; switching is your decision.
      </p>
      <div className="pipeline">
        {steps.map((s) => (
          <div key={s.label} className={`card pipe-step ${s.done ? "done" : ""}`}>
            <b><Icon name={s.done ? "checkCircle" : "hourglass"} /> {s.label}</b>
            <span className="muted small">{s.detail}</span>
          </div>
        ))}
      </div>
      <p className="muted small">
        Steps run from the terminal: <code>python vision.py finetune build | upload | generate | train | status |
        download | import | eval</code>
      </p>

      {t.eval.length > 0 && (
        <>
          <h3>Comparison ({t.eval[0].total} hand-written checks)</h3>
          <table className="table">
            <thead>
              <tr>
                <th>Model</th>
                {Object.keys(t.eval[0].by_kind).map((k) => <th key={k}>{k}</th>)}
                <th>Total</th><th>Avg time</th>
              </tr>
            </thead>
            <tbody>
              {t.eval.map((r) => (
                <tr key={r.model}>
                  <td><code>{r.model}</code></td>
                  {Object.entries(r.by_kind).map(([k, v]) => <td key={k}>{v}/{r.of_kind[k]}</td>)}
                  <td><b>{r.score}/{r.total}</b></td>
                  <td>{r.avg_seconds} s</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      <h3>Your rated answers ({ticked} of {t.items.length} ticked)</h3>
      <p className="muted small">
        Only ticked answers are uploaded to Kaggle (privately) for the next training. A thumbs-up is kept as it is; a thumbs-down with a
        correction is rewritten to follow it. The warning sign marks answers that used your personal memories.
      </p>
      {t.items.length === 0 && <p className="muted">No rated answers yet: rate answers with the thumbs in Chat.</p>}
      {t.items.map((i) => (
        <label key={i.message_id} className="card train-item">
          <input type="checkbox" checked={!!i.include} onChange={(e) => tick(i.message_id, e.target.checked)} />
          <div className="grow">
            <div>
              <Icon name={i.rating > 0 ? "thumbUp" : "thumbDown"} /> {i.personal ? <span title="Used your personal memories" className="warn-text"><Icon name="alert" /> </span> : null}
              <b>{i.prompt.slice(0, 160)}</b>
            </div>
            <div className="muted small">{i.answer.slice(0, 220)}</div>
            {i.correction && <div className="small"><Icon name="edit" /> {i.correction}</div>}
          </div>
        </label>
      ))}
    </>
  );
}
