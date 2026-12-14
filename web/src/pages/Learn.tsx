import { useCallback, useEffect, useState } from "react";
import { api, streamSkill, type ChatEvent, type Guide, type GuideDraft, type Skill, type Training } from "../api";
import Steps from "../components/Steps";
import Icon from "../components/Icon";
import LastNight from "../components/LastNight";

const STATUS: Record<Skill["status"], { label: string; cls: string }> = {
  approved: { label: "In use", cls: "st-ready" },
  pending: { label: "Waiting for you", cls: "st-untested" },
  rejected: { label: "Not approved", cls: "st-discarded" },
  failed: { label: "Failed", cls: "st-failed" },
  draft: { label: "Draft", cls: "st-running" },
};

/** Written guides (Phase 19), tools Vision wrote itself (Phase 6), and the data / model it learns from. */
export default function LearnPage({ cloudReady }: { cloudReady: boolean }) {
  const [tab, setTab] = useState<"guides" | "skills" | "training">("guides");
  return (
    <div className="page wide">
      <h2>Learn</h2>
      <LastNight />
      <div className="tabs">
        <button className={tab === "guides" ? "active" : ""} onClick={() => setTab("guides")}><Icon name="file" /> Guides</button>
        <button className={tab === "skills" ? "active" : ""} onClick={() => setTab("skills")}><Icon name="puzzle" /> Tools</button>
        <button className={tab === "training" ? "active" : ""} onClick={() => setTab("training")}><Icon name="learn" /> Training</button>
      </div>
      {tab === "guides" ? <Guides /> : tab === "skills" ? <Skills cloudReady={cloudReady} /> : <TrainingView />}
    </div>
  );
}

const SOURCE: Record<Guide["source"], string> = {
  builtin: "Built-in", imported: "Imported", learned: "Learned", nightly: "Learned at night",
};

