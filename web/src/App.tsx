import { useEffect, useState } from "react";
import { api, type Health } from "./api";
import ChatPage from "./pages/Chat";
import MemoryPage from "./pages/Memory";
import ApprovalsPage from "./pages/Approvals";
import UsagePage from "./pages/Usage";

type Page = "chat" | "memory" | "approvals" | "usage";

const NAV: { id: Page; label: string; icon: string }[] = [
  { id: "chat", label: "Chat", icon: "💬" },
  { id: "memory", label: "Memory", icon: "🧠" },
  { id: "approvals", label: "Approvals", icon: "🛡️" },
  { id: "usage", label: "Models", icon: "📊" },
];

export default function App() {
  const [page, setPage] = useState<Page>("chat");
  const [health, setHealth] = useState<Health | null>(null);
  const [online, setOnline] = useState(true);
  const [pending, setPending] = useState(0);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const [h, a] = await Promise.all([api.health(), api.approvals("pending")]);
        if (!alive) return;
        setHealth(h);
        setPending(a.length);
        setOnline(true);
      } catch {
        if (alive) setOnline(false);
      }
    };
    tick();
    const t = setInterval(tick, 4000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  const cloudCount = health?.providers.filter((p) => !p.local && p.available).length ?? 0;

  return (
    <div className="app">
      <nav className="nav">
        <div className="brand">
          <span className="logo">◉</span> Vision
        </div>
        {NAV.map((n) => (
          <button key={n.id} className={`nav-item ${page === n.id ? "active" : ""}`} onClick={() => setPage(n.id)}>
            <span>{n.icon}</span> {n.label}
            {n.id === "approvals" && pending > 0 && <span className="badge">{pending}</span>}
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
        {page === "memory" && <MemoryPage />}
        {page === "approvals" && <ApprovalsPage />}
        {page === "usage" && <UsagePage />}
      </main>
    </div>
  );
}
