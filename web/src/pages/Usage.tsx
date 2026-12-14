import { useEffect, useState } from "react";
import { api, type ProviderStatus, type RankRow, type UsageRow } from "../api";

const HINT: Record<string, string> = {
  ollama: "Local models on your PC - free and private.",
  groq: "Free tier, very fast; prompts not used for training - key from console.groq.com (GROQ_API_KEY).",
  gemini: "Free tier (Flash-Lite); Google may use free-tier prompts - key from aistudio.google.com (GEMINI_API_KEY).",
  openrouter: "Free “:free” models, 50 a day - key from openrouter.ai (OPENROUTER_API_KEY).",
};

export default function UsagePage() {
  const [rows, setRows] = useState<UsageRow[]>([]);
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [ranking, setRanking] = useState<Record<string, RankRow[]>>({});

  useEffect(() => {
    const load = () => api.usage().then((u) => { setRows(u.models); setProviders(u.providers); setRanking(u.ranking); }).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  return (
    <div className="page">
      <h2>Models</h2>
      <p className="muted">
        Vision picks the model per message. In a chat set to Auto (the default), personal or easy messages stay on
        the local model, and hard general ones go to the best free cloud model below. Local and Cloud in the chat
        header force one side. Jobs on public data (deep reports, news digests, study cards, reviews of public repos)
        may also use the cloud. Personal memories and screen text never leave this PC. If a cloud model fails, the
        next one answers, the local model last.
      </p>

      <div className="provider-grid">
        {providers.map((p) => (
          <div key={p.name} className={`card provider ${p.available ? "ready" : "missing"}`}>
            <div className="row">
              <b>{p.name}</b>
              <span className="spacer" />
              <span className={`dot ${p.available ? (p.cooldown_seconds ? "warn" : "ok") : "off"}`} />
              {p.local ? "local" : p.available ? (p.cooldown_seconds ? `paused ${Math.ceil(p.cooldown_seconds / 60)} min` : "ready") : "no key"}
            </div>
            {p.cooldown_seconds > 0 && p.paused_why && <p className="small warn-text">{p.paused_why}</p>}
            <p className="muted small">{HINT[p.name] ?? ""}</p>
          </div>
        ))}
      </div>

      <h3>Best cloud model now</h3>
      <p className="muted small">
        In Auto, a message that is not personal and is hard goes to the first of these. The order changes by itself:
        a model whose free quota is nearly used or that failed recently goes last, then the best weekly eval score,
        then the fastest. The local model is always the last fallback.
      </p>
      {Object.entries(ranking).map(([kind, list]) => (
        <p key={kind} className="small">
          <b>{kind === "chat" ? "Chat and research" : "Code and reviews"}:</b>{" "}
          {list.length === 0 ? <span className="muted">no cloud key</span> : list.map((r, i) => (
            <span key={r.model}>
              {i > 0 && " → "}
              <code>{r.model}</code>
              <span className="muted"> ({r.score ? `scored ${r.score}` : "not scored yet"}
                {r.left !== null ? ` · ${r.left} left today` : ""})</span>
            </span>
          ))}
        </p>
      ))}

      <h3>Usage</h3>
      {rows.length === 0 ? (
        <p className="muted">No model calls yet.</p>
      ) : (
        <table className="table">
          <thead>
            <tr><th>Model</th><th>Calls</th><th>Today</th><th>Success</th><th>Avg time</th><th>Tokens in / out</th><th>Last used</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.provider + r.model}>
                <td><code>{r.provider}/{r.model}</code></td>
                <td>{r.calls}</td>
                <td>{r.today}</td>
                <td>{r.calls ? Math.round((100 * r.ok_calls) / r.calls) : 0}%</td>
                <td>{r.avg_seconds ?? "-"}s</td>
                <td>{r.tokens_in.toLocaleString()} / {r.tokens_out.toLocaleString()}</td>
                <td>{r.last_used}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
