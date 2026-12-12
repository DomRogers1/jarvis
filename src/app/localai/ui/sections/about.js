SettingsRegistry.register({
  id: "about",
  title: "Engine & About",
  order: 90,
  async render(root, ctx) {
    const { el, group, row } = UI;
    const s = ctx.state;
    const log = el("pre", { class: "log", text: "…" });
    root.append(
      group("Engine",
        row("App version", el("span", { text: s.version })),
        row("Engine folder", el("span", { text: s.engine_dir })),
        row("Server", el("span", { text: s.server.state + (s.server.port ? " on 127.0.0.1:" + s.server.port : "") })),
        row("Data folder", el("span", { text: s.data_dir }))),
      group("llama-server log (last 80 lines)", log,
        el("button", { class: "btn small", text: "Refresh log", style: "margin-top:8px",
          onclick: async () => { log.textContent = await ctx.api.server_log() || "(empty)"; } })),
    );
    log.textContent = await ctx.api.server_log() || "(empty)";
  },
});
