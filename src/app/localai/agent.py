"""Jarvis PC Agent — local function-calling tools with guardrails.

The agent runs a small ReAct loop: the model is told about a set of tools and a
strict action format, it emits one action at a time, we execute it (behind the
guardrails), feed the observation back, and repeat until it gives a final answer,
hits the step limit, or the kill switch fires.

Guardrails (all enforced here, never trusted to the model):
  * File tools are confined to the user's allowed-folder list (never full disk).
  * Each action type can require explicit user confirmation before it runs.
  * Every tool call is written to a persistent, visible action log.
  * A kill switch (threading.Event) aborts the loop and blocks further tools.

Everything is local: shell runs on this PC, web fetch is a plain HTTP GET, no
cloud services are involved.
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from . import netguard

# Tool names whose confirmation key differs from the tool name.
_CONFIRM_KEY = {"delete_path": "delete"}

# Shell commands that reach the network. When the offline lock is on, run_shell
# refuses these so a child process (powershell, curl, git...) can't bypass the
# in-process guard, which only governs Jarvis's own sockets. Kept focused on
# unambiguous outbound fetchers so ordinary offline builds are never blocked.
_NET_CMD_RE = re.compile(
    r"(?ix)\b("
    r"invoke-webrequest|invoke-restmethod|start-bitstransfer|iwr|irm|wget|curl|"
    r"net\.webclient|webclient|downloadstring|downloadfile|downloaddata|"
    r"system\.net\.http|net\.http|net\.sockets\.(?:tcpclient|udpclient|socket)|"
    r"net\.webrequest|httpwebrequest|resolve-dnsname|test-netconnection|bitsadmin|"
    r"certutil\b[^\n]*?(?:-urlcache|/urlcache|https?://)|"
    r"git\s+(?:clone|fetch|pull|push|ls-remote)"
    r")\b"
)

# Protected locations the agent must never read, copy, or write: browser profile
# data (history, cookies, saved logins) and OS/credential key stores. Matched as
# lowercased substrings against any path the file tools resolve AND against raw
# run_shell command text (so a child process can't copy them out either). This is
# a safety floor, independent of which folders the user has allowed.
_SENSITIVE_PATHS = (
    r"\google\chrome\user data",
    r"\chromium\user data",
    r"\microsoft\edge\user data",
    r"\bravesoftware\brave-browser\user data",
    r"\vivaldi\user data",
    r"\opera software\opera stable",
    r"\opera software\opera gx stable",
    r"\mozilla\firefox\profiles",
    # OS / credential & key stores (any location)
    r"\microsoft\credentials",
    r"\microsoft\vault",
    r"\microsoft\protect",          # DPAPI master keys
    r"\microsoft\windows\powershell\psreadline\consolehost_history",
    r"\.ssh",
    r"\.aws\credentials",
    r"\.gnupg",
    r"\.config\gcloud",
)
# Browser credential/history filenames that are sensitive wherever they appear
# (e.g. a copy made into TEMP), independent of the folder patterns above.
_SENSITIVE_NAMES = (
    "login data", "cookies.sqlite", "key4.db", "key3.db", "logins.json",
    "places.sqlite", "formhistory.sqlite", "signons.sqlite",
)


def sensitive_hit(text: str) -> str | None:
    """Return the protected-location fragment a path/command touches, or None."""
    if not text:
        return None
    low = str(text).replace("/", "\\").lower()
    for frag in _SENSITIVE_PATHS:
        if frag in low:
            return frag.strip("\\")
    for name in _SENSITIVE_NAMES:
        if name in low:
            return name
    return None

TOOLS_SPEC = [
    {"name": "read_file", "args": "path",
     "desc": "Read a text file. Returns its contents."},
    {"name": "write_file", "args": "path, content",
     "desc": "Create or overwrite a text file with the given content."},
    {"name": "list_dir", "args": "path",
     "desc": "List the entries of a folder."},
    {"name": "delete_path", "args": "path",
     "desc": "Delete a file (not folders). Destructive."},
    {"name": "run_shell", "args": "command, cwd (optional), timeout (optional seconds)",
     "desc": "Run a Windows PowerShell command and return its output. Use 'cwd' to run it "
             "inside the project folder (must be an allowed folder). Long jobs like installing "
             "dependencies or compiling are fine — raise 'timeout' for them (default 600s, max 3600). "
             "Destructive/powerful."},
    {"name": "open_app", "args": "name",
     "desc": "Open an application or file by name (e.g. 'notepad', 'calc')."},
    {"name": "fetch_web", "args": "url",
     "desc": "HTTP GET a URL and return the text (no JavaScript)."},
    # Security toolkit — safe, read-only analysis helpers (no confirmation needed).
    # Active scanners (port scan / network map / HTTP repeater) are deliberately
    # NOT here: they stay in the Security tab so they only run on an explicit click.
    {"name": "sec_decode", "args": "text, scheme",
     "desc": "Decode text from an encoding. scheme: base64, base64url, base32, hex, url, html, rot13."},
    {"name": "sec_encode", "args": "text, scheme",
     "desc": "Encode text into an encoding (same schemes as sec_decode)."},
    {"name": "sec_hash", "args": "text",
     "desc": "Hash text with MD5/SHA-1/SHA-256/SHA-512 at once."},
    {"name": "sec_hash_identify", "args": "value",
     "desc": "Guess the type of a hash string from its length and alphabet."},
    {"name": "sec_jwt_decode", "args": "token",
     "desc": "Decode (NOT verify) a JWT and flag weaknesses (alg:none, no exp, sensitive claims)."},
    {"name": "sec_dns", "args": "host",
     "desc": "Resolve a hostname — forward + reverse DNS."},
    {"name": "sec_ip_info", "args": "target",
     "desc": "Resolve and classify an IP/host (public/private/reserved) with reverse DNS."},
    {"name": "sec_cidr", "args": "cidr",
     "desc": "Subnet math for a CIDR (network, broadcast, mask, usable host range)."},
    {"name": "sec_my_ip", "args": "target (optional)",
     "desc": "Pull your own IP addresses: default-route IP, all local interfaces (VPN/tun flagged), and "
             "— if a target is given — the LHOST you'd use to reach it (for reverse shells). Handy on HTB/VPN."},
    {"name": "sec_extract_ips", "args": "text",
     "desc": "Pull every IPv4/IPv6/CIDR out of pasted text (nmap output, logs, scope lists)."},
    {"name": "sec_revshell", "args": "lhost, lport",
     "desc": "Generate reverse-shell one-liners (bash/python/php/nc/powershell/etc.) + matching listeners."},
    {"name": "sec_payloads", "args": "category",
     "desc": "Curated attack-string list for a category: sqli, xss, lfi, ssti, cmdi. No category lists them."},
    {"name": "sec_cheatsheet", "args": "name",
     "desc": "Pentest cheat-sheet text: tty (shell upgrade), privesc-linux, privesc-windows."},
    {"name": "sec_nmap_parse", "args": "text",
     "desc": "Parse pasted nmap output into a structured host/port/service list."},
    {"name": "sec_magic_decode", "args": "text",
     "desc": "Recursively auto-decode base64/base32/hex/url chains (CyberChef 'magic' style)."},
    {"name": "sec_rsa", "args": "n, e (optional), c (optional)",
     "desc": "RSA CTF helper: factor a small modulus or Wiener attack, derive d, optionally decrypt c."},
    {"name": "sec_hash_crack", "args": "hash_value, algo",
     "desc": "Dictionary-crack a hash (md5/sha1/sha256/sha512/ntlm) against a built-in common-password list."},
    {"name": "sec_jwt_crack", "args": "token",
     "desc": "Brute the HMAC secret of an HS256/384/512 JWT against the built-in list."},
    {"name": "sec_jwt_forge", "args": "payload, alg, secret",
     "desc": "Mint a JWT: alg:none (unsigned) or HS256/384/512 signed with a known secret. payload is JSON."},
    {"name": "sec_transfer", "args": "lhost, lport",
     "desc": "File-transfer one-liners (wget/curl/certutil/smb/scp/nc/base64) for Linux & Windows."},
    {"name": "sec_webshells", "args": "kind",
     "desc": "Webshell snippet for php/php-eval/jsp/asp/aspx. No kind lists them."},
    {"name": "sec_msfvenom", "args": "lhost, lport",
     "desc": "Build common msfvenom payload-generation commands (does not run them)."},
    {"name": "sec_hexdump", "args": "data, encoding",
     "desc": "Hexdump of input (encoding: text/hex/base64) + file-type guess from magic bytes."},
    {"name": "sec_strings", "args": "data, encoding",
     "desc": "Extract printable ASCII/UTF-16 strings from a blob (encoding: hex/base64/text)."},
    {"name": "sec_xor_brute", "args": "data, encoding",
     "desc": "Single-byte XOR brute-force; ranks the most English-looking results."},
    {"name": "sec_file_id", "args": "data, encoding",
     "desc": "Identify a file type from its header (magic) bytes."},
    {"name": "sec_cisco7", "args": "value, mode",
     "desc": "Decode/encode a Cisco type-7 password string."},
    {"name": "sec_crt", "args": "remainders, moduli",
     "desc": "Chinese Remainder Theorem solver (comma-separated lists)."},
    {"name": "sec_hashext", "args": "known_hash, orig_len, append_data, algo",
     "desc": "Hash length-extension (md5/sha1/sha256): forge append bytes + new hash without the secret."},
    {"name": "sec_aes", "args": "mode, data, key, iv, cipher, data_fmt, key_fmt",
     "desc": "AES-128/192/256 ECB/CBC encrypt/decrypt (PKCS#7). mode encrypt/decrypt; cipher ecb/cbc."},
    {"name": "sec_cipher_solve", "args": "text",
     "desc": "Brute-force classical ciphers (Caesar/ROT, Atbash, Morse, base-N) — handy for CTFs."},
]


class AgentError(Exception):
    pass


class Denied(Exception):
    """Raised when the user declines a confirmation, or a guardrail blocks an action."""


class Tools:
    """Executes tool calls behind the guardrails. Stateless except for config."""

    def __init__(self, settings, store, confirm_cb=None, log_cb=None, kill=None, output_cb=None,
                 extra_roots=None):
        self._settings = settings
        self._store = store
        self._confirm_cb = confirm_cb      # (tool, description) -> bool
        self._log_cb = log_cb              # (entry_dict) -> None
        self._output_cb = output_cb        # (text) -> None   live stdout of long commands
        self._kill = kill or threading.Event()
        # A folder pinned to the current chat is an allowed root for this run only,
        # on top of the configured ones (not persisted to settings).
        self._extra_roots = [p for p in (extra_roots or []) if p]

    # -- guardrails -------------------------------------------------------
    def _cfg(self):
        return self._settings.get("agent") or {}

    def _allowed_roots(self) -> list[Path]:
        roots = []
        for p in list(self._cfg().get("allowed_folders") or []) + list(self._extra_roots):
            try:
                roots.append(Path(p).expanduser().resolve())
            except Exception:
                pass
        return roots

    def _check_path(self, path: str) -> Path:
        if not path or not str(path).strip():
            raise Denied("No path given.")
        try:
            target = Path(path).expanduser().resolve()
        except Exception as e:
            raise Denied(f"Bad path: {e}")
        hit = sensitive_hit(str(target))
        if hit:
            raise Denied(f"Protected location ({hit}) — browser profile data and credential "
                         "stores are off-limits. Ask the user to handle this themselves.")
        roots = self._allowed_roots()
        if not roots:
            raise Denied("No allowed folders are configured. Add one in Settings > PC Agent.")
        for root in roots:
            try:
                if target == root or root in target.parents:
                    return target
            except Exception:
                continue
        raise Denied(f"Path is outside the allowed folders: {target}")

    def _check_dir(self, path: str) -> Path:
        """Like _check_path but the target must be an existing folder in an allowed root."""
        p = self._check_path(path)
        if not p.is_dir():
            raise Denied(f"Not a folder (or does not exist yet): {p}")
        return p

    def _needs_confirm(self, tool: str) -> bool:
        key = _CONFIRM_KEY.get(tool, tool)
        return bool((self._cfg().get("confirm") or {}).get(key, True))

    def _confirm(self, tool: str, description: str):
        if self._kill.is_set():
            raise Denied("Agent stopped.")
        if self._needs_confirm(tool) and self._confirm_cb:
            if not self._confirm_cb(tool, description):
                raise Denied("You declined this action.")

    def _log(self, tool, args, result, status):
        try:
            entry = self._store.add_agent_log(tool, args, result, status)
        except Exception:
            entry = {"tool": tool, "args": json.dumps(args or {}),
                     "result": (result or "")[:4000], "status": status, "created_at": time.time()}
        if self._log_cb:
            try:
                self._log_cb(entry)
            except Exception:
                pass
        return entry

    # -- dispatch ---------------------------------------------------------
    def run(self, tool: str, args: dict) -> str:
        """Run one tool call. Logs it, enforces guardrails, returns an observation string."""
        if self._kill.is_set():
            raise Denied("Agent stopped.")
        fn = getattr(self, f"_t_{tool}", None)
        if not fn:
            self._log(tool, args, f"unknown tool '{tool}'", "error")
            return f"ERROR: unknown tool '{tool}'"
        try:
            out = fn(args or {})
            self._log(tool, args, out, "ok")
            return out
        except Denied as e:
            self._log(tool, args, str(e), "denied")
            return f"DENIED: {e}"
        except Exception as e:
            self._log(tool, args, repr(e), "error")
            return f"ERROR: {e!r}"

    # -- security toolkit (safe, read-only; no confirmation) --------------
    @staticmethod
    def _sec_out(r) -> str:
        return json.dumps(r, ensure_ascii=False, indent=2)

    def _t_sec_decode(self, a) -> str:
        from . import security
        return self._sec_out(security.decode(a.get("text", ""), a.get("scheme", "base64")))

    def _t_sec_encode(self, a) -> str:
        from . import security
        return self._sec_out(security.encode(a.get("text", ""), a.get("scheme", "base64")))

    def _t_sec_hash(self, a) -> str:
        from . import security
        return self._sec_out(security.hash_text(a.get("text", ""), a.get("algos")))

    def _t_sec_hash_identify(self, a) -> str:
        from . import security
        return self._sec_out(security.hash_identify(a.get("value", a.get("text", ""))))

    def _t_sec_jwt_decode(self, a) -> str:
        from . import security
        return self._sec_out(security.jwt_decode(a.get("token", a.get("text", ""))))

    def _t_sec_dns(self, a) -> str:
        from . import security
        return self._sec_out(security.dns_lookup(a.get("host", a.get("domain", ""))))

    def _t_sec_ip_info(self, a) -> str:
        from . import security
        return self._sec_out(security.ip_info(a.get("target", a.get("ip", a.get("host", "")))))

    def _t_sec_cidr(self, a) -> str:
        from . import security
        return self._sec_out(security.cidr_calc(a.get("cidr", "")))

    def _t_sec_my_ip(self, a) -> str:
        from . import security
        return self._sec_out(security.my_ip(a.get("target", "")))

    def _t_sec_extract_ips(self, a) -> str:
        from . import security
        return self._sec_out(security.extract_ips(a.get("text", "")))

    def _t_sec_revshell(self, a) -> str:
        from . import security
        return self._sec_out(security.revshell(a.get("lhost", ""), a.get("lport", 4444)))

    def _t_sec_payloads(self, a) -> str:
        from . import security
        return self._sec_out(security.payloads(a.get("category", "")))

    def _t_sec_cheatsheet(self, a) -> str:
        from . import security
        return self._sec_out(security.cheatsheet(a.get("name", "")))

    def _t_sec_nmap_parse(self, a) -> str:
        from . import security
        return self._sec_out(security.nmap_parse(a.get("text", "")))

    def _t_sec_magic_decode(self, a) -> str:
        from . import security
        return self._sec_out(security.magic_decode(a.get("text", "")))

    def _t_sec_rsa(self, a) -> str:
        from . import security
        return self._sec_out(security.rsa_ctf(a.get("n", ""), a.get("e", "65537"), a.get("c", "")))

    def _t_sec_hash_crack(self, a) -> str:
        from . import security
        return self._sec_out(security.hash_crack(a.get("hash_value", a.get("hash", "")), a.get("algo", "md5")))

    def _t_sec_jwt_crack(self, a) -> str:
        from . import security
        return self._sec_out(security.jwt_crack(a.get("token", "")))

    def _t_sec_jwt_forge(self, a) -> str:
        from . import security
        return self._sec_out(security.jwt_forge(a.get("payload", "{}"), a.get("alg", "none"), a.get("secret", "")))

    def _t_sec_transfer(self, a) -> str:
        from . import security
        return self._sec_out(security.transfer_cheatsheet(a.get("lhost", "LHOST"), a.get("lport", 80)))

    def _t_sec_webshells(self, a) -> str:
        from . import security
        return self._sec_out(security.webshells(a.get("kind", "")))

    def _t_sec_msfvenom(self, a) -> str:
        from . import security
        return self._sec_out(security.msfvenom(a.get("lhost", "LHOST"), a.get("lport", 4444)))

    def _t_sec_hexdump(self, a) -> str:
        from . import security
        return self._sec_out(security.hexdump(a.get("data", ""), a.get("encoding", "text")))

    def _t_sec_strings(self, a) -> str:
        from . import security
        return self._sec_out(security.strings_extract(a.get("data", ""), a.get("encoding", "hex"), a.get("min_len", 4)))

    def _t_sec_xor_brute(self, a) -> str:
        from . import security
        return self._sec_out(security.xor_brute(a.get("data", ""), a.get("encoding", "hex")))

    def _t_sec_file_id(self, a) -> str:
        from . import security
        return self._sec_out(security.file_identify(a.get("data", ""), a.get("encoding", "hex")))

    def _t_sec_cisco7(self, a) -> str:
        from . import security
        return self._sec_out(security.cisco_type7(a.get("value", ""), a.get("mode", "decode")))

    def _t_sec_crt(self, a) -> str:
        from . import security
        return self._sec_out(security.crt(a.get("remainders", ""), a.get("moduli", "")))

    def _t_sec_hashext(self, a) -> str:
        from . import security
        return self._sec_out(security.hash_extension(a.get("known_hash", ""), a.get("orig_len", 0),
                                                     a.get("append_data", ""), a.get("algo", "sha256")))

    def _t_sec_aes(self, a) -> str:
        from . import security
        return self._sec_out(security.aes_crypt(a.get("mode", "decrypt"), a.get("data", ""), a.get("key", ""),
                                                a.get("iv", ""), a.get("cipher", "cbc"),
                                                a.get("data_fmt", "base64"), a.get("key_fmt", "utf8")))

    def _t_sec_cipher_solve(self, a) -> str:
        from . import security
        return self._sec_out(security.cipher_solve(a.get("text", a.get("ciphertext", ""))))

    # -- tools ------------------------------------------------------------
    def _t_read_file(self, a) -> str:
        p = self._check_path(a.get("path", ""))
        self._confirm("read_file", f"Read file: {p}")
        if not p.is_file():
            raise AgentError(f"Not a file: {p}")
        if p.stat().st_size > 1_000_000:
            raise AgentError("File is larger than 1 MB; refusing to read it whole.")
        return p.read_text("utf-8", errors="replace")

    def _t_write_file(self, a) -> str:
        p = self._check_path(a.get("path", ""))
        content = a.get("content", "")
        self._confirm("write_file", f"Write {len(content)} chars to: {p}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, "utf-8")
        return f"Wrote {len(content)} characters to {p}"

    def _t_list_dir(self, a) -> str:
        p = self._check_path(a.get("path", ""))
        self._confirm("list_dir", f"List folder: {p}")
        if not p.is_dir():
            raise AgentError(f"Not a folder: {p}")
        items = []
        for e in sorted(p.iterdir())[:500]:
            items.append(("[dir] " if e.is_dir() else "      ") + e.name)
        return "\n".join(items) or "(empty)"

    def _t_delete_path(self, a) -> str:
        p = self._check_path(a.get("path", ""))
        self._confirm("delete_path", f"DELETE file: {p}")
        if p.is_dir():
            raise Denied("Refusing to delete folders; only files.")
        if not p.exists():
            return f"Nothing to delete at {p}"
        p.unlink()
        return f"Deleted {p}"

    def _t_run_shell(self, a) -> str:
        cmd = (a.get("command") or "").strip()
        if not cmd:
            raise AgentError("No command given.")
        # Safety floor: a shell command must not reach browser profile data or
        # credential stores (the in-process file guard can't see a child process).
        hit = sensitive_hit(cmd) or sensitive_hit(a.get("cwd", ""))
        if hit:
            raise Denied(f"Refusing this command: it touches a protected location ({hit}) — "
                         "browser history/cookies/saved logins and credential stores are "
                         "off-limits. The user must do this themselves if they want it.")
        # Working directory: the model may name a project folder (must be allowed);
        # otherwise the first allowed folder, so relative paths land somewhere sensible.
        if a.get("cwd"):
            workdir = self._check_dir(a["cwd"])
        else:
            roots = self._allowed_roots()
            workdir = roots[0] if roots else None
        default_to = int(self._cfg().get("shell_timeout_sec", 600) or 600)
        try:
            timeout = int(a.get("timeout") or default_to)
        except (TypeError, ValueError):
            timeout = default_to
        timeout = max(5, min(timeout, 3600))
        where = f" in {workdir}" if workdir else ""
        self._confirm("run_shell", f"Run shell command{where} (up to {timeout}s):\n{cmd}")
        rc, out, timed_out = self._run_proc(cmd, str(workdir) if workdir else None, timeout)
        return self._format_shell(out, rc, timed_out, timeout)

    @staticmethod
    def _format_shell(out: str, rc: int, timed_out: bool, timeout: int) -> str:
        """Render a process result the way the agent loop and action log expect."""
        if timed_out:
            return (out + f"\n\n[stopped: exceeded the {timeout}s time limit. "
                          "Re-run with a higher 'timeout' if the job genuinely needs longer.]").strip()
        if not out:
            return f"(no output, exit code {rc})"
        return out + (f"\n\n[exit code {rc}]" if rc else "")

    def run_verify(self, command: str, cwd: str | None = None, timeout: int = 900):
        """Run a user-set verification command behind the same guardrails and return
        (ok, output). ok is True ONLY on a clean exit 0 — a timeout, a blocked command,
        or any non-zero exit counts as not-done. Used by the autonomous completion gate."""
        cmd = (command or "").strip()
        if not cmd:
            return True, "(no verify command configured)"
        hit = sensitive_hit(cmd) or sensitive_hit(cwd or "")
        if hit:
            return False, f"Verify command blocked: it touches a protected location ({hit})."
        try:
            if cwd:
                workdir = str(self._check_dir(cwd))
            else:
                roots = self._allowed_roots()
                workdir = str(roots[0]) if roots else None
        except Denied as e:
            return False, f"Verify command working folder rejected: {e}"
        try:
            timeout = max(5, min(int(timeout or 900), 3600))
        except (TypeError, ValueError):
            timeout = 900
        try:
            rc, out, timed_out = self._run_proc(cmd, workdir, timeout)
        except Exception as e:
            self._log("verify", {"command": cmd, "cwd": workdir}, repr(e), "error")
            return False, f"Verify command could not run: {e}"
        text = self._format_shell(out, rc, timed_out, timeout)
        ok = (rc == 0) and not timed_out
        self._log("verify", {"command": cmd, "cwd": workdir}, text, "ok" if ok else "error")
        return ok, text

    def _run_proc(self, cmd: str, cwd: str | None, timeout: int):
        """Run a PowerShell command, stream its output live, and enforce a timeout by
        killing the whole process tree (installers/compilers spawn child processes).
        Returns (returncode, captured_output, timed_out)."""
        # Offline lock: the in-process socket guard only covers Jarvis's own process,
        # so a spawned child (powershell/curl/git) could otherwise reach the internet.
        # Refuse outbound-network commands, and dead-proxy anything that slips past.
        env = None
        if netguard.is_blocked() and not netguard.allowed_now():
            hit = _NET_CMD_RE.search(cmd)
            if hit:
                raise AgentError(
                    "Offline lock is ON, so shell commands may not reach the network. "
                    f"This command uses '{hit.group(1)}', which makes an outbound connection. "
                    "Do the task offline, or ask the user to turn the offline lock off in "
                    "Settings if they truly want this to go online.")
            env = os.environ.copy()
            for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY",
                       "http_proxy", "https_proxy", "all_proxy", "ftp_proxy"):
                env[_k] = "http://127.0.0.1:1"  # dead port -> HTTP(S) clients fail fast
            env["NO_PROXY"] = env["no_proxy"] = ""
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            cwd=cwd, env=env, creationflags=flags)
        head, tail = [], []           # keep the start and the (more useful) end of long logs
        head_cap, tail_cap, total = 120, 200, [0]
        timed_out = [False]

        def killer():
            timed_out[0] = True
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True, creationflags=flags)
            except Exception:
                pass
        timer = threading.Timer(timeout, killer)
        timer.start()
        try:
            for line in proc.stdout:
                if self._kill.is_set():
                    killer()
                    break
                total[0] += 1
                if total[0] <= head_cap:
                    head.append(line)
                else:
                    tail.append(line)
                    if len(tail) > tail_cap:
                        tail.pop(0)
                if self._output_cb:
                    try:
                        self._output_cb(line.rstrip("\n"))
                    except Exception:
                        pass
            proc.wait()
        finally:
            timer.cancel()
        lines = head
        if total[0] > head_cap + len(tail):
            lines = head + [f"... ({total[0] - head_cap - len(tail)} lines omitted) ...\n"] + tail
        elif tail:
            lines = head + tail
        out = "".join(lines).strip()
        return proc.returncode, out, timed_out[0]

    def _t_open_app(self, a) -> str:
        name = (a.get("name") or "").strip()
        if not name:
            raise AgentError("No app name given.")
        self._confirm("open_app", f"Open: {name}")
        os.startfile(name)  # noqa: S606 - Windows shell open, user-confirmed
        return f"Opened {name}"

    def _t_fetch_web(self, a) -> str:
        url = (a.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            raise AgentError("URL must start with http:// or https://")
        self._confirm("fetch_web", f"Fetch URL: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-Agent/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 - user-confirmed GET
            raw = r.read(2_000_000)
        text = raw.decode("utf-8", errors="replace")
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:4000]


# --- action parsing ------------------------------------------------------
# A ```action / ```json fence, or a bare {"tool": ...} object. We pull the JSON
# out by brace-matching (string-aware) rather than a non-greedy regex: `\{.*?\}`
# mis-counts the braces whenever the JSON is nested or wraps a script, which made
# a single write_file block fail to parse and silently end a whole agent run.
_FENCE_RE = re.compile(r"```(?:action|json)?[ \t]*\r?\n?(.*?)```", re.DOTALL)
_MARKER_RE = re.compile(r"```(?:action|json)\b|\"tool\"\s*:", re.IGNORECASE)


def _json_objects(text: str):
    """Yield each top-level {...} substring, counting braces correctly even when
    strings inside contain braces, quotes or escapes."""
    n = len(text or "")
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = esc = False
        j = i
        while j < n:
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    yield text[i:j + 1]
                    break
            j += 1
        i = j + 1


def _loads_lenient(blob: str):
    """json.loads with one repair pass for the most common model mistake: lone
    backslashes (Windows paths, regexes) that are not valid JSON escapes."""
    try:
        return json.loads(blob)
    except ValueError:
        pass
    repaired = re.sub(r'\\(?![\\"/bfnrtu])', r"\\\\", blob)
    try:
        return json.loads(repaired)
    except ValueError:
        return None


def has_action_marker(text: str) -> bool:
    """True if the text was clearly trying to call a tool, so a parse failure
    means 'malformed action block', not 'the model's final answer'."""
    return bool(_MARKER_RE.search(text or ""))


