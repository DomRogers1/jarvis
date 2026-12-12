SettingsRegistry.register({
  id: "memory",
  title: "Memory",
  order: 40,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const mem = ctx.state.settings.memory || { enabled: true };

    const listBox = el("div", {});
    const renderList = async () => {
      const items = await ctx.api.memory_list();
      listBox.replaceChildren();
      if (!items.length) { listBox.append(el("div", { class: "muted", text: "No saved facts yet." })); return; }
      const ul = el("ul", { class: "folder-list" });
      for (const it of items) {
        const span = el("span", { text: it.text });
        const edit = el("button", { class: "icon-btn", title: "Edit", text: "✎" });
        const del = el("button", { class: "icon-btn", title: "Delete", text: "🗑" });
        edit.onclick = () => {
          const inp = el("input", { type: "text", value: it.text });
          span.replaceWith(inp); inp.focus(); inp.select();
          let done = false;
          const save = async (keep) => {
            if (done) return; done = true;
            if (keep && inp.value.trim()) await ctx.api.memory_update(it.id, inp.value.trim());
            renderList();
          };
          inp.addEventListener("keydown", e => { if (e.key === "Enter") save(true); if (e.key === "Escape") save(false); });
          inp.addEventListener("blur", () => save(true));
        };
        del.onclick = async () => { await ctx.api.memory_delete(it.id); renderList(); };
        ul.append(el("li", {}, span, edit, del));
      }
      listBox.append(ul);
    };

    const input = el("input", { type: "text", placeholder: "e.g. I prefer concise answers", style: "flex:1" });
    const add = async () => { const t = input.value.trim(); if (!t) return; await ctx.api.memory_add(t); input.value = ""; renderList(); };
    input.addEventListener("keydown", e => { if (e.key === "Enter") add(); });

    root.append(
      el("div", { class: "notice", text:
        "Facts you save here are given to the model at the start of every chat, so it remembers them across sessions. " +
        "Everything is stored locally in your data folder and shown in full below — nothing hidden." }),
      group("Memory",
        row("Enable memory", toggle(mem.enabled !== false, async on => {
          await ctx.api.update_settings("memory", { enabled: on });
          ctx.toast(on ? "Memory on" : "Memory off");
        }), "When on, saved facts are added as context to every conversation.")),
      group("Saved facts",
        el("div", { style: "display:flex;gap:8px;margin-bottom:12px" },
          input, el("button", { class: "btn primary", text: "Add", onclick: add })),
        listBox,
        el("button", { class: "btn danger small", text: "Clear all", style: "margin-top:12px",
          onclick: async () => { await ctx.api.memory_clear(); renderList(); ctx.toast("Memory cleared"); } })),
    );
    renderList();
  },
});
