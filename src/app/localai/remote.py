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
            self._json(self._state())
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
                               body.get("model", "auto"), bool(body.get("use_agent")))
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
    def _state(self) -> dict:
        api = self._api
        try:
            chats = api.list_chats("")
        except Exception:
            chats = []
        cur = ""
        if chats:
            cur = chats[0].get("id") or chats[0].get("chat_id") or ""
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
        return {
            "chats": chats, "current": cur, "messages": msgs, "models": models,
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
  :root{--bg:#0e0f13;--panel:#171922;--line:#262a37;--tx:#e7e9ef;--dim:#8b90a0;
        --accent:#6ea8fe;--user:#1f2a44;--warn:#3a2a12;--danger:#c0392b}
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;background:var(--bg);color:var(--tx);
    font:15px/1.45 -apple-system,Segoe UI,Roboto,sans-serif}
  #app{display:flex;flex-direction:column;height:100dvh}
  header{display:flex;align-items:center;gap:8px;padding:10px 12px;
    background:var(--panel);border-bottom:1px solid var(--line);position:sticky;top:0}
  header b{font-size:15px}
  .dot{width:9px;height:9px;border-radius:50%;background:#555}
  .dot.on{background:#39d98a}.dot.busy{background:#ffcc4d}
  .sp{flex:1}
  button{font:inherit;color:var(--tx);background:#2a2f3e;border:1px solid var(--line);
    border-radius:9px;padding:9px 12px;cursor:pointer}
  button.pri{background:var(--accent);color:#06101f;border-color:var(--accent);font-weight:600}
  button.gho{background:transparent}
  button.dan{background:var(--danger);border-color:var(--danger)}
  button:disabled{opacity:.5}
  #log{flex:1;overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:10px}
  .msg{max-width:88%;padding:9px 12px;border-radius:14px;white-space:pre-wrap;word-wrap:break-word}
  .msg.user{align-self:flex-end;background:var(--user)}
  .msg.assistant{align-self:flex-start;background:var(--panel);border:1px solid var(--line)}
  .act{align-self:stretch;font-size:12.5px;color:var(--dim);border-left:3px solid var(--line);
    padding:4px 10px;background:#13151d;border-radius:6px;white-space:pre-wrap;word-break:break-word}
  .act .t{color:var(--accent);font-weight:600}
  .act.err{color:#ff8a80;border-left-color:var(--danger)}
  .confirm{position:sticky;bottom:0;background:var(--warn);border:1px solid #6b4e1a;
    border-radius:12px;padding:12px;margin:8px 0;display:none}
  .confirm.show{display:block}
  .confirm h4{margin:0 0 6px}
  .confirm pre{white-space:pre-wrap;word-break:break-word;margin:6px 0;font-size:13px;color:#ffe7b0}
  .confirm .btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
  footer{background:var(--panel);border-top:1px solid var(--line);padding:8px;
    padding-bottom:calc(8px + env(safe-area-inset-bottom))}
  .crow{display:flex;gap:8px;align-items:flex-end}
  textarea{flex:1;resize:none;max-height:120px;background:var(--bg);color:var(--tx);
    border:1px solid var(--line);border-radius:10px;padding:10px;font:inherit}
  .toolrow{display:flex;gap:8px;align-items:center;margin-bottom:6px;font-size:13px;color:var(--dim)}
  .toolrow label{display:flex;gap:6px;align-items:center}
  .err-banner{background:#3a1414;color:#ffb4ab;padding:10px 12px;font-size:13px;display:none}
  .err-banner.show{display:block}
</style></head>
<body><div id="app">
  <header>
    <span class="dot" id="dot"></span>
    <b>Jarvis</b><span class="sp"></span>
    <button class="gho" id="newchat" title="New chat">New</button>
    <button class="dan" id="kill" title="Stop the agent now">Kill</button>
  </header>
  <div class="err-banner" id="errb"></div>
  <div id="log"></div>
  <div class="confirm" id="confirm">
    <h4>🔧 Jarvis wants to run an action</h4>
    <div id="cf-tool"></div><pre id="cf-desc"></pre>
    <div class="btns">
      <button class="gho" id="cf-no">Decline</button>
      <button id="cf-task">Allow for task</button>
      <button class="pri" id="cf-yes">Allow once</button>
    </div>
  </div>
  <footer>
    <div class="toolrow">
      <label><input type="checkbox" id="useagent"> Agent mode (use tools on the PC)</label>
    </div>
    <div class="crow">
      <textarea id="box" rows="1" placeholder="Message Jarvis…"></textarea>
      <button class="pri" id="send">Send</button>
    </div>
  </footer>
</div>
<script>
(function(){
  var TOKEN = new URLSearchParams(location.search).get("k") || localStorage.getItem("k") || "";
  if (TOKEN) localStorage.setItem("k", TOKEN);
  var H = {"Authorization":"Bearer "+TOKEN, "Content-Type":"application/json"};

  // Add-to-home-screen: build a web app manifest on the fly, so the token stays on
  // this phone (it's never exposed as a server route). Android/Chrome can then install
  // the page as an app; iOS uses the meta tags above. start_url carries the token so
  // a launch from the home-screen icon reconnects without retyping anything.
  try{
    var man={name:"Jarvis",short_name:"Jarvis",display:"standalone",
      background_color:"#0e0f13",theme_color:"#0e0f13",scope:"./",
      start_url:location.pathname+"?k="+encodeURIComponent(TOKEN),
      icons:[{src:"%APP_ICON%",sizes:"512x512",type:"image/svg+xml",purpose:"any maskable"}]};
    var mlink=document.createElement("link"); mlink.rel="manifest";
    mlink.href=URL.createObjectURL(new Blob([JSON.stringify(man)],{type:"application/manifest+json"}));
    document.head.appendChild(mlink);
  }catch(e){}

  // Phone alerts: a real notification (not only a buzz) when Jarvis needs approval, or
  // finishes while this tab is in the background. Only fires while the page is open.
  function askNotify(){ try{ if("Notification" in window && Notification.permission==="default")
    Notification.requestPermission(); }catch(e){} }
  function notify(title,body){
    try{ if("Notification" in window && Notification.permission==="granted")
      new Notification(title,{body:body||"",tag:"jarvis",renotify:true}); }catch(e){}
    if(navigator.vibrate)navigator.vibrate(200);
  }
  var log=document.getElementById("log"), box=document.getElementById("box"),
      dot=document.getElementById("dot"), errb=document.getElementById("errb"),
      confirm=document.getElementById("confirm");
  var seq=0, current="", liveEl=null, confirmId="", busy=false, stopPoll=false;

  function esc(s){var d=document.createElement("div");d.textContent=s==null?"":String(s);return d.innerHTML;}
  function atBottom(){return log.scrollHeight-log.scrollTop-log.clientHeight < 80;}
  function scroll(){log.scrollTop=log.scrollHeight;}
  function setErr(m){ if(m){errb.textContent=m;errb.classList.add("show");} else errb.classList.remove("show"); }

  function addMsg(role, text){
    var stick=atBottom();
    var e=document.createElement("div"); e.className="msg "+role; e.textContent=text||"";
    log.appendChild(e); if(stick)scroll(); return e;
  }
  function addAct(entry){
    var stick=atBottom();
    var e=document.createElement("div");
    var err=(entry.status&&entry.status!=="ok")?" err":"";
    e.className="act"+err;
    var args=entry.args||""; if(typeof args!=="string")args=JSON.stringify(args);
    e.innerHTML='<span class="t">'+esc(entry.tool||"action")+'</span> '+esc(args).slice(0,400)
      +(entry.result?('\n'+esc(String(entry.result)).slice(0,500)):"");
    log.appendChild(e); if(stick)scroll();
  }

  function setBusy(b){ busy=b; dot.className="dot"+(b?" busy":(stopPoll?"":" on")); }

  function onEvent(ev){
    var t=ev.type;
    if(t==="gen_start"){ if(ev.chat_id)current=ev.chat_id; liveEl=null; setBusy(true); }
    else if(t==="delta"){
      if(ev.chat_id && ev.chat_id!==current){ current=ev.chat_id; liveEl=null; }
      if(ev.content){ if(!liveEl)liveEl=addMsg("assistant",""); var s=atBottom();
        liveEl.textContent += ev.content; if(s)scroll(); }
    }
    else if(t==="agent_action"){ if(ev.entry)addAct(ev.entry); }
    else if(t==="agent_confirm"){ showConfirm(ev); }
    else if(t==="agent_confirm_auto"){ addAct({tool:ev.tool,args:"(auto-approved)",status:"ok"}); }
    else if(t==="gen_done"){ setBusy(false); liveEl=null;
      if(document.hidden)notify("Jarvis finished replying","Open to read the reply."); }
    else if(t==="error"){ addAct({tool:"error",args:ev.message||ev.error||"error",status:"err"}); setBusy(false); }
  }

  function showConfirm(ev){
    confirmId=ev.confirm_id||"";
    document.getElementById("cf-tool").textContent=ev.tool||"";
    document.getElementById("cf-desc").textContent=ev.description||"";
    confirm.classList.add("show"); scroll();
    notify("Jarvis needs approval", (ev.tool||"action")+": "+(ev.description||""));
  }
  function answer(approved,scope){
    confirm.classList.remove("show");
    fetch("/confirm",{method:"POST",headers:H,body:JSON.stringify(
      {confirm_id:confirmId,approved:approved,scope:scope})}).catch(function(){});
  }
  document.getElementById("cf-no").onclick=function(){answer(false,"once");};
  document.getElementById("cf-yes").onclick=function(){answer(true,"once");};
  document.getElementById("cf-task").onclick=function(){answer(true,"task");};

  function renderState(st){
    log.innerHTML=""; current=st.current||"";
    (st.messages||[]).forEach(function(m){
      if(m.role==="user"||m.role==="assistant")addMsg(m.role,m.content||"");
    });
    document.getElementById("useagent").checked=false;
    setBusy(!!st.busy); scroll();
  }

  async function loadState(){
    try{ var r=await fetch("/state",{headers:H});
      if(r.status===401){setErr("Bad or missing token. Reopen the link from Jarvis → Settings → Remote.");stopPoll=true;dot.className="dot";return;}
      renderState(await r.json()); setErr("");
    }catch(e){ setErr("Can't reach Jarvis. Is the PC awake and on Tailscale?"); }
  }

  async function poll(){
    while(!stopPoll){
      try{
        var r=await fetch("/events?since="+seq,{headers:H});
        if(r.status===401){setErr("Token rejected.");stopPoll=true;dot.className="dot";break;}
        var d=await r.json(); seq=d.seq||seq; setErr("");
        if(!busy)dot.className="dot on";
        (d.events||[]).forEach(onEvent);
      }catch(e){ dot.className="dot"; setErr("Connection lost — retrying…"); await sleep(2000); }
    }
  }
  function sleep(ms){return new Promise(function(r){setTimeout(r,ms);});}

  async function send(){
    var text=box.value.trim(); if(!text)return;
    askNotify();
    box.value=""; box.style.height="auto";
    addMsg("user",text);
    try{
      var r=await fetch("/say",{method:"POST",headers:H,body:JSON.stringify(
        {chat_id:current,text:text,use_agent:document.getElementById("useagent").checked})});
      var d=await r.json();
      if(d.chat_id)current=d.chat_id;
      if(d.ok===false)addAct({tool:"error",args:d.error||"send failed",status:"err"});
    }catch(e){ addAct({tool:"error",args:"send failed",status:"err"}); }
  }
  document.getElementById("send").onclick=send;
  box.addEventListener("keydown",function(e){
    if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send();}});
  box.addEventListener("input",function(){box.style.height="auto";box.style.height=Math.min(120,box.scrollHeight)+"px";});
  document.getElementById("newchat").onclick=async function(){
    try{var r=await fetch("/new",{method:"POST",headers:H});var d=await r.json();
      current=d.id||d.chat_id||"";log.innerHTML="";}catch(e){}};
  document.getElementById("kill").onclick=function(){
    fetch("/kill",{method:"POST",headers:H}).catch(function(){});
    addAct({tool:"kill",args:"stop requested",status:"ok"});};

  if(!TOKEN){ setErr("No access token in the link. Open the link from Jarvis → Settings → Remote."); dot.className="dot"; }
  else { loadState().then(poll); }
})();
</script>
</body></html>"""

_PAGE = _PAGE_SRC.replace("%APP_ICON%", _APP_ICON)
