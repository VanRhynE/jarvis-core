// The Customise window and the fixed controls that open it. These controls are drawn here,
// not from the spec, so a layout that hides everything can never lock you out of fixing it.
//
// Four tabs: Layout (move, rename, hide panels), Theme (colours and sizes, live preview),
// Advanced (the layout as text, for people who want to edit it by hand) and History (a restore
// point is saved before every change). Nothing here touches the approval card or the alerts.

import { h, clear } from "/ui/dom.js";
import { createPalette } from "/ui/palette.js";

const WIDGET_CHOICES = [
  ["chat", "Conversation"], ["evidence", "How I answered"], ["status", "Status"],
  ["face", "Face"], ["settings", "Settings"], ["text", "Note"],
];
const SLOT_CHOICES = [["top", "Top bar"], ["main", "Main column"], ["side", "Side column"]];
const SHOW_CHOICES = [["always", "Always"], ["expert", "Expert view only"], ["hidden", "Hidden"]];

const TOKEN_LABELS = {
  "--bg": "Background", "--panel": "Surfaces", "--panel-edge": "Lines", "--fg": "Text", "--fg-quiet": "Quiet text",
  "--accent": "Accent", "--accent-fg": "Text on accent", "--good": "Good", "--warn": "Warning", "--bad": "Problem",
  "--user-bubble": "Your messages", "--font": "Font", "--radius": "Roundness", "--density": "Spacing",
};
const HINTS = { "--font": "A font name, for example Georgia, serif", "--radius": "For example 14px", "--density": "1 is normal; 0.8 is tighter" };
const HISTORY_WORDS = { layout: "Layout changed", theme: "Theme changed", reset: "Reset to the standard layout", before: "Before a restore" };

const clone = (value) => JSON.parse(JSON.stringify(value));
const isColour = (value) => /^#[0-9a-fA-F]{6}$/.test(value);

