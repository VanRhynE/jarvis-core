// The widgets the renderer knows. Each one is a function: (body element, panel spec, ctx).
// ctx = { store, on(type, fn), send(text), setSetting(key, value), connected() }
// A widget draws only from events and the store; it never reaches into another widget.

import { h, clear } from "/ui/dom.js";

function clip(text, limit) {
  text = String(text ?? "");
  return text.length > limit ? text.slice(0, limit) + " ..." : text;
}

// ---------- small helpers for wording ----------
const ROUTE_NAMES = {
  chat: "Chat", agent: "Agent", home: "Home", weather: "Weather", news: "News", search: "Web search",
  math: "Calculator", briefing: "Briefing",
};
export const routeName = (route) => ROUTE_NAMES[route] || (route ? route[0].toUpperCase() + route.slice(1) : "Jarvis");

export function formatDuration(seconds) {
  const s = Number(seconds) || 0;
  if (s < 1) return "under a second";
  if (s < 10) return s.toFixed(1) + " s";
  if (s < 60) return Math.round(s) + " s";
  return Math.floor(s / 60) + " min " + Math.round(s % 60) + " s";
}

export function clockTime(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// ---------- status ----------
export function statusWidget(body, panel, ctx) {
  const wrap = h("div", { class: "header" });
  body.append(wrap);
  const draw = () => {
    const s = ctx.store;
    const up = s.connection === "connected";
    clear(wrap);
    wrap.append(...[
      h("span", { class: "name" }, s.name),
      h("span", { class: "status " + (up ? "good" : "warn") }, h("i", { class: "dot" }),
        up ? "Connected" : s.connection === "connecting" ? "Connecting" : "Reconnecting"),
      s.state === "thinking" ? h("span", { class: "status on busy" }, h("i", { class: "dot" }), "Thinking") : null,
      h("span", { class: "status " + (s.settings.agent ? "on" : "") }, h("i", { class: "dot" }), s.settings.agent ? "Agent on" : "Agent off"),
      s.settings.ui_mode === "expert" ? h("span", { class: "status on" }, h("i", { class: "dot" }), "Expert view") : null,
    ].filter(Boolean));
  };
  draw();
  for (const type of ["state", "settings.changed", "session.started", "connection"]) ctx.on(type, draw);
}

// ---------- chat ----------
export function chatWidget(body, panel, ctx) {
  const log = h("div", { class: "log", role: "log", "aria-live": "polite", "aria-label": "Conversation" });
  const typing = h("div", { class: "typing", "aria-live": "polite" });
  const input = h("textarea", { rows: "1", placeholder: "Ask Jarvis anything", "aria-label": "Your message" });
  const send = h("button", { class: "btn primary", type: "submit" }, "Send");
  const form = h("form", { class: "composer" }, input, send);
  const empty = h("div", { class: "empty" },
    h("strong", {}, "What can I do for you?"),
    "Ask a question, or try \u201cwhat\u2019s the weather\u201d, \u201cany news today\u201d or \u201cturn on the TV\u201d.");
  log.append(empty);
  body.append(log, typing, form);

  const add = (cls, ...content) => {
    if (empty.isConnected) empty.remove();
    const el = h("div", { class: "msg " + cls }, ...content);
    log.append(el);
    log.scrollTop = log.scrollHeight;
    return el;
  };

  // Feedback buttons sit under the newest answer only: "mark good" always refers to the latest request.
  let rated = null;                 // the footer that currently offers the buttons
  const quietEchoes = new Set();    // our own "mark ..." messages are not shown as chat
  let swallowReply = false;
  const rate = (text) => { quietEchoes.add(text); ctx.send(text); };

  const ratingButtons = (foot) => {
    const box = h("span", { class: "rate" });
    const thanks = (word) => { box.remove(); foot.append(h("span", { class: "thanks" }, word)); };
    const good = h("button", { type: "button", title: "Tell Jarvis this answer was right", onclick: () => { rate("mark good"); thanks("Marked as helpful"); } }, "Helpful");
    const wrong = h("button", { type: "button", title: "Tell Jarvis this answer was wrong", onclick: () => {
      const note = h("input", { type: "text", placeholder: "What should have happened? (optional)", "aria-label": "What should have happened" });
      const go = () => { rate(note.value.trim() ? "mark wrong: " + note.value.trim() : "mark wrong"); why.remove(); thanks("Marked, thanks"); };
      const why = h("span", { class: "why" }, note,
        h("button", { type: "button", class: "go", onclick: go }, "Send"),
        h("button", { type: "button", onclick: () => { why.remove(); foot.append(box); } }, "Cancel"));
      note.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } if (e.key === "Escape") { why.remove(); foot.append(box); } });
      box.remove(); foot.append(why); note.focus();
    } }, "Not right");
    box.append(good, wrong);
    return box;
  };

  const submit = () => {
    const text = input.value.trim();
    if (!text) return;
    if (!ctx.connected()) {
      add("note", "I'm not connected right now, so that message was not sent. I'll keep trying to reconnect.");
      return;
    }
    ctx.send(text);
    input.value = "";
    input.style.height = "";
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
  });
  input.addEventListener("input", () => {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 160) + "px";
  });

  ctx.on("session.started", (e) => {
    for (const note of e.data.notes || []) add("note", note);
  });
  ctx.on("user.message", (e) => {
    if (quietEchoes.delete(e.data.text)) { swallowReply = true; return; }
    add("user", e.data.text);
  });
  ctx.on("command.reply", (e) => {
    if (swallowReply) { swallowReply = false; return; }
    add("plain", e.data.text);
  });
  ctx.on("answer", (e) => {
    const d = e.data;
    if (rated) { const old = rated.querySelector(".rate"); if (old) old.remove(); }
    const foot = h("div", { class: "foot" },
      h("span", { class: "via" }, h("i", { class: "dot" }), routeName(d.route)),
      h("span", {}, "Answered in " + formatDuration(d.seconds)),
      d.tools && d.tools.length ? h("span", {}, "Used " + d.tools.join(", ")) : null,
      d.fell_back ? h("span", {}, "The standard worker took over") : null,
      clockTime(e.time) ? h("span", {}, clockTime(e.time)) : null);
    foot.append(ratingButtons(foot));
    rated = foot;
    add("", h("div", { class: "text" }, d.text), foot);
  });
  ctx.on("failure", (e) => {
    const d = e.data;
    add("remedy",
      h("h3", {}, "That did not work"),
      h("div", {}, d.what),
      h("ol", {}, (d.steps || []).map((s) => h("li", {}, s))));
  });
  ctx.on("approval.resolved", (e) => { if (e.data.text) add("plain", e.data.text); });
  ctx.on("learning", (e) => add("note", e.data.text));
  ctx.on("notice", (e) => add("note", e.data.text));
  ctx.on("state", (e) => {
    clear(typing);
    if (e.data.state === "thinking") typing.append(h("i", { class: "dot" }), "Thinking");
  });
  ctx.on("connection", () => { send.disabled = !ctx.connected(); });
  send.disabled = !ctx.connected();
}

