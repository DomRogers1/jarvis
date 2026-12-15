"""Skills — reusable SKILL.md procedures the assistant and PC agent auto-load by
relevance. Inspired by modelscope/ultron's Skill Hub, kept fully offline and
dependency-free.

Each skill is a folder under data/skills/<slug>/:
  SKILL.md   portable artifact: YAML-ish front matter (name, description) + body
  meta.json  local state: enabled, source, created_at, hits, last_hit

Discovery/ranking reuses the same lexical tokeniser as persistent memory
([[storage]]._mem_tokens). Nothing here EXECUTES a skill — the model follows the
injected procedure, exactly as the consuming agent does in Ultron.
"""
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from . import paths
from .storage import _mem_tokens

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


def parse_skill_md(text: str):
    """Return (name, description, body) from a SKILL.md string. Front matter is
    optional; a file with none is treated as all body."""
    name = desc = ""
    body = text or ""
    m = _FM_RE.match(text or "")
    if m:
        fm, body = m.group(1), m.group(2)
        for line in fm.splitlines():
            a = re.match(r"\s*name:\s*(.+?)\s*$", line)
            if a and not name:
                name = a.group(1).strip().strip("'\"")
            b = re.match(r"\s*description:\s*(.+?)\s*$", line)
            if b and not desc:
                desc = b.group(1).strip().strip("'\"")
    return name.strip(), desc.strip(), (body or "").strip()


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:60] or ("skill-" + uuid.uuid4().hex[:6])


def make_skill_md(name: str, description: str, body: str) -> str:
    name = (name or "").replace("\n", " ").strip()
    description = (description or "").replace("\n", " ").strip()
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{(body or '').strip()}\n"


