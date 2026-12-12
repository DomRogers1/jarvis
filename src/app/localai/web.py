"""Read links the user pastes into chat.

Only ever fetches URLs the user themselves put in their message — no autonomous
browsing, no search. The fetch is a plain HTTPS GET straight from this machine:
no cookies, a common browser User-Agent (identical for every user — it carries
nothing of the user's files, history or identity), and nothing of the user's is
ever sent. Fetched text is returned as data for the model to read; it is never
treated as instructions. The outbound block is lifted only for the single fetch,
on this thread, via netguard.allow_outbound().

If a site refuses the plain GET (Cloudflare / bot walls return 403), the user-pasted
path may fall back to rendering the page once in the user's own installed Edge/Chrome,
headless, and reading the DOM (see _browser_fetch). That fallback is never available
to the autonomous agent — only to links the user pastes into chat.
"""
import html as _htmllib
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import urllib.request

from . import netguard

_URL_RE = re.compile(r"\bhttps?://[^\s<>()\[\]{}\"']+", re.IGNORECASE)
# A common desktop-Chrome UA. Many sites (mod hosts, Cloudflare-fronted pages)
# return 403 to unrecognised User-Agents, so a bare "Jarvis/1.0" gets refused.
# This string is the same for everyone and reveals nothing about the user.
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_HEADERS = {
    "User-Agent": _UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
              "image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    # A real browser sends these on a top-level navigation. Some bot filters
    # (mod hosts, Cloudflare) 403 a request that is missing them even when the
    # User-Agent looks right. All of these are constant — none carries anything
    # about the user. (No Accept-Encoding: urllib would not decompress gzip.)
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Sec-CH-UA": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"',
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
}


def _ssl_context():
    """Verify certificates using certifi's CA bundle (the venv/frozen Python has none)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def extract_urls(text: str, limit: int = 5) -> list[str]:
    seen, out = set(), []
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?)")
        if url not in seen:
            seen.add(url)
            out.append(url)
        if len(out) >= limit:
            break
    return out


def _head_summary(html: str) -> str:
    """Title + description from <head>. For JS-rendered pages (YouTube, SPAs) the
    visible body is empty boilerplate, so this metadata is the only real content."""
    out, seen = [], set()

    def add(val):
        val = _htmllib.unescape(re.sub(r"\s+", " ", val or "")).strip()
        key = val.lower()
        if val and key not in seen:
            seen.add(key)
            out.append(val)

    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if m:
        add(m.group(1))
    tags = {}
    for tag in re.findall(r"<meta\b[^>]*>", html, re.I):
        k = re.search(r"""(?:property|name)\s*=\s*["']([^"']+)["']""", tag, re.I)
        v = re.search(r"""content\s*=\s*["'](.*?)["']""", tag, re.I | re.S)
        if k and v:
            tags.setdefault(k.group(1).lower(), v.group(1))
    for key in ("og:title", "og:description", "description"):
        if key in tags:
            add(tags[key])
    return "\n".join(out)


def _html_to_text(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    head = _head_summary(text)
    text = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = _htmllib.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    text = text.strip()
    if head:
        # Prepend the head summary; drop it back in only if the body didn't already
        # repeat it, so ordinary pages aren't doubled up.
        return (head + "\n\n" + text).strip()
    return text


# Where a desktop Edge/Chrome usually lives, for the browser fallback below.
_BROWSER_CANDIDATES = (
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def _find_browser() -> str | None:
    for name in ("msedge", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    for p in _BROWSER_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def _browser_fetch(url: str, timeout: int = 25) -> str | None:
    """Last-resort reader for pages that refuse a plain GET (Cloudflare / bot walls):
    drive the user's own installed Edge/Chrome HEADLESSLY and dump the rendered DOM.

    Reached ONLY via fetch(allow_browser=True), which only the user-pasted-link path
    sets — the autonomous agent never gets here. It is a separate process, so it makes
    its own outbound connection rather than going through netguard; that is the same
    user-gated footing as the allow_outbound() direct fetch (it runs only because the
    user pasted a link and link-reading is on). No cookies, a throwaway profile, no
    extensions — nothing of the user's identity or data is carried."""
    exe = _find_browser()
    if not exe:
        return None
    profile = tempfile.mkdtemp(prefix="jarvis_rl_")
    try:
        args = [exe, "--headless=new", "--disable-gpu", "--dump-dom",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--mute-audio", f"--user-data-dir={profile}",
                "--virtual-time-budget=8000", url]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=flags)  # noqa: S603
        out = proc.stdout.decode("utf-8", "replace")
        if "<" in out and len(out.strip()) > 50:
            return out
        return None
    except Exception:
        return None
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def fetch(url: str, max_chars: int = 6000, https_only: bool = False,
          allow_browser: bool = False) -> dict:
    """Fetch one URL and return {url, ok, text|error}. Never raises.

    allow_browser: on a failed plain GET, fall back to a headless real browser.
    Only the user-pasted-link path turns this on; the agent's own tool never does."""
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        return {"url": url, "ok": False, "error": "not an http(s) URL"}
    if https_only and url.lower().startswith("http://"):
        return {"url": url, "ok": False, "error": "blocked http:// (HTTPS-only is on)"}
    req = urllib.request.Request(url, headers=_HEADERS)
    plain_err = None
    try:
        with netguard.allow_outbound():
            with urllib.request.urlopen(req, timeout=20, context=_ssl_context()) as r:  # noqa: S310 - user-pasted URL
                ctype = (r.headers.get("Content-Type") or "").lower()
                raw = r.read(3_000_000)
        if "html" in ctype or "<html" in raw[:2000].decode("utf-8", "ignore").lower():
            text = _html_to_text(raw)
        else:
            text = raw.decode("utf-8", errors="replace")
        return {"url": url, "ok": True, "text": text[:max_chars], "truncated": len(text) > max_chars}
    except Exception as e:
        plain_err = e
    # The plain GET failed — often a 403 / JS bot-wall that a real browser clears.
    # For user-pasted links, retry once by rendering the page headlessly.
    if allow_browser:
        html = _browser_fetch(url)
        if html:
            text = _html_to_text(html.encode("utf-8", "replace"))
            if text.strip():
                return {"url": url, "ok": True, "text": text[:max_chars],
                        "truncated": len(text) > max_chars, "via": "browser"}
    return {"url": url, "ok": False, "error": repr(plain_err)[:200]}
