import { useEffect, useState } from "react";
import { api, type McpStatus } from "../api";

const TIER: Record<number, string> = { 0: "free", 1: "logged", 2: "asks you", 3: "asks you" };

export default function ConnectionsPage() {
  const [status, setStatus] = useState<McpStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const load = () => api.mcp().then(setStatus).catch(() => {});
  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  const connect = async (name: string) => {
    setBusy(name);
    setError("");
    try {
      await api.mcpConnect(name);
    } catch (e) {
      setError(String(e));
    }
    setBusy("");
    load();
  };

  return (
    <div className="page">
      <h2>Connections (MCP)</h2>
      <p className="muted">
        Other apps can use Vision's tools, and Vision can use other apps' tools, through the Model Context Protocol.
        Anything that changes something waits for your approval.
      </p>

      <h3>Vision as a server</h3>
      <div className="card">
        <div className="row">
          <span className={`dot ${status?.server.token_set ? "ok" : "off"}`} />
          {status?.server.token_set ? (
            <span>
              On for apps on this PC: <code>{status.server.url}</code> (bearer token in <code>.env</code>) or{" "}
              <code>python vision.py mcp</code> (stdio)
            </span>
          ) : (
            <span>
              Off. Run <code>python vision.py mcp setup</code>, then restart Vision.
            </span>
          )}
        </div>
        <p className="muted small">
          Shared: web research and library, memory (search, add), ask Vision, your skills. Not reachable from other
          devices.
        </p>
      </div>

      <h3>Vision as a client</h3>
      {error && <p className="error">{error}</p>}
      <div className="provider-grid">
        {status?.connectors.map((c) => (
          <div key={c.name} className={`card provider ${c.connected ? "ready" : "missing"}`}>
            <div className="row">
              <b>{c.name}</b>
              <span className="spacer" />
              <span className={`dot ${c.connected ? "ok" : c.error ? "bad" : "off"}`} />
              {c.connected ? "connected" : c.error ? "error" : "starts on first use"}
            </div>
            <p className="muted small">{c.description}</p>
            {c.error && <p className="error small">{c.error}</p>}
            {c.tools.length > 0 ? (
              <ul className="tool-list">
                {c.tools.map((t) => (
                  <li key={t.name}>
                    <code>{t.name}</code> <span className={`tier tier-${t.tier}`}>{TIER[t.tier]}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <button disabled={busy === c.name} onClick={() => connect(c.name)}>
                {busy === c.name ? "Connecting…" : "Connect now"}
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
