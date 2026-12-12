r"""External app linking (Module 13) — Discord Rich Presence + Medal + custom apps.

Discord: uses Rich Presence over the local Discord IPC pipe (\\.\pipe\discord-ipc-N).
  This is fully local — it talks only to the Discord desktop client already running
  on this PC, no bot and no Discord servers. It does need a one-time free
  "application" id from the Discord developer portal so the presence has a name.
Medal: Medal.tv exposes no official local API for third-party apps, so linking is
  informational only; we just detect whether it is installed/running.
Custom: user-added apps (name + path) Jarvis can launch locally.

All network-free. Every call is guarded so nothing here can crash the app.
"""
import json
import logging
import os
import shutil
import struct
import threading
import time

log = logging.getLogger("localai.applinks")

_OP_HANDSHAKE = 0
_OP_FRAME = 1
_OP_CLOSE = 2


class DiscordRPC:
    """Minimal Discord Rich Presence IPC client (Windows named pipe, no deps)."""

    def __init__(self):
        self._pipe = None
        self._client_id = None
        self._lock = threading.Lock()

    @staticmethod
    def pipe_available() -> bool:
        for i in range(10):
            if os.path.exists(rf"\\.\pipe\discord-ipc-{i}"):
                return True
        return False

    def connected(self) -> bool:
        return self._pipe is not None

    def _send(self, op, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        self._pipe.write(struct.pack("<II", op, len(data)) + data)
        self._pipe.flush()
        self._read()  # discard the response frame

    def _read(self):
        try:
            header = self._pipe.read(8)
            if len(header) < 8:
                return None
            _, length = struct.unpack("<II", header)
            return self._pipe.read(length)
        except Exception:
            return None

    def connect(self, client_id: str) -> bool:
        with self._lock:
            self.disconnect()
            cid = (client_id or "").strip()
            if not cid:
                return False
            for i in range(10):
                path = rf"\\.\pipe\discord-ipc-{i}"
                if not os.path.exists(path):
                    continue
                try:
                    self._pipe = open(path, "r+b")  # noqa: SIM115 - long-lived handle
                    self._send(_OP_HANDSHAKE, {"v": 1, "client_id": cid})
                    self._client_id = cid
                    return True
                except Exception:
                    self._pipe = None
                    continue
            return False

    def set_activity(self, state: str, details: str) -> bool:
        with self._lock:
            if not self._pipe:
                return False
            try:
                self._send(_OP_FRAME, {
                    "cmd": "SET_ACTIVITY",
                    "args": {"pid": os.getpid(),
                             "activity": {"state": state[:128], "details": details[:128],
                                          "timestamps": {"start": int(time.time())}}},
                    "nonce": str(time.time()),
                })
                return True
            except Exception:
                log.exception("discord set_activity failed")
                return False

    def disconnect(self):
        if self._pipe:
            try:
                self._send(_OP_CLOSE, {})
            except Exception:
                pass
            try:
                self._pipe.close()
            except Exception:
                pass
        self._pipe = None
        self._client_id = None


def medal_present() -> bool:
    """Best-effort check for a local Medal install (no official API to link to)."""
    appdata = os.environ.get("LOCALAPPDATA", "")
    candidates = [os.path.join(appdata, "Medal"), os.path.join(appdata, "Programs", "Medal")]
    if any(os.path.isdir(c) for c in candidates):
        return True
    return shutil.which("Medal") is not None


class AppLinks:
    """Owns the Discord RPC connection and reflects link status to the UI."""

    def __init__(self, settings, api=None):
        self._settings = settings
        self._api = api
        self.discord = DiscordRPC()

    def _cfg(self):
        return self._settings.get("apps") or {}

    def start(self):
        cfg = self._cfg()
        if cfg.get("enabled") and cfg.get("discord_rpc"):
            self.connect_discord()

    def connect_discord(self) -> bool:
        cfg = self._cfg()
        ok = self.discord.connect(cfg.get("discord_client_id", ""))
        if ok:
            self.update_presence("Idle", "Local AI assistant")
        return ok

    def disconnect_discord(self):
        self.discord.disconnect()

    def update_presence(self, state: str, details: str):
        if self.discord.connected():
            self.discord.set_activity(state, details)

    def status(self) -> dict:
        return {
            "discord_installed": DiscordRPC.pipe_available(),
            "discord_connected": self.discord.connected(),
            "medal_installed": medal_present(),
        }

    def stop(self):
        try:
            self.discord.disconnect()
        except Exception:
            pass
