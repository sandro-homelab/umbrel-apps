"use strict";
// Step 4b editor: live preview, plus a guarded save (off unless the server has saving turned on).
// Uses el() from app.js. Everything from HA is shown with textContent.

const DEFAULTS = {
  on:   { tap: { action: "on", pct: 100 },  hold: { action: "none" } },
  up:   { tap: { action: "step", pct: 25 }, hold: { action: "ramp", rate: 25 } },
  down: { tap: { action: "step", pct: -25 }, hold: { action: "ramp", rate: 25, floor: 1 } },
  off:  { tap: { action: "off" },           hold: { action: "none" } },
};
const TAP_OPTIONS = [["none", "Do nothing"], ["on", "Turn on"], ["on_plain", "Turn on (keep its brightness)"], ["off", "Turn off"],
  ["set", "Set to a brightness"], ["step", "Brighten or dim by a step"]];

const MODE_NAMES = [["day", "Day Mode"], ["evening", "Evening Mode"], ["night", "Night Mode"],
  ["away", "Away Mode"], ["guest", "Guest Mode"], ["vacation", "Vacation Mode"], ["other", "any other time"]];
const ROW_OPTIONS = [["on", "Turn on"], ["on_plain", "Turn on (keep its brightness)"], ["off", "Turn off"]];

let ED = null; // current editor state

const ZW_HOLD_OPTIONS = [["none", "Do nothing"], ["rampup", "Keep brightening while held"], ["rampdown", "Keep dimming while held"],
  ["on", "Turn on"], ["off", "Turn off"], ["set", "Set to a brightness"]];

function holdOptions(btn) {
  const base = [["none", "Do nothing"]];
  if (btn === "up") base.push(["ramp", "Keep brightening while held"]);
  if (btn === "down") base.push(["ramp", "Keep dimming while held"]);
  return base.concat([["on", "Turn on"], ["off", "Turn off"], ["set", "Set to a brightness"]]);
}

function select(options, value, onChange, id) {
  const s = el("select", { id: id });
  for (const [v, label] of options) {
    const o = el("option", { value: v, text: label });
    if (v === value) o.selected = true;
    s.appendChild(o);
  }
  s.addEventListener("change", () => onChange(s.value));
  return s;
}

function numberField(label, value, min, max, onChange, id) {
  const inp = el("input", { type: "number", id: id, min: String(min), max: String(max), step: "1", value: String(value) });
  inp.addEventListener("input", () => onChange(inp.value === "" ? "" : Number(inp.value)));
  return el("div", { class: "field" }, [el("label", { for: id, text: label }), inp]);
}

function openEditor(deviceId, importEntity) {
  const root = document.getElementById("editor");
  const sw = (window.__data ? window.__data.switches : []).find((s) => s.id === deviceId);
  if (!sw) { root.replaceChildren(el("p", { class: "status error", text: "That switch wasn't found. Go back and refresh." })); return; }
  if (sw.kind !== "zha" && sw.kind !== "zwave") {
    root.replaceChildren(backLink(), el("p", { class: "empty", text: "This kind of switch can't be edited." }));
    return;
  }
  if (ED && ED.device === deviceId && (ED.importEntity || null) !== (importEntity || null)) ED = null;
  if (!ED || ED.device !== deviceId) {
    const zw = sw.kind === "zwave";
    ED = { device: deviceId, sw, key: zw ? sw.buttons[0].key : "up", lights: null, specs: {}, timer: null, seq: 0 };
    for (const b of sw.buttons) ED.specs[b.key] = { button: b.key, light: "", ...JSON.parse(JSON.stringify(
      zw ? { tap: { action: "on", pct: 100 }, double: { action: "none" }, hold: { action: "none" } } : DEFAULTS[b.key])) };
    ED.importEntity = importEntity || null;
    if (importEntity) {
      ED.importing = true;
      fetch("/api/import?automation=" + encodeURIComponent(importEntity), { cache: "no-store" })
        .then((r) => r.json().then((j) => ({ ok: r.ok, j })))
        .then(({ ok, j }) => {
          ED.importing = false;
          if (!ok) { ED.importError = j.error || "Couldn't read that automation."; draw(); return; }
          ED.import = j;
          ED.key = j.button;
          const sp = ED.specs[j.button];
          sp.light = j.light; sp.tap = j.tap; sp.hold = { action: "none" };
          if (sp.double) sp.double = { action: "none" };
          draw();
        })
        .catch(() => { ED.importing = false; ED.importError = "Couldn't reach the dashboard server."; draw(); });
    }
    fetch("/api/session", { cache: "no-store" }).then((r) => r.json()).then((x) => { ED.session = x; draw(); })
      .catch(() => { ED.session = { write_enabled: false }; });
    fetch("/api/lights", { cache: "no-store" }).then((r) => r.json()).then((l) => { ED.lights = l; draw(); })
      .catch(() => { ED.lights = []; draw(); });
  }
  draw();
}

