import { useCallback, useEffect, useState } from "react";
import { api, type Health } from "./api";
import ApprovalsPage from "./pages/Approvals";
import ChatPage from "./pages/Chat";
import CodePage from "./pages/Code";
import ConnectionsPage from "./pages/Connections";
import LearnPage from "./pages/Learn";
import LibraryPage from "./pages/Library";
import MemoryPage from "./pages/Memory";
import NewsPage from "./pages/News";
import TodayPage from "./pages/Today";
import UsagePage from "./pages/Usage";

type Page = "today" | "chat" | "code" | "library" | "news" | "memory" | "learn" | "approvals" | "usage" | "connections";

const NAV: { id: Page; label: string; icon: string }[] = [
  { id: "today", label: "Today", icon: "☀" },
  { id: "chat", label: "Chat", icon: "💬" },
  { id: "code", label: "Code", icon: "🛠" },
  { id: "library", label: "Library", icon: "📚" },
  { id: "news", label: "News", icon: "📰" },
  { id: "memory", label: "Memory", icon: "🧠" },
  { id: "learn", label: "Learn", icon: "🎓" },
  { id: "approvals", label: "Approvals", icon: "🛡️" },
  { id: "usage", label: "Models", icon: "📊" },
  { id: "connections", label: "Connections", icon: "🔌" },
];

export default function App() {
  const [page, setPage] = useState<Page>("today");
  const [health, setHealth] = useState<Health | null>(null);
  const [online, setOnline] = useState(true);
  const [pending, setPending] = useState(0);
  const [unread, setUnread] = useState(0);
  const [notices, setNotices] = useState(0);

  const tick = useCallback(async () => {
    try {
      const [h, a, w, t] = await Promise.all([
        api.health(), api.approvals("pending"), api.watches(), api.today(),
      ]);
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
  const badge: Partial<Record<Page, number>> = { approvals: pending, news: unread, today: notices };

  return (
    <div className="app">
      <nav className="nav">
        <div className="brand">
          <span className="logo">◉</span> Vision
        </div>
        {NAV.map((n) => (
          <button key={n.id} className={`nav-item ${page === n.id ? "active" : ""}`} onClick={() => setPage(n.id)}>
            <span>{n.icon}</span> {n.label}
            {!!badge[n.id] && <span className="badge">{badge[n.id]}</span>}
          </button>
        ))}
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
      <main className="main">
        {page === "chat" && <ChatPage user={health?.user ?? ""} cloudReady={cloudCount > 0} />}
        {page === "today" && <TodayPage onChange={tick} />}
        {page === "code" && <CodePage cloudReady={cloudCount > 0} />}
        {page === "library" && <LibraryPage cloudReady={cloudCount > 0} />}
        {page === "news" && <NewsPage onRead={tick} />}
        {page === "memory" && <MemoryPage />}
        {page === "learn" && <LearnPage cloudReady={cloudCount > 0} />}
        {page === "approvals" && <ApprovalsPage />}
        {page === "usage" && <UsagePage />}
        {page === "connections" && <ConnectionsPage />}
      </main>
    </div>
  );
}
