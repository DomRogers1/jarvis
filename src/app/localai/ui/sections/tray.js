SettingsRegistry.register({
  id: "tray",
  title: "Tray & HUD",
  order: 60,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.tray || {};
    const save = (v) => ctx.api.update_settings("tray", v);

    const posSel = el("select", {},
      ...[["bottom-right", "Bottom-right"], ["bottom-left", "Bottom-left"],
          ["top-right", "Top-right"], ["top-left", "Top-left"]].map(([v, t]) =>
        el("option", { value: v, text: t, selected: (cfg.hud_position || "bottom-right") === v })));
    posSel.addEventListener("change", () => save({ hud_position: posSel.value }));

    const hotkeyInput = el("input", { type: "text", value: cfg.hotkey || "ctrl+alt+j",
      placeholder: "e.g. ctrl+alt+j", style: "width:160px" });
    hotkeyInput.addEventListener("change", () => save({ hotkey: hotkeyInput.value.trim().toLowerCase() }));

    root.append(
      el("div", { class: "notice", text:
        "Keep Jarvis handy: run it from the system tray, pop up a small always-on-top HUD near the " +
        "tray showing the loaded model and GPU/VRAM with quick toggles, and summon the chat window " +
        "from anywhere with a global hotkey." }),
      group("System tray",
        row("Show tray icon", toggle(cfg.enabled !== false, on => save({ enabled: on })),
          "A Jarvis icon in the notification area with Show, quick-toggles and Quit."),
        row("Minimize to tray", toggle(cfg.minimize_to_tray === true, on => save({ minimize_to_tray: on })),
          "Closing the window hides it to the tray instead of quitting."),
        row("Start on boot", toggle(cfg.start_on_boot === true, on => save({ start_on_boot: on })),
          "Launch Jarvis automatically when you sign in to Windows.")),
      group("HUD widget",
        row("Show HUD", toggle(cfg.hud === true, on => save({ hud: on })),
          "A small always-on-top panel with live model/GPU stats and mic/voice/agent toggles."),
        row("HUD position", posSel)),
      group("Global hotkey",
        row("Summon chat window", hotkeyInput,
          "Press this key combo from any app to bring Jarvis to the front. Use '+' between keys.")),
    );
  },
});
