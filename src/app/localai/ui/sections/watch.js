SettingsRegistry.register({
  id: "watch",
  title: "Folder Watch",
  order: 55,
  async render(root, ctx) {
    const { el, group, row, toggle, range } = UI;
    const cfg = ctx.state.settings.watch || {};
    const folders = [...(cfg.folders || [])];

    const saveFolders = () => ctx.api.update_settings("watch", { folders });
    const folderList = el("ul", { class: "folder-list" });
    const renderFolders = () => {
      folderList.replaceChildren(
        folders.length ? folders.map((f, i) => el("li", {},
          el("span", { text: f }),
          el("button", { class: "btn ghost small", text: "Remove",
            onclick: () => { folders.splice(i, 1); saveFolders(); renderFolders(); } }))) :
          el("li", {}, el("span", { class: "muted", text: "No folders watched yet." })));
    };
    renderFolders();

    const addBtn = el("button", { class: "btn", text: "Add folder…", onclick: async () => {
      const f = await ctx.api.pick_folder();
      if (f && !folders.includes(f)) { folders.push(f); saveFolders(); renderFolders(); }
    } });

    // recent changes
    const scopeSel = el("select", {},
      el("option", { value: "today", text: "Today" }),
      el("option", { value: "week", text: "Past 7 days" }),
      el("option", { value: "all", text: "All recorded" }));
    const changeBox = el("div", { class: "agent-log" });
    const renderChanges = async () => {
      const rows = await ctx.api.watch_changes(scopeSel.value, 500);
      changeBox.replaceChildren();
      if (!rows.length) { changeBox.append(el("div", { class: "muted", text: "No changes recorded for this period." })); return; }
      for (const r of rows) {
        const when = new Date(r.created_at * 1000).toLocaleString();
        changeBox.append(el("div", { class: "agent-log-row " + (r.kind === "deleted" ? "error" : "ok") },
          el("span", { class: "alog-status " + (r.kind === "deleted" ? "error" : "ok"), text: r.kind }),
          el("span", { class: "alog-args", text: r.path }),
          el("span", { class: "alog-when", text: when })));
      }
    };
    scopeSel.addEventListener("change", renderChanges);

    root.append(
      el("div", { class: "notice", text:
        "Jarvis quietly watches the folders you add and records what gets added, changed or deleted. " +
        "Turn on notifications to get a Windows toast when something changes, and just ask Jarvis " +
        "“what changed today?” in any chat to hear about it. Watching is local and off by default." }),
      group("Folder watching",
        row("Enable watching", toggle(cfg.enabled === true, async on => {
          await ctx.api.update_settings("watch", { enabled: on });
          ctx.toast(on ? "Folder watching on" : "Folder watching off");
        }), "When on, the folders below are rescanned on the interval set here."),
        row("Windows notifications", toggle(cfg.notify !== false, async on => {
          await ctx.api.update_settings("watch", { notify: on });
        }), "Pop a desktop notification when a watched file changes."),
        row("Ignore hidden files", toggle(cfg.ignore_hidden !== false, async on => {
          await ctx.api.update_settings("watch", { ignore_hidden: on });
        })),
        row("Scan interval (seconds)", range({ min: 10, max: 600, step: 5, value: cfg.interval_sec || 60,
          onchange: v => ctx.api.update_settings("watch", { interval_sec: Math.round(v) }) }))),
      group("Watched folders", folderList, addBtn),
      group("Recent changes",
        el("div", { style: "display:flex;gap:8px;align-items:center;margin-bottom:10px" },
          scopeSel,
          el("button", { class: "btn small", text: "Refresh", onclick: renderChanges }),
          el("button", { class: "btn danger small", text: "Clear history",
            onclick: async () => { await ctx.api.watch_clear_changes(); renderChanges(); ctx.toast("History cleared"); } })),
        changeBox),
    );
    renderChanges();
  },
});
