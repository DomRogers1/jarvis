"""Self-update (Module 4) — backup, version bump, rebuild, log and rollback.

Jarvis only edits and rebuilds itself when explicitly asked. Before any self-edit
it snapshots its own source (and, if present, the built exe) into a timestamped
backup folder, bumps the version, records the change in a log, and can roll back
to any backup (which restores that version too). Entirely local.

The actual code edits come from the user's request via the PC Agent's write_file
tool; this module owns the safety rail around them: backup → bump → rebuild → log,
and rollback.
"""
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import paths

log = logging.getLogger("localai.selfupdate")

BACKUPS = paths.HOME / "backups"
_VER_RE = re.compile(r'(__version__\s*=\s*)(["\'])([^"\']+)\2')


def _init_file() -> Path:
    return paths.src_dir() / "localai" / "__init__.py"


def read_version() -> str:
    try:
        m = _VER_RE.search(_init_file().read_text("utf-8"))
        return m.group(3) if m else "0.0"
    except OSError:
        return "0.0"


def _bump_string(ver: str, kind: str) -> str:
    parts = ver.split(".")
    try:
        major = int(parts[0]); minor = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return ver
    if kind == "major":
        return f"{major + 1}.0"
    return f"{major}.{minor + 1}"


class SelfUpdater:
    def __init__(self, settings, store, emit=None):
        self._settings = settings
        self._store = store
        self._emit = emit or (lambda *a, **k: None)
        self._busy = False
        BACKUPS.mkdir(parents=True, exist_ok=True)

    def enabled(self) -> bool:
        return bool(self._settings.get("selfupdate", "enabled", False))

    # -- version ----------------------------------------------------------
    def version(self) -> str:
        return read_version()

    def bump_version(self, kind: str) -> str:
        """kind: 'minor' (3.0->3.1) or 'major' (3.1->4.0). Returns the new version."""
        f = _init_file()
        text = f.read_text("utf-8")
        m = _VER_RE.search(text)
        if not m:
            raise RuntimeError("could not find __version__ in __init__.py")
        new = _bump_string(m.group(3), kind)
        f.write_text(text[:m.start()] + f"{m.group(1)}{m.group(2)}{new}{m.group(2)}" + text[m.end():], "utf-8")
        self._store.add_update_log(new, "bump", f"{m.group(3)} → {new} ({kind})")
        return new

    def classify_change(self, description: str) -> str:
        """Heuristic: 'minor', 'major', or 'ask' when unclear — caller should ask the user."""
        d = (description or "").lower()
        if any(w in d for w in ("major", "rewrite", "breaking", "overhaul", "big ")):
            return "major"
        if any(w in d for w in ("fix", "tweak", "small", "typo", "minor", "patch", "adjust")):
            return "minor"
        return "ask"

    # -- backup / restore -------------------------------------------------
    def backup(self, label: str = "", include_exe: bool = True) -> dict:
        ver = read_version()
        ts = time.strftime("%Y%m%d-%H%M%S")
        dest = BACKUPS / f"{ts}_v{ver}"
        dest.mkdir(parents=True, exist_ok=True)
        # source tree (small, always)
        src = paths.src_dir()
        shutil.copytree(src, dest / "src", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "build", "dist"))
        exe_dir = paths.app_dir()
        exe_saved = False
        if include_exe and (exe_dir / "Jarvis.exe").exists():
            try:
                shutil.copytree(exe_dir, dest / "exe", dirs_exist_ok=True)
                exe_saved = True
            except Exception:
                log.exception("exe backup failed")
        meta = {"version": ver, "time": time.time(), "label": label, "exe_saved": exe_saved}
        (dest / "meta.json").write_text(json.dumps(meta, indent=2), "utf-8")
        self._store.add_update_log(ver, "backup", f"{dest.name}" + (f" — {label}" if label else ""))
        return {"id": dest.name, **meta}

    def list_backups(self) -> list[dict]:
        out = []
        if not BACKUPS.exists():
            return out
        for d in sorted(BACKUPS.iterdir(), reverse=True):
            if not d.is_dir():
                continue
            meta = {}
            try:
                meta = json.loads((d / "meta.json").read_text("utf-8"))
            except Exception:
                pass
            out.append({"id": d.name, "version": meta.get("version", "?"),
                        "time": meta.get("time", 0), "label": meta.get("label", ""),
                        "exe_saved": meta.get("exe_saved", False)})
        return out

    def restore(self, backup_id: str) -> dict:
        d = BACKUPS / backup_id
        if not (d / "src").is_dir():
            raise RuntimeError("backup not found or incomplete")
        # safety snapshot of the current state first
        self.backup(label="auto before restore", include_exe=False)
        shutil.copytree(d / "src", paths.src_dir(), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if (d / "exe").is_dir():
            try:
                shutil.copytree(d / "exe", paths.app_dir(), dirs_exist_ok=True)
            except Exception:
                log.exception("exe restore failed")
        ver = read_version()
        self._store.add_update_log(ver, "restore", f"restored {backup_id}")
        return {"restored": backup_id, "version": ver}

    # -- rebuild ----------------------------------------------------------
    def rebuild(self) -> dict:
        """Run the PyInstaller build in the background. Emits selfupdate progress/done."""
        if self._busy:
            return {"ok": False, "error": "A rebuild is already running"}
        script = paths.src_dir().parent / "build_app.ps1"
        if not script.exists():
            script = paths.HOME / "src" / "build_app.ps1"
        if not script.exists():
            return {"ok": False, "error": f"build script not found ({script})"}
        self._busy = True

        def run():
            ver = read_version()
            self._emit("selfupdate", building=True, message=f"Rebuilding v{ver}…")
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                    capture_output=True, text=True, timeout=1800,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                ok = proc.returncode == 0
                tail = (proc.stdout or "")[-1500:] + (proc.stderr or "")[-500:]
                self._store.add_update_log(ver, "rebuild", "ok" if ok else "failed")
                self._emit("selfupdate", building=False, ok=ok, message=tail)
            except Exception as e:
                self._store.add_update_log(ver, "rebuild", f"error: {e!r}")
                self._emit("selfupdate", building=False, ok=False, message=repr(e))
            finally:
                self._busy = False

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def log(self, limit: int = 200) -> list[dict]:
        return self._store.list_update_log(limit)
