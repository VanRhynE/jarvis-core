// Starts the screen: loads the spec, draws the layout, connects to the event stream, and
// owns the two protected layers (the approval card and the alert banner). Those two are
// drawn here, in code, and are not part of the spec, so no spec file can hide, restyle or
// answer them.

import { h, clear } from "/ui/dom.js";
import { applyProfile, renderLayout } from "/ui/renderer.js";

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
  settings: { agent: false, ui_theme: "auto", ui_mode: "simple" }, settingsSchema: [], themes: {}, lastSeq: 0,
};
const listeners = {};
const on = (type, fn) => { (listeners[type] ||= []).push(fn); };
const emit = (type, event) => { for (const fn of listeners[type] || []) { try { fn(event); } catch (e) { console.error(e); } } };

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

const ctx = { store, on, send, setSetting, connected };

// ---------- themes ----------
function applyTheme() {
  const choice = store.settings.ui_theme;
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const name = choice === "auto" ? (dark ? "dark" : "light") : choice;
  const tokens = store.themes[name] || store.themes.dark || {};
  for (const [token, value] of Object.entries(tokens)) document.documentElement.style.setProperty(token, value);
  document.documentElement.dataset.theme = name;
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
  if (e.data.key === "ui_theme") applyTheme();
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
    emit(event.type, event);
  });
  socket.addEventListener("close", () => {
    store.connection = "reconnecting";
    emit("connection", {});
    clear(approvalLayer);                                     // a card nobody can answer must not stay
    setTimeout(connect, Math.min(1000 * 2 ** retry++, 8000));
  });
}

// ---------- start ----------
async function start() {
  const root = document.getElementById("app");
  let info, spec;
  try {
    [info, spec] = await Promise.all([api("/api/info"), api("/api/spec")]);
  } catch (error) {
    root.append(h("div", { class: "panel" }, h("div", { class: "panel-body" },
      "I could not load the screen (" + error.message + "). Close this window and start it again from Jarvis.")));
    return;
  }
  store.name = info.name;
  Object.assign(store.settings, info.settings);
  store.settingsSchema = spec.settings_schema;
  store.themes = spec.themes;
  document.title = info.name;
  applyTheme();
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);

  const rendered = renderLayout(root, spec.layout, ctx);
  const relayout = () => applyProfile(rendered, spec.layout, window.innerWidth, store.settings.ui_mode);
  relayout();
  window.addEventListener("resize", relayout);
  on("settings.changed", (e) => { if (e.data.key === "ui_mode") relayout(); });
  for (const note of spec.notes || []) emit("notice", { type: "notice", data: { text: note } });
  window.__jarvis = { store, ctx };                           // for tests and the future console
  connect();
}

start();
