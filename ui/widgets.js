// The widgets the renderer knows. Each one is a function: (body element, panel spec, ctx).
// ctx = { store, on(type, fn), send(text), setSetting(key, value), connected() }
// A widget draws only from events and the store; it never reaches into another widget.

import { h, clear } from "/ui/dom.js";

function clip(text, limit) {
  text = String(text ?? "");
  return text.length > limit ? text.slice(0, limit) + " ..." : text;
}

// ---------- status ----------
export function statusWidget(body, panel, ctx) {
  const wrap = h("div", { class: "chips" });
  body.append(wrap);
  const draw = () => {
    const s = ctx.store;
    clear(wrap);
    wrap.append(
      h("span", { class: "name" }, s.name),
      h("span", { class: "chip " + (s.connection === "connected" ? "good" : "warn") },
        s.connection === "connected" ? "connected" : s.connection === "connecting" ? "connecting" : "reconnecting"),
      h("span", { class: "chip " + (s.state === "thinking" ? "on" : "") }, s.state === "thinking" ? "thinking" : "idle"),
      h("span", { class: "chip " + (s.settings.agent ? "on" : "") }, "agent " + (s.settings.agent ? "on" : "off")),
      s.settings.ui_mode === "expert" ? h("span", { class: "chip on" }, "expert") : null,
    );
  };
  draw();
  for (const type of ["state", "settings.changed", "session.started", "connection"]) ctx.on(type, draw);
}

// ---------- chat ----------
export function chatWidget(body, panel, ctx) {
  const log = h("div", { class: "log", role: "log", "aria-live": "polite", "aria-label": "Conversation" });
  const typing = h("div", { class: "typing", "aria-live": "polite" });
  const input = h("textarea", { rows: "1", placeholder: "Type a request", "aria-label": "Your message" });
  const send = h("button", { class: "btn primary", type: "submit" }, "Send");
  const form = h("form", { class: "composer" }, input, send);
  body.append(log, typing, form);

  const add = (cls, ...content) => {
    const el = h("div", { class: "msg " + cls }, ...content);
    log.append(el);
    log.scrollTop = log.scrollHeight;
    return el;
  };

  const submit = () => {
    const text = input.value.trim();
    if (!text) return;
    if (!ctx.connected()) {
      add("note", "I'm not connected right now. Trying again; your message was not sent.");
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
  ctx.on("user.message", (e) => add("user", e.data.text));
  ctx.on("command.reply", (e) => add("", e.data.text));
  ctx.on("answer", (e) => {
    const d = e.data;
    const bits = [d.route, d.seconds + " s"];
    if (d.tools && d.tools.length) bits.push("tools: " + d.tools.join(", "));
    if (d.fell_back) bits.push("fell back to the standard workers");
    add("", d.text, h("span", { class: "meta" }, bits.join(" · ")));
  });
  ctx.on("failure", (e) => {
    const d = e.data;
    add("remedy",
      h("h3", {}, "That did not work"),
      h("div", {}, d.what),
      h("ol", {}, (d.steps || []).map((s) => h("li", {}, s))));
  });
  ctx.on("approval.resolved", (e) => add("", e.data.text));
  ctx.on("learning", (e) => add("note", e.data.text));
  ctx.on("notice", (e) => add("note", e.data.text));
  ctx.on("state", (e) => { typing.textContent = e.data.state === "thinking" ? "Thinking…" : ""; });
  ctx.on("connection", () => { send.disabled = !ctx.connected(); });
  send.disabled = !ctx.connected();
}

// ---------- evidence: "how I answered" ----------
export function evidenceWidget(body, panel, ctx) {
  const holder = h("div", {});
  body.append(holder);
  let current = null;   // the request being drawn: {question, tools: [], answer}

  const mark = (text) => ctx.send(text);

  const draw = () => {
    clear(holder);
    if (!current || !current.answer) {
      holder.append(h("div", { class: "placeholder" }, "Ask something and I will show how I answered it."));
      return;
    }
    const a = current.answer;
    const expert = ctx.store.settings.ui_mode === "expert";
    const sources = (a.text.match(/Sources?: (.+?)\.?$/m) || [])[1];
    const rows = [
      ["Handled by", a.route + (a.fell_back ? " (the agent failed, so the standard worker answered)" : "")],
      ["Time", a.seconds + " seconds"],
      ["Tools", a.tools && a.tools.length ? a.tools.join(", ") : "none"],
      ["Sources", sources || "none named"],
      ["Request", a.request_id],
    ];
    holder.append(h("dl", { class: "kv" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
    const note = h("input", { type: "text", placeholder: "What should have happened? (optional)", "aria-label": "What should have happened", class: "btn", style: false });
    holder.append(
      h("div", { class: "marks" },
        h("button", { class: "btn", type: "button", onclick: () => mark("mark good") }, "Good answer"),
        h("button", { class: "btn", type: "button", onclick: () => mark(note.value.trim() ? "mark wrong: " + note.value.trim() : "mark wrong") }, "Wrong answer"),
      ),
      h("div", { class: "marks" }, note),
    );
    if (expert) {
      holder.append(h("h3", { class: "quiet" }, "Tool calls"));
      if (!current.tools.length) holder.append(h("div", { class: "quiet" }, "No tools were called."));
      for (const t of current.tools) {
        holder.append(h("div", { class: "tool" },
          h("strong", {}, t.name), " ", h("span", { class: "quiet" }, t.ok ? "ok" : "problem"),
          h("pre", {}, clip(JSON.stringify(t.args), 300)),
          h("pre", {}, clip(t.result, 1200))));
      }
    }
  };

  ctx.on("user.message", (e) => { current = { question: e.data.text, tools: [], answer: null }; });
  ctx.on("tool.call", (e) => { if (current) current.tools.push(e.data); });
  ctx.on("answer", (e) => { if (!current) current = { tools: [] }; current.answer = e.data; draw(); });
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
  ctx.on("answer", () => set("happy", 2.5));
  ctx.on("failure", () => set("concerned", 4));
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
};
