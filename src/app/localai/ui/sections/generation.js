SettingsRegistry.register({
  id: "generation",
  title: "Generation",
  order: 20,
  async render(root, ctx) {
    const { el, group, row, range } = UI;
    const models = ctx.state.models;
    if (!models.length) {
      root.append(el("div", { class: "notice", text: "No models found yet. Add a folder under Models first." }));
      return;
    }
    let current = ctx.sectionState.model || ctx.state.server.model_id || models[0].id;
    if (!models.find(m => m.id === current)) current = models[0].id;

    const picker = el("select", {}, models.map(m => el("option", { value: m.id, text: m.display_name })));
    picker.value = current;
    picker.addEventListener("change", () => { ctx.sectionState.model = picker.value; ctx.rerender(); });

    const m = models.find(x => x.id === current);
    const p = m.profile;
    const save = async (vals, note) => {
      await ctx.api.update_profile(current, vals);
      ctx.toast(note || "Saved");
      ctx.refresh(false);
    };
    const reloadNote = "Saved. Applies the next time this model loads.";

    const sys = el("textarea", { placeholder: "Optional instructions sent at the start of every chat with this model" });
    sys.value = p.system_prompt || "";
    sys.addEventListener("change", () => save({ system_prompt: sys.value }));

    const name = el("input", { type: "text", value: p.display_name });
    name.addEventListener("change", () => save({ display_name: name.value.trim() || m.id }));

    const ctxSel = el("select", {}, [...new Set([2048, 4096, 8192, 12288, 16384, 32768, 65536, 131072, p.ctx])].sort((a, b) => a - b).map(n =>
      el("option", { value: n, text: n.toLocaleString() + " tokens" })));
    ctxSel.value = p.ctx;
    ctxSel.addEventListener("change", () => save({ ctx: parseInt(ctxSel.value) }, reloadNote));

    const tagBox = el("div", { style: "display:flex;gap:14px" }, ["coding", "general"].map(t => {
      const cb = el("input", { type: "checkbox" });
      cb.checked = (p.tags || []).includes(t);
      cb.addEventListener("change", () => {
        const tags = new Set(p.tags || []);
        cb.checked ? tags.add(t) : tags.delete(t);
        p.tags = [...tags];
        save({ tags: p.tags });
      });
      return el("label", {}, cb, " " + t);
    }));

    const kv = el("select", {}, ["f16", "q8_0", "q4_0"].map(v => el("option", { value: v, text: v })));
    kv.value = p.kv_cache_type || "f16";
    kv.addEventListener("change", () => save({ kv_cache_type: kv.value }, reloadNote));

    const ngl = el("input", { type: "text", value: String(p.n_gpu_layers) });
    ngl.addEventListener("change", () => save({ n_gpu_layers: ngl.value.trim() || "auto" }, reloadNote));
    const moe = el("input", { type: "text", value: String(p.n_cpu_moe) });
    moe.addEventListener("change", () => save({ n_cpu_moe: moe.value.trim() || "auto" }, reloadNote));
    const extra = el("input", { type: "text", value: p.extra_args || "", placeholder: "e.g. --threads 8" });
    extra.addEventListener("change", () => save({ extra_args: extra.value }, reloadNote));

    root.append(
      group("", row("Model", picker)),
      group("Sampling",
        row("Temperature", range({ min: 0, max: 2, step: 0.05, value: p.temperature, onchange: v => save({ temperature: v }) })),
        row("Top-p", range({ min: 0.05, max: 1, step: 0.01, value: p.top_p, onchange: v => save({ top_p: v }) })),
        row("Context length", ctxSel, "Longer context uses more VRAM. Applies on next load."),
        row("System prompt", sys)),
      group("Model info",
        row("Display name", name),
        row("Router tags", tagBox, "The Auto router sends coding prompts to models tagged 'coding'.")),
      group("Advanced (GPU placement)",
        row("GPU layers", ngl, "'auto' lets llama.cpp fit the model into VRAM automatically. Or a number (999 = all)."),
        row("MoE layers on CPU", moe, "For MoE models: keep the expert weights of this many layers in system RAM. 'auto' = fit automatically."),
        row("KV cache type", kv, "q8_0 halves KV-cache VRAM with little quality loss."),
        row("Extra llama-server args", extra)),
    );
  },
});
