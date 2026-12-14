"""Vision's long-term storage. Everything stays on this PC.

Everything lives in one SQLite file (memory/vision.db): conversations,
messages, memories, feedback, approvals and model usage. Each memory also
stores its embedding vector, so relevant memories are found by meaning
(cosine similarity with NumPy), not just keywords.

Memory kinds:
  profile  - stable facts about the user        ("Prefers French for chat")
  episode  - notable things done or decided     ("2026-11-30: set up Vision")
  lesson   - rules learned from feedback         ("Use Remove-Item, not rm")
  skill    - saved procedures (used from phase 6)
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Literal, get_args

import numpy as np

from .db import SQLiteStore, new_id, now_str

Kind = Literal["profile", "episode", "lesson", "skill"]
KINDS: tuple[str, ...] = get_args(Kind)

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, allow_cloud INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT NOT NULL, meta TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, content TEXT NOT NULL, source TEXT,
    pinned INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    embedding BLOB);
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY, message_id TEXT NOT NULL, rating INTEGER NOT NULL,
    correction TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY, conversation_id TEXT, agent TEXT, tool TEXT NOT NULL,
    args TEXT NOT NULL, tier INTEGER NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, decided_at TEXT);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT, model TEXT, profile TEXT,
    tokens_in INTEGER, tokens_out INTEGER, seconds REAL, ok INTEGER, error TEXT,
    created_at TEXT NOT NULL);
"""

MEMORY_COLS = "id, kind, content, source, pinned, created_at, updated_at"


def _ollama_embedder() -> Callable[[list[str]], list[list[float]]]:
    import ollama

    from .config import load_config

    cfg = load_config()
    client = ollama.Client(host=cfg["ollama"]["host"], timeout=cfg["ollama"]["timeout_seconds"])
    model = cfg["models"]["embedding"]
    # The embedding model is small: on the CPU it is as fast as on this GPU (~60 ms per
    # query) and leaves all GPU memory to the chat model, which makes chat much faster.
    options = {"num_gpu": 0} if cfg["models"].get("embed_on_cpu", True) else None
    keep = cfg["ollama"].get("keep_alive")
    return lambda texts: [
        list(v)
        for v in client.embed(model=model, input=texts, options=options, keep_alive=keep).embeddings
    ]


