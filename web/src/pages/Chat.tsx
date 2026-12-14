import { useCallback, useEffect, useRef, useState } from "react";
import { api, streamChat, type BuildStatus, type ChatEvent, type Conversation, type Message, type ModelMode } from "../api";
import Mic, { speak } from "../components/Mic";
import RichText, { sourcesFromText } from "../components/RichText";
import Steps from "../components/Steps";
import Icon from "../components/Icon";
import Logo from "../components/Logo";

interface Props {
  user: string;
  cloudReady: boolean;
}

export default function ChatPage({ user, cloudReady }: Props) {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [current, setCurrent] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [liveEvents, setLiveEvents] = useState<ChatEvent[]>([]);
  const [stepsByMessage, setStepsByMessage] = useState<Record<string, ChatEvent[]>>({});
  const [newMode, setNewMode] = useState<ModelMode>("auto");
  const [error, setError] = useState("");
  const [waiting, setWaiting] = useState(false); // stream lost, answer still coming
  const [showList, setShowList] = useState(false); // phone: the conversation list replaces the chat
  const list = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true); // follow new messages only while the user is at the bottom

  const loadConvs = useCallback(async () => setConvs(await api.conversations()), []);

  useEffect(() => {
    loadConvs().catch(() => {});
  }, [loadConvs]);

  useEffect(() => {
    const el = list.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages, liveEvents, error, waiting]);

  const onScroll = () => {
    const el = list.current;
    if (el) atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const open = async (c: Conversation | null) => {
    if (busy) return;
    atBottom.current = true;
    setShowList(false);
    setCurrent(c);
    setLiveEvents([]);
    setError("");
    setMessages(c ? await api.messages(c.id) : []);
  };

  /** Send the typed text, or a spoken one (then the answer is spoken back too). */
  const send = async (spoken?: { text: string; lang?: string }) => {
    const text = (spoken?.text ?? input).trim();
    if (!text || busy) return;
    setInput("");
    atBottom.current = true;
    setBusy(true);
    setError("");
    setLiveEvents([]);
    const tempUser: Message = {
      id: "pending-user", conversation_id: current?.id ?? "", role: "user", content: text,
      meta: {}, created_at: "", rating: null, correction: null,
    };
    setMessages((m) => [...m, tempUser]);
    const events: ChatEvent[] = [];
    let cid = current?.id;
    let answerId: string | null = null; // steps (incl. memories saved after it) belong to this answer
    try {
      await streamChat(
        { message: text, conversation_id: current?.id, model_mode: current ? undefined : newMode },
        (e) => {
          if (e.type === "conversation") {
            cid = e.id;
            return;
          }
          if (e.type === "error") setError(e.message);
          events.push(e);
          setLiveEvents([...events]);
          if (e.type === "answer") {
            answerId = e.message_id;
            if (spoken?.lang) speak(e.content, spoken.lang).catch(() => {});
            setMessages((m) => [
              ...m,
              {
                id: e.message_id, conversation_id: cid ?? "", role: "assistant", content: e.content,
                meta: { models: e.models, choices: e.choices, building: e.building }, created_at: "", rating: null, correction: null,
              },
            ]);
          }
          if (answerId) {
            const id = answerId;
            setStepsByMessage((s) => ({ ...s, [id]: [...events] }));
          }
        },
      );
    } catch (err) {
      // A phone cuts the stream when the app goes to the background, but the PC keeps
      // working and saves the answer: wait for it instead of giving up.
      if (cid && !answerId) {
        setWaiting(true);
        const before = messages.filter((m) => !m.id.startsWith("pending")).length;
        if (!(await waitForAnswer(cid, before))) setError("No answer yet. Open this conversation again later.");
      } else if (!cid) {
        setError(`Could not reach Vision (${err}). Is the phone connected to the PC (Tailscale)?`);
      } else {
        setError(String(err));
      }
    } finally {
      setBusy(false);
      setWaiting(false);
      setLiveEvents([]);
      if (cid) {
        const list = await api.conversations();
        setConvs(list);
        const conv = list.find((c) => c.id === cid) ?? null;
        setCurrent(conv);
        setMessages(await api.messages(cid));
      }
    }
  };

  const changeMode = async (model_mode: ModelMode) => {
    if (!current) {
      setNewMode(model_mode);
      return;
    }
    const c = await api.patchConversation(current.id, { model_mode });
    setCurrent(c);
    setConvs((cs) => cs.map((x) => (x.id === c.id ? c : x)));
  };

  const remove = async (c: Conversation) => {
    if (!confirm(`Delete conversation "${c.title}"? This cannot be undone.`)) return;
    await api.deleteConversation(c.id);
    if (current?.id === c.id) open(null);
    loadConvs();
  };

  const mode: ModelMode = current ? current.model_mode : newMode;
  const answered = liveEvents.some((e) => e.type === "answer");

  return (
    <div className={`chat-layout ${showList ? "list-open" : ""}`}>
      <aside className="conv-list">
        <button className="btn mobile-only" onClick={() => setShowList(false)}>
          <Icon name="chevronLeft" /> Back to the chat
        </button>
        <button className="btn primary full" onClick={() => open(null)} disabled={busy}>
          <Icon name="plus" /> New conversation
        </button>
        {convs.map((c) => (
          <div key={c.id} className={`conv ${current?.id === c.id ? "active" : ""}`} onClick={() => open(c)}>
            <span className="conv-title">
              {c.model_mode === "cloud" && <span title="Cloud allowed"><Icon name="cloud" /> </span>}
              {c.title}
            </span>
            <button className="icon-btn" title="Delete" onClick={(e) => { e.stopPropagation(); remove(c); }}>
              <Icon name="x" />
            </button>
          </div>
        ))}
      </aside>

      <section className="chat">
        <header className="chat-header">
          <button className="btn mobile-only" title="Conversations" onClick={() => setShowList(true)} disabled={busy}>
            <Icon name="clock" />
          </button>
          <button className="btn mobile-only" title="New conversation" onClick={() => open(null)} disabled={busy}><Icon name="plus" /></button>
          <h2 className="grow">{current?.title ?? "New conversation"}</h2>
          <label className={`cloud-toggle ${mode !== "local" ? "on" : ""}`} title={
            cloudReady
              ? "Auto: personal or easy messages stay on this PC; others go to the best free cloud model. " +
                "Local: always this PC. Cloud: free cloud models allowed. Personal memories are never sent."
              : "Add API keys to .env to enable free cloud models."
          }>
            <Icon name="cloud" />
            <select value={mode} onChange={(e) => changeMode(e.target.value as ModelMode)} disabled={busy}>
              <option value="auto">Auto</option>
              <option value="local">Local</option>
              <option value="cloud">Cloud</option>
            </select>
            {mode !== "local" && !cloudReady && <span className="muted"> (no keys - local only)</span>}
          </label>
        </header>

        <div className="messages" ref={list} onScroll={onScroll}>
          {messages.length === 0 && !busy && (
            <div className="empty">
              <Logo className="big" />
              <p>Hi{user ? ` ${user}` : ""}, I'm Vision. Ask me anything, tell me about yourself, or give me a file task.</p>
              <p className="muted">Everything runs on your PC. I remember what matters and learn from your ratings.</p>
            </div>
          )}
          {messages.map((m, i) => (
            <MessageView key={m.id} m={m} steps={stepsByMessage[m.id]} busy={busy}
              last={i === messages.length - 1} onSuggestion={(idea) => send({ text: idea })}
              onBuilt={async () => setMessages(await api.messages(m.conversation_id))} />
          ))}
          {busy && !answered && (
            <div className="msg assistant">
              <div className="bubble live">
                <Steps events={liveEvents} live />
                {waiting && <div className="muted small">Connection lost - Vision is still working on your answer…</div>}
              </div>
            </div>
          )}
          {error && <div className="error"><Icon name="alert" /> {error}</div>}
        </div>

        <footer className="composer">
          <textarea
            value={input}
            placeholder={busy ? "Vision is working…" : "Message Vision (Enter to send, Shift+Enter for a new line)"}
            onChange={(e) => setInput(e.target.value)}
            onFocus={() => api.warm().catch(() => {})}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
            rows={2}
            disabled={busy}
          />
          <Mic disabled={busy} onText={(text, lang) => send({ text, lang })} />
          <button className="btn primary" onClick={() => send()} disabled={busy || !input.trim()}>
            {busy ? "…" : "Send"}
          </button>
        </footer>
      </section>
    </div>
  );
}

