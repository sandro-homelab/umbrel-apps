"""Builds the dashboard data. Read-only: GETs and read-only websocket commands."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import history
from ha_client import Client, HAError

MARKER = "managed-by: switch-programmer"
SIMPLE_DATA = {"brightness_pct", "brightness_step_pct", "transition"}

# Hue dimmer buttons in the order they sit on the remote.
DIMMER_BUTTONS = [("on", "On"), ("up", "Brighter"), ("down", "Dimmer"), ("off", "Off")]
# Seen live on 12-08-2026 on two dimmers. On and Off are expected to
# follow the same pattern (on_*, off_*) but haven't been pressed yet. See STEP1-FINDINGS.md.
SEEN_LIVE = {"up", "down"}
DEVICE_TRIGGER_BUTTON = {"turn_on": "on", "turn_off": "off", "dim_up": "up", "dim_down": "down"}


# Z-Wave remotes. What each model really sends (captured live on 12-08-2026, see STEP1-FINDINGS.md):
# S2 (MR40Z): tap, double tap, hold, release on every button. Keyfob (FGKF-601): scenes 1-6 tap and
# hold (no double tap); scenes 7-12 plain press only.
# Keyfob shapes, confirmed live 12-08-2026: always show the shape next to the number.
FOB_SHAPES = {"1": "square", "2": "circle", "3": "cross", "4": "triangle", "5": "minus", "6": "plus"}
ZW_TESTED = {"MR40Z": {"3", "4"}, "FGKF-601": {"1", "2", "3", "4", "5", "6"}}


def _scene_number(eid):
    """Scene number from an event entity id. HA names the first two buttons of some remotes
    "upper paddle" and "lower paddle" instead of "scene 001" and "scene 002"."""
    m = re.search(r"_scene_0*(\d+)$", eid)
    if m:
        return m.group(1)
    if eid.endswith("_upper_paddle"):
        return "1"
    if eid.endswith("_lower_paddle"):
        return "2"
    return None


PADDLES = {"1": "upper paddle", "2": "lower paddle"}


def _zw_buttons(model, event_entities):
    out = []
    for eid in sorted(event_entities):
        n = _scene_number(eid)
        if n is None:
            continue
        caps = ["tap"]
        if model == "FGKF-601":
            if int(n) <= 6:
                caps.append("hold")
        else:
            caps += ["double", "hold"]
        label = f"Button {n}"
        if model == "FGKF-601" and n in FOB_SHAPES:
            label += f" ({FOB_SHAPES[n]})"
        elif model == "MR40Z" and n in PADDLES:
            label += f" ({PADDLES[n]})"
        out.append({"key": n, "label": label, "entity_id": eid, "caps": caps,
                    "seen": n in ZW_TESTED.get(model, set())})
    return sorted(out, key=lambda b: int(b["key"]))


def _epoch(s):
    """ISO string -> epoch seconds. Naive strings (ZHA last_seen) are local time."""
    if not s or s in ("unknown", "unavailable"):
        return None
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _is_switch(dev, zha_by_dev, ents_by_dev):
    if dev["id"] in zha_by_dev and str(zha_by_dev[dev["id"]].get("model", "")).startswith("RWL"):
        return "zha"
    idents = {i[0] for i in dev.get("identifiers", []) if i}
    if "zwave_js" in idents:
        evs = [e for e in ents_by_dev.get(dev["id"], [])
               if e["entity_id"].startswith("event.") and e["platform"] == "zwave_js"]
        if evs:
            return "zwave"
    return None


def _health(kind, d):
    cfg = history.settings()
    LOW, CRITICAL = cfg["low"], cfg["critical"]
    level, label, notes = "ok", "OK", []
    bat = d.get("battery")
    if kind == "zha":
        if not d["available"]:
            return "bad", "Offline", ["Not reporting to Home Assistant. Check the battery or re-pair it."]
        if bat is None:
            level, label = "warn", "Battery unknown"
            notes.append("Battery reading is missing even though the switch is online.")
        if d.get("last_seen") and level == "ok":
            quiet_h = (time.time() - d["last_seen"]) / 3600
            if quiet_h > cfg["quiet_hours"]:
                level, label = "warn", "Quiet"
                notes.append(f"Nothing heard from it for {quiet_h:.0f} hours. "
                             "A press should wake it. If it stays quiet, check the battery.")
        if d.get("lqi") is not None and d["lqi"] < 50:
            level, label = "warn", "Weak signal"
            notes.append("Signal quality is low.")
    else:
        ns = d.get("node_status")
        if ns in ("dead", "unavailable"):
            return "bad", "Offline", [f"Z-Wave node reports '{ns}'."]
        if ns == "asleep":
            notes.append("Asleep is normal for a battery remote.")
    if bat is not None:
        if bat <= CRITICAL:
            level, label = "bad", "Battery critical"
            notes.append(f"Battery is at {bat:.0f}%. Replace it soon.")
        elif bat <= LOW and level != "bad":
            level, label = "warn", "Battery low"
            notes.append(f"Battery is at {bat:.0f}%.")
    return level, label, notes


def _classify(cfg):
    """Can the editor represent this automation exactly? (Conservative.)"""
    reasons = []
    if cfg.get("conditions"):
        reasons.append("has conditions")
    for act in cfg.get("actions") or []:
        name = act.get("action")
        if name in ("light.turn_on", "light.turn_off"):
            extra = set((act.get("data") or {}).keys()) - SIMPLE_DATA
            if extra:
                reasons.append("uses " + ", ".join(sorted(extra)))
            tg = act.get("target") or {}
            if sum(len(v) if isinstance(v, list) else 1 for v in tg.values()) > 1:
                reasons.append("several targets")
        else:
            key = str(next((k for k in act if k not in ("metadata", "alias")), "custom"))
            reasons.append({
                "if": "has if/then branches",
                "choose": "has several branches (choose)",
                "repeat": "repeats steps",
                "delay": "has a delay",
                "wait_template": "waits for a condition",
                "wait_for_trigger": "waits for another trigger",
                "parallel": "runs steps in parallel",
                "variables": "uses variables",
            }.get(key, f"has a custom '{key}' step"))
    return (not reasons), sorted(set(reasons))


def _target_styles(cfg):
    styles = set()
    for act in cfg.get("actions") or []:
        styles |= set((act.get("target") or {}).keys())
    return sorted(styles)


def collect():
    c = Client()
    ws = c.ws()
    try:
        zha = ws.call(type="zha/devices")
        devs = ws.call(type="config/device_registry/list")
        ents = ws.call(type="config/entity_registry/list")
    finally:
        ws.close()
    states = {s["entity_id"]: s for s in c.get("/api/states")}

    zha_by_dev = {z["device_reg_id"]: z for z in zha}
    ents_by_dev = {}
    for e in ents:
        if e.get("device_id"):
            ents_by_dev.setdefault(e["device_id"], []).append(e)

    switches, by_id = [], {}
    for dev in devs:
        kind = _is_switch(dev, zha_by_dev, ents_by_dev)
        if not kind:
            continue
        mine = ents_by_dev.get(dev["id"], [])
        # battery: first enabled sensor whose device_class is battery
        battery = None
        voltage = None
        battery_entity = None
        for e in mine:
            st = states.get(e["entity_id"])
            if e["entity_id"].startswith("sensor.") and st and st["attributes"].get("device_class") == "battery":
                battery_entity = e["entity_id"]
                battery = _num(st["state"])
                voltage = _num(st["attributes"].get("battery_voltage"))
                break
        node_status = None
        if kind == "zwave":
            for e in mine:
                if e["entity_id"].endswith("_node_status") and states.get(e["entity_id"]):
                    node_status = states[e["entity_id"]]["state"]
        event_ents = [e["entity_id"] for e in mine if e["entity_id"].startswith("event.")]
        last_press = max([_epoch(states[x]["state"]) or 0 for x in event_ents if x in states] or [0]) or None
        z = zha_by_dev.get(dev["id"], {})
        d = {
            "id": dev["id"],
            "name": dev.get("name_by_user") or dev.get("name") or "Unnamed",
            "model": dev.get("model"),
            "kind": kind,
            "integration": "ZHA (Zigbee)" if kind == "zha" else "Z-Wave JS",
            "ieee": z.get("ieee"),
            "available": bool(z.get("available")) if kind == "zha" else (node_status not in ("dead", "unavailable")),
            "battery": battery,
            "voltage": voltage,
            "battery_known": battery is not None,
            "battery_entity": battery_entity,
            "lqi": z.get("lqi"),
            "rssi": z.get("rssi"),
            "last_seen": _epoch(z.get("last_seen")) if kind == "zha" else None,
            "last_press": last_press,
            "node_status": node_status,
            "event_entities": event_ents,
            "automations": [],
            "buttons": [{"key": k, "label": lab, "seen": k in SEEN_LIVE}
                        for k, lab in DIMMER_BUTTONS] if kind == "zha"
                       else _zw_buttons(dev.get("model"), event_ents),
        }
        d["health"] = dict(zip(("level", "label", "notes"), _health(kind, d)))
        switches.append(d)
        by_id[dev["id"]] = d

    # ---- automations ----
    autos = [s for s in states.values() if s["entity_id"].startswith("automation.")]

    def read(s):
        cid = s["attributes"].get("id")
        try:
            return s, c.get(f"/api/config/automation/config/{cid}"), None
        except HAError as e:
            return s, None, str(e)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(read, autos))

    ev_owner = {x: d["id"] for d in switches for x in d["event_entities"]}
    ieee_owner = {d["ieee"]: d["id"] for d in switches if d["ieee"]}
    unreadable = []
    for s, cfg, err in results:
        a = s["attributes"]
        if cfg is None:
            unreadable.append({"entity_id": s["entity_id"], "alias": a.get("friendly_name"),
                               "state": s["state"], "reason": err})
            continue
        owners, summ, bindings = set(), [], []
        for t in cfg.get("triggers") or cfg.get("trigger") or []:
            kind = t.get("trigger") or t.get("platform")
            if kind == "device" and t.get("device_id") in by_id:
                owners.add(t["device_id"])
                summ.append(f"{t.get('type')} / {t.get('subtype', '')}".strip(" /"))
                btn = DEVICE_TRIGGER_BUTTON.get(t.get("subtype"))
                sc = re.search(r"Scene (\d+)", str(t.get("subtype", "")))
                if sc and by_id[t["device_id"]]["kind"] == "zwave":
                    btn = str(int(sc.group(1)))
                if btn:
                    bindings.append({"device": t["device_id"], "button": btn})
            elif kind == "event":
                ie = (t.get("event_data") or {}).get("device_ieee")
                if ie in ieee_owner:
                    owners.add(ieee_owner[ie])
                    cmd = (t.get("event_data") or {}).get("command", "zha_event")
                    summ.append(cmd)
                    if cmd.split("_")[0] in ("on", "off", "up", "down"):
                        bindings.append({"device": ieee_owner[ie], "button": cmd.split("_")[0]})
            else:
                blob = json.dumps(t)
                for eid, did in ev_owner.items():
                    if eid in blob:
                        owners.add(did)
                        summ.append(eid.split(".", 1)[1])
                        sc = _scene_number(eid)
                        if sc:
                            bindings.append({"device": did, "button": sc})
        if not owners:
            continue
        editable, reasons = _classify(cfg)
        row = {
            "entity_id": s["entity_id"], "alias": cfg.get("alias") or a.get("friendly_name"),
            "state": s["state"], "mode": cfg.get("mode"),
            "triggers": summ, "editable": editable, "reasons": reasons,
            "targets": _target_styles(cfg),
            "bindings": bindings,
            "managed": str(cfg.get("description", "")).startswith(MARKER),
        }
        for did in owners:
            by_id[did]["automations"].append(row)

    # An old automation counts as "replaced" only when automations made here cover EVERY button it binds.
    for d in switches:
        mine = {(b["device"], b["button"]): a["alias"] for a in d["automations"] if a["managed"] for b in a["bindings"]}
        for a in d["automations"]:
            a["replaced_by"] = None
            a["replaced_aliases"] = []
            if not a["managed"] and a["bindings"]:
                keys = {(b["device"], b["button"]) for b in a["bindings"]}
                if all(k in mine for k in keys):
                    names = sorted({mine[k] for k in keys})
                    a["replaced_aliases"] = names
                    a["replaced_by"] = " and ".join(names)
    history.record(switches)
    tr = history.trends()
    for d in switches:
        d["trend"] = tr.get(d["id"])
    order = {"bad": 0, "warn": 1, "ok": 2}
    switches.sort(key=lambda d: (order[d["health"]["level"]], d["name"].lower()))
    attention = sum(1 for d in switches if d["health"]["level"] != "ok")
    return {
        "generated": time.time(),
        "switches": switches,
        "unreadable": unreadable,
        "settings": history.settings(),
        "counts": {"switches": len(switches), "attention": attention,
                   "automations": sum(len(d["automations"]) for d in switches),
                   "unreadable": len(unreadable)},
    }


def lights():
    """Lights the editor can offer, with their room. Read-only."""
    c = Client()
    ws = c.ws()
    try:
        areas = {a["area_id"]: a["name"] for a in ws.call(type="config/area_registry/list")}
        devs = {d["id"]: d for d in ws.call(type="config/device_registry/list")}
        ents = ws.call(type="config/entity_registry/list")
    finally:
        ws.close()
    states = {s["entity_id"]: s for s in c.get("/api/states") if s["entity_id"].startswith(("light.", "switch."))}
    out = []
    for e in ents:
        eid = e["entity_id"]
        if not eid.startswith(("light.", "switch.")) or e.get("disabled_by") or e.get("hidden_by") or eid not in states:
            continue
        if eid.startswith("switch.") and e.get("entity_category"):  # child locks, config switches
            continue
        name = states[eid]["attributes"].get("friendly_name") or eid
        if "segment" in name.lower():  # Govee strip segments clutter the list
            continue
        area_id = e.get("area_id") or (devs.get(e.get("device_id")) or {}).get("area_id")
        out.append({"entity_id": eid, "name": name, "area": areas.get(area_id, "No room"),
                    "state": states[eid]["state"], "kind": "switch" if eid.startswith("switch.") else "light"})
    out.sort(key=lambda x: (x["area"] == "No room", x["area"].lower(), x["name"].lower()))
    rooms = [{"entity_id": "area:" + aid, "name": f"All lights in {nm}", "area": "Whole rooms", "state": ""}
             for aid, nm in sorted(areas.items(), key=lambda kv: kv[1].lower())]
    return rooms + out
