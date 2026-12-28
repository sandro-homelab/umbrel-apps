"""Turns an editor choice (a "spec") into an HA automation config and a YAML preview.

Pure functions only: no network, no writes. Step 4b will reuse this same code to build
the config it saves, so the preview and the saved automation can never differ.

Proven on a real dimmer (tap on release, hold repeats about every 0.8 s,
mode queued, 1% dim floor).
"""
import json
import re

MARKER = "managed-by: switch-programmer"
BUTTON_LABELS = {"on": "On", "up": "Brighter", "down": "Dimmer", "off": "Off"}
EVENT_GAP = 0.8  # seconds between repeated "hold" events from a Hue dimmer (measured)


class SpecError(ValueError):
    """The editor sent something we won't build. The message is safe to show."""


def _int(v, name, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise SpecError(f"{name} must be a whole number.") from None
    if not lo <= n <= hi:
        raise SpecError(f"{name} must be between {lo} and {hi}.")
    return n


MODES = {"day": "Day Mode", "evening": "Evening Mode", "night": "Night Mode",
         "away": "Away Mode", "guest": "Guest Mode", "vacation": "Vacation Mode",
         "other": "any other time"}  # "other" is the catch-all: it must be the last row
KELVIN_MIN, KELVIN_MAX = 1500, 6500


def _light_action(kind, pct=None, step=None, transition=None, kelvin=None):
    if kind == "off":
        return {"action": "light.turn_off", "target": None,
                "data": {"transition": transition} if transition else {}}
    if kind == "on_plain":  # just turn it on, keep whatever brightness it had
        return {"action": "light.turn_on", "target": None, "data": {}}
    data = {}
    if kind in ("on", "set"):
        data["brightness_pct"] = pct if pct is not None else 100
        if kelvin is not None:
            data["color_temp_kelvin"] = kelvin
    elif kind == "step":
        data["brightness_step_pct"] = step
    if transition is not None:
        data["transition"] = transition
    return {"action": "light.turn_on", "target": None, "data": data}


def _target(light):
    """A light entity, or a whole room written as "area:<area_id>"."""
    return {"area_id": light[5:]} if light.startswith("area:") else {"entity_id": light}


def _with_target(action, light, also=()):
    tgt = _target(light)
    if also:  # more lights next to the main one
        ids = ([tgt["entity_id"]] if "entity_id" in tgt else []) + list(also)
        tgt = {**({"area_id": tgt["area_id"]} if "area_id" in tgt else {}), "entity_id": ids if len(ids) > 1 else ids[0]}
    out = {"action": action["action"], "target": tgt}
    if action["data"]:
        out["data"] = action["data"]
    return out


def _acts(act, spec, light):
    """The light action, plus a matching switch action for any plugs (such as a light strip's power plug)
    that should follow the lights. On/brighten turns the plug on, off turns it off, dimming leaves it alone."""
    out = [_with_target(act, light, spec.get("also_lights") or ())]
    sw = spec.get("also_switches") or []
    if sw:
        if act["action"] == "light.turn_off":
            kind = "switch.turn_off"
        elif act["data"].get("brightness_step_pct", 1) < 0:
            kind = None
        else:
            kind = "switch.turn_on"
        if kind:
            out.append({"action": kind, "target": {"entity_id": sw if len(sw) > 1 else sw[0]}})
    return out


def _extras(spec, lights, labels):
    """Validate the 'also control' list into (lights, switches)."""
    al, asw = [], []
    for e in (spec.get("also") or []):
        if not isinstance(e, str) or e not in lights or not e.startswith(("light.", "switch.")):
            raise SpecError("One of the extra devices isn't in the list.")
        if e == spec.get("light") or e in al or e in asw:
            continue
        (asw if e.startswith("switch.") else al).append(e)
        n = lights.get(e) if isinstance(lights, dict) else None
        labels[e] = n or e
    if len(al) + len(asw) > 10:
        raise SpecError("That's a lot of extra devices. Keep it to 10 or fewer.")
    return al, asw


def validate(spec, switch, lights):
    """Return a clean spec or raise SpecError."""
    if switch is None:
        raise SpecError("Unknown switch.")
    if switch["kind"] == "zwave":
        return validate_zw(spec, switch, lights)
    if switch["kind"] != "zha":
        raise SpecError("This kind of switch can't be edited.")
    if not switch.get("ieee"):
        raise SpecError("This switch has no IEEE address on record.")
    button = spec.get("button")
    if button not in BUTTON_LABELS:
        raise SpecError("Pick a button.")
    light = spec.get("light")
    if not light or light not in lights or not light.startswith(("light.", "area:")):
        raise SpecError("Pick a light from the list.")

    tap = spec.get("tap") or {"action": "none"}
    double = spec.get("double") or {"action": "none"}
    hold = spec.get("hold") or {"action": "none"}
    clean = {"button": button, "light": light, "tap": {"action": "none"}, "double": {"action": "none"},
             "hold": {"action": "none"}}
    labels = {}

    def name_of(l):
        n = lights.get(l) if isinstance(lights, dict) else None
        labels[l] = n or l
    name_of(light)
    clean["also_lights"], clean["also_switches"] = _extras(spec, lights, labels)

    def simple(a, what, allow_step=True):
        k = a.get("action", "none")
        if k not in ("none", "on", "on_plain", "off", "set", "step"):
            raise SpecError(f"Unknown {what} action.")
        out = {"action": k}
        if k in ("on", "set"):
            out["pct"] = _int(a.get("pct", 100), f"{what.capitalize()} brightness", 1, 100)
            if a.get("kelvin") not in (None, ""):
                out["kelvin"] = _int(a["kelvin"], f"{what.capitalize()} color temperature", KELVIN_MIN, KELVIN_MAX)
        if k == "off" and a.get("fade") not in (None, "", 0):
            out["fade"] = _int(a["fade"], f"{what.capitalize()} fade-out time", 1, 300)
        if k == "step":
            st = _int(a.get("pct", 25 if button != "down" else -25), f"{what.capitalize()} step", -100, 100)
            if st == 0:
                raise SpecError(f"{what.capitalize()} step can't be 0.")
            out["pct"] = st
        return out

    def either(a, what):
        if a.get("action") != "by_mode":
            return simple(a, what)
        rows, seen = [], set()
        for r in (a.get("rows") or []):
            m = r.get("mode")
            if m not in MODES:
                raise SpecError("Pick a house mode for each row.")
            if m in seen:
                raise SpecError(f"{MODES[m]} is listed twice. The first row would always win.")
            seen.add(m)
            if "other" in seen and m != "other":
                raise SpecError("The \"any other time\" row has to be the last one, or it would always win.")
            rl = r.get("light") or light
            if rl not in lights:
                raise SpecError(f"Pick a light for the {MODES[m]} row.")
            name_of(rl)
            row = simple(r, f"{MODES[m]} row")
            if row["action"] in ("none", "step"):
                raise SpecError(f"The {MODES[m]} row needs to turn the light on or off.")
            row["mode"], row["light"] = m, rl
            rows.append(row)
        if not rows:
            raise SpecError(f"Add at least one house-mode row to the {what}.")
        return {"action": "by_mode", "rows": rows}

    clean["tap"] = either(tap, "tap")
    clean["double"] = either(double, "double tap")
    clean["labels"] = labels
    t = clean["tap"]["action"]
    d = clean["double"]["action"]
    h = hold.get("action", "none")
    if h not in ("none", "ramp", "on", "on_plain", "off", "set"):
        raise SpecError("Unknown hold action.")
    if h == "ramp" and button not in ("up", "down"):
        raise SpecError("Only the Brighter and Dimmer buttons can ramp.")
    if h == "ramp" and light.startswith("area:"):
        raise SpecError("A ramp needs one light, not a whole room.")
    clean["hold"]["action"] = h
    if h in ("on", "set"):
        clean["hold"]["pct"] = _int(hold.get("pct", 100), "Hold brightness", 1, 100)
    if h == "ramp":
        clean["hold"]["rate"] = _int(hold.get("rate", 25), "Ramp speed", 5, 100)
        if button == "down":
            clean["hold"]["floor"] = _int(hold.get("floor", 1), "Dim floor", 1, 50)

    if t == "none" and d == "none" and h == "none":
        raise SpecError("Give the button something to do: a tap, a double tap, a hold, or a mix.")
    return clean


def _is_up(spec):
    if spec.get("zw"):
        return spec["hold"].get("direction") == "up"
    return spec["button"] == "up"


def _what(l, labels):
    if l.startswith("area:"):
        return "all the lights in " + (labels or {}).get(l, l[5:]).replace("All lights in ", "")
    return (labels or {}).get(l) or l


def describe(spec):
    """Plain-English summary used in the preview and in the automation description."""
    labels = spec.get("labels") or {}

    def one(a):
        k = a["action"]
        kel = f", {a['kelvin']} K" if a.get("kelvin") else ""
        if k == "by_mode":
            rows = []
            for r in a["rows"]:
                what = _what(r["light"], labels)
                lead = MODES[r["mode"]] if r["mode"] == "other" else MODES[r["mode"]]
                if r["action"] == "off":
                    fade = f" over {r['fade']} seconds" if r.get("fade") else ""
                    rows.append(f"{lead}: turn {what} off{fade}")
                elif r["action"] == "on_plain":
                    rows.append(f"{MODES[r['mode']]}: turn {what} on")
                else:
                    kk = f", {r['kelvin']} K" if r.get("kelvin") else ""
                    rows.append(f"{MODES[r['mode']]}: {what} at {r['pct']}%{kk}")
            tail = "" if any(r["mode"] == "other" for r in a["rows"]) else "; no matching mode: nothing happens"
            return "depends on the house mode (" + "; ".join(rows) + tail + ")"
        if k == "on_plain":
            return "turn the light on"
        if k == "on":
            return f"turn the light on at {a.get('pct', 100)}%{kel}"
        if k == "set":
            return f"set the light to {a['pct']}%{kel}"
        if k == "off":
            return "turn the light off" + (f" over {a['fade']} seconds" if a.get("fade") else "")
        if k == "step":
            return f"{'brighten' if a['pct'] > 0 else 'dim'} by {abs(a['pct'])}%"
        if k == "ramp":
            if _is_up(spec):
                return f"brighten about {a['rate']}% per second until you let go"
            return (f"dim about {a['rate']}% per second until you let go "
                    f"(it stops at {a['floor']}% and never turns the light off)")
        return None
    parts = []
    t, h = one(spec["tap"]), one(spec["hold"])
    if t:
        parts.append(f"Tap: {t}.")
    d = one(spec["double"]) if spec.get("double") else None
    if d:
        parts.append(f"Double tap: {d}.")
    if h:
        parts.append(f"Hold: {h}.")
    names = [labels.get(e, e) for e in (spec.get("also_lights") or []) + (spec.get("also_switches") or [])]
    if names:
        parts.append("Also controls: " + ", ".join(names) + ".")
    return " ".join(parts)


def build(spec, switch_name, ieee):
    """Return the automation config dict for a validated spec."""
    btn, light = spec["button"], spec["light"]
    triggers, choices = [], []

    def trig(tid, command):
        triggers.append({"trigger": "event", "event_type": "zha_event",
                         "event_data": {"device_ieee": ieee, "command": command}, "id": tid})

    def add_press(name, command, a):
        if a["action"] == "none":
            return
        trig(name, command)
        cond = {"condition": "trigger", "id": name}
        if a["action"] == "by_mode":
            for r in a["rows"]:
                act = _light_action(r["action"], pct=r.get("pct"), kelvin=r.get("kelvin"), transition=r.get("fade"))
                conds = [cond]
                if r["mode"] != "other":
                    conds.append({"condition": "state", "entity_id": f"input_boolean.{r['mode']}_mode", "state": "on"})
                choices.append({"conditions": conds, "sequence": _acts(act, spec, r["light"])})
            return
        act = _light_action(a["action"], pct=a.get("pct"), step=a.get("pct"), kelvin=a.get("kelvin"),
                            transition=0.3 if a["action"] == "step" else a.get("fade"))
        choices.append({"conditions": [cond], "sequence": _acts(act, spec, light)})

    add_press("tap", f"{btn}_short_release", spec["tap"])
    add_press("double", f"{btn}_double_press", spec.get("double") or {"action": "none"})

    h = spec["hold"]
    ramps = h["action"] == "ramp"
    if h["action"] != "none":
        trig("hold", f"{btn}_hold")
        hold_cond = {"condition": "trigger", "id": "hold"}
        if ramps:
            step = max(1, round(h["rate"] * EVENT_GAP))
            if btn == "up":
                act = _light_action("step", step=step, transition=EVENT_GAP)
                choices.append({"conditions": [hold_cond], "sequence": [_with_target(act, light)]})
            else:
                is_on = {"condition": "state", "entity_id": light, "state": "on"}
                above = round(255 * step / 100)
                down = _light_action("step", step=-step, transition=EVENT_GAP)
                low = _light_action("set", pct=h["floor"], transition=EVENT_GAP)
                choices.append({"conditions": [hold_cond, is_on,
                                               {"condition": "numeric_state", "entity_id": light,
                                                "attribute": "brightness", "above": above}],
                                "sequence": [_with_target(down, light)]})
                choices.append({"conditions": [hold_cond, is_on],
                                "sequence": [_with_target(low, light)]})
        else:
            act = _light_action(h["action"], pct=h.get("pct"))
            choices.append({"conditions": [hold_cond], "sequence": _acts(act, spec, light)})

    cfg = {
        "alias": f"{switch_name} - {BUTTON_LABELS[btn]}",
        "description": f"{MARKER}. {describe(spec)}",
        "mode": "queued" if ramps else "single",
    }
    if ramps:
        cfg["max"] = 3
    cfg["triggers"] = triggers
    cfg["conditions"] = []
    cfg["actions"] = [{"choose": choices}]
    return cfg


def automation_id(ieee, btn):
    """Stable id for the automation this app owns for one button. Always starts with sp_."""
    return "sp_" + re.sub(r"[^0-9a-f]", "", ieee.lower()) + "_" + btn



# ---------- Z-Wave remotes (Step 4c) ----------
RAMP_MAX_STEPS = 19  # about 15 s at 0.8 s a step: the cap if a "released" message is ever lost


def validate_zw(spec, switch, lights):
    buttons = {b["key"]: b for b in switch.get("buttons", [])}
    key = str(spec.get("button"))
    if key not in buttons:
        raise SpecError("Pick a button.")
    b = buttons[key]
    light = spec.get("light")
    if not light or light not in lights or not light.startswith(("light.", "area:")):
        raise SpecError("Pick a light from the list.")
    labels = {}
    al, asw = _extras(spec, lights, labels)
    if isinstance(lights, dict):
        labels[light] = lights.get(light) or light
    clean = {"zw": True, "also_lights": al, "also_switches": asw, "labels": labels, "button": key, "entity": b["entity_id"], "light": light,
             "tap": {"action": "none"}, "double": {"action": "none"}, "hold": {"action": "none"}}

    def simple(name, src, label):
        src = src or {"action": "none"}
        a = src.get("action", "none")
        if a not in ("none", "on", "on_plain", "off", "set", "step"):
            raise SpecError(f"Unknown {label} action.")
        if a != "none" and name not in b["caps"]:
            raise SpecError(f"This button can't do a {label} on this remote.")
        out = {"action": a}
        if a in ("on", "set"):
            out["pct"] = _int(src.get("pct", 100), f"{label.capitalize()} brightness", 1, 100)
        if a == "step":
            st = _int(src.get("pct", 25), f"{label.capitalize()} step", -100, 100)
            if st == 0:
                raise SpecError(f"{label.capitalize()} step can't be 0.")
            out["pct"] = st
        clean[name] = out

    simple("tap", spec.get("tap"), "tap")
    simple("double", spec.get("double"), "double tap")

    hold = spec.get("hold") or {"action": "none"}
    h = hold.get("action", "none")
    if h not in ("none", "ramp", "on", "on_plain", "off", "set"):
        raise SpecError("Unknown hold action.")
    if h == "ramp" and light.startswith("area:"):
        raise SpecError("A ramp needs one light, not a whole room.")
    if h != "none" and "hold" not in b["caps"]:
        raise SpecError("This button can't do a hold on this remote.")
    clean["hold"]["action"] = h
    if h in ("on", "set"):
        clean["hold"]["pct"] = _int(hold.get("pct", 100), "Hold brightness", 1, 100)
    if h == "ramp":
        d = hold.get("direction", "up")
        if d not in ("up", "down"):
            raise SpecError("Pick brighten or dim for the hold.")
        clean["hold"]["direction"] = d
        clean["hold"]["rate"] = _int(hold.get("rate", 25), "Ramp speed", 5, 100)
        if d == "down":
            clean["hold"]["floor"] = _int(hold.get("floor", 1), "Dim floor", 1, 50)
    if all(clean[k]["action"] == "none" for k in ("tap", "double", "hold")):
        raise SpecError("Give the button something to do: a tap, a double tap, a hold, or a mix.")
    return clean


def automation_id_zw(entity):
    return "sp_zw_" + re.sub(r"[^a-z0-9_]", "", entity.split(".", 1)[1].lower())[:50]


def build_zw(spec, switch_name):
    """Automation for a Z-Wave button. Listens to the button's own event entity (event.received)."""
    ent, light = spec["entity"], spec["light"]
    triggers, choices = [], []

    def trig(tid, event_type):
        triggers.append({"trigger": "event.received", "target": {"entity_id": ent},
                         "options": {"event_type": [event_type]}, "id": tid})

    for name, etype in (("tap", "KeyPressed"), ("double", "KeyPressed2x")):
        a = spec[name]
        if a["action"] == "none":
            continue
        trig(name, etype)
        act = _light_action(a["action"], pct=a.get("pct"), step=a.get("pct"),
                            transition=0.3 if a["action"] == "step" else None)
        choices.append({"conditions": [{"condition": "trigger", "id": name}],
                        "sequence": _acts(act, spec, light)})

    h = spec["hold"]
    ramps = h["action"] == "ramp"
    if h["action"] != "none":
        trig("hold", "KeyHeldDown")
        hold_cond = {"condition": "trigger", "id": "hold"}
        if ramps:
            trig("release", "KeyReleased")  # in restart mode this stops the loop below
            step = max(1, round(h["rate"] * EVENT_GAP))
            wait = {"delay": {"milliseconds": int(EVENT_GAP * 1000)}}
            if h["direction"] == "up":
                body = [_with_target(_light_action("step", step=step, transition=EVENT_GAP), light), wait]
            else:
                is_on = {"condition": "state", "entity_id": light, "state": "on"}
                above = round(255 * step / 100)
                body = [{"choose": [
                    {"conditions": [is_on, {"condition": "numeric_state", "entity_id": light,
                                            "attribute": "brightness", "above": above}],
                     "sequence": [_with_target(_light_action("step", step=-step, transition=EVENT_GAP), light)]},
                    {"conditions": [is_on],
                     "sequence": [_with_target(_light_action("set", pct=h["floor"], transition=EVENT_GAP), light)]},
                ]}, wait]
            choices.append({"conditions": [hold_cond],
                            "sequence": [{"repeat": {"count": RAMP_MAX_STEPS, "sequence": body}}]})
        else:
            act = _light_action(h["action"], pct=h.get("pct"))
            choices.append({"conditions": [hold_cond], "sequence": _acts(act, spec, light)})

    cfg = {
        "alias": f"{switch_name} - Button {spec['button']}",
        "description": f"{MARKER}. {describe(spec)}",
        "mode": "restart" if ramps else "single",
        "triggers": triggers,
        "conditions": [],
        "actions": [{"choose": choices}],
    }
    return cfg


# ---------- tiny YAML writer (no PyYAML needed) ----------
_PLAIN = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ./\-]*$")
_RESERVED = {"true", "false", "yes", "no", "on", "off", "null", "y", "n", "~"}


