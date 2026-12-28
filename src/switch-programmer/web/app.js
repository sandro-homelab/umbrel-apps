"use strict";
// Everything from HA is shown with textContent, never innerHTML, so odd names can't inject markup.

function el(tag, props, kids) {
  const n = document.createElement(tag);
  if (props) for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "style") n.style.cssText = v; // CSSOM assignment is allowed under the strict CSP
    else n.setAttribute(k, v);
  }
  for (const kid of kids || []) if (kid) n.appendChild(kid);
  return n;
}

function ago(epoch) {
  if (!epoch) return null;
  const s = Math.max(0, Math.floor(Date.now() / 1000 - epoch));
  if (s < 90) return "just now";
  const m = Math.floor(s / 60);
  if (m < 90) return m + " min ago";
  const h = Math.floor(m / 60);
  if (h < 48) return h + (h === 1 ? " hour ago" : " hours ago");
  const d = Math.floor(h / 24);
  return d + " days ago";
}

function when(epoch) {
  if (!epoch) return null;
  return new Date(epoch * 1000).toLocaleString([], { month: "2-digit", day: "2-digit", year: "numeric", hour: "numeric", minute: "2-digit" });
}

const BUTTONS = { turn_on: "On", turn_off: "Off", dim_up: "Brighter", dim_down: "Dimmer",
  up: "Brighter", down: "Dimmer", on: "On", off: "Off" };
const PRESSES = { remote_button_short_press: "tap", remote_button_long_press: "hold",
  remote_button_short_release: "release after tap", remote_button_long_release: "release after hold",
  remote_button_double_press: "double-tap", remote_button_triple_press: "triple-tap" };

// Turns "remote_button_short_press / turn_on" into "On button, tap".
function prettyTrigger(t) {
  const [a, b] = t.split(" / ");
  if (PRESSES[a] && b) return `${BUTTONS[b] || b} button, ${PRESSES[a]}`;
  const scene = (b || t).match(/Scene (\d+)/) || t.match(/_scene_0*(\d+)$/);
  if (scene) return `Button ${parseInt(scene[1], 10)}`;
  const zha = t.match(/^(up|down)_(press|short_release|hold|long_release)$/);
  if (zha) return `${BUTTONS[zha[1]]} button, ${{ press: "press", short_release: "tap", hold: "hold", long_release: "release after hold" }[zha[2]]}`;
  return t;
}

function LIMITS() { return (window.__data && window.__data.settings) || { low: 20, critical: 10 }; }

function row(dl, label, value) {
  dl.appendChild(el("dt", { text: label }));
  dl.appendChild(el("dd", { text: value }));
}

