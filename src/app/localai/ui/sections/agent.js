SettingsRegistry.register({
  id: "agent",
  title: "PC Agent",
  order: 30,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.agent || {};
    const folders = [...(cfg.allowed_folders || [])];
    const confirm = Object.assign({
      read_file: false, list_dir: false, fetch_web: false,
      write_file: true, delete: true, run_shell: true, open_app: true,
    }, cfg.confirm || {});

    const saveFolders = () => ctx.api.update_settings("agent", { allowed_folders: folders });
    const folderList = el("ul", { class: "folder-list" });
    const renderFolders = () => {
      folderList.replaceChildren(
        folders.length ? folders.map((f, i) => el("li", {},
          el("span", { text: f }),
          el("button", { class: "btn ghost small", text: "Remove",
            onclick: () => { folders.splice(i, 1); saveFolders(); renderFolders(); } }))) :
          el("li", {}, el("span", { class: "muted",
            text: "No folders allowed. The agent cannot touch any files until you add one." })));
    };
    renderFolders();

    // Adding a folder: type/paste a path (e.g. D:\.mods) or browse. The backend
    // validates + normalises + de-dupes and returns the full list.
    const applyFolders = (res) => {
      if (res && res.ok) {
        folders.length = 0; folders.push(...(res.folders || []));
        renderFolders(); ctx.toast("Folder added");
      } else {
        ctx.toast((res && res.error) || "Could not add that folder");
      }
    };
    const pathInput = el("input", { type: "text", placeholder: "Type or paste a path, e.g. D:\\.mods",
      style: "flex:1;min-width:0;padding:7px 9px" });
    const addTyped = async () => {
      const v = (pathInput.value || "").trim();
      if (!v) return;
      const res = await ctx.api.agent_add_folder(v);
      if (res && res.ok) pathInput.value = "";
      applyFolders(res);
    };
    pathInput.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); addTyped(); } });
    const addTypedBtn = el("button", { class: "btn", text: "Add", onclick: addTyped });
    const addBtn = el("button", { class: "btn ghost", text: "Browse…", onclick: async () => {
      const f = await ctx.api.pick_folder();
      if (f) applyFolders(await ctx.api.agent_add_folder(f));
    } });

    const CONFIRMABLE = [
      ["read_file", "Reading files"],
      ["list_dir", "Listing folders"],
      ["fetch_web", "Fetching a web page"],
      ["write_file", "Writing / overwriting files"],
      ["delete", "Deleting files"],
      ["run_shell", "Running shell commands"],
      ["open_app", "Opening apps / files"],
    ];
    const confirmRows = CONFIRMABLE.map(([key, label]) =>
      row(label, toggle(confirm[key] !== false, async on => {
        confirm[key] = on;
        await ctx.api.update_settings("agent", { confirm: { [key]: on } });
      }), on_hint(key)));

    // --- action log ---
    const logBox = el("div", { class: "agent-log" });
    const renderLog = async () => {
      const rows = await ctx.api.agent_log_list(200);
      logBox.replaceChildren();
      if (!rows.length) { logBox.append(el("div", { class: "muted", text: "No actions yet." })); return; }
      for (const r of rows) {
        const when = new Date(r.created_at * 1000).toLocaleString();
        logBox.append(el("div", { class: "agent-log-row " + (r.status || "ok") },
          el("span", { class: "alog-tool", text: r.tool }),
          el("span", { class: "alog-status " + (r.status || "ok"), text: r.status || "ok" }),
          el("span", { class: "alog-args", text: trimJson(r.args) }),
          el("span", { class: "alog-when", text: when })));
      }
    };
    ctx.onEvent && ctx.onEvent("agent_action", renderLog);

    root.append(
      el("div", { class: "notice", text:
        "The PC Agent lets Jarvis use tools on this computer — read and write files, run shell " +
        "commands, open apps and fetch web pages — to carry out a request. It is default OFF. " +
        "File tools only ever touch the folders you allow below, destructive actions ask before " +
        "they run, and every action is logged. Say “use REA to…” or “use Shannon to…” to invoke " +
        "those tools directly." }),
      group("Agent",
        row("Enable PC Agent", toggle(cfg.enabled === true, async on => {
          await ctx.api.update_settings("agent", { enabled: on });
          ctx.toast(on ? "PC Agent on" : "PC Agent off");
        }), "When on, the 🔧 button in the chat box runs your message as an agent task."),
        el("button", { class: "btn danger", text: "⛔ Kill switch — stop the agent now",
          style: "margin-top:8px",
          onclick: async () => { await ctx.api.agent_kill(); ctx.toast("Agent stopped"); } })),
      group("Autonomous mode — work until done",
        el("div", { class: "notice", style: "border-left:3px solid #f5a623", text:
          "⚠️ When on, the agent approves its OWN write, delete, shell and app actions and keeps " +
          "working on the task unattended — so you can leave it for hours. It will not stop at a " +
          "premature “done”: when it thinks it has finished it is made to re-verify (run the build/" +
          "tests, re-read the whole task, fix bugs, confirm quality) and re-confirm before the run " +
          "ends. It stays confined to the allowed folders and stays offline, the PC is kept awake " +
          "while it runs, and every action is logged. Use the kill switch to stop it at any time." }),
        row("Run without stopping for input",
          toggle(cfg.autonomous === true, async on => {
            await ctx.api.update_settings("agent", { autonomous: on });
            ctx.toast(on ? "Autonomous mode ON — it won't ask before acting" : "Autonomous mode off");
          }),
          cfg.autonomous === true
            ? "On — the agent acts without asking and keeps working until the task is verified done or you stop it."
            : "Off — the agent asks before write/delete/shell/open actions."),
        row("Max run time (minutes)", (() => {
          const n = el("input", { type: "number", min: 0, max: 720, step: 15,
            value: cfg.autonomous_max_minutes != null ? cfg.autonomous_max_minutes : 180,
            style: "width:90px;padding:6px 8px" });
          n.addEventListener("change", async () => {
            let v = parseInt(n.value, 10); if (isNaN(v) || v < 0) v = 0; if (v > 720) v = 720;
            n.value = v;
            await ctx.api.update_settings("agent", { autonomous_max_minutes: v });
          });
          return n;
        })(), "The main leash for a long run: it pauses (so you can resume with “keep going”) after this long. 0 = no time cap."),
        row("Safety step limit", (() => {
          const n = el("input", { type: "number", min: 20, max: 5000, step: 10,
            value: cfg.autonomous_max_steps || 1000, style: "width:90px;padding:6px 8px" });
          n.addEventListener("change", async () => {
            let v = parseInt(n.value, 10); if (!v || v < 20) v = 20; if (v > 5000) v = 5000;
            n.value = v;
            await ctx.api.update_settings("agent", { autonomous_max_steps: v });
          });
          return n;
        })(), "A hard backstop: the agent also stops after this many steps, whichever limit it reaches first."),
        row("Done when this command passes", (() => {
          const i = el("input", { type: "text", value: cfg.verify_command || "",
            placeholder: "e.g. npm test   (blank = self-review only)",
            style: "flex:1;min-width:0;padding:7px 9px" });
          i.addEventListener("change", async () => {
            const v = i.value.trim();
            await ctx.api.update_settings("agent", { verify_command: v });
            ctx.toast(v ? "Verify command set" : "Verify command cleared");
          });
          return i;
        })(), "Optional objective gate: a shell command that must exit 0 before the task counts as done — " +
             "e.g. npm test, cargo build, pytest. It runs behind the agent guardrails, in the folder the agent " +
             "last built in (or your first allowed folder). Blank = use the self-review check only."),
        row("Verify timeout (seconds)", (() => {
          const n = el("input", { type: "number", min: 30, max: 3600, step: 30,
            value: cfg.verify_timeout_sec || 900, style: "width:90px;padding:6px 8px" });
          n.addEventListener("change", async () => {
            let v = parseInt(n.value, 10); if (!v || v < 30) v = 30; if (v > 3600) v = 3600;
            n.value = v;
            await ctx.api.update_settings("agent", { verify_timeout_sec: v });
          });
          return n;
        })(), "How long the verify command may run before it's treated as a fail.")),
      group("Allowed folders",
        el("div", { class: "hint", style: "margin-bottom:8px",
          text: "File tools are confined to these folders and their subfolders. Nothing else on disk is reachable." }),
        folderList,
        el("div", { style: "display:flex;gap:8px;margin-top:8px;align-items:center" },
          pathInput, addTypedBtn, addBtn)),
      group("Confirm before…", ...confirmRows),
      group("Action log",
        el("div", { style: "display:flex;gap:8px;margin-bottom:10px" },
          el("button", { class: "btn small", text: "Refresh", onclick: renderLog }),
          el("button", { class: "btn danger small", text: "Clear log",
            onclick: async () => { await ctx.api.agent_clear_log(); renderLog(); ctx.toast("Log cleared"); } })),
        logBox),
    );
    renderLog();

    function on_hint(key) {
      return (confirm[key] !== false)
        ? "On — the agent pauses and asks you first."
        : "Off — the agent does this without asking.";
    }
    function trimJson(s) {
      if (!s) return "";
      try { s = JSON.stringify(JSON.parse(s)); } catch (e) {}
      return s.length > 90 ? s.slice(0, 90) + "…" : s;
    }
  },
});
