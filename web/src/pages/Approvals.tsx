import { useCallback, useEffect, useState } from "react";
import { api, type Approval } from "../api";
import { ArgsView } from "../components/Steps";
import Icon from "../components/Icon";

const TIER: Record<number, string> = {
  0: "read",
  1: "workspace write",
  2: "changes your things",
  3: "irreversible / outward",
};

export default function ApprovalsPage() {
  const [items, setItems] = useState<Approval[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => setItems(await api.approvals()), []);

  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [load]);

  const decide = async (id: string, ok: boolean) => {
    try {
      await api.decide(id, ok);
      setError("");
    } catch (e) {
      setError(String(e).replace("Error: ", ""));
    }
    load();
  };

  const pending = items.filter((a) => a.status === "pending");
  const history = items.filter((a) => a.status !== "pending");

  return (
    <div className="page">
      <h2>Approvals</h2>
      <p className="muted">
        Agents ask here before risky actions (tier 2+). Unanswered requests are denied automatically after 5 minutes (longer for ones nobody waits on live, like posting a review).
      </p>
      {error && <div className="error"><Icon name="alert" /> {error}</div>}

      <h3>Waiting for you</h3>
      {pending.length === 0 && <p className="muted">Nothing to approve.</p>}
      {pending.map((a) => (
        <div key={a.id} className="card approval pending">
          <div>
            <b>{a.agent}</b> wants to run <code>{a.tool}</code>{" "}
            <span className={`tier tier-${a.tier}`}>tier {a.tier} · {TIER[a.tier]}</span>
            <ArgsView args={a.args} />
            <span className="muted small">{a.created_at}</span>
          </div>
          <div className="row">
            <button className="btn danger" onClick={() => decide(a.id, false)}>Deny</button>
            <button className="btn primary" onClick={() => decide(a.id, true)}>Approve</button>
          </div>
        </div>
      ))}

      <h3>History</h3>
      <table className="table">
        <thead>
          <tr><th>When</th><th>Agent</th><th>Action</th><th>Tier</th><th>Decision</th></tr>
        </thead>
        <tbody>
          {history.map((a) => (
            <tr key={a.id}>
              <td>{a.created_at}</td>
              <td>{a.agent}</td>
              <td><code>{a.tool}</code> <span className="muted small">{JSON.stringify(a.args).slice(0, 300)}</span></td>
              <td>{a.tier}</td>
              <td className={`status-${a.status}`}>{a.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