function card(d) {
  const level = d.health.level;
  const dl = el("dl");
  row(dl, "Type", d.integration);
  if (d.kind === "zha") {
    row(dl, "Last seen", d.last_seen ? `${ago(d.last_seen)} (${when(d.last_seen)})` : "never");
    if (d.lqi != null) row(dl, "Signal", `LQI ${d.lqi}` + (d.rssi != null ? `, ${d.rssi} dBm` : ""));
  } else {
    row(dl, "Node", d.node_status || "unknown");
    row(dl, "Last pressed", d.last_press ? `${ago(d.last_press)} (${when(d.last_press)})` : "no presses recorded");
  }
  row(dl, "Battery", d.battery_known ? Math.round(d.battery) + "%" + (d.voltage != null ? ` (${d.voltage.toFixed(1)} V)` : "") : "unknown");
  const t = d.trend;
  if (t) {
    const hrs = (Date.now() / 1000 - t.since) / 3600;
    const span = hrs < 48 ? `${Math.max(1, Math.round(hrs))} hour${Math.round(hrs) === 1 ? "" : "s"}` : `${Math.round(hrs / 24)} days`;
    row(dl, "History", `tracked for ${span}`);
    if (t.bat_week_ago != null && d.battery != null && t.bat_week_ago !== d.battery)
      row(dl, "Battery change", `${Math.round(t.bat_week_ago)}% to ${Math.round(d.battery)}% this week`);
    row(dl, "Dropouts (30 days)", t.offline_events_30d
      ? `${t.offline_events_30d}, longest ${t.longest_offline_hours} hours` : "none seen");
    if (t.min_voltage_30d != null) row(dl, "Lowest voltage", t.min_voltage_30d.toFixed(1) + " V");
  } else {
    row(dl, "History", "starting now. Check back later.");
  }

  const bar = d.battery_known
    ? el("div", { class: "bar", "aria-hidden": "true" }, [
        el("i", { class: d.battery <= LIMITS().critical ? "bad" : d.battery <= LIMITS().low ? "warn" : "", style: `width:${Math.max(2, Math.min(100, d.battery))}%` }),
      ])
    : null;

  const notes = d.health.notes.length
    ? el("div", { class: "notes" + (level === "bad" ? " bad" : "") }, d.health.notes.map((t) => el("p", { text: t })))
    : null;

  const list = el("ul", { class: "autos" });
  const oldList = el("ul", { class: "autos" });
  const isOld = (a) => a.state === "off" && !a.managed;  // replaced and switched off
  const active = d.automations.filter((a) => !isOld(a));
  const old = d.automations.filter(isOld);
  if (!active.length) {
    list.appendChild(el("li", { class: "empty", text: "No automations use this switch yet." }));
  }
  for (const a of d.automations) {
    const off = a.state !== "on";
    let tag;
    if (off) tag = el("span", { class: "tag dis", text: a.state === "off" ? "Switched off" : a.state });
    else if (a.managed) tag = el("span", { class: "tag edit", text: "Made here" });
    else if (a.editable) tag = el("span", { class: "tag edit", text: "Editable" });
    else tag = el("span", { class: "tag ro", text: "Read-only" });
    const detail = [];
    if (a.triggers.length) detail.push("Runs on: " + a.triggers.map(prettyTrigger).join("; "));
    if (!a.editable && !a.managed && a.reasons.length) detail.push("Why read-only: " + a.reasons.join(", "));
    if (off && a.editable) detail.push("This automation is switched off in Home Assistant.");
    const actions = [];
    if (a.replaced_by) {
      detail.push(`Replaced by "${a.replaced_by}" (made here).`);
      const btn = el("button", { type: "button", class: "small", text: off ? "Turn the old one back on" : "Switch the old one off" });
      btn.addEventListener("click", () => retireOld(a, off, btn));
      actions.push(btn);
    } else if (a.editable && !a.managed && d.kind && d.buttons.length && a.bindings && a.bindings.length) {
      actions.push(el("a", { class: "btn small", href: `#/edit/${d.id}/import/${a.entity_id}`, text: "Replace with a new version…" }));
    }
    (isOld(a) ? oldList : list).appendChild(el("li", { class: "auto" }, [
      el("div", { class: "auto-top" }, [el("span", { class: "auto-name", text: a.alias || a.entity_id }), tag]),
      detail.length ? el("div", { class: "auto-detail", text: detail.join(". ") }) : null,
      actions.length ? el("div", { class: "row-actions" }, actions) : null,
    ]));
  }

  return el("article", { class: "card " + level }, [
    el("div", { class: "card-head" }, [
      el("div", null, [
        el("h2", { text: d.name }),
        el("p", { class: "meta", text: d.model || "" }),
      ]),
      el("span", { class: "pill " + level, text: d.health.label }),
    ]),
    dl, bar, notes,
    section(`auto:${d.id}`, `Automations (${active.length})`, el("div", null, [
      list,
      old.length ? section(`old:${d.id}`, `Switched off, replaced (${old.length})`, oldList) : null,
    ])),
    d.kind === "zha"
      ? el("a", { class: "btn", href: "#/edit/" + d.id, text: "Edit buttons" })
      : el("a", { class: "btn", href: "#/edit/" + d.id, text: "Edit buttons" }),
  ]);
}

// A collapsible section. Closed by default; what you opened stays open across refreshes.
const OPEN = new Set();
function section(key, title, body) {
  const d = el("details", { class: "fold" }, [el("summary", { text: title }), body]);
  d.open = OPEN.has(key);
  d.addEventListener("toggle", () => { if (d.open) OPEN.add(key); else OPEN.delete(key); });
  return d;
}

