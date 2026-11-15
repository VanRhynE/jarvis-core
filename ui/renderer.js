// Draws the layout spec. It knows widget types, not features: a new feature is a new
// panel entry in the spec, not a change here.

import { h, clear } from "/ui/dom.js";
import { WIDGETS, placeholderWidget } from "/ui/widgets.js";

export function profileFor(layout, width) {
  let best = null;
  for (const [name, profile] of Object.entries(layout.profiles || {})) {
    if (profile.min_width <= width && (!best || profile.min_width >= best.min_width)) best = { name, ...profile };
  }
  return best || { name: "compact", min_width: 0, columns: "minmax(0, 1fr)" };
}

const SLOT_NAMES = ["top", "main", "side"];

// For a layout that has not been through the server's checks yet (a preview while editing).
export function normalizeLayout(layout) {
  return {
    ...layout,
    panels: (layout.panels || []).map((p) => ({ ...p, slot: SLOT_NAMES.includes(p.slot) ? p.slot : "main", known: !!WIDGETS[p.type] })),
  };
}

export function renderLayout(root, layout, ctx) {
  clear(root);
  const top = h("div", { class: "area-top" });
  const main = h("div", { class: "area-main" });
  const side = h("div", { class: "area-side" });
  const columns = h("div", { class: "area-columns" }, main, side);
  root.append(top, columns);
  const areas = { top, main, side };
  const panels = [];
  for (const panel of layout.panels) {
    if (panel.hidden) continue;
    const body = h("div", { class: "panel-body" });
    const section = h("section", { class: `panel slot-${panel.slot} type-${panel.type}`, "aria-label": panel.title, dataset: { panel: panel.id } },
      h("h2", {}, panel.title), body);
    const factory = panel.known && WIDGETS[panel.type] ? WIDGETS[panel.type] : placeholderWidget;
    try {
      factory(body, panel, ctx);
    } catch (error) {
      // One broken panel must not take the screen down.
      clear(body);
      body.append(h("div", { class: "placeholder" }, `This panel stopped working (${error && error.message ? error.message : "unknown error"}). The rest of the screen still works.`));
    }
    panels.push({ panel, section });
    areas[panel.slot].append(section);
  }
  return { panels, columns };
}

export function applyProfile(rendered, layout, width, mode) {
  const profile = profileFor(layout, width);
  rendered.columns.style.gridTemplateColumns = profile.columns;
  rendered.columns.dataset.profile = profile.name;
  for (const { panel, section } of rendered.panels) {
    section.hidden = panel.mode === "expert" && mode !== "expert";
  }
  return profile;
}