export function createChrome(app) {
  const chrome = document.getElementById("chrome");
  const layer = document.getElementById("overlay-layer");
  let drawer = null;
  let tab = "layout";
  let draft = null;          // the layout being edited
  let themeDraft = null;     // {name, base, tokens}
  let dirty = false;

  // ---------- the always-there controls ----------
  const refresh = () => {
    clear(chrome);
    if (app.store.safe) chrome.append(h("span", { class: "safe-chip" }, "Safe mode: your changes are switched off"));
    chrome.append(
      h("button", { type: "button", class: "chrome-btn", onclick: () => openPalette(), title: "Search commands (Ctrl+K)" }, "Commands"),
      h("button", { type: "button", class: "chrome-btn", onclick: () => open("layout"), title: "Change how Jarvis looks" }, "Customise"),
    );
  };

  const palette = createPalette(app, { open: (name) => open(name) });
  const openPalette = () => palette.open();
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); palette.toggle(); }
  });

  // ---------- the window ----------
  const close = async (discard = true) => {
    if (!drawer) return;
    drawer.remove();
    drawer = null;
    if (discard && dirty) app.endPreview();
    dirty = false;
    draft = null;
    themeDraft = null;
  };

  async function open(name) {
    tab = name;
    if (drawer) drawer.remove();
    const spec = app.getSpec();
    if (!draft) draft = clone(spec.layout);
    drawer = h("aside", { class: "drawer", role: "dialog", "aria-label": "Customise Jarvis" });
    drawer.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
    layer.append(drawer);
    await render();
    const first = drawer.querySelector("select, input, button.tab");
    if (first) first.focus();
  }

  async function render() {
    if (!drawer) return;
    clear(drawer);
    const tabs = [["layout", "Layout"], ["theme", "Theme"], ["advanced", "Advanced"], ["history", "History"]];
    drawer.append(
      h("div", { class: "drawer-head" },
        h("h2", {}, "Customise"),
        h("button", { type: "button", class: "ghost", onclick: () => close(), "aria-label": "Close" }, "Close")),
      h("div", { class: "tabs", role: "tablist" }, tabs.map(([id, label]) =>
        h("button", { type: "button", role: "tab", class: "tab" + (tab === id ? " on" : ""), "aria-selected": String(tab === id),
          onclick: () => { tab = id; render(); } }, label))));
    const body = h("div", { class: "drawer-body" });
    drawer.append(body);
    if (app.store.safe) {
      body.append(
        h("p", {}, "Safe mode is on, so your own layout and themes are switched off and the standard screen is shown. Leave safe mode to change them."),
        h("button", { type: "button", class: "btn primary", onclick: async () => { await app.setSafe(false); close(false); } }, "Leave safe mode"));
      if (tab === "history") await historyTab(body);
      return;
    }
    if (tab === "layout") layoutTab(body);
    else if (tab === "theme") themeTab(body);
    else if (tab === "advanced") advancedTab(body);
    else await historyTab(body);
  }

  const message = (body) => {
    const el = h("div", { class: "drawer-msg", role: "status" });
    body.append(el);
    return (text, bad) => { el.textContent = text; el.className = "drawer-msg" + (bad ? " bad" : ""); };
  };

  const preview = () => { dirty = true; app.previewLayout(draft); };

  // ---------- layout ----------
  function layoutTab(body) {
    const say = message(body);
    const adapting = app.adaptation().notes;
    body.append(h("p", { class: "quiet" }, "Changes show straight away. Nothing is kept until you press Save."),
      h("p", { class: "quiet" }, adapting.length ? "Adapting to this device: " + adapting.join("; ") + "." : "This device needs no automatic adjustments."));
    const list = h("div", { class: "rows" });
    body.append(list);

    const showOf = (p) => (p.hidden ? "hidden" : p.mode === "expert" ? "expert" : "always");
    const redraw = () => {
      clear(list);
      draft.panels.forEach((p, i) => {
        const title = h("input", { type: "text", value: p.title, maxlength: "60", "aria-label": "Panel name" });
        title.addEventListener("change", () => { p.title = title.value.trim() || p.id; preview(); });
        const slot = h("select", { "aria-label": "Where " + p.title + " sits" }, SLOT_CHOICES.map(([v, l]) => h("option", { value: v }, l)));
        slot.value = p.slot;
        slot.addEventListener("change", () => { p.slot = slot.value; preview(); });
        const show = h("select", { "aria-label": "When " + p.title + " is shown" }, SHOW_CHOICES.map(([v, l]) => h("option", { value: v }, l)));
        show.value = showOf(p);
        show.addEventListener("change", () => {
          delete p.hidden; delete p.mode;
          if (show.value === "hidden") p.hidden = true;
          if (show.value === "expert") p.mode = "expert";
          preview();
        });
        const move = (d) => () => { const j = i + d; if (j < 0 || j >= draft.panels.length) return; [draft.panels[i], draft.panels[j]] = [draft.panels[j], draft.panels[i]]; preview(); redraw(); };
        const extra = p.type === "text"
          ? (() => { const t = h("input", { type: "text", value: (p.options && p.options.text) || "", placeholder: "What the note says", "aria-label": "Note text", maxlength: "300" });
              t.addEventListener("change", () => { p.options = { text: t.value }; preview(); }); return t; })()
          : null;
        list.append(h("div", { class: "row-card" },
          h("div", { class: "row-top" }, title, h("span", { class: "quiet" }, (WIDGET_CHOICES.find(([v]) => v === p.type) || [0, p.type])[1].toLowerCase())),
          h("div", { class: "row-controls" }, slot, show,
            h("span", { class: "movers" },
              h("button", { type: "button", class: "ghost", onclick: move(-1), "aria-label": "Move " + p.title + " up", disabled: i === 0 }, "Up"),
              h("button", { type: "button", class: "ghost", onclick: move(1), "aria-label": "Move " + p.title + " down", disabled: i === draft.panels.length - 1 }, "Down"),
              h("button", { type: "button", class: "ghost danger", onclick: () => { draft.panels.splice(i, 1); preview(); redraw(); }, "aria-label": "Remove " + p.title }, "Remove"))),
          extra));
      });
    };
    redraw();

    const kind = h("select", { "aria-label": "Kind of panel to add" }, WIDGET_CHOICES.map(([v, l]) => h("option", { value: v }, l)));
    body.append(h("div", { class: "add-row" }, kind,
      h("button", { type: "button", class: "btn", onclick: () => {
        const type = kind.value;
        let n = 1; const ids = new Set(draft.panels.map((p) => p.id));
        while (ids.has(type + (n > 1 ? "-" + n : ""))) n++;
        const label = WIDGET_CHOICES.find(([v]) => v === type)[1];
        draft.panels.push({ id: type + (n > 1 ? "-" + n : ""), type, title: label, slot: type === "status" ? "top" : "side", ...(type === "text" ? { options: { text: "" } } : {}) });
        preview(); redraw();
      } }, "Add panel")));

    body.append(h("div", { class: "actions" },
      h("button", { type: "button", class: "btn primary", onclick: async () => {
        try {
          const r = await app.api("/api/layout", { method: "PUT", body: JSON.stringify({ layout: draft }) });
          dirty = false; say(r.message + (r.notes && r.notes.length ? " " + r.notes.join(" ") : ""));
        } catch (e) { say(e.message, true); }
      } }, "Save layout"),
      h("button", { type: "button", class: "btn", onclick: () => { draft = clone(app.getSpec().layout); dirty = false; app.endPreview(); render(); } }, "Discard changes"),
      h("button", { type: "button", class: "btn", onclick: async () => {
        try { const r = await app.api("/api/layout", { method: "DELETE" }); dirty = false; await app.reloadSpec(); draft = clone(app.getSpec().layout); await render(); say(r.message); }
        catch (e) { say(e.message, true); }
      } }, "Back to the standard layout")));
  }

  // ---------- theme ----------
  function themeTab(body) {
    const say = message(body);
    const spec = app.getSpec();
    const names = Object.keys(spec.themes);
    if (!themeDraft) startTheme(app.store.settings.ui_theme === "auto" || !spec.themes[app.store.settings.ui_theme] ? "dark" : app.store.settings.ui_theme);

    const pick = h("select", { "aria-label": "Theme to start from" }, names.map((n) =>
      h("option", { value: n }, n + (spec.user.themes.includes(n) ? " (yours)" : ""))));
    pick.value = themeDraft.base;
    pick.addEventListener("change", () => { startTheme(pick.value); render(); });
    body.append(h("label", { class: "field" }, "Start from", pick));

    const nameInput = h("input", { type: "text", value: themeDraft.name, maxlength: "40", "aria-label": "Theme name", placeholder: "my-theme" });
    nameInput.addEventListener("input", () => { themeDraft.name = nameInput.value.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "-"); });
    body.append(h("label", { class: "field" }, "Name", nameInput));

    const grid = h("div", { class: "tokens" });
    for (const [token, value] of Object.entries(themeDraft.tokens)) {
      const label = TOKEN_LABELS[token] || token;
      const text = h("input", { type: "text", value, "aria-label": label, maxlength: "120", placeholder: HINTS[token] || "" });
      const set = (v) => { themeDraft.tokens[token] = v; dirty = true; app.previewTheme({ [token]: v }); };
      text.addEventListener("input", () => { set(text.value); if (colour) colour.value = isColour(text.value) ? text.value : colour.value; });
      let colour = null;
      if (isColour(value)) {
        colour = h("input", { type: "color", value, "aria-label": label + " colour" });
        colour.addEventListener("input", () => { text.value = colour.value; set(colour.value); });
      }
      grid.append(h("div", { class: "token" }, h("span", {}, label), colour, text));
    }
    body.append(grid);

    body.append(h("div", { class: "actions" },
      h("button", { type: "button", class: "btn primary", onclick: async () => {
        if (!themeDraft.name) { say("Give the theme a name first.", true); return; }
        try {
          const r = await app.api("/api/theme/" + encodeURIComponent(themeDraft.name), { method: "PUT", body: JSON.stringify({ tokens: themeDraft.tokens }) });
          dirty = false;
          await app.setSetting("ui_theme", themeDraft.name);
          say(r.message + " It is now your theme." + (r.notes && r.notes.length ? " " + r.notes.join(" ") : ""));
        } catch (e) { say(e.message, true); }
      } }, "Save and use this theme"),
      h("button", { type: "button", class: "btn", onclick: () => { themeDraft = null; app.applyTheme(); render(); } }, "Discard changes"),
      spec.user.themes.includes(themeDraft.base)
        ? h("button", { type: "button", class: "btn", onclick: async () => {
            try { await app.api("/api/theme/" + encodeURIComponent(themeDraft.base), { method: "DELETE" }); dirty = false; await app.reloadSpec(); themeDraft = null; await render(); } catch (e) { say(e.message, true); }
          } }, "Delete this theme") : null));
  }

  function startTheme(base) {
    const spec = app.getSpec();
    const tokens = clone(spec.themes[base] || spec.themes.dark);
    const yours = spec.user.themes.includes(base);
    themeDraft = { base, name: yours ? base : "my-" + base, tokens };
    app.previewTheme(tokens);
  }

  // ---------- advanced ----------
  function advancedTab(body) {
    const say = message(body);
    body.append(h("p", { class: "quiet" }, "The layout as text. Panels have an id, a type, a title, a slot (top, main or side) and optionally mode: \"expert\" or hidden: true. A layout without a visible conversation is refused."));
    const area = h("textarea", { class: "code", rows: "16", spellcheck: "false", "aria-label": "Layout as JSON" });
    area.value = JSON.stringify(draft, null, 2);
    body.append(area);
    const parse = () => { try { return JSON.parse(area.value); } catch (e) { say("That is not valid JSON: " + e.message, true); return null; } };
    body.append(h("div", { class: "actions" },
      h("button", { type: "button", class: "btn", onclick: async () => {
        const data = parse(); if (!data) return;
        try {
          const r = await app.api("/api/layout/check", { method: "POST", body: JSON.stringify({ layout: data }) });
          say(r.ok ? "This layout is fine." + (r.notes.length ? " " + r.notes.join(" ") : "") : r.errors.join(" "), !r.ok);
        } catch (e) { say(e.message, true); }
      } }, "Check"),
      h("button", { type: "button", class: "btn", onclick: () => { const data = parse(); if (!data || !Array.isArray(data.panels)) { say("The layout needs a list called panels.", true); return; } draft = data; preview(); say("Showing it now. Press Save to keep it."); } }, "Preview"),
      h("button", { type: "button", class: "btn primary", onclick: async () => {
        const data = parse(); if (!data) return;
        try { const r = await app.api("/api/layout", { method: "PUT", body: JSON.stringify({ layout: data }) }); dirty = false; draft = null; say(r.message); }
        catch (e) { say(e.message, true); }
      } }, "Save")));
  }

  // ---------- history ----------
  async function historyTab(body) {
    const say = message(body);
    body.append(h("p", { class: "quiet" }, "A restore point is saved before every change, so any change can be undone."));
    let points = [];
    try { points = (await app.api("/api/history")).points; } catch (e) { say(e.message, true); }
    if (!points.length) body.append(h("div", { class: "placeholder" }, "Nothing has been changed yet."));
    for (const p of points) {
      body.append(h("div", { class: "history-row" },
        h("span", {}, h("strong", {}, "Before: " + (HISTORY_WORDS[p.label] || p.label)), " ", h("span", { class: "quiet" }, p.time)),
        h("button", { type: "button", class: "btn", onclick: async () => {
          try { const r = await app.api("/api/history/" + encodeURIComponent(p.id) + "/restore", { method: "POST", body: "{}" }); dirty = false; await app.reloadSpec(); draft = clone(app.getSpec().layout); themeDraft = null; say(r.message + " The screen has been updated."); }
          catch (e) { say(e.message, true); }
        } }, "Restore")));
    }
  }

  // ---------- suggested changes (from the Engineer, later) ----------
  const stack = h("div", { class: "proposals", "aria-live": "polite" });
  layer.append(stack);
  const cards = {};
  app.on("ui.proposal", (event) => {
    const d = event.data;
    if (cards[d.id]) return;
    let previewing = false;
    const what = [d.layout ? "changes the layout" : null, d.theme ? "adds the theme \u201c" + d.theme.name + "\u201d" : null].filter(Boolean).join(" and ");
    const answer = async (approved) => {
      try { await app.api("/api/proposals/" + encodeURIComponent(d.id) + "/answer", { method: "POST", body: JSON.stringify({ approved }) }); }
      catch (e) { note.textContent = e.message; }
    };
    const toggle = h("button", { type: "button", class: "btn", onclick: () => {
      previewing = !previewing;
      if (previewing) { if (d.layout) app.previewLayout(d.layout); if (d.theme) app.previewTheme(d.theme.tokens); toggle.textContent = "Stop preview"; }
      else { app.endPreview(); toggle.textContent = "Preview"; }
    } }, "Preview");
    const note = h("div", { class: "drawer-msg bad", role: "status" });
    const card = h("div", { class: "proposal", role: "group", "aria-label": "Suggested change" },
      h("strong", {}, d.title), h("p", {}, d.why), h("div", { class: "what" }, "This " + what + "."),
      h("div", { class: "actions" }, h("button", { type: "button", class: "btn primary", onclick: () => answer(true) }, "Apply"), toggle,
        h("button", { type: "button", class: "btn", onclick: () => answer(false) }, "Not now")), note);
    cards[d.id] = { card, previewing: () => previewing };
    stack.append(card);
  });
  app.on("ui.proposal.resolved", (event) => {
    const entry = cards[event.data.id];
    if (!entry) return;
    entry.card.remove();
    delete cards[event.data.id];
    if (entry.previewing()) app.endPreview();
    if (event.data.approved && event.data.use_theme) app.setSetting("ui_theme", event.data.use_theme);
  });

  refresh();
  return { refresh, open };
}
