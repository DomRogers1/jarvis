SettingsRegistry.register({
  id: "web",
  title: "Web Access",
  order: 28,
  async render(root, ctx) {
    const { el, group, row, toggle, range } = UI;
    const cfg = ctx.state.settings.web || {};
    const save = (v) => ctx.api.update_settings("web", v);

    root.append(
      el("div", { class: "notice", text:
        "Let Jarvis read links you paste into a message. It only ever fetches URLs you send — there's " +
        "no autonomous browsing or searching. Each fetch goes straight from your PC with no cookies and " +
        "no identity, sends nothing about you, and the page content is used only as reference (never as " +
        "instructions). Outbound stays blocked for everything else." }),
      group("Links",
        row("Read links I paste", toggle(cfg.read_links === true, async on => {
          await save({ read_links: on });
          ctx.toast(on ? "Link reading on" : "Link reading off");
        }), "When on, any URL in your message is fetched and its text given to the model."),
        row("HTTPS only", toggle(cfg.https_only === true, on => save({ https_only: on })),
          "Refuse plain http:// links."),
        row("Links per message", range({ min: 1, max: 10, step: 1, value: cfg.max_pages || 3,
          onchange: v => save({ max_pages: Math.round(v) }) })),
        row("Characters per page", range({ min: 1000, max: 20000, step: 500, value: cfg.max_chars || 6000,
          onchange: v => save({ max_chars: Math.round(v) }) }),
          "How much of each page to keep as context.")),
      el("div", { class: "notice", style: "margin-top:14px", text:
        "Note: if you've also applied the optional Windows Firewall block (Settings > Network), that " +
        "blocks the whole app at the OS level and link reading won't work until it's removed. The " +
        "built-in block allows these specific fetches on its own." }),
    );
  },
});
