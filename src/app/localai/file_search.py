"""Natural-language local file search (Module 12).

Builds a SQLite FTS5 full-text index over the filenames and text contents of the
folders the user chooses, and answers natural-language queries with bm25
relevance ranking and highlighted snippets. Everything is local — no embeddings
service, no cloud, no network. The porter stemmer gives rough semantic matching
(e.g. "running" matches "run").
"""
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

from . import paths

DEFAULT_EXTS = [
    ".txt", ".md", ".rst", ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".csv",
    ".html", ".css", ".c", ".cpp", ".h", ".hpp", ".java", ".cs", ".go", ".rs",
    ".rb", ".php", ".sh", ".ps1", ".bat", ".yaml", ".yml", ".ini", ".cfg", ".toml",
    ".log", ".sql", ".xml", ".tex", ".r", ".lua", ".pl", ".swift", ".kt",
]

_FTS_SPECIAL = re.compile(r'["*():^]')


class FileIndex:
    def __init__(self, settings):
        self._settings = settings
        self.path = paths.DATA / "file_index.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._building = False
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS files "
            "USING fts5(path UNINDEXED, name, body, tokenize='porter unicode61')")
        self._db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
        self._db.commit()

    def _cfg(self):
        return self._settings.get("search") or {}

    def _set_meta(self, k, v):
        self._db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))
        self._db.commit()

    def _get_meta(self, k, default=None):
        r = self._db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    # -- building --------------------------------------------------------
    def status(self) -> dict:
        with self._lock:
            n = self._db.execute("SELECT count(*) FROM files").fetchone()[0]
        return {"indexed": n, "building": self._building,
                "built_at": float(self._get_meta("built_at", 0) or 0),
                "folders": self._cfg().get("folders") or []}

    def rebuild(self, progress=None) -> dict:
        cfg = self._cfg()
        folders = cfg.get("folders") or []
        exts = set(e.lower() for e in (cfg.get("exts") or DEFAULT_EXTS))
        max_bytes = int(cfg.get("max_file_kb", 512) or 512) * 1024
        self._building = True
        count = 0
        try:
            with self._lock:
                self._db.execute("DELETE FROM files")
                self._db.commit()
                for folder in folders:
                    root = Path(folder)
                    if not root.is_dir():
                        continue
                    batch = []
                    for p in root.rglob("*"):
                        if not p.is_file() or p.suffix.lower() not in exts:
                            continue
                        try:
                            if p.stat().st_size > max_bytes:
                                continue
                            body = p.read_text("utf-8", errors="ignore")
                        except OSError:
                            continue
                        batch.append((str(p), p.name, body))
                        count += 1
                        if len(batch) >= 200:
                            self._db.executemany(
                                "INSERT INTO files (path, name, body) VALUES (?,?,?)", batch)
                            self._db.commit()
                            batch.clear()
                            if progress:
                                progress(count)
                    if batch:
                        self._db.executemany(
                            "INSERT INTO files (path, name, body) VALUES (?,?,?)", batch)
                        self._db.commit()
                        if progress:
                            progress(count)
                self._set_meta("built_at", time.time())
        finally:
            self._building = False
        return {"indexed": count}

    # -- querying --------------------------------------------------------
    @staticmethod
    def _to_match(query: str) -> str:
        """Turn a natural-language query into a safe FTS5 MATCH expression."""
        cleaned = _FTS_SPECIAL.sub(" ", query or "")
        terms = [t for t in re.split(r"\s+", cleaned) if t and t.lower() not in ("the", "a", "an", "of", "to", "and", "or")]
        if not terms:
            return ""
        # name gets a boost via a separate column term; body OR of terms
        return " OR ".join(f'"{t}"' for t in terms)

    def search(self, query: str, limit: int = 40) -> list[dict]:
        match = self._to_match(query)
        if not match:
            return []
        try:
            with self._lock:
                rows = self._db.execute(
                    "SELECT path, name, snippet(files, 2, '«', '»', '…', 12) AS snip, "
                    "bm25(files, 1.0, 4.0, 1.0) AS score "
                    "FROM files WHERE files MATCH ? ORDER BY score LIMIT ?",
                    (match, int(limit))).fetchall()
        except sqlite3.OperationalError:
            return []
        return [{"path": r[0], "name": r[1], "snippet": r[2], "score": round(-r[3], 3)} for r in rows]

    # -- retrieval for RAG ("chat with your files") ----------------------
    @staticmethod
    def _best_window(body: str, terms: list[str], width: int = 900) -> str:
        """The ~width-char slice of a file centred on the earliest query-term hit, so a
        retrieved passage is big enough to ground an answer (snippet() caps at 64 tokens)."""
        if not body:
            return ""
        low = body.lower()
        pos = -1
        for t in terms:
            i = low.find(t.lower())
            if i != -1 and (pos == -1 or i < pos):
                pos = i
        if pos == -1:
            pos = 0
        start = max(0, pos - 200)
        return body[start:start + width].strip()

    def retrieve(self, query: str, k: int = 5, max_chars: int = 4000,
                 folders=None) -> list[dict]:
        """Top passages from the indexed files for a question, BM25-ranked. Optionally
        restrict to files under `folders` (e.g. a chat's pinned folder)."""
        match = self._to_match(query)
        if not match:
            return []
        terms = [t.strip('"') for t in match.split(" OR ") if t.strip('"')]
        norm = None
        if folders:
            norm = [os.path.normcase(os.path.abspath(f)) for f in folders if f]
        try:
            with self._lock:
                rows = self._db.execute(
                    "SELECT path, name, body, bm25(files, 1.0, 4.0, 1.0) AS score "
                    "FROM files WHERE files MATCH ? ORDER BY score LIMIT ?",
                    (match, int(k) * 4)).fetchall()
        except sqlite3.OperationalError:
            return []
        out, total = [], 0
        for path, name, body, score in rows:
            if norm and not any(os.path.normcase(path).startswith(f) for f in norm):
                continue
            win = self._best_window(body, terms)
            if not win:
                continue
            out.append({"path": path, "name": name, "text": win, "score": round(-score, 3)})
            total += len(win)
            if len(out) >= k or total >= max_chars:
                break
        return out
