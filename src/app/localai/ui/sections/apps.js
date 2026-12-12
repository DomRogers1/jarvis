SettingsRegistry.register({
  id: "apps",
  title: "App Linking",
  order: 62,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.apps || {};
    const save = (v) => ctx.api.update_settings("apps", v);

    const statusLine = el("div", { class: "muted", style: "margin-top:6px" });
    const dot = (on, label) => el("span", { class: "link-dot " + (on ? "on" : "off"), title: label });
    const refreshStatus = async () => {
      const s = await ctx.api.apps_status();
      statusLine.replaceChildren(
        dot(s.discord_installed, "Discord"), el("span", { text: "Discord client " + (s.discord_installed ? "detected" : "not found") }),
        el("span", { text: "   " }),
        dot(s.discord_connected, "Rich Presence"), el("span", { text: "Rich Presence " + (s.discord_connected ? "connected" : "off") }));
      renderCustom(s.custom || []);
    };

    // --- Discord ---
    const cidInput = el("input", { type: "text", value: cfg.discord_client_id || "",
      placeholder: "Discord Application ID", style: "width:260px" });
    cidInput.addEventListener("change", () => save({ discord_client_id: cidInput.value.trim() }));

    // --- custom apps ---
    const customBox = el("div", {});
    const renderCustom = (list) => {
      customBox.replaceChildren();
      if (!list.length) { customBox.append(el("div", { class: "muted", text: "No custom apps added." })); return; }
      const ul = el("ul", { class: "folder-list" });
      list.forEach((app, i) => ul.append(el("li", {},
        el("span", {}, el("b", { text: app.name }), el("span", { class: "path", text: "  " + app.path })),
        el("span", {},
          el("button", { class: "btn ghost small", text: "Launch", onclick: () => ctx.api.apps_launch_custom(i) }),
          el("button", { class: "btn ghost small", text: "Remove",
            onclick: async () => { await ctx.api.apps_remove_custom(i); refreshStatus(); } })))));
      customBox.append(ul);
    };
    const nameIn = el("input", { type: "text", placeholder: "App name", style: "width:140px" });
    const pathIn = el("input", { type: "text", placeholder: "Path to .exe", style: "flex:1" });
    const pickBtn = el("button", { class: "btn ghost small", text: "Browse…", onclick: async () => {
      const f = await ctx.api.pick_file(["Programs (*.exe)", "All files (*.*)"]); if (f) pathIn.value = f;
    } });
    const addBtn = el("button", { class: "btn", text: "Add app", onclick: async () => {
      if (await ctx.api.apps_add_custom(nameIn.value, pathIn.value)) { nameIn.value = ""; pathIn.value = ""; refreshStatus(); }
    } });

    root.append(
      el("div", { class: "notice", text:
        "Link Jarvis to other apps on your PC. Only local integrations are used — nothing is sent to " +
        "any company's servers." }),
      group("Enable",
        row("Enable app linking", toggle(cfg.enabled === true, async on => {
          await save({ enabled: on }); ctx.toast(on ? "App linking on" : "App linking off"); refreshStatus();
        }))),
      group("Discord — Rich Presence  (local ✓)",
        el("div", { class: "hint", style: "margin-bottom:8px", text:
          "Shows “Playing Jarvis” on your Discord profile. This talks only to the Discord app already " +
          "running on this PC — no bot and no servers. You need a free Application ID from Discord's " +
          "developer portal (one-time, no bot required); paste it below." }),
        row("Rich Presence", toggle(cfg.discord_rpc === true, async on => {
          await save({ discord_rpc: on }); setTimeout(refreshStatus, 400);
        })),
        row("Application ID", cidInput)),
      group("Medal  (no local integration)",
        el("div", { class: "hint", text:
          "Medal.tv has no official local API for other apps to connect to, so Jarvis can't integrate " +
          "with it directly — clips are still captured by Medal's own hotkeys. Shown here for honesty; " +
          "there's nothing local to link to." })),
      group("Custom apps  (local launch)",
        el("div", { style: "display:flex;gap:8px;margin-bottom:10px;align-items:center" },
          nameIn, pathIn, pickBtn, addBtn),
        customBox),
      group("Status", statusLine),
    );
    refreshStatus();
  },
});