/** Phase 19: short written guides, picked in code for each task. */
function Guides() {
  const [guides, setGuides] = useState<Guide[]>([]);
  const [kinds, setKinds] = useState<Record<string, string>>({});
  const [input, setInput] = useState("");
  const [download, setDownload] = useState("");
  const [draft, setDraft] = useState<GuideDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const r = await api.guides();
    setGuides(r.guides);
    setKinds(r.kinds);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e)));
  }, [load]);

  const isLink = /^https?:\/\//.test(input.trim());

  const run = async (f: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await f();
    } catch (e) {
      setError(String(e).replace("Error: ", ""));
    } finally {
      setBusy(false);
    }
  };

  const importIt = (confirmed = false) => run(async () => {
    const r = await api.importGuide(isLink ? { url: input.trim(), confirmed } : { text: input });
    if (r.download) setDownload(r.download);
    if (r.draft) {
      setDraft(r.draft);
      setDownload("");
    }
  });

  const save = () => run(async () => {
    if (!draft) return;
    const { original_chars: _skip, ...body } = draft;
    const g = await api.saveGuide(body);
    setDraft(null);
    setInput("");
    setOpen(g.name);
    await load();
  });

  const remove = async (g: Guide) => {
    if (!confirm(`Delete the guide "${g.title}"?`)) return;
    await api.deleteGuide(g.name);
    load();
  };

  return (
    <>
      <p className="muted">
        Short written guides on how to do a kind of task, like Claude Code's skills. Vision picks the guide for each
        task in code (a fix, a new feature, a change across several files, a project built to learn, an explanation
        or a text in Chat), never the small model, and shows it in the steps. You can import a public SKILL.md, and
        after a hard task Vision proposes a guide of what worked, in an approval card.
      </p>
      <div className="card research-box">
        <div className="row"><b>Import a SKILL.md</b></div>
        <textarea value={input} rows={draft ? 2 : 4} disabled={busy}
          placeholder="Paste a SKILL.md, or a GitHub link to one (https://github.com/…/SKILL.md)"
          onChange={(e) => { setInput(e.target.value); setDownload(""); }} />
        <div className="row">
          <span className="muted small">
            Imported text is untrusted: lines about tools, commands, links or approvals are removed, and a Chat answer
            that uses it runs with no tools.
          </span>
          <span className="spacer" />
          <button className="btn primary" disabled={busy || input.trim().length < 20 || !!download}
            onClick={() => importIt(false)}>
            {busy ? "Working…" : "Import"}
          </button>
        </div>
        {download && (
          <div className="card approval pending">
            <div>
              Vision will download one file: <code>{download}</code> (text, at most 100 KB). Download it?
            </div>
            <div className="row">
              <button className="btn" disabled={busy} onClick={() => setDownload("")}>Cancel</button>
              <button className="btn primary" disabled={busy} onClick={() => importIt(true)}>
                {busy ? "Downloading…" : "Download"}
              </button>
            </div>
          </div>
        )}
        {draft && (
          <div className="guide-draft">
            <p className="muted small">
              Shortened from {draft.original_chars.toLocaleString()} to {draft.body.length} characters, to fit the
              local model. Check it and change anything; it is used only once you save it.
            </p>
            <label><span className="small">Title</span>
              <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            </label>
            <label><span className="small">Use it for</span>
              <select value={draft.use_for} onChange={(e) => setDraft({ ...draft, use_for: e.target.value })}>
                {Object.entries(kinds).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </select>
            </label>
            <label><span className="small">Only when the request mentions (optional, comma-separated)</span>
              <input value={draft.words.join(", ")} placeholder="e.g. rasa, fastapi"
                onChange={(e) => setDraft({ ...draft, words: e.target.value.split(",").map((w) => w.trim()).filter(Boolean) })} />
            </label>
            <label><span className="small">Guide</span>
              <textarea rows={7} value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} />
            </label>
            <div className="row">
              <span className="muted small">From: {draft.origin}</span>
              <span className="spacer" />
              <button className="btn" disabled={busy} onClick={() => setDraft(null)}>Discard</button>
              <button className="btn primary" disabled={busy || !draft.body.trim()} onClick={save}>
                <Icon name="save" /> Save guide
              </button>
            </div>
          </div>
        )}
        {error && <div className="error"><Icon name="alert" /> {error}</div>}
      </div>

      <h3>Guides ({guides.filter((g) => g.enabled && g.status === "approved").length} in use)</h3>
      {guides.map((g) => (
        <div key={g.name} className={`card skill ${g.enabled ? "" : "muted"}`}>
          <div className="row">
            <span className={`kind ${g.status === "pending" ? "st-untested" : g.status === "rejected" ? "st-discarded" : "st-ready"}`}>
              {g.status === "pending" ? "Waiting for you" : g.status === "rejected" ? "Not approved" : SOURCE[g.source]}
            </span>
            <b style={{ cursor: "pointer" }} onClick={() => setOpen(open === g.name ? "" : g.name)}>{g.title}</b>
            <span className="grow ellipsis muted small">
              {g.for}{g.words.length ? ` · when it mentions ${g.words.join(", ")}` : ""}
            </span>
            {g.status === "approved" && (
              <label className="small" title="Switch this guide on or off">
                <input type="checkbox" checked={g.enabled}
                  onChange={async (e) => { await api.switchGuide(g.name, e.target.checked); load(); }} /> On
              </label>
            )}
          </div>
          {open === g.name && (
            <div className="skill-body">
              <pre>{g.body}</pre>
              {g.origin && <p className="muted small">From: {g.origin}</p>}
              <div className="row">
                {g.source === "learned" && g.status !== "approved" && (
                  <button className="btn primary" onClick={async () => { await api.reviewGuide(g.name); }}>
                    <Icon name="shield" /> Ask me again
                  </button>
                )}
                <span className="muted small">{g.chars} characters</span>
                <span className="spacer" />
                {g.source !== "builtin" && (
                  <button className="btn danger" onClick={() => remove(g)}><Icon name="trash" /> Delete</button>
                )}
              </div>
            </div>
          )}
        </div>
      ))}
    </>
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