function backLink() {
  return el("a", { class: "back", href: "#/", text: "← Back to all switches" });
}

function draw() {
  const root = document.getElementById("editor");
  if (!ED) return;
  if (ED.importError) {
    root.replaceChildren(backLink(), el("p", { class: "status error", text: ED.importError }),
      el("p", { class: "empty", text: "That automation stays exactly as it is." }));
    return;
  }
  if (ED.importing) { root.replaceChildren(backLink(), el("p", { class: "status", text: "Reading the old automation…" })); return; }
  const sw = ED.sw, spec = ED.specs[ED.key], btn = sw.buttons.find((b) => b.key === ED.key);

  // ---- button picker (looks like the remote) ----
  const zw = sw.kind === "zwave";
  const used = new Set();
  for (const a of sw.automations) for (const b of a.bindings || []) if (b.device === sw.id) used.add(b.button);
  const picker = el("div", { class: "remote", role: "group", "aria-label": "Remote buttons" });
  for (const b of sw.buttons) {
    const state = ED.specs[b.key];
    const b2 = el("button", { type: "button", class: "rbtn" + (b.key === ED.key ? " on" : ""), "aria-pressed": String(b.key === ED.key) }, [
      el("span", { class: "rbtn-name", text: b.label }),
      el("span", { class: "rbtn-sub", text: used.has(b.key) ? "already has an automation"
        : zw ? (b.caps.length === 1 ? "tap only" : b.caps.includes("double") ? "tap, double tap, hold" : "tap and hold") + (b.seen ? ", tested" : ", not tested")
        : (b.seen ? "tap and hold confirmed" : "expected to match, not tested") }),
    ]);
    b2.addEventListener("click", () => { ED.key = b.key; draw(); });
    picker.appendChild(b2);
  }

  // ---- form ----
  const lightBox = el("div", { class: "field" });
  lightBox.appendChild(el("label", { for: "light", text: "Which light?" }));
  if (ED.lights === null) {
    lightBox.appendChild(el("p", { class: "empty", text: "Loading lights…" }));
  } else {
    const filter = el("input", { type: "search", id: "lightfilter", placeholder: "Filter lights…", "aria-label": "Filter lights" });
    const sel = el("select", { id: "light" });
    const fill = () => {
      const q = filter.value.trim().toLowerCase();
      sel.replaceChildren(el("option", { value: "", text: "Choose a light…" }));
      const groups = {};
      for (const l of ED.lights) if (l.kind !== "switch" && (!q || (l.name + " " + l.area).toLowerCase().includes(q))) (groups[l.area] = groups[l.area] || []).push(l);
      for (const [area, items] of Object.entries(groups)) {
        const g = el("optgroup", { label: area });
        for (const l of items) { const o = el("option", { value: l.entity_id, text: l.name }); if (l.entity_id === spec.light) o.selected = true; g.appendChild(o); }
        sel.appendChild(g);
      }
    };
    fill();
    filter.addEventListener("input", fill);
    sel.addEventListener("change", () => {
      spec.light = sel.value;
      for (const s of Object.values(ED.specs)) if (!s.light) s.light = sel.value; // fill the other buttons too
      schedulePreview();
    });
    lightBox.appendChild(filter);
    lightBox.appendChild(sel);
  }

  // "Also control": other lights, and plugs (such as a light strip's power plug), that follow this button.
  const alsoBox = el("div", { class: "field" }, [el("label", { text: "Also control (optional)" })]);
  if (ED.lights !== null) {
    spec.also = spec.also || [];
    const same = () => Object.values(ED.specs).filter((x) => x.light === spec.light);
    const taken = new Set([spec.light, ...spec.also]);
    const sel = el("select", { id: "alsopick", "aria-label": "Add another light or plug" });
    sel.appendChild(el("option", { value: "", text: "Add another light or plug…" }));
    const groups = {};
    for (const l of ED.lights) if (!l.entity_id.startsWith("area:") && !taken.has(l.entity_id)) (groups[(l.kind === "switch" ? "Plugs and switches: " : "") + l.area] = groups[(l.kind === "switch" ? "Plugs and switches: " : "") + l.area] || []).push(l);
    for (const [area, items] of Object.entries(groups)) {
      const g = el("optgroup", { label: area });
      for (const l of items) g.appendChild(el("option", { value: l.entity_id, text: l.name }));
      sel.appendChild(g);
    }
    sel.addEventListener("change", () => {
      if (!sel.value) return;
      for (const x of same()) { x.also = x.also || []; if (!x.also.includes(sel.value)) x.also.push(sel.value); }
      draw(); schedulePreview();
    });
    alsoBox.appendChild(sel);
    const names = Object.fromEntries(ED.lights.map((l) => [l.entity_id, l.name]));
    const chips = el("ul", { class: "autos" });
    for (const e of spec.also) {
      const rm = el("button", { type: "button", class: "small", text: "Remove" });
      rm.addEventListener("click", () => { for (const x of same()) x.also = (x.also || []).filter((y) => y !== e); draw(); schedulePreview(); });
      chips.appendChild(el("li", { class: "auto" }, [el("div", { class: "auto-top" }, [el("span", { class: "auto-name", text: names[e] || e }), rm])]));
    }
    if (spec.also.length) alsoBox.appendChild(chips);
    alsoBox.appendChild(el("p", { class: "empty", text: "Plugs turn on with the button's on and brighten actions and off with its off action. Use this to leave out a light's hidden parts, such as a Govee lamp's color segments." }));
  }
  const zhaOptions = TAP_OPTIONS.concat([["by_mode", "Depends on the house mode"]]);
  const kelvinField = (obj, id) => {
    const inp = el("input", { type: "number", id: id, min: "1500", max: "6500", step: "1", placeholder: "Leave empty to keep as is",
      value: obj.kelvin ? String(obj.kelvin) : "" });
    inp.addEventListener("input", () => { if (inp.value === "") delete obj.kelvin; else obj.kelvin = Number(inp.value); schedulePreview(); });
    return el("div", { class: "field" }, [el("label", { for: id, text: "Color temperature (1500–6500 K, optional)" }), inp]);
  };
  const fadeField = (obj, id) => {
    const inp = el("input", { type: "number", id: id, min: "1", max: "300", step: "1", placeholder: "Leave empty to turn off right away",
      value: obj.fade ? String(obj.fade) : "" });
    inp.addEventListener("input", () => { if (inp.value === "") delete obj.fade; else obj.fade = Number(inp.value); schedulePreview(); });
    return el("div", { class: "field" }, [el("label", { for: id, text: "Fade out over (seconds, optional)" }), inp]);
  };
  const lightPick = (value, onChange, inheritLabel, id) => {
    const sel = el("select", { id: id });
    sel.appendChild(el("option", { value: "", text: inheritLabel }));
    const groups = {};
    for (const l of ED.lights || []) if (l.kind !== "switch" && !l.entity_id.startsWith("area:")) (groups[l.area] = groups[l.area] || []).push(l);
    for (const [area, items] of Object.entries(groups)) {
      const g = el("optgroup", { label: area });
      for (const l of items) { const o = el("option", { value: l.entity_id, text: l.name }); if (l.entity_id === value) o.selected = true; g.appendChild(o); }
      sel.appendChild(g);
    }
    sel.addEventListener("change", () => onChange(sel.value));
    return el("div", { class: "field" }, [el("label", { for: id, text: "Which light?" }), sel]);
  };
  // One "tap" or "double tap" box. On Zigbee dimmers it can also depend on the house mode.
  const pressBox = (key, title, id) => {
    const box = el("fieldset", {}, [el("legend", { text: title })]);
    const cur = spec[key] || { action: "none" };
    box.appendChild(select(zw ? TAP_OPTIONS : zhaOptions, cur.action, (v) => {
      spec[key] = v === "none" ? { action: "none" } : v === "off" ? { action: "off" } : v === "on_plain" ? { action: "on_plain" }
        : v === "by_mode" ? { action: "by_mode", rows: [{ mode: "day", action: "on", pct: 100 }] }
        : v === "step" ? { action: "step", pct: ED.key === "down" ? -25 : 25 } : { action: v, pct: 100 };
      draw(); schedulePreview();
    }, id + "action"));
    if (cur.action === "on" || cur.action === "set") box.appendChild(numberField("Brightness (1–100%)", cur.pct, 1, 100, (n) => { cur.pct = n; schedulePreview(); }, id + "pct"));
    if (!zw && (cur.action === "on" || cur.action === "set")) box.appendChild(kelvinField(cur, id + "kelvin"));
    if (!zw && cur.action === "off") box.appendChild(fadeField(cur, id + "fade"));
    if (cur.action === "step") box.appendChild(numberField("Step (%, negative dims)", cur.pct, -100, 100, (n) => { cur.pct = n; schedulePreview(); }, id + "step"));
    if (cur.action === "by_mode") {
      box.appendChild(el("p", { class: "empty", text: "The first row whose mode is on wins, top to bottom. If none of the modes is on, nothing happens." }));
      cur.rows.forEach((r, i) => {
        const rid = `${id}row${i}`;
        const row = el("div", { class: "moderow" });
        row.appendChild(el("div", { class: "field" }, [el("label", { for: rid + "mode", text: "When" }),
          select(MODE_NAMES.map(([v, l]) => [v, v === "other" ? "Any other time (put this row last)" : l + " is on"]), r.mode, (v) => { r.mode = v; schedulePreview(); }, rid + "mode")]));
        row.appendChild(lightPick(r.light || "", (v) => { if (v) r.light = v; else delete r.light; schedulePreview(); }, "The light chosen above", rid + "light"));
        row.appendChild(el("div", { class: "field" }, [el("label", { for: rid + "act", text: "Do this" }),
          select(ROW_OPTIONS, r.action, (v) => { r.action = v; if (v === "on") r.pct = r.pct || 100; draw(); schedulePreview(); }, rid + "act")]));
        if (r.action === "on") {
          row.appendChild(numberField("Brightness (1–100%)", r.pct || 100, 1, 100, (n) => { r.pct = n; schedulePreview(); }, rid + "pct"));
          row.appendChild(kelvinField(r, rid + "kelvin"));
        }
        if (r.action === "off") row.appendChild(fadeField(r, rid + "fade"));
        const rm = el("button", { type: "button", class: "small", text: "Remove this row" });
        rm.addEventListener("click", () => { cur.rows.splice(i, 1); draw(); schedulePreview(); });
        row.appendChild(rm);
        box.appendChild(row);
      });
      const add = el("button", { type: "button", class: "small", text: "Add a mode row" });
      add.addEventListener("click", () => {
        const used = new Set(cur.rows.map((r) => r.mode));
        const next = MODE_NAMES.find(([v]) => !used.has(v));
        if (!next) return;
        cur.rows.push({ mode: next[0], action: "on", pct: 100 });
        draw(); schedulePreview();
      });
      box.appendChild(add);
    }
    return box;
  };
  const tapBox = pressBox("tap", "When you tap it", "tap");
  if (!spec.double) spec.double = { action: "none" };
  const doubleBox = pressBox("double", "When you double-tap it", "double");

  const rampDown = zw ? spec.hold.direction === "down" : ED.key === "down";
  const holdBox = el("fieldset", {}, [el("legend", { text: "When you hold it" })]);
  holdBox.appendChild(select(zw ? ZW_HOLD_OPTIONS : holdOptions(ED.key),
    zw && spec.hold.action === "ramp" ? "ramp" + spec.hold.direction : spec.hold.action, (v) => {
    if (zw && (v === "rampup" || v === "rampdown")) {
      spec.hold = { action: "ramp", direction: v === "rampup" ? "up" : "down", rate: 25, ...(v === "rampdown" ? { floor: 1 } : {}) };
    } else {
      spec.hold = v === "none" ? { action: "none" } : v === "off" ? { action: "off" }
        : v === "ramp" ? { action: "ramp", rate: 25, ...(ED.key === "down" ? { floor: 1 } : {}) } : { action: v, pct: 100 };
    }
    draw(); schedulePreview();
  }, "holdaction"));
  if (spec.hold.action === "on" || spec.hold.action === "set") holdBox.appendChild(numberField("Brightness (1–100%)", spec.hold.pct, 1, 100, (n) => { spec.hold.pct = n; schedulePreview(); }, "holdpct"));
  if (spec.hold.action === "ramp") {
    const out = el("output", { for: "rate", text: spec.hold.rate + "% per second" });
    const range = el("input", { type: "range", id: "rate", min: "5", max: "100", step: "5", value: String(spec.hold.rate) });
    range.addEventListener("input", () => { spec.hold.rate = Number(range.value); out.textContent = range.value + "% per second"; schedulePreview(); });
    holdBox.appendChild(el("div", { class: "field" }, [el("label", { for: "rate", text: "Speed" }), range, out]));
    if (rampDown) holdBox.appendChild(numberField("Don't go below (1–50%)", spec.hold.floor, 1, 50, (n) => { spec.hold.floor = n; schedulePreview(); }, "floor"));
  }

  const note = zw
    ? (btn.caps.length === 1 ? "This button only sends a plain press on this remote, so there's no hold or double tap."
        : "A hold sends one message when you start and another when you let go, so a ramp keeps going until you release (and stops by itself after about 15 seconds).")
      + (btn.seen ? " Tested with live presses." : " Not tested with live presses yet.")
    : (btn.seen ? "Tap, double tap and hold were confirmed on this model with live presses. A double tap sends its own message and does not also send a tap." : "This button should behave like the others, but it hasn't been pressed in testing yet. We'll confirm it before saving.");
  const parts = [];
  if (ED.import) {
    parts.push(el("div", { class: "notes" }, [
      el("p", { text: `Replacing "${ED.import.old.alias}". The settings below start as what it does today.` }),
      ...ED.import.notes.map((n) => el("p", { text: n })),
      el("p", { text: "The old one keeps running until you test the new one and switch it off." }),
    ]));
  }
  parts.push(el("h2", { text: btn.label + (zw ? "" : " button") }), el("p", { class: "empty", text: note }), lightBox, alsoBox, tapBox);
  if (!zw || btn.caps.includes("double")) parts.push(doubleBox);
  if (!zw || btn.caps.includes("hold")) parts.push(holdBox);
  const form = el("div", { class: "panel" }, parts);

  // ---- preview ----
  const preview = el("div", { class: "panel", id: "previewpanel" }, [
    el("h2", { text: "Preview" }),
    el("p", { class: "preview-note", text: (ED.session && ED.session.write_enabled) ? "Nothing is saved until you press Save and confirm." : "Saving is turned off. This is a preview only." }),
    el("div", { id: "previewbody" }),
  ]);

  const head = el("div", { class: "editor-head" }, [
    backLink(),
    el("h2", { class: "editor-title", text: "Edit buttons: " + sw.name }),
    el("span", { class: "badge badge-ro", text: (ED.session && ED.session.write_enabled) ? "Saving on" : "Preview only" }),
  ]);

  root.replaceChildren(head,
    el("div", { class: "editor-grid" }, [el("div", { class: "remote-col" }, [picker]), el("div", { class: "form-col" }, [form]), el("div", { class: "preview-col" }, [preview])]));
  schedulePreview();
}

