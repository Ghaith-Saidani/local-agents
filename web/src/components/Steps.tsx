import { useState } from "react";
import { api, type ChatEvent } from "../api";
import Icon, { type IconName } from "./Icon";

const CODE_ICON: Record<string, IconName> = {
  test: "flask", locate: "compass", map: "map", context: "folder", edit: "edit", queue: "hourglass",
  cause: "bulb", plan: "flag", "test first": "flask",
};
const CODE_LABEL: Record<string, string> = {
  test: "Running tests",
  locate: "Looking for the code",
  map: "Picked from the project map",
  context: "Reading",
  edit: "Edit",
  queue: "Queued",
  cause: "Cause",
  plan: "Plan",
  "test first": "Test first",
};

const REVIEW_ICON: Record<string, IconName> = {
  pr: "merge", checks: "shield", sandbox: "box", file: "file",
};
const REVIEW_LABEL: Record<string, string> = {
  pr: "Pull request",
  checks: "Checks in code",
  sandbox: "In Docker (no network)",
  file: "Reviewing",
};

/** An approval's details: multi-line text (code, a test) shown as text, the rest as JSON. */
export function ArgsView({ args }: { args: Record<string, unknown> }) {
  const long = Object.entries(args).filter(([, v]) => typeof v === "string" && v.includes("\n"));
  const short = Object.fromEntries(Object.entries(args).filter(([k]) => !long.some(([l]) => l === k)));
  return (
    <>
      {Object.keys(short).length > 0 && <pre>{JSON.stringify(short, null, 2)}</pre>}
      {long.map(([k, v]) => (
        <details key={k} open={k === "code" || k === "body"} className="test-result">
          <summary>{k}</summary>
          <pre>{String(v)}</pre>
        </details>
      ))}
    </>
  );
}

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
        ...(pagesRead ? [`${pagesRead} page${pagesRead === 1 ? "" : "s"} read`] : []),
        `${seconds.toFixed(1)}s`,
      ].join(" · ");

  return (
    <div className="steps">
      <button className="steps-toggle" onClick={() => setOpen((o) => !o)}>
        <Icon name={open ? "chevronDown" : "chevronRight"} /> {summary}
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
  const [decided, setDecided] = useState<string>("");

  switch (e.type) {
    case "memories_used":
      return e.items.length ? (
        <span title={e.items.map((m) => `[${m.kind}] ${m.content}`).join("\n")}>
          <Icon name="memory" /> Recalled {e.items.length} memor{e.items.length === 1 ? "y" : "ies"}
        </span>
      ) : (
        <span className="muted"><Icon name="memory" /> No relevant memories</span>
      );
    case "model_choice":
      return (
        <span className={e.cloud ? "" : "muted"}>
          <Icon name={e.cloud ? "cloud" : "chip"} /> {e.cloud ? "Free cloud model" : "Local model"} · {e.why}
        </span>
      );
    case "thinking":
      return live && isLast ? <span className="pulse"><Icon name="think" /> {e.agent} is thinking (step {e.step})…</span> : null;
    case "model":
      return (
        <span>
          <Icon name="chip" /> {e.agent} · <code>{e.provider}/{e.model}</code> · {e.seconds}s
        </span>
      );
    case "tool_call":
      return (
        <span>
          <Icon name="tool" /> {e.agent} → <code>{e.tool}</code> <span className="muted small">{JSON.stringify(e.args)}</span>
        </span>
      );
    case "tool_result":
      return <span className="muted small result"><Icon name="cornerDown" /> {e.result.length > 300 ? e.result.slice(0, 300) + "…" : e.result}</span>;
    case "approval": {
      const decide = async (ok: boolean) => {
        try {
          await api.decide(e.id, ok);
          setDecided(ok ? "approved" : "denied");
        } catch (err) {
          setDecided(`could not decide: this request has expired or was already answered (${String(err).replace("Error: ", "")})`);
        }
      };
      return (
        <div className="approval-inline">
          <Icon name="shield" /> <b>{e.agent}</b> wants to run <code>{e.tool}</code> (tier {e.tier})
          <ArgsView args={e.args} />
          {live && !decided ? (
            <div className="row">
              <button className="btn danger" onClick={() => decide(false)}>Deny</button>
              <button className="btn primary" onClick={() => decide(true)}>Approve</button>
            </div>
          ) : (
            decided && (
              <span className={decided === "approved" || decided === "denied" ? "muted" : "error-text"}>
                {decided === "approved" || decided === "denied" ? `You ${decided} this.` : `Error: ${decided}`}
              </span>
            )
          )}
        </div>
      );
    }
    case "approval_decided":
      return <span className="muted"><Icon name="shield" /> Action {e.status}</span>;
    case "memories_saved":
      return (
        <span title={e.items.map((m) => m.content).join("\n")}>
          <Icon name="save" /> Remembered: {e.items.map((m) => m.content).join(" · ")}
        </span>
      );
    case "research":
      switch (e.stage) {
        case "plan":
          return <span><Icon name="search" /> Plan: {e.queries.map((q) => `“${q}”`).join(" · ")}</span>;
        case "search":
          return (
            <span className={e.hits ? "" : "muted"}>
              <Icon name={e.news ? "news" : "search"} /> {e.news ? "News" : "Search"} “{e.query}” → {e.hits} result{e.hits === 1 ? "" : "s"}
            </span>
          );
        case "read":
          return (
            <span className={e.ok ? "" : "muted"}>
              <Icon name={e.ok ? "file" : "x"} /> {e.ok ? "Read" : "Skipped"}{" "}
              <a href={e.url} target="_blank" rel="noopener noreferrer">{e.title || e.url}</a>
            </span>
          );
        case "section":
          return <span><Icon name="file" /> Section {e.index}/{e.total}: {e.question}</span>;
        case "write":
          return live && isLast ? <span className="pulse"><Icon name="pen" /> Writing the {e.part}…</span> : null;
      }
      return null;
    case "research_saved":
      return <span><Icon name="library" /> Saved to Library: {e.title} ({e.sources} source{e.sources === 1 ? "" : "s"})</span>;
    case "briefing":
      return <span className={live && isLast ? "pulse" : ""}><Icon name="sun" /> Briefing: {e.step}</span>;
    case "guides_used":
      return <span title={e.items.join("\n")}><Icon name="file" /> Following {e.items.length === 1 ? "the guide" : "the guides"}: {e.items.join(" · ")}</span>;
    case "code_task":
      return <span><Icon name="branch" /> Working copy on branch <code>{e.branch}</code></span>;
    case "code_step":
      return (
        <span className={live && isLast ? "pulse" : ""}>
          <Icon name={CODE_ICON[e.step] ?? "chevronRight"} /> {CODE_LABEL[e.step] ?? e.step}: <span className="small" style={{ whiteSpace: "pre-line" }}>{e.detail}</span>
        </span>
      );
    case "code_test":
      return (
        <details className="test-result">
          <summary className={e.ok ? "ok-text" : "error-text"}>
            <Icon name={e.ok ? "checkCircle" : "xCircle"} /> {e.ok ? "Tests pass" : "Tests fail"} ·{" "}
            <Icon name={e.where === "docker" ? "box" : "monitor"} /> {e.where === "docker" ? "Docker" : "this PC"} · {e.seconds}s
          </summary>
          <pre>{e.output}</pre>
        </details>
      );
    case "review_started":
      return <span><Icon name="merge" /> Reviewing PR #{e.number} in {e.repo}</span>;
    case "review_step":
      return (
        <span className={live && isLast ? "pulse" : ""}>
          <Icon name={REVIEW_ICON[e.step] ?? "chevronRight"} /> {REVIEW_LABEL[e.step] ?? e.step}: <span className="small" style={{ whiteSpace: "pre-line" }}>{e.detail}</span>
        </span>
      );
    case "review_done":
      return (
        <span><Icon name="flag" /> Review {e.review.status}: {e.review.comments.length} remark{e.review.comments.length === 1 ? "" : "s"}
          {e.review.error ? ` (${e.review.error})` : ""}</span>
      );
    case "code_done":
      return <span><Icon name="flag" /> {e.task.status}: {e.task.summary} ({e.task.diff_stat || "no changes"})</span>;
    case "skill":
      if (e.stage === "writing")
        return <span className={live && isLast ? "pulse" : ""}><Icon name="puzzle" /> Writing the tool (attempt {e.attempt})</span>;
      return (
        <details className="test-result">
          <summary className={e.ok ? "ok-text" : "error-text"}>
            <Icon name={e.ok ? "checkCircle" : "xCircle"} /> {e.ok ? "Test passes" : "Test fails"} · <Icon name="box" /> Docker · attempt {e.attempt}
          </summary>
          <pre>{e.output}</pre>
        </details>
      );
    case "skill_done":
      return <span><Icon name="flag" /> Skill <code>{e.skill.name}</code>: {e.skill.status}</span>;
    case "study":
      if (e.stage === "research")
        return <span className={live && isLast ? "pulse" : ""}><Icon name="search" /> Deep search on {e.topic}</span>;
      if (e.stage === "cards")
        return (
          <span className={live && isLast ? "pulse" : ""}>
            <Icon name="learn" /> Cards: passage {e.done}/{e.total} · {e.cards} card{e.cards === 1 ? "" : "s"} kept
          </span>
        );
      return <span><Icon name="flag" /> {e.cards} card{e.cards === 1 ? "" : "s"} ready</span>;
    case "skill_suggestion":
      return <span><Icon name="bulb" /> Idea for a tool: {e.idea}</span>;
    case "error":
      return <span className="error-text"><Icon name="alert" /> {e.message}</span>;
    default:
      return null;
  }
}
