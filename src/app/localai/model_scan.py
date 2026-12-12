"""Find .gguf models in the configured folders and describe the drive they are on."""
import json
import re
import subprocess
import threading
from pathlib import Path

from . import paths

_SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)
_drive_cache: dict[str, dict] | None = None
_CACHE_FILE = paths.DATA / "drive_info.json"


def _query_drives() -> dict[str, dict]:
    """Ask Windows which drive letters are NVMe/SSD/HDD (PowerShell: takes seconds)."""
    ps = ("Get-Partition | Where-Object DriveLetter | ForEach-Object { $n=$_.DiskNumber; "
          "$d = Get-PhysicalDisk | Where-Object DeviceId -eq \"$n\"; "
          "'{0}|{1}|{2}|{3}' -f $_.DriveLetter, $d.MediaType, $d.BusType, $d.FriendlyName }")
    info = {}
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                             timeout=30, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        for line in out.splitlines():
            parts = line.strip().split("|")
            if len(parts) == 4 and parts[0]:
                letter, media, bus, name = parts
                kind = "NVMe SSD" if bus == "NVMe" else ("SSD" if media == "SSD" else
                                                         ("HDD" if media == "HDD" else (bus or "Unknown")))
                info[letter.upper()] = {"kind": kind, "name": name}
    except (OSError, subprocess.TimeoutExpired):
        pass
    return info


def _save_drives(info: dict) -> None:
    try:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(info), "utf-8")
    except OSError:
        pass


def _refresh_drives() -> None:
    info = _query_drives()
    if info:
        _save_drives(info)
        if _drive_cache is not None:
            _drive_cache.update(info)


def _drive_info() -> dict[str, dict]:
    """Map drive letter -> {kind, name}. The PowerShell query is slow, so the app shows
    the answer saved last run immediately and refreshes it in the background."""
    global _drive_cache
    if _drive_cache is not None:
        return _drive_cache
    try:
        cached = json.loads(_CACHE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        cached = None
    if isinstance(cached, dict) and cached:
        _drive_cache = cached
        threading.Thread(target=_refresh_drives, daemon=True).start()
        return _drive_cache
    _drive_cache = _query_drives()
    if _drive_cache:
        _save_drives(_drive_cache)
    return _drive_cache


def model_id_for(path: Path) -> str:
    name = path.name
    m = _SPLIT.search(name)
    if m:
        name = name[: m.start()]
    return re.sub(r"\.gguf$", "", name, flags=re.I)


def sibling_mmproj(model_path) -> str:
    """Path to the multimodal projector (an *mmproj*.gguf) sitting in the same folder as
    a model file, or "" if none. Dropping such a file next to a vision-capable model is
    enough to let it see images — no manual configuration needed."""
    try:
        parent = Path(model_path).parent
    except (TypeError, ValueError, OSError):
        return ""
    cands = sorted(p for p in parent.glob("*.gguf") if "mmproj" in p.name.lower())
    return str(cands[0]) if cands else ""


def scan(folders: list[str]) -> list[dict]:
    drives = _drive_info()
    found: dict[str, dict] = {}
    for folder in folders:
        root = Path(folder)
        if not root.is_dir():
            continue
        for p in root.rglob("*.gguf"):
            low = p.name.lower()
            if "mmproj" in low:
                continue  # vision projector, not a chat model
            m = _SPLIT.search(p.name)
            if m and m.group(1) != "00001":
                continue  # later shards load automatically from shard 1
            size = p.stat().st_size
            if m:  # total size of all shards
                size = sum(s.stat().st_size for s in p.parent.glob(_SPLIT.sub("-*-of-" + m.group(2) + ".gguf", p.name)))
            letter = (p.drive or "?").rstrip(":").upper()
            d = drives.get(letter, {"kind": "Unknown", "name": ""})
            mid = model_id_for(p)
            found.setdefault(mid, {
                "id": mid,
                "path": str(p),
                "filename": p.name,
                "size_bytes": size,
                "drive": f"{letter}:",
                "drive_kind": d["kind"],
                "drive_name": d["name"],
                "mmproj_detected": sibling_mmproj(p),  # auto-found vision projector, if any
            })
    return sorted(found.values(), key=lambda x: x["id"].lower())