function schedulePreview() {
  clearTimeout(ED.timer);
  ED.timer = setTimeout(runPreview, 200);
}

async function runPreview() {
  const body = document.getElementById("previewbody");
  if (!body || !ED) return;
  const spec = ED.specs[ED.key];
  if (!spec.light) { body.replaceChildren(el("p", { class: "empty", text: "Pick a light to see the preview." })); return; }
  const mine = ++ED.seq;
  const payload = { switch_id: ED.device, button: ED.key, light: spec.light, also: spec.also || [], tap: spec.tap, double: spec.double || { action: "none" }, hold: spec.hold };
  try {
    const r = await fetch("/api/preview?spec=" + encodeURIComponent(JSON.stringify(payload)), { cache: "no-store" });
    const data = await r.json();
    if (mine !== ED.seq) return; // a newer request is in flight
    if (!r.ok) { body.replaceChildren(el("p", { class: "status error", text: data.error || "Couldn't build a preview." })); return; }
    const kids = [el("p", { class: "summary-line", text: data.summary }), el("p", { class: "auto-detail", text: "It will be named: " + data.alias })];
    if (data.warnings.length) kids.push(el("div", { class: "notes" }, data.warnings.map((w) => el("p", { text: w }))));
    const copy = el("button", { type: "button", text: "Copy YAML" });
    const msg = el("span", { class: "auto-detail", role: "status" });
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(data.yaml); msg.textContent = " Copied."; } catch (e) { msg.textContent = " Couldn't copy. Select the text instead."; }
    });
    kids.push(el("pre", { class: "yaml", tabindex: "0", "aria-label": "Automation YAML", text: data.yaml }));
    const canSave = ED.session && ED.session.write_enabled && !data.save.blocked;
    const save = el("button", { type: "button", class: "save", text: "Save to Home Assistant" });
    if (!canSave) save.disabled = true;
    const result = el("div", { role: "status", class: "save-result" });
    const confirmBox = el("div", { class: "confirm", hidden: "hidden" });
    kids.push(el("div", { class: "row-actions" }, [copy, save, msg]));
    if (data.save.blocked) {
      kids.push(el("p", { class: "status error", text: data.save.blocked }));
    } else if (!(ED.session && ED.session.write_enabled)) {
      kids.push(el("p", { class: "auto-detail", text: "Saving is turned off on the server. To turn it on, add SWITCH_PROGRAMMER_WRITE=1 to the .env file and restart. See the README." }));
    }
    kids.push(confirmBox, result);
    save.addEventListener("click", () => {
      const verb = data.save.will === "replace" ? "replace" : "create";
      const yes = el("button", { type: "button", class: "save", text: "Yes, save it" });
      const no = el("button", { type: "button", text: "Cancel" });
      confirmBox.replaceChildren(
        el("p", { class: "summary-line", text: `This will ${verb} the automation "${data.alias}" in Home Assistant.` }),
        el("p", { class: "auto-detail", text: "The old version is backed up first. If Home Assistant can't load the new one, it's put back automatically." }),
        el("div", { class: "row-actions" }, [yes, no]));
      confirmBox.hidden = false;
      no.addEventListener("click", () => { confirmBox.hidden = true; });
      yes.addEventListener("click", async () => {
        yes.disabled = true; no.disabled = true; save.disabled = true;
        result.className = "save-result"; result.textContent = "Saving…";
        try {
          const r = await fetch("/api/save", { method: "POST", cache: "no-store",
            headers: { "Content-Type": "application/json", "X-SP-Token": ED.session.csrf },
            body: JSON.stringify({ spec: payload, yaml_sha: data.save.yaml_sha, existing_sha: data.save.existing_sha }) });
          const out = await r.json();
          if (!r.ok) { result.className = "save-result status error"; result.textContent = out.error || "Couldn't save."; save.disabled = false; confirmBox.hidden = true; return; }
          confirmBox.hidden = true;
          result.className = "save-result status ok";
          result.textContent = `Saved. Home Assistant loaded "${data.alias}" (${out.state}). Old version backed up as backups/${out.backup}.`;
          if (ED.import) {
            const old = ED.import.old;
            const off = el("button", { type: "button", text: `Switch off the old "${old.alias}"` });
            off.addEventListener("click", () => retireOld({ alias: old.alias, entity_id: old.entity_id }, false, off));
            result.appendChild(el("p", { class: "auto-detail", text: "Next: press the button and check it works. Then switch off the old one. (Both running is harmless in the meantime.)" }));
            result.appendChild(off);
          }
          fetch("/api/overview?refresh=1", { cache: "no-store" }).then((x) => x.json()).then((d) => { window.__data = d; }).catch(() => {});
        } catch (e) {
          result.className = "save-result status error"; result.textContent = "Couldn't reach the dashboard server. Check Home Assistant before trying again.";
        }
      });
    });
    body.replaceChildren(...kids);
  } catch (e) {
    if (mine === ED.seq) body.replaceChildren(el("p", { class: "status error", text: "Couldn't reach the dashboard server." }));
  }
}