def parse_action(text: str):
    """Return (tool, args) for the first well-formed tool call in text, else None.

    Tries every ```action/```json block (then any bare object), brace-matched and
    with a lenient JSON repair, so one malformed block no longer aborts the run.
    Accepts both the nested shape ({"tool", "args": {...}}) and the flat shape
    ({"tool", "path", "content"}) the model uses interchangeably.
    """
    text = text or ""
    candidates = []
    for m in _FENCE_RE.finditer(text):
        candidates.extend(_json_objects(m.group(1)))
    if not candidates:
        candidates = list(_json_objects(text))
    for blob in candidates:
        obj = _loads_lenient(blob)
        if not isinstance(obj, dict):
            continue
        tool = obj.get("tool") or obj.get("name") or obj.get("action")
        if not tool:
            continue
        args = obj.get("args") or obj.get("arguments") or obj.get("input")
        if not isinstance(args, dict):
            # flat shape: every field except the tool-name keys is an argument
            args = {k: v for k, v in obj.items()
                    if k not in ("tool", "name", "action", "args", "arguments", "input")}
        return str(tool), args
    return None


def system_prompt(allowed_folders) -> str:
    lines = [f"- {t['name']}({t['args']}) — {t['desc']}" for t in TOOLS_SPEC]
    roots = "\n".join(f"  {f}" for f in (allowed_folders or [])) or "  (none configured)"
    return (
        "You are Jarvis, a local PC agent. You can control this Windows computer "
        "through tools. Work step by step.\n\n"
        "To use a tool, reply with ONE fenced action block and nothing else:\n"
        "```action\n"
        '{"tool": "<name>", "args": {<arguments>}}\n'
        "```\n"
        "After each tool runs you will see its result, then you may use another tool "
        "or give your final answer. When you are done, reply with a normal message and "
        "NO action block.\n\n"
        "Available tools:\n" + "\n".join(lines) + "\n\n"
        "File tools only work inside these allowed folders:\n" + roots + "\n\n"
        "BUILDING SOFTWARE — when the user asks you to build, create, or set up a project:\n"
        "1. Actually do it with tools. Do NOT just paste code into your reply and stop — "
        "write each file with write_file, then install and compile with run_shell.\n"
        "2. Create files with write_file (it makes missing parent folders). The project "
        "folder must be inside an allowed folder above; if the user named one that is not "
        "listed, say so and ask them to add it in Settings > PC Agent.\n"
        "3. Install dependencies and build with run_shell, passing cwd set to the project "
        "folder. Use the right tool for the stack (pip, npm, cargo, cmake, dotnet, etc.) and "
        "a generous timeout for installs/compiles.\n"
        "4. Read the command output. If it failed, fix the file or command and try again. "
        "Keep going until it builds or you are truly stuck, then report what happened.\n\n"
        "Destructive actions (write, delete, shell, open) may ask the user to confirm. "
        "Never claim you did something a tool did not confirm. Be concise in prose; let the "
        "tool results show the work."
    )


