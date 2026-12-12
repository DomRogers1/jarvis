SettingsRegistry.register({
  id: "network",
  title: "Privacy & Network",
  order: 30,
  async render(root, ctx) {
    const { el, group, row, toggle } = UI;
    const net = ctx.state.settings.network;

    const fwBox = el("div", { class: "muted", text: "Checking Windows Firewall rules…" });
    const fwRefresh = async () => {
      const st = await ctx.api.firewall_status();
      fwBox.replaceChildren();
      if (!st.available) { fwBox.textContent = "Could not read Windows Firewall rules."; return; }
      for (const [prog, on] of Object.entries(st.programs)) {
        fwBox.append(el("div", {}, el("span", { class: "tag" + (on ? " accent" : ""), text: on ? "blocked" : "not blocked" }), " " + prog));
      }
    };

    root.append(
      el("div", { class: "notice", text:
        "The model server only listens on 127.0.0.1 (this PC), and the app never contacts the internet. " +
        "Chats and settings are stored in " + ctx.state.data_dir + "." }),
      group("Outbound access",
        row("Block all outbound network", toggle(net.block_outbound, async on => {
          await ctx.api.update_settings("network", { block_outbound: on });
          ctx.toast(on ? "Outbound network blocked" : "Outbound network allowed");
          ctx.refresh(false);
        }), "In-app guard: any connection from Jarvis to an address other than this PC is refused.")),
      group("Windows Firewall (optional, system-level)",
        el("div", { class: "notice", text:
          "Adds outbound Block rules for Jarvis.exe and llama-server.exe in Windows Firewall, so the block holds " +
          "even outside the app. Windows will ask for administrator permission." }),
        fwBox,
        el("div", { style: "display:flex;gap:8px;margin-top:10px" },
          el("button", { class: "btn primary", text: "Add firewall rules", onclick: async () => {
            await ctx.api.firewall_apply(true); ctx.toast("Approve the Windows prompt, then press Refresh.");
          } }),
          el("button", { class: "btn", text: "Remove rules", onclick: async () => {
            await ctx.api.firewall_apply(false); ctx.toast("Approve the Windows prompt, then press Refresh.");
          } }),
          el("button", { class: "btn ghost", text: "Refresh", onclick: fwRefresh }))),
    );
    fwRefresh();
  },
});
