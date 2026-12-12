/* Settings sections registry + small DOM helpers.

   To add a Settings tab (e.g. Voice, Agent tools, Auto-update):
     1. create ui/sections/<name>.js
     2. call SettingsRegistry.register({ id, title, order, render(container, ctx) })
     3. add a <script> tag for it in index.html
   Store its values with ctx.api.update_settings("<section id>", {...}); the backend
   keeps any section/key it doesn't know about, so no backend change is needed
   for simple settings. ctx = { api, state, refresh(), toast(msg, isError) }.
*/
window.SettingsRegistry = (() => {
  const sections = [];
  return {
    register(def) {
      if (!def || !def.id || !def.title || typeof def.render !== "function") {
        throw new Error("Settings section needs id, title and render()");
      }
      const i = sections.findIndex(s => s.id === def.id);
      if (i >= 0) sections.splice(i, 1);
      sections.push(def);
      sections.sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
    },
    list: () => sections.slice(),
  };
})();

window.UI = {
  el(tag, attrs = {}, ...children) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
      else if (k === "text") e.textContent = v;
      else if (v === true) e.setAttribute(k, "");
      else e.setAttribute(k, v);
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      e.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return e;
  },
  group(title, ...children) {
    return UI.el("div", { class: "set-group" }, title ? UI.el("h3", { text: title }) : null, ...children);
  },
  row(label, control, hint) {
    const id = "f" + Math.random().toString(36).slice(2, 8);
    if (control && control.tagName && !control.id) control.id = id;
    return UI.el("div", { class: "set-row" },
      UI.el("label", { for: control.id || id, text: label }), control,
      hint ? UI.el("div", { class: "hint", text: hint }) : null);
  },
  toggle(checked, onchange) {
    const input = UI.el("input", { type: "checkbox" });
    input.checked = !!checked;
    input.addEventListener("change", () => onchange(input.checked));
    return UI.el("label", { class: "switch" }, input, UI.el("span"));
  },
  range({ min, max, step, value, onchange }) {
    const r = UI.el("input", { type: "range", min, max, step, value });
    const n = UI.el("input", { type: "number", min, max, step, value });
    r.addEventListener("input", () => { n.value = r.value; });
    r.addEventListener("change", () => onchange(parseFloat(r.value)));
    n.addEventListener("change", () => { r.value = n.value; onchange(parseFloat(n.value)); });
    return UI.el("div", { class: "range-wrap" }, r, n);
  },
  fmtBytes(b) {
    if (!b) return "0 B";
    const u = ["B", "KB", "MB", "GB", "TB"];
    const i = Math.min(u.length - 1, Math.floor(Math.log(b) / Math.log(1024)));
    return (b / 1024 ** i).toFixed(i >= 3 ? 1 : 0) + " " + u[i];
  },
};
