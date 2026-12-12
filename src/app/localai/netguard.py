"""Outbound network blocking.

Layer 1 (always available): an in-process guard that makes every socket
connection from this Python process to a non-loopback address fail.
Layer 2 (optional, needs admin once): Windows Firewall outbound-block rules for
Jarvis.exe and llama-server.exe, so the block holds at the OS level too.
"""
import contextlib
import ctypes
import ipaddress
import socket
import subprocess
import sys
import threading
from pathlib import Path

RULE_PREFIX = "Jarvis block outbound"

_enabled = False
# Thread-local scoped exception: inside allow_outbound() on this thread, the
# in-process guard permits outbound so an explicit, user-initiated fetch (e.g.
# reading a link you pasted) can go through while everything else stays blocked.
_scope = threading.local()
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_getaddrinfo = socket.getaddrinfo


class OutboundBlocked(OSError):
    pass


def _allowed_now() -> bool:
    return getattr(_scope, "allow", False)


def allowed_now() -> bool:
    """Public: is outbound currently permitted on this thread (inside allow_outbound())."""
    return _allowed_now()


@contextlib.contextmanager
def allow_outbound():
    """Permit outbound on the current thread for the duration of the block.

    Use only for explicit, user-initiated requests (reading a pasted link). The
    global block is unchanged for every other thread and every other call.
    """
    prev = getattr(_scope, "allow", False)
    _scope.allow = True
    try:
        yield
    finally:
        _scope.allow = prev


def _is_local(host) -> bool:
    if host in ("localhost", "", None):
        return True
    try:
        ip = ipaddress.ip_address(str(host).split("%")[0])
        return ip.is_loopback
    except ValueError:
        return False  # a hostname that is not "localhost"


def _check(address):
    if not _enabled or _allowed_now():
        return
    if isinstance(address, tuple) and address and not _is_local(address[0]):
        raise OutboundBlocked(f"Outbound network blocked by Jarvis: {address[0]}")


def _connect(self, address):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        _check(address)
    return _orig_connect(self, address)


def _connect_ex(self, address):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        _check(address)
    return _orig_connect_ex(self, address)


def _getaddrinfo(host, *args, **kwargs):
    if _enabled and not _allowed_now() and not _is_local(host):
        raise OutboundBlocked(f"Outbound DNS lookup blocked by Jarvis: {host}")
    return _orig_getaddrinfo(host, *args, **kwargs)


socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex
socket.getaddrinfo = _getaddrinfo


def set_blocked(on: bool) -> None:
    global _enabled
    _enabled = bool(on)


def is_blocked() -> bool:
    return _enabled


# --- Windows Firewall layer -------------------------------------------------

def _program_paths(engine_dir: Path) -> list[str]:
    progs = [str(engine_dir / "llama-server.exe")]
    if getattr(sys, "frozen", False):
        progs.append(sys.executable)
    return progs


def firewall_status(engine_dir: Path) -> dict:
    """Which of our programs already have an enabled outbound-block rule."""
    ps = (f"Get-NetFirewallRule -DisplayName '{RULE_PREFIX}*' -ErrorAction SilentlyContinue | "
          "Where-Object Enabled -eq 'True' | Get-NetFirewallApplicationFilter | "
          "Select-Object -ExpandProperty Program")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                             text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {"available": False, "programs": {}}
    have = {line.strip().lower() for line in out.splitlines() if line.strip()}
    return {"available": True,
            "programs": {p: (p.lower() in have) for p in _program_paths(engine_dir)}}


def firewall_apply(engine_dir: Path, enable: bool) -> bool:
    """Add or remove the rules. Shows one UAC prompt; returns True if launched."""
    lines = [f"Get-NetFirewallRule -DisplayName '{RULE_PREFIX}*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule"]
    if enable:
        for i, prog in enumerate(_program_paths(engine_dir)):
            safe = prog.replace("'", "''")
            lines.append(f"New-NetFirewallRule -DisplayName '{RULE_PREFIX} {i}' -Direction Outbound "
                         f"-Program '{safe}' -Action Block -RemoteAddress Internet,Intranet,LocalSubnet | Out-Null")
    script = "; ".join(lines)
    params = f'-NoProfile -WindowStyle Hidden -Command "{script}"'
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", params, None, 0)
    return rc > 32
