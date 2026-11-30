import { useState } from "react";
import { api, type ChatEvent } from "../api";

/** Live / recorded view of what the agents did for one answer. */
export default function Steps({ events, live = false }: { events: ChatEvent[]; live?: boolean }) {
  const [open, setOpen] = useState(live);
  const visible = events.filter((e) => e.type !== "answer" && e.type !== "done");
  const toolCalls = events.filter((e) => e.type === "tool_call").length;
  const models = events.filter((e) => e.type === "model");
  const seconds = models.reduce((s, e) => s + (e.type === "model" ? e.seconds : 0), 0);

  if (!live && visible.length === 0) return null;
  const summary = live
    ? "Working…"
    : `${models.length} model call${models.length === 1 ? "" : "s"} · ${toolCalls} tool call${toolCalls === 1 ? "" : "s"} · ${seconds.toFixed(1)}s`;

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
    case "error":
      return <span className="error-text">⚠ {e.message}</span>;
    default:
      return null;
  }
}
