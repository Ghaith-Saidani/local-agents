import { useCallback, useEffect, useState } from "react";
import {
  api, streamStudy, type ChatEvent, type ReviewCard, type StudyAnswer, type StudyCard, type StudyLevel, type StudyTopic,
} from "../api";
import Icon from "../components/Icon";
import Steps from "../components/Steps";

const LEVELS: StudyLevel[] = ["beginner", "intermediate", "advanced"];
const BOX_DAYS = [1, 3, 7, 14, 30];

export default function StudyPage({ onChange }: { onChange?: () => void }) {
  const [topics, setTopics] = useState<StudyTopic[]>([]);
  const [due, setDue] = useState(0);
  const [topic, setTopic] = useState("");
  const [level, setLevel] = useState<StudyLevel>("intermediate");
  const [exam, setExam] = useState("");
  const [language, setLanguage] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [error, setError] = useState("");
  const [review, setReview] = useState<{ label: string; cards: ReviewCard[] } | null>(null);
  const [open, setOpen] = useState<Record<string, StudyCard[]>>({});

  const load = useCallback(async () => {
    const s = await api.study();
    setTopics(s.topics);
    setDue(s.due);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e)));
    const t = setInterval(() => load().catch(() => {}), 5000);
    return () => clearInterval(t);
  }, [load]);

  const build = async (body: Parameters<typeof streamStudy>[0]) => {
    setBusy(true);
    setError("");
    const seen: ChatEvent[] = [];
    setEvents([]);
    try {
      await streamStudy(body, (e) => {
        if (e.type === "error") setError(e.message);
        if (e.type === "study_topic") load();
        seen.push(e);
        setEvents([...seen]);
      });
      setTopic("");
      setExam("");
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
      load();
    }
  };

  const make = () => {
    if (topic.trim().length < 2 || busy) return;
    build({ topic: topic.trim(), level, exam_date: exam || undefined, language });
  };

  const startReview = async (t?: StudyTopic) => {
    let cards = await api.review(t?.id);
    if (!cards.length && t) cards = await api.review(t.id, true); // nothing due: practise ahead
    setReview({ label: t ? t.name : "all topics", cards });
  };

  const toggleCards = async (t: StudyTopic) => {
    if (open[t.id]) {
      const { [t.id]: _, ...rest } = open;
      setOpen(rest);
      return;
    }
    setOpen({ ...open, [t.id]: await api.studyCards(t.id) });
  };

  const removeCard = async (t: StudyTopic, c: StudyCard) => {
    await api.badCard(c.id);
    setOpen({ ...open, [t.id]: open[t.id].filter((x) => x.id !== c.id) });
    load();
  };

  if (review)
    return (
      <div className="page">
        <Review label={review.label} cards={review.cards}
          onClose={() => { setReview(null); load(); onChange?.(); }} />
      </div>
    );

  return (
    <div className="page">
      <h2>Study</h2>
      <p className="muted">
        Name a topic: Vision researches it on the web, writes question cards from the sources (each one checked against
        its passage), and brings every card back just before you would forget it. Also in the chat or by voice:
        “quiz me on …”.
      </p>
      {error && <div className="error"><Icon name="alert" /> {error}</div>}

      <div className="card study-form">
        <input value={topic} disabled={busy} placeholder="A topic to learn, e.g. “Docker networking”"
          onChange={(e) => setTopic(e.target.value)} onKeyDown={(e) => e.key === "Enter" && make()} />
        <div className="row wrap">
          <select value={level} disabled={busy} onChange={(e) => setLevel(e.target.value as StudyLevel)}>
            {LEVELS.map((l) => <option key={l} value={l}>{l}</option>)}
          </select>
          <label className="muted small row" title="Optional: cards come back more often before it">
            Exam <input type="date" value={exam} disabled={busy} onChange={(e) => setExam(e.target.value)} />
          </label>
          <select value={language} disabled={busy} onChange={(e) => setLanguage(e.target.value)} title="Language of the cards">
            <option value="auto">Cards: language of the topic</option>
            <option value="en">Cards in English</option>
            <option value="fr">Cartes en français</option>
          </select>
          <span className="spacer" />
          <button className="btn primary" disabled={busy || topic.trim().length < 2} onClick={make}>
            {busy ? "Making cards…" : "Make cards"} <span className="muted small">~5 min</span>
          </button>
        </div>
        {events.length > 0 && <Steps events={events} live={busy} />}
      </div>

      <div className="card row study-due">
        <Icon name="clock" />
        <b className="grow">{due ? `${due} card${due > 1 ? "s" : ""} due today` : "No cards due today"}</b>
        <button className="btn primary" disabled={!due} onClick={() => startReview()}>Review all</button>
      </div>

      <h3>Topics</h3>
      {topics.length === 0 && <p className="muted">No topics yet.</p>}
      <div className="memory-list">
        {topics.map((t) => (
          <div key={t.id} className="card study-topic">
            <div className="row wrap">
              <b className="grow">{t.name}</b>
              <span className={`chip st-${t.status}`}>
                {t.running || t.status === "building" ? <span className="pulse">making cards…</span> : t.status}
              </span>
              <span className="muted small">{t.level} · {t.cards} cards · <b>{t.due} due</b></span>
              <label className="muted small row" title="Exam date: cards come back more often before it">
                Exam <input type="date" value={t.exam_date ?? ""}
                  onChange={async (e) => { await api.setExamDate(t.id, e.target.value); load(); }} />
              </label>
            </div>
            {t.note && <div className="muted small">{t.note}</div>}
            <div className="row wrap">
              <button className="btn primary" disabled={!t.cards} onClick={() => startReview(t)}>
                <Icon name="play" /> {t.due ? "Review" : "Practise"}
              </button>
              <button className="btn" disabled={!t.cards} onClick={() => toggleCards(t)}>
                <Icon name={open[t.id] ? "chevronDown" : "chevronRight"} /> Cards
              </button>
              {t.status === "failed" && !t.running && (
                <button className="btn" disabled={busy} onClick={() => build({ rebuild: t.id })}>
                  <Icon name="refresh" /> Make cards again
                </button>
              )}
              <span className="spacer" />
              <button className="icon-btn" title="Delete this topic and its cards" onClick={async () => {
                if (confirm(`Delete "${t.name}" and its ${t.cards} cards? The report stays in the Library.`)) {
                  await api.deleteTopic(t.id);
                  load();
                }
              }}><Icon name="trash" /></button>
            </div>
            {open[t.id] && (
              <ol className="study-cards">
                {open[t.id].map((c) => (
                  <li key={c.id}>
                    <div><b>{c.question}</b> <span className="kind">{c.type === "mcq" ? "choice" : "open"}</span></div>
                    <div>{c.answer}</div>
                    <div className="muted small">
                      box {c.box} ({BOX_DAYS[c.box - 1]} d) · due {c.due} ·{" "}
                      <a href={c.source_url} target="_blank" rel="noopener noreferrer">{c.source_title}</a>
                      {" · "}<button className="link" onClick={() => removeCard(t, c)}>bad card</button>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/** One review session: a card at a time. Multiple choice is graded on the server; open
 * questions show the answer and its source, then you grade yourself. */
function Review({ label, cards, onClose }: { label: string; cards: ReviewCard[]; onClose: () => void }) {
  const [i, setI] = useState(0);
  const [shown, setShown] = useState<StudyAnswer | null>(null);
  const [picked, setPicked] = useState("");
  const [typed, setTyped] = useState("");
  const [right, setRight] = useState(0);
  const card = cards[i];

  const next = (gotIt: boolean) => {
    if (gotIt) setRight((r) => r + 1);
    setShown(null);
    setPicked("");
    setTyped("");
    setI((n) => n + 1);
  };

  const pick = async (choice: string) => {
    setPicked(choice);
    setShown(await api.answerCard(card.id, choice));
  };

  return (
    <>
      <div className="row">
        <h2 className="grow">Review · {label}</h2>
        <button className="btn" onClick={onClose}><Icon name="x" /> Close</button>
      </div>
      {!card ? (
        <div className="card">
          <h3>{cards.length ? "Done!" : "Nothing to review"}</h3>
          {cards.length > 0 && <p>{right} of {cards.length} right. Missed cards come back tomorrow.</p>}
          <button className="btn primary" onClick={onClose}>Back to topics</button>
        </div>
      ) : (
        <div className="card study-card">
          <div className="muted small">
            Card {i + 1} of {cards.length} · {card.topic} · box {card.box}
          </div>
          <h3>{card.question}</h3>
          {card.type === "mcq" ? (
            <div className="study-choices">
              {card.choices.map((c, k) => {
                const state = shown ? (c === shown.answer ? "right" : c === picked ? "wrong" : "") : "";
                return (
                  <button key={c} className={`btn choice ${state}`} disabled={!!shown} onClick={() => pick(c)}>
                    <b>{"ABCD"[k]}</b> {c}
                  </button>
                );
              })}
            </div>
          ) : (
            !shown && (
              <>
                <textarea rows={2} value={typed} placeholder="Your answer (optional: say it in your head)"
                  onChange={(e) => setTyped(e.target.value)} />
                <button className="btn primary" onClick={async () => setShown(await api.revealCard(card.id))}>
                  Show answer
                </button>
              </>
            )
          )}
          {shown && (
            <div className="study-answer">
              {shown.correct !== undefined && (
                <div className={shown.correct ? "ok-text" : "error-text"}>
                  <Icon name={shown.correct ? "checkCircle" : "xCircle"} /> {shown.correct ? "Right!" : "Not quite."}
                </div>
              )}
              {card.type === "open" && <div className="study-answer-text">{shown.answer}</div>}
              <blockquote className="evidence">“{shown.evidence}”</blockquote>
              <div className="small">
                Source: <a href={shown.source_url} target="_blank" rel="noopener noreferrer">{shown.source_title}</a>
              </div>
            </div>
          )}
          <div className="row wrap">
            {shown && card.type === "open" && (
              <>
                <span className="muted">Did you get it?</span>
                <button className="btn primary" onClick={async () => { await api.gradeCard(card.id, "yes"); next(true); }}>Yes</button>
                <button className="btn" onClick={async () => { await api.gradeCard(card.id, "almost"); next(false); }}>Almost</button>
                <button className="btn" onClick={async () => { await api.gradeCard(card.id, "no"); next(false); }}>No</button>
              </>
            )}
            {shown && card.type === "mcq" && (
              <button className="btn primary" onClick={() => next(!!shown.correct)}>Next</button>
            )}
            <span className="spacer" />
            <button className="btn danger" title="This card is wrong or useless: remove it"
              onClick={async () => { await api.badCard(card.id); next(false); }}>
              <Icon name="flag" /> Bad card
            </button>
          </div>
        </div>
      )}
    </>
  );
}
