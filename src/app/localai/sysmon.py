"""Lightweight system stats for the HUD — GPU/VRAM via nvidia-smi, no extra deps."""
import ctypes
import shutil
import subprocess
import time

_NA = {"gpu_util": None, "gpu_temp": None, "vram_used": None, "vram_total": None, "gpu_name": None}

_TTL = 1.0                       # coalesce bursts of calls within this window (seconds)
_cache = {"t": 0.0, "data": None}


def gpu() -> dict:
    """Return GPU utilisation and VRAM (MiB) from nvidia-smi, or Nones if unavailable.
    Results are cached briefly so overlapping callers don't each spawn nvidia-smi."""
    now = time.monotonic()
    if _cache["data"] is not None and now - _cache["t"] < _TTL:
        return dict(_cache["data"])
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total,name",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        line = out.splitlines()[0]
        util, temp, used, total, name = [p.strip() for p in line.split(",", 4)]
        data = {"gpu_util": int(float(util)), "gpu_temp": int(float(temp)),
                "vram_used": int(float(used)), "vram_total": int(float(total)), "gpu_name": name}
    except Exception:
        data = dict(_NA)
    _cache["t"], _cache["data"] = now, data
    return dict(data)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _ram():
    """(total_mb, used_mb, load_pct) of physical RAM, or (None, None, None)."""
    try:
        m = _MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            total = m.ullTotalPhys / (1024 * 1024)
            used = (m.ullTotalPhys - m.ullAvailPhys) / (1024 * 1024)
            return int(total), int(used), int(m.dwMemoryLoad)
    except Exception:
        pass
    return None, None, None


def health() -> dict:
    """A one-shot snapshot for briefings and threshold alerts: GPU temp/util/VRAM
    (reusing the cached gpu() call), physical RAM, and free space on C:."""
    g = gpu()
    ram_total, ram_used, ram_pct = _ram()
    disk_free_gb = disk_total_gb = disk_pct = None
    try:
        du = shutil.disk_usage("C:\\")
        disk_total_gb = round(du.total / (1024 ** 3), 1)
        disk_free_gb = round(du.free / (1024 ** 3), 1)
        disk_pct = int(du.used / du.total * 100)
    except Exception:
        pass
    return {"gpu_temp": g.get("gpu_temp"), "gpu_util": g.get("gpu_util"),
            "vram_used": g.get("vram_used"), "vram_total": g.get("vram_total"),
            "ram_total_mb": ram_total, "ram_used_mb": ram_used, "ram_pct": ram_pct,
            "disk_free_gb": disk_free_gb, "disk_total_gb": disk_total_gb, "disk_pct": disk_pct}
