SettingsRegistry.register({
  id: "vision",
  title: "Vision",
  order: 52,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.vision || {};
    const models = ctx.state.models || [];
    const save = (v) => ctx.api.update_settings("vision", v);

    const projTag = (m) =>
      (m.profile && m.profile.mmproj) ? "  (projector set)" :
      (m.mmproj_detected ? "  (projector found)" : "  (no projector — can't see images)");
    const modelSel = el("select", {},
      el("option", { value: "", text: "— choose a model —" }),
      ...models.map(m => el("option", {
        value: m.id, text: m.display_name + projTag(m),
        selected: cfg.model_id === m.id })));
    modelSel.addEventListener("change", () => { save({ model_id: modelSel.value || null }); renderMmproj(); });

    const modeSel = el("select", {},
      ...[["full", "Full screen"], ["window", "Active window"]].map(([v, t]) =>
        el("option", { value: v, text: t, selected: (cfg.capture_mode || "full") === v })));
    modeSel.addEventListener("change", () => save({ capture_mode: modeSel.value }));

    const hotkeyInput = el("input", { type: "text", value: cfg.hotkey || "ctrl+alt+s", style: "width:160px" });
    hotkeyInput.addEventListener("change", () => save({ hotkey: hotkeyInput.value.trim().toLowerCase() }));

    // mmproj path for the selected model
    const mmprojWrap = el("div", {});
    const renderMmproj = () => {
      mmprojWrap.replaceChildren();
      const mid = modelSel.value;
      if (!mid) return;
      const m = models.find(x => x.id === mid);
      const cur = (m && m.profile && m.profile.mmproj) || "";
      const detected = (m && m.mmproj_detected) || "";
      const inp = el("input", { type: "text", value: cur, placeholder: detected ? "(auto-detected — leave blank to use it)" : "path to mmproj .gguf", style: "flex:1" });
      const browse = el("button", { class: "btn ghost small", text: "Browse…", onclick: async () => {
        const f = await ctx.api.pick_file(["GGUF projector (*.gguf)", "All files (*.*)"]); if (f) { inp.value = f; }
      } });
      const savep = el("button", { class: "btn small", text: "Save", onclick: async () => {
        await ctx.api.update_profile(mid, { mmproj: inp.value.trim() });
        ctx.toast("Projector path saved"); await ctx.refresh();
      } });
      mmprojWrap.append(
        el("div", { class: "hint", style: "margin-bottom:6px", text: detected
          ? ("Auto-detected projector next to this model: " + detected + " — it will be used automatically. "
             + "Set a path only to override it.")
          : "Point this at the model's multimodal projector file (mmproj-*.gguf). Without it the model can't see images." }),
        el("div", { style: "display:flex;gap:8px" }, inp, browse, savep));
    };

    const testOut = el("span", { class: "muted" });
    const testBtn = el("button", { class: "btn", text: "Test capture", onclick: async () => {
      const cap = await ctx.api.vision_capture(modeSel.value);
      testOut.textContent = cap ? `Captured ${cap.width}×${cap.height} (${Math.round(cap.bytes / 1024)} KB)` : "Capture failed";
    } });

    root.append(
      el("div", { class: "notice", text:
        "Let Jarvis see your screen: capture the whole screen or the active window and ask a " +
        "multimodal model about it — all local. This needs a vision-capable GGUF model plus its " +
        "mmproj projector file (your current text models can't see images). Pick the model and its " +
        "projector below." }),
      group("Vision",
        row("Enable vision", toggle(cfg.enabled === true, async on => {
          await save({ enabled: on }); ctx.toast(on ? "Vision on" : "Vision off"); await ctx.refresh();
        }), "Adds a 📷 button to the chat box and enables the capture hotkey."),
        row("Capture", modeSel),
        row("Capture hotkey", hotkeyInput, "Press from any app to screenshot and ask about it."),
        row("Vision model", modelSel),
        mmprojWrap),
      group("Test", el("div", { style: "display:flex;gap:10px;align-items:center" }, testBtn, testOut)),
    );
    renderMmproj();
  },
});
