// Starts the screen: loads the spec, draws the layout, connects to the event stream, and
// owns the two protected layers (the approval card and the alert banner). Those two are
// drawn here, in code, and are not part of the spec, so no spec file can hide, restyle or
// answer them.

import { h, clear } from "/ui/dom.js";
import { applyProfile, normalizeLayout, renderLayout } from "/ui/renderer.js";
import { applyAdaptation, capabilities, planAdaptation } from "/ui/adapt.js";
import { createChrome } from "/ui/customise.js";
import { createOnboarding } from "/ui/onboarding.js";

// ---------- token and calls ----------
const params = new URLSearchParams(location.search);
if (params.get("token")) {
  try { sessionStorage.setItem("jarvis-token", params.get("token")); } catch (e) { /* private window: keep it in memory */ }
  window.__token = params.get("token");
  history.replaceState(null, "", location.pathname);   // keep the token out of the address bar and history
}
const TOKEN = (() => { try { return sessionStorage.getItem("jarvis-token") || window.__token || ""; } catch (e) { return window.__token || ""; } })();

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "X-Jarvis-Token": TOKEN, "Content-Type": "application/json" } });
  if (!response.ok) {
    let message = `${response.status}`;
    try { message = (await response.json()).message || message; } catch (e) { /* not JSON */ }
    throw new Error(message);
  }
  return response.json();
}

// ---------- store and listeners ----------
const store = {
  name: "Jarvis", state: "idle", connection: "connecting",
  settings: { agent: false, ui_theme: "auto", ui_mode: "simple", ui_adapt: true }, settingsSchema: [], themes: {}, lastSeq: 0,
  events: [], safe: false, userThemes: [], userLayout: false,
};
// Two sets of listeners: the screen's own (they live as long as the page) and the panels' (thrown away and
// rebuilt whenever the layout is redrawn, then fed the recent events again so no panel starts empty).
const appListeners = {};
let widgetListeners = {};
const on = (type, fn) => { (appListeners[type] ||= []).push(fn); };
const widgetOn = (type, fn) => { (widgetListeners[type] ||= []).push(fn); };
const emitTo = (set, type, event) => { for (const fn of set[type] || []) { try { fn(event); } catch (e) { console.error(e); } } };
const emit = (type, event) => { emitTo(appListeners, type, event); emitTo(widgetListeners, type, event); };
const EVENT_MEMORY = 500;

let socket = null;
const connected = () => socket !== null && socket.readyState === WebSocket.OPEN;
const send = (text) => socket && socket.send(JSON.stringify({ type: "message", text }));

async function setSetting(key, value) {
  try {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ key, value }) });
  } catch (error) {
    emit("notice", { type: "notice", data: { text: `I could not change that setting (${error.message}).` } });
  }
}

const ctx = { store, on: widgetOn, send, setSetting, connected, api };

// ---------- themes ----------
function applyTheme() {
  const choice = store.settings.ui_theme;
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const name = choice === "auto" ? (dark ? "dark" : "light") : choice;
  const tokens = store.themes[name] || store.themes.dark || {};
  for (const [token, value] of Object.entries(tokens)) document.documentElement.style.setProperty(token, value);
  document.documentElement.dataset.theme = name;
  applyAdaptation(store.settings.ui_adapt !== false, tokens);
  emit("theme", { type: "theme", data: { name } });
}

// ---------- protected layer: approvals ----------
const approvalLayer = document.getElementById("approval-layer");

function showApproval(event) {
  const d = event.data;
  clear(approvalLayer);
  const typed = !!d.typed_only;
  const input = typed ? h("input", { type: "text", "aria-label": "Type confirm to approve", placeholder: "Type confirm", autocomplete: "off" }) : null;
  const yes = h("button", { class: "yes", type: "button" }, "Yes, do it");
  const no = h("button", { class: "no", type: "button" }, "No");
  yes.disabled = typed;
  if (input) input.addEventListener("input", () => { yes.disabled = input.value.trim().toLowerCase() !== "confirm"; });
  const answer = (approved) => {
    if (socket) socket.send(JSON.stringify({ type: "approval.answer", seq: event.seq, approved, confirm_text: input ? input.value : "" }));
  };
  yes.addEventListener("click", () => answer(true));
  no.addEventListener("click", () => answer(false));
  const card = h("div", { class: "approval", role: "alertdialog", "aria-modal": "true", "aria-labelledby": "approval-title", "aria-describedby": "approval-text" },
    h("h2", { id: "approval-title" }, "Jarvis needs your approval"),
    h("p", { id: "approval-text" }, d.question || `Do you want me to ${d.action}?`),
    typed ? h("p", {}, "This one needs you to type the word confirm.") : null,
    input,
    h("div", { class: "row" }, no, yes));
  card.addEventListener("keydown", (e) => { if (e.key === "Escape") answer(false); });
  approvalLayer.append(card);
  (input || no).focus();
}

on("approval.requested", showApproval);
on("approval.resolved", () => clear(approvalLayer));

// ---------- protected layer: alerts ----------
const alertLayer = document.getElementById("alert-layer");
on("alert", (event) => {
  const d = event.data;
  const level = ["info", "warning", "critical"].includes(d.level) ? d.level : "critical";
  const banner = h("div", { class: "alert " + level },
    h("span", {}, [d.title, d.text].filter(Boolean).join(": ")),
    h("button", { type: "button", onclick: () => banner.remove() }, "Dismiss"));
  alertLayer.append(banner);
});