def _scalar(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v)
    if _PLAIN.match(s) and s.lower() not in _RESERVED and not s.endswith(" "):
        return s
    return json.dumps(s, ensure_ascii=False)


def to_yaml(obj, indent=0):
    pad = " " * indent
    lines = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, dict) and v:
                lines.append(f"{pad}{k}:")
                lines += to_yaml(v, indent + 2)
            elif isinstance(v, list) and v:
                lines.append(f"{pad}{k}:")
                lines += to_yaml(v, indent + 2)
            elif isinstance(v, (dict, list)):
                lines.append(f"{pad}{k}: {'{}' if isinstance(v, dict) else '[]'}")
            else:
                lines.append(f"{pad}{k}: {_scalar(v)}")
    else:  # list
        for item in obj:
            if isinstance(item, dict) and item:
                sub = to_yaml(item, indent + 2)
                sub[0] = pad + "- " + sub[0].lstrip()
                lines += sub
            elif isinstance(item, list) and item:
                sub = to_yaml(item, indent + 2)
                sub[0] = pad + "- " + sub[0].lstrip()
                lines += sub
            else:
                lines.append(f"{pad}- {_scalar(item) if not isinstance(item, (dict, list)) else ('{}' if isinstance(item, dict) else '[]')}")
    return lines
