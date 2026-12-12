"""Folder watching + proactive notifications (Modules 9 & 11).

Polls the user's watched folders on an interval, records added / modified /
deleted files in the store, and (optionally) pops a Windows notification when
something changes. Lets the app answer "what changed today?" from the log.
Fully local; only touches the folders the user chose.
"""
import os
import threading
import time
from pathlib import Path

from . import notify

_MAX_FILES = 20000  # per-folder safety cap so a huge tree can't hang the poller


class FolderWatcher:
    def __init__(self, settings, store, emit=None):
        self._settings = settings
        self._store = store
        self._emit = emit or (lambda *a, **k: None)
        self._thread = None
        self._stop = threading.Event()
        self._snapshots: dict[str, dict[str, float]] = {}
        self._primed = False

    def _cfg(self):
        return self._settings.get("watch") or {}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="folder-watch", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    # -- scanning ---------------------------------------------------------
    def _scan(self, folder: str, ignore_hidden: bool) -> dict[str, float]:
        snap = {}
        root = Path(folder)
        if not root.is_dir():
            return snap
        n = 0
        for dirpath, dirnames, filenames in os.walk(root):
            if ignore_hidden:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if ignore_hidden and name.startswith("."):
                    continue
                p = os.path.join(dirpath, name)
                try:
                    snap[p] = os.path.getmtime(p)
                except OSError:
                    continue
                n += 1
                if n >= _MAX_FILES:
                    return snap
        return snap

    def _diff(self, folder: str, old: dict, new: dict) -> list[dict]:
        changes = []
        for p, mt in new.items():
            if p not in old:
                changes.append({"folder": folder, "path": p, "kind": "added"})
            elif mt != old[p]:
                changes.append({"folder": folder, "path": p, "kind": "modified"})
        for p in old:
            if p not in new:
                changes.append({"folder": folder, "path": p, "kind": "deleted"})
        return changes

    def _loop(self):
        while not self._stop.is_set():
            cfg = self._cfg()
            interval = max(10, int(cfg.get("interval_sec", 60) or 60))
            if cfg.get("enabled"):
                self._tick(cfg)
            # sleep in small slices so stop() is responsive
            for _ in range(interval):
                if self._stop.is_set():
                    return
                time.sleep(1)

    def _tick(self, cfg):
        folders = cfg.get("folders") or []
        ignore_hidden = cfg.get("ignore_hidden", True)
        notify_on = cfg.get("notify", True)
        all_changes = []
        for folder in folders:
            try:
                new = self._scan(folder, ignore_hidden)
            except Exception:
                continue
            old = self._snapshots.get(folder)
            self._snapshots[folder] = new
            if old is None:
                continue  # first sight of this folder: prime, don't report
            changes = self._diff(folder, old, new)
            for c in changes:
                self._store.add_fs_change(c["folder"], c["path"], c["kind"])
            all_changes += changes
        # drop snapshots for folders no longer watched
        for gone in set(self._snapshots) - set(folders):
            self._snapshots.pop(gone, None)

        if all_changes:
            self._emit("fs_changed", count=len(all_changes))
            if notify_on:
                self._notify(all_changes)

    def _notify(self, changes):
        n = len(changes)
        first = changes[0]
        name = Path(first["path"]).name
        if n == 1:
            msg = f"{first['kind']}: {name}"
        else:
            msg = f"{n} changes (e.g. {first['kind']}: {name})"
        notify.notify("Jarvis — folder changes", msg)
