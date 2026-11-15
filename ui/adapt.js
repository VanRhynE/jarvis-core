// Automatic adaptation to the device. Deliberately small and predictable: it changes spacing,
// text size and motion, and never moves panels (the layout only changes when you or an approved
// suggestion change it). Turn it off with the "Adapt to this device" setting.

export function capabilities(win = window) {
  const media = (query) => !!(win.matchMedia && win.matchMedia(query).matches);
  return {
    width: win.innerWidth,
    height: win.innerHeight,
    touch: media("(pointer: coarse)"),
    reducedMotion: media("(prefers-reduced-motion: reduce)"),
    memoryGb: win.navigator.deviceMemory || null,
    cores: win.navigator.hardwareConcurrency || null,
  };
}

export function planAdaptation(caps) {
  const notes = [];
  let density = 1, scale = 1, motion = "full";
  if (caps.touch) { density = 1.15; scale = 1.05; notes.push("more room between things for touch"); }
  if (caps.width >= 1900) { scale = Math.max(scale, 1.1); notes.push("larger text for a very large screen"); }
  if (caps.reducedMotion) { motion = "reduced"; notes.push("less motion, because your system asks for it"); }
  else if ((caps.memoryGb && caps.memoryGb <= 2) || (caps.cores && caps.cores <= 2)) { motion = "reduced"; notes.push("less motion, for a slower computer"); }
  return { density, scale, motion, notes };
}

// Applies the plan on top of the current theme. With adaptation off, the theme alone decides.
export function applyAdaptation(enabled, themeTokens, caps = capabilities()) {
  const root = document.documentElement;
  const plan = enabled ? planAdaptation(caps) : { density: 1, scale: 1, motion: "full", notes: [] };
  const base = parseFloat((themeTokens && themeTokens["--density"]) || "1");
  const themeDensity = Number.isFinite(base) && base > 0 ? base : 1;
  root.style.setProperty("--density", String(Math.round(themeDensity * plan.density * 100) / 100));
  root.style.setProperty("--scale", String(plan.scale));
  root.dataset.motion = plan.motion;
  return plan;
}
