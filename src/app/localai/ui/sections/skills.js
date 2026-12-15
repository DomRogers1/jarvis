SettingsRegistry.register({
  id: "skills",
  title: "Skills",
  order: 41,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const cfg = ctx.state.settings.skills || {};

    if (!document.getElementById("skill-styles")) {
      const s = el("style", { id: "skill-styles" });
      s.textContent = `
        .sk-list{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:8px}
        .sk-item{border:1px solid var(--border,#2a2a2a);border-radius:8px;background:var(--panel,#1b1b1b);padding:9px 11px}
        .sk-item.off{opacity:.55}
        .sk-head{display:flex;align-items:center;gap:8px}
        .sk-name{font-weight:600;flex:1;min-width:0;overflow-wrap:anywhere}
        .sk-desc{font-size:13px;opacity:.8;margin-top:3px;overflow-wrap:anywhere}
        .sk-meta{font-size:11px;opacity:.6;margin-top:4px}
        .sk-badge{font-size:11px;font-weight:600;padding:1px 7px;border-radius:10px;background:#2b3b55;color:#bcd4ff}
        .sk-badge.example{background:#3f3a24;color:#f0e2a8}
        .sk-badge.imported{background:#2d3f33;color:#bfe8c6}
        .sk-editor input,.sk-editor textarea{width:100%;box-sizing:border-box}
        .sk-editor textarea{min-height:200px;font-family:ui-monospace,Consolas,monospace;font-size:13px;line-height:1.45}
        .sk-preview{font-size:13px;margin-top:8px}
        .sk-preview .hit{padding:2px 0;opacity:.9}
      `;
      document.head.append(s);
    }

    let editingSlug = null;
    const nameIn = el("input", { type: "text", placeholder: "Skill name, e.g. Enumerate an HTB box" });
    const descIn = el("input", { type: "text", placeholder: "One line: when to use this skill" });
    const bodyIn = el("textarea", { placeholder: "The procedure — steps, commands, gotchas. Markdown is fine." });
    const formTitle = el("h3", { text: "New skill" });
    const saveBtn = el("button", { class: "btn primary", text: "Save skill" });
    const cancelBtn = el("button", { class: "btn small", text: "Clear", style: "margin-left:8px" });

    const resetForm = () => {
      editingSlug = null; formTitle.textContent = "New skill";
      nameIn.value = ""; descIn.value = ""; bodyIn.value = ""; saveBtn.textContent = "Save skill";
    };
    const loadForEdit = (sk) => {
      editingSlug = sk.slug; formTitle.textContent = "Editing: " + sk.name;
      nameIn.value = sk.name; descIn.value = sk.description || ""; bodyIn.value = sk.body || "";
      saveBtn.textContent = "Update skill";
      nameIn.scrollIntoView({ behavior: "smooth", block: "center" }); nameIn.focus();
    };
    saveBtn.onclick = async () => {
      const name = nameIn.value.trim(), desc = descIn.value.trim(), body = bodyIn.value.trim();
      if (!name) { ctx.toast("Give the skill a name", true); return; }
      if (!body) { ctx.toast("Give the skill a body", true); return; }
      const res = await ctx.api.skills_save(name, desc, body, editingSlug);
      if (!res.ok) { ctx.toast(res.error || "Could not save", true); return; }
      ctx.toast(editingSlug ? "Skill updated" : "Skill saved"); resetForm(); renderList();
    };
    cancelBtn.onclick = resetForm;

    const listBox = el("div", {});
    const renderList = async () => {
      const items = await ctx.api.skills_list();
      listBox.replaceChildren();
      if (!items.length) { listBox.append(el("div", { class: "muted", text: "No skills yet. Write one below, or import a SKILL.md." })); return; }
      const ul = el("ul", { class: "sk-list" });
      for (const sk of items) {
        const badge = sk.source && sk.source !== "manual"
          ? el("span", { class: "sk-badge " + sk.source, text: sk.source }) : el("span", {});
        const tgl = toggle(sk.enabled, async on => { await ctx.api.skills_set_enabled(sk.slug, on); renderList(); });
        const edit = el("button", { class: "icon-btn", title: "Edit", text: "✎", onclick: () => loadForEdit(sk) });
        const del = el("button", { class: "icon-btn", title: "Delete", text: "🗑",
          onclick: async () => { if (confirm("Delete skill \"" + sk.name + "\"?")) { await ctx.api.skills_delete(sk.slug); if (editingSlug === sk.slug) resetForm(); renderList(); } } });
        const li = el("li", { class: "sk-item" + (sk.enabled ? "" : " off") },
          el("div", { class: "sk-head" }, el("span", { class: "sk-name", text: sk.name }), badge, tgl, edit, del),
          sk.description ? el("div", { class: "sk-desc", text: sk.description }) : el("span", {}),
          el("div", { class: "sk-meta", text: `${sk.chars} chars${sk.has_scripts ? " · has scripts" : ""} · used ${sk.hits || 0}×` }));
        ul.append(li);
      }
      listBox.append(ul);
    };

    // -- "which skills fire?" tester --
    const testIn = el("input", { type: "text", placeholder: "Type a task to see which skills would load…", style: "flex:1" });
    const testOut = el("div", { class: "sk-preview" });
    const runTest = async () => {
      const q = testIn.value.trim(); testOut.replaceChildren();
      if (!q) return;
      const hits = await ctx.api.skills_preview(q);
      if (!hits.length) { testOut.append(el("div", { class: "muted", text: "No skill matches that." })); return; }
      for (const h of hits) testOut.append(el("div", { class: "hit", text: `→ ${h.name}  (score ${h.score})` }));
    };
    testIn.addEventListener("keydown", e => { if (e.key === "Enter") runTest(); });

    // -- crystallization: learn skills from clustered memories --
    const crystalBox = el("div", {});
    const scanBtn = el("button", { class: "btn", text: "✨ Learn skills from memory" });
    const renderProposals = (props) => {
      crystalBox.replaceChildren();
      if (!props.length) return;
      crystalBox.append(el("div", { class: "sk-meta", style: "margin:4px 0 6px",
        text: `${props.length} proposed skill${props.length === 1 ? "" : "s"} — review and keep the good ones:` }));
      for (const p of props) {
        const typeBadge = el("span", { class: "sk-badge" + (p.type === "update" ? "" : " imported"),
          text: p.type === "update" ? "update" : "new" });
        const body = el("pre", { style: "white-space:pre-wrap;font-size:12.5px;margin:6px 0;max-height:220px;overflow:auto;opacity:.9", text: p.body });
        const srcs = el("div", { class: "sk-meta", text: "from " + (p.source_ids || []).length + " memories · score " + p.score + " · coverage " + p.coverage });
        const card = el("li", { class: "sk-item" });
        const accept = el("button", { class: "btn primary small", text: p.type === "update" ? "Replace" : "Keep" });
        const dismiss = el("button", { class: "btn small", text: "Dismiss", style: "margin-left:8px" });
        accept.onclick = async () => {
          const res = await ctx.api.crystallize_accept(p);
          if (res.ok) { ctx.toast("Saved skill: " + p.name); card.remove(); renderList(); }
          else ctx.toast(res.error || "Could not save", true);
        };
        dismiss.onclick = () => card.remove();
        card.append(
          el("div", { class: "sk-head" }, el("span", { class: "sk-name", text: p.name }), typeBadge),
          p.description ? el("div", { class: "sk-desc", text: p.description }) : el("span", {}),
          body, srcs, el("div", {}, accept, dismiss));
        const ul = crystalBox.querySelector("ul") || el("ul", { class: "sk-list" });
        if (!ul.isConnected) crystalBox.append(ul);
        ul.append(card);
      }
    };
    scanBtn.onclick = async () => {
      scanBtn.disabled = true; scanBtn.textContent = "Reading your memories…";
      crystalBox.replaceChildren(el("div", { class: "muted", text: "Clustering memories and synthesising skills — this runs the local model, give it a moment…" }));
      try {
        const res = await ctx.api.crystallize_scan();
        crystalBox.replaceChildren();
        if (!res.ok) { ctx.toast(res.error || "Scan failed", true); return; }
        if (!res.proposals || !res.proposals.length) { crystalBox.append(el("div", { class: "muted", text: res.note || "No new skills found." })); return; }
        renderProposals(res.proposals);
      } finally { scanBtn.disabled = false; scanBtn.textContent = "✨ Learn skills from memory"; }
    };

    const maxIn = el("input", { type: "number", min: "1", max: "8", value: String(cfg.max_inject ?? 3), style: "width:64px" });
    maxIn.addEventListener("change", async () => {
      let v = parseInt(maxIn.value, 10); if (isNaN(v)) v = 3; v = Math.max(1, Math.min(8, v));
      maxIn.value = String(v); await ctx.api.update_settings("skills", { max_inject: v });
    });

    const importRes = async (res) => {
      if (res.cancelled) return;
      if (!res.ok) ctx.toast(res.error || "Nothing imported", true);
      else { ctx.toast(`Imported ${res.added} skill${res.added === 1 ? "" : "s"}`); renderList(); }
    };

    root.append(
      el("div", { class: "notice", text:
        "Skills are reusable procedures — a workflow, a set of commands, a checklist. When your " +
        "message matches one, Jarvis loads it into the model's context automatically (and the PC " +
        "agent follows it). Stored locally as SKILL.md files in your data folder; share by importing/exporting them." }),
      group("Skills",
        row("Enable skills", toggle(cfg.enabled !== false, async on => {
          await ctx.api.update_settings("skills", { enabled: on });
          ctx.toast(on ? "Skills on" : "Skills off");
        }), "When on, relevant skills are added to the model's context automatically."),
        row("Max skills per message", maxIn, "How many matching skills to load at once."),
        el("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin-top:4px" },
          el("button", { class: "btn small", text: "Import file (.md)", onclick: async () => importRes(await ctx.api.skills_import_file()) }),
          el("button", { class: "btn small", text: "Import folder", onclick: async () => importRes(await ctx.api.skills_import()) })),
        el("div", { style: "display:flex;gap:8px;margin-top:12px" },
          testIn, el("button", { class: "btn small", text: "Test", onclick: runTest })),
        testOut),
      group("Learn from memory",
        el("div", { class: "hint", style: "margin-bottom:8px", text:
          "Find repeated patterns across your saved memories and turn them into skills. " +
          "Clusters a few related memories, drafts a skill with the local model, and only " +
          "replaces an existing crystallized skill if the new draft scores higher. You approve each one." }),
        scanBtn, crystalBox),
      group("Your skills", listBox),
      el("div", { class: "set-group sk-editor" }, formTitle,
        el("div", { style: "display:flex;flex-direction:column;gap:8px" },
          nameIn, descIn, bodyIn,
          el("div", {}, saveBtn, cancelBtn))),
    );
    renderList();
  },
});
