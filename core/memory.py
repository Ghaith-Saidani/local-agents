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
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import numpy as np

KINDS = ("profile", "episode", "lesson", "skill")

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


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _id() -> str:
    return uuid.uuid4().hex[:12]


def _ollama_embedder() -> Callable[[list[str]], list[list[float]]]:
    import ollama

    from .config import load_config

    cfg = load_config()
    client = ollama.Client(host=cfg["ollama"]["host"], timeout=cfg["ollama"]["timeout_seconds"])
    model = cfg["models"]["embedding"]
    # The embedding model is small: on the CPU it is as fast as on this GPU (~60 ms per
    # query) and leaves all GPU memory to the chat model, which makes chat much faster.
    options = {"num_gpu": 0} if cfg["models"].get("embed_on_cpu", True) else None
    return lambda texts: [
        list(v) for v in client.embed(model=model, input=texts, options=options).embeddings
    ]


class MemoryStore:
    def __init__(
        self,
        base_dir: Path | None = None,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        dedupe_distance: float | None = None,
    ):
        from .config import load_config, project_path

        cfg = load_config()
        base = Path(base_dir) if base_dir else project_path(cfg["paths"]["memory_dir"])
        base.mkdir(parents=True, exist_ok=True)
        self.base_dir = base
        self.dedupe_distance = (
            dedupe_distance if dedupe_distance is not None else cfg["memory"]["dedupe_distance"]
        )
        self.lock = threading.RLock()
        self.db = sqlite3.connect(base / "vision.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")  # faster writes, reads never blocked
        self.db.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, far fewer disk flushes
        self.db.executescript(SCHEMA)
        self.embed = embed_fn or _ollama_embedder()
        # in-RAM vector index: memory id -> (kind, unit vector)
        self._vectors: dict[str, tuple[str, np.ndarray]] = {}
        for r in self._all("SELECT id, kind, embedding FROM memories WHERE embedding IS NOT NULL"):
            self._vectors[r["id"]] = (r["kind"], np.frombuffer(r["embedding"], dtype=np.float32))

    # ---------- low level ----------
    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.db.execute(sql, params)
            self.db.commit()
            return cur

    def _transaction(self, *statements: tuple[str, tuple]) -> None:
        """Run several statements as one unit: all succeed or none are applied."""
        with self.lock, self.db:
            for sql, params in statements:
                self.db.execute(sql, params)

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        self.db.close()

    # ---------- vectors ----------
    def vector(self, text: str) -> np.ndarray:
        """Normalized embedding of a text (also used to notice repeated requests)."""
        return self._vector(text)

    def _vector(self, text: str) -> np.ndarray:
        v = np.asarray(self.embed([text])[0], dtype=np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n else v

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
    def create_conversation(self, title: str, allow_cloud: bool = False) -> dict:
        cid, now = _id(), _now()
        self._exec(
            "INSERT INTO conversations VALUES (?,?,?,?,?)",
            (cid, title.strip()[:80] or "New conversation", int(allow_cloud), now, now),
        )
        return self.get_conversation(cid)

    def get_conversation(self, cid: str) -> dict | None:
        c = self._one("SELECT * FROM conversations WHERE id=?", (cid,))
        if c:
            c["allow_cloud"] = bool(c["allow_cloud"])
        return c

    def list_conversations(self) -> list[dict]:
        rows = self._all("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC")
        for r in rows:
            r["allow_cloud"] = bool(r["allow_cloud"])
        return rows

    def update_conversation(
        self, cid: str, *, title: str | None = None, allow_cloud: bool | None = None
    ) -> dict | None:
        if title is not None:
            self._exec("UPDATE conversations SET title=? WHERE id=?", (title[:80], cid))
        if allow_cloud is not None:
            self._exec("UPDATE conversations SET allow_cloud=? WHERE id=?", (int(allow_cloud), cid))
        return self.get_conversation(cid)

    def delete_conversation(self, cid: str) -> None:
        self._transaction(
            (
                "DELETE FROM feedback WHERE message_id IN "
                "(SELECT id FROM messages WHERE conversation_id=?)",
                (cid,),
            ),
            ("DELETE FROM messages WHERE conversation_id=?", (cid,)),
            ("DELETE FROM conversations WHERE id=?", (cid,)),
        )

    def add_message(self, cid: str, role: str, content: str, meta: dict | None = None) -> str:
        mid, now = _id(), _now()
        self._transaction(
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
        vec = self._vector(content)  # slow (model call): done outside the lock
        mid, now = _id(), _now()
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

    def list_memories(self, kind: str | None = None) -> list[dict]:
        if kind:
            rows = self._all(
                f"SELECT {MEMORY_COLS} FROM memories WHERE kind=? "
                "ORDER BY updated_at DESC, rowid DESC",
                (kind,),
            )
        else:
            rows = self._all(
                f"SELECT {MEMORY_COLS} FROM memories ORDER BY updated_at DESC, rowid DESC"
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
            vec = self._vector(new_content)  # re-embed only when the text changed
        with self.lock:
            self._exec(
                "UPDATE memories SET content=?, kind=?, pinned=?, updated_at=?, "
                "embedding=? WHERE id=?",
                (new_content, new_kind, int(new_pinned), _now(), vec.tobytes(), mid),
            )
            self._vectors[mid] = (new_kind, vec)
        return self.get_memory(mid)

    def delete_memory(self, mid: str) -> bool:
        with self.lock:
            cur = self._exec("DELETE FROM memories WHERE id=?", (mid,))
            self._vectors.pop(mid, None)
        return cur.rowcount > 0

    def search_memories(
        self, query: str, k: int = 6, kinds: tuple[str, ...] | None = None
    ) -> list[dict]:
        if not query.strip() or not self._vectors:
            return []
        out = []
        for mid, dist in self._nearest(self._vector(query), k, kinds):
            m = self.get_memory(mid)
            if m:
                m["distance"] = round(dist, 3)
                out.append(m)
        return out

    # ---------- feedback ----------
    def add_feedback(self, message_id: str, rating: int, correction: str | None = None) -> str:
        fid = _id()
        self._exec(
            "INSERT INTO feedback VALUES (?,?,?,?,?)",
            (fid, message_id, rating, (correction or "").strip() or None, _now()),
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
        aid = _id()
        self._exec(
            "INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?)",
            (aid, conversation_id, agent, tool, json.dumps(args), tier, "pending", _now(), None),
        )
        return aid

    def set_approval(self, aid: str, status: str) -> None:
        self._exec("UPDATE approvals SET status=?, decided_at=? WHERE id=?", (status, _now(), aid))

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
            "UPDATE approvals SET status='expired', decided_at=? WHERE status='pending'", (_now(),)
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
            (provider, model, profile, tokens_in, tokens_out, seconds, int(ok), error, _now()),
        )

    def usage_summary(self) -> list[dict]:
        return self._all(
            "SELECT provider, model, COUNT(*) AS calls, SUM(ok) AS ok_calls, "
            "SUM(CASE WHEN created_at >= date('now','localtime') THEN 1 ELSE 0 END) AS today, "
            "COALESCE(SUM(tokens_in),0) AS tokens_in, COALESCE(SUM(tokens_out),0) AS tokens_out, "
            "ROUND(AVG(CASE WHEN ok=1 THEN seconds END), 2) AS avg_seconds, "
            "MAX(created_at) AS last_used "
            "FROM usage GROUP BY provider, model ORDER BY calls DESC"
        )
