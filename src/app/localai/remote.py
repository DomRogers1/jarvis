"""Remote access: a small HTTP server that lets the user watch Jarvis and message
it from their phone, while the model stays on this PC.

Design & safety
---------------
* Inbound only. It bind/listen/accepts connections; it never dials out, so
  netguard (which patches outbound connect) does not touch it and it runs fine
  with the offline lock on.
* Private by default. It binds to the Tailscale interface (100.x) when Tailscale
  is up, else to 127.0.0.1 — never to a public address unless the user explicitly
  picks "lan". Nothing is ever exposed to the public internet by this module.
* Token-gated. Every request needs the bearer token (secrets.token_urlsafe). A
  handful of bad tokens from one IP triggers a short lockout.
* It drives the SAME api the desktop UI drives (send / confirm / stop / kill), so
  the phone is just a thin window: no second copy of the model, no new agent path.
  Remote approvals use the exact confirm_id/Event handshake the desktop uses.

The autonomous agent cannot reach this module; only the human on the phone does.
"""
import base64
import ctypes
import hmac
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _tailscale_exe() -> str | None:
    """Path to tailscale.exe if it's installed, else None."""
    exe = shutil.which("tailscale")
    if exe:
        return exe
    cand = r"C:\Program Files\Tailscale\tailscale.exe"
    return cand if os.path.exists(cand) else None


def tailscale_ip() -> str | None:
    """This PC's Tailscale IPv4 (100.x) if Tailscale is installed and up, else None."""
    exe = _tailscale_exe()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True, timeout=5,
                             creationflags=_CREATE_NO_WINDOW)
        for line in out.stdout.decode("utf-8", "ignore").splitlines():
            ip = line.strip()
            if ip.startswith("100."):
                return ip
    except Exception:
        pass
    return None


# The exact command to open the firewall for the phone, shown in diagnostics and docs.
# Self-elevating (pops UAC); scoped to the tailnet only (100.64.0.0/10), Private profile.
_FIREWALL_FIX = (
    "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-Command',"
    "\"New-NetFirewallRule -DisplayName 'Jarvis Remote (Tailscale)' -Direction Inbound "
    "-Action Allow -Protocol TCP -LocalPort {port} -Profile Private -RemoteAddress 100.64.0.0/10\""
)


def _firewall_rule_present(port: int) -> str:
    """Best-effort check for a Windows Firewall inbound-allow rule covering `port`.

    Returns 'ok', 'missing', or 'unknown' (couldn't determine). This is the #1 reason
    a correctly-bound server is unreachable from the phone. Reading firewall rules does
    not need admin (creating them does), so this is safe to run from the app.
    """
    if os.name != "nt":
        return "unknown"
    # Check for our own "Jarvis Remote (Tailscale)" rule (what the fix command creates) and
    # confirm it is enabled, inbound-allow, and scoped to THIS TCP port. Rule-first, because
    # the port-first `Get-NetFirewallPortFilter -Protocol TCP | ?{LocalPort -eq ...}` pipe is
    # unreliable (returns nothing even when a matching rule exists). If someone opened the
    # port under a different rule name we'll say "missing" and suggest the command — harmless,
    # since re-running it just (re)creates the named rule.
    ps = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"$p='{int(port)}';$ok=$false;"
        "$n=Get-NetFirewallRule -DisplayName 'Jarvis Remote (Tailscale)'|"
        "?{$_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow'};"
        "foreach($x in $n){$pf=$x|Get-NetFirewallPortFilter;"
        "if($pf.Protocol -eq 'TCP' -and ($pf.LocalPort -eq $p -or $pf.LocalPort -eq 'Any')){$ok=$true}};"
        "if($ok){'OK'}else{'NONE'}"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, timeout=15, creationflags=_CREATE_NO_WINDOW)
        txt = out.stdout.decode("utf-8", "ignore")
        if "OK" in txt:
            return "ok"
        if "NONE" in txt:
            return "missing"
    except Exception:
        pass
    return "unknown"


def _resolve_bind(mode: str) -> tuple[str, str | None]:
    """Return (host_to_bind, tailscale_ip_or_None) for the chosen mode."""
    if mode == "localhost":
        return "127.0.0.1", None
    if mode == "lan":
        return "0.0.0.0", tailscale_ip()
    ts = tailscale_ip()                      # default: "tailscale"
    return (ts or "127.0.0.1"), ts


class _KeepAwake:
    """Keep Windows from sleeping while remote access is on, so the phone can always
    reach this PC. Uses SetThreadExecutionState (system-required, not display), and a
    daemon thread re-asserts it every 45s because the request is per-thread and is
    dropped if the thread that set it exits. No-op on non-Windows / if the call fails."""
    _ES_CONTINUOUS = 0x80000000
    _ES_SYSTEM_REQUIRED = 0x00000001

    def __init__(self):
        self._on = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _apply(self, keep: bool):
        try:
            flags = self._ES_CONTINUOUS | (self._ES_SYSTEM_REQUIRED if keep else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))
        except Exception:
            pass

    def _loop(self):
        while not self._stop.wait(45):
            self._apply(self._on)
        self._apply(False)

    def set(self, on: bool):
        self._on = bool(on)
        self._apply(self._on)
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="keep-awake", daemon=True)
            self._thread.start()


