SettingsRegistry.register({
  id: "selfupdate",
  title: "Self-Update",
  order: 64,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.selfupdate || {};

    const backupsBox = el("div", { class: "agent-log" });
    const logBox = el("div", { class: "agent-log" });

    const refresh = async () => {
      const s = await ctx.api.selfupdate_status();
      verLine.textContent = "Current version: v" + s.version;
      backupsBox.replaceChildren();
      if (!s.backups.length) { backupsBox.append(el("div", { class: "muted", text: "No backups yet." })); }
      for (const b of s.backups) {
        const when = b.time ? new Date(b.time * 1000).toLocaleString() : b.id;
        backupsBox.append(el("div", { class: "agent-log-row ok" },
          el("span", { class: "alog-tool", text: "v" + b.version }),
          el("span", { class: "alog-args", text: (b.label || "") + (b.exe_saved ? " · exe saved" : " · source only") }),
          el("span", { class: "alog-when", text: when }),
          el("button", { class: "btn ghost small", text: "Restore", onclick: async () => {
            if (restoreArmed !== b.id) { restoreArmed = b.id; ctx.toast("Click Restore again to confirm"); return; }
            restoreArmed = null;
            const r = await ctx.api.selfupdate_restore(b.id);
            ctx.toast(r.ok ? `Restored v${r.version} — restart Jarvis to use it` : ("Restore failed: " + r.error), !r.ok);
            refresh();
          } })));
      }
      const logs = await ctx.api.selfupdate_log();
      logBox.replaceChildren();
      if (!logs.length) { logBox.append(el("div", { class: "muted", text: "No updates recorded." })); }
      for (const l of logs) {
        logBox.append(el("div", { class: "agent-log-row ok" },
          el("span", { class: "alog-tool", text: "v" + l.version }),
          el("span", { class: "alog-status ok", text: l.action }),
          el("span", { class: "alog-args", text: l.detail }),
          el("span", { class: "alog-when", text: new Date(l.created_at * 1000).toLocaleString() })));
      }
    };
    let restoreArmed = null;
    const verLine = el("div", { class: "muted", style: "margin-bottom:8px" });

    const rebuildBtn = el("button", { class: "btn", text: "Rebuild Jarvis now", onclick: async () => {
      rebuildBtn.disabled = true; rebuildBtn.textContent = "Rebuilding… (several minutes)";
      const r = await ctx.api.selfupdate_rebuild();
      if (!r.ok) { rebuildBtn.disabled = false; rebuildBtn.textContent = "Rebuild Jarvis now"; ctx.toast(r.error, true); }
    } });

    root.append(
      el("div", { class: "notice", text:
        "Jarvis can edit and rebuild its own code — but only when you explicitly ask it to. Before any " +
        "self-edit it backs up its source (and the built app) to a timestamped folder and bumps its " +
        "version, so you can always roll back. This panel shows the backups, the change log, and manual " +
        "controls." }),
      group("Self-update",
        row("Allow self-update", toggle(cfg.enabled === true, async on => {
          await ctx.api.update_settings("selfupdate", { enabled: on });
          ctx.toast(on ? "Self-update allowed" : "Self-update off");
        }), "When off, Jarvis will refuse to modify or rebuild itself."),
        verLine),
      group("Manual controls",
        el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" },
          el("button", { class: "btn", text: "Back up now", onclick: async () => { await ctx.api.selfupdate_backup("manual"); ctx.toast("Backup created"); refresh(); } }),
          el("button", { class: "btn ghost", text: "Bump minor (x.Y)", onclick: async () => { const v = await ctx.api.selfupdate_bump("minor"); ctx.toast("Version → v" + v); refresh(); } }),
          el("button", { class: "btn ghost", text: "Bump major (X.0)", onclick: async () => { const v = await ctx.api.selfupdate_bump("major"); ctx.toast("Version → v" + v); refresh(); } }),
          rebuildBtn),
        el("div", { class: "hint", style: "margin-top:6px", text:
          "Rebuilding runs PyInstaller and takes several minutes; the current app keeps running until you relaunch." })),
      group("Backups (roll back)", backupsBox),
      group("Update log", logBox),
    );
    refresh();
  },
});