class MemoryStore(SQLiteStore):
    SCHEMA = SCHEMA

    def __init__(
        self,
        base_dir: Path | None = None,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        dedupe_distance: float | None = None,
    ):
        from .config import load_config

        super().__init__(base_dir)
        cfg = load_config()
        self.dedupe_distance = (
            dedupe_distance if dedupe_distance is not None else cfg["memory"]["dedupe_distance"]
        )
        self.embed = embed_fn or _ollama_embedder()
        self.default_mode = (cfg.get("cloud") or {}).get("default_mode", "auto")
        columns = {r["name"] for r in self._all("PRAGMA table_info(conversations)")}
        if "model_mode" not in columns:  # Phase 17: auto / local / cloud per conversation
            self._exec("ALTER TABLE conversations ADD COLUMN model_mode TEXT")
            self._exec("UPDATE conversations SET model_mode = "
                       "CASE WHEN allow_cloud=1 THEN 'cloud' ELSE 'local' END")  # fmt: skip
        # in-RAM vector index: memory id -> (kind, unit vector)
        self._vectors: dict[str, tuple[str, np.ndarray]] = {}
        self._recent: dict[str, np.ndarray] = {}  # text -> vector, the last 8 (see vector)
        for r in self._all("SELECT id, kind, embedding FROM memories WHERE embedding IS NOT NULL"):
            self._vectors[r["id"]] = (r["kind"], np.frombuffer(r["embedding"], dtype=np.float32))

    # ---------- vectors ----------
    def vector(self, text: str) -> np.ndarray:
        """Normalized embedding of a text (also used to notice repeated requests). The last
        few are kept: one message is looked up for memories, skills and repeats."""
        if text not in self._recent:
            v = np.asarray(self.embed([text])[0], dtype=np.float32)
            n = float(np.linalg.norm(v))
            self._recent = {**dict(list(self._recent.items())[-7:]), text: v / n if n else v}
        return self._recent[text]

    def _nearest(
        self, vec: np.ndarray, k: int, kinds: tuple[str, ...] | None = None
    ) -> list[tuple[str, float]]:
        """(id, cosine distance) of the k closest memories."""
        with self.lock:  # snapshot: another thread may be adding/removing memories
            items = [
                (mid, v)
                for mid, (kind, v) in self._vectors.items()
                if kinds is None or kind in kinds
            ]
        if not items:
            return []
        dist = 1.0 - np.stack([v for _, v in items]) @ vec
        return [(items[i][0], float(dist[i])) for i in np.argsort(dist)[:k]]

    # ---------- conversations & messages ----------
    def create_conversation(
        self, title: str, allow_cloud: bool = False, model_mode: str | None = None
    ) -> dict:
        """`model_mode`: auto / local / cloud (default: config's cloud.default_mode);
        allow_cloud=True is the older way to say "cloud"."""
        cid, now = new_id(), now_str()
        mode = "cloud" if allow_cloud else model_mode or self.default_mode
        self._exec(
            "INSERT INTO conversations (id, title, allow_cloud, created_at, updated_at, "
            "model_mode) VALUES (?,?,?,?,?,?)",
            (cid, title.strip()[:80] or "New conversation", int(mode == "cloud"), now, now, mode),
        )
        return self.get_conversation(cid)

    @staticmethod
    def _conv(c: dict) -> dict:
        c["model_mode"] = c.get("model_mode") or ("cloud" if c["allow_cloud"] else "local")
        c["allow_cloud"] = c["model_mode"] == "cloud"
        return c

    def get_conversation(self, cid: str) -> dict | None:
        c = self._one("SELECT * FROM conversations WHERE id=?", (cid,))
        return self._conv(c) if c else None

    def list_conversations(self) -> list[dict]:
        rows = self._all("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC")
        return [self._conv(r) for r in rows]

    def update_conversation(
        self,
        cid: str,
        *,
        title: str | None = None,
        allow_cloud: bool | None = None,
        model_mode: str | None = None,
    ) -> dict | None:
        if title is not None:
            self._exec("UPDATE conversations SET title=? WHERE id=?", (title[:80], cid))
        if allow_cloud is not None and model_mode is None:
            model_mode = "cloud" if allow_cloud else "local"
        if model_mode is not None:
            self._exec("UPDATE conversations SET model_mode=?, allow_cloud=? WHERE id=?",
                       (model_mode, int(model_mode == "cloud"), cid))  # fmt: skip
        return self.get_conversation(cid)

    def delete_conversation(self, cid: str) -> None:
        self._write(
            (
                "DELETE FROM feedback WHERE message_id IN "
                "(SELECT id FROM messages WHERE conversation_id=?)",
                (cid,),
            ),
            ("DELETE FROM messages WHERE conversation_id=?", (cid,)),
            ("DELETE FROM conversations WHERE id=?", (cid,)),
        )

    def add_message(self, cid: str, role: str, content: str, meta: dict | None = None) -> str:
        mid, now = new_id(), now_str()
        self._write(
            (
                "INSERT INTO messages VALUES (?,?,?,?,?,?)",
                (mid, cid, role, content, json.dumps(meta or {}), now),
            ),
            ("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid)),
        )
        return mid

    def get_messages(self, cid: str) -> list[dict]:
        rows = self._all(
            "SELECT m.*, f.rating, f.correction FROM messages m "
            "LEFT JOIN feedback f ON f.id = ("
            "  SELECT id FROM feedback WHERE message_id=m.id "
            "  ORDER BY created_at DESC, rowid DESC LIMIT 1) "
            "WHERE m.conversation_id=? ORDER BY m.rowid",
            (cid,),
        )
        for r in rows:
            r["meta"] = json.loads(r["meta"] or "{}")
        return rows

    def get_message(self, mid: str) -> dict | None:
        return self._one("SELECT * FROM messages WHERE id=?", (mid,))

    def previous_user_message(self, mid: str) -> dict | None:
        msg = self.get_message(mid)
        if not msg:
            return None
        return self._one(
            "SELECT * FROM messages WHERE conversation_id=? AND role='user' "
            "AND rowid < (SELECT rowid FROM messages WHERE id=?) "
            "ORDER BY rowid DESC LIMIT 1",
            (msg["conversation_id"], mid),
        )

    # ---------- memories ----------
    def add_memory(
        self,
        kind: str,
        content: str,
        source: str = "user",
        pinned: bool = False,
        dedupe: bool = True,
    ) -> dict | None:
        """Store a memory. Returns None if a near-identical memory already exists."""
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        content = content.strip()
        if not content:
            raise ValueError("empty memory")
        vec = self.vector(content)  # slow (model call): done outside the lock
        mid, now = new_id(), now_str()
        with self.lock:  # duplicate check + insert must be atomic
            if dedupe:
                hit = self._nearest(vec, 1)
                if hit and hit[0][1] < self.dedupe_distance:
                    return None
            self._exec(
                "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?)",
                (mid, kind, content, source, int(pinned), now, now, vec.tobytes()),
            )
            self._vectors[mid] = (kind, vec)
        return self.get_memory(mid)

    def get_memory(self, mid: str) -> dict | None:
        m = self._one(f"SELECT {MEMORY_COLS} FROM memories WHERE id=?", (mid,))
        if m:
            m["pinned"] = bool(m["pinned"])
        return m

    def list_memories(self, kind: str | None = None, pinned_only: bool = False) -> list[dict]:
        where = ["kind=?"] if kind else []
        if pinned_only:
            where.append("pinned=1")
        rows = self._all(
            f"SELECT {MEMORY_COLS} FROM memories "
            + (f"WHERE {' AND '.join(where)} " if where else "")
            + "ORDER BY updated_at DESC, rowid DESC",
            (kind,) if kind else (),
        )
        for r in rows:
            r["pinned"] = bool(r["pinned"])
        return rows

    def update_memory(
        self,
        mid: str,
        *,
        content: str | None = None,
        kind: str | None = None,
        pinned: bool | None = None,
    ) -> dict | None:
        m = self.get_memory(mid)
        if not m:
            return None
        if kind is not None and kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        new_content = content.strip() if content is not None else m["content"]
        if not new_content:
            raise ValueError("empty memory")
        new_kind = kind or m["kind"]
        new_pinned = m["pinned"] if pinned is None else pinned
        with self.lock:
            vec = self._vectors.get(mid, (None, None))[1]
        if new_content != m["content"] or vec is None:
            vec = self.vector(new_content)  # re-embed only when the text changed
        with self.lock:
            self._exec(
                "UPDATE memories SET content=?, kind=?, pinned=?, updated_at=?, "
                "embedding=? WHERE id=?",
                (new_content, new_kind, int(new_pinned), now_str(), vec.tobytes(), mid),
            )
            self._vectors[mid] = (new_kind, vec)
        return self.get_memory(mid)

    def delete_memory(self, mid: str) -> bool:
        with self.lock:
            deleted = self._exec("DELETE FROM memories WHERE id=?", (mid,))
            self._vectors.pop(mid, None)
        return deleted > 0

    def search_memories(
        self, query: str, k: int = 6, kinds: tuple[str, ...] | None = None
    ) -> list[dict]:
        if not query.strip() or not self._vectors:
            return []
        nearest = dict(self._nearest(self.vector(query), k, kinds))  # id -> distance
        if not nearest:
            return []
        marks = ",".join("?" * len(nearest))
        rows = self._all(f"SELECT {MEMORY_COLS} FROM memories WHERE id IN ({marks})", (*nearest,))
        for r in rows:
            r["pinned"] = bool(r["pinned"])
            r["distance"] = round(nearest[r["id"]], 3)
        return sorted(rows, key=lambda r: r["distance"])  # one query, closest first

    # ---------- feedback ----------
    def add_feedback(self, message_id: str, rating: int, correction: str | None = None) -> str:
        fid = new_id()
        self._exec(
            "INSERT INTO feedback VALUES (?,?,?,?,?)",
            (fid, message_id, rating, (correction or "").strip() or None, now_str()),
        )
        return fid

    def training_examples(self) -> list[dict]:
        """Rated exchanges, for fine-tuning (see core/finetune.py). The latest rating of
        a message wins."""
        return self._all(
            "SELECT a.id AS message_id, u.content AS prompt, a.content AS answer, a.meta, "
            "f.rating, f.correction FROM messages a "
            "JOIN feedback f ON f.id = (SELECT id FROM feedback WHERE message_id=a.id "
            "  ORDER BY created_at DESC, rowid DESC LIMIT 1) "
            "JOIN messages u ON u.rowid = (SELECT rowid FROM messages WHERE "
            "  conversation_id=a.conversation_id AND role='user' AND rowid < a.rowid "
            "  ORDER BY rowid DESC LIMIT 1) ORDER BY f.created_at, f.rowid"
        )

    # ---------- approvals ----------
    def create_approval(
        self, *, tool: str, args: dict, tier: int, agent: str, conversation_id: str | None
    ) -> str:
        aid = new_id()
        self._exec(
            "INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?)",
            (aid, conversation_id, agent, tool, json.dumps(args), tier, "pending", now_str(), None),
        )
        return aid

    def set_approval(self, aid: str, status: str) -> None:
        self._exec(
            "UPDATE approvals SET status=?, decided_at=? WHERE id=?", (status, now_str(), aid)
        )

    def list_approvals(self, status: str | None = None, limit: int = 100) -> list[dict]:
        if status:
            rows = self._all(
                "SELECT * FROM approvals WHERE status=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (status, limit),
            )
        else:
            rows = self._all(
                "SELECT * FROM approvals ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
            )
        for r in rows:
            r["args"] = json.loads(r["args"])
        return rows

    def expire_stale_approvals(self) -> None:
        """Approvals left pending by a previous run can never be answered."""
        self._exec(
            "UPDATE approvals SET status='expired', decided_at=? WHERE status='pending'",
            (now_str(),),
        )

    # ---------- usage ----------
    def record_usage(
        self,
        *,
        provider: str,
        model: str,
        profile: str,
        tokens_in: int,
        tokens_out: int,
        seconds: float,
        ok: bool,
        error: str | None,
    ) -> None:
        self._exec(
            "INSERT INTO usage (provider, model, profile, tokens_in, tokens_out, "
            "seconds, ok, error, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (provider, model, profile, tokens_in, tokens_out, seconds, int(ok), error, now_str()),
        )

    # ---------- weekly counts (core/recap.py) ----------
    def week_counts(self, since: str) -> dict:
        """What happened since a time ("YYYY-MM-DD HH:MM:SS"), counted in SQL."""
        one = lambda sql: self._all(sql, (since,))[0]["n"] or 0  # noqa: E731
        approvals = self._all(
            "SELECT status, COUNT(*) AS n FROM approvals WHERE created_at>=? GROUP BY status",
            (since,),
        )
        memories = self._all(
            "SELECT kind, COUNT(*) AS n FROM memories WHERE created_at>=? GROUP BY kind", (since,)
        )
        return {
            "chats": one("SELECT COUNT(DISTINCT conversation_id) AS n FROM messages "
                         "WHERE role='user' AND created_at>=?"),
            "messages": one("SELECT COUNT(*) AS n FROM messages "
                            "WHERE role='user' AND created_at>=?"),
            "local_calls": one("SELECT COUNT(*) AS n FROM usage "
                               "WHERE provider='ollama' AND created_at>=?"),
            "cloud_calls": one("SELECT COUNT(*) AS n FROM usage "
                               "WHERE provider!='ollama' AND created_at>=?"),
            "thumbs_up": one("SELECT COUNT(*) AS n FROM feedback WHERE rating>0 AND created_at>=?"),
            "thumbs_down": one("SELECT COUNT(*) AS n FROM feedback "
                               "WHERE rating<0 AND created_at>=?"),
            "approvals": {r["status"]: r["n"] for r in approvals},
            "memories": {r["kind"]: r["n"] for r in memories},
        }  # fmt: skip

    def user_messages(self, since: str) -> list[str]:
        rows = self._all(
            "SELECT content FROM messages WHERE role='user' AND created_at>=?", (since,)
        )
        return [r["content"] for r in rows]

    def worst_rated(self, since: str, n: int = 3) -> list[dict]:
        """👎 answers since a time, those with a correction first, newest first."""
        return self._all(
            "SELECT a.id, a.content AS answer, f.correction, f.created_at, "
            "(SELECT content FROM messages WHERE conversation_id=a.conversation_id "
            " AND role='user' AND rowid < a.rowid ORDER BY rowid DESC LIMIT 1) AS question "
            "FROM feedback f JOIN messages a ON a.id=f.message_id "
            "WHERE f.rating<0 AND f.created_at>=? "
            "ORDER BY f.correction IS NULL, f.created_at DESC, f.rowid DESC LIMIT ?",
            (since, n),
        )

    def memory_last_used(self) -> dict[str, str]:
        """Memory id -> the last time it was given to the model (from answers' meta)."""
        last: dict[str, str] = {}
        rows = self._all(
            "SELECT meta, created_at FROM messages WHERE role='assistant' "
            "AND meta LIKE '%memories_used%' ORDER BY rowid"
        )
        for r in rows:
            for mid in json.loads(r["meta"] or "{}").get("memories_used", []):
                last[mid] = r["created_at"]
        return last

    def model_stats(self) -> dict:
        """Per "provider/model": calls today, failing (only failures in the last 15 min) and
        the average seconds of today's good calls. The router ranks cloud models with it."""
        rows = self._all(
            "SELECT provider || '/' || model AS name, "
            "SUM(created_at >= date('now','localtime')) AS today, "
            "SUM(ok=0 AND created_at >= datetime('now','localtime','-15 minutes')) AS fails, "
            "SUM(ok=1 AND created_at >= datetime('now','localtime','-15 minutes')) AS oks, "
            "AVG(CASE WHEN ok=1 AND created_at >= date('now','localtime') THEN seconds END) "
            "AS avg_seconds FROM usage "
            "WHERE created_at >= datetime('now','localtime','-1 day') GROUP BY name"
        )
        return {r["name"]: {"today": r["today"] or 0, "failing": bool(r["fails"]) and not r["oks"],
                            "avg_seconds": r["avg_seconds"]} for r in rows}  # fmt: skip

    def usage_summary(self) -> list[dict]:
        return self._all(
            "SELECT provider, model, COUNT(*) AS calls, SUM(ok) AS ok_calls, "
            "SUM(CASE WHEN created_at >= date('now','localtime') THEN 1 ELSE 0 END) AS today, "
            "COALESCE(SUM(tokens_in),0) AS tokens_in, COALESCE(SUM(tokens_out),0) AS tokens_out, "
            "ROUND(AVG(CASE WHEN ok=1 THEN seconds END), 2) AS avg_seconds, "
            "MAX(created_at) AS last_used "
            "FROM usage GROUP BY provider, model ORDER BY calls DESC"
        )