# Explicit external-tool invocation: "use REA to ..." / "use Shannon to ...".
_EXPLICIT_RE = re.compile(r"\buse\s+(rea|shannon)\b\s*(?:to\s+)?(.*)", re.IGNORECASE)

# --- auto-detecting a "do it on my PC" request ---------------------------
# A build/filesystem request should run through the agent (which has the tools),
# not plain chat (where the model can only print text and will say it "can't").
_ACT_VERB = re.compile(
    r"\b(build|rebuild|create|make|set\s*up|scaffold|generate|implement|install|"
    r"compile|recompile|develop|deploy|run|execute|download|clone|"
    r"initialis[ez]e|bootstrap|fix|refactor|add|save|write)\b", re.I)
_ACT_TARGET = re.compile(
    r"([A-Za-z]:[\\/]"                                  # a drive path, e.g. D:\...
    r"|\b(project|app|application|program|script|website|site|tool|library|"
    r"package|module|game|bot|server|api|cli|folder|directory|repo|repository)\b"
    r"|\b(in|into|under|to)\s+[A-Za-z]:[\\/]"           # "in D:\..."
    r"|\.(py|js|ts|rs|go|c|cpp|cs|java|html|css|json|toml|sh|ps1|bat|exe|dll)\b"  # a filename
    r"|\b(npm|pip|cargo|dotnet|cmake|gcc|clang|node|yarn|pnpm|gradle|maven)\b"    # a build tool
    r"|\bbuild\b|\binstall\b)", re.I)
