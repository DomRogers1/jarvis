/* Jarvis chat UI */
(() => {
  const $ = s => document.querySelector(s);
  const { el } = UI;
  let api = null;

  const S = {
    state: null,          // backend get_state()
    chats: [],
    chatId: null,
    messages: [],
    busy: false,
    live: null,           // {content, reasoning, meta, el}
    query: "",
    deleteArmed: null,
    settingsTab: null,
    sectionState: {},
    agentMode: false,
    chatMode: "normal",   // "normal" | "shannon" | "rea" | "persona:<id>"
    personas: [],
    chatFolder: "",       // project folder pinned to the open chat ("" = none)
    handsFree: false,     // hands-free voice conversation mode
    pendingFiles: [],     // readable text/code files staged on the composer
  };

  // ---------------- markdown ----------------
  const esc = s => s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  marked.use({
    gfm: true,
    breaks: false,
    renderer: {
      code({ text, lang }) {
        const l = (lang || "").trim().split(/\s+/)[0].toLowerCase();
        let body;
        if (l && hljs.getLanguage(l)) {
          try { body = hljs.highlight(text, { language: l, ignoreIllegals: true }).value; } catch { body = esc(text); }
        } else body = esc(text);
        return `<div class="codeblock"><div class="cb-head"><span>${esc(l || "text")}</span>` +
               `<button class="copy-btn" type="button">Copy</button></div>` +
               `<pre><code class="hljs">${body}</code></pre></div>`;
      },
    },
  });
  const renderMd = text => DOMPurify.sanitize(marked.parse(text || ""), {
    FORBID_TAGS: ["style", "form", "input", "iframe", "img", "video", "audio", "source", "object", "embed"],
    FORBID_ATTR: ["style"],
  });

  // ---------------- helpers ----------------
  let toastTimer;
  function toast(msg, isError = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.className = isError ? "error" : "";
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), isError ? 7000 : 2600);
  }
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); }
    catch {
      const ta = el("textarea", { style: "position:fixed;opacity:0" });
      ta.value = text; document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
    }
  }
  const modelName = id => (S.state?.models.find(m => m.id === id) || {}).display_name || id;
  const icon = d => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "ico"); s.innerHTML = d; return s; };
  const ICON_EDIT = '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4z"/>';
  const ICON_DEL = '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/>';

  // Accent palette for the Appearance setting. Each entry carries the three CSS vars the whole
  // UI runs on, plus an rgb triple for glows (rgba(var(--accent-rgb), …)). Purple is the default.
  const ACCENTS = {
    purple: { label: "Purple", c: "#8b5cf6", c2: "#a78bfa", rgb: "139, 92, 246" },
    blue:   { label: "Blue",   c: "#5b8def", c2: "#93b4ff", rgb: "91, 141, 239" },
    cyan:   { label: "Cyan",   c: "#22d3ee", c2: "#67e8f9", rgb: "34, 211, 238" },
    teal:   { label: "Teal",   c: "#2dd4bf", c2: "#5eead4", rgb: "45, 212, 191" },
    green:  { label: "Green",  c: "#4ade80", c2: "#86efac", rgb: "74, 222, 128" },
    gold:   { label: "Gold",   c: "#f0b429", c2: "#f7d070", rgb: "240, 180, 41" },
    pink:   { label: "Pink",   c: "#ec6ea5", c2: "#f4a6c6", rgb: "236, 110, 165" },
    red:    { label: "Red",    c: "#f87171", c2: "#fca5a5", rgb: "248, 113, 113" },
  };
  function applyAccent(key) {
    const a = ACCENTS[key] || ACCENTS.purple;
    const r = document.documentElement.style;
    r.setProperty("--accent", a.c);
    r.setProperty("--accent-2", a.c2);
    r.setProperty("--accent-rgb", a.rgb);
    r.setProperty("--accent-bg", `rgba(${a.rgb}, 0.16)`);
  }

  // ---------------- state & server ----------------
  async function refreshState() {
    S.state = await api.get_state();
    document.title = "Jarvis " + (S.state.version || "");
    renderPicker();
    renderServer(S.state.server);
    refreshAgentButton();
    refreshVisionButton();
  }

  function renderPicker() {
    const p = $("#model-picker");
    const choice = S.state.settings.general.model_choice || "auto";
    p.replaceChildren(
      el("option", { value: "auto", text: "Auto (router picks the model)" }),
      ...S.state.models.map(m => el("option", { value: m.id,
        text: `${m.display_name}  ·  ${UI.fmtBytes(m.size_bytes)}${m.tok_s ? "  ·  " + m.tok_s + " tok/s" : ""}` })));
    p.value = S.state.models.find(m => m.id === choice) ? choice : "auto";
    updateRouteHint();
  }

  function renderServer(st, label) {
    const pill = $("#server-status");
    const name = label || (st.model_id ? modelName(st.model_id) : "");
    pill.className = "pill " + st.state;
    pill.replaceChildren(el("span", { class: "dot" }),
      st.state === "ready" ? name + " · ready" :
      st.state === "loading" ? "Loading " + name + "…" :
      st.state === "error" ? "Load failed" : "No model loaded");
    $("#unload-btn").hidden = st.state !== "ready";
  }

  let routeTimer;
  // ---------------- chat mode (Chat / personas / Shannon / REA) ----------------
  const MODE_PLACEHOLDER = {
    normal: "Send a message  (Enter to send · Shift+Enter new line · Tab to keep going)",
    shannon: "Describe a scan of your OWN local test target — runs Shannon (pentester)",
    rea: "Ask REA to reverse-engineer or analyse something — runs the REA agent",
  };
  const personaOfMode = mode =>
    (mode && mode.startsWith("persona:")) ? S.personas.find(p => p.id === mode.slice(8)) : null;
  const modeValid = mode => !!MODE_PLACEHOLDER[mode] || !!personaOfMode(mode);
  function placeholderFor(mode) {
    const p = personaOfMode(mode);
    return p ? `Chatting as ${p.name}` : (MODE_PLACEHOLDER[mode] || MODE_PLACEHOLDER.normal);
  }

  // Build the switcher buttons from the current personas: Chat · <personas> · Shannon · REA.
  async function renderModeSwitch() {
    try { S.personas = (await api.personas_list()) || []; } catch { S.personas = []; }
    const box = $("#mode-switch");
    if (!box) return;
    box.replaceChildren();
    const add = (mode, label, title) => {
      const b = el("button", { class: "mode-opt", type: "button", role: "tab", title: title || "" });
      b.dataset.mode = mode; b.textContent = label;
      b.addEventListener("click", () => chooseMode(mode));
      box.append(b);
    };
    add("normal", "Chat", "Normal chat with the local model");
    for (const p of S.personas) add("persona:" + p.id, p.name, p.system ? p.system.slice(0, 120) : "Custom persona");
    add("shannon", "Shannon", "Shannon — AI pentester (your own local test targets)");
    add("rea", "REA", "REA — reverse-engineering agent");
    applyMode(modeValid(S.chatMode) ? S.chatMode : "normal");
  }

  // Reflect a mode in the UI only (no persistence) — used when opening a chat.
  function applyMode(mode) {
    if (!modeValid(mode)) mode = "normal";
    S.chatMode = mode;
    document.querySelectorAll("#mode-switch .mode-opt").forEach(b =>
      b.classList.toggle("active", b.dataset.mode === mode));
    const inp = $("#input");
    if (inp) inp.placeholder = placeholderFor(mode);
    updateRouteHint();
  }

  // User picked a mode: apply it, remember it on the open chat, and keep it as the
  // default for new chats.
  function chooseMode(mode) {
    applyMode(mode);
    try { localStorage.setItem("chatMode", S.chatMode); } catch {}
    if (S.chatId) api.set_chat_mode(S.chatId, S.chatMode);
  }

  // ---------------- pinned project folder ----------------
  function renderFolderChip() {
    const chip = $("#folder-chip");
    const btn = $("#folder-btn");
    if (btn) btn.classList.toggle("active", !!S.chatFolder);
    if (!chip) return;
    if (!S.chatFolder) { chip.hidden = true; chip.replaceChildren(); return; }
    const name = S.chatFolder.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || S.chatFolder;
    const clear = el("button", { class: "chip-x", title: "Unpin folder", text: "×" });
    clear.addEventListener("click", async () => {
      if (S.chatId) await api.set_chat_folder(S.chatId, "");
      S.chatFolder = ""; renderFolderChip();
      const c = S.chats.find(x => x.id === S.chatId); if (c) c.folder = "";
    });
    chip.replaceChildren(
      el("span", { class: "chip-ico", text: "📁" }),
      el("span", { title: S.chatFolder, text: name }),
      clear);
    chip.hidden = false;
  }

  // Pin a folder to the current chat (creating a chat first if none is open).
  async function pinFolder() {
    const path = await api.pick_folder();
    if (!path) return;
    if (!S.chatId) { const c = await api.create_chat(); S.chats.unshift(c); await openChat(c.id); }
    const res = await api.set_chat_folder(S.chatId, path);
    if (res && res.ok === false) { toast(res.error || "Could not pin folder", true); return; }
    S.chatFolder = (res && res.folder) || path;
    const c = S.chats.find(x => x.id === S.chatId); if (c) c.folder = S.chatFolder;
    renderFolderChip();
    toast("Folder pinned — its files are now context for this chat");
  }

  function updateRouteHint() {
    clearTimeout(routeTimer);
    const hint = $("#route-hint");
    const persona = personaOfMode(S.chatMode);
    if (persona) {
      hint.textContent = persona.name + " persona";
      hint.title = persona.system ? persona.system.slice(0, 200) : "Custom persona";
      return;
    }
    if (S.chatMode === "shannon") {
      hint.textContent = "Shannon mode"; hint.title = "Your message runs Shannon against your own local test target"; return;
    }
    if (S.chatMode === "rea") {
      hint.textContent = "REA mode"; hint.title = "Your message runs the REA reverse-engineering agent"; return;
    }
    if ($("#model-picker").value !== "auto") { hint.textContent = "Manual override"; return; }
    routeTimer = setTimeout(async () => {
      const text = $("#input").value;
      if (!text.trim()) { hint.textContent = ""; return; }
      const d = await api.route_preview(text);
      hint.textContent = d ? `→ ${modelName(d.model_id)} (${d.category})` : "";
      hint.title = d ? d.reason : "";
    }, 250);
  }

  // ---------------- sidebar ----------------
  async function loadChats() {
    S.chats = await api.list_chats(S.query);
    renderChatList();
  }

  function groupLabel(ts) {
    const d = new Date(ts * 1000), now = new Date();
    const day = 86400000, start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (d >= start) return "Today";
    if (d >= start - day) return "Yesterday";
    if (d >= start - 7 * day) return "Previous 7 days";
    if (d >= start - 30 * day) return "Previous 30 days";
    return "Older";
  }

  function renderChatList() {
    const ul = $("#chat-list");
    ul.replaceChildren();
    if (!S.chats.length) {
      ul.append(el("li", { class: "empty", text: S.query ? "No matching chats" : "No chats yet" }));
      return;
    }
    let last = null;
    for (const c of S.chats) {
      const g = groupLabel(c.updated_at);
      if (g !== last) { ul.append(el("li", { class: "group", text: g })); last = g; }
      const li = el("li", { class: c.id === S.chatId ? "active" : "", title: c.title });
      const title = el("span", { class: "title", text: c.title });
      const renameBtn = el("button", { class: "icon-btn", title: "Rename" }, icon(ICON_EDIT));
      const delBtn = el("button", { class: "icon-btn", title: "Delete" }, icon(ICON_DEL));
      if (S.deleteArmed === c.id) {
        delBtn.replaceChildren("Delete?");
        delBtn.style.color = "var(--danger)";
        delBtn.style.fontSize = "12px";
      }
      li.append(title, el("span", { class: "acts" }, renameBtn, delBtn));
      li.addEventListener("click", () => openChat(c.id));
      renameBtn.addEventListener("click", e => {
        e.stopPropagation();
        const inp = el("input", { type: "text", value: c.title });
        title.replaceWith(inp);
        inp.focus(); inp.select();
        let done = false;
        const finish = async save => {
          if (done) return; done = true;
          if (save && inp.value.trim()) await api.rename_chat(c.id, inp.value.trim());
          loadChats();
        };
        inp.addEventListener("click", ev => ev.stopPropagation());
        inp.addEventListener("keydown", ev => { if (ev.key === "Enter") finish(true); if (ev.key === "Escape") finish(false); });
        inp.addEventListener("blur", () => finish(true));
      });
      delBtn.addEventListener("click", async e => {
        e.stopPropagation();
        if (S.deleteArmed !== c.id) {
          S.deleteArmed = c.id; renderChatList();
          setTimeout(() => { if (S.deleteArmed === c.id) { S.deleteArmed = null; renderChatList(); } }, 3000);
          return;
        }
        S.deleteArmed = null;
        await api.delete_chat(c.id);
        if (S.chatId === c.id) { S.chatId = null; S.messages = []; renderMessages(); }
        loadChats();
      });
      ul.append(li);
    }
  }

  async function openChat(id) {
    S.chatId = id;
    S.messages = await api.get_messages(id);
    const c = S.chats.find(x => x.id === id);
    applyMode((c && c.mode) || "normal");   // restore this chat's last-used mode
    S.chatFolder = (c && c.folder) || "";
    renderFolderChip();
    renderChatList();
    renderMessages();
    $("#input").focus();
  }

  async function newChat() {
    S.chatId = null;
    S.messages = [];
    applyMode(localStorage.getItem("chatMode") || "normal");   // new chats inherit the last-used mode
    S.chatFolder = "";
    renderFolderChip();
    renderChatList();
    renderMessages();
    $("#input").focus();
  }

  // ---------------- messages ----------------
  function metaLine(meta, isLast) {
    const parts = [];
    if (meta.model_name) parts.push(el("span", { text: meta.model_name }));
    if (meta.tok_s) parts.push(el("span", { text: `${meta.tok_s} tok/s · ${meta.tokens || "?"} tokens` }));
    if (meta.routed) parts.push(el("span", { title: meta.route_reason || "", text: "auto-routed: " + (meta.route_category || "") }));
    if (meta.stopped) parts.push(el("span", { text: "stopped" }));
    if (meta.error) parts.push(el("span", { class: "err", text: "Error: " + meta.error }));
    if (isLast && !S.busy) parts.push(el("button", { class: "btn ghost small", text: "Regenerate", onclick: regenerate }));
    return el("div", { class: "meta" }, parts);
  }

  function assistantNode(m, isLast, streaming = false) {
    const body = el("div", {});
    if (m.reasoning) {
      const det = el("details", { class: "thinking" }, el("summary", { text: streaming && !m.content ? "Thinking…" : "Thoughts" }));
      const md = el("div", { class: "md" }); md.innerHTML = renderMd(m.reasoning);
      det.append(md);
      if (streaming && !m.content) det.open = true;
      body.append(det);
    }
    const md = el("div", { class: "md" + (streaming ? " cursor" : "") });
    md.innerHTML = renderMd(m.content);
    body.append(md);
    if (m.status) body.append(el("div", { class: "status", text: m.status }));
    return el("div", { class: "msg assistant" },
      el("div", { class: "role" }, "Assistant"), body,
      streaming ? null : metaLine(m.meta || {}, isLast));
  }

  // ---------------- welcome screen ----------------
  // Quick-start cards on the empty welcome. Each `run` fires on click.
  const QUICK_STARTS = [
    { title: "Read a file I drop", desc: "Text, code, or a whole .zip",
      svg: '<path d="M21 12.5 12 21a5 5 0 0 1-7-7l9-9a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/>',
      run: () => { const i = $("#attach-input"); if (i) i.click(); } },
    { title: "Scan my test target", desc: "Run Shannon locally",
      svg: '<path d="M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z"/>',
      run: () => { chooseMode("shannon"); focusInput(); } },
    { title: "Reverse-engineer with REA", desc: "Analyse a binary, script or app",
      svg: '<rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M10 3v3M14 3v3M10 18v3M14 18v3M3 10h3M3 14h3M18 10h3M18 14h3"/>',
      run: () => { chooseMode("rea"); focusInput(); } },
    { title: "What changed in my folder", desc: "Review watched-folder activity",
      svg: '<path d="M3 6h6l2 2h10v10H3z"/>',
      run: () => prefill("What changed in my watched folders recently?") },
  ];
  function focusInput() { const i = $("#input"); if (i) i.focus(); }
  function prefill(text) {
    const i = $("#input"); if (!i) return;
    i.value = text; autosize(); updateRouteHint(); i.focus();
    i.setSelectionRange(i.value.length, i.value.length);
  }
  function welcomePill(dotClass, label) {
    return el("span", { class: "welcome-pill" },
      el("span", { class: "wp-dot" + (dotClass ? " " + dotClass : "") }),
      el("span", { text: label }));
  }
  // Live "systems online" readout. Model state is always known; GPU/RAM come from sysmon
  // (nvidia-smi) and are simply omitted when unavailable — never faked.
  async function fillWelcomeStatus(sys) {
    const srv = (S.state && S.state.server) || {};
    const ready = srv.state === "ready";
    const mName = srv.model_id ? modelName(srv.model_id) : (ready ? "Model" : "No model loaded");
    sys.append(welcomePill(ready ? "gold" : "", mName + (ready ? " · ready" : (srv.state ? " · " + srv.state : ""))));
    try {
      const h = await api.assistant_health();
      if (h && h.gpu_temp != null)
        sys.append(welcomePill("", `GPU ${h.gpu_temp}°C${h.gpu_util != null ? " · " + h.gpu_util + "%" : ""}`));
      if (h && h.ram_pct != null)
        sys.append(welcomePill("", `RAM ${h.ram_pct}%`));
    } catch {}
  }
  const REACTOR_SVG = '<svg class="reactor" viewBox="0 0 100 100" fill="none" stroke="var(--accent)">'
    + '<circle cx="50" cy="50" r="30" stroke-width="2" opacity=".55"/>'
    + '<circle cx="50" cy="50" r="21" stroke-width="3" opacity=".9"/>'
    + '<circle cx="50" cy="50" r="9" fill="var(--accent-2)" stroke="none"/>'
    + '<path d="M50 29 L50 41M68 60 L57 54M32 60 L43 54" stroke-width="4" opacity=".85"/></svg>';
  function welcomeNode() {
    const hasModels = !!(S.state && S.state.models.length);
    const wrap = el("div", { class: "welcome reactor-welcome" });
    const reactor = el("div", { class: "reactor-wrap" });
    reactor.innerHTML = REACTOR_SVG;
    const name = ((S.state && S.state.settings && S.state.settings.assistant
      && S.state.settings.assistant.address) || "").trim();
    const hr = new Date().getHours();
    const part = hr < 5 ? "Hello" : hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening";
    const greet = el("h1", { class: "welcome-greet", text: part + (name ? `, ${name}.` : ".") });
    const sub = el("p", { class: "welcome-sub", text: hasModels
      ? "Everything runs on this PC. Ask me anything, or drop a file for me to read."
      : "No models found yet. Open Settings (gear icon) → Models to add a folder." });
    wrap.append(el("div", { class: "rings" }), reactor, greet, sub);
    const sys = el("div", { class: "welcome-sys" });
    wrap.append(sys);
    fillWelcomeStatus(sys);
    if (hasModels) {
      const chips = el("div", { class: "welcome-chips" });
      for (const q of QUICK_STARTS) {
        const ci = el("span", { class: "wc-ico" });
        ci.innerHTML = `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor">${q.svg}</svg>`;
        const card = el("div", { class: "welcome-card" }, ci,
          el("div", {}, el("div", { class: "wc-t", text: q.title }), el("div", { class: "wc-d", text: q.desc })));
        card.addEventListener("click", q.run);
        chips.append(card);
      }
      wrap.append(chips);
    }
    return wrap;
  }

  // Render a user message: plain text, but any [attached-file] blocks become collapsible sections.
  function userBubble(content) {
    const bubble = el("div", { class: "bubble" });
    content = content || "";
    const re = /\[attached-file name="([^"]*)"\]\n([\s\S]*?)\n\[\/attached-file\]/g;
    let last = 0, mm, any = false;
    while ((mm = re.exec(content))) {
      any = true;
      const pre = content.slice(last, mm.index).replace(/\n+$/, "");
      if (pre.trim()) bubble.append(el("span", { class: "utext", text: pre }));
      const body = mm[2] || "";
      const lines = body ? body.split("\n").length : 0;
      const det = el("details", { class: "attached-file" },
        el("summary", {}, el("span", { text: "📄 " + (mm[1] || "file") }),
          el("span", { class: "file-meta", text: ` · ${lines} ln` })));
      const pre2 = el("pre", {}); pre2.textContent = body; det.append(pre2);
      bubble.append(det);
      last = re.lastIndex;
    }
    if (!any) { bubble.textContent = content; return bubble; }
    const tail = content.slice(last).replace(/^\n+/, "");
    if (tail.trim()) bubble.append(el("span", { class: "utext", text: tail }));
    return bubble;
  }

  function renderMessages() {
    const box = $("#messages");
    box.replaceChildren();
    if (!S.chatId && !S.live) {
      box.append(welcomeNode());
      return;
    }
    const lastAsst = [...S.messages].reverse().find(m => m.role === "assistant");
    for (const m of S.messages) {
      if (m.role === "user") {
        box.append(el("div", { class: "msg user" }, el("div", { class: "role", text: "You" }),
          userBubble(m.content)));
      } else if (m.role === "assistant") {
        box.append(assistantNode(m, m === lastAsst && S.messages[S.messages.length - 1] === m));
      }
    }
    if (S.live) {
      S.live.el = assistantNode(S.live, false, true);
      box.append(S.live.el);
    }
    box.scrollTop = box.scrollHeight;
  }

  let rafPending = false;
  let lastLiveRender = 0;
  function renderLive() {
    if (rafPending) return;
    rafPending = true;
    // Every redraw re-parses and re-highlights the whole reply, so long replies
    // redraw less often (up to 4x/s) to keep typing and scrolling smooth.
    const len = S.live ? S.live.content.length + S.live.reasoning.length : 0;
    const wait = Math.max(0, lastLiveRender + Math.min(250, len / 100) - performance.now());
    setTimeout(() => requestAnimationFrame(() => {
      rafPending = false;
      lastLiveRender = performance.now();
      if (!S.live) return;
      const box = $("#messages");
      const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
      const node = assistantNode(S.live, false, true);
      if (S.live.el && S.live.el.isConnected) S.live.el.replaceWith(node); else box.append(node);
      S.live.el = node;
      if (atBottom) box.scrollTop = box.scrollHeight;
    }), wait);
  }

  function setBusy(b) {
    S.busy = b;
    $("#send-btn").hidden = b;
    $("#stop-btn").hidden = !b;
  }

  async function send(agentOverride) {
    const input = $("#input");
    const typed = input.value.trim();
    if (S.busy) return;
    // An attached image goes with the typed question (no text needed — defaults to a general ask).
    if (S.pendingImage) {
      input.value = ""; autosize(); updateRouteHint();
      await sendWithImage(typed);
      return;
    }
    const files = S.pendingFiles || [];
    if (!typed && !files.length) return;
    // Staged files are folded into the message as delimited blocks; the bubble shows them collapsed.
    const text = files.length ? buildAttachedText(typed, files) : typed;
    if (files.length) clearPendingFiles();
    if (!S.chatId) {
      const c = await api.create_chat();
      S.chatId = c.id;
    }
    // agentOverride lets "keep going" continue an agent task even when the wrench
    // is off (auto-routed builds). Ignore anything that isn't a real boolean
    // (e.g. a click event passed by an onclick handler).
    const useAgent = (agentOverride === true || agentOverride === false) ? agentOverride : S.agentMode;
    input.value = ""; autosize(); updateRouteHint();
    S.messages.push({ role: "user", content: text });
    S.live = { content: "", reasoning: "", meta: {}, status: "Routing…" };
    setBusy(true);
    renderMessages();
    const res = await api.send(S.chatId, text, $("#model-picker").value, useAgent, S.chatMode);
    if (!res.ok) { S.live = null; setBusy(false); toast(res.error, true); openChat(S.chatId); }
    loadChats();
  }

  function lastTurnWasAgent() {
    for (let i = S.messages.length - 1; i >= 0; i--) {
      if (S.messages[i].role === "assistant")
        return !!(S.messages[i].meta && S.messages[i].meta.agent);
    }
    return false;
  }

  const CONTINUE_PHRASE = "Keep going.";
  function continueTask() {
    if (S.busy) return;
    const input = $("#input");
    if (input.value.trim() === "") input.value = CONTINUE_PHRASE;
    // Continue in the same mode as the last turn, so an agent/build keeps building
    // even when it was auto-routed (wrench off) rather than toggled on.
    send(S.agentMode || lastTurnWasAgent());
  }

  async function regenerate() {
    if (S.busy || !S.chatId) return;
    if (S.messages.length && S.messages[S.messages.length - 1].role === "assistant") S.messages.pop();
    S.live = { content: "", reasoning: "", meta: {}, status: "Regenerating…" };
    setBusy(true);
    renderMessages();
    const res = await api.regenerate(S.chatId, $("#model-picker").value);
    if (!res.ok) { S.live = null; setBusy(false); toast(res.error, true); }
  }

  // ---------------- backend events ----------------
  window.LocalAI = {
    async _openForTest(chatId) { await loadChats(); await openChat(chatId); },
    reloadModes() { return renderModeSwitch(); },
    currentChatId() { return S.chatId; },
    ACCENTS,
    applyAccent(key) { return applyAccent(key); },
    onEvent(ev) {
      switch (ev.type) {
        case "server":
          renderServer(ev.status, ev.label);
          if (S.live && ev.status.state === "loading") { S.live.status = `Loading ${ev.label}… (first load can take a while)`; renderLive(); }
          if (S.live && ev.status.state === "ready") { S.live.status = ""; renderLive(); }
          if (ev.status.state === "ready" && ev.load_seconds) toast(`${ev.label} loaded in ${ev.load_seconds}s`);
          break;
        case "gen_start":
          if (S.live && ev.chat_id === S.chatId) {
            S.live.meta = ev.meta;
            if (ev.meta.agent)
              S.live.status = `🔧 Agent${ev.meta.agent_auto ? " (build task)" : ""} → ${ev.meta.model_name}`;
            else
              S.live.status = ev.meta.routed ? `Auto → ${ev.meta.model_name}` : "";
            renderLive();
          }
          break;
        case "delta":
          if (S.live && ev.chat_id === S.chatId) {
            S.live.status = "";
            S.live.content += ev.content || "";
            S.live.reasoning += ev.reasoning || "";
            renderLive();
          }
          break;
        case "gen_done":
          setBusy(false);
          renderServer(ev.server);
          if (ev.meta && ev.meta.error) toast(ev.meta.error, true);  // always show why a reply stopped, even after partial text
          S.live = null;
          if (ev.chat_id === S.chatId) openChat(S.chatId);
          loadChats();
          refreshState();
          break;
        case "voice_transcript":
          if (ev.text && ev.text.trim()) { $("#input").value = ev.text.trim(); autosize(); send(); }
          break;
        case "voice_status":
          setVoiceState(ev);
          break;
        case "open_chat":
          if (ev.chat_id) { loadChats(); openChat(ev.chat_id); }
          break;
        case "agent_confirm":
          showAgentConfirm(ev);
          break;
        case "agent_action":
          // live-refresh the agent log if that settings tab is open
          if (!$("#settings-overlay").hidden && S.settingsTab === "agent") {
            const sec = SettingsRegistry.list().find(s => s.id === "agent");
            if (sec) openSettings("agent");
          }
          break;
        case "error":
          toast(ev.message, true);
          refreshState();
          break;
      }
    },
  };

  function setVoiceState(ev) {
    const b = $("#mic-btn");
    if (!b) return;
    const st = ev.state;
    b.classList.toggle("on", ["ready", "wake", "listening", "starting"].includes(st));
    b.classList.toggle("listening", st === "listening" || st === "wake");
    b.classList.toggle("error", st === "error");
    b.title = ({ off: "Voice input (off)", starting: "Voice input: starting…",
      ready: "Voice input: listening for the wake word", listening: "Voice input: listening…",
      wake: "Voice input: heard you", error: "Voice input error" }[st]) || "Voice input";
    const hint = $("#route-hint");
    if (st === "listening") hint.textContent = "🎤 listening…";
    else if (st === "wake") hint.textContent = "🎤 heard you";
    else if (st === "ready" && hint.textContent.startsWith("🎤")) hint.textContent = "";
    if (st === "error" && ev.message) toast("Voice: " + ev.message, true);
  }

  // ---------------- hands-free voice mode ----------------
  function renderCallBtn() {
    const b = $("#call-btn");
    if (!b) return;
    b.classList.toggle("active", S.handsFree);
    b.title = S.handsFree
      ? "Hands-free voice mode ON — click to stop"
      : "Hands-free voice mode — talk and listen continuously";
  }
  async function toggleHandsFree() {
    const next = !S.handsFree;
    const res = await api.voice_conversation(next);
    if (res && res.ok === false) { toast(res.error || "Voice not available", true); return; }
    S.handsFree = next;
    // reflect the mic / spoken-reply toggles the backend just changed
    S.state.settings.voice_in = { ...(S.state.settings.voice_in || {}), enabled: next, continuous: next };
    renderCallBtn();
    toast(next ? "Hands-free mode on — just talk, Jarvis listens after each reply"
               : "Hands-free mode off");
  }

  // ---------------- PC agent ----------------
  let pendingConfirmId = null;
  const TOOL_NOUN = { run_shell: "commands", write_file: "file writes", delete_path: "deletions",
                      open_app: "app launches", fetch_web: "web fetches", read_file: "file reads",
                      list_dir: "folder listings" };
  function showAgentConfirm(ev) {
    pendingConfirmId = ev.confirm_id;
    $("#agent-confirm-text").textContent = ev.description || ("Action: " + ev.tool);
    const allBtn = $("#agent-confirm-all");
    if (allBtn) allBtn.textContent = `Allow ${TOOL_NOUN[ev.tool] || "these"} for this task`;
    $("#agent-confirm-overlay").hidden = false;
  }
  function answerAgentConfirm(approved, scope = "once") {
    const id = pendingConfirmId;
    pendingConfirmId = null;
    $("#agent-confirm-overlay").hidden = true;
    if (id) api.agent_confirm_result(id, approved, scope);
  }
  function refreshAgentButton() {
    const btn = $("#agent-btn");
    if (!btn) return;
    const enabled = (S.state?.settings?.agent?.enabled) === true;
    btn.hidden = !enabled;
    if (!enabled) S.agentMode = false;
    btn.classList.toggle("on", S.agentMode);
    btn.title = S.agentMode
      ? "PC Agent mode ON — your message runs as an agent task"
      : "PC Agent mode (off) — let Jarvis use tools on this PC";
  }
  function refreshVisionButton() {
    const btn = $("#vision-btn");
    if (btn) btn.hidden = (S.state?.settings?.vision?.enabled) !== true;
  }
  // Stage an image on the composer so you can type a question and send both together,
  // instead of firing a fixed prompt the moment an image is attached.
  function clearPendingImage() { S.pendingImage = null; S.pendingImageNoun = null; renderAttach(); }
  function clearPendingFiles() { S.pendingFiles = []; renderAttach(); }
  function removePendingFile(i) { (S.pendingFiles || []).splice(i, 1); renderAttach(); }
  function attachImage(dataUrl, noun) {
    if (!dataUrl) return;
    S.pendingImage = dataUrl;
    S.pendingImageNoun = noun || "image";
    renderAttach();
    $("#input").focus();
  }
  // Draw the composer attachment tray: the staged image (if any) plus a chip per staged file.
  function renderAttach() {
    const wrap = $("#attach-preview");
    if (!wrap) return;
    wrap.replaceChildren();
    const files = S.pendingFiles || [];
    if (!S.pendingImage && !files.length) { wrap.hidden = true; return; }
    if (S.pendingImage) {
      wrap.append(
        el("img", { src: S.pendingImage, class: "attach-thumb", alt: S.pendingImageNoun || "image" }),
        el("span", { class: "attach-label",
          text: (S.pendingImageNoun === "screenshot" ? "Screenshot" : "Image") + " attached — type your question, then Send." }),
        el("button", { class: "attach-remove", title: "Remove image", text: "×", onclick: clearPendingImage }));
    }
    files.forEach((f, i) => wrap.append(
      el("span", { class: "file-chip", title: f.archive ? `${f.name}\n${f.count} text files` : `${f.name} · ${f.lines} lines` },
        el("span", { class: "file-ico", text: f.archive ? "📦" : "📄" }),
        el("span", { class: "file-name", text: f.name }),
        el("span", { class: "file-meta", text: f.archive ? `${f.count} files` : `${f.lines} ln` }),
        el("button", { class: "file-x", title: "Remove", text: "×", onclick: () => removePendingFile(i) }))));
    wrap.hidden = false;
  }
  // Send the staged image together with the typed question.
  async function sendWithImage(text) {
    const dataUrl = S.pendingImage, noun = S.pendingImageNoun || "image";
    if (!dataUrl) return;
    if (!S.chatId) { const c = await api.create_chat(); S.chatId = c.id; }
    const prompt = (text || "").trim();
    S.messages.push({ role: "user", content: (prompt || "What's in this image?") + `\n\n_[${noun} attached]_` });
    S.live = { content: "", reasoning: "", meta: {}, status: "Looking at the image…" };
    clearPendingImage();
    setBusy(true); renderMessages();
    const res = await api.vision_send(S.chatId, prompt, dataUrl);
    if (!res.ok) { S.live = null; setBusy(false); toast(res.error, true); openChat(S.chatId); }
    loadChats();
  }
  async function captureAndAsk() {
    const cap = await api.vision_capture();
    if (!cap) { toast("Screen capture failed", true); return; }
    attachImage(cap.data_url, "screenshot");
  }
  function fileToDataUrl(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = reject;
      r.readAsDataURL(file);
    });
  }
  async function handleImageFile(file) {
    if (!file || !file.type.startsWith("image/")) return false;
    try { attachImage(await fileToDataUrl(file), "image"); }
    catch { toast("Could not read that image", true); }
    return true;
  }

  // ---- readable files (drag-drop / paperclip): text, code, and the text inside archives ----
  const MAX_FILE_BYTES = 2000000, MAX_FILES = 40, MAX_TOTAL_BYTES = 8000000, MAX_ARCHIVE_BYTES = 536870912;

  const pendingBytes = () => (S.pendingFiles || []).reduce((n, f) => n + f.bytes, 0);
  // Decode bytes as UTF-8 text, or return null if they look binary (a NUL in the first 8 KB).
  function decodeTextual(u8) {
    const n = Math.min(u8.length, 8192);
    for (let i = 0; i < n; i++) if (u8[i] === 0) return null;
    try { return new TextDecoder("utf-8", { fatal: false }).decode(u8); } catch { return null; }
  }
  // Add one text item to the composer tray. Returns ok | limit | big | total.
  function stageFile(name, text) {
    if ((S.pendingFiles || []).length >= MAX_FILES) return "limit";
    if (text.length > MAX_FILE_BYTES) return "big";
    if (pendingBytes() + text.length > MAX_TOTAL_BYTES) return "total";
    S.pendingFiles.push({ name, text, bytes: text.length, lines: text ? text.split("\n").length : 0 });
    return "ok";
  }
  async function handleTextFile(file) {
    S.pendingFiles = S.pendingFiles || [];
    if (file.size > MAX_FILE_BYTES) { toast(`"${file.name}" is very large (over ${Math.round(MAX_FILE_BYTES / 1e6)} MB) — more text than the model can read in one go`, true); return; }
    let u8;
    try { u8 = new Uint8Array(await file.arrayBuffer()); } catch { toast(`Could not read "${file.name}"`, true); return; }
    const text = decodeTextual(u8);
    if (text === null) { toast(`"${file.name}" isn't text — Jarvis reads text, code and images, or the text inside a .zip`, true); return; }
    const r = stageFile(file.name || "file", text);
    if (r === "limit") toast(`You can attach up to ${MAX_FILES} files at once`, true);
    else if (r === "total") toast("Those files are too large in total — remove one first", true);
    else { renderAttach(); $("#input").focus(); }
  }

  // ---- ZIP / Office archives: pull the text entries out, in the window, no upload, no path ----
  async function inflateRaw(bytes) {
    const ds = new DecompressionStream("deflate-raw");
    const stream = new Response(new Blob([bytes])).body.pipeThrough(ds);
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  async function unzip(buf) {
    const dv = new DataView(buf), u8 = new Uint8Array(buf);
    let eocd = -1;
    for (let i = u8.length - 22; i >= 0 && i >= u8.length - 22 - 65536; i--) {
      if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }   // End Of Central Directory
    }
    if (eocd < 0) throw new Error("not a zip");
    const count = dv.getUint16(eocd + 10, true);
    let p = dv.getUint32(eocd + 16, true);
    const meta = [];
    for (let n = 0; n < count && p + 46 <= u8.length; n++) {
      if (dv.getUint32(p, true) !== 0x02014b50) break;                  // central directory header
      meta.push({
        method: dv.getUint16(p + 10, true),
        compSize: dv.getUint32(p + 20, true),
        localOff: dv.getUint32(p + 42, true),
        name: new TextDecoder().decode(u8.subarray(p + 46, p + 46 + dv.getUint16(p + 28, true))),
      });
      p += 46 + dv.getUint16(p + 28, true) + dv.getUint16(p + 30, true) + dv.getUint16(p + 32, true);
    }
    const out = [];
    for (const e of meta) {
      if (e.name.endsWith("/") || e.name.startsWith("__MACOSX/")) continue;
      try {
        const lh = e.localOff;
        if (dv.getUint32(lh, true) !== 0x04034b50) continue;            // local file header
        const dataStart = lh + 30 + dv.getUint16(lh + 26, true) + dv.getUint16(lh + 28, true);
        const comp = u8.subarray(dataStart, dataStart + e.compSize);
        let data;
        if (e.method === 0) data = comp;                                // stored
        else if (e.method === 8) data = await inflateRaw(comp);         // deflate
        else continue;
        out.push({ name: e.name, data });
      } catch { /* skip an entry we can't inflate */ }
    }
    return out;
  }
  // A whole archive becomes ONE staged item (one chip), holding its text entries.
  async function handleArchive(file, buf) {
    let entries;
    try { entries = await unzip(buf); }
    catch { toast(`Could not open "${file.name}"`, true); return; }
    const base = file.name || "archive.zip";
    const picked = [];
    let total = 0, skipped = 0, truncated = false;
    for (const e of entries) {
      if (picked.length >= 300) { truncated = true; break; }      // sanity guard
      const text = decodeTextual(e.data);
      if (text === null || text.length > MAX_FILE_BYTES) { skipped++; continue; }   // binary / oversized
      if (total + text.length > MAX_TOTAL_BYTES) { truncated = true; break; }
      picked.push({ name: e.name, text, lines: text ? text.split("\n").length : 0 });
      total += text.length;
    }
    if (!picked.length) { toast(`No readable text found in "${base}"`, true); return; }
    S.pendingFiles = S.pendingFiles || [];
    S.pendingFiles.push({ archive: true, name: base, entries: picked, count: picked.length, bytes: total });
    renderAttach();
    $("#input").focus();
    let msg = `Read ${picked.length} text file${picked.length > 1 ? "s" : ""} from "${base}"`;
    if (skipped) msg += ` · skipped ${skipped} non-text`;
    if (truncated) msg += " · trimmed to fit";
    toast(msg);
  }

  // Route a dropped / attached file: images → vision, zip-family → extract text, else read as text.
  async function handleFile(file) {
    if (!file) return;
    S.pendingFiles = S.pendingFiles || [];
    if (file.type && file.type.startsWith("image/")) { await handleImageFile(file); return; }
    let head;
    try { head = new Uint8Array(await file.slice(0, 4).arrayBuffer()); } catch { head = new Uint8Array(); }
    const zipMagic = head.length >= 4 && head[0] === 0x50 && head[1] === 0x4B
      && (head[2] === 3 || head[2] === 5 || head[2] === 7) && (head[3] === 4 || head[3] === 6 || head[3] === 8);
    if (zipMagic) {
      if (typeof DecompressionStream === "undefined") { toast("This build can't open archives — drop the files from inside it instead", true); return; }
      if (file.size > MAX_ARCHIVE_BYTES) { toast(`"${file.name}" is ${Math.round(file.size / 1e6)} MB — too big to load into memory at once. Unzip it and drop the files you want.`, true); return; }
      if (file.size > 8000000) toast(`Opening "${file.name}" (${Math.round(file.size / 1e6)} MB)…`);
      await handleArchive(file, await file.arrayBuffer());
      return;
    }
    await handleTextFile(file);
  }
  // Fold staged files into the message as delimited blocks the model reads (the chat
  // bubble renders these collapsed — see userBubble).
  const ATTACH_OPEN = n => `[attached-file name="${String(n).replace(/"/g, "'")}"]`;
  const ATTACH_CLOSE = "[/attached-file]";
  function buildAttachedText(typed, files) {
    const single = files.length === 1 && !files[0].archive;
    const head = typed || (single ? "Please read the attached file." : "Please read the attached files.");
    const blocks = files.map(f => {
      if (f.archive) {
        const body = f.entries.map(e => `===== ${e.name} =====\n${e.text}`).join("\n\n");
        return `${ATTACH_OPEN(`${f.name} (${f.count} files)`)}\n${body}\n${ATTACH_CLOSE}`;
      }
      return `${ATTACH_OPEN(f.name)}\n${f.text}\n${ATTACH_CLOSE}`;
    });
    return [head, ...blocks].join("\n\n");
  }

  // ---------------- settings ----------------
  async function openSettings(tabId) {
    await refreshState();
    $("#settings-overlay").hidden = false;
    const sections = SettingsRegistry.list();
    S.settingsTab = tabId || S.settingsTab || sections[0].id;
    const nav = $("#settings-tabs");
    nav.replaceChildren(...sections.map(s => el("button", {
      class: s.id === S.settingsTab ? "active" : "", text: s.title,
      onclick: () => openSettings(s.id) })));
    const sec = sections.find(s => s.id === S.settingsTab) || sections[0];
    const bv = $("#settings-brand .brand-ver");
    if (bv) bv.textContent = "v" + (S.state.version || "");
    $("#settings-title").textContent = sec.title;
    const body = $("#settings-body");
    body.replaceChildren();
    S.sectionState[sec.id] = S.sectionState[sec.id] || {};
    const ctx = {
      api, state: S.state, toast, sectionState: S.sectionState[sec.id],
      rerender: () => openSettings(sec.id),
      refresh: async (rerender = true) => { await refreshState(); if (rerender) openSettings(sec.id); },
    };
    try { await sec.render(body, ctx); }
    catch (e) { body.append(el("div", { class: "notice", text: "This section failed to load: " + e })); }
  }

  // ---------------- composer ----------------
  function autosize() {
    const t = $("#input");
    t.style.height = "auto";
    t.style.height = Math.min(t.scrollHeight, 260) + "px";
  }

  async function init() {
    api = window.pywebview.api;
    await refreshState();
    applyAccent(((S.state.settings || {}).appearance || {}).accent || "purple");
    await loadChats();
    renderMessages();

    $("#new-chat").addEventListener("click", newChat);
    let searchTimer;
    $("#search").addEventListener("input", e => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { S.query = e.target.value.trim(); loadChats(); }, 200);
    });
    $("#send-btn").addEventListener("click", () => send());
    $("#stop-btn").addEventListener("click", () => api.stop());
    S.chatMode = localStorage.getItem("chatMode") || "normal";
    await renderModeSwitch();
    $("#input").addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
      // Tab on an empty box = "keep going" — continue a build/agent task without retyping.
      else if (e.key === "Tab" && !e.isComposing && $("#input").value.trim() === "") {
        e.preventDefault();
        continueTask();
      }
    });
    $("#input").addEventListener("input", () => { autosize(); updateRouteHint(); });
    $("#model-picker").addEventListener("change", async e => {
      await api.update_settings("general", { model_choice: e.target.value });
      S.state.settings.general.model_choice = e.target.value;
      updateRouteHint();
    });
    $("#unload-btn").addEventListener("click", async () => { await api.unload_model(); refreshState(); });
    $("#open-settings").addEventListener("click", () => openSettings());
    $("#mic-btn").addEventListener("click", async () => {
      const cur = (S.state.settings.voice_in && S.state.settings.voice_in.enabled) === true;
      await api.update_settings("voice_in", { enabled: !cur });
      S.state.settings.voice_in = { ...(S.state.settings.voice_in || {}), enabled: !cur };
      setVoiceState({ state: !cur ? "starting" : "off" });
      toast(!cur ? "Voice input on — listening" : "Voice input off");
    });
    if (S.state.settings.voice_in && S.state.settings.voice_in.enabled) setVoiceState({ state: "starting" });
    $("#call-btn").addEventListener("click", toggleHandsFree);
    S.handsFree = !!(S.state.settings.voice_in && S.state.settings.voice_in.enabled
                     && S.state.settings.voice_in.continuous);
    renderCallBtn();
    $("#agent-btn").addEventListener("click", () => {
      S.agentMode = !S.agentMode;
      refreshAgentButton();
      toast(S.agentMode ? "PC Agent mode on — your next message runs as an agent task" : "PC Agent mode off");
    });
    $("#agent-confirm-yes").addEventListener("click", () => answerAgentConfirm(true));
    $("#agent-confirm-all").addEventListener("click", () => answerAgentConfirm(true, "task"));
    $("#agent-confirm-no").addEventListener("click", () => answerAgentConfirm(false));
    $("#vision-btn").addEventListener("click", captureAndAsk);
    $("#attach-btn").addEventListener("click", () => $("#attach-input").click());
    $("#folder-btn").addEventListener("click", pinFolder);
    $("#attach-input").addEventListener("change", async e => {
      const files = e.target.files ? Array.from(e.target.files) : [];
      e.target.value = "";
      for (const f of files) await handleFile(f);
    });
    // Paste an image straight into the chat box
    $("#input").addEventListener("paste", async e => {
      const items = (e.clipboardData && e.clipboardData.items) || [];
      for (const it of items) {
        if (it.type && it.type.startsWith("image/")) {
          e.preventDefault();
          await handleImageFile(it.getAsFile());
          return;
        }
      }
    });
    // Drag files anywhere onto the chat area — images go to vision, text/code files are read.
    const dropZone = $("#main"), composer = $("#composer");
    const showDrop = on => { if (composer) composer.classList.toggle("drop", on); };
    const hasFiles = e => !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files"));
    dropZone.addEventListener("dragover", e => { if (hasFiles(e)) { e.preventDefault(); showDrop(true); } });
    dropZone.addEventListener("dragleave", e => { if (!e.relatedTarget) showDrop(false); });
    dropZone.addEventListener("drop", async e => {
      if (!hasFiles(e)) return;
      e.preventDefault(); showDrop(false);
      for (const f of Array.from(e.dataTransfer.files)) await handleFile(f);
    });
    refreshAgentButton();
    refreshVisionButton();
    $("#close-settings").addEventListener("click", () => { $("#settings-overlay").hidden = true; refreshState(); renderMessages(); });
    $("#settings-overlay").addEventListener("click", e => { if (e.target.id === "settings-overlay") $("#close-settings").click(); });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape" && !$("#settings-overlay").hidden) $("#close-settings").click();
      if (e.key === "n" && e.ctrlKey) { e.preventDefault(); newChat(); }
    });

    // Copy buttons on code blocks; links never navigate away (offline app).
    $("#messages").addEventListener("click", e => {
      const btn = e.target.closest(".copy-btn");
      if (btn) {
        copyText(btn.closest(".codeblock").querySelector("code").innerText);
        btn.textContent = "Copied"; setTimeout(() => (btn.textContent = "Copy"), 1200);
        return;
      }
      const a = e.target.closest("a");
      if (a) { e.preventDefault(); copyText(a.getAttribute("href") || ""); toast("Link copied (links are not opened from Jarvis)"); }
    });
    $("#input").focus();
  }

  window.addEventListener("pywebviewready", init);
})();
