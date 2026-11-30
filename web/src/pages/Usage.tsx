import { useEffect, useState } from "react";
import { api, type ProviderStatus, type UsageRow } from "../api";

const HINT: Record<string, string> = {
  ollama: "Local models on your PC - free and private.",
  gemini: "Free tier - key from aistudio.google.com (GEMINI_API_KEY).",
  groq: "Free tier, very fast - key from console.groq.com (GROQ_API_KEY).",
  openrouter: "Free “:free” models - key from openrouter.ai (OPENROUTER_API_KEY).",
};

export default function UsagePage() {
  const [rows, setRows] = useState<UsageRow[]>([]);
  const [providers, setProviders] = useState<ProviderStatus[]>([]);

  useEffect(() => {
    const load = () => api.usage().then((u) => { setRows(u.models); setProviders(u.providers); }).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  return (
    <div className="page">
      <h2>Models</h2>
      <p className="muted">
        Vision picks the model per task: fast local models by default, free cloud models only in conversations where
        you allow cloud. Personal memories never leave this PC.
      </p>

      <div className="provider-grid">
        {providers.map((p) => (
          <div key={p.name} className={`card provider ${p.available ? "ready" : "missing"}`}>
            <div className="row">
              <b>{p.name}</b>
              <span className="spacer" />
              <span className={`dot ${p.available ? (p.cooldown_seconds ? "warn" : "ok") : "off"}`} />
              {p.local ? "local" : p.available ? (p.cooldown_seconds ? `rate-limited ${p.cooldown_seconds}s` : "ready") : "no key"}
            </div>
            <p className="muted small">{HINT[p.name] ?? ""}</p>
          </div>
        ))}
      </div>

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
