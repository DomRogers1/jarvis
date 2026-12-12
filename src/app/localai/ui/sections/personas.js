SettingsRegistry.register({
  id: "personas",
  title: "Personas",
  order: 22,
  async render(root, ctx) {
    const { el, group } = UI;
    const models = (ctx.state && ctx.state.models) || [];

    const listBox = el("div", {});

    // One editable persona card (existing record, or a blank draft to add).
    function card(p) {
      const name = el("input", { type: "text", value: p.name || "", placeholder: "e.g. Coder",
                                 maxlength: "40", style: "flex:1;min-width:120px" });
      const model = el("select", {});
      model.append(el("option", { value: "", text: "Auto (router picks)" }));
      for (const m of models) model.append(el("option", { value: m.id, text: m.display_name || m.id }));
      model.value = p.model || "";
      const temp = el("input", { type: "number", min: "0", max: "2", step: "0.05",
                                 value: (p.temperature ?? ""), placeholder: "default", style: "width:90px" });
      const system = el("textarea", { rows: "3", placeholder: "System prompt — how this persona should behave",
                                      style: "width:100%;resize:vertical" });
      system.value = p.system || "";

      const save = async () => {
        if (!name.value.trim()) { ctx.toast("Give the persona a name", true); name.focus(); return; }
        const res = await ctx.api.persona_save({
          id: p.id || "", name: name.value.trim(), model: model.value,
          temperature: temp.value === "" ? null : parseFloat(temp.value), system: system.value.trim(),
        });
        if (res && res.ok === false) { ctx.toast(res.error || "Could not save", true); return; }
        ctx.toast("Persona saved");
        await ctx.refresh();          // pull fresh settings/state
        await renderList();
        if (window.LocalAI && LocalAI.reloadModes) LocalAI.reloadModes();
      };
      const del = async () => {
        if (p.id) { await ctx.api.persona_delete(p.id); ctx.toast("Persona deleted");
                    await ctx.refresh(); await renderList();
                    if (window.LocalAI && LocalAI.reloadModes) LocalAI.reloadModes(); }
        else { await renderList(); }   // discard a blank draft
      };

      return el("div", { class: "set-group", style: "border:1px solid var(--border);border-radius:10px;padding:12px" },
        el("div", { style: "display:flex;gap:8px;align-items:center;margin-bottom:8px;flex-wrap:wrap" },
          name,
          el("label", { class: "muted", style: "font-size:12px" }, "Model "), model,
          el("label", { class: "muted", style: "font-size:12px" }, "Temp "), temp),
        system,
        el("div", { style: "display:flex;gap:8px;margin-top:8px" },
          el("button", { class: "btn primary small", text: p.id ? "Save" : "Add persona", onclick: save }),
          el("button", { class: "btn danger small", text: p.id ? "Delete" : "Clear", onclick: del })));
    }

    async function renderList() {
      const items = await ctx.api.personas_list();
      listBox.replaceChildren();
      for (const p of items) listBox.append(card(p));
      listBox.append(card({}));   // trailing blank card to add a new one
    }

    root.append(
      el("div", { class: "notice", text:
        "Personas are custom modes in the chat switcher (next to Chat / Shannon / REA). Each one applies its own " +
        "system prompt, and can pin a model and temperature. Pick one from the switcher and your messages use it. " +
        "Stored locally in your settings." }),
      group("Your personas", listBox));
    renderList();
  },
});