# Plain questions about how to do something are NOT agent tasks.
_INFO_LEAD = re.compile(
    r"^\s*(how\b|what\b|why\b|when\b|where\b|which\b|who\b|whose\b|should\s+i\b|"
    r"is\s+it\b|are\s+there\b|can\s+you\s+explain\b|explain\b|tell\s+me\s+about\b|"
    r"what'?s\s+the\s+difference\b|do\s+you\s+(know|think)\b)", re.I)
# Direct filesystem/command phrasings always count.
_FS_DIRECT = re.compile(
    r"\b(read|open|list|show|delete|remove|edit|append)\s+(the\s+)?"
    r"(file|folder|directory|contents?)\b"
    r"|\brun\s+(the\s+)?(command|shell|script|powershell)\b"
    r"|\b(write|save|create)\s+(a\s+)?(file|folder|directory|the file)\b", re.I)


def wants_agent(text: str) -> bool:
    """True if the message asks Jarvis to act on this PC (build/install/files),
    so send() can route it through the agent even if the wrench wasn't clicked."""
    t = (text or "").strip()
    if not t:
        return False
    if _EXPLICIT_RE.search(t) or _FS_DIRECT.search(t):
        return True
    if _INFO_LEAD.match(t):
        return False
    return bool(_ACT_VERB.search(t) and _ACT_TARGET.search(t))


def explicit_tool(text: str):
    """If the user explicitly named REA or Shannon, return (tool_name, task)."""
    m = _EXPLICIT_RE.search(text or "")
    if not m:
        return None
    return m.group(1).lower(), (m.group(2) or "").strip()
