// First-run setup: a few cards, then three generated screens to choose from.
// The screen only sends answers, a shuffle number and what to keep. The layouts are made by the service,
// so nothing here can put a layout on the screen that the service has not checked.

import { h, clear } from "/ui/dom.js";

const HEX = /^#[0-9a-fA-F]{6}$/;
const STEP_TITLES = ["interests", "work", "mood", "busy"];

export function createOnboarding(app) {
  const layer = document.getElementById("overlay-layer");
  let root = null;

  const close = () => { if (root) { root.remove(); root = null; } };

  async function open(info) {
    if (root) return;
    try { info = info || await app.api("/api/onboarding"); } catch (e) { return; }
    const answers = {
      interests: [...((info.answers && info.answers.interests) || [])],
      extra: [...((info.answers && info.answers.extra) || [])],
      work: [...((info.answers && info.answers.work) || [])],
      mood: (info.answers && info.answers.mood) || "",
      busy: (info.answers && info.answers.busy) || "balanced",
    };
    const state = { step: 0, seed: 0, locks: { theme: null, style: null, modules: [] }, busy: false, message: "" };
    root = h("div", { class: "setup", role: "dialog", "aria-modal": "true", "aria-label": "Set up Jarvis" });
    layer.append(root);

    const skip = async () => { try { await app.api("/api/onboarding/skip", { method: "POST", body: "{}" }); } catch (e) { /* closing anyway */ } close(); };
    const stepsTotal = info.cards.length + 2;      // welcome, the cards, the previews

    const frame = (...children) => {
      clear(root);
      root.append(h("div", { class: "setup-inner" }, ...children));
      const first = root.querySelector("button");
      if (first) first.focus();
    };
    const progress = () => h("div", { class: "setup-progress quiet", "aria-live": "polite" }, `Step ${state.step + 1} of ${stepsTotal}`);

    function welcome() {
      frame(
        progress(),
        h("h1", {}, "Let's make this yours"),
        h("p", { class: "setup-lead" }, "Answer a few quick questions and Jarvis builds three screens around you. Pick one, keep the parts you like, and shuffle the rest. You can change everything later."),
        h("div", { class: "setup-actions" },
          h("button", { class: "btn primary", type: "button", onclick: () => { state.step = 1; render(); } }, "Start"),
          h("button", { class: "btn", type: "button", onclick: skip }, "Skip for now")),
      );
    }

    function chips(card) {
      const list = h("div", { class: "chips", role: "group", "aria-label": card.title });
      const single = card.kind === "single";
      const key = card.id;
      const selected = () => (single ? [answers[key]] : answers[key]);
      const paint = () => {
        for (const button of list.querySelectorAll("button")) {
          button.setAttribute("aria-pressed", selected().includes(button.dataset.value) ? "true" : "false");
        }
      };
      for (const option of card.options) {
        list.append(h("button", {
          class: "chip", type: "button", dataset: { value: option.value }, "aria-pressed": "false",
          onclick: () => {
            if (single) answers[key] = answers[key] === option.value && key === "mood" ? "" : option.value;
            else if (answers[key].includes(option.value)) answers[key] = answers[key].filter((v) => v !== option.value);
            else if (answers[key].length < card.max) answers[key].push(option.value);
            paint();
          },
        }, option.label));
      }
      paint();
      return list;
    }

    function extraBox() {
      const wrap = h("div", { class: "setup-extra" });
      const tags = h("div", { class: "chips" });
      const input = h("input", { type: "text", maxlength: "40", placeholder: "Anything else? Type it and press Enter", "aria-label": "Another interest" });
      const paint = () => {
        clear(tags);
        for (const text of answers.extra) {
          tags.append(h("button", { class: "chip", type: "button", "aria-pressed": "true", title: "Remove",
            onclick: () => { answers.extra = answers.extra.filter((t) => t !== text); paint(); } }, text));
        }
      };
      input.addEventListener("keydown", (event) => {
        if (event.key !== "Enter") return;
        event.preventDefault();
        const text = input.value.replace(/[<>]/g, " ").trim().toLowerCase();
        if (text.length >= 2 && !answers.extra.includes(text) && answers.extra.length < 5) answers.extra.push(text);
        input.value = "";
        paint();
      });
      wrap.append(input, tags);
      paint();
      return wrap;
    }

    function card() {
      const card = info.cards[state.step - 1];
      frame(
        progress(),
        h("h1", {}, card.title),
        h("p", { class: "setup-lead" }, card.help),
        chips(card),
        card.extra ? extraBox() : null,
        h("div", { class: "setup-actions" },
          h("button", { class: "btn", type: "button", onclick: () => { state.step -= 1; render(); } }, "Back"),
          h("button", { class: "btn primary", type: "button", onclick: next }, state.step === info.cards.length ? "Show me" : "Next"),
          h("button", { class: "btn quiet-btn", type: "button", onclick: skip }, "Skip for now")),
      );
    }

    async function next() {
      if (state.step < info.cards.length) { state.step += 1; render(); return; }
      try {
        await app.api("/api/onboarding/answers", { method: "POST", body: JSON.stringify(answers) });
      } catch (e) { state.message = "I could not save your answers: " + e.message; }
      state.step = info.cards.length + 1;
      state.seed = 0;
      render();
    }

    // ----- previews -----
    function wire(preview) {
      const box = h("div", { class: `wire wire-${preview.style}`, "aria-hidden": "true" });
      const sw = preview.swatch;
      const set = (name, value) => { if (HEX.test(value)) box.style.setProperty(name, value); };
      set("--w-bg", sw.bg); set("--w-panel", sw.panel); set("--w-accent", sw.accent); set("--w-fg", sw.fg);
      const visible = preview.wire.filter((p) => !p.hidden);
      const top = visible.filter((p) => p.slot === "top");
      const main = visible.filter((p) => p.slot === "main");
      const side = visible.filter((p) => p.slot === "side");
      if (top.length) box.append(h("div", { class: "wire-top" }));
      box.append(h("div", { class: "wire-cols" },
        h("div", { class: "wire-main" }, main.map((p) => h("div", { class: "wire-block grow" }, h("span", {}, p.title)))),
        h("div", { class: "wire-side" }, side.map((p) => h("div", { class: "wire-block" + (p.type === "module" ? " mod" : "") }, h("span", {}, p.title))))));
      return box;
    }

    async function loadPreviews() {
      state.busy = true; render();
      try {
        const data = await app.api("/api/onboarding/previews", { method: "POST", body: JSON.stringify({ seed: state.seed, locks: state.locks }) });
        state.previews = data;
        state.locks = { theme: data.locks.theme, style: data.locks.style, modules: data.locks.modules };
        state.message = "";
      } catch (e) { state.message = "I could not make the previews: " + e.message; }
      state.busy = false; render();
    }

    function toggleLock(kind, value) {
      if (kind === "module") {
        const list = state.locks.modules;
        state.locks.modules = list.includes(value) ? list.filter((f) => f !== value) : [...list, value];
      } else {
        state.locks[kind] = state.locks[kind] === value ? null : value;
      }
      loadPreviews();
    }

    async function use(index) {
      state.busy = true; state.message = "Setting up. You may be asked to approve some modules.";
      render();
      try {
        await app.api("/api/onboarding/apply", { method: "POST", body: JSON.stringify({ seed: state.seed, locks: state.locks, index }) });
        close();
      } catch (e) { state.busy = false; state.message = e.message; render(); }
    }

    function previews() {
      const data = state.previews;
      const grid = h("div", { class: "setup-previews" });
      if (data) {
        for (const preview of data.previews) {
          const themeKept = state.locks.theme === preview.theme;
          const styleKept = state.locks.style === preview.style;
          grid.append(h("article", { class: "setup-preview" },
            h("h2", {}, preview.name),
            wire(preview),
            h("div", { class: "keep-row" },
              h("button", { class: "chip", type: "button", "aria-pressed": themeKept ? "true" : "false", disabled: state.busy,
                onclick: () => toggleLock("theme", preview.theme) }, "Keep this look"),
              h("button", { class: "chip", type: "button", "aria-pressed": styleKept ? "true" : "false", disabled: state.busy,
                onclick: () => toggleLock("style", preview.style) }, "Keep this arrangement")),
            preview.modules.length
              ? h("ul", { class: "setup-mods" }, preview.modules.map((m) => h("li", {},
                  h("div", {}, h("strong", {}, m.title), m.needs_approval ? h("span", { class: "quiet" }, " (asks first)") : null),
                  h("div", { class: "quiet small" }, m.reason),
                  h("button", { class: "chip", type: "button", "aria-pressed": state.locks.modules.includes(m.family) ? "true" : "false",
                    disabled: state.busy, onclick: () => toggleLock("module", m.family) }, "Keep"))))
              : h("p", { class: "quiet small" }, "No panels to add yet."),
            h("button", { class: "btn primary", type: "button", disabled: state.busy, onclick: () => use(preview.index) }, "Use this one")));
        }
      }
      frame(
        progress(),
        h("h1", {}, "Pick the one that feels right"),
        h("p", { class: "setup-lead" }, "Keep what you like, then shuffle the rest. Nothing changes until you choose one."),
        data && data.unmatched ? h("p", { class: "quiet small" }, "Nothing matches your interests yet, so these differ in look and layout. Jarvis will suggest panels as it learns what you like.") : null,
        state.busy && !data ? h("p", { class: "quiet" }, "Making your screens...") : grid,
        h("div", { class: "setup-message", role: "status" }, state.message),
        h("div", { class: "setup-actions" },
          h("button", { class: "btn", type: "button", disabled: state.busy, onclick: () => { state.step -= 1; state.previews = null; render(); } }, "Back"),
          h("button", { class: "btn", type: "button", disabled: state.busy, onclick: () => { state.seed += 1; loadPreviews(); } }, "Shuffle the rest"),
          h("button", { class: "btn quiet-btn", type: "button", disabled: state.busy, onclick: skip }, "Skip for now")),
      );
    }

    function render() {
      if (!root) return;
      if (state.step === 0) welcome();
      else if (state.step <= info.cards.length) card();
      else { if (!state.previews && !state.busy) { loadPreviews(); return; } previews(); }
    }
    render();
  }

  return { open, close };
}
