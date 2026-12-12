SettingsRegistry.register({
  id: "assistant",
  title: "Assistant",
  order: 12,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const a = ctx.state.settings.assistant || {};
    const vi = ctx.state.settings.voice_in || {};
    const health = a.health || {};
    const save = v => ctx.api.update_settings("assistant", v);
    const inputStyle = "padding:7px;border-radius:8px;background:var(--bg,#0e0f13);color:inherit;border:1px solid #333";

    const txt = (val, onchange, ph) => {
      const i = el("input", { type: "text", value: val || "", style: inputStyle + ";min-width:150px" });
      if (ph) i.placeholder = ph;
      i.addEventListener("change", () => onchange(i.value.trim()));
      return i;
    };
    const num = (val, onchange, min, max) => {
      const i = el("input", { type: "number", value: (val != null ? val : ""), style: inputStyle + ";width:90px" });
      if (min != null) i.min = min;
      if (max != null) i.max = max;
      i.addEventListener("change", () => onchange(i.value));
      return i;
    };

    // --- Persona ---
    const nameI = txt(a.name || "Jarvis", v => save({ name: v || "Jarvis" }));
    const addrI = txt(a.address || "", v => save({ address: v }), "e.g. Sir");
    const personaT = el("textarea", { rows: 3,
      style: "width:100%;padding:8px;border-radius:8px;background:var(--bg,#0e0f13);color:inherit;border:1px solid #333",
      placeholder: "Leave blank to use the built-in JARVIS-style persona." });
    personaT.value = a.persona_text || "";
    personaT.addEventListener("change", () => save({ persona_text: personaT.value }));

    // --- Reminders ---
    const remWrap = el("div", { style: "margin-top:8px" });
    const drawReminders = async () => {
      let list = [];
      try { list = await ctx.api.reminder_list(); } catch (e) { /* ignore */ }
      if (!list.length) { remWrap.replaceChildren(el("div", { class: "muted", text: "No reminders set." })); return; }
      remWrap.replaceChildren(...list.map(r => el("div",
        { style: "display:flex;gap:8px;align-items:center;padding:5px 0;border-bottom:1px solid #222" },
        el("div", { style: "flex:1" }, el("div", { text: r.text }), el("div", { class: "hint", text: r.when })),
        el("button", { class: "btn ghost small", text: "Remove",
          onclick: async () => { await ctx.api.reminder_remove(r.id); drawReminders(); } }))));
    };
    const remText = txt("", () => {}, "Remind me to…");
    const remWhen = txt("", () => {}, "in 20 min / at 8am / every weekday 8:30");
    const addBtn = el("button", { class: "btn primary", text: "Add", onclick: async () => {
      const t = remText.value.trim(), w = remWhen.value.trim();
      if (!t || !w) { ctx.toast("Enter what to remind you, and when", true); return; }
      const r = await ctx.api.reminder_add(t, w);
      if (r && r.ok) { remText.value = ""; remWhen.value = ""; ctx.toast("Reminder set — " + (r.when || "")); drawReminders(); }
      else ctx.toast((r && r.error) || "Couldn't read that time", true);
    } });

    // --- Briefing ---
    const briefTime = txt(a.briefing_time || "", v => save({ briefing_time: v }), "HH:MM (blank = off)");
    const briefOut = el("div", { class: "hint", style: "margin-top:8px;white-space:pre-wrap" });
    const briefBtn = el("button", { class: "btn", text: "Brief me now", style: "margin-top:4px",
      onclick: async () => { const r = await ctx.api.briefing_now(true); briefOut.textContent = (r && r.text) || ""; } });

    // --- Health ---
    const healthOut = el("div", { class: "hint", style: "margin-top:8px" });
    const refreshHealth = async () => {
      try {
        const h = await ctx.api.assistant_health();
        const bits = [];
        if (h.gpu_temp != null) bits.push(`GPU ${h.gpu_temp}°C / ${h.gpu_util}%`);
        if (h.vram_total) bits.push(`VRAM ${h.vram_used}/${h.vram_total} MB`);
        if (h.ram_pct != null) bits.push(`RAM ${h.ram_pct}%`);
        if (h.disk_free_gb != null) bits.push(`${h.disk_free_gb} GB free on C`);
        healthOut.textContent = bits.length ? ("Now: " + bits.join("  ·  ")) : "";
      } catch (e) { /* ignore */ }
    };

    root.append(
      el("div", { class: "notice", text:
        "JARVIS-style touches, all on your PC: a persona and spoken greeting, reminders and timers, " +
        "a status briefing, and spoken alerts if the GPU runs hot or memory/disk run low." }),
      group("Persona",
        row("JARVIS personality", toggle(a.persona_enabled !== false, on => save({ persona_enabled: on })),
          "Gives replies a calm, concise, lightly witty butler tone."),
        row("Assistant name", nameI, "What it calls itself."),
        row("Address you as", addrI, "Optional — e.g. \"Sir\" or your name. Blank to skip."),
        row("Spoken greeting on launch", toggle(a.greet_on_start !== false, on => save({ greet_on_start: on })),
          "Says hello with a quick status when Jarvis starts (needs Voice output on)."),
        el("div", { class: "hint", style: "margin-top:6px", text: "Custom persona (advanced) — overrides the wording above:" }),
        personaT),
      group("Voice conversation",
        row("Continuous conversation", toggle(vi.continuous === true, on => ctx.api.update_settings("voice_in", { continuous: on })),
          "After replying to a voice message it listens again for your follow-up, no wake word needed. (Needs Voice input on.)")),
      group("Reminders & timers",
        row("New reminder", el("div", { style: "display:flex;gap:8px;flex-wrap:wrap;flex:1" }, remText, remWhen, addBtn),
          "Try “in 20 minutes”, “at 8am”, “tomorrow 9am”, or “every weekday at 8:30”. " +
          "You can also just say or type “remind me …” in chat."),
        remWrap),
      group("Status briefing",
        row("Daily briefing time", briefTime, "Speaks a short status at this time each day. Blank turns it off."),
        briefBtn, briefOut),
      group("System health alerts",
        row("Alert me to problems", toggle(a.health_alerts === true, on => save({ health_alerts: on })),
          "Toast (and optionally speak) when the GPU runs hot or memory/disk run low."),
        row("Speak the alerts", toggle(a.health_speak !== false, on => save({ health_speak: on })),
          "Read health alerts aloud (needs Voice output on)."),
        row("GPU temp warning (°C)", num(health.gpu_temp_c != null ? health.gpu_temp_c : 85,
          v => save({ health: { gpu_temp_c: parseInt(v, 10) || 85 } }), 50, 110)),
        row("System RAM warning (%)", num(health.ram_pct != null ? health.ram_pct : 92,
          v => save({ health: { ram_pct: parseInt(v, 10) || 92 } }), 50, 99)),
        row("Low disk warning (GB free)", num(health.disk_free_gb != null ? health.disk_free_gb : 10,
          v => save({ health: { disk_free_gb: parseInt(v, 10) || 10 } }), 1, 500)),
        healthOut));

    drawReminders();
    refreshHealth();
  },
});
