// The command palette (Ctrl+K): type a few words, press Enter. Anything it does not recognise
// can be sent to Jarvis as a request, so it doubles as a quick way to ask.

import { h, clear } from "/ui/dom.js";

export function createPalette(app, { open }) {
  const layer = document.getElementById("overlay-layer");
  let box = null;
  let items = [];
  let index = 0;

  const commands = () => {
    const spec = app.getSpec();
    const s = app.store.settings;
    const list = [
      { label: "Customise the layout", run: () => open("layout") },
      { label: "Edit the theme colours", run: () => open("theme") },
      { label: "Edit the layout as text", run: () => open("advanced") },
      { label: "Show change history and restore", run: () => open("history") },
      {
        label: "Undo my last change", run: async () => {
          const points = (await app.api("/api/history")).points;
          if (points.length) await app.api("/api/history/" + encodeURIComponent(points[0].id) + "/restore", { method: "POST", body: "{}" });
        },
      },
      { label: "Go back to the standard layout", run: () => app.api("/api/layout", { method: "DELETE" }) },
      { label: app.store.safe ? "Leave safe mode" : "Start safe mode (switch off my own layout and themes)", run: () => app.setSafe(!app.store.safe) },
      { label: s.agent ? "Turn agent mode off" : "Turn agent mode on", run: () => app.setSetting("agent", !s.agent) },
      { label: s.ui_mode === "expert" ? "Switch to the simple view" : "Switch to the expert view (tool details)", run: () => app.setSetting("ui_mode", s.ui_mode === "expert" ? "simple" : "expert") },
    ];
    if (s.ui_mode === "expert") {
      list.push({ label: "Try a sample suggestion (shows how the Engineer will propose changes)", run: () => app.api("/api/proposals/sample", { method: "POST", body: "{}" }) });
    }
    list.push({ label: s.ui_adapt === false ? "Turn on adapting to this device" : "Turn off adapting to this device", run: () => app.setSetting("ui_adapt", s.ui_adapt === false) });
    for (const name of ["auto", ...Object.keys(spec.themes).sort()]) {
      list.push({ label: "Use the " + name + " theme", run: () => app.setSetting("ui_theme", name) });
    }
    return list;
  };

  const matches = (query) => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const found = commands().filter((c) => words.every((w) => c.label.toLowerCase().includes(w)));
    if (query.trim()) found.push({ label: "Ask Jarvis: " + query.trim(), run: () => app.send(query.trim()) });
    return found;
  };

  const close = () => { if (box) { box.remove(); box = null; } };

  const draw = (list, query) => {
    items = matches(query.value);
    if (index >= items.length) index = Math.max(0, items.length - 1);
    clear(list);
    items.forEach((item, i) => {
      list.append(h("li", { role: "option", id: "palette-opt-" + i, class: "opt" + (i === index ? " on" : ""), "aria-selected": String(i === index),
        onmousedown: (e) => { e.preventDefault(); run(i); } }, item.label));
    });
    if (!items.length) list.append(h("li", { class: "opt quiet" }, "Nothing matches."));
    query.setAttribute("aria-activedescendant", "palette-opt-" + index);
  };

  const run = async (i) => {
    const item = items[i];
    close();
    if (!item) return;
    try { await item.run(); } catch (e) { console.error(e); }
  };

  const toggle = () => (box ? close() : show());

  const show = () => {
    close();
    index = 0;
    const query = h("input", { type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "palette-list", "aria-label": "Search commands or ask Jarvis", placeholder: "Type a command, or ask Jarvis anything", autocomplete: "off" });
    const list = h("ul", { id: "palette-list", role: "listbox", class: "opts" });
    box = h("div", { class: "palette-backdrop", onmousedown: (e) => { if (e.target === box) close(); } },
      h("div", { class: "palette", role: "dialog", "aria-label": "Commands" }, query, list));
    layer.append(box);
    query.addEventListener("input", () => { index = 0; draw(list, query); });
    query.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { e.preventDefault(); index = Math.min(index + 1, items.length - 1); draw(list, query); }
      else if (e.key === "ArrowUp") { e.preventDefault(); index = Math.max(index - 1, 0); draw(list, query); }
      else if (e.key === "Enter") { e.preventDefault(); run(index); }
      else if (e.key === "Escape") { e.preventDefault(); close(); }
    });
    draw(list, query);
    query.focus();
  };

  return { open: show, toggle, close };
}
