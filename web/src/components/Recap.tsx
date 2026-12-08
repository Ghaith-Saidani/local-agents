import { useCallback, useEffect, useState } from "react";
import { api, streamSkill, type ChatEvent, type RecapData, type RecapSuggestion } from "../api";
import Icon from "./Icon";
import Steps from "./Steps";

const DONE: Record<string, string> = { kept: "Kept", deleted: "Deleted", done: "Done", dismissed: "Dismissed" };

/** The weekly recap's extras: the eval trend chart and the suggestion buttons.
 *  The text itself is the Library item (shown below this). Nothing happens without a click. */
export default function RecapExtras({ id }: { id: string }) {
  const [data, setData] = useState<RecapData | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => setData(await api.recap(id)), [id]);
  useEffect(() => {
    load().catch((e) => setError(String(e)));
  }, [load]);

  if (error) return <div className="error"><Icon name="alert" /> {error}</div>;
  if (!data) return null;
  return (
    <div className="recap">
      {/* built in code from the saved scores (core/recap.py trend_svg), not from model text */}
      {data.chart && <div className="recap-chart" dangerouslySetInnerHTML={{ __html: data.chart }} />}
      {data.suggestions.map((s) => <Suggestion key={s.key} s={s} onDone={load} />)}
    </div>
  );
}

function Suggestion({ s, onDone }: { s: RecapSuggestion; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [error, setError] = useState("");

  const decide = async (action: "keep" | "delete" | "done" | "dismiss") => {
    setError("");
    try {
      await api.recapSuggestion(s.key, action);
      onDone();
    } catch (e) {
      setError(String(e));
    }
  };

  /** The normal skill flow: written, tested in Docker, saved only after your approval. */
  const writeSkill = async () => {
    setBusy(true);
    const seen: ChatEvent[] = [];
    try {
      await streamSkill({ request: s.data.request ?? "" }, (e) => {
        if (e.type === "error") setError(e.message);
        seen.push(e);
        setEvents([...seen]);
      });
      await decide("done");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const open = s.status === "new";
  return (
    <div className={`suggestion recap-suggestion ${open ? "" : "decided"}`}>
      <div className="grow">
        <Icon name={s.kind === "eval" ? "alert" : s.kind === "skill" ? "puzzle" : "bulb"} /> {s.text}
        {s.kind === "eval" && s.data.failed && s.data.failed.length > 0 && (
          <details>
            <summary className="small">Checks that now fail ({s.data.failed.length})</summary>
            <ul className="small">{s.data.failed.map((f) => <li key={f}>{f}</li>)}</ul>
          </details>
        )}
        {events.length > 0 && <Steps events={events} live={busy} />}
        {error && <div className="error"><Icon name="alert" /> {error}</div>}
      </div>
      {!open ? (
        <span className="chip">{DONE[s.status] ?? s.status}</span>
      ) : (
        <div className="row">
          {s.kind === "skill" && (
            <button className="btn primary" disabled={busy} onClick={writeSkill}>
              <Icon name="puzzle" /> {busy ? "Writing…" : "Write this tool"}
            </button>
          )}
          {s.kind === "lesson" && (
            <>
              <button className="btn primary" onClick={() => decide("keep")}><Icon name="check" /> Keep it</button>
              <button className="btn" onClick={() => confirm("Delete this lesson? Vision will stop using it.") && decide("delete")}>
                <Icon name="trash" /> Delete it
              </button>
            </>
          )}
          {s.kind === "eval" && (
            <button className="btn primary" onClick={() => decide("done")}><Icon name="check" /> Got it</button>
          )}
          {s.kind !== "eval" && !busy && (
            <button className="btn" onClick={() => decide("dismiss")}>Not now</button>
          )}
        </div>
      )}
    </div>
  );
}
