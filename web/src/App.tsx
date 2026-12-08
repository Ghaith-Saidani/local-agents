import { useCallback, useEffect, useState } from "react";
import { api, type Health } from "./api";
import Icon, { type IconName } from "./components/Icon";
import Logo from "./components/Logo";
import ApprovalsPage from "./pages/Approvals";
import ChatPage from "./pages/Chat";
import CodePage from "./pages/Code";
import ConnectionsPage from "./pages/Connections";
import LearnPage from "./pages/Learn";
import LibraryPage from "./pages/Library";
import MemoryPage from "./pages/Memory";
import NewsPage from "./pages/News";
import ReviewsPage from "./pages/Reviews";
import StudyPage from "./pages/Study";
import TodayPage from "./pages/Today";
import UsagePage from "./pages/Usage";

type Page = "today" | "chat" | "study" | "code" | "library" | "news" | "memory" | "learn" | "approvals" | "usage" | "connections" | "reviews";

const NAV: { id: Page; label: string; icon: IconName }[] = [
  { id: "today", label: "Today", icon: "sun" },
  { id: "chat", label: "Chat", icon: "chat" },
  { id: "study", label: "Study", icon: "cards" },
  { id: "code", label: "Code", icon: "code" },
  { id: "reviews", label: "Reviews", icon: "merge" },
  { id: "library", label: "Library", icon: "library" },
  { id: "news", label: "News", icon: "news" },
  { id: "memory", label: "Memory", icon: "memory" },
  { id: "learn", label: "Learn", icon: "learn" },
  { id: "approvals", label: "Approvals", icon: "shield" },
  { id: "usage", label: "Models", icon: "chip" },
  { id: "connections", label: "Connections", icon: "plug" },
];
/** On the phone, the bottom bar shows the first pages; the others are under "More". */
const PHONE_BAR = 5;

export default function App() {
  const [page, setPage] = useState<Page>("today");
  const [health, setHealth] = useState<Health | null>(null);
  const [online, setOnline] = useState(true);
  const [pending, setPending] = useState(0);
  const [unread, setUnread] = useState(0);
  const [notices, setNotices] = useState(0);
  const [studyDue, setStudyDue] = useState(0);
  const [more, setMore] = useState(false);

  const tick = useCallback(async () => {
    try {
      const [h, a, w, t, s] = await Promise.all([
        api.health(), api.approvals("pending"), api.watches(), api.today(), api.study(),
      ]);
      setStudyDue(s.due);
      setHealth(h);
      setPending(a.length);
      setUnread(w.unread);
      setNotices(t.unread);
      setOnline(true);
    } catch {
      setOnline(false);
    }
  }, []);

  useEffect(() => {
    tick();
    const t = setInterval(tick, 4000);
    return () => clearInterval(t);
  }, [tick]);

  const cloudCount = health?.providers.filter((p) => !p.local && p.available).length ?? 0;
  const badge: Partial<Record<Page, number>> = {
    approvals: pending, news: unread, today: notices, study: studyDue,
  };
  const moreBadge = NAV.slice(PHONE_BAR).reduce((n, p) => n + (badge[p.id] ?? 0), 0);
  const moreActive = NAV.slice(PHONE_BAR).some((p) => p.id === page);
  const go = (p: Page) => {
    setPage(p);
    setMore(false);
  };

  return (
    <div className="app">
      <nav className="nav">
        <div className="brand">
          <Logo /> VISION
        </div>
        {NAV.map((n, i) => (
          <button key={n.id} className={`nav-item ${page === n.id ? "active" : ""} ${i >= PHONE_BAR ? "in-more" : ""}`}
            onClick={() => go(n.id)}>
            <Icon name={n.icon} /> {n.label}
            {!!badge[n.id] && <span className="badge">{badge[n.id]}</span>}
          </button>
        ))}
        <button className={`nav-item more-btn ${moreActive ? "active" : ""}`} onClick={() => setMore((m) => !m)}>
          <Icon name="more" /> More
          {!!moreBadge && <span className="badge">{moreBadge}</span>}
        </button>
        <div className="nav-status">
          <div>
            <span className={`dot ${online && health?.ollama ? "ok" : "bad"}`} />
            {!online ? "Server offline" : health?.ollama ? "Local models ready" : "Ollama not running"}
          </div>
          <div>
            <span className={`dot ${cloudCount ? "ok" : "off"}`} />
            {cloudCount ? `${cloudCount} free cloud provider${cloudCount > 1 ? "s" : ""}` : "Cloud: no keys"}
          </div>
        </div>
      </nav>
      {more && (
        <div className="more-sheet" onClick={() => setMore(false)}>
          <div className="more-panel" onClick={(e) => e.stopPropagation()}>
            {NAV.slice(PHONE_BAR).map((n) => (
              <button key={n.id} className={`more-item ${page === n.id ? "active" : ""}`} onClick={() => go(n.id)}>
                <Icon name={n.icon} /> {n.label}
                {!!badge[n.id] && <span className="badge">{badge[n.id]}</span>}
              </button>
            ))}
          </div>
        </div>
      )}
      <main className="main">
        {page === "chat" && <ChatPage user={health?.user ?? ""} cloudReady={cloudCount > 0} />}
        {page === "today" && <TodayPage onChange={tick} />}
        {page === "code" && <CodePage cloudReady={cloudCount > 0} />}
        {page === "reviews" && <ReviewsPage />}
        {page === "library" && <LibraryPage cloudReady={cloudCount > 0} />}
        {page === "news" && <NewsPage onRead={tick} />}
        {page === "study" && <StudyPage onChange={tick} />}
        {page === "memory" && <MemoryPage />}
        {page === "learn" && <LearnPage cloudReady={cloudCount > 0} />}
        {page === "approvals" && <ApprovalsPage />}
        {page === "usage" && <UsagePage />}
        {page === "connections" && <ConnectionsPage />}
      </main>
    </div>
  );
}
