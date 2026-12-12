SettingsRegistry.register({
  id: "models",
  title: "Models",
  order: 10,
  async render(root, ctx) {
    const { el, group, fmtBytes } = UI;
    const folders = [...(ctx.state.settings.models.scan_folders || [])];

    const saveFolders = async () => {
      await ctx.api.update_settings("models", { scan_folders: folders });
      await ctx.refresh();
    };

    const folderList = el("ul", { class: "folder-list" },
      folders.length ? folders.map((f, i) => el("li", {},
        el("span", { text: f }),
        el("button", { class: "btn ghost small", text: "Remove",
          onclick: () => { folders.splice(i, 1); saveFolders(); } }))) :
        el("li", {}, el("span", { text: "No folders. Add one to find .gguf models." })));

    const addBtn = el("button", { class: "btn", text: "Add folder…", onclick: async () => {
      const f = await ctx.api.pick_folder();
      if (f && !folders.includes(f)) { folders.push(f); saveFolders(); }
    } });
    const scanBtn = el("button", { class: "btn primary", text: "Rescan", onclick: async () => {
      scanBtn.disabled = true; scanBtn.textContent = "Scanning…";
      await ctx.api.scan_models();
      await ctx.refresh();
    } });

    const models = ctx.state.models;
    const loadedId = ctx.state.server.model_id;
    const total = models.reduce((a, m) => a + m.size_bytes, 0);
    const table = el("table", { class: "models" },
      el("thead", {}, el("tr", {}, ["Model", "Size", "Drive", "Tags", "Speed", ""].map(h => el("th", { text: h })))),
      el("tbody", {}, models.length ? models.map(m => {
        const slowDrive = m.drive_kind === "HDD" || m.drive_kind === "USB";
        return el("tr", {},
          el("td", {}, el("div", { text: m.display_name }), el("div", { class: "path", text: m.path })),
          el("td", { text: fmtBytes(m.size_bytes) }),
          el("td", {}, el("div", { text: m.drive }),
            el("span", { class: "tag" + (slowDrive ? " warn" : ""), text: m.drive_kind,
              title: m.drive_name + (slowDrive ? " — slow drive: models load faster from an SSD" : "") })),
          el("td", {}, (m.tags || []).map(t => el("span", { class: "tag accent", text: t }))),
          el("td", { text: m.tok_s ? m.tok_s + " tok/s" : "—", title: "Measured generation speed (used by the router)" }),
          el("td", {}, m.id === loadedId ?
            el("button", { class: "btn small", text: "Unload", onclick: async () => { await ctx.api.unload_model(); ctx.refresh(); } }) :
            el("button", { class: "btn small", text: "Load", onclick: () => { ctx.api.load_model(m.id); ctx.toast("Loading " + m.display_name + "…"); } })));
      }) : el("tr", {}, el("td", { colspan: 6, class: "muted", text: "No .gguf files found in these folders." }))));

    // Idle auto-unload: free the model's RAM/VRAM when nothing is happening.
    const gen = ctx.state.settings.general || {};
    const idleInput = el("input", { type: "number", min: 0, max: 240, step: 1,
      value: (gen.idle_unload_min != null ? gen.idle_unload_min : 10),
      style: "width:80px;padding:6px 8px" });
    idleInput.addEventListener("change", async () => {
      let v = parseInt(idleInput.value, 10); if (isNaN(v) || v < 0) v = 0; if (v > 240) v = 240;
      idleInput.value = v;
      await ctx.api.update_settings("general", { idle_unload_min: v });
      ctx.toast(v ? `Model will unload after ${v} min idle` : "Idle auto-unload off");
    });

    root.append(
      group("Model folders", folderList, el("div", { style: "display:flex;gap:8px" }, addBtn, scanBtn)),
      group("Memory",
        el("div", { class: "hint", style: "margin-bottom:8px", text:
          "Free the loaded model from RAM/VRAM after it sits idle this many minutes (a loaded " +
          "model holds several GB). It reloads automatically on your next message — a few seconds. " +
          "Set 0 to keep it loaded." }),
        el("div", { style: "display:flex;gap:8px;align-items:center" },
          el("label", { for: "idle-unload", text: "Unload after (minutes idle):" }),
          (idleInput.id = "idle-unload", idleInput))),
      group(`Found models (${models.length}, ${fmtBytes(total)})`, table),
    );
  },
});
