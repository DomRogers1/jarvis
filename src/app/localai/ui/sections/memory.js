SettingsRegistry.register({
  id: "memory",
  title: "Memory",
  order: 40,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const mem = ctx.state.settings.memory || {};
    const KINDS = ["note", "preference", "fact", "pattern", "error", "security", "correction"];
    const LABEL = {
      note: "note", preference: "preference", fact: "fact", pattern: "workflow",
      error: "pitfall", security: "security", correction: "correction",
    };

    if (!document.getElementById("mem-styles")) {
      const s = el("style", { id: "mem-styles" });
      s.textContent = `
        .mem-list{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:6px}
        .mem-item{display:flex;align-items:center;gap:8px;padding:7px 10px;border:1px solid var(--border,#2a2a2a);border-radius:8px;background:var(--panel,#1b1b1b)}
        .mem-item.pinned{border-color:#b7892b}
        .mem-badge{font-size:11px;font-weight:600;padding:1px 7px;border-radius:10px;white-space:nowrap;text-transform:lowercase}
        .mem-k-note{background:#33373d;color:#cfd6df}
        .mem-k-preference{background:#2b3b55;color:#bcd4ff}
        .mem-k-fact{background:#2d3f33;color:#bfe8c6}
        .mem-k-pattern{background:#3a3356;color:#d6c9ff}
        .mem-k-error{background:#4a3326;color:#ffd0b0}
        .mem-k-security{background:#4a2630;color:#ffc0cc}
        .mem-k-correction{background:#3f3a24;color:#f0e2a8}
        .mem-text{flex:1;min-width:0;overflow-wrap:anywhere}
        .mem-dot{width:8px;height:8px;border-radius:50%;flex:none}
        .mem-dot.hot{background:#e0683a}.mem-dot.warm{background:#c9a53a}.mem-dot.cold{background:#5a5f66}
        .mem-src{font-size:12px;opacity:.7}
        .mem-stats{display:flex;gap:14px;flex-wrap:wrap;font-size:13px;opacity:.85;margin:4px 0 12px}
        .mem-stats b{opacity:1}
      `;
      document.head.append(s);
    }

    const listBox = el("div", {});
    const statsBox = el("div", { class: "mem-stats" });

    const renderStats = async () => {
      const st = await ctx.api.memory_stats();
      statsBox.replaceChildren(
        el("span", {}, el("b", { text: String(st.total) }), document.createTextNode(" active")),
        el("span", { text: `🔥 ${st.hot} hot` }),
        el("span", { text: `• ${st.warm} warm` }),
        el("span", { text: `• ${st.cold} cold` }),
        el("span", { text: `📌 ${st.pinned} pinned` }),
        el("span", { text: `✨ ${st.extracted} learned` }),
        st.archived ? el("span", { class: "muted", text: `${st.archived} archived` }) : el("span", {}),
      );
    };

    const renderList = async () => {
      const items = await ctx.api.memory_list();
      listBox.replaceChildren();
      renderStats();
      if (!items.length) { listBox.append(el("div", { class: "muted", text: "No saved facts yet. Add one below, or let Jarvis learn from a chat." })); return; }
      const ul = el("ul", { class: "mem-list" });
      for (const it of items) {
        const kind = it.kind || "note";
        const badge = el("span", { class: "mem-badge mem-k-" + kind, text: LABEL[kind] || kind });
        const dot = el("span", { class: "mem-dot " + (it.tier || "warm"), title: (it.tier || "warm") + " — used " + (it.hits || 0) + "×" });
        const span = el("span", { class: "mem-text", text: it.text });
        const src = it.source && it.source !== "manual" ? el("span", { class: "mem-src", title: "learned from a chat", text: "✨" }) : el("span", {});
        const pin = el("button", { class: "icon-btn", title: it.pinned ? "Unpin (always sent)" : "Pin — always send to the model", text: it.pinned ? "📌" : "📍" });
        pin.onclick = async () => { await ctx.api.memory_update(it.id, null, null, !it.pinned); renderList(); };
        const edit = el("button", { class: "icon-btn", title: "Edit", text: "✎" });
        const del = el("button", { class: "icon-btn", title: "Delete", text: "🗑" });
        edit.onclick = () => {
          const inp = el("input", { type: "text", value: it.text, style: "flex:1" });
          span.replaceWith(inp); inp.focus(); inp.select();
          let done = false;
          const save = async (keep) => {
            if (done) return; done = true;
            if (keep && inp.value.trim()) await ctx.api.memory_update(it.id, inp.value.trim());
            renderList();
          };
          inp.addEventListener("keydown", e => { if (e.key === "Enter") save(true); if (e.key === "Escape") save(false); });
          inp.addEventListener("blur", () => save(true));
        };
        del.onclick = async () => { await ctx.api.memory_delete(it.id); renderList(); };
        const li = el("li", { class: "mem-item" + (it.pinned ? " pinned" : "") }, badge, dot, span, src, pin, edit, del);
        ul.append(li);
      }
      listBox.append(ul);
    };

    // --- add row (kind + text) ---
    const kindSel = el("select", { style: "flex:none" });
    for (const k of KINDS) kindSel.append(el("option", { value: k, text: LABEL[k] || k }));
    const input = el("input", { type: "text", placeholder: "e.g. Prefers concise answers", style: "flex:1" });
    const add = async () => {
      const t = input.value.trim(); if (!t) return;
      await ctx.api.memory_add(t, kindSel.value, false);
      input.value = ""; renderList();
    };
    input.addEventListener("keydown", e => { if (e.key === "Enter") add(); });

    // --- learn from current chat ---
    const learnBtn = el("button", { class: "btn", text: "✨ Learn from this chat" });
    learnBtn.onclick = async () => {
      const cid = (window.LocalAI && window.LocalAI.currentChatId && window.LocalAI.currentChatId()) || "";
      if (!cid) { ctx.toast("Open a chat first", true); return; }
      learnBtn.disabled = true; learnBtn.textContent = "Reading the chat…";
      try {
        const res = await ctx.api.memory_learn(cid);
        if (!res.ok) ctx.toast(res.error || "Could not learn", true);
        else if (res.added) { ctx.toast(`Saved ${res.added} new ${res.added === 1 ? "memory" : "memories"}`); renderList(); }
        else ctx.toast(res.note || "Nothing new worth saving");
      } finally { learnBtn.disabled = false; learnBtn.textContent = "✨ Learn from this chat"; }
    };

    const maxInput = el("input", { type: "number", min: "1", max: "30", value: String(mem.max_inject ?? 8), style: "width:64px" });
    maxInput.addEventListener("change", async () => {
      let v = parseInt(maxInput.value, 10); if (isNaN(v)) v = 8; v = Math.max(1, Math.min(30, v));
      maxInput.value = String(v);
      await ctx.api.update_settings("memory", { max_inject: v });
    });

    root.append(
      el("div", { class: "notice", text:
        "Jarvis remembers facts across chats. It now gives the model only the memories relevant " +
        "to your current message (not all of them), tracks which get used, and lets stale, unused " +
        "auto-learned ones fade. Everything is stored locally and shown in full below." }),
      group("Memory",
        row("Enable memory", toggle(mem.enabled !== false, async on => {
          await ctx.api.update_settings("memory", { enabled: on });
          ctx.toast(on ? "Memory on" : "Memory off");
        }), "When on, relevant saved facts are added as context to every conversation."),
        row("Send only relevant memories", toggle(mem.retrieve !== false, async on => {
          await ctx.api.update_settings("memory", { retrieve: on });
          ctx.toast(on ? "Retrieval on" : "Sending all memories");
        }), "On: rank by relevance to your message. Off: send every saved fact (the old behaviour)."),
        row("Max memories per message", maxInput, "How many relevant facts to include (pinned ones always go)."),
        statsBox,
        el("div", { style: "display:flex;gap:8px;flex-wrap:wrap" },
          learnBtn,
          el("button", { class: "btn small", text: "Clean up stale", title: "Archive auto-learned facts that were never used and have gone cold",
            onclick: async () => { const r = await ctx.api.memory_decay(); ctx.toast(r.archived ? `Archived ${r.archived} stale` : "Nothing to clean up"); renderList(); } }))),
      group("Saved facts",
        el("div", { style: "display:flex;gap:8px;margin-bottom:12px" },
          kindSel, input, el("button", { class: "btn primary", text: "Add", onclick: add })),
        listBox,
        el("button", { class: "btn danger small", text: "Clear all", style: "margin-top:12px",
          onclick: async () => { if (confirm("Delete every saved memory?")) { await ctx.api.memory_clear(); renderList(); ctx.toast("Memory cleared"); } } })),
    );
    renderList();
  },
});
