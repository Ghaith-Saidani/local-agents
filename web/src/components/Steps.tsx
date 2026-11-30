import { useState } from "react";
import { api, type ChatEvent } from "../api";

const CODE_ICON: Record<string, string> = { test: "🧪", locate: "🧭", map: "🗺", context: "📂", edit: "✏️", queue: "⏳" };
const CODE_LABEL: Record<string, string> = {
  test: "Running tests",
  locate: "Looking for the code",
  map: "Picked from the project map",
  context: "Reading",
  edit: "Edit",
  queue: "Queued",
};

/** Live / recorded view of what the agents did for one answer. */
export default function Steps({ events, live = false }: { events: ChatEvent[]; live?: boolean }) {
  const [open, setOpen] = useState(live);
  const visible = events.filter((e) => e.type !== "answer" && e.type !== "done");
  const toolCalls = events.filter((e) => e.type === "tool_call").length;
  const models = events.filter((e) => e.type === "model");
  const seconds = models.reduce((s, e) => s + (e.type === "model" ? e.seconds : 0), 0);

  const pagesRead = events.filter((e) => e.type === "research" && e.stage === "read" && e.ok).length;

  if (!live && visible.length === 0) return null;
  const summary = live
    ? "Working…"
    : [
        `${models.length} model call${models.length === 1 ? "" : "s"}`,
        `${toolCalls} tool call${toolCalls === 1 ? "" : "s"}`,
        ...(pagesRead ? [`🌐 ${pagesRead} page${pagesRead === 1 ? "" : "s"} read`] : []),
        `${seconds.toFixed(1)}s`,
      ].join(" · ");

  return (
    <div className="steps">
      <button className="steps-toggle" onClick={() => setOpen((o) => !o)}>
        {open ? "▾" : "▸"} {summary}
      </button>
      {open && (
        <ol className="step-list">
          {visible.map((e, i) => (
            <li key={i} className={`step step-${e.type}`}>
              <StepLine e={e} live={live} isLast={i === visible.length - 1} />
            </li>
          ))}
          {live && visible.length === 0 && <li className="step muted">Starting…</li>}
        </ol>
      )}
    </div>
  );
}

function StepLine({ e, live, isLast }: { e: ChatEvent; live: boolean; isLast: boolean }) {
  const [showReasoning, setShowReasoning] = useState(false);
  const [decided, setDecided] = useState<string>("");

  switch (e.type) {
    case "memories_used":
      return e.items.length ? (
        <span title={e.items.map((m) => `[${m.kind}] ${m.content}`).join("\n")}>
          🧠 Recalled {e.items.length} memor{e.items.length === 1 ? "y" : "ies"}
        </span>
      ) : (
        <span className="muted">🧠 No relevant memories</span>
      );
    case "thinking":
      return live && isLast ? <span className="pulse">⏳ {e.agent} is thinking (step {e.step})…</span> : null;
    case "model":
      return (
        <span>
          ⚙ {e.agent} · <code>{e.provider}/{e.model}</code> · {e.seconds}s
        </span>
      );
    case "reasoning":
      return (
        <span>
          <button className="link" onClick={() => setShowReasoning((v) => !v)}>
            💭 {e.agent}'s reasoning {showReasoning ? "▾" : "▸"}
          </button>
          {showReasoning && <pre className="reasoning">{e.text}</pre>}
        </span>
      );
    case "tool_call":
      return (
        <span>
          🔧 {e.agent} → <code>{e.tool}</code> <span className="muted small">{JSON.stringify(e.args)}</span>
        </span>
      );
    case "tool_result":
      return <span className="muted small result">↳ {e.result.length > 300 ? e.result.slice(0, 300) + "…" : e.result}</span>;
    case "approval": {
      const decide = async (ok: boolean) => {
        try {
          await api.decide(e.id, ok);
          setDecided(ok ? "approved" : "denied");
        } catch (err) {
          setDecided(String(err));
        }
      };
      return (
        <div className="approval-inline">
          🛡️ <b>{e.agent}</b> wants to run <code>{e.tool}</code> (tier {e.tier})
          <pre>{JSON.stringify(e.args, null, 2)}</pre>
          {live && !decided ? (
            <div className="row">
              <button className="btn danger" onClick={() => decide(false)}>Deny</button>
              <button className="btn primary" onClick={() => decide(true)}>Approve</button>
            </div>
          ) : (
            decided && <span className="muted">You {decided} this.</span>
          )}
        </div>
      );
    }
    case "approval_decided":
      return <span className="muted">🛡️ Action {e.status}</span>;
    case "memories_saved":
      return (
        <span title={e.items.map((m) => m.content).join("\n")}>
          💾 Remembered: {e.items.map((m) => m.content).join(" · ")}
        </span>
      );
    case "research":
      switch (e.stage) {
        case "plan":
          return <span>🔎 Plan: {e.queries.map((q) => `“${q}”`).join(" · ")}</span>;
        case "search":
          return (
            <span className={e.hits ? "" : "muted"}>
              {e.news ? "📰" : "🔎"} {e.news ? "News" : "Search"} “{e.query}” → {e.hits} result{e.hits === 1 ? "" : "s"}
            </span>
          );
        case "read":
          return (
            <span className={e.ok ? "" : "muted"}>
              {e.ok ? "📄 Read" : "⤫ Skipped"}{" "}
              <a href={e.url} target="_blank" rel="noopener noreferrer">{e.title || e.url}</a>
            </span>
          );
        case "section":
          return <span>📑 Section {e.index}/{e.total}: {e.question}</span>;
        case "write":
          return live && isLast ? <span className="pulse">✍ Writing the {e.part}…</span> : null;
      }
      return null;
    case "research_saved":
      return <span>📚 Saved to Library: {e.title} ({e.sources} source{e.sources === 1 ? "" : "s"})</span>;
    case "briefing":
      return <span className={live && isLast ? "pulse" : ""}>☀ Briefing: {e.step}</span>;
    case "code_task":
      return <span>🌿 Working copy on branch <code>{e.branch}</code></span>;
    case "code_step":
      return (
        <span className={live && isLast ? "pulse" : ""}>
          {CODE_ICON[e.step] ?? "•"} {CODE_LABEL[e.step] ?? e.step}: <span className="small">{e.detail}</span>
        </span>
      );
    case "code_test":
      return (
        <details className="test-result">
          <summary className={e.ok ? "ok-text" : "error-text"}>
            {e.ok ? "✅ Tests pass" : "❌ Tests fail"} · {e.where === "docker" ? "🐳 Docker" : "💻 this PC"} · {e.seconds}s
          </summary>
          <pre>{e.output}</pre>
        </details>
      );
    case "code_done":
      return <span>🏁 {e.task.status}: {e.task.summary} ({e.task.diff_stat || "no changes"})</span>;
    case "error":
      return <span className="error-text">⚠ {e.message}</span>;
    default:
      return null;
  }
}