// ---------- store updates from events ----------
on("session.started", (e) => { store.name = e.data.name; document.title = e.data.name; store.settings.agent = !!e.data.agent; });
on("state", (e) => { store.state = e.data.state; });
on("settings.changed", (e) => {
  store.settings[e.data.key] = e.data.value;
  if (e.data.key === "ui_theme" || e.data.key === "ui_adapt") applyTheme();
});

// ---------- connection ----------
let retry = 0;
function connect() {
  const url = `ws://${location.host}/ws?token=${encodeURIComponent(TOKEN)}&since=${store.lastSeq}`;
  socket = new WebSocket(url);
  socket.addEventListener("open", () => { retry = 0; store.connection = "connected"; emit("connection", {}); });
  socket.addEventListener("message", (message) => {
    let event;
    try { event = JSON.parse(message.data); } catch (e) { return; }
    if (!event || typeof event.type !== "string") return;     // unknown or malformed: ignore
    store.lastSeq = Math.max(store.lastSeq, event.seq || 0);
    if (!["approval.requested", "alert", "ui.changed"].includes(event.type)) {
      store.events.push(event);
      if (store.events.length > EVENT_MEMORY) store.events.shift();
    }
    emit(event.type, event);
  });
  socket.addEventListener("close", () => {
    store.connection = "reconnecting";
    emit("connection", {});
    clear(approvalLayer);                                     // a card nobody can answer must not stay
    setTimeout(connect, Math.min(1000 * 2 ** retry++, 8000));
  });
}

// ---------- the spec, drawing, previews ----------
const root = document.getElementById("app");
let spec = null;
let currentLayout = null;
let rendered = null;
const shownNotes = new Set();

function relayout() {
  if (rendered && currentLayout) applyProfile(rendered, currentLayout, window.innerWidth, store.settings.ui_mode);
}

function rebuild() {
  widgetListeners = {};
  rendered = renderLayout(root, currentLayout, ctx);
  relayout();
  for (const event of store.events) emitTo(widgetListeners, event.type, event);
  emitTo(widgetListeners, "connection", {});
  emitTo(widgetListeners, "theme", {});
}

async function loadSpec() {
  spec = await api("/api/spec" + (store.safe ? "?safe=1" : ""));
  store.settingsSchema = spec.settings_schema;
  store.themes = spec.themes;
  store.userThemes = spec.user.themes;
  store.userLayout = spec.user.layout;
  currentLayout = spec.layout;
  for (const note of spec.notes || []) {
    if (shownNotes.has(note)) continue;
    shownNotes.add(note);
    store.events.push({ type: "notice", data: { text: note } });
  }
}

const app = {
  store, api, send, setSetting, applyTheme, on,
  adaptation: () => (store.settings.ui_adapt !== false ? planAdaptation(capabilities()) : { notes: [] }),
  getSpec: () => spec,
  async reloadSpec() { await loadSpec(); applyTheme(); rebuild(); },
  previewLayout(layout) { currentLayout = normalizeLayout(layout); rebuild(); },
  previewTheme(tokens) { for (const [token, value] of Object.entries(tokens)) document.documentElement.style.setProperty(token, value); },
  endPreview() { currentLayout = spec.layout; applyTheme(); rebuild(); },
  async setSafe(value) {
    store.safe = !!value;
    try { sessionStorage.setItem("jarvis-safe", value ? "1" : ""); } catch (e) { /* memory only */ }
    await app.reloadSpec();
    chrome.refresh();
  },
};

on("ui.changed", () => { app.reloadSpec().catch((e) => console.error(e)); });
let chrome = null;

// ---------- start ----------
async function start() {
  let info;
  try { store.safe = sessionStorage.getItem("jarvis-safe") === "1"; } catch (e) { /* no storage */ }
  try {
    info = await api("/api/info");
    await loadSpec();
  } catch (error) {
    root.append(h("div", { class: "panel" }, h("div", { class: "panel-body" },
      "I could not load the screen (" + error.message + "). Close this window and start it again from Jarvis.")));
    return;
  }
  store.name = info.name;
  Object.assign(store.settings, info.settings);
  document.title = info.name;
  applyTheme();
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
  window.addEventListener("resize", () => { relayout(); applyTheme(); });
  on("settings.changed", (e) => { if (e.data.key === "ui_mode") relayout(); });
  rebuild();
  chrome = createChrome(app);          // the Customise button, the Ctrl+K palette and the Customise window
  window.__jarvis = { store, ctx, app };                      // for tests and the future console
  const setup = createOnboarding(app);
  // A reloaded screen is sent the old events again; an "open" that happened earlier must not open anything now.
  const fresh = (event) => Math.abs(Date.now() - new Date(event.time).getTime()) < 3000;
  on("onboarding.open", (event) => { if (fresh(event)) setup.open().catch((e) => console.error(e)); });
  on("scan.open", (event) => { if (fresh(event)) setup.open(null, { mode: "scan" }).catch((e) => console.error(e)); });
  connect();
  if (!store.safe) {
    try { const info = await api("/api/onboarding"); if (info.needed) setup.open(info); } catch (e) { /* the screen works without setup */ }
  }
}

start();