// ---------- evidence: "how I answered" ----------
export function evidenceWidget(body, panel, ctx) {
  const holder = h("div", {});
  body.append(holder);
  let current = null;   // the request being drawn: {question, tools: [], answer}

  const draw = () => {
    clear(holder);
    if (!current || !current.answer) {
      holder.append(h("div", { class: "placeholder" }, "After each answer, this shows who handled it, how long it took and what it used."));
      return;
    }
    const a = current.answer;
    const expert = ctx.store.settings.ui_mode === "expert";
    const sources = (a.text.match(/Sources?: (.+?)\.?$/m) || [])[1];
    const rows = [
      ["Handled by", routeName(a.route) + (a.fell_back ? " (the agent could not finish, so the standard worker answered)" : "")],
      ["Took", formatDuration(a.seconds)],
      ["Used", a.tools && a.tools.length ? a.tools.join(", ") : "nothing outside my own knowledge"],
      ["Sources", sources || "none named"],
    ];
    if (expert) rows.push(["Request", a.request_id]);
    holder.append(h("dl", { class: "kv" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
    if (expert) {
      holder.append(h("h3", { class: "subhead" }, "Tool calls"));
      if (!current.tools.length) holder.append(h("div", { class: "quiet" }, "No tools were called."));
      for (const t of current.tools) {
        holder.append(h("div", { class: "tool" },
          h("strong", {}, t.name), " ", h("span", { class: "quiet" }, t.ok ? "worked" : "had a problem"),
          h("pre", {}, clip(JSON.stringify(t.args), 300)),
          h("pre", {}, clip(t.result, 1200))));
      }
    }
  };

  // A request only replaces what is shown once it is answered, so commands like "mark good" leave it alone.
  let asking = { tools: [] };
  ctx.on("user.message", () => { asking = { tools: [] }; });
  ctx.on("tool.call", (e) => { asking.tools.push(e.data); });
  ctx.on("answer", (e) => { current = { ...asking, answer: e.data }; asking = { tools: [] }; draw(); });
  ctx.on("settings.changed", draw);
  draw();
}

// ---------- face ----------
// A 13 by 11 grid of dots. The expression follows what Jarvis is doing; it holds no logic.
const FACES = {
  idle:      ["             ", "             ", "  ##     ##  ", "  ##     ##  ", "             ", "             ", "             ", "   #     #   ", "    #####    ", "             ", "             "],
  thinking:  ["             ", "             ", "  ##     ##  ", "  ##     ##  ", "         #   ", "             ", "             ", "    #####    ", "             ", "             ", "             "],
  happy:     ["             ", "             ", "   #     #   ", "  # #   # #  ", "             ", "             ", "   #     #   ", "    #####    ", "     ###     ", "             ", "             "],
  concerned: ["             ", "  #       #  ", "   #     #   ", "  ##     ##  ", "  ##     ##  ", "             ", "             ", "    #####    ", "   #     #   ", "             ", "             "],
};

export function faceWidget(body, panel, ctx) {
  const COLS = 13, ROWS = 11, CELL = 20;
  const canvas = h("canvas", { class: "face", width: COLS * CELL, height: ROWS * CELL, role: "img", "aria-label": "Jarvis's face" });
  body.append(canvas);
  const g = canvas.getContext("2d");
  let mood = "idle", hold = null;

  const draw = () => {
    const css = getComputedStyle(document.documentElement);
    const on = css.getPropertyValue("--accent").trim() || "#5aa9ff";
    const off = css.getPropertyValue("--panel-edge").trim() || "#2c313a";
    g.clearRect(0, 0, canvas.width, canvas.height);
    const rows = FACES[mood] || FACES.idle;
    for (let r = 0; r < ROWS; r++) {
      for (let c = 0; c < COLS; c++) {
        g.beginPath();
        g.arc(c * CELL + CELL / 2, r * CELL + CELL / 2, CELL * 0.32, 0, Math.PI * 2);
        g.fillStyle = rows[r][c] === "#" ? on : off;
        g.fill();
      }
    }
  };
  const set = (next, seconds) => {
    mood = next;
    clearTimeout(hold);
    if (seconds) hold = setTimeout(() => { mood = ctx.store.state === "thinking" ? "thinking" : "idle"; draw(); }, seconds * 1000);
    draw();
  };
  ctx.on("state", (e) => set(e.data.state === "thinking" ? "thinking" : "idle"));
  const fresh = (e) => !e.time || Date.now() - Date.parse(e.time) < 4000;   // a replayed old event is not a feeling
  ctx.on("answer", (e) => { if (fresh(e)) set("happy", 2.5); });
  ctx.on("failure", (e) => { if (fresh(e)) set("concerned", 4); });
  ctx.on("theme", draw);
  draw();
}

// ---------- settings (drawn from the schema) ----------
export function settingsWidget(body, panel, ctx) {
  const holder = h("div", {});
  body.append(holder);
  const controls = {};

  const build = () => {
    clear(holder);
    const advanced = h("details", {}, h("summary", { class: "quiet" }, "Advanced"));
    let hasAdvanced = false;
    for (const item of ctx.store.settingsSchema) {
      const id = "setting-" + item.key;
      let control;
      if (item.type === "toggle") {
        control = h("input", { type: "checkbox", id, "aria-label": item.label });
        control.checked = !!ctx.store.settings[item.key];
        control.addEventListener("change", () => ctx.setSetting(item.key, control.checked));
      } else {
        control = h("select", { id, "aria-label": item.label }, item.options.map((o) => h("option", { value: o }, o)));
        control.value = ctx.store.settings[item.key];
        control.addEventListener("change", () => ctx.setSetting(item.key, control.value));
      }
      controls[item.key] = control;
      const row = h("div", { class: "setting" }, h("label", { for: id }, item.label), control,
        item.help ? h("div", { class: "help" }, item.help) : null);
      if (item.advanced) { advanced.append(row); hasAdvanced = true; } else holder.append(row);
    }
    if (hasAdvanced) holder.append(advanced);
    if (!ctx.store.settingsSchema.length) holder.append(h("div", { class: "placeholder" }, "No settings are available."));
  };
  build();
  ctx.on("settings.changed", (e) => {
    const control = controls[e.data.key];
    if (!control) return;
    if (control.type === "checkbox") control.checked = !!e.data.value; else control.value = e.data.value;
  });
}

// ---------- text ----------
export function textWidget(body, panel) {
  body.append(h("div", {}, String((panel.options && panel.options.text) || "")));
}

// ---------- module (a checked recipe, drawn from plain items) ----------
// Everything in an item came from outside, so it is only ever set as text. A link is used only if it is https.
const safeHref = (value) => {
  try {
    const u = new URL(String(value));
    return u.protocol === "https:" && !u.username && !u.password ? u.href : null;
  } catch (e) { return null; }
};
const shortDate = (iso) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString([], { day: "numeric", month: "short" });
};

export function moduleWidget(body, panel, ctx) {
  const family = String((panel.options && panel.options.family) || "");
  const head = h("div", { class: "mod-note quiet", "aria-live": "polite" });
  const list = h("div", { class: "mod-body" });
  body.append(head, list);

  const itemLink = (item, className) => {
    const href = safeHref(item.link);
    return href
      ? h("a", { class: className, href, target: "_blank", rel: "noopener noreferrer" }, item.title)
      : h("span", { class: className }, item.title);
  };

  const draw = (data) => {
    clear(list);
    const view = (data.view && data.view.type) || "feed";
    const cols = Math.min(6, Math.max(1, Number(data.view && data.view.columns) || 2));
    const items = Array.isArray(data.items) ? data.items : [];
    const notes = [];
    if (data.stale) notes.push("Showing an older copy.");
    for (const n of data.notes || []) notes.push(String(n));
    head.textContent = notes.join(" ");
    if (!items.length) {
      list.append(h("div", { class: "placeholder" }, data.message || (notes.length ? "Nothing to show right now." : (family === "launcher" ? "No apps yet. Say: add app league of legends" : "Nothing to show yet."))));
      return;
    }
    if (view === "launcher") {
      const grid = h("div", { class: `mod-grid cols-${Math.min(cols, 4)}` });
      for (const item of items) {
        if (!item.command) continue;
        grid.append(h("button", { class: "btn mod-launch", type: "button", onclick: () => ctx.send(String(item.command)) }, item.title));
      }
      list.append(grid);
    } else if (view === "cards" || view === "grid" || view === "gallery") {
      const grid = h("div", { class: `mod-grid cols-${cols}` });
      for (const item of items) {
        grid.append(h("article", { class: "mod-card" },
          itemLink(item, "mod-title"),
          item.summary ? h("p", { class: "mod-summary quiet" }, item.summary) : null,
          h("div", { class: "mod-meta quiet" }, [item.source, shortDate(item.date)].filter(Boolean).join("  ")),
        ));
      }
      list.append(grid);
    } else {
      const ul = h("ul", { class: "mod-list" });
      for (const item of items) {
        ul.append(h("li", {},
          itemLink(item, "mod-title"),
          h("span", { class: "mod-meta quiet" }, [item.source, shortDate(item.date)].filter(Boolean).join("  ")),
        ));
      }
      list.append(ul);
    }
  };

  let stopped = false;
  const load = async () => {
    if (stopped || !body.isConnected) { stopped = true; return; }
    try {
      draw(await ctx.api("/api/modules/" + encodeURIComponent(family) + "/data"));
    } catch (error) {
      clear(list);
      head.textContent = "";
      list.append(h("div", { class: "placeholder" }, "This module could not be loaded right now."));
    }
    if (!stopped) setTimeout(load, 5 * 60 * 1000);
  };
  setTimeout(load, 0);   // the panel is added to the page just after this function returns
  if (family === "launcher") ctx.on("approval.resolved", () => setTimeout(() => { if (!stopped) load(); }, 300));
}

// ---------- what the renderer shows for a panel type it does not know ----------
export function placeholderWidget(body, panel) {
  body.append(h("div", { class: "placeholder" },
    `This panel (${panel.type || "no type"}) is not available in this version. The rest of the screen still works.`));
}

export const WIDGETS = {
  status: statusWidget,
  chat: chatWidget,
  evidence: evidenceWidget,
  face: faceWidget,
  settings: settingsWidget,
  text: textWidget,
  module: moduleWidget,
};