/** Check the saved conversation until the answer appears (the user message and the answer
 * come after the `before` messages already there). Checks every few seconds, and at once
 * when the page becomes visible again. Gives up after 10 minutes. */
async function waitForAnswer(cid: string, before: number): Promise<boolean> {
  const deadline = Date.now() + 10 * 60_000;
  for (;;) {
    try {
      const msgs = await api.messages(cid);
      if (msgs.length >= before + 2 && msgs[msgs.length - 1].role === "assistant") return true;
    } catch {
      /* still offline: try again */
    }
    if (Date.now() > deadline) return false;
    await new Promise<void>((resolve) => {
      const done = () => {
        clearTimeout(timer);
        document.removeEventListener("visibilitychange", onShow);
        resolve();
      };
      const onShow = () => document.visibilityState === "visible" && done();
      const timer = setTimeout(done, 3000);
      document.addEventListener("visibilitychange", onShow);
    });
  }
}

function MessageView({ m, steps, busy, last, onSuggestion, onBuilt }: {
  m: Message;
  steps?: ChatEvent[];
  busy: boolean;
  last: boolean; // answer buttons work only on the latest message
  onSuggestion: (text: string) => void;
  onBuilt: () => void; // a build shown here ended: load its result message
}) {
  const suggestion = steps?.find((e) => e.type === "skill_suggestion");
  const [rating, setRating] = useState<number | null>(m.rating);
  const [correcting, setCorrecting] = useState(false);
  const [correction, setCorrection] = useState("");
  const [note, setNote] = useState(m.correction ? `Your correction: ${m.correction}` : "");

  const rate = async (r: 1 | -1, text?: string) => {
    try {
      const res = await api.feedback(m.id, r, text);
      setRating(r);
      setCorrecting(false);
      setNote(res.lesson ? `Learned: ${res.lesson.content}` : r === 1 ? "Thanks!" : "Noted.");
    } catch (e) {
      setNote(`Could not save feedback: ${e}`);
    }
  };

  if (m.role === "user") {
    return (
      <div className="msg user">
        <div className="bubble">
          {m.content}
          {typeof m.meta.screen === "object" && (
            <details className="screen-text">
              <summary className="muted small">Screen text{m.meta.screen.title ? ` · ${m.meta.screen.title}` : ""}</summary>
              <pre>{m.meta.screen.text}</pre>
            </details>
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="msg assistant">
      <div className="bubble">
        {steps && <Steps events={steps} />}
        <div className="content">
          <RichText text={m.content} sources={sourcesFromText(m.content)} />
        </div>
        {last && m.meta.building && <BuildProgress cid={m.conversation_id} onDone={onBuilt} />}
        {last && m.meta.choices && m.meta.choices.length > 0 && (
          <div className="choices">
            {m.meta.choices.map((c) => (
              <button key={c} className="btn" disabled={busy} onClick={() => onSuggestion(c)}>{c}</button>
            ))}
          </div>
        )}
        <div className="msg-footer">
          {m.meta.models && m.meta.models.length > 0 && <span className="muted small">{m.meta.models.join(", ")}</span>}
          <span className="spacer" />
          <button className={`icon-btn ${rating === 1 ? "chosen" : ""}`} title="Good answer" onClick={() => rate(1)}>
            <Icon name="thumbUp" />
          </button>
          <button className={`icon-btn ${rating === -1 ? "chosen" : ""}`} title="Bad answer - teach Vision"
            onClick={() => setCorrecting((v) => !v)}>
            <Icon name="thumbDown" />
          </button>
        </div>
        {correcting && (
          <div className="correction">
            <textarea value={correction} rows={2} placeholder="What should Vision have done? (it will learn a lesson from this)"
              onChange={(e) => setCorrection(e.target.value)} />
            <div className="row">
              <button className="btn" onClick={() => rate(-1)}><Icon name="thumbDown" /> Just rate it</button>
              <button className="btn primary" disabled={!correction.trim()} onClick={() => rate(-1, correction)}>
                Teach Vision
              </button>
            </div>
          </div>
        )}
        {note && <div className="note">{note}</div>}
        {suggestion?.type === "skill_suggestion" && (
          <div className="suggestion">
            <span>
              <Icon name="bulb" /> You've asked for this kind of thing several times. A small tool could do it:
              <br />
              <i>{suggestion.idea}</i>
            </span>
            <button className="btn primary" disabled={busy} onClick={() => onSuggestion(suggestion.idea)}>
              <Icon name="puzzle" /> Write this tool
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

/** A new project being built (Phase 18): its steps live, until the result arrives. */
function BuildProgress({ cid, onDone }: { cid: string; onDone: () => void }) {
  const [status, setStatus] = useState<BuildStatus | null>(null);
  const [now, setNow] = useState(Date.now() / 1000);
  const done = useRef(onDone); // a new function each render: keep the polling going
  done.current = onDone;

  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const s = await api.buildStatus(cid);
        if (stop) return;
        setStatus(s);
        setNow(Date.now() / 1000);
        if (!s.building) {
          done.current();
          return;
        }
      } catch {
        /* offline for a moment: try again */
      }
      if (!stop) setTimeout(tick, 2000);
    };
    tick();
    return () => {
      stop = true;
    };
  }, [cid]);

  if (!status?.building) return null;
  const steps = status.steps ?? [];
  const elapsed = Math.max(0, Math.round(now - (status.started ?? now)));
  return (
    <div className="build-progress">
      <div className="build-head">
        <span className="spinner" /> Building <b>{status.name}</b>
        <span className="muted small"> · {Math.floor(elapsed / 60)}:{String(elapsed % 60).padStart(2, "0")}</span>
      </div>
      <ol>
        {steps.map((s, i) => (
          <li key={i} className={i === steps.length - 1 ? "current" : "done"}>
            {i === steps.length - 1 ? <span className="spinner small" /> : <Icon name="check" />} {s.step}
          </li>
        ))}
        {steps.length === 0 && <li className="current"><span className="spinner small" /> starting…</li>}
      </ol>
    </div>
  );
}
