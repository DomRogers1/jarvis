/* Security toolkit tab — offline cyber-security utilities (Module: Security).
   Backend: localai/security.py via ctx.api.sec_*. Sub-tabs group the tools;
   each tool is a card with inputs, a Run button, and a result box. */
SettingsRegistry.register({
  id: "security",
  title: "Security",
  order: 60,
  async render(root, ctx) {
    const { el } = UI;
    const api = ctx.api;

    if (!document.getElementById("sec-styles")) {
      document.head.append(el("style", { id: "sec-styles" }, `
        .sec-nav{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 14px}
        .sec-tab{padding:6px 12px;border-radius:8px;border:1px solid var(--border,#3a3a3a);background:transparent;color:inherit;cursor:pointer;font-size:13px}
        .sec-tab:hover{border-color:var(--accent,#4f8cff)}
        .sec-tab.active{background:var(--accent,#4f8cff);color:#fff;border-color:transparent}
        .sec-card{margin-bottom:14px}
        .sec-line{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
        .sec-in{flex:1;min-width:220px}
        .sec-num{width:90px}
        .sec-ta{width:100%;font-family:inherit;box-sizing:border-box}
        .sec-out{white-space:pre-wrap;word-break:break-word;background:rgba(127,127,127,.12);padding:10px 12px;border-radius:8px;margin-top:8px;max-height:360px;overflow:auto;font-size:12px;font-family:ui-monospace,Menlo,Consolas,monospace}
        .sec-chk{display:inline-flex;align-items:center;gap:4px;font-size:13px}
        .sec-help{margin:4px 0 2px;font-size:12px}
        .sec-help>summary{cursor:pointer;color:var(--accent,#4f8cff);list-style:none;user-select:none;display:inline-block}
        .sec-help>summary::-webkit-details-marker{display:none}
        .sec-help>summary::before{content:"\\25B8 "}
        .sec-help[open]>summary::before{content:"\\25BE "}
        .sec-help .sec-help-body{padding:6px 2px 2px;opacity:.88;line-height:1.55}
        .sec-help .sec-help-body>div+div{margin-top:4px}
        .sec-help .sec-help-body b{opacity:.7;font-weight:600}
      `));
    }

    // ---- tiny local helpers --------------------------------------------
    const line = (...k) => el("div", { class: "sec-line" }, ...k);
    const ti = (ph, val) => el("input", { type: "text", placeholder: ph || "", value: val || "", class: "sec-in" });
    const num = (val, min, max) => el("input", { type: "number", value: val, min, max, class: "sec-num" });
    const ta = (ph, rows) => el("textarea", { placeholder: ph || "", rows: rows || 3, class: "sec-ta" });
    const sel = (opts) => { const s = el("select", { class: "sec-sel" }); for (const o of opts) s.append(el("option", { value: o }, o)); return s; };
    const outBox = () => el("pre", { class: "sec-out", hidden: true });
    const btn = (label, onclick) => el("button", { class: "btn primary small", text: label, onclick });

    const show = (o, text) => { o.hidden = false; o.textContent = text; };
    const stripOk = (r) => { if (r && typeof r === "object") { const { ok, ...rest } = r; return rest; } return r; };
    const dump = (o, r) => { if (r && r.ok === false) return show(o, "⚠ " + (r.error || "failed")); show(o, JSON.stringify(stripOk(r), null, 2)); };
    // wrap an async api call + render into the output box, with a working/err state
    const run = (o, call, fmt) => async () => {
      show(o, "Working…");
      try { const r = await call(); o.textContent = ""; (fmt || dump)(o, r); o.hidden = false; }
      catch (e) { show(o, "Error: " + e); }
    };
    // ---- per-tool help ('How to use' dropdown) -------------------------
    const HELP = {
      "Encode / Decode": { what: "Convert text to/from common encodings (base64/32/58/62/85, hex, URL, HTML, ROT13/47).", how: "Paste text or an encoded value, pick the Scheme, then click Encode or Decode." },
      "Hashes": { what: "Computes MD5, SHA-1, SHA-256 and SHA-512 of your text all at once.", how: "Type the text and click Hash, then copy whichever digest you need." },
      "HMAC": { what: "Keyed-hash message authentication code — proves a message came from someone holding the key.", how: "Enter the message and secret key, pick the algorithm, click Sign." },
      "Hash identifier": { what: "Guesses the hash algorithm from a hash's length and shape.", how: "Paste the hash and click Identify, then use a candidate to choose a cracker mode." },
      "Entropy": { what: "Shannon entropy per character; high (~3.5+ bits) usually means random, encrypted or compressed data.", how: "Paste a string or blob and click Measure." },
      "XOR cipher": { what: "Repeating-key XOR, the classic CTF obfuscation. Same op encrypts and decrypts.", how: "Enter the text and a key, click XOR; output is shown as hex/base64/text." },
      "AES (ECB / CBC)": { what: "AES-128/192/256 encrypt/decrypt with PKCS#7 padding, pure-Python and offline.", how: "Paste data, choose encrypt/decrypt and mode, set the key (and its format), set IV hex for CBC, pick the data in/out format, then Run." },
      "Cisco type-7": { what: "Decodes (or encodes) Cisco 'password 7' strings — a weak, fully reversible obfuscation.", how: "Paste the type-7 string, choose decode (or encode), click Run." },
      "CRT solver": { what: "Chinese Remainder Theorem — finds x from a set of remainders and moduli. Common in RSA CTFs.", how: "Enter comma-separated remainders and moduli in matching order, click Solve." },
      "Hash length-extension": { what: "Forges H(secret + data + append) knowing only the hash and total length — the classic MAC-bypass attack (md5/sha1/sha256).", how: "Paste the known hash, set the byte length of secret+data, type the data to append, pick the algorithm, Forge; use the forged suffix + new hash." },
      "JWT decoder": { what: "Decodes a JWT (does NOT verify it) and flags weak settings like alg:none, symmetric signing and missing expiry.", how: "Paste the token and click Decode & inspect." },
      "JWT forger": { what: "Mints an alg:none token, or re-signs a payload with a secret you know or cracked.", how: "Edit the JSON payload, pick the alg (none or HS*), enter the secret for HS*, click Forge." },
      "Strength": { what: "Rates a password's entropy and estimates how long it would take to crack.", how: "Type a password and click the button." },
      "Generate password": { what: "Generates a strong random password.", how: "Set the length and character options, click Generate." },
      "Passphrase": { what: "Generates a memorable multi-word passphrase.", how: "Choose the number of words and click Generate." },
      "CTF cipher solver": { what: "Auto-tries classical ciphers (Caesar/ROT, Atbash, Morse, etc.) against your input.", how: "Paste the ciphertext, click Solve, scan the candidate outputs." },
      "HTTP repeater": { what: "Sends a custom HTTP request and shows the raw response — a mini Burp Repeater.", how: "Set method, URL, headers and body, then Send." },
      "Security headers": { what: "Fetches a site and grades its security headers (HSTS, CSP, X-Frame-Options, etc.).", how: "Enter the URL and click Check." },
      "Cookie analyzer": { what: "Flags cookies missing Secure, HttpOnly or SameSite protections.", how: "Enter a URL (or paste a Set-Cookie header) and click Analyze." },
      "DNS lookup": { what: "Resolves DNS records (A/AAAA/MX/etc.) for a domain.", how: "Enter the domain and click Lookup." },
      "IP info": { what: "Details about an IP: type, reverse DNS, and whether it is private or public.", how: "Enter the IP and click Lookup." },
      "TLS certificate": { what: "Fetches and summarises a server's TLS certificate — issuer, SANs, validity dates.", how: "Enter host or host:port and click Fetch." },
      "Subnet (CIDR) calculator": { what: "Works out network/broadcast addresses, host range and host count for a CIDR.", how: "Enter a CIDR like 10.0.0.0/24 and click Calculate." },
      "Port scanner": { what: "TCP-connect scan of common or listed ports on a single host. Authorised targets only.", how: "Enter the host and optional port list, click Scan." },
      "Network mapper": { what: "Sweeps a CIDR/range for live hosts and open ports. Authorised networks only.", how: "Enter a CIDR or range and click Map." },
      "IP puller (local / LHOST / external)": { what: "Shows your own addresses: local + VPN/tun interfaces and the default-route source IP (the LHOST for reverse shells on HTB/THM), plus your external/public IP on demand.", how: "Click 'Pull my IPs' for local/VPN addresses — give a target first to get the exact source IP for reaching it. Click 'Pull external IP' to fetch your public IP; that one goes online." },
      "Extract IPs": { what: "Pulls every IPv4/IPv6 address out of pasted text.", how: "Paste logs or tool output and click Extract." },
      "Directory brute-force": { what: "Discovers hidden web paths/files from a wordlist. Authorised targets only.", how: "Enter the base URL and an optional wordlist file, click Run." },
      "Subdomain brute-force": { what: "Finds live subdomains from a wordlist via DNS resolution.", how: "Enter the domain and an optional wordlist, click Run." },
      "Nmap output parser": { what: "Turns nmap normal/greppable output into a clean host/port table.", how: "Paste the nmap output and click Parse." },
      "Banner grabber": { what: "Reads the service banner returned by a host:port.", how: "Enter the host and port, click Grab." },
      "Magic auto-decoder": { what: "Auto-detects and peels nested encodings (base64/hex/etc.) down to readable text.", how: "Paste the blob, click Decode, read the top candidate." },
      "Frequency analysis": { what: "Letter-frequency counts to help break substitution ciphers.", how: "Paste the ciphertext and click Analyze." },
      "Vigenère": { what: "Encrypts/decrypts the Vigenère polyalphabetic cipher.", how: "Enter the text and key, choose the mode, click Run." },
      "Rail fence": { what: "The rail-fence (zig-zag) transposition cipher.", how: "Enter the text and number of rails, choose encrypt/decrypt, click Run." },
      "Reverse-shell generator": { what: "Builds reverse-shell one-liners (bash, python, nc, PowerShell, etc.) for your LHOST/LPORT.", how: "Set LHOST and LPORT, pick the shell type, copy the line — start your listener first." },
      "Payload library": { what: "Ready-made payloads for SQLi, XSS, LFI, SSTI, cmdi, SSRF, open-redirect and XXE.", how: "Pick a category and copy a payload to try against an authorised target." },
      "Cheat-sheets": { what: "Quick references: TTY shell upgrade, Linux/Windows priv-esc checks, and how VoIP/WebRTC calls connect (STUN/TURN & IP privacy, incl. why Discord IP 'pullers' don't work).", how: "Pick a sheet and click Show." },
      "My live connections": { what: "Lists your OWN machine's active (established) TCP connections and the process behind each — like netstat. Your data only, nobody else's.", how: "Click Show connections. Note: voice/VoIP runs over UDP, which the OS doesn't track per-peer, so a call's audio peer won't appear here — that needs a packet capture (Wireshark). See the voip-webrtc cheat-sheet." },
      "Hash cracker": { what: "Dictionary-cracks a hash against a wordlist.", how: "Paste the hash, pick the algorithm, give an optional wordlist file, click Crack." },
      "JWT secret cracker": { what: "Brute-forces the HMAC secret of an HS256/384/512 JWT.", how: "Paste the token and an optional wordlist, click Crack." },
      "RSA CTF helper": { what: "Recovers an RSA private key or decrypts for weak keys (small factors, Pollard rho, Wiener).", how: "Paste n and e (and c to decrypt), click Run. Works only on weak/CTF keys." },
      "CORS checker": { what: "Sends a cross-origin request and flags CORS misconfigurations.", how: "Enter the target URL and an Origin to test, click Check." },
      "Tech / WAF fingerprint": { what: "Guesses the server stack and WAF from headers, cookies and body markers.", how: "Enter the URL and click Fingerprint." },
      "Whois": { what: "Registration data via port-43 whois. Needs internet.", how: "Enter a domain or IP and click Lookup." },
      "File-transfer cheat-sheet": { what: "Download/upload one-liners for Linux and Windows (wget, curl, certutil, scp, nc, base64).", how: "Set LHOST and port, click Show, copy the matching line." },
      "PowerShell download cradles": { what: "Common IEX download-and-run one-liners.", how: "Enter the payload URL and click Show." },
      "Webshell snippets": { what: "Minimal webshells by language.", how: "Pick the language, click Show, and drop it where you can execute it (authorised targets only)." },
      "msfvenom builder": { what: "Builds msfvenom command lines — it does not run them.", how: "Set LHOST and LPORT, click Build, then run the command in your own shell." },
      "Hexdump + file-type": { what: "Hex view of your input plus a magic-byte file-type guess.", how: "Paste the data, set the input format (text/hex/base64), click Dump." },
      "Strings": { what: "Pulls printable ASCII and UTF-16 strings out of a binary blob.", how: "Paste the data, set the input format, click Extract." },
      "Single-byte XOR brute": { what: "Tries all 256 single-byte XOR keys and ranks the most English-looking output.", how: "Paste the ciphertext as hex or base64, pick the format, click Brute." },
      "ZIP password cracker": { what: "Dictionary-cracks a legacy ZipCrypto zip (not AES-encrypted zips).", how: "Enter the path to the .zip and an optional wordlist file, click Crack." },
      "TLS version / cipher scan": { what: "Shows which SSL/TLS versions a server accepts and flags deprecated ones.", how: "Enter the host and port (usually 443), click Scan." },
      "SMTP user enum (VRFY)": { what: "Probes an SMTP server for valid usernames via the VRFY command. Authorised targets only.", how: "Enter the mail host/port and users (comma-separated), click Enumerate." },
      "FTP anonymous login": { what: "Tests whether anonymous FTP is allowed and lists the root.", how: "Enter the host and port, click Try." },
      "HTTP methods / verb tampering": { what: "Lists allowed HTTP methods (via OPTIONS + a safe TRACE probe) and flags risky verbs.", how: "Enter the URL and click Check. PUT/DELETE are reported from the Allow header, never actually sent." },
      "Subdomain takeover check": { what: "Matches dangling-service fingerprints (GitHub Pages, S3, Heroku, etc.) that signal a takeover.", how: "Enter the subdomain and click Check." },
      "Login brute-forcer": { what: "POSTs a password list at a login form. Bounded and optionally delayed. Authorised targets only.", how: "Set the URL, username, the form field names, and a FAILURE (or SUCCESS) marker string so hits can be detected; add an optional wordlist, click Brute-force." },
      "FUZZ fuzzer (ffuf-lite)": { what: "Replaces the word FUZZ in a URL (or header) with each wordlist entry and filters by status code.", how: "Put FUZZ in the URL (or a 'Host: FUZZ.target.com' header for vhosts), set an optional wordlist and hide/match status, click Fuzz." },
      "SQLi tester": { what: "Fires error-, boolean- and time-based probes at one parameter and reports SQLi indicators.", how: "Enter the URL, the parameter name and method, click Test. Always verify a hit manually." },
      "Open-redirect tester": { what: "Injects redirect payloads into a parameter and watches the Location header.", how: "Enter the URL and the redirect parameter (e.g. url, next, redirect), click Test." },
      "XSS tester (reflected)": { what: "Injects a unique marker with HTML special characters into a parameter and checks whether it reflects back unencoded (reflected XSS).", how: "Enter the URL, the parameter and the method, click Test. A 'reflected raw' hit means verify it in a browser." },
      "LFI / path-traversal tester": { what: "Injects directory-traversal payloads into a parameter and flags leaked system files (/etc/passwd, win.ini) or php://filter source leaks.", how: "Enter the URL, the parameter and the method, click Test." },
      "SSTI tester": { what: "Injects template-engine maths (e.g. {{1337*1337}}) and detects if the server evaluates it — server-side template injection, often a path to RCE.", how: "Enter the URL, the parameter and the method, click Test; the reported engine tells you which RCE payloads to try next." },
      "Command-injection tester": { what: "Probes a parameter for OS command injection — first output-based (echoes a random token) then time-based (a 5s sleep).", how: "Enter the URL, the parameter and the method, click Test. Verify any hit manually." },
      "403 bypass tester": { what: "Tries the classic access-control bypasses on a forbidden URL — path tweaks (trailing slash, %2e, ..;/, case) and spoofed headers (X-Original-URL, X-Forwarded-For). Read-only GETs only.", how: "Paste the 403/401 URL and click Test; any variant returning <400 is a candidate bypass." },
      "Parameter miner": { what: "Finds hidden GET/POST parameters a page secretly accepts (Arjun-lite), by fuzzing parameter names and flagging ones that reflect their value or change the response.", how: "Enter the URL and method, give an optional param-name wordlist, click Mine." },
      "CSRF / form checker": { what: "Pulls every form from a page and flags POST forms with no anti-CSRF token, plus cookies set without SameSite.", how: "Enter the URL of a page that has a form and click Check." },
      "Pwned password (HIBP, no key)": { what: "Checks a password against Have I Been Pwned using k-anonymity — only the first 5 chars of its SHA-1 ever leave your PC. Online.", how: "Type the password and click Check." },
      "Shodan host lookup": { what: "Shows the open ports and services Shodan has seen for an IP. Online; your key is used per-call and never stored.", how: "Enter the IP and your Shodan API key, click Lookup." },
      "VirusTotal lookup": { what: "Reputation of a file hash, domain or IP. Online; your key is used per-call and never stored.", how: "Enter the indicator and your VirusTotal API key, click Lookup." },
      "HIBP breached account": { what: "Lists which breaches an email address appears in. Online; your key is used per-call and never stored.", how: "Enter the email and your paid HIBP API key, click Check." },
      "Explain a concept / CVE": { what: "The local model explains a security concept, tool or CVE in plain terms.", how: "Type the topic or CVE id and click Explain." },
      "Explain a finding": { what: "The local model explains what a scan finding means and how to remediate it.", how: "Paste the finding text and click Explain." },
      "Practice questions": { what: "Generates practice/quiz questions on a topic to study with.", how: "Enter a topic and click Generate." },
      "Analyse a payload / snippet": { what: "The local model explains what a payload or code snippet does, step by step.", how: "Paste the code or payload and click Analyse." },
    };

    const card = (title, desc, ...kids) => {
      const h = HELP[title];
      const help = h ? el("details", { class: "sec-help" },
        el("summary", { text: "How to use" }),
        el("div", { class: "sec-help-body" },
          el("div", {}, el("b", { text: "What — " }), h.what),
          el("div", {}, el("b", { text: "How — " }), h.how))) : null;
      return el("div", { class: "set-group sec-card" },
        el("h3", { text: title }),
        desc ? el("div", { class: "hint", text: desc }) : null,
        help, ...kids);
    };

    // ---- sub-tab scaffolding -------------------------------------------
    const nav = el("div", { class: "sec-nav" });
    const wrap = el("div");
    const panes = {};
    const select = (k) => { for (const key in panes) panes[key].hidden = key !== k;
      for (const b of nav.children) b.classList.toggle("active", b.dataset.k === k); };
    const pane = (k, label) => { const p = el("div", { class: "sec-pane" }); p.hidden = true; panes[k] = p; wrap.append(p);
      const b = el("button", { class: "sec-tab", text: label, onclick: () => select(k) }); b.dataset.k = k; nav.append(b); return p; };

    // =====================================================================
    // Crypto & encoding
    // =====================================================================
    const pCrypto = pane("crypto", "Crypto & Encoding");
    {
      // encode / decode
      const inp = ta("Text or encoded value…");
      const scheme = sel(["base64", "base64url", "base32", "base58", "base62", "base85", "hex", "url", "html", "rot13", "rot47"]);
      const o = outBox();
      pCrypto.append(card("Encode / Decode", "Convert text to/from common encodings.",
        inp, line(el("label", { text: "Scheme" }), scheme,
          btn("Encode", run(o, () => api.sec_encode(inp.value, scheme.value), (b, r) => dump(b, r))),
          btn("Decode", run(o, () => api.sec_decode(inp.value, scheme.value)))), o));

      // hashes
      const h = ti("Text to hash"); const ho = outBox();
      pCrypto.append(card("Hashes", "MD5 / SHA-1 / SHA-256 / SHA-512 at once.",
        line(h, btn("Hash", run(ho, () => api.sec_hash(h.value),
          (b, r) => show(b, Object.entries(r.digests || {}).map(([k, v]) => `${k.padEnd(8)} ${v}`).join("\n"))))), ho));

      // hmac
      const ht = ti("Message"); const hk = ti("Key"); const ha = sel(["sha256", "sha1", "sha512", "md5"]); const hmo = outBox();
      pCrypto.append(card("HMAC", "Keyed-hash message authentication code.",
        line(ht, hk, ha, btn("Sign", run(hmo, () => api.sec_hmac(ht.value, hk.value, ha.value)))), hmo));

      // hash identify
      const hi = ti("Paste a hash…"); const hio = outBox();
      pCrypto.append(card("Hash identifier", "Guess a hash type from its shape.",
        line(hi, btn("Identify", run(hio, () => api.sec_hash_identify(hi.value),
          (b, r) => show(b, `length ${r.length}\n` + (r.candidates || []).join("\n"))))), hio));

      // entropy
      const en = ti("Text / blob"); const eno = outBox();
      pCrypto.append(card("Entropy", "Shannon entropy — high (~3.5+) suggests random/encrypted.",
        line(en, btn("Measure", run(eno, () => api.sec_entropy(en.value),
          (b, r) => show(b, `${r.bits_per_char} bits/char — ${r.note}`)))), eno));

      // xor
      const xt = ti("Text"); const xk = ti("Key"); const xo = outBox();
      pCrypto.append(card("XOR cipher", "Repeating-key XOR (hex/base64/text out).",
        line(xt, xk, btn("XOR", run(xo, () => api.sec_xor(xt.value, xk.value)))), xo));

      // Pack 5 — crypto extras
      const aeM = sel(["encrypt", "decrypt"]); const aeC = sel(["cbc", "ecb"]); const aeD = ta("data", 2);
      const aeK = ti("key"); const aeKf = sel(["utf8", "hex", "base64"]); const aeDf = sel(["base64", "hex", "utf8"]); const aeIv = ti("IV hex (CBC)"); const aeOut = outBox();
      const aefmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, r.mode === "encrypt" ? "base64: " + r.base64 + "\nhex: " + r.hex : "text: " + r.text + "\nhex: " + r.hex);
      pCrypto.append(card("AES (ECB / CBC)", "AES-128/192/256 encrypt/decrypt, PKCS#7. Pure Python.",
        aeD, line(aeM, aeC, el("label", { text: "key" }), aeK, aeKf),
        line(el("label", { text: "data in/out" }), aeDf, el("label", { text: "IV" }), aeIv,
          btn("Run", run(aeOut, () => api.sec_aes(aeM.value, aeD.value, aeK.value, aeIv.value, aeC.value, aeDf.value, aeKf.value), aefmt))), aeOut));

      const c7 = ti("type-7 string"); const c7m = sel(["decode", "encode"]); const c7Out = outBox();
      pCrypto.append(card("Cisco type-7", "Decode/encode Cisco 'password 7' strings.",
        line(c7, c7m, btn("Run", run(c7Out, () => api.sec_cisco7(c7.value, c7m.value), (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.result)))), c7Out));

      const crR = ti("remainders e.g. 2,3,2"); const crM = ti("moduli e.g. 3,5,7"); const crtOut = outBox();
      pCrypto.append(card("CRT solver", "Chinese Remainder Theorem (comma-separated).",
        line(crR, crM, btn("Solve", run(crtOut, () => api.sec_crt(crR.value, crM.value), (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, "x = " + r.x + "  (mod " + r.modulus + ")")))), crtOut));

      const heH = ti("known hash H(secret‖data)"); const heL = num(0, 0, 1000000); const heA = ti("data to append"); const heAlg = sel(["sha256", "sha1", "md5"]); const heOut = outBox();
      const hefmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, "new hash: " + r.new_hash + "\n\nforged suffix (hex):\n" + r.forged_suffix_hex + "\n\n" + r.note);
      pCrypto.append(card("Hash length-extension", "Forge H(secret‖data‖append) knowing only the hash + total length (md5/sha1/sha256).",
        line(heH), line(el("label", { text: "total len" }), heL, heAlg), line(heA, btn("Forge", run(heOut, () => api.sec_hashext(heH.value, parseInt(heL.value) || 0, heA.value, heAlg.value), hefmt))), heOut));
    }

    // =====================================================================
    // JWT
    // =====================================================================
    const pJwt = pane("jwt", "JWT");
    {
      const tok = ta("Paste a JWT (header.payload.signature)…", 4);
      const o = outBox();
      const fmt = (b, r) => {
        if (r.ok === false) return show(b, "⚠ " + r.error);
        const w = (r.warnings || []).length ? "\n⚠ WARNINGS\n" + r.warnings.map(x => " • " + x).join("\n") : "\n✓ no obvious weaknesses flagged";
        const times = Object.entries(r.readable_times || {}).map(([k, v]) => `  ${k}: ${v}`).join("\n");
        show(b, "HEADER\n" + JSON.stringify(r.header, null, 2) +
          "\n\nPAYLOAD\n" + JSON.stringify(r.payload, null, 2) +
          (times ? "\n\nTIMES\n" + times : "") +
          "\n\nsignature present: " + r.signature_present + w);
      };
      pJwt.append(card("JWT decoder", "Decodes (does NOT verify) and flags alg:none, symmetric signing, missing exp, sensitive claims.",
        tok, line(btn("Decode & inspect", run(o, () => api.sec_jwt(tok.value), fmt))), o));

      const fp = ta('{"user":"admin","role":"admin"}', 2); const fa = sel(["none", "HS256", "HS384", "HS512"]); const fs = ti("secret (for HS*)"); const fOut = outBox();
      pJwt.append(card("JWT forger", "Mint an alg:none token, or re-sign with a known/cracked secret.",
        fp, line(fa, fs, btn("Forge", run(fOut, () => api.sec_jwt_forge(fp.value, fa.value, fs.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.token + "\n\n(" + r.alg + ")")))), fOut));
    }

    // =====================================================================
    // Passwords
    // =====================================================================
    const pPw = pane("pw", "Passwords");
    {
      const ps = ti("Password to test"); const pso = outBox();
      pPw.append(card("Strength", "Entropy-based estimate + rough offline crack time.",
        line(ps, btn("Check", run(pso, () => api.sec_password_strength(ps.value),
          (b, r) => show(b, `rating: ${r.rating}\nentropy: ${r.entropy_bits} bits\ncharset: ${r.charset_size}\nest. crack time: ${r.est_crack_time}`)))), pso));

      const pl = num(20, 6, 128);
      const cU = el("input", { type: "checkbox" }); cU.checked = true;
      const cL = el("input", { type: "checkbox" }); cL.checked = true;
      const cD = el("input", { type: "checkbox" }); cD.checked = true;
      const cS = el("input", { type: "checkbox" }); cS.checked = true;
      const po = outBox();
      const lab = (t, c) => el("label", { class: "sec-chk" }, c, el("span", { text: t }));
      pPw.append(card("Generate password", "Cryptographically-random (secrets).",
        line(el("label", { text: "Length" }), pl, lab("A-Z", cU), lab("a-z", cL), lab("0-9", cD), lab("!@#", cS),
          btn("Generate", run(po, () => api.sec_gen_password(parseInt(pl.value) || 20, cU.checked, cL.checked, cD.checked, cS.checked),
            (b, r) => show(b, r.password)))), po));

      const pw = num(4, 3, 12); const pwo = outBox();
      pPw.append(card("Passphrase", "Memorable multi-word passphrase.",
        line(el("label", { text: "Words" }), pw, btn("Generate", run(pwo, () => api.sec_gen_passphrase(parseInt(pw.value) || 4, "-"),
          (b, r) => show(b, r.passphrase)))), pwo));
    }

    // =====================================================================
    // Cipher solver
    // =====================================================================
    const pCipher = pane("cipher", "Cipher solver");
    {
      const inp = ta("Ciphertext (Caesar/ROT, Atbash, Morse, or base-encoded)…");
      const o = outBox();
      const fmt = (b, r) => {
        const lines = [];
        if (r.base_guesses && r.base_guesses.length) { lines.push("BASE DECODE GUESSES"); r.base_guesses.forEach(g => lines.push(`  [${g.scheme}] ${g.text}`)); lines.push(""); }
        if (r.morse) { lines.push("MORSE → " + r.morse); lines.push(""); }
        lines.push("ATBASH → " + r.atbash); lines.push("");
        lines.push("CAESAR / ROT (all shifts)");
        (r.caesar || []).forEach(c => lines.push(`  ${String(c.shift).padStart(2)}: ${c.text}`));
        show(b, lines.join("\n"));
      };
      pCipher.append(card("CTF cipher solver", "Brute-forces classical ciphers. Deterministic, offline.",
        inp, line(btn("Solve", run(o, () => api.sec_cipher_solve(inp.value), fmt))), o));
    }

    // =====================================================================
    // Web / AppSec
    // =====================================================================
    const pWeb = pane("web", "Web / AppSec");
    {
      pWeb.append(el("div", { class: "notice", text:
        "Request tools hit the target you enter. Use them only on your own apps, lab/CTF boxes, or hosts you're authorized to test." }));

      // HTTP repeater
      const method = sel(["GET", "POST", "PUT", "DELETE", "HEAD", "PATCH", "OPTIONS"]);
      const url = ti("https://localhost:3000/rest/…");
      const hdrs = ta("Headers, one per line  (Authorization: Bearer …)", 2);
      const body = ta("Request body (optional)", 2);
      const o = outBox();
      const parseHeaders = (t) => { const h = {}; (t || "").split(/\r?\n/).forEach(l => { const i = l.indexOf(":"); if (i > 0) h[l.slice(0, i).trim()] = l.slice(i + 1).trim(); }); return h; };
      const fmt = (b, r) => {
        if (r.ok === false) return show(b, "⚠ " + r.error);
        const hs = Object.entries(r.headers || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
        show(b, `HTTP ${r.status} ${r.reason}  (${r.elapsed_ms} ms)\n\n${hs}\n\n${r.body}${r.truncated ? "\n…[truncated]" : ""}`);
      };
      pWeb.append(card("HTTP repeater", "Send an arbitrary request and read the raw response.",
        line(method, url), hdrs, body,
        line(btn("Send", run(o, () => api.sec_http(method.value, url.value, parseHeaders(hdrs.value), body.value, 15), fmt))), o));

      // security headers
      const su = ti("https://example.com"); const so = outBox();
      const sfmt = (b, r) => {
        if (r.ok === false) return show(b, "⚠ " + r.error);
        const pres = Object.entries(r.present || {}).map(([k, v]) => `  ✓ ${k}: ${v}`).join("\n");
        const miss = (r.missing || []).map(m => `  ✗ ${m.header} — ${m.why}`).join("\n");
        const ck = (r.cookies || []).map(c => `  ${c.name}: ${c.issues.join(", ")}`).join("\n");
        show(b, `Grade: ${r.grade}\n\nPRESENT\n${pres || "  (none)"}\n\nMISSING\n${miss || "  (none)"}` + (ck ? `\n\nCOOKIES\n${ck}` : ""));
      };
      pWeb.append(card("Security headers", "Grade a site's security response headers + cookie flags.",
        line(su, btn("Check", run(so, () => api.sec_security_headers(su.value), sfmt))), so));

      // cookie analyzer
      const cv = ta("Paste Set-Cookie line(s)…", 2); const co = outBox();
      pWeb.append(card("Cookie analyzer", "Flags missing HttpOnly / Secure / SameSite.",
        cv, line(btn("Analyze", run(co, () => api.sec_cookie_analyze(cv.value),
          (b, r) => show(b, (r.cookies || []).map(c => `${c.name}: ${c.issues.join(", ")}`).join("\n"))))), co));
    }

    // =====================================================================
    // Recon / network
    // =====================================================================
    const pRecon = pane("recon", "Recon");
    {
      pRecon.append(el("div", { class: "notice", text:
        "Active scanning. Only target your own machines, lab/CTF networks, or hosts you are explicitly authorized to test. Port/host counts are capped." }));

      const d = ti("hostname or domain"); const dOut = outBox();
      pRecon.append(card("DNS lookup", "Forward + reverse resolution.",
        line(d, btn("Lookup", run(dOut, () => api.sec_dns(d.value)))), dOut));

      const ii = ti("IP or hostname"); const iiOut = outBox();
      pRecon.append(card("IP info", "Resolve + classify (public/private/reserved) + reverse DNS.",
        line(ii, btn("Lookup", run(iiOut, () => api.sec_ip_info(ii.value)))), iiOut));

      const th = ti("hostname"); const tp = num(443, 1, 65535); const tOut = outBox();
      pRecon.append(card("TLS certificate", "Inspect a server's certificate and expiry.",
        line(th, el("label", { text: "Port" }), tp, btn("Inspect", run(tOut, () => api.sec_tls(th.value, parseInt(tp.value) || 443)))), tOut));

      const cc = ti("192.168.1.0/24"); const ccOut = outBox();
      pRecon.append(card("Subnet (CIDR) calculator", "Network/broadcast/mask/host range.",
        line(cc, btn("Calculate", run(ccOut, () => api.sec_cidr(cc.value)))), ccOut));

      const ph = ti("host / IP"); const pp = ti("common  (or 1-1024, 22,80,443)"); const pOut = outBox();
      const pfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const list = (r.open || []).map(x => `  ${x.port}/tcp  ${x.service || ""}`).join("\n");
        show(b, `${r.host} (${r.ip}) — scanned ${r.scanned} ports\n\nOPEN\n${list || "  (none open)"}`); };
      pRecon.append(card("Port scanner", "TCP connect-scan of one host (capped at 1024 ports).",
        line(ph, pp, btn("Scan", run(pOut, () => api.sec_port_scan(ph.value, pp.value || "common", 0.6), pfmt))), pOut));

      const mc = ti("192.168.1.0/24"); const mp = ti("common  (or short list)"); const mOut = outBox();
      const mfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const hosts = (r.live_hosts || []).map(h => `  ${h.ip}${h.hostname ? " (" + h.hostname + ")" : ""}: ` + h.open.map(o => o.port + "/" + (o.service || "tcp")).join(", ")).join("\n");
        show(b, `${r.cidr} — ${r.hosts_scanned} hosts, ${r.ports_per_host} ports each\n\nLIVE (${r.live_count})\n${hosts || "  (none responded)"}`); };
      pRecon.append(card("Network mapper", "Find live hosts in a subnet (≤ /24) and their open ports. Can take ~a minute.",
        line(mc, mp, btn("Map", run(mOut, () => api.sec_net_map(mc.value, mp.value || "common", 0.6), mfmt))), mOut));

      // IP puller — local interfaces / LHOST + optional external (online)
      const mi = ti("target IP/host for LHOST (optional)"); const miOut = outBox();
      const myIpFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = ["Hostname: " + r.hostname, "Default outbound IP: " + (r.default_outbound_ip || "—")];
        if (r.lhost_for_target) { const t = r.lhost_for_target;
          L.push("", "LHOST for " + t.target + (t.resolved ? " (" + t.resolved + ")" : "") + ":  " + (t.source_ip || t.error || "—")); }
        L.push("", "Interfaces:");
        (r.interfaces || []).forEach(i => L.push("  " + String(i.ip).padEnd(20) + " " + (i.interface || i.family || "") + (i.likely_vpn ? "   ★ VPN" : "")));
        show(b, L.join("\n")); };
      const pubIpFmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, "External (public) IP — as the internet sees you:\n  IPv4: " + (r.public_ipv4 || "—") + "\n  IPv6: " + (r.public_ipv6 || "—"));
      pRecon.append(card("IP puller (local / LHOST / external)", "Your own addresses — incl. the VPN/tun IP to use as LHOST for reverse shells (give a target for the exact source IP), plus your external/public IP on demand.",
        line(mi, btn("Pull my IPs", run(miOut, () => api.sec_my_ip(mi.value), myIpFmt)),
          btn("Pull external IP ⚠ online", run(miOut, () => api.sec_public_ip(), pubIpFmt))), miOut));

      // My live connections (own machine, read-only)
      const cnOut = outBox();
      const cnFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const rows = (r.connections || []).map(c => "  " + String(c.process || "?").padEnd(18) + " → " + c.remote_ip + ":" + c.remote_port).join("\n");
        show(b, "Your machine's established connections (" + r.count + "):\n\n" + (rows || "  (none)") + "\n\n" + (r.note || "")); };
      pRecon.append(card("My live connections", "Which remote hosts your own machine is talking to right now (netstat-style). Your data only.",
        line(btn("Show connections", run(cnOut, () => api.sec_connections(), cnFmt))), cnOut));

      // Extract IPs from text
      const ex = ta("Paste nmap output, logs, a scope list…", 3); const exOut = outBox();
      const exFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = [];
        if ((r.ipv4 || []).length) { L.push("IPv4 (" + r.ipv4.length + ")"); r.ipv4.forEach(x => L.push("  " + x)); }
        if ((r.cidrs || []).length) { L.push("", "CIDRs"); r.cidrs.forEach(x => L.push("  " + x)); }
        if ((r.ipv6 || []).length) { L.push("", "IPv6"); r.ipv6.forEach(x => L.push("  " + x)); }
        show(b, L.join("\n") || "No IPs found."); };
      pRecon.append(card("Extract IPs", "Pull every IPv4 / IPv6 / CIDR out of pasted text.",
        ex, line(btn("Extract", run(exOut, () => api.sec_extract_ips(ex.value), exFmt))), exOut));
    }

    // ---- extra Web/AppSec enum tools (into the Web pane) ----------------
    {
      const du = ti("http://target"); const dw = ti("wordlist file (optional — e.g. a SecLists path)"); const dx = ti("extensions e.g. php,txt,html (optional)"); const dOut = outBox();
      const dfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const hits = (r.hits || []).map(h => "  " + String(h.status) + "  " + h.path + (h.length ? "  (" + h.length + ")" : "")).join("\n");
        show(b, r.url + " — tested " + r.tested + "\n\n" + (hits || "  (no hits)")); };
      pWeb.append(card("Directory brute-force", "gobuster-lite. Built-in wordlist unless you give a file. Authorised targets only.",
        line(du), line(dw), line(dx, btn("Brute-force", run(dOut, () => api.sec_dirbrute(du.value, dw.value, dx.value), dfmt))), dOut));

      const sd = ti("domain.com"); const sw = ti("subdomain wordlist file (optional)"); const sOut = outBox();
      const sdfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const f = (r.found || []).map(x => "  " + x.subdomain + "  →  " + x.ip).join("\n");
        show(b, r.domain + " — tested " + r.tested + "\n\n" + (f || "  (none found)")); };
      pWeb.append(card("Subdomain brute-force", "Resolve common subdomains (DNS). Built-in list unless you give a file.",
        line(sd, sw, btn("Enumerate", run(sOut, () => api.sec_subdomains(sd.value, sw.value), sdfmt))), sOut));

      const np = ta("Paste nmap output…", 4); const npOut = outBox();
      const npfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = [];
        (r.hosts || []).forEach(h => { L.push(h.host + (h.ip && h.ip !== h.host ? " (" + h.ip + ")" : ""));
          (h.ports || []).forEach(p => L.push("  " + p.port + "/" + (p.proto || "tcp") + "  " + p.state + "  " + p.service + (p.version ? "  " + p.version : ""))); L.push(""); });
        show(b, L.join("\n") || "No hosts parsed."); };
      pWeb.append(card("Nmap output parser", "Paste raw nmap output → clean host/port/service table.",
        np, line(btn("Parse", run(npOut, () => api.sec_nmap_parse(np.value), npfmt))), npOut));
    }

    // ---- banner grab (into Recon) ---------------------------------------
    {
      const bh = ti("host / IP"); const bp = num(80, 1, 65535); const bOut = outBox();
      pRecon.append(card("Banner grabber", "Read a service banner off an open TCP port.",
        line(bh, el("label", { text: "Port" }), bp, btn("Grab", run(bOut, () => api.sec_banner(bh.value, parseInt(bp.value) || 80),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.host + ":" + r.port + "\n\n" + r.banner)))), bOut));
    }

    // ---- extra cipher tools (into the Cipher solver pane) ---------------
    {
      const mg = ta("Paste an encoded blob (base64/hex/… possibly nested)…", 3); const mgOut = outBox();
      const mgfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = (r.candidates || []).map(c => "[" + c.chain + "]  (" + c.readable + ")\n  " + c.text).join("\n\n");
        show(b, L || "No readable decode found."); };
      pCipher.append(card("Magic auto-decoder", "Recursively tries base64/base32/hex/url and ranks the readable results.",
        mg, line(btn("Decode", run(mgOut, () => api.sec_magic(mg.value), mgfmt))), mgOut));

      const fr = ta("Ciphertext for frequency analysis…", 2); const frOut = outBox();
      const frfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const top = (r.frequencies || []).slice(0, 8).map(f => f.letter + ":" + f.pct + "%").join("  ");
        show(b, "top letters: " + top + "\n\nbest Caesar shift guess: " + r.caesar_shift_guess + "\n" + r.caesar_plaintext_guess); };
      pCipher.append(card("Frequency analysis", "Letter frequencies + a best-guess Caesar shift (works best on longer text).",
        fr, line(btn("Analyse", run(frOut, () => api.sec_freq(fr.value), frfmt))), frOut));

      const vt = ta("Text", 2); const vk = ti("key"); const vOut = outBox();
      const vfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.result);
      pCipher.append(card("Vigenère", "Encode / decode with an alphabetic key.",
        vt, line(vk, btn("Decode", run(vOut, () => api.sec_vigenere(vt.value, vk.value, "decode"), vfmt)),
          btn("Encode", run(vOut, () => api.sec_vigenere(vt.value, vk.value, "encode"), vfmt))), vOut));

      const rt = ta("Text", 2); const rr = num(3, 2, 20); const rOut2 = outBox();
      const rffmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.result);
      pCipher.append(card("Rail fence", "Zigzag transposition cipher.",
        rt, line(el("label", { text: "Rails" }), rr,
          btn("Decode", run(rOut2, () => api.sec_railfence(rt.value, parseInt(rr.value) || 3, "decode"), rffmt)),
          btn("Encode", run(rOut2, () => api.sec_railfence(rt.value, parseInt(rr.value) || 3, "encode"), rffmt))), rOut2));
    }

    // =====================================================================
    // Payloads (exploitation)
    // =====================================================================
    const pPayloads = pane("payloads", "Payloads");
    {
      pPayloads.append(el("div", { class: "notice", text:
        "Offensive payloads & shells for authorised testing / CTF only. Replace LHOST with your own address (grab it from Recon → My IP / LHOST)." }));

      const rl = ti("LHOST (your IP)"); const rp = num(4444, 1, 65535); const rshOut = outBox();
      const rshfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = ["# Reverse shells  (LHOST " + r.lhost + ":" + r.lport + ")"];
        for (const k in r.shells) L.push("\n## " + k + "\n" + r.shells[k]);
        L.push("\n\n# Listeners"); for (const k in r.listeners) L.push("\n## " + k + "\n" + r.listeners[k]);
        L.push("\n\n# Encoded"); for (const k in r.encoded) L.push("\n## " + k + "\n" + r.encoded[k]);
        show(b, L.join("\n")); };
      pPayloads.append(card("Reverse-shell generator", "The usual one-liners + matching listeners for your LHOST/LPORT.",
        line(rl, el("label", { text: "LPORT" }), rp, btn("Generate", run(rshOut, () => api.sec_revshell(rl.value, parseInt(rp.value) || 4444), rshfmt))), rshOut));

      const pc = sel(["sqli", "xss", "lfi", "ssti", "cmdi"]); const pcOut = outBox();
      pPayloads.append(card("Payload library", "Curated attack strings by category.",
        line(el("label", { text: "Category" }), pc, btn("Show", run(pcOut, () => api.sec_payloads(pc.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, (r.payloads || []).join("\n"))))), pcOut));

      const cs = sel(["tty", "privesc-linux", "privesc-windows", "voip-webrtc"]); const csOut = outBox();
      pPayloads.append(card("Cheat-sheets", "Shell upgrade (TTY), priv-esc checks, and how VoIP/WebRTC calls connect.",
        line(cs, btn("Show", run(csOut, () => api.sec_cheatsheet(cs.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.text)))), csOut));
    }

    // =====================================================================
    // Cracking (offline)
    // =====================================================================
    const pCrack = pane("cracking", "Cracking");
    {
      pCrack.append(el("div", { class: "hint", text:
        "All offline. Built-in common-password list by default; point to your own (e.g. rockyou.txt) for depth. Pure-Python — fine for CTF-sized lists, not huge ones." }));

      const hv = ti("hash value"); const halg = sel(["md5", "sha1", "sha256", "sha512", "ntlm"]); const hw = ti("wordlist file (optional)"); const hOut = outBox();
      const hfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        show(b, r.found ? "FOUND: " + r.password + "\n(" + r.algo + ", tried " + r.tried + ")" : "Not found (" + r.algo + ", tried " + r.tried + ").\n" + (r.note || "")); };
      pCrack.append(card("Hash cracker", "Dictionary attack: MD5 / SHA-1 / SHA-256 / SHA-512 / NTLM.",
        line(hv, halg), line(hw, btn("Crack", run(hOut, () => api.sec_hash_crack(hv.value, halg.value, hw.value), hfmt))), hOut));

      const jt = ta("Paste a JWT (HS256/384/512)…", 3); const jw = ti("wordlist file (optional)"); const jOut = outBox();
      const jfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        show(b, r.found ? "SECRET: " + r.secret + "\n(" + r.alg + ", tried " + r.tried + ")" : "Not found (" + r.alg + ", tried " + r.tried + ").\n" + (r.note || "")); };
      pCrack.append(card("JWT secret cracker", "Brute the HMAC signing secret of an HS* JWT.",
        jt, line(jw, btn("Crack", run(jOut, () => api.sec_jwt_crack(jt.value, jw.value), jfmt))), jOut));

      const rn = ti("n (modulus)"); const rexp = ti("e (default 65537)"); const rc = ti("c (ciphertext int, optional)"); const rsaOut = outBox();
      const rsafmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = ["method: " + r.method, "n: " + r.n_bits + " bits"];
        if (r.p) { L.push("p: " + r.p, "q: " + r.q); }
        if (r.d) L.push("d: " + r.d);
        if (r.decrypted_text) L.push("", "decrypted: " + r.decrypted_text, "(int " + r.decrypted_int + ")");
        if (r.note) L.push("", r.note);
        show(b, L.join("\n")); };
      pCrack.append(card("RSA CTF helper", "Factor a small modulus (or Wiener attack), derive d, optionally decrypt c.",
        line(rn), line(rexp, rc), line(btn("Solve", run(rsaOut, () => api.sec_rsa(rn.value, rexp.value || "65537", rc.value), rsafmt))), rsaOut));
    }

    // ---- more offensive-web tools (into Web + Recon panes) --------------
    {
      const co = ti("https://target"); const coO = ti("Origin to send (optional)"); const coOut = outBox();
      const cofmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, "ACAO: " + (r.acao || "—") + "\nACAC: " + (r.acac || "—") + "\n\n" + (r.findings || []).map(x => " • " + x).join("\n"));
      pWeb.append(card("CORS checker", "Send a cross-origin request and flag misconfigurations.",
        line(co, coO, btn("Check", run(coOut, () => api.sec_cors(co.value, coO.value), cofmt))), coOut));

      const te = ti("https://target"); const teOut = outBox();
      const tefmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, "Server: " + (r.server || "—") + "\nX-Powered-By: " + (r.powered_by || "—") + "\n\nTech: " + (r.technologies || []).join(", "));
      pWeb.append(card("Tech / WAF fingerprint", "Guess the stack from headers, cookies and body markers.",
        line(te, btn("Fingerprint", run(teOut, () => api.sec_tech(te.value), tefmt))), teOut));

      const wq = ti("domain.com or IP"); const wqOut = outBox();
      pRecon.append(card("Whois", "Registration data via port-43 (needs internet).",
        line(wq, btn("Lookup", run(wqOut, () => api.sec_whois(wq.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, "[" + r.server + "]\n\n" + r.result)))), wqOut));
    }

    // ---- transfer & shells (into Payloads pane) -------------------------
    {
      const tl = ti("LHOST"); const tp = num(80, 1, 65535); const tfOut = outBox();
      const tffmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = ["# Linux"]; for (const k in r.linux) L.push("## " + k + "\n" + r.linux[k]);
        L.push("\n# Windows"); for (const k in r.windows) L.push("## " + k + "\n" + r.windows[k]);
        show(b, L.join("\n")); };
      pPayloads.append(card("File-transfer cheat-sheet", "Download/upload one-liners for Linux & Windows.",
        line(tl, el("label", { text: "Port" }), tp, btn("Show", run(tfOut, () => api.sec_transfer(tl.value, parseInt(tp.value) || 80), tffmt))), tfOut));

      const cru = ti("http://LHOST/x.ps1"); const crdOut = outBox();
      const crdfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = []; for (const k in r.cradles) L.push("## " + k + "\n" + r.cradles[k]); show(b, L.join("\n")); };
      pPayloads.append(card("PowerShell download cradles", "Common IEX download-and-run one-liners.",
        line(cru, btn("Show", run(crdOut, () => api.sec_cradles(cru.value), crdfmt))), crdOut));

      const wsk = sel(["php", "php-eval", "jsp", "asp", "aspx"]); const wsOut = outBox();
      pPayloads.append(card("Webshell snippets", "Minimal webshells by language.",
        line(wsk, btn("Show", run(wsOut, () => api.sec_webshells(wsk.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.shell)))), wsOut));

      const mvl = ti("LHOST"); const mvp = num(4444, 1, 65535); const mvOut = outBox();
      const mvfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const L = []; for (const k in r.commands) L.push("## " + k + "\n" + r.commands[k]); show(b, L.join("\n")); };
      pPayloads.append(card("msfvenom builder", "Build payload-generation commands (doesn't run them).",
        line(mvl, el("label", { text: "LPORT" }), mvp, btn("Build", run(mvOut, () => api.sec_msfvenom(mvl.value, parseInt(mvp.value) || 4444), mvfmt))), mvOut));
    }

    // =====================================================================
    // Forensics / binary
    // =====================================================================
    const pForensics = pane("forensics", "Forensics");
    {
      const hd = ta("Paste data…", 3); const hde = sel(["text", "hex", "base64"]); const hdOut = outBox();
      const hdfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, "filetype: " + r.filetype + "  (" + r.bytes + " bytes)\n\n" + r.hexdump);
      pForensics.append(card("Hexdump + file-type", "Hex view of input and a magic-byte file-type guess.",
        hd, line(el("label", { text: "Input is" }), hde, btn("Dump", run(hdOut, () => api.sec_hexdump(hd.value, hde.value), hdfmt))), hdOut));

      const st = ta("Paste data…", 3); const ste = sel(["hex", "base64", "text"]); const stOut = outBox();
      pForensics.append(card("Strings", "Pull printable ASCII / UTF-16 strings out of a blob.",
        st, line(el("label", { text: "Input is" }), ste, btn("Extract", run(stOut, () => api.sec_strings(st.value, ste.value, 4),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, (r.strings || []).join("\n") || "(none)")))), stOut));

      const xbf = ta("Ciphertext (hex/base64)…", 2); const xbe = sel(["hex", "base64"]); const xbOut = outBox();
      const xbfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, (r.candidates || []).map(c => "key " + c.key_char + " (0x" + c.key.toString(16) + "): " + c.text).join("\n") || "(no printable result)");
      pForensics.append(card("Single-byte XOR brute", "Try all 256 keys, rank English-looking output.",
        xbf, line(el("label", { text: "Input is" }), xbe, btn("Brute", run(xbOut, () => api.sec_xor_brute(xbf.value, xbe.value), xbfmt))), xbOut));

      const zp = ti("path to .zip"); const zw = ti("wordlist file (optional)"); const zOut = outBox();
      pForensics.append(card("ZIP password cracker", "Dictionary-crack a ZipCrypto zip (stdlib; not AES zips).",
        line(zp, zw, btn("Crack", run(zOut, () => api.sec_zipcrack(zp.value, zw.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.found ? "FOUND: " + r.password + " (tried " + r.tried + ")" : "Not found. " + (r.note || ""))))), zOut));
    }

    // ---- service enumeration (into Recon pane) --------------------------
    {
      const th = ti("host"); const tp2 = num(443, 1, 65535); const tsOut = outBox();
      const tsfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const sup = (r.supported || []).map(v => "  " + v.version + "  " + v.cipher).join("\n");
        show(b, "Supported:\n" + (sup || "  (none)") + (r.warnings && r.warnings.length ? "\n\n⚠ " + r.warnings.join("; ") : "")); };
      pRecon.append(card("TLS version / cipher scan", "Which SSL/TLS versions the server accepts (flags weak ones).",
        line(th, el("label", { text: "Port" }), tp2, btn("Scan", run(tsOut, () => api.sec_tls_scan(th.value, parseInt(tp2.value) || 443), tsfmt))), tsOut));

      const sh = ti("mail host"); const sp = num(25, 1, 65535); const su = ti("users e.g. root,admin (optional)"); const smOut = outBox();
      const smfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, (r.banner || "") + "\n\n" + (r.results || []).map(x => "  " + x.user + "  [" + x.code + "]" + (x.likely_exists ? "  ← exists" : "")).join("\n"));
      pRecon.append(card("SMTP user enum (VRFY)", "Probe an SMTP server for valid users.",
        line(sh, el("label", { text: "Port" }), sp), line(su, btn("Enumerate", run(smOut, () => api.sec_smtp(sh.value, parseInt(sp.value) || 25, su.value), smfmt))), smOut));

      const fh = ti("ftp host"); const fp2 = num(21, 1, 65535); const faOut = outBox();
      const fafmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, r.anonymous ? "ANON LOGIN OK\n" + (r.welcome || "") + "\n\n" + (r.files || []).join("\n") : "anonymous login refused\n" + (r.note || ""));
      pRecon.append(card("FTP anonymous login", "Test anonymous FTP and list the root.",
        line(fh, el("label", { text: "Port" }), fp2, btn("Try", run(faOut, () => api.sec_ftp(fh.value, parseInt(fp2.value) || 21), fafmt))), faOut));

      const hmU = ti("https://target/path"); const hmOut = outBox();
      const hmfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, "Allow: " + r.allow + "\n\n" + (r.findings || []).map(x => " • " + x).join("\n"));
      pRecon.append(card("HTTP methods / verb tampering", "Allowed methods (OPTIONS + safe TRACE probe); flags risky verbs.",
        line(hmU, btn("Check", run(hmOut, () => api.sec_http_methods(hmU.value), hmfmt))), hmOut));

      const sto = ti("sub.target.com"); const stoOut = outBox();
      const stofmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.vulnerable ? "POSSIBLE TAKEOVER → " + r.service + "\n" + r.fingerprint : r.note);
      pRecon.append(card("Subdomain takeover check", "Match dangling-service fingerprints (GitHub/S3/Heroku/…).",
        line(sto, btn("Check", run(stoOut, () => api.sec_takeover(sto.value), stofmt))), stoOut));
    }

    // =====================================================================
    // Attack (active — authorised targets only)
    // =====================================================================
    const pAttack = pane("attack", "Attack");
    {
      pAttack.append(el("div", { class: "notice", text:
        "⚠ ACTIVE ATTACK TOOLS — these send real attacks at the target you enter. Use ONLY on systems you own or are explicitly authorised to test (your lab, CTF/HTB boxes, a signed engagement). Staying in scope is your responsibility." }));

      const lu = ti("login URL"); const lusr = ti("username (default admin)"); const luf = ti("user field name (username)"); const lpf = ti("pass field name (password)");
      const lex = ti("extra POST fields k=v&k2=v2 (optional)"); const lfc = ti("text shown on FAILURE (e.g. Invalid)"); const lsc = ti("text shown on SUCCESS (optional)"); const lw = ti("password wordlist file (optional)"); const lbOut = outBox();
      const lbfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.found ? "FOUND  " + r.username + " : " + r.password + "\n(tried " + r.tried + ")" : "no match (tried " + r.tried + ").\n" + (r.note || ""));
      pAttack.append(card("Login brute-forcer", "POST a password list at a login form. Give a FAILURE or SUCCESS marker so hits can be detected.",
        line(lu, lusr), line(luf, lpf), line(lex), line(lfc, lsc),
        line(lw, btn("Brute-force", run(lbOut, () => api.sec_login_brute(lu.value, lusr.value || "admin", lpf.value || "password", luf.value || "username", lw.value, lfc.value, lsc.value, lex.value, "POST", 0), lbfmt))), lbOut));

      const fzu = ti("http://target/FUZZ  (put FUZZ anywhere)"); const fzh = ti("header with FUZZ e.g. Host: FUZZ.target.com (optional)"); const fzw = ti("wordlist file (optional)"); const fzhide = ti("hide status (default 404)"); const fzmatch = ti("match status (optional)"); const fzOut = outBox();
      const fzfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const hits = (r.hits || []).map(h => "  " + h.status + "  " + h.word + "  (" + h.size + ")").join("\n");
        show(b, "tested " + r.tested + "\n\n" + (hits || "(no hits)")); };
      pAttack.append(card("FUZZ fuzzer (ffuf-lite)", "Replace FUZZ in the URL (or a header) with each word; filter by status.",
        line(fzu), line(fzh), line(fzw), line(fzhide, fzmatch, btn("Fuzz", run(fzOut, () => api.sec_fuzz(fzu.value, fzw.value, fzh.value, fzhide.value || "404", fzmatch.value), fzfmt))), fzOut));

      const squ = ti("http://target/page"); const sqp = ti("parameter to test"); const sqm = sel(["GET", "POST"]); const sqOut = outBox();
      const sqfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.verdict + "\n\n" + (r.findings || []).map(f => " • [" + f.type + "] " + f.signal).join("\n"));
      pAttack.append(card("SQLi tester", "Error / boolean / time-based indicators on one parameter. Verify hits manually.",
        line(squ, sqp, sqm, btn("Test", run(sqOut, () => api.sec_sqli(squ.value, sqp.value, sqm.value), sqfmt))), sqOut));

      const rdu = ti("http://target/page"); const rdp = ti("redirect parameter (e.g. url, next)"); const rdOut = outBox();
      const rdfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, (r.vulnerable ? "VULNERABLE\n" : "") + r.note + "\n\n" + (r.hits || []).map(h => "  [" + h.status + "] " + h.payload + " → " + h.location).join("\n"));
      pAttack.append(card("Open-redirect tester", "Inject redirect payloads into a parameter and watch the Location header.",
        line(rdu, rdp, btn("Test", run(rdOut, () => api.sec_redirect(rdu.value, rdp.value), rdfmt))), rdOut));

      // --- injection tester suite (shared formatter) ---
      const injFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        show(b, r.verdict + "\n\n" + (r.findings || []).map(f => " • " + (f.engine ? "[" + f.engine + "] " : "") + (f.type ? "[" + f.type + "] " : "") + f.payload + "  →  " + f.signal).join("\n")); };

      const xu = ti("http://target/page"); const xp = ti("parameter to test"); const xm = sel(["GET", "POST"]); const xOut = outBox();
      pAttack.append(card("XSS tester (reflected)", "Inject a unique marker with HTML metachars; flags if it reflects unencoded.",
        line(xu, xp, xm, btn("Test", run(xOut, () => api.sec_xss(xu.value, xp.value, xm.value), injFmt))), xOut));

      const liu = ti("http://target/page"); const lip = ti("parameter to test"); const lim = sel(["GET", "POST"]); const liOut = outBox();
      pAttack.append(card("LFI / path-traversal tester", "Inject traversal payloads; flags /etc/passwd, win.ini and php filter leaks.",
        line(liu, lip, lim, btn("Test", run(liOut, () => api.sec_lfi(liu.value, lip.value, lim.value), injFmt))), liOut));

      const stu = ti("http://target/page"); const stp = ti("parameter to test"); const stm = sel(["GET", "POST"]); const stOut = outBox();
      pAttack.append(card("SSTI tester", "Inject template maths per engine; detects server-side evaluation.",
        line(stu, stp, stm, btn("Test", run(stOut, () => api.sec_ssti(stu.value, stp.value, stm.value), injFmt))), stOut));

      const ciu = ti("http://target/page"); const cip = ti("parameter to test"); const cim = sel(["GET", "POST"]); const ciOut = outBox();
      pAttack.append(card("Command-injection tester", "Output-based (echo a token) then time-based (sleep) command-injection probes.",
        line(ciu, cip, cim, btn("Test", run(ciOut, () => api.sec_cmdi(ciu.value, cip.value, cim.value), injFmt))), ciOut));

      const bpu = ti("http://target/forbidden-path"); const bpOut = outBox();
      const bpFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const rows = (r.bypasses || []).map(x => "  [" + x.status + "] " + x.method + ": " + x.variant).join("\n");
        show(b, "baseline status: " + r.baseline_status + "\n" + (r.found ? "POSSIBLE BYPASS:\n" + rows : r.note)); };
      pAttack.append(card("403 bypass tester", "Try path tricks + spoofed headers to get past a 403/401. Read-only GETs.",
        line(bpu, btn("Test", run(bpOut, () => api.sec_bypass403(bpu.value), bpFmt))), bpOut));

      const pmu = ti("http://target/page"); const pmm = sel(["GET", "POST"]); const pmw = ti("param-name wordlist file (optional)"); const pmOut = outBox();
      const pmFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const rows = (r.found || []).map(x => "  " + x.param + "  —  " + x.signal).join("\n");
        show(b, "tested " + r.tested + " param names\n\n" + (rows || "(none found)")); };
      pAttack.append(card("Parameter miner", "Find hidden GET/POST params a page quietly accepts (Arjun-lite).",
        line(pmu, pmm), line(pmw, btn("Mine", run(pmOut, () => api.sec_param_miner(pmu.value, pmm.value, pmw.value), pmFmt))), pmOut));

      const cfu = ti("http://target/page-with-form"); const cfOut = outBox();
      const cfFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        const fl = (r.forms || []).map(f => "  " + f.method + "  " + f.action + "  " + (f.has_csrf_token ? "[token ok]" : "[NO token]")).join("\n");
        show(b, "SameSite cookies: " + r.samesite + "\n\nForms:\n" + (fl || "  (none)") + "\n\nIssues:\n" + (r.issues || []).map(i => " • " + i).join("\n")); };
      pAttack.append(card("CSRF / form checker", "List a page's forms and flag missing CSRF tokens + weak SameSite cookies.",
        line(cfu, btn("Check", run(cfOut, () => api.sec_csrf(cfu.value), cfFmt))), cfOut));
    }

    // =====================================================================
    // Intel (ONLINE — opt-in; your own API keys, never stored)
    // =====================================================================
    const pIntel = pane("intel", "Intel");
    {
      pIntel.append(el("div", { class: "notice", text:
        "⚠ ONLINE — the only tools here that leave your machine. They query third-party services and send the target data (and your API key) to them. Keys are used per-call and never saved." }));

      const pwp = ti("password to check"); const pwOut = outBox();
      pIntel.append(card("Pwned password (HIBP, no key)", "k-anonymity — only the first 5 chars of the SHA-1 are sent.",
        line(pwp, btn("Check", run(pwOut, () => api.sec_pwned(pwp.value),
          (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, r.pwned ? "PWNED — seen " + r.count + " times" : "not found in HIBP")))), pwOut));

      const shi = ti("IP address"); const shk = ti("Shodan API key"); const shOut = outBox();
      const shfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error)
        : show(b, "org: " + (r.org || "—") + "\nports: " + (r.ports || []).join(", ") + "\n\n" + (r.services || []).map(s => "  " + s.port + "  " + (s.product || "") + "  " + (s.banner || "").replace(/\n/g, " ")).join("\n"));
      pIntel.append(card("Shodan host lookup", "Open ports/services Shodan has seen for an IP.",
        line(shi), line(shk, btn("Lookup", run(shOut, () => api.sec_shodan(shi.value, shk.value), shfmt))), shOut));

      const vtr = ti("file hash, domain, or IP"); const vtk = ti("VirusTotal API key"); const vtOut = outBox();
      const vtfmt = (b, r) => r.ok === false ? show(b, "⚠ " + r.error) : show(b, "malicious: " + r.malicious + "   suspicious: " + r.suspicious + "\n\n" + JSON.stringify(r.analysis || {}));
      pIntel.append(card("VirusTotal lookup", "Reputation of a hash / domain / IP.",
        line(vtr), line(vtk, btn("Lookup", run(vtOut, () => api.sec_vt(vtr.value, vtk.value), vtfmt))), vtOut));

      const hba = ti("email / account"); const hbk = ti("HIBP API key"); const hbOut = outBox();
      const hbfmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        show(b, r.breached ? "BREACHED in " + r.count + ":\n" + (r.breaches || []).map(x => "  " + x.name + " (" + x.date + ")").join("\n") : "no breaches found"); };
      pIntel.append(card("HIBP breached account", "Which breaches an email appears in (needs a paid HIBP key).",
        line(hba), line(hbk, btn("Check", run(hbOut, () => api.sec_hibp(hba.value, hbk.value), hbfmt))), hbOut));
    }

    // =====================================================================
    // Study aids (local LLM)
    // =====================================================================
    const pStudy = pane("study", "Study aids");
    {
      pStudy.append(el("div", { class: "hint", text:
        "Powered by your local model — fully offline. The first request after launch may take a moment while the model loads." }));
      const llmFmt = (b, r) => { if (r.ok === false) return show(b, "⚠ " + r.error);
        show(b, r.text + "\n\n— via " + (r.model || "local model")); };
      const runLLM = (o, call) => async () => { show(o, "Thinking…  (loading the model if needed)");
        try { const r = await call(); o.textContent = ""; llmFmt(o, r); o.hidden = false; }
        catch (e) { show(o, "Error: " + e); } };

      const et = ti("e.g. SSRF, CVE-2021-44228, JWT alg confusion"); const eo = outBox();
      pStudy.append(card("Explain a concept / CVE", "Plain-English explainer for a term, technique, or CVE.",
        line(et, btn("Explain", runLLM(eo, () => api.sec_explain(et.value)))), eo));

      const ff = ta("Paste a scan finding / vuln description…", 3); const fo = outBox();
      pStudy.append(card("Explain a finding", "What it is, how it's exploited, impact, and how to fix it.",
        ff, line(btn("Explain finding", runLLM(fo, () => api.sec_explain_finding(ff.value)))), fo));

      const qt = ti("Topic, e.g. web auth, XSS, Linux privesc"); const qn = num(5, 1, 15); const qo = outBox();
      pStudy.append(card("Practice questions", "Generates questions with an answer key to test yourself.",
        line(qt, el("label", { text: "#" }), qn, btn("Quiz me", runLLM(qo, () => api.sec_quiz(qt.value, parseInt(qn.value) || 5)))), qo));

      const at = ta("Paste a payload, command, snippet, log line, or HTTP request…", 3); const ao = outBox();
      pStudy.append(card("Analyse a payload / snippet", "Explains what it does, whether it's malicious, and how to detect / defend.",
        at, line(btn("Analyse", runLLM(ao, () => api.sec_analyze(at.value)))), ao));
    }

    // ---- assemble -------------------------------------------------------
    root.append(
      el("div", { class: "notice", text:
        "A built-in cyber-security toolkit — encoders, crypto, JWT, web/appsec and network recon. Everything runs locally and offline; " +
        "network tools connect only to the target you specify. For learning, CTFs, and authorized testing." }),
      nav, wrap);
    select("crypto");
  },
});
