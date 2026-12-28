"""Step 5: read an existing simple remote automation and work out what the editor should start with.

Read-only. Only plain "tap a button, turn one light (or one room) on or off" automations are
importable. Anything with conditions, branches, colors, delays or several targets is refused
with a plain reason, and stays exactly as it is.
"""
import re

from ha_client import Client, HAError

ZHA_TAP = {"turn_on": "on", "turn_off": "off", "dim_up": "up", "dim_down": "down"}
SIMPLE_DATA = {"brightness_pct", "transition"}


class ImportError_(ValueError):
    """Safe to show."""


def _one(v):
    if isinstance(v, list):
        if len(v) != 1:
            raise ImportError_("It controls several lights at once.")
        return v[0]
    return v


def _device_light(device_id):
    ws = Client().ws()
    try:
        ents = ws.call(type="config/entity_registry/list")
    finally:
        ws.close()
    found = [e["entity_id"] for e in ents
             if e.get("device_id") == device_id and e["entity_id"].startswith("light.") and not e.get("disabled_by")]
    if len(found) != 1:
        raise ImportError_("It controls a device with more than one light, so I can't tell which one you mean.")
    return found[0]


def analyze(overview, entity_id, known):
    """Return {switch_id, button, light, tap, notes, old}. Raises ImportError_ with a safe message."""
    sw = row = None
    for s in overview["switches"]:
        for a in s["automations"]:
            if a["entity_id"] == entity_id:
                sw, row = s, a
    if not row:
        raise ImportError_("That automation isn't on any of your switches.")
    if row.get("managed"):
        raise ImportError_("That one was made by this app already.")
    if not row["editable"]:
        raise ImportError_("It's too complex to rebuild safely: " + "; ".join(row["reasons"]) + ". It stays as it is.")
    if row.get("replaced_by"):
        raise ImportError_(f"It's already replaced by \"{row['replaced_by']}\".")

    c = Client()
    st = c.get("/api/states/" + entity_id)
    cfg = c.get("/api/config/automation/config/" + st["attributes"]["id"])
    trigs = cfg.get("triggers") or cfg.get("trigger") or []
    acts = cfg.get("actions") or cfg.get("action") or []
    if len(trigs) != 1 or len(acts) != 1:
        raise ImportError_("It has more than one trigger or action.")
    t, a = trigs[0], acts[0]
    notes = []

    # ---- which button, which kind of press ----
    if (t.get("trigger") or t.get("platform")) != "device" or t.get("device_id") != sw["id"]:
        raise ImportError_("Its trigger isn't a simple button press on this switch.")
    if sw["kind"] == "zha":
        if t.get("type") != "remote_button_short_press" or t.get("subtype") not in ZHA_TAP:
            raise ImportError_("It isn't a plain tap on one of the four buttons.")
        button = ZHA_TAP[t["subtype"]]
    else:
        m = re.search(r"Scene 0*(\d+)$", str(t.get("subtype", "")))
        if t.get("type") != "event.value_notification.central_scene" or not m:
            raise ImportError_("Its trigger isn't a plain press on a numbered button.")
        button = str(int(m.group(1)))
        notes.append("The old automation fires on every kind of press on this button (tap, hold and release). "
                     "The new one fires on a tap only.")
    if button not in {b["key"] for b in sw["buttons"]}:
        raise ImportError_("That button isn't on this remote.")

    # ---- what it does ----
    name = a.get("action")
    if name not in ("light.turn_on", "light.turn_off"):
        raise ImportError_("It does something other than turning a light on or off.")
    data = a.get("data") or {}
    if set(data) - SIMPLE_DATA:
        raise ImportError_("It uses extra settings (" + ", ".join(sorted(set(data) - SIMPLE_DATA)) + ").")
    if "transition" in data:
        notes.append(f"The old one fades over {data['transition']} s. The new one doesn't.")
    if name == "light.turn_off":
        tap = {"action": "off"}
    elif "brightness_pct" in data:
        tap = {"action": "on", "pct": int(data["brightness_pct"])}
    else:
        tap = {"action": "on_plain"}
        notes.append("The old one just turns the light on and leaves its brightness alone.")

    # ---- which light or room ----
    tg = a.get("target") or {}
    if len(tg) != 1:
        raise ImportError_("It has more than one kind of target.")
    kind, val = next(iter(tg.items()))
    val = _one(val)
    if kind == "entity_id":
        light = val
    elif kind == "area_id":
        light = "area:" + val
        notes.append("It controls every light in the room, so the new one does too.")
    elif kind == "device_id":
        light = _device_light(val)
        notes.append("The old one pointed at a device. The new one points at its light directly.")
    else:
        raise ImportError_("It targets something other than a light or a room.")
    if light not in known:
        raise ImportError_("The light or room it controls isn't in the list I can offer.")

    return {"switch_id": sw["id"], "button": button, "light": light, "tap": tap, "notes": notes,
            "old": {"entity_id": entity_id, "alias": row["alias"], "state": row["state"]},
            "config": {k: cfg.get(k) for k in ("alias", "triggers", "conditions", "actions", "mode")}}