class SkillStore:
    def __init__(self, settings, root=None):
        self._settings = settings
        self.root = Path(root) if root else (paths.DATA / "skills")
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, slug: str) -> Path:
        return self.root / slug

    def _read(self, d: Path):
        md = d / "SKILL.md"
        if not md.is_file():
            return None
        try:
            text = md.read_text("utf-8", errors="ignore")
        except OSError:
            return None
        name, desc, body = parse_skill_md(text)
        meta = {}
        mj = d / "meta.json"
        if mj.is_file():
            try:
                meta = json.loads(mj.read_text("utf-8"))
            except Exception:
                meta = {}
        return {
            "slug": d.name, "name": name or d.name, "description": desc, "body": body,
            "enabled": bool(meta.get("enabled", True)), "source": meta.get("source", "manual"),
            "created_at": meta.get("created_at", 0), "hits": int(meta.get("hits", 0)),
            "last_hit": meta.get("last_hit", 0), "chars": len(body),
            "has_scripts": (d / "scripts").is_dir(),
        }

    def _write_meta(self, slug: str, **kw):
        d = self._dir(slug)
        d.mkdir(parents=True, exist_ok=True)
        mj = d / "meta.json"
        meta = {}
        if mj.is_file():
            try:
                meta = json.loads(mj.read_text("utf-8"))
            except Exception:
                meta = {}
        meta.update(kw)
        mj.write_text(json.dumps(meta, indent=2), "utf-8")
        return meta

    # -- crud --------------------------------------------------------------
    def list(self) -> list:
        out = []
        if self.root.is_dir():
            for d in sorted(self.root.iterdir()):
                if d.is_dir():
                    s = self._read(d)
                    if s:
                        out.append(s)
        return out

    def get(self, slug: str):
        return self._read(self._dir(slug))

    def save(self, name: str, description: str, body: str, slug: str = None,
             source: str = "manual"):
        name = (name or "").strip()
        if not name:
            return {"ok": False, "error": "A skill needs a name."}
        if not (body or "").strip():
            return {"ok": False, "error": "A skill needs a body (the procedure)."}
        slug = slug or slugify(name)
        d = self._dir(slug)
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(make_skill_md(name, description, body), "utf-8")
        if not (d / "meta.json").is_file():
            self._write_meta(slug, enabled=True, source=source, created_at=time.time(),
                             hits=0, last_hit=0)
        return {"ok": True, "slug": slug, "skill": self.get(slug)}

    def delete(self, slug: str) -> bool:
        d = self._dir(slug)
        # never escape the skills root (slug could be crafted)
        if d.is_dir() and d.resolve().parent == self.root.resolve():
            shutil.rmtree(d, ignore_errors=True)
            return True
        return False

    def set_enabled(self, slug: str, on: bool) -> bool:
        if self._dir(slug).is_dir():
            self._write_meta(slug, enabled=bool(on))
            return True
        return False

    def bump(self, slugs) -> None:
        now = time.time()
        for slug in slugs or []:
            s = self.get(slug)
            if s:
                self._write_meta(slug, hits=int(s.get("hits", 0)) + 1, last_hit=now)

    # -- import ------------------------------------------------------------
    def _ingest(self, md_path: Path, src_dir: Path = None):
        text = md_path.read_text("utf-8", errors="ignore")
        name, desc, body = parse_skill_md(text)
        slug = base = slugify(name or md_path.stem)
        i = 2
        # don't clobber a DIFFERENT existing skill that happens to share the slug
        while self._dir(slug).is_dir() and (self.get(slug) or {}).get("name") != (name or md_path.stem):
            slug = f"{base}-{i}"
            i += 1
        d = self._dir(slug)
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(text if name else make_skill_md(md_path.stem, "", body), "utf-8")
        self._write_meta(slug, enabled=True, source="imported", created_at=time.time(),
                         hits=0, last_hit=0)
        if src_dir and (src_dir / "scripts").is_dir():
            try:
                shutil.copytree(src_dir / "scripts", d / "scripts", dirs_exist_ok=True)
            except OSError:
                pass
        return self.get(slug)

    def import_path(self, path: str) -> dict:
        """Import a SKILL.md file, a skill folder (contains SKILL.md), or a parent
        folder whose subfolders are skills. Copies into data/skills."""
        p = Path(path or "")
        added = []
        try:
            if p.is_file() and p.suffix.lower() == ".md":
                added.append(self._ingest(p, p.parent))
            elif p.is_dir():
                if (p / "SKILL.md").is_file():
                    added.append(self._ingest(p / "SKILL.md", p))
                else:
                    for sub in sorted(p.iterdir()):
                        if sub.is_dir() and (sub / "SKILL.md").is_file():
                            added.append(self._ingest(sub / "SKILL.md", sub))
                    for f in sorted(p.glob("*.md")):
                        added.append(self._ingest(f, p))
        except OSError as e:
            return {"ok": False, "added": 0, "items": [], "error": str(e)}
        return {"ok": bool(added), "added": len(added), "items": added,
                "error": "" if added else "No SKILL.md found there."}

    # -- retrieval ---------------------------------------------------------
    def retrieve(self, query: str, k: int = 3, max_chars: int = 4000,
                 body_cap: int = 1600) -> list:
        """Enabled skills relevant to `query`, ranked by lexical overlap (name and
        description weighted above body) with a small use-boost. Each result carries
        `inject_body` (capped) ready to drop into a prompt."""
        qtok = _mem_tokens(query)
        if not qtok:
            return []
        scored = []
        for s in self.list():
            if not s.get("enabled"):
                continue
            nd = _mem_tokens(s["name"] + " " + s["description"])
            bt = _mem_tokens(s["body"][:1200])
            score = 2.0 * len(qtok & nd) + 1.0 * len(qtok & bt)
            if score <= 0:
                continue
            boost = 1.0 + 0.1 * min(int(s.get("hits", 0)), 10)
            s2 = dict(s)
            s2["score"] = round(score * boost, 3)
            scored.append(s2)
        scored.sort(key=lambda x: x["score"], reverse=True)
        out, total = [], 0
        for s in scored[: max(0, int(k))]:
            body = s["body"]
            if len(body) > body_cap:
                body = body[:body_cap].rstrip() + " …"
            s["inject_body"] = body
            out.append(s)
            total += len(body)
            if total >= max_chars:
                break
        return out

    def seed_if_empty(self) -> int:
        """First run: drop one real, self-documenting skill so the tab isn't empty."""
        if self.root.is_dir() and any(self.root.iterdir()):
            return 0
        self.save(_SEED_NAME, _SEED_DESC, _SEED_BODY, source="example")
        return 1


_SEED_NAME = "Rebuild and deploy Jarvis"
_SEED_DESC = "Rebuild the frozen Jarvis app from source, verify it, selftest, and install the new build."
_SEED_BODY = """\
Use this when a source change in `src/app/localai` needs to reach the running app
(the running app is the frozen `dist/Jarvis/Jarvis.exe`; edits don't appear until a rebuild).

**Steps**
1. Build to a staging folder (don't overwrite the live app yet):
   `powershell -File src/build_app.ps1 -DistRoot C:\\LocalAI\\dist-staging`
2. Verify every shipped feature is baked in:
   `python tools/verify_build.py C:\\LocalAI\\dist-staging\\Jarvis` — expect `N/N present`.
3. Headless selftest the staged exe (exit 0 = pass):
   `C:\\LocalAI\\dist-staging\\Jarvis\\Jarvis.exe --selftest`
4. Close the running Jarvis, then install the staged build (keeps the old one as rollback):
   `powershell -File tools/install-staged-build.ps1`
5. Relaunch `C:\\LocalAI\\dist\\Jarvis\\Jarvis.exe`.

**Notes**
- Add a `verify_build.py` marker for any new feature so step 2 catches a missing piece.
- This is an example skill — edit or delete it, and add your own procedures.
"""
