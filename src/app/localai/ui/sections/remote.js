SettingsRegistry.register({
  id: "remote",
  title: "Remote (phone)",
  order: 31,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;

    const panel = el("div");
    const draw = (s) => {
      const items = [];

      // Connection / reachability status
      if (!s.running) {
        items.push(el("div", { class: "muted", text: "Remote access is off." }));
      } else {
        const dotColor = s.connected ? "#39d98a" : "#8b90a0";
        items.push(el("div", { class: "notice" },
          el("span", { class: "tag" + (s.tailscale_up ? " accent" : ""),
                       text: s.tailscale_up ? ("Tailscale up · " + s.tailscale_ip) : "Tailscale not detected" }),
          el("div", { style: "margin-top:8px" },
            el("span", { style: `display:inline-block;width:9px;height:9px;border-radius:50%;background:${dotColor};margin-right:6px` }),
            s.connected ? "A phone is connected." : "No phone connected right now.")));

        if (s.bind === "tailscale" && !s.tailscale_up) {
          items.push(el("div", { class: "notice", text:
            "Tailscale isn't running yet, so Jarvis is only reachable on this PC (127.0.0.1). " +
            "Install Tailscale and sign in on BOTH this PC and your phone, then press Refresh — " +
            "the link below will switch to your private 100.x address that works over cellular." }));
        }

        // The link to open on the phone
        const link = el("input", { type: "text", readonly: true, value: s.url || "",
          style: "width:100%;font-family:monospace;font-size:12px;padding:8px;background:var(--bg,#0e0f13);color:inherit;border:1px solid #333;border-radius:8px" });

        // QR of the link — scan with the phone camera instead of typing it.
        const qrWrap = el("div", { style: "margin:4px 0 12px;text-align:center" });
        (async () => {
          try {
            const q = await ctx.api.remote_qr();
            if (q && q.ok && q.svg) {
              const card = el("div", { style: "display:inline-block;background:#fff;padding:12px;border-radius:12px" });
              card.innerHTML = q.svg;
              const svg = card.querySelector("svg");
              if (svg) { svg.removeAttribute("width"); svg.removeAttribute("height");
                         svg.style.width = "208px"; svg.style.height = "208px"; svg.style.display = "block"; }
              qrWrap.replaceChildren(card,
                el("div", { class: "hint", style: "margin-top:6px", text: "Scan with your phone camera" }));
            }
          } catch (e) { /* no QR if remote is off */ }
        })();

        items.push(group("Open this on your phone",
          qrWrap,
          link,
          el("div", { class: "hint", text:
            "Open this exact link in your phone's browser (it carries the access token). " +
            "Keep it private — anyone with it can message Jarvis and approve its actions." }),
          el("div", { style: "display:flex;gap:8px;margin-top:10px;flex-wrap:wrap" },
            el("button", { class: "btn primary", text: "Copy link", onclick: () => {
              link.select(); link.setSelectionRange(0, 99999);
              try { document.execCommand("copy"); ctx.toast("Link copied"); }
              catch (e) { ctx.toast("Select the link and copy it", true); }
            } }),
            el("button", { class: "btn", text: "Refresh", onclick: refresh }),
            el("button", { class: "btn ghost", text: "New token (revoke old link)", onclick: async () => {
              draw(await ctx.api.remote_rotate_token()); ctx.toast("Token rotated — old links no longer work");
            } }))));
      }

      // How the phone reaches this PC
      const sel = el("select", { style: "padding:7px;border-radius:8px;background:var(--bg,#0e0f13);color:inherit;border:1px solid #333" },
        el("option", { value: "tailscale", text: "Tailscale private VPN (recommended)" }),
        el("option", { value: "localhost", text: "This PC only (127.0.0.1)" }),
        el("option", { value: "lan", text: "Home Wi-Fi / LAN (0.0.0.0)" }));
      sel.value = s.bind || "tailscale";
      sel.addEventListener("change", async () => { draw(await ctx.api.remote_set_bind(sel.value)); });

      panel.replaceChildren(
        group("Reachability", row("How your phone connects", sel,
          "Tailscale keeps Jarvis off the public internet. LAN works only on your home network. " +
          "This PC only is for testing on the machine itself.")),
        ...items);
    };

    const refresh = async () => { draw(await ctx.api.remote_status()); };

    // "Test connection" — one tap tells you exactly what (if anything) is missing.
    const diagWrap = el("div");
    const runDiag = async () => {
      diagWrap.replaceChildren(el("div", { class: "muted", text: "Testing…" }));
      let r;
      try { r = await ctx.api.remote_diagnose(); }
      catch (e) { diagWrap.replaceChildren(el("div", { class: "muted", text: "Test failed to run." })); return; }
      const rows = (r.checks || []).map(c => {
        const txt = [el("div", { text: c.label })];
        if (c.detail) txt.push(el("div", { class: "hint", text: c.detail }));
        return el("div", { style: "display:flex;gap:8px;align-items:flex-start;padding:3px 0" },
          el("span", { style: `color:${c.ok ? "#39d98a" : "#ff8a80"};font-weight:700;width:16px;flex:none`,
                       text: c.ok ? "✓" : "✗" }),
          el("div", {}, ...txt));
      });
      diagWrap.replaceChildren(
        el("div", { class: "notice", style: `border-color:${r.ok ? "#2e7d52" : "#6b4e1a"}`,
          text: r.ok ? "All core checks passed — your phone should be able to connect."
                     : "Some checks need attention (see below)." }),
        ...rows);
    };

    const st0 = await ctx.api.remote_status();

    root.append(
      el("div", { class: "notice", text:
        "See what Jarvis is doing and message it from your phone, while the model stays on this PC. " +
        "The agent's actions still ask for approval — and you can approve them from the phone. " +
        "The connection is token-protected and (over Tailscale) never exposed to the public internet." }),
      group("Remote access",
        row("Enable remote access", toggle(st0.running, async on => {
          const st = await ctx.api.remote_set_enabled(on);
          ctx.toast(on ? "Remote access on" : "Remote access off");
          draw(st);
        }), "Starts a small local server so your phone can reach Jarvis."),
        row("Keep this PC awake while on", toggle(st0.keep_awake !== false, async on => {
          await ctx.api.remote_set_keepawake(on);
          ctx.toast(on ? "PC will stay awake while remote is on" : "PC may sleep normally");
        }), "Stops Windows sleeping so your phone can always reach Jarvis. The screen can still turn off.")),
      group("Test connection",
        el("div", { class: "hint", text:
          "Checks Tailscale, the server and the token, and tells you what to fix if your phone can't connect." }),
        el("button", { class: "btn", text: "Test connection", onclick: runDiag, style: "margin:6px 0 10px" }),
        diagWrap),
      panel);

    await refresh();
  },
});