class RemoteHub:
    """Event fan-out buffer + the HTTP server lifecycle. One per Api."""

    def __init__(self, api):
        self._api = api
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._events: deque = deque(maxlen=600)   # (seq, event_dict)
        self._seq = 0
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._bind_host = "127.0.0.1"
        self._port = 0
        self._tailscale_ip: str | None = None
        self._fails: dict[str, list] = {}         # ip -> [count, blocked_until]
        self._last_seen = 0.0                      # last authenticated request time
        self._keepawake = _KeepAwake()
        self._monitor: threading.Thread | None = None
        self._mon_stop = threading.Event()

    # --- event stream -------------------------------------------------
    def publish(self, event: dict):
        # Hot path: _emit() calls this for every streamed token-flush. When the
        # remote server isn't running there is no phone to receive events, so skip
        # the lock + deque append + notify entirely instead of buffering events no
        # one will read (a phone that connects later loads full state via /state).
        if self._server is None:
            return
        with self._cond:
            self._seq += 1
            self._events.append((self._seq, event))
            self._cond.notify_all()

    def events_since(self, since: int, timeout: float = 25.0):
        deadline = time.time() + timeout
        with self._cond:
            while True:
                out = [e for (s, e) in self._events if s > since]
                if out or time.time() >= deadline:
                    return out, self._seq
                self._cond.wait(timeout=max(0.1, deadline - time.time()))

    # --- auth / lockout ----------------------------------------------
    def _token(self) -> str:
        return self._api._settings.get("remote", "token", "") or ""

    def check_auth(self, ip: str, presented: str) -> bool:
        now = time.time()
        rec = self._fails.get(ip)
        if rec and rec[1] > now:
            return False                           # still locked out
        tok = self._token()
        ok = bool(tok) and bool(presented) and hmac.compare_digest(str(presented), tok)
        if ok:
            self._fails.pop(ip, None)
            self._last_seen = now
            return True
        cnt = (rec[0] if rec else 0) + 1
        self._fails[ip] = [cnt, now + (300 if cnt >= 8 else 0)]
        return False

    def connected_recently(self) -> bool:
        return (time.time() - self._last_seen) < 90

    # --- lifecycle ----------------------------------------------------
    def status(self) -> dict:
        s = self._api._settings
        enabled = bool(s.get("remote", "enabled", False))
        mode = s.get("remote", "bind", "tailscale")
        port = int(s.get("remote", "port", 8765) or 8765)
        running = self._server is not None
        ts = self._tailscale_ip if running else tailscale_ip()
        host = self._bind_host if running else _resolve_bind(mode)[0]
        shown = ts or ("127.0.0.1" if host in ("127.0.0.1", "0.0.0.0") else host)
        token = self._token()
        url = f"http://{shown}:{port}/?k={token}" if token else ""
        return {
            "enabled": enabled, "running": running, "bind": mode, "port": port,
            "host": host, "tailscale_ip": ts, "tailscale_up": bool(ts),
            "url": url, "token": token, "connected": self.connected_recently(),
            "keep_awake": bool(s.get("remote", "keep_awake", True)),
        }

    def start(self) -> dict:
        self._fails.clear()          # enabling/restarting clears any IP lockouts
        self._bind()
        self._apply_keepawake()
        self._start_monitor()
        return self.status()

    def _bind(self):
        """(Re)create the HTTP server on the address for the current bind mode.

        Safe to call repeatedly: it tears down any existing server first. Kept
        separate from start() so the rebind monitor can switch addresses (e.g.
        when Tailscale finishes connecting after launch) without disturbing the
        monitor thread or the keep-awake state.
        """
        self._stop_server()
        s = self._api._settings
        if not s.get("remote", "token", ""):
            s.update("remote", {"token": secrets.token_urlsafe(24)})
        mode = s.get("remote", "bind", "tailscale")
        port = int(s.get("remote", "port", 8765) or 8765)
        host, ts = _resolve_bind(mode)
        httpd = ThreadingHTTPServer((host, port), _Handler)
        httpd.daemon_threads = True
        httpd.hub = self
        httpd.api = self._api
        self._server = httpd
        self._bind_host, self._port, self._tailscale_ip = host, port, ts
        self._thread = threading.Thread(target=httpd.serve_forever,
                                        name="remote-http", daemon=True)
        self._thread.start()

    def _stop_server(self):
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self._thread = None

    def stop(self):
        self._mon_stop.set()
        self._stop_server()
        self._keepawake.set(False)

    # --- rebind monitor ----------------------------------------------
    def _start_monitor(self):
        if self._monitor and self._monitor.is_alive():
            return
        self._mon_stop.clear()
        self._monitor = threading.Thread(target=self._monitor_loop,
                                         name="remote-monitor", daemon=True)
        self._monitor.start()

    def _monitor_loop(self):
        # Tailscale often finishes connecting AFTER the app launches, so the
        # server can start bound to 127.0.0.1 (unreachable from the phone) and
        # stay there. Watch for the Tailscale address appearing (or changing)
        # and rebind to it automatically, so the remote link works without the
        # user toggling anything.
        while not self._mon_stop.wait(20):
            try:
                if self._server is None:
                    continue
                if self._api._settings.get("remote", "bind", "tailscale") != "tailscale":
                    continue
                ts = tailscale_ip()
                if ts and ts != self._bind_host:
                    self._bind()
            except Exception:
                pass

    # --- keep-awake ---------------------------------------------------
    def _apply_keepawake(self):
        s = self._api._settings
        keep = (bool(s.get("remote", "enabled", False))
                and bool(s.get("remote", "keep_awake", True))
                and self._server is not None)
        self._keepawake.set(keep)

    def set_keepawake(self, on: bool) -> dict:
        self._api._settings.update("remote", {"keep_awake": bool(on)})
        self._apply_keepawake()
        return self.status()

    # --- diagnostics ("Test connection") ------------------------------
    def diagnose(self) -> dict:
        s = self._api._settings
        mode = s.get("remote", "bind", "tailscale")
        port = int(s.get("remote", "port", 8765) or 8765)
        ts = tailscale_ip()
        checks = []

        def add(label, ok, detail=""):
            checks.append({"label": label, "ok": bool(ok), "detail": detail})

        enabled = bool(s.get("remote", "enabled", False))
        add("Remote access enabled", enabled, "" if enabled else "Turn on the toggle above.")
        running = self._server is not None
        add("Server running", running, "" if running else "Enable remote access to start it.")
        installed = (ts is not None) or (_tailscale_exe() is not None)
        add("Tailscale installed", installed,
            "" if installed else "Install Tailscale from tailscale.com, then sign in on this PC.")
        if mode == "tailscale":
            add("Tailscale connected", bool(ts),
                (ts or "") if ts else "Open Tailscale and sign in on this PC (and on your phone).")
        host = self._bind_host if running else _resolve_bind(mode)[0]
        probe = "127.0.0.1" if host in ("0.0.0.0", "") else host
        reachable, rdetail = False, ""
        try:
            with socket.create_connection((probe, port), timeout=1.5):
                reachable = True
        except Exception as e:
            rdetail = f"Nothing is accepting connections on {probe}:{port} ({type(e).__name__})."
        add("Server reachable", reachable, "" if reachable else rdetail)
        if mode == "tailscale":
            fw = _firewall_rule_present(port)
            if fw == "missing":
                add(f"Firewall allows port {port}", False,
                    "Windows Firewall has no inbound rule for this port, so phones on your "
                    "tailnet can't reach this PC (the connection is silently dropped). In "
                    "PowerShell, run this and approve the admin prompt:  "
                    + _FIREWALL_FIX.format(port=port))
            elif fw == "unknown":
                add(f"Firewall allows port {port}", True,
                    "Couldn't verify the firewall rule automatically. If the phone can't "
                    "connect, run this in PowerShell (approve the admin prompt):  "
                    + _FIREWALL_FIX.format(port=port))
            else:
                add(f"Firewall allows port {port}", True, "")
        add("Access token set", bool(self._token()),
            "" if self._token() else 'Press "New token" to create one.')
        now = time.time()
        locked = [rec for rec in self._fails.values() if rec[1] > now]
        if locked:
            remain = int(max(r[1] for r in locked) - now)
            add("No device locked out", False,
                f"{len(locked)} device(s) are temporarily blocked after too many bad token "
                f"attempts. Wait about {remain}s, or toggle remote access off and on to clear "
                "it now — then reopen the link by scanning the QR (don't hand-type the token).")
        else:
            add("No device locked out", True, "")
        phone = self.connected_recently()
        add("Phone connected recently", phone,
            "A phone checked in within the last 90s." if phone else "No phone has connected yet (this is fine).")
        core = [c for c in checks if c["label"] != "Phone connected recently"]
        return {"ok": all(c["ok"] for c in core), "checks": checks, "url": self.status().get("url", "")}


