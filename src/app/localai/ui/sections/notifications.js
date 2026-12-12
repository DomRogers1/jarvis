SettingsRegistry.register({
  id: "notifications",
  title: "Notifications",
  order: 61,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.notifications ||
      { enabled: false, only_when_unfocused: true, done: true, input: true, error: true };
    const save = v => ctx.api.update_settings("notifications", v);

    root.append(
      el("div", { class: "notice", text:
        "Native Windows notifications when a task finishes, needs your approval, or errors. " +
        "These stay fully on your PC — nothing is sent off the device. Uses a rich toast when " +
        "available, otherwise the tray icon's notification balloon." }),
      group("Notifications",
        row("Enable notifications", toggle(cfg.enabled === true, async on => {
          await save({ enabled: on });
          ctx.toast(on ? "Notifications on" : "Notifications off");
        }), "Master switch for the alerts below."),
        row("Only when Jarvis isn't in front", toggle(cfg.only_when_unfocused !== false,
          on => save({ only_when_unfocused: on })),
          "Skip the toast when the Jarvis window is already the active window — you'd see it anyway.")),
      group("Alert me when",
        row("A reply or task finishes", toggle(cfg.done !== false, on => save({ done: on })),
          "A chat reply or an agent task completes."),
        row("The agent needs approval", toggle(cfg.input !== false, on => save({ input: on })),
          "The PC Agent is paused waiting for you to allow or decline an action."),
        row("Something errors", toggle(cfg.error !== false, on => save({ error: on })),
          "A reply or agent task stops with an error.")),
    );
  },
});
