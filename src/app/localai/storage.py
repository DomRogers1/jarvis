"""Chat history in SQLite at data/chats.db."""
import json
import math
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import paths

# --- memory retrieval (offline, stdlib-only lexical scoring) -----------------
# The persistent-memory set is small (tens to low hundreds of facts), so we rank
# it in Python instead of standing up a second FTS5 index — no new deps, no
# trigger-sync, and plenty fast. Light suffix stemming gives rough semantic
# matching ("scanning" ~ "scan") the same way file_search's porter tokenizer does.
_MEM_STOP = {
    "the", "a", "an", "of", "to", "and", "or", "is", "are", "was", "were", "be",
    "in", "on", "at", "for", "with", "my", "me", "i", "you", "it", "that", "this",
    "as", "by", "from", "but", "if", "so", "do", "does", "did", "has", "have",
    "had", "will", "can", "about", "what", "when", "how", "why", "they", "he",
    "she", "we", "us", "our", "your", "his", "her", "them", "then", "than",
    # low-information verbs/fillers: generic and would otherwise match everything
    "use", "run", "get", "got", "make", "made", "like", "need", "want", "work",
    "thing", "way", "really", "just", "also", "should", "would", "could", "please",
    "some", "any", "there", "here", "into", "over", "out", "all", "more", "most",
}