// Show the dashboard or the editor depending on the address (#/edit/<id>).
function route() {
  const m = location.hash.match(/^#\/edit\/([0-9a-f]+)(?:\/import\/(automation\.[a-z0-9_]+))?$/);
  const editing = !!m;
  for (const id of ["summary", "cards", "orphans", "connection", "settings"]) document.getElementById(id).hidden = editing;
  document.getElementById("editor").hidden = !editing;
  if (editing && window.__data) openEditor(m[1], m[2] || null);
}
window.addEventListener("hashchange", route);

function render(data) {
  const c = data.counts;
  const sum = document.getElementById("summary");
  sum.replaceChildren(
    el("div", { class: "chip" }, [el("b", { text: String(c.switches) }), el("span", { text: "switches" })]),
    el("div", { class: "chip" + (c.attention ? " warn" : "") }, [el("b", { text: String(c.attention) }), el("span", { text: "need attention" })]),
    el("div", { class: "chip" }, [el("b", { text: String(c.automations) }), el("span", { text: "automations on them" })]),
    el("div", { class: "chip" + (c.unreadable ? " warn" : "") }, [el("b", { text: String(c.unreadable) }), el("span", { text: "broken automations" })]),
  );
  document.getElementById("cards").replaceChildren(...data.switches.map(card));
  renderSettings(data.settings);

  const o = document.getElementById("orphans");
  if (!data.unreadable.length) { o.replaceChildren(); return; }
  const ul = el("ul", { class: "autos" }, data.unreadable.map((u) =>
    el("li", { class: "auto" }, [
      el("div", { class: "auto-top" }, [el("span", { class: "auto-name", text: u.alias || u.entity_id }), el("span", { class: "tag dis", text: u.state })]),
      el("div", { class: "auto-detail", text: u.entity_id + " — " + u.reason }),
    ])));
  o.replaceChildren(el("div", { class: "orphans" }, [
    section("orphans", `Broken automations (can't be read) (${data.unreadable.length})`, el("div", null, [
      el("p", { class: "help", text: "These exist in Home Assistant but their settings can't be read, so the editor won't touch them. They may be leftovers from an old edit." }),
      ul,
    ])),
  ]));
}

async function load(force) {
  const status = document.getElementById("status");
  const btn = document.getElementById("refresh");
  btn.disabled = true;
  status.className = "status";
  status.textContent = "Loading from Home Assistant…";
  try {
    const r = await fetch("/api/overview" + (force ? "?refresh=1" : ""), { cache: "no-store" });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || "Request failed");
    window.__data = data;
    render(data);
    route();
    status.textContent = "Updated " + new Date(data.generated * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
  } catch (e) {
    status.className = "status error";
    status.textContent = "Couldn't load: " + e.message;
  } finally {
    btn.disabled = false;
  }
}

document.getElementById("refresh").addEventListener("click", () => load(true));
load(false);


// Alert settings: stored locally by the dashboard server. Nothing here touches Home Assistant.
function renderSettings(cfg) {
  const root = document.getElementById("settings");
  if (!root || !cfg) return;
  const f = {};
  const field = (key, label, hint) => {
    f[key] = el("input", { type: "number", id: "set-" + key, value: String(cfg[key]), min: "1", max: "720" });
    return el("div", { class: "field" }, [el("label", { for: "set-" + key, text: label }), f[key], el("span", { class: "auto-detail", text: hint })]);
  };
  const msg = el("span", { role: "status", class: "auto-detail" });
  const btn = el("button", { type: "button", text: "Save alert settings" });
  btn.addEventListener("click", async () => {
    msg.className = "auto-detail"; msg.textContent = "Saving…";
    try {
      const sess = await (await fetch("/api/session", { cache: "no-store" })).json();
      const r = await fetch("/api/settings", { method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-SP-Token": sess.csrf },
        body: JSON.stringify({ low: Number(f.low.value), critical: Number(f.critical.value), quiet_hours: Number(f.quiet_hours.value) }) });
      const out = await r.json();
      if (!r.ok) { msg.className = "status error"; msg.textContent = out.error || "Couldn't save."; return; }
      msg.textContent = "Saved. Refreshing…";
      if (typeof load === "function") load(true);
    } catch (e) { msg.className = "status error"; msg.textContent = "Couldn't reach the dashboard server."; }
  });
  root.replaceChildren(el("details", { class: "panel" }, [
    el("summary", { text: "Alert settings" }),
    field("low", "Battery low at (%)", "Shows a yellow warning at or below this."),
    field("critical", "Battery critical at (%)", "Shows a red warning at or below this."),
    field("quiet_hours", "Quiet after (hours)", "Warns when a switch hasn't been heard from for this long."),
    el("div", { class: "row-actions" }, [btn, msg]),
  ]));
}


// Switch an OLD automation off (or back on) after this app has made its replacement.
async function retireOld(a, isOff, btn) {
  const sess = await (await fetch("/api/session", { cache: "no-store" })).json();
  if (!sess.write_enabled) { alert("Saving is turned off on the server. See the README to turn it on."); return; }
  const verb = isOff ? "turn back on" : "switch off";
  if (!confirm(`This will ${verb} "${a.alias}" in Home Assistant. Its settings are backed up first, and nothing is deleted. Continue?`)) return;
  btn.disabled = true;
  try {
    const r = await fetch("/api/retire", { method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-SP-Token": sess.csrf },
      body: JSON.stringify({ entity_id: a.entity_id, turn_on: isOff }) });
    const out = await r.json();
    if (!r.ok) { alert(out.error || "Couldn't do that."); btn.disabled = false; return; }
    load(true);
  } catch (e) { alert("Couldn't reach the dashboard server."); btn.disabled = false; }
}
