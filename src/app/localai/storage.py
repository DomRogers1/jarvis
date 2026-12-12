"""Chat history in SQLite at data/chats.db."""
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import paths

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
    created_at REAL NOT NULL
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

    # persistent memory ----------------------------------------------
    def list_memory(self) -> list[dict]:
        rows = self._q("SELECT * FROM memory ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def add_memory(self, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            return {}
        now = time.time()
        cur = self._q("INSERT INTO memory (text, created_at) VALUES (?,?)", (text, now))
        return {"id": cur.lastrowid, "text": text, "created_at": now}

    def update_memory(self, mem_id: int, text: str) -> None:
        self._q("UPDATE memory SET text=? WHERE id=?", ((text or "").strip(), int(mem_id)))

    def delete_memory(self, mem_id: int) -> None:
        self._q("DELETE FROM memory WHERE id=?", (int(mem_id),))

    def clear_memory(self) -> None:
        self._q("DELETE FROM memory")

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
