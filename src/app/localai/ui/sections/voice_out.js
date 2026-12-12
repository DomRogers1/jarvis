SettingsRegistry.register({
  id: "voice_out",
  title: "Voice output",
  order: 50,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.voice_out || { enabled: false, voice: null, speed: 1.0, final_only: true };
    const voices = await ctx.api.tts_voices();

    const sel = el("select", {});
    if (!voices.length) {
      sel.append(el("option", { value: "", text: "No voices found in voices\\piper\\voices" }));
    } else {
      for (const v of voices) sel.append(el("option", { value: v.id, text: v.name }));
      if (cfg.voice && voices.find(v => v.id === cfg.voice)) sel.value = cfg.voice;
    }
    sel.addEventListener("change", () => ctx.api.update_settings("voice_out", { voice: sel.value }));

    let curSpeed = cfg.speed || 1.0;
    const speed = UI.range({ min: 0.5, max: 2.0, step: 0.1, value: curSpeed,
      onchange: v => { curSpeed = v; ctx.api.update_settings("voice_out", { speed: v }); } });

    root.append(
      el("div", { class: "notice", text:
        "Jarvis reads its answers aloud with Piper, a local text-to-speech engine that runs on the CPU, " +
        "so it never competes with the model for GPU memory. Only the final answer is spoken — never the model's thinking." }),
      group("Voice output",
        row("Enable voice output", toggle(cfg.enabled === true, async on => {
          await ctx.api.update_settings("voice_out", { enabled: on });
          ctx.toast(on ? "Voice output on — replies will be spoken" : "Voice output off");
        }), "When on, each reply is spoken aloud once it finishes generating."),
        row("Voice", sel),
        row("Preview", el("div", { style: "display:flex;gap:8px" },
          el("button", { class: "btn", text: "▶ Preview", onclick: () => ctx.api.tts_preview(sel.value, curSpeed) }),
          el("button", { class: "btn ghost", text: "Stop", onclick: () => ctx.api.tts_stop() })),
          "Hear the selected voice and speed before choosing."),
        row("Speed", speed, "Lower is slower, higher is faster."),
        row("Answer only", toggle(cfg.final_only !== false, async on => {
          await ctx.api.update_settings("voice_out", { final_only: on });
        }), "Speak only the final answer, never the model's reasoning/thinking tokens.")),
    );
  },
});
