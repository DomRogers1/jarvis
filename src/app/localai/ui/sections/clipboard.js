SettingsRegistry.register({
  id: "clipboard",
  title: "Clipboard history",
  order: 45,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.clipboard || { enabled: true, max_items: 200 };

    const listBox = el("div", {});
    const search = el("input", { type: "search", placeholder: "Search copied text…", style: "flex:1" });
    const renderList = async () => {
      const items = await ctx.api.clipboard_list(search.value.trim());
      listBox.replaceChildren();
      if (!items.length) {
        listBox.append(el("div", { class: "muted", text: "Nothing captured yet. Copy some text, then press Refresh." }));
        return;
      }
      const ul = el("ul", { class: "clip-list" });
      for (const it of items) {
        const when = new Date(it.created_at * 1000).toLocaleString();
        const copy = el("button", { class: "btn ghost small", text: "Copy" });
        copy.onclick = async () => {
          try { await navigator.clipboard.writeText(it.text); } catch {}
          copy.textContent = "Copied"; setTimeout(() => (copy.textContent = "Copy"), 1200);
        };
        ul.append(el("li", {},
          el("div", { class: "clip-body" },
            el("div", { class: "clip-text", text: it.text }),
            el("div", { class: "clip-meta", text: when })),
          copy));
      }
      listBox.append(ul);
    };
    let t;
    search.addEventListener("input", () => { clearTimeout(t); t = setTimeout(renderList, 180); });

    root.append(
      el("div", { class: "notice", text:
        "A local log of text you copy, stored only on this PC so you can find it again. " +
        "Search it here, or ask Jarvis to recall something you copied earlier." }),
      group("Capture",
        row("Enable clipboard capture", toggle(cfg.enabled !== false, async on => {
          await ctx.api.update_settings("clipboard", { enabled: on });
          ctx.toast(on ? "Clipboard capture on" : "Clipboard capture off");
        }), "When on, text you copy anywhere is added to the history below."),
        row("History length", UI.range({ min: 20, max: 2000, step: 20, value: cfg.max_items || 200,
          onchange: v => ctx.api.update_settings("clipboard", { max_items: v }) }),
          "The oldest entries drop off once the history passes this many items.")),
      group("History",
        el("div", { style: "display:flex;gap:8px;margin-bottom:12px" }, search,
          el("button", { class: "btn ghost", text: "Refresh", onclick: renderList }),
          el("button", { class: "btn danger", text: "Clear history",
            onclick: async () => { await ctx.api.clipboard_clear(); renderList(); ctx.toast("Clipboard history cleared"); } })),
        listBox),
    );
    renderList();
  },
});