def _stem(w: str) -> str:
    for suf in ("ings", "ing", "edly", "ies", "ied", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _mem_tokens(text: str) -> set:
    out = set()
    for t in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(t) <= 2 or t in _MEM_STOP:
            continue
        s = _stem(t)
        if s not in _MEM_STOP:   # re-check after stemming ("uses"->"use")
            out.add(s)
    return out

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    mode TEXT NOT NULL DEFAULT 'normal',
    folder TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    reasoning TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, id);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created_at REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'note',
    source TEXT NOT NULL DEFAULT 'manual',
    pinned INTEGER NOT NULL DEFAULT 0,
    hits INTEGER NOT NULL DEFAULT 0,
    last_hit REAL NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clipboard (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fs_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder TEXT NOT NULL,
    path TEXT NOT NULL,
    kind TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fs_changes_time ON fs_changes(created_at);
CREATE TABLE IF NOT EXISTS update_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or (paths.DATA / "chats.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)
        self._ensure_columns()
        self._db.commit()

    def _ensure_columns(self):
        """Add columns introduced after a user's DB was first created (CREATE TABLE IF
        NOT EXISTS won't alter an existing table)."""
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(chats)").fetchall()}
        if "mode" not in cols:
            self._db.execute("ALTER TABLE chats ADD COLUMN mode TEXT NOT NULL DEFAULT 'normal'")
        if "folder" not in cols:
            self._db.execute("ALTER TABLE chats ADD COLUMN folder TEXT NOT NULL DEFAULT ''")
        # Memory v2: typed, decaying, retrieval-ranked facts. Older DBs have only
        # (id, text, created_at); add the rest non-destructively.
        mcols = {r["name"] for r in self._db.execute("PRAGMA table_info(memory)").fetchall()}
        for name, ddl in (
            ("kind", "ALTER TABLE memory ADD COLUMN kind TEXT NOT NULL DEFAULT 'note'"),
            ("source", "ALTER TABLE memory ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'"),
            ("pinned", "ALTER TABLE memory ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0"),
            ("hits", "ALTER TABLE memory ADD COLUMN hits INTEGER NOT NULL DEFAULT 0"),
            ("last_hit", "ALTER TABLE memory ADD COLUMN last_hit REAL NOT NULL DEFAULT 0"),
            ("archived", "ALTER TABLE memory ADD COLUMN archived INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in mcols:
                self._db.execute(ddl)

    def _q(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    # chats -----------------------------------------------------------
    def list_chats(self, query: str = "") -> list[dict]:
        if query:
            like = f"%{query}%"
            rows = self._q(
                """SELECT DISTINCT c.* FROM chats c LEFT JOIN messages m ON m.chat_id = c.id
                   WHERE c.title LIKE ? OR m.content LIKE ?
                   ORDER BY c.updated_at DESC""", (like, like)).fetchall()
        else:
            rows = self._q("SELECT * FROM chats ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]

    def create_chat(self, title: str = "New chat") -> dict:
        now = time.time()
        cid = uuid.uuid4().hex
        self._q("INSERT INTO chats (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                (cid, title, now, now))
        return {"id": cid, "title": title, "created_at": now, "updated_at": now,
                "mode": "normal", "folder": ""}

    def rename_chat(self, chat_id: str, title: str) -> None:
        self._q("UPDATE chats SET title=? WHERE id=?", (title.strip() or "Untitled", chat_id))

    def set_chat_mode(self, chat_id: str, mode: str) -> None:
        mode = (mode or "normal").lower()
        if mode not in ("normal", "shannon", "rea") and not mode.startswith("persona:"):
            mode = "normal"
        self._q("UPDATE chats SET mode=? WHERE id=?", (mode, chat_id))

    def set_chat_folder(self, chat_id: str, folder: str) -> None:
        self._q("UPDATE chats SET folder=? WHERE id=?", ((folder or "").strip(), chat_id))

    def delete_chat(self, chat_id: str) -> None:
        self._q("DELETE FROM chats WHERE id=?", (chat_id,))

    def touch(self, chat_id: str) -> None:
        self._q("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat_id))

    def get_chat(self, chat_id: str) -> dict | None:
        r = self._q("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
        return dict(r) if r else None

    # messages --------------------------------------------------------
    def messages(self, chat_id: str) -> list[dict]:
        rows = self._q("SELECT * FROM messages WHERE chat_id=? ORDER BY id", (chat_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["meta"] = json.loads(d["meta"] or "{}")
            out.append(d)
        return out

    def add_message(self, chat_id, role, content, reasoning="", meta=None) -> int:
        cur = self._q(
            "INSERT INTO messages (chat_id, role, content, reasoning, created_at, meta) VALUES (?,?,?,?,?,?)",
            (chat_id, role, content, reasoning, time.time(), json.dumps(meta or {})))
        self.touch(chat_id)
        return cur.lastrowid

    def delete_last_assistant(self, chat_id: str) -> None:
        r = self._q("SELECT id, role FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 1",
                    (chat_id,)).fetchone()
        if r and r["role"] == "assistant":
            self._q("DELETE FROM messages WHERE id=?", (r["id"],))

    # persistent memory (v2: typed, retrieval-ranked, decaying) -------
    KINDS = ("note", "preference", "fact", "pattern", "error", "security", "correction")

    @classmethod
    def _norm_kind(cls, kind: str) -> str:
        kind = (kind or "note").strip().lower()
        return kind if kind in cls.KINDS else "note"

    @staticmethod
    def _tier(hits: int, last_hit: float, created_at: float, now: float) -> str:
        """HOT/WARM/COLD by use and age — borrowed from Ultron's memory tiers, so
        heavily-used facts rank first and stale never-used ones fall away."""
        age_days = (now - (created_at or now)) / 86400.0
        hot_recent = last_hit and (now - last_hit) < 7 * 86400.0
        if hits >= 3 or (hits >= 1 and hot_recent):
            return "hot"
        if hits == 0 and age_days > 30:
            return "cold"
        return "warm"

    def _mem_row(self, r: dict, now: float = None) -> dict:
        d = dict(r)
        now = now or time.time()
        d["pinned"] = bool(d.get("pinned"))
        d["archived"] = bool(d.get("archived"))
        d["tier"] = self._tier(d.get("hits", 0), d.get("last_hit", 0),
                               d.get("created_at", now), now)
        return d

    def list_memory(self, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM memory"
        if not include_archived:
            sql += " WHERE archived=0"
        sql += " ORDER BY pinned DESC, id"
        now = time.time()
        return [self._mem_row(r, now) for r in self._q(sql).fetchall()]

    def add_memory(self, text: str, kind: str = "note", source: str = "manual",
                   pinned: bool = False, dedupe: bool = True) -> dict:
        text = (text or "").strip()
        if not text:
            return {}
        kind = self._norm_kind(kind)
        if dedupe:
            dup = self._find_duplicate(text)
            if dup:
                return self._mem_row(dup)   # already known — don't pile up near-copies
        now = time.time()
        cur = self._q(
            "INSERT INTO memory (text, created_at, kind, source, pinned) VALUES (?,?,?,?,?)",
            (text, now, kind, (source or "manual"), 1 if pinned else 0))
        return {"id": cur.lastrowid, "text": text, "created_at": now, "kind": kind,
                "source": source or "manual", "pinned": bool(pinned), "hits": 0,
                "last_hit": 0, "archived": False, "tier": "warm"}

    def _find_duplicate(self, text: str, thresh: float = 0.7) -> dict | None:
        """An active memory that already says the same thing, so near-copies don't
        pile up. Matches on exact (normalised) text, or a strong token overlap
        (>= 2 shared content words AND Jaccard >= thresh) — e.g. "Prefers concise
        answers" vs "I prefer concise answers please". The 2-word floor stops tiny
        one-token facts ("Based in the UK" vs "...US") from false-merging."""
        norm = re.sub(r"\s+", " ", (text or "").strip().lower())
        want = _mem_tokens(text)
        for r in self._q("SELECT * FROM memory WHERE archived=0").fetchall():
            if re.sub(r"\s+", " ", (r["text"] or "").strip().lower()) == norm and norm:
                return dict(r)
            have = _mem_tokens(r["text"])
            inter = want & have
            if len(inter) >= 2 and len(inter) / len(want | have) >= thresh:
                return dict(r)
        return None

    def update_memory(self, mem_id: int, text: str = None, kind: str = None,
                      pinned: bool = None, archived: bool = None) -> None:
        sets, args = [], []
        if text is not None:
            sets.append("text=?"); args.append((text or "").strip())
        if kind is not None:
            sets.append("kind=?"); args.append(self._norm_kind(kind))
        if pinned is not None:
            sets.append("pinned=?"); args.append(1 if pinned else 0)
        if archived is not None:
            sets.append("archived=?"); args.append(1 if archived else 0)
        if not sets:
            return
        args.append(int(mem_id))
        self._q(f"UPDATE memory SET {', '.join(sets)} WHERE id=?", tuple(args))

    def delete_memory(self, mem_id: int) -> None:
        self._q("DELETE FROM memory WHERE id=?", (int(mem_id),))

    def clear_memory(self) -> None:
        self._q("DELETE FROM memory")

    def bump_memory(self, ids) -> None:
        """Record that these memories were just used — drives the HOT tier + ranking."""
        ids = [int(i) for i in (ids or [])]
        if not ids:
            return
        now = time.time()
        qmarks = ",".join("?" * len(ids))
        self._q(f"UPDATE memory SET hits=hits+1, last_hit=? WHERE id IN ({qmarks})",
                tuple([now] + ids))

    def retrieve_memory(self, query: str, limit: int = 8, small_set: int = 6) -> list[dict]:
        """The memories worth giving the model for this message: every pinned fact,
        plus the top lexical matches for `query`, ranked by relevance with a
        use/recency boost. Small memory sets (<= small_set non-pinned) are returned
        whole so behaviour matches the old "inject everything" for light users."""
        now = time.time()
        rows = [self._mem_row(r, now) for r in
                self._q("SELECT * FROM memory WHERE archived=0").fetchall()]
        pinned = [r for r in rows if r["pinned"]]
        rest = [r for r in rows if not r["pinned"]]
        qtok = _mem_tokens(query)
        if not qtok or len(rest) <= small_set:
            chosen = rest                      # nothing to rank against, or set is tiny
        else:
            scored = []
            for r in rest:
                mtok = _mem_tokens(r["text"])
                if not mtok:
                    continue
                overlap = qtok & mtok
                if not overlap:
                    continue
                base = len(overlap) + 0.25 * (len(overlap) - 1)
                last_act = max(r.get("last_hit", 0), r.get("created_at", now))
                recency = math.exp(-0.02 * max(0.0, (now - last_act) / 86400.0))
                boost = 1.0 + 0.15 * min(int(r.get("hits", 0)), 10)
                r = dict(r); r["score"] = round(base * boost * recency, 3)
                scored.append(r)
            scored.sort(key=lambda x: x["score"], reverse=True)
            chosen = scored[: max(0, int(limit))]
        # pinned always included, newest-first; relevant matches after
        return pinned + [r for r in chosen if r["id"] not in {p["id"] for p in pinned}]

    def decay_memory(self, cold_days: int = 30) -> int:
        """Archive auto-extracted facts that were never used and have gone cold, so
        the store self-prunes. Manual and pinned facts are never auto-archived."""
        cutoff = time.time() - max(1, int(cold_days)) * 86400.0
        cur = self._q(
            "UPDATE memory SET archived=1 WHERE archived=0 AND pinned=0 AND hits=0 "
            "AND source!='manual' AND created_at < ?", (cutoff,))
        return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def memory_stats(self) -> dict:
        now = time.time()
        rows = [self._mem_row(r, now) for r in
                self._q("SELECT * FROM memory WHERE archived=0").fetchall()]
        out = {"total": len(rows), "pinned": sum(1 for r in rows if r["pinned"]),
               "hot": 0, "warm": 0, "cold": 0, "extracted": 0}
        for r in rows:
            out[r["tier"]] += 1
            if r.get("source") != "manual":
                out["extracted"] += 1
        archived = self._q("SELECT count(*) AS n FROM memory WHERE archived=1").fetchone()
        out["archived"] = archived["n"] if archived else 0
        return out

    # clipboard history ----------------------------------------------
    def add_clip(self, text: str, max_items: int = 200) -> dict | None:
        text = text or ""
        if not text.strip():
            return None
        last = self._q("SELECT text FROM clipboard ORDER BY id DESC LIMIT 1").fetchone()
        if last and last["text"] == text:
            return None  # skip consecutive duplicate
        now = time.time()
        cur = self._q("INSERT INTO clipboard (text, created_at) VALUES (?,?)", (text, now))
        # trim to the newest max_items
        self._q("DELETE FROM clipboard WHERE id NOT IN "
                "(SELECT id FROM clipboard ORDER BY id DESC LIMIT ?)", (max(1, int(max_items)),))
        return {"id": cur.lastrowid, "text": text, "created_at": now}

    def list_clips(self, query: str = "", limit: int = 500) -> list[dict]:
        if query:
            rows = self._q("SELECT * FROM clipboard WHERE text LIKE ? ORDER BY id DESC LIMIT ?",
                           (f"%{query}%", int(limit))).fetchall()
        else:
            rows = self._q("SELECT * FROM clipboard ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def clear_clips(self) -> None:
        self._q("DELETE FROM clipboard")

    # agent action log -----------------------------------------------
    def add_agent_log(self, tool: str, args=None, result: str = "", status: str = "ok") -> dict:
        now = time.time()
        args_s = args if isinstance(args, str) else json.dumps(args or {})
        cur = self._q(
            "INSERT INTO agent_log (tool, args, result, status, created_at) VALUES (?,?,?,?,?)",
            (tool, args_s, (result or "")[:4000], status, now))
        return {"id": cur.lastrowid, "tool": tool, "args": args_s,
                "result": (result or "")[:4000], "status": status, "created_at": now}

    def list_agent_log(self, limit: int = 500) -> list[dict]:
        rows = self._q("SELECT * FROM agent_log ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def clear_agent_log(self) -> None:
        self._q("DELETE FROM agent_log")

    # filesystem changes (folder watching) ---------------------------
    def add_fs_change(self, folder: str, path: str, kind: str) -> dict:
        now = time.time()
        cur = self._q("INSERT INTO fs_changes (folder, path, kind, created_at) VALUES (?,?,?,?)",
                      (folder, path, kind, now))
        return {"id": cur.lastrowid, "folder": folder, "path": path, "kind": kind, "created_at": now}

    def list_fs_changes(self, since: float = 0.0, limit: int = 1000) -> list[dict]:
        rows = self._q("SELECT * FROM fs_changes WHERE created_at >= ? ORDER BY id DESC LIMIT ?",
                       (float(since or 0.0), int(limit))).fetchall()
        return [dict(r) for r in rows]

    def clear_fs_changes(self) -> None:
        self._q("DELETE FROM fs_changes")

    # self-update log ------------------------------------------------
    def add_update_log(self, version: str, action: str, detail: str = "") -> dict:
        now = time.time()
        cur = self._q("INSERT INTO update_log (version, action, detail, created_at) VALUES (?,?,?,?)",
                      (version, action, detail, now))
        return {"id": cur.lastrowid, "version": version, "action": action, "detail": detail, "created_at": now}

    def list_update_log(self, limit: int = 200) -> list[dict]:
        rows = self._q("SELECT * FROM update_log ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]
