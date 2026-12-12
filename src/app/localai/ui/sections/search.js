SettingsRegistry.register({
  id: "search",
  title: "File Search",
  order: 58,
  async render(root, ctx) {
    const { el, group, row, range, toggle } = UI;
    const cfg = ctx.state.settings.search || {};
    const folders = [...(cfg.folders || [])];

    const saveFolders = () => ctx.api.update_settings("search", { folders });
    const folderList = el("ul", { class: "folder-list" });
    const renderFolders = () => {
      folderList.replaceChildren(
        folders.length ? folders.map((f, i) => el("li", {},
          el("span", { text: f }),
          el("button", { class: "btn ghost small", text: "Remove",
            onclick: () => { folders.splice(i, 1); saveFolders(); renderFolders(); } }))) :
          el("li", {}, el("span", { class: "muted", text: "No folders indexed yet." })));
    };
    renderFolders();
    const addBtn = el("button", { class: "btn", text: "Add folder…", onclick: async () => {
      const f = await ctx.api.pick_folder();
      if (f && !folders.includes(f)) { folders.push(f); saveFolders(); renderFolders(); }
    } });

    const statusLine = el("div", { class: "muted" });
    const refreshStatus = async () => {
      const s = await ctx.api.file_index_status();
      const when = s.built_at ? new Date(s.built_at * 1000).toLocaleString() : "never";
      statusLine.textContent = s.building
        ? `Indexing… ${s.indexed} files so far`
        : `${s.indexed} files indexed · last built ${when}`;
    };

    let pollTimer = null;
    const rebuildBtn = el("button", { class: "btn primary", text: "Rebuild index", onclick: async () => {
      rebuildBtn.disabled = true;
      await ctx.api.file_index_rebuild();
      clearInterval(pollTimer);
      pollTimer = setInterval(async () => {
        const s = await ctx.api.file_index_status();
        await refreshStatus();
        if (!s.building) {
          clearInterval(pollTimer);
          rebuildBtn.disabled = false;
          ctx.toast(`Indexed ${s.indexed} files`);
        }
      }, 700);
    } });

    // search box
    const qbox = el("input", { type: "text", placeholder: "Describe what you're looking for…", style: "flex:1" });
    const results = el("div", { class: "agent-log" });
    const runSearch = async () => {
      const q = qbox.value.trim();
      if (!q) { results.replaceChildren(); return; }
      const rows = await ctx.api.file_search(q, 40);
      results.replaceChildren();
      if (!rows.length) { results.append(el("div", { class: "muted", text: "No matches. Try rebuilding the index or different words." })); return; }
      for (const r of rows) {
        results.append(el("div", { class: "search-hit" },
          el("div", { class: "hit-name", text: r.name }),
          el("div", { class: "path", text: r.path }),
          el("div", { class: "hit-snip", text: r.snippet || "" })));
      }
    };
    qbox.addEventListener("keydown", e => { if (e.key === "Enter") runSearch(); });

    root.append(
      el("div", { class: "notice", text:
        "Search your files by meaning, not just exact words — Jarvis builds a local full-text index " +
        "of the folders you choose and ranks results by relevance (with word-stem matching, so " +
        "“running” finds “run”). The index lives on your machine; nothing is uploaded." }),
      group("Search",
        el("div", { style: "display:flex;gap:8px;margin-bottom:12px" },
          qbox, el("button", { class: "btn primary", text: "Search", onclick: runSearch })),
        results),
      group("Indexed folders", folderList, addBtn,
        row("Max file size (KB)", range({ min: 32, max: 4096, step: 32, value: cfg.max_file_kb || 512,
          onchange: v => ctx.api.update_settings("search", { max_file_kb: Math.round(v) }) }),
          "Text files larger than this are skipped.")),
      group("Index",
        el("div", { style: "display:flex;gap:10px;align-items:center" }, rebuildBtn, statusLine)),
      group("Chat with your files",
        row("Answer questions from these files",
          toggle(cfg.answer_from_files === true, async on => {
            await ctx.api.update_settings("search", { answer_from_files: on });
            ctx.toast(on ? "Jarvis will answer from your indexed files" : "Off");
          }),
          "When on, a normal chat pulls the most relevant passages from your indexed files " +
          "and uses them to answer, citing the files. If a chat has a pinned folder, only that " +
          "folder's files are used. Build the index above first.")),
    );
    refreshStatus();
  },
});