# -----------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    server_version = "JarvisRemote/1.0"

    def log_message(self, *a):          # keep the console quiet
        pass

    # --- helpers ------------------------------------------------------
    @property
    def _hub(self) -> RemoteHub:
        return self.server.hub

    @property
    def _api(self):
        return self.server.api

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "?"

    def _presented_token(self, qs: dict) -> str:
        h = self.headers.get("Authorization", "")
        if h.startswith("Bearer "):
            return h[7:].strip()
        return (qs.get("k", [""])[0] or "").strip()

    def _authed(self, qs: dict) -> bool:
        return self._hub.check_auth(self._client_ip(), self._presented_token(qs))

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0") or "0")
            if n <= 0 or n > 1_000_000:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return {}

    # --- GET ----------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path == "/":
            # The page itself is not secret; it reads the token from ?k and uses it
            # for every API call. Still require a token so a blank probe gets nothing.
            if not self._authed(qs):
                self._send(401, b"Unauthorized", "text/plain")
                return
            self._send(200, _PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if not self._authed(qs):
            self._json({"error": "unauthorized"}, 401)
            return
        if u.path == "/state":
            self._json(self._state((qs.get("chat", [""])[0] or "").strip()))
            return
        if u.path == "/events":
            since = int((qs.get("since", ["0"])[0]) or 0)
            evs, seq = self._hub.events_since(since)
            self._json({"events": evs, "seq": seq})
            return
        self._json({"error": "not found"}, 404)

    # --- POST ---------------------------------------------------------
    def do_POST(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if not self._authed(qs):
            self._json({"error": "unauthorized"}, 401)
            return
        body = self._read_json()
        api = self._api
        try:
            if u.path == "/say":
                chat_id = body.get("chat_id") or ""
                if not chat_id:
                    chat_id = api.create_chat().get("id") if hasattr(api, "create_chat") else ""
                res = api.send(chat_id, body.get("text", ""),
                               body.get("model", "auto"), bool(body.get("use_agent")),
                               (body.get("mode") or "normal"))
                res = dict(res or {})
                res["chat_id"] = chat_id
                self._json(res)
                return
            if u.path == "/confirm":
                api.agent_confirm_result(body.get("confirm_id", ""),
                                         bool(body.get("approved")),
                                         body.get("scope", "once"))
                self._json({"ok": True})
                return
            if u.path == "/new":
                self._json(api.create_chat())
                return
            if u.path == "/rename":
                api.rename_chat(body.get("chat_id", ""), (body.get("title") or "").strip())
                self._json({"ok": True})
                return
            if u.path == "/delete":
                api.delete_chat(body.get("chat_id", ""))
                self._json({"ok": True})
                return
            if u.path == "/folder":
                # Pin (typed/pasted PC path) or clear ("") a project folder for a chat.
                # set_chat_folder validates the path exists on the PC and returns
                # {"ok": True, "folder": <abspath>} or {"ok": False, "error": ...}.
                res = api.set_chat_folder(body.get("chat_id", ""), body.get("folder", "") or "")
                self._json(res if isinstance(res, dict) else {"ok": True})
                return
            if u.path == "/stop":
                api.stop()
                self._json({"ok": True})
                return
            if u.path == "/kill":
                api.agent_kill()
                self._json({"ok": True})
                return
        except Exception as e:
            self._json({"ok": False, "error": repr(e)[:200]}, 500)
            return
        self._json({"error": "not found"}, 404)

    # --- trimmed state (never dumps full settings / other secrets) ----
    def _state(self, want_chat: str = "") -> dict:
        api = self._api
        try:
            chats = api.list_chats("")
        except Exception:
            chats = []

        def _cid(c):
            return c.get("id") or c.get("chat_id") or ""

        # Which chat's messages to return: the one the phone asked for (if it still
        # exists), else the most-recent. Lets the phone switch chats from its drawer.
        cur = ""
        if want_chat and any(_cid(c) == want_chat for c in chats):
            cur = want_chat
        elif chats:
            cur = _cid(chats[0])
        crec = next((c for c in chats if _cid(c) == cur), {})

        msgs = []
        if cur:
            try:
                msgs = api.get_messages(cur)
            except Exception:
                msgs = []
        models = []
        try:
            for m in api._models():
                models.append({"id": m["id"], "name": m.get("display_name", m["id"])})
        except Exception:
            pass
        personas = []
        try:
            for p in (api.personas_list() or []):
                personas.append({"id": p.get("id"), "name": p.get("name"),
                                 "system": (p.get("system") or "")[:160]})
        except Exception:
            pass
        try:
            model_choice = api._settings.get("general", "model_choice", "auto") or "auto"
        except Exception:
            model_choice = "auto"
        return {
            "chats": chats, "current": cur, "messages": msgs, "models": models,
            "personas": personas, "model_choice": model_choice,
            "mode": (crec.get("mode") or "normal"), "folder": (crec.get("folder") or ""),
            "busy": bool(getattr(api, "_busy", False)),
            "agent_enabled": bool(api._settings.get("agent", "enabled", False)),
        }


# -----------------------------------------------------------------------
# Home-screen app icon (a small arc-reactor mark). Base64 so it needs no escaping
# when embedded as a data: URI in the page and the web app manifest.
_ICON_SVG_SRC = ("<svg xmlns='http://www.w3.org/2000/svg' width='512' height='512' "
                 "viewBox='0 0 512 512'><rect width='512' height='512' rx='104' fill='#0e0f13'/>"
                 "<circle cx='256' cy='256' r='150' fill='none' stroke='#6ea8fe' stroke-width='30'/>"
                 "<circle cx='256' cy='256' r='64' fill='#6ea8fe'/></svg>")
_APP_ICON = "data:image/svg+xml;base64," + base64.b64encode(_ICON_SVG_SRC.encode("utf-8")).decode("ascii")

# -----------------------------------------------------------------------
# The mobile page. Self-contained: reads ?k=<token>, follows the live event
# stream, renders chat + agent activity, sends messages, answers approvals.
_PAGE_SRC = r"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0e0f13">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Jarvis">
<link rel="apple-touch-icon" href="%APP_ICON%">
<title>Jarvis (remote)</title>
<style>
  :root{--bg:#0e0f13;--panel:#171922;--panel2:#1c1f2b;--line:#262a37;--tx:#e7e9ef;
        --dim:#8b90a0;--accent:#6ea8fe;--accent-ink:#06101f;--user:#1f2a44;
        --warn:#3a2a12;--warn-line:#6b4e1a;--danger:#c0392b;--radius:14px}
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;background:var(--bg);color:var(--tx);
    font:15px/1.5 -apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif;
    -webkit-text-size-adjust:100%}
  #app{display:flex;flex-direction:column;height:100dvh;overflow:hidden}

  /* ---- header ---- */
  header{display:flex;align-items:center;gap:8px;padding:9px 10px;
    padding-top:calc(9px + env(safe-area-inset-top));
    background:var(--panel);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5}
  .brand{font-size:16px;font-weight:650;letter-spacing:.2px}
  .dot{width:9px;height:9px;border-radius:50%;background:#555;flex:none;transition:background .2s}
  .dot.on{background:#39d98a}.dot.busy{background:#ffcc4d}
  .sp{flex:1}
  .icon{display:inline-flex;align-items:center;justify-content:center;width:38px;height:38px;
    padding:0;border-radius:10px;background:transparent;border:1px solid transparent;color:var(--tx);
    cursor:pointer;flex:none}
  .icon:active{background:var(--panel2)}
  .icon svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:2;
    stroke-linecap:round;stroke-linejoin:round}
  .icon.on,.icon.active{color:var(--accent);border-color:var(--accent)}
  .icon.dan{color:#ff8a80}
  .icon.dan:active{background:rgba(192,57,43,.18)}
  select#model{max-width:42vw;font:inherit;font-size:13px;color:var(--tx);background:var(--panel2);
    border:1px solid var(--line);border-radius:10px;padding:8px 9px;appearance:none;
    -webkit-appearance:none}

  /* ---- mode bar ---- */
  #modebar{display:flex;gap:7px;overflow-x:auto;padding:8px 10px;background:var(--panel);
    border-bottom:1px solid var(--line);scrollbar-width:none;-webkit-overflow-scrolling:touch}
  #modebar::-webkit-scrollbar{display:none}
  .mode{flex:none;font:inherit;font-size:13px;color:var(--dim);background:var(--panel2);
    border:1px solid var(--line);border-radius:999px;padding:6px 13px;cursor:pointer;white-space:nowrap}
  .mode.active{color:var(--accent-ink);background:var(--accent);border-color:var(--accent);font-weight:600}

  button{font:inherit;color:var(--tx);background:var(--panel2);border:1px solid var(--line);
    border-radius:10px;padding:9px 13px;cursor:pointer}
  button.pri{background:var(--accent);color:var(--accent-ink);border-color:var(--accent);font-weight:600}
  button.gho{background:transparent}
  button.dan{background:var(--danger);border-color:var(--danger);color:#fff}
  button:disabled{opacity:.5}
  button.mini{padding:6px 10px;font-size:13px;border-radius:9px}

  /* ---- log ---- */
  #log{flex:1;overflow-y:auto;padding:14px 12px 4px;display:flex;flex-direction:column;gap:14px;
    -webkit-overflow-scrolling:touch}
  .welcome{margin:auto;text-align:center;color:var(--dim);max-width:420px;padding:24px}
  .welcome h1{color:var(--tx);font-size:22px;margin:0 0 8px;font-weight:650}
  .row{display:flex;flex-direction:column;gap:4px;max-width:100%}
  .row.user{align-items:flex-end}
  .role{font-size:11.5px;letter-spacing:.4px;text-transform:uppercase;color:var(--dim);font-weight:600}
  .bubble{max-width:88%;padding:10px 13px;border-radius:var(--radius);background:var(--user);
    white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}
  .md{max-width:92%;background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);
    padding:11px 14px}
  .md.cursor::after{content:"\258C";color:var(--accent);animation:blink 1s steps(1) infinite;margin-left:1px}
  @keyframes blink{50%{opacity:0}}
  .md>*:first-child{margin-top:0}.md>*:last-child{margin-bottom:0}
  .md p{margin:.5em 0}
  .md h3{font-size:17px;margin:.7em 0 .3em}.md h4{font-size:15px;margin:.7em 0 .3em}
  .md h5{font-size:14px;margin:.7em 0 .3em}
  .md ul,.md ol{margin:.4em 0;padding-left:1.4em}.md li{margin:.15em 0}
  .md code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:13px;
    background:#0c0d12;border:1px solid var(--line);border-radius:5px;padding:1px 5px}
  .md blockquote{margin:.5em 0;padding:2px 12px;border-left:3px solid var(--line);color:var(--dim)}
  .md hr{border:none;border-top:1px solid var(--line);margin:.8em 0}
  .md .lnk{color:var(--accent);text-decoration:underline;cursor:pointer;word-break:break-all}
  .cb{margin:.6em 0;border:1px solid var(--line);border-radius:10px;overflow:hidden;background:#0c0d12}
  .cbh{display:flex;align-items:center;justify-content:space-between;padding:5px 10px;
    background:#13151d;border-bottom:1px solid var(--line);font-size:11.5px;color:var(--dim)}
  .cbh .copy{font:inherit;font-size:11.5px;padding:3px 9px;border-radius:7px;background:var(--panel2);
    border:1px solid var(--line);color:var(--tx)}
  .cb pre{margin:0;padding:11px;overflow-x:auto;-webkit-overflow-scrolling:touch}
  .cb code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:13px;
    background:none;border:none;padding:0;white-space:pre}
  details.think{margin-bottom:8px;border:1px dashed var(--line);border-radius:10px;padding:2px 10px;
    background:#101219}
  details.think summary{cursor:pointer;color:var(--dim);font-size:13px;padding:5px 0}
  details.think .md{background:none;border:none;padding:4px 0;color:var(--dim)}
  .meta{font-size:12px;color:var(--dim);display:flex;gap:10px;flex-wrap:wrap;padding-left:2px}
  .meta .err{color:#ff8a80}
  .act{align-self:stretch;font-size:12.5px;color:var(--dim);border-left:3px solid var(--line);
    padding:5px 11px;background:#101219;border-radius:8px;white-space:pre-wrap;word-break:break-word}
  .act .t{color:var(--accent);font-weight:600}
  .act.err{color:#ff8a80;border-left-color:var(--danger)}

  /* ---- approval ---- */
  .confirm{margin:0 12px;background:var(--warn);border:1px solid var(--warn-line);border-radius:12px;
    padding:12px;display:none}
  .confirm.show{display:block}
  .confirm h4{margin:0 0 6px;font-size:15px}
  .confirm pre{white-space:pre-wrap;word-break:break-word;margin:6px 0;font-size:13px;color:#ffe7b0;
    font-family:ui-monospace,Consolas,monospace}
  .confirm .btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}

  /* ---- composer ---- */
  footer{background:var(--panel);border-top:1px solid var(--line);padding:8px 10px;
    padding-bottom:calc(8px + env(safe-area-inset-bottom))}
  .folderchip{display:inline-flex;align-items:center;gap:7px;max-width:100%;margin-bottom:7px;
    padding:5px 9px;background:var(--panel2);border:1px solid var(--line);border-radius:999px;
    font-size:13px;color:var(--tx)}
  .folderchip .nm{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:60vw}
  .folderchip .x{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;
    border-radius:50%;background:transparent;border:none;color:var(--dim);cursor:pointer;font-size:16px;padding:0}
  .toolrow{display:flex;gap:12px;align-items:center;margin-bottom:7px;font-size:13px;color:var(--dim)}
  .toolrow label{display:flex;gap:6px;align-items:center;cursor:pointer}
  .toolrow .pinbtn{margin-left:auto;background:transparent;border:1px solid var(--line);
    padding:5px 10px;font-size:13px;color:var(--dim)}
  .toolrow .pinbtn.active{color:var(--accent);border-color:var(--accent)}
  .crow{display:flex;gap:8px;align-items:flex-end}
  textarea{flex:1;resize:none;max-height:140px;background:var(--bg);color:var(--tx);
    border:1px solid var(--line);border-radius:12px;padding:11px 12px;font:inherit}
  textarea:focus,select:focus{outline:none;border-color:var(--accent)}
  #send{align-self:stretch;min-width:72px}
  .err-banner{background:#3a1414;color:#ffb4ab;padding:9px 12px;font-size:13px;display:none}
  .err-banner.show{display:block}

  /* ---- chat drawer ---- */
  .backdrop{position:fixed;inset:0;background:rgba(0,0,0,.5);opacity:0;pointer-events:none;
    transition:opacity .2s;z-index:20}
  .backdrop.show{opacity:1;pointer-events:auto}
  .drawer{position:fixed;top:0;left:0;bottom:0;width:min(84vw,340px);background:var(--panel);
    border-right:1px solid var(--line);transform:translateX(-102%);transition:transform .22s ease;
    z-index:21;display:flex;flex-direction:column;
    padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom)}
  .drawer.show{transform:none}
  .dhead{display:flex;align-items:center;gap:10px;padding:14px 14px 10px;border-bottom:1px solid var(--line)}
  .dhead b{flex:1;font-size:16px}
  #chatlist{list-style:none;margin:0;padding:8px;overflow-y:auto;flex:1}
  #chatlist li{display:flex;align-items:center;gap:6px;padding:9px 10px;border-radius:10px;cursor:pointer}
  #chatlist li.active{background:var(--panel2)}
  #chatlist li .title{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  #chatlist li .mini{opacity:0;background:transparent;border:none;color:var(--dim);padding:4px 6px;font-size:13px}
  #chatlist li.active .mini,#chatlist li .mini.armed{opacity:1}
  #chatlist li .mini.armed{color:var(--danger)}
  #chatlist .empty{color:var(--dim);padding:14px 10px;cursor:default}

  /* ---- pin dialog ---- */
  .modal{position:fixed;inset:0;display:none;align-items:center;justify-content:center;
    background:rgba(0,0,0,.55);z-index:30;padding:18px}
  .modal.show{display:flex}
  .modal .card{width:100%;max-width:440px;background:var(--panel);border:1px solid var(--line);
    border-radius:14px;padding:16px}
  .modal h4{margin:0 0 4px;font-size:16px}
  .modal .hint{color:var(--dim);font-size:13px;margin:0 0 10px}
  .modal input{width:100%;background:var(--bg);color:var(--tx);border:1px solid var(--line);
    border-radius:10px;padding:10px;font:inherit;font-family:ui-monospace,Consolas,monospace;font-size:13px}
  .modal .btns{display:flex;gap:8px;justify-content:flex-end;margin-top:12px}
</style></head>
<body><div id="app">
  <header>
    <button class="icon" id="menu" title="Chats" aria-label="Chats">
      <svg viewBox="0 0 24 24"><path d="M3 6h18M3 12h18M3 18h18"/></svg></button>
    <span class="dot" id="dot"></span>
    <b class="brand">Jarvis</b>
    <span class="sp"></span>
    <select id="model" title="Model (Auto lets the PC router choose)"></select>
    <button class="icon" id="call" title="Hands-free voice mode" aria-label="Hands-free voice">
      <svg viewBox="0 0 24 24"><path d="M6.6 10.8a15 15 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 11 11 0 0 0 3.5.56 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.3a1 1 0 0 1 1 1 11 11 0 0 0 .56 3.5 1 1 0 0 1-.25 1z"/></svg></button>
    <button class="icon dan" id="kill" title="Stop the agent now" aria-label="Stop">
      <svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></svg></button>
  </header>
  <nav id="modebar" role="tablist" aria-label="Chat mode"></nav>
  <div class="err-banner" id="errb"></div>
  <div id="log"></div>
  <div class="confirm" id="confirm">
    <h4>&#128295; Jarvis wants to run an action</h4>
    <div id="cf-tool"></div><pre id="cf-desc"></pre>
    <div class="btns">
      <button class="gho" id="cf-no">Decline</button>
      <button id="cf-task">Allow for task</button>
      <button class="pri" id="cf-yes">Allow once</button>
    </div>
  </div>
  <footer>
    <div class="folderchip" id="folderchip" hidden></div>
    <div class="toolrow">
      <label><input type="checkbox" id="useagent"> Agent mode (tools on the PC)</label>
      <button class="pinbtn" id="pinbtn" type="button">&#128193; Pin folder</button>
    </div>
    <div class="crow">
      <textarea id="box" rows="1" placeholder="Message Jarvis&#8230;"></textarea>
      <button class="pri" id="send">Send</button>
    </div>
  </footer>

  <div class="backdrop" id="backdrop"></div>
  <aside class="drawer" id="drawer">
    <div class="dhead"><b>Chats</b><button class="pri mini" id="newchat">New chat</button></div>
    <ul id="chatlist"></ul>
  </aside>

  <div class="modal" id="pindlg">
    <div class="card">
      <h4>Pin a project folder</h4>
      <p class="hint">Type or paste a folder path <b>on the PC</b> (e.g. C:\Projects\myapp).
         Its files become context for this chat. Leave empty and Save to unpin.</p>
      <input id="pinpath" type="text" placeholder="C:\path\to\folder" autocomplete="off"
             autocapitalize="off" spellcheck="false">
      <div class="btns">
        <button class="gho" id="pincancel">Cancel</button>
        <button class="pri" id="pinsave">Save</button>
      </div>
    </div>
  </div>
</div>
<script>
(function(){
  var TOKEN = new URLSearchParams(location.search).get("k") || localStorage.getItem("k") || "";
  if (TOKEN) localStorage.setItem("k", TOKEN);
  var H = {"Authorization":"Bearer "+TOKEN, "Content-Type":"application/json"};

  // Add-to-home-screen manifest (keeps the token on this phone only).
  try{
    var man={name:"Jarvis",short_name:"Jarvis",display:"standalone",
      background_color:"#0e0f13",theme_color:"#0e0f13",scope:"./",
      start_url:location.pathname+"?k="+encodeURIComponent(TOKEN),
      icons:[{src:"%APP_ICON%",sizes:"512x512",type:"image/svg+xml",purpose:"any maskable"}]};
    var mlink=document.createElement("link"); mlink.rel="manifest";
    mlink.href=URL.createObjectURL(new Blob([JSON.stringify(man)],{type:"application/manifest+json"}));
    document.head.appendChild(mlink);
  }catch(e){}

  // ---- element refs ----
  var $=function(id){return document.getElementById(id);};
  var log=$("log"), box=$("box"), dot=$("dot"), errb=$("errb"), confirm=$("confirm"),
      modebar=$("modebar"), modelSel=$("model"), drawer=$("drawer"), backdrop=$("backdrop"),
      chatlist=$("chatlist"), folderchip=$("folderchip"), pinbtn=$("pinbtn"),
      pindlg=$("pindlg"), pinpath=$("pinpath");

  // ---- app state ----
  var seq=0, current="", busy=false, stopPoll=false, confirmId="";
  var personas=[], models=[], chats=[], mode="normal", modelChoice="auto", folder="";
  var live=null;            // {content, reasoning, el, bodyEl, thinkEl, thinkBody}
  var deleteArmed=null;
  var handsFree=false, speakReplies=false, recog=null, recogAvail=false, listening=false;

  // ===================== helpers =====================
  function esc(s){return (s==null?"":String(s)).replace(/[&<>"']/g,function(c){
    return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c];});}
  function atBottom(){return log.scrollHeight-log.scrollTop-log.clientHeight < 90;}
  function scroll(){log.scrollTop=log.scrollHeight;}
  function setErr(m){ if(m){errb.textContent=m;errb.classList.add("show");} else errb.classList.remove("show"); }
  function setBusy(b){ busy=b; dot.className="dot"+(b?" busy":(stopPoll?"":" on")); }

  function toast(m){ setErr(m); setTimeout(function(){ if(errb.textContent===m) setErr(""); },3200); }

  // ---- notifications ----
  function askNotify(){ try{ if("Notification" in window && Notification.permission==="default")
    Notification.requestPermission(); }catch(e){} }
  function notify(title,body){
    try{ if("Notification" in window && Notification.permission==="granted")
      new Notification(title,{body:body||"",tag:"jarvis",renotify:true}); }catch(e){}
    if(navigator.vibrate)navigator.vibrate(180);
  }

  // ===================== mini markdown =====================
  function mdInline(s){
    s=s.replace(/`([^`]+)`/g,function(m,c){return "<code>"+c+"</code>";});
    s=s.replace(/\*\*([^*]+)\*\*/g,"<b>$1</b>");
    s=s.replace(/__([^_]+)__/g,"<b>$1</b>");
    s=s.replace(/(^|[^*])\*([^*\n]+)\*/g,"$1<i>$2</i>");
    s=s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g,function(m,t,u){
      return "<span class=\"lnk\" data-href=\""+u+"\">"+t+"</span>";});
    return s;
  }
  function cbHtml(b){
    return "<div class=\"cb\"><div class=\"cbh\"><span>"+esc(b.lang)+"</span>"+
      "<button class=\"copy\" type=\"button\">Copy</button></div><pre><code>"+esc(b.code)+
      "</code></pre></div>";
  }
  function mdHtml(src){
    src=String(src||"");
    var blocks=[], n=0;
    src=src.replace(/```([^\n`]*)\n([\s\S]*?)```/g,function(m,lang,code){
      blocks.push({lang:((lang||"").trim().split(/\s+/)[0]||"text"),code:code.replace(/\n$/,"")});
      return "\u0000CB"+(n++)+"\u0000";});
    var lines=esc(src).split("\n"), out=[], para=[], i=0;
    function flush(){ if(para.length){ out.push("<p>"+mdInline(para.join("<br>"))+"</p>"); para=[]; } }
    while(i<lines.length){
      var ln=lines[i];
      if(/^\s*$/.test(ln)){ flush(); i++; continue; }
      var h=ln.match(/^(#{1,6})\s+(.*)$/);
      if(h){ flush(); var lv=h[1].length, tag=lv<=2?"h3":(lv===3?"h4":"h5");
        out.push("<"+tag+">"+mdInline(h[2])+"</"+tag+">"); i++; continue; }
      if(/^\s*(---|\*\*\*|___)\s*$/.test(ln)){ flush(); out.push("<hr>"); i++; continue; }
      if(/^\s*&gt;\s?/.test(ln)){ flush(); var ql=[];
        while(i<lines.length){ var q=lines[i].match(/^\s*&gt;\s?(.*)$/); if(!q)break;
          ql.push(mdInline(q[1])); i++; }
        out.push("<blockquote>"+ql.join("<br>")+"</blockquote>"); continue; }
      if(/^\s*[-*+]\s+/.test(ln)){ flush(); var ul=[];
        while(i<lines.length){ var m=lines[i].match(/^\s*[-*+]\s+(.*)$/); if(!m)break;
          ul.push("<li>"+mdInline(m[1])+"</li>"); i++; }
        out.push("<ul>"+ul.join("")+"</ul>"); continue; }
      if(/^\s*\d+[.)]\s+/.test(ln)){ flush(); var ol=[];
        while(i<lines.length){ var m2=lines[i].match(/^\s*\d+[.)]\s+(.*)$/); if(!m2)break;
          ol.push("<li>"+mdInline(m2[1])+"</li>"); i++; }
        out.push("<ol>"+ol.join("")+"</ol>"); continue; }
      para.push(ln); i++;
    }
    flush();
    var html=out.join("\n");
    html=html.replace(/<p>\u0000CB(\d+)\u0000<\/p>/g,function(m,k){return cbHtml(blocks[+k]);});
    html=html.replace(/\u0000CB(\d+)\u0000/g,function(m,k){return cbHtml(blocks[+k]);});
    return html;
  }
  function plain(src){
    // strip markdown for text-to-speech
    return String(src||"")
      .replace(/```[\s\S]*?```/g," code block ")
      .replace(/`([^`]+)`/g,"$1")
      .replace(/[*_#>]/g,"")
      .replace(/\[([^\]]+)\]\([^)]+\)/g,"$1")
      .replace(/\s+/g," ").trim();
  }

  // ===================== message rendering =====================
  function metaLine(meta){
    meta=meta||{};
    var parts=[];
    if(meta.model_name) parts.push("<span>"+esc(meta.model_name)+"</span>");
    if(meta.tok_s) parts.push("<span>"+esc(meta.tok_s)+" tok/s</span>");
    if(meta.routed && meta.route_category) parts.push("<span>auto: "+esc(meta.route_category)+"</span>");
    if(meta.stopped) parts.push("<span>stopped</span>");
    if(meta.error) parts.push("<span class=\"err\">Error: "+esc(meta.error)+"</span>");
    if(!parts.length) return null;
    var d=document.createElement("div"); d.className="meta"; d.innerHTML=parts.join("");
    return d;
  }
  function userRow(text){
    var r=document.createElement("div"); r.className="row user";
    var role=document.createElement("div"); role.className="role"; role.textContent="You";
    var b=document.createElement("div"); b.className="bubble"; b.textContent=text||"";
    r.appendChild(role); r.appendChild(b); return r;
  }
  function assistantRow(m,streaming){
    var r=document.createElement("div"); r.className="row assistant";
    var role=document.createElement("div"); role.className="role"; role.textContent="Assistant";
    r.appendChild(role);
    var thinkBody=null, thinkEl=null;
    if(m.reasoning){
      thinkEl=document.createElement("details"); thinkEl.className="think";
      var sum=document.createElement("summary");
      sum.textContent=(streaming && !m.content)?"Thinking\u2026":"Thoughts";
      thinkEl.appendChild(sum);
      thinkBody=document.createElement("div"); thinkBody.className="md";
      thinkBody.innerHTML=mdHtml(m.reasoning);
      thinkEl.appendChild(thinkBody);
      if(streaming && !m.content) thinkEl.open=true;
      r.appendChild(thinkEl);
    }
    var body=document.createElement("div"); body.className="md"+(streaming?" cursor":"");
    body.innerHTML=mdHtml(m.content||"");
    r.appendChild(body);
    if(!streaming){ var ml=metaLine(m.meta); if(ml) r.appendChild(ml); }
    return {row:r, body:body, thinkEl:thinkEl, thinkBody:thinkBody};
  }
  function addAct(entry){
    var stick=atBottom();
    var e=document.createElement("div");
    var err=(entry.status && entry.status!=="ok")?" err":"";
    e.className="act"+err;
    var args=entry.args||""; if(typeof args!=="string"){ try{args=JSON.stringify(args);}catch(x){args="";} }
    e.innerHTML="<span class=\"t\">"+esc(entry.tool||"action")+"</span> "+esc(args).slice(0,400)+
      (entry.result?("\n"+esc(String(entry.result)).slice(0,500)):"");
    log.appendChild(e); if(stick)scroll();
  }
  function renderMessages(msgs){
    log.replaceChildren(); live=null;
    if(!msgs || !msgs.length){
      var w=document.createElement("div"); w.className="welcome";
      w.innerHTML="<h1>What can I help with?</h1><p>Everything runs on the PC. "+
        "Pick a mode and model above, or leave Auto to let Jarvis route it.</p>";
      log.appendChild(w); return;
    }
    msgs.forEach(function(m){
      if(m.role==="user") log.appendChild(userRow(m.content||""));
      else if(m.role==="assistant") log.appendChild(assistantRow(m,false).row);
    });
    scroll();
  }

  // ===================== live streaming =====================
  var rafPending=false, lastRender=0;
  function renderLive(){
    if(rafPending || !live) return;
    rafPending=true;
    var len=live.content.length+live.reasoning.length;
    var wait=Math.max(0,lastRender+Math.min(220,len/80)-performance.now());
    setTimeout(function(){ requestAnimationFrame(function(){
      rafPending=false; lastRender=performance.now();
      if(!live) return;
      var stick=atBottom();
      if(live.reasoning && !live.thinkEl){
        live.thinkEl=document.createElement("details"); live.thinkEl.className="think"; live.thinkEl.open=!live.content;
        var s=document.createElement("summary"); s.textContent=live.content?"Thoughts":"Thinking\u2026";
        live.thinkEl.appendChild(s);
        live.thinkBody=document.createElement("div"); live.thinkBody.className="md";
        live.thinkEl.appendChild(live.thinkBody);
        live.row.insertBefore(live.thinkEl, live.body);
      }
      if(live.thinkBody) live.thinkBody.innerHTML=mdHtml(live.reasoning);
      live.body.innerHTML=mdHtml(live.content);
      if(stick)scroll();
    }); }, wait);
  }

  // ===================== events =====================
  function onEvent(ev){
    var t=ev.type;
    if(t==="gen_start"){
      if(ev.chat_id && ev.chat_id!==current) return;
      setBusy(true);
      var a=assistantRow({content:"",reasoning:"",meta:ev.meta||{}},true);
      log.appendChild(a.row);
      live={content:"",reasoning:"",row:a.row,body:a.body,thinkEl:a.thinkEl,thinkBody:a.thinkBody};
      scroll();
    } else if(t==="delta"){
      if(ev.chat_id && ev.chat_id!==current) return;
      if(!live){ var a2=assistantRow({content:"",reasoning:"",meta:{}},true); log.appendChild(a2.row);
        live={content:"",reasoning:"",row:a2.row,body:a2.body,thinkEl:a2.thinkEl,thinkBody:a2.thinkBody}; }
      live.content+=ev.content||""; live.reasoning+=ev.reasoning||"";
      renderLive();
    } else if(t==="agent_action"){ if(ev.entry) addAct(ev.entry); }
    else if(t==="agent_confirm_auto"){ addAct({tool:ev.tool,args:"(auto-approved)",status:"ok"}); }
    else if(t==="agent_confirm"){ showConfirm(ev); }
    else if(t==="gen_done"){
      if(ev.chat_id && ev.chat_id!==current){ setBusy(false); return; }
      var spoke=live?live.content:"";
      if(live){
        live.body.classList.remove("cursor");
        var ml=metaLine(ev.meta); if(ml) live.row.appendChild(ml);
        if(live.thinkEl){ live.thinkEl.open=false; var sm=live.thinkEl.querySelector("summary"); if(sm)sm.textContent="Thoughts"; }
      }
      live=null; setBusy(false);
      if(ev.meta && ev.meta.error) toast(ev.meta.error);
      if(document.hidden) notify("Jarvis finished replying","Open to read the reply.");
      if(speakReplies && spoke) speak(plain(spoke));
    } else if(t==="error"){ addAct({tool:"error",args:ev.message||ev.error||"error",status:"err"}); setBusy(false); }
    else if(t==="open_chat"){ if(ev.chat_id) loadState(ev.chat_id); }
  }

  // ===================== approvals =====================
  function showConfirm(ev){
    confirmId=ev.confirm_id||"";
    $("cf-tool").textContent=ev.tool||"";
    $("cf-desc").textContent=ev.description||"";
    confirm.classList.add("show"); scroll();
    notify("Jarvis needs approval",(ev.tool||"action")+": "+(ev.description||""));
  }
  function answer(approved,scope){
    confirm.classList.remove("show");
    fetch("/confirm",{method:"POST",headers:H,body:JSON.stringify(
      {confirm_id:confirmId,approved:approved,scope:scope})}).catch(function(){});
  }
  $("cf-no").onclick=function(){answer(false,"once");};
  $("cf-yes").onclick=function(){answer(true,"once");};
  $("cf-task").onclick=function(){answer(true,"task");};

  // ===================== state + chats =====================
  function renderModel(){
    modelSel.replaceChildren();
    var o0=document.createElement("option"); o0.value="auto"; o0.textContent="Auto"; modelSel.appendChild(o0);
    models.forEach(function(m){ var o=document.createElement("option"); o.value=m.id; o.textContent=m.name; modelSel.appendChild(o); });
    modelSel.value=models.some(function(m){return m.id===modelChoice;})?modelChoice:"auto";
  }
  function modeLabel(){
    if(mode==="normal")return "Chat"; if(mode==="shannon")return "Shannon"; if(mode==="rea")return "REA";
    if(mode.indexOf("persona:")===0){ var p=personas.find(function(x){return "persona:"+x.id===mode;}); return p?p.name:"Chat"; }
    return "Chat";
  }
  function renderModebar(){
    modebar.replaceChildren();
    var add=function(m,label){ var b=document.createElement("button");
      b.className="mode"+(m===mode?" active":""); b.type="button"; b.textContent=label;
      b.setAttribute("role","tab"); b.onclick=function(){ setMode(m); };
      modebar.appendChild(b); };
    add("normal","Chat");
    personas.forEach(function(p){ add("persona:"+p.id,p.name); });
    add("shannon","Shannon");
    add("rea","REA");
  }
  function setMode(m){
    mode=m; renderModebar();
    try{ localStorage.setItem("chatMode",m); }catch(e){}
    box.placeholder = m==="shannon" ? "Describe a scan of your OWN local test target\u2026"
      : m==="rea" ? "Ask REA to reverse-engineer or analyse something\u2026"
      : mode.indexOf("persona:")===0 ? ("Chatting as "+modeLabel()+"\u2026")
      : "Message Jarvis\u2026";
  }
  function renderFolder(){
    pinbtn.classList.toggle("active",!!folder);
    if(!folder){ folderchip.hidden=true; folderchip.replaceChildren(); return; }
    var name=folder.replace(/[\\/]+$/,"").split(/[\\/]/).pop()||folder;
    folderchip.replaceChildren();
    var ic=document.createElement("span"); ic.textContent="\uD83D\uDCC1";
    var nm=document.createElement("span"); nm.className="nm"; nm.title=folder; nm.textContent=name;
    var x=document.createElement("button"); x.className="x"; x.title="Unpin folder"; x.textContent="\u00d7";
    x.onclick=function(){ setFolder(""); };
    folderchip.appendChild(ic); folderchip.appendChild(nm); folderchip.appendChild(x);
    folderchip.hidden=false;
  }
  function renderChatList(){
    chatlist.replaceChildren();
    if(!chats.length){ var li=document.createElement("li"); li.className="empty"; li.textContent="No chats yet"; chatlist.appendChild(li); return; }
    chats.forEach(function(c){
      var id=c.id||c.chat_id||"";
      var li=document.createElement("li"); if(id===current) li.className="active";
      var tt=document.createElement("span"); tt.className="title"; tt.textContent=c.title||"Untitled";
      var ren=document.createElement("button"); ren.className="mini"; ren.textContent="\u270e"; ren.title="Rename";
      var del=document.createElement("button"); del.className="mini"+(deleteArmed===id?" armed":""); del.title="Delete";
      del.textContent=deleteArmed===id?"Delete?":"\uD83D\uDDD1";
      li.onclick=function(){ openChat(id); };
      ren.onclick=function(e){ e.stopPropagation(); var nt=prompt("Rename chat",c.title||""); if(nt!=null && nt.trim()){
        fetch("/rename",{method:"POST",headers:H,body:JSON.stringify({chat_id:id,title:nt.trim()})})
          .then(function(){ c.title=nt.trim(); renderChatList(); }).catch(function(){}); } };
      del.onclick=function(e){ e.stopPropagation();
        if(deleteArmed!==id){ deleteArmed=id; renderChatList();
          setTimeout(function(){ if(deleteArmed===id){ deleteArmed=null; renderChatList(); } },3000); return; }
        deleteArmed=null;
        fetch("/delete",{method:"POST",headers:H,body:JSON.stringify({chat_id:id})}).then(function(){
          if(current===id){ current=""; loadState(""); } else loadState(current); }).catch(function(){}); };
      li.appendChild(tt); li.appendChild(ren); li.appendChild(del);
      chatlist.appendChild(li);
    });
  }

  function applyState(st){
    chats=st.chats||[]; models=st.models||[]; personas=st.personas||[];
    modelChoice=st.model_choice||"auto"; current=st.current||"";
    folder=st.folder||""; mode=st.mode||localStorage.getItem("chatMode")||"normal";
    renderModel(); renderModebar(); setMode(mode); renderFolder(); renderChatList();
    renderMessages(st.messages||[]);
    setBusy(!!st.busy);
  }
  async function loadState(wantChat){
    try{
      var r=await fetch("/state"+(wantChat?("?chat="+encodeURIComponent(wantChat)):""),{headers:H});
      if(r.status===401){ setErr("Bad or missing token. Reopen the link from Jarvis \u2192 Settings \u2192 Remote.");
        stopPoll=true; dot.className="dot"; return; }
      applyState(await r.json()); setErr("");
    }catch(e){ setErr("Can't reach Jarvis. Is the PC awake and on Tailscale?"); }
  }
  function openChat(id){ closeDrawer(); if(id!==current){ loadState(id); } }

  // ===================== polling =====================
  async function poll(){
    while(!stopPoll){
      try{
        var r=await fetch("/events?since="+seq,{headers:H});
        if(r.status===401){ setErr("Token rejected."); stopPoll=true; dot.className="dot"; break; }
        var d=await r.json(); seq=d.seq||seq; setErr("");
        if(!busy) dot.className="dot on";
        (d.events||[]).forEach(onEvent);
      }catch(e){ dot.className="dot"; setErr("Connection lost \u2014 retrying\u2026"); await sleep(2000); }
    }
  }
  function sleep(ms){ return new Promise(function(r){ setTimeout(r,ms); }); }

  // ===================== sending =====================
  async function sendText(text){
    text=(text||"").trim(); if(!text) return;
    askNotify();
    log.querySelector(".welcome") && log.replaceChildren();
    log.appendChild(userRow(text)); scroll();
    try{
      var r=await fetch("/say",{method:"POST",headers:H,body:JSON.stringify(
        {chat_id:current,text:text,model:modelSel.value,mode:mode,
         use_agent:$("useagent").checked})});
      var d=await r.json();
      if(d.chat_id) current=d.chat_id;
      if(d.ok===false) addAct({tool:"error",args:d.error||"send failed",status:"err"});
      renderChatList();
    }catch(e){ addAct({tool:"error",args:"send failed",status:"err"}); }
  }
  function send(){ var t=box.value.trim(); if(!t)return; box.value=""; box.style.height="auto"; sendText(t); }
  $("send").onclick=send;
  box.addEventListener("keydown",function(e){ if(e.key==="Enter"&&!e.shiftKey){ e.preventDefault(); send(); } });
  box.addEventListener("input",function(){ box.style.height="auto"; box.style.height=Math.min(140,box.scrollHeight)+"px"; });

  // ===================== header buttons =====================
  modelSel.addEventListener("change",function(){ modelChoice=modelSel.value; });
  $("kill").onclick=function(){ fetch("/kill",{method:"POST",headers:H}).catch(function(){});
    addAct({tool:"kill",args:"stop requested",status:"ok"}); };

  // ---- drawer ----
  function openDrawer(){ drawer.classList.add("show"); backdrop.classList.add("show"); }
  function closeDrawer(){ drawer.classList.remove("show"); backdrop.classList.remove("show"); }
  $("menu").onclick=openDrawer;
  backdrop.onclick=function(){ closeDrawer(); pindlg.classList.remove("show"); };
  $("newchat").onclick=async function(){
    try{ var r=await fetch("/new",{method:"POST",headers:H}); var d=await r.json();
      current=d.id||d.chat_id||""; closeDrawer(); loadState(current); }catch(e){} };

  // ---- pin folder ----
  pinbtn.onclick=function(){ pinpath.value=folder||""; pindlg.classList.add("show"); backdrop.classList.add("show"); pinpath.focus(); };
  $("pincancel").onclick=function(){ pindlg.classList.remove("show"); backdrop.classList.remove("show"); };
  $("pinsave").onclick=function(){ setFolder(pinpath.value.trim()); };
  async function setFolder(path){
    if(!current){ try{ var r=await fetch("/new",{method:"POST",headers:H}); var d=await r.json(); current=d.id||d.chat_id||""; }catch(e){} }
    try{
      var res=await fetch("/folder",{method:"POST",headers:H,body:JSON.stringify({chat_id:current,folder:path})});
      var j=await res.json();
      if(j && j.ok===false){ toast(j.error||"Could not pin that folder"); return; }
      folder=(j&&j.folder)||""; renderFolder();
      pindlg.classList.remove("show"); backdrop.classList.remove("show");
      var c=chats.find(function(x){return (x.id||x.chat_id)===current;}); if(c)c.folder=folder;
    }catch(e){ toast("Could not reach the PC to pin the folder"); }
  }

  // ---- copy / links in the log ----
  log.addEventListener("click",function(e){
    var cp=e.target.closest(".copy");
    if(cp){ var code=cp.closest(".cb").querySelector("code"); copyText(code?code.innerText:"");
      cp.textContent="Copied"; setTimeout(function(){ cp.textContent="Copy"; },1200); return; }
    var lk=e.target.closest(".lnk");
    if(lk){ copyText(lk.getAttribute("data-href")||""); toast("Link copied (links aren't opened from Jarvis)"); }
  });
  function copyText(t){
    if(navigator.clipboard && navigator.clipboard.writeText){ navigator.clipboard.writeText(t).catch(function(){fallbackCopy(t);}); }
    else fallbackCopy(t);
  }
  function fallbackCopy(t){ var ta=document.createElement("textarea"); ta.value=t;
    ta.style.position="fixed"; ta.style.opacity="0"; document.body.appendChild(ta);
    ta.select(); try{document.execCommand("copy");}catch(e){} ta.remove(); }

  // ===================== hands-free voice =====================
  var SR=window.SpeechRecognition||window.webkitSpeechRecognition;
  function initRecog(){
    if(!SR) return false;
    recog=new SR(); recog.lang=navigator.language||"en-US";
    recog.interimResults=false; recog.maxAlternatives=1; recog.continuous=false;
    recog.onresult=function(e){ listening=false;
      var tr=e.results&&e.results[0]&&e.results[0][0]?e.results[0][0].transcript:"";
      if(tr && tr.trim()) sendText(tr.trim()); };
    recog.onerror=function(e){ listening=false;
      var err=(e&&e.error)||"";
      if(err==="not-allowed"||err==="service-not-allowed"||err==="audio-capture"){
        recogAvail=false;
        toast("Mic needs a secure (https) link \u2014 replies will be read aloud; type to reply.");
      } };
    recog.onend=function(){ listening=false; };
    return true;
  }
  function startListen(){
    if(!handsFree || !recogAvail || listening || busy) return;
    try{ listening=true; recog.start(); }catch(e){ listening=false; }
  }
  function speak(text){
    if(!("speechSynthesis" in window) || !text) return;
    try{
      window.speechSynthesis.cancel();
      var u=new SpeechSynthesisUtterance(text.slice(0,600));
      u.onend=function(){ if(handsFree) startListen(); };
      window.speechSynthesis.speak(u);
    }catch(e){}
  }
  function setCall(on){
    handsFree=on; speakReplies=on;
    var b=$("call"); b.classList.toggle("active",on);
    b.title=on?"Hands-free voice mode ON \u2014 tap to stop":"Hands-free voice mode";
    if(on){
      askNotify();
      if(!recog) recogAvail=initRecog(); else if(SR) recogAvail=true;
      if(!("speechSynthesis" in window) && !recogAvail){
        toast("This browser doesn't support hands-free voice."); handsFree=false; speakReplies=false; b.classList.remove("active"); return; }
      if(recogAvail){ toast("Hands-free on \u2014 speak, and replies are read aloud."); startListen(); }
      else { toast("Hands-free on \u2014 replies are read aloud (mic needs an https link to listen)."); }
    } else {
      try{ if(recog) recog.abort(); }catch(e){}
      try{ window.speechSynthesis && window.speechSynthesis.cancel(); }catch(e){}
      listening=false;
    }
  }
  $("call").onclick=function(){ setCall(!handsFree); };

  // ===================== boot =====================
  if(!TOKEN){ setErr("No access token in the link. Open the link from Jarvis \u2192 Settings \u2192 Remote.");
    dot.className="dot"; }
  else { mode=localStorage.getItem("chatMode")||"normal"; loadState("").then(poll); }
})();
</script>
</body></html>"""

_PAGE = _PAGE_SRC.replace("%APP_ICON%", _APP_ICON)
