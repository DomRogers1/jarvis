// Appearance settings: pick the app's accent colour. Writes appearance.accent and re-themes
// the whole UI instantly by setting the CSS variables (via window.LocalAI.applyAccent).
SettingsRegistry.register({
  id: "appearance",
  title: "Appearance",
  order: 15,
  async render(root, ctx) {
    const { el, group } = UI;
    const L = window.LocalAI;
    const accents = (L && L.ACCENTS) || {};
    let cur = ((ctx.state.settings.appearance || {}).accent) || "purple";

    const swatches = el("div", { class: "accent-swatches" });
    const mark = key => swatches.querySelectorAll(".accent-sw").forEach(
      b => b.classList.toggle("on", b.dataset.key === key));

    for (const [key, a] of Object.entries(accents)) {
      const b = el("button", { class: "accent-sw" + (key === cur ? " on" : ""), title: a.label });
      b.dataset.key = key;
      b.style.setProperty("--sw", a.c);
      b.addEventListener("click", async () => {
        cur = key;
        if (L) L.applyAccent(key);                 // live, instant
        mark(key);
        ctx.state.settings.appearance = { ...(ctx.state.settings.appearance || {}), accent: key };
        try { await ctx.api.update_settings("appearance", { accent: key }); } catch {}
      });
      swatches.append(b);
    }

    root.append(
      group("Accent colour",
        swatches,
        el("p", { class: "muted", style: "margin-top:10px",
          text: "Re-themes the whole app — reactor, mode tabs, buttons and glows. Applies instantly and is remembered." })));
  },
});
