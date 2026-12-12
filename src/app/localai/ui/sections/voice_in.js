SettingsRegistry.register({
  id: "voice_in",
  title: "Voice input",
  order: 48,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const v = ctx.state.settings.voice_in || {};
    const devices = await ctx.api.voice_devices();

    const devSel = el("select", {});
    devSel.append(el("option", { value: "", text: "System default microphone" }));
    for (const d of devices) devSel.append(el("option", { value: String(d.index), text: d.name + (d.default ? " (default)" : "") }));
    if (v.device_index != null) devSel.value = String(v.device_index);
    devSel.addEventListener("change", () => ctx.api.update_settings("voice_in", { device_index: devSel.value === "" ? null : parseInt(devSel.value) }));

    const wakeSel = el("select", {});
    for (const w of ["hey_jarvis", "alexa", "hey_mycroft", "hey_rhasspy"]) wakeSel.append(el("option", { value: w, text: w.replace(/_/g, " ") }));
    wakeSel.value = v.wake_word || "hey_jarvis";
    wakeSel.addEventListener("change", () => ctx.api.update_settings("voice_in", { wake_word: wakeSel.value }));

    const modelSel = el("select", {});
    for (const m of ["tiny", "base", "small", "medium"]) modelSel.append(el("option", { value: m, text: m }));
    modelSel.value = v.whisper_model || "base";
    modelSel.addEventListener("change", () => ctx.api.update_settings("voice_in", { whisper_model: modelSel.value }));

    const ptt = el("input", { type: "text", value: v.ptt_hotkey || "f8", style: "width:120px" });
    ptt.addEventListener("change", () => ctx.api.update_settings("voice_in", { ptt_hotkey: ptt.value.trim() }));

    root.append(
      el("div", { class: "notice", text:
        "Speak to Jarvis. Say the wake word (default \"Hey Jarvis\") or hold the push-to-talk key, and your speech is " +
        "transcribed on the GPU with Whisper and sent as a message. Everything runs locally. " +
        "Changing these restarts the listener." }),
      group("Voice input",
        row("Enable voice input", toggle(v.enabled === true, async on => {
          await ctx.api.update_settings("voice_in", { enabled: on });
          ctx.toast(on ? "Voice input on" : "Voice input off");
        }), "Starts the microphone listener. Also toggled by the mic button in the top bar."),
        row("Microphone", devSel)),
      group("Wake word",
        row("Wake-word detection", toggle(v.wake_enabled !== false, on => ctx.api.update_settings("voice_in", { wake_enabled: on })),
          "Listen hands-free and transcribe only after the wake word."),
        row("Wake word", wakeSel, "openWakeWord's built-in phrases. Custom phrases need a separately trained model."),
        row("Barge-in", toggle(v.barge_in !== false, on => ctx.api.update_settings("voice_in", { barge_in: on })),
          "Saying the wake word while Jarvis is speaking interrupts it and listens for your next request.")),
      group("Recognition",
        row("Whisper model", modelSel, "Bigger = more accurate but slower. Changing it downloads that model once (needs internet that one time)."),
        row("Push-to-talk key", ptt, "Hold this key anywhere to talk instead of the wake word. A single key works best (e.g. f8).")),
    );
  },
});
