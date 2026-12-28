"""Step 4b: the guarded save path.

Rules (each one is enforced in code, not just promised):
- Off unless SWITCH_PROGRAMMER_WRITE=1 (env var or .env). Default is off.
- Only automations whose id starts with "sp_" can be written (ha_client.Client.write enforces it).
- The server rebuilds the automation itself from the spec, and checks it matches the YAML
  the person confirmed (sha256). The browser can't slip in different content.
- Before every write: re-read the live automation. If it changed since the person looked,
  or it isn't ours (no marker), refuse.
- The old version (or a "was new" note) goes to backups/ and is committed to git first.
  If the backup fails, nothing is written.
- After the write: confirm the automation loaded (not unavailable). If not, roll back.
"""
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

import builder
from ha_client import Client, HAError, setting

BACKUPS = (Path(os.environ["SP_DATA"]) / "backups" if os.environ.get("SP_DATA")
           else Path(__file__).resolve().parent.parent / "backups")
CSRF = secrets.token_urlsafe(32)  # new every time the server starts


def write_enabled():
    return setting("SWITCH_PROGRAMMER_WRITE").strip() == "1"


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def yaml_sha(cfg):
    return hashlib.sha256("\n".join(builder.to_yaml(cfg)).encode()).hexdigest()[:16]


def read_existing(aid, client=None):
    """Return the live config of one of our automations, or None if it doesn't exist."""
    c = client or Client()
    try:
        return c.get(f"/api/config/automation/config/{aid}")
    except HAError as e:
        if e.code == 404:
            return None
        raise


def _is_ours(cfg):
    return builder.MARKER in (cfg.get("description") or "")


def inspect(cfg, aid, other_aliases, block_reason=None):
    """What a save would do right now. Used by the preview so the person sees it first."""
    existing = read_existing(aid)
    info = {"automation_id": aid, "yaml_sha": yaml_sha(cfg), "existing_sha": None,
            "will": "create", "blocked": None}
    if existing is not None:
        info["existing_sha"] = sha(existing)
        if _is_ours(existing):
            info["will"] = "replace"
        else:
            info["blocked"] = "An automation with this id exists but wasn't made by this app."
    if block_reason:
        info["blocked"] = block_reason
    elif cfg["alias"] in other_aliases:
        info["blocked"] = (f"Another automation is already named \"{cfg['alias']}\". "
                           "Replacing existing automations comes in Step 5.")
    return info


def _backup(aid, old):
    BACKUPS.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{aid}.{stamp}.json"
    body = old if old is not None else {"_note": "did not exist before this save"}
    (BACKUPS / name).write_text(json.dumps(body, indent=2, sort_keys=True) + "\n")
    if not (BACKUPS / ".git").is_dir():
        return name
    try:
        subprocess.run(["git", "-C", str(BACKUPS), "add", name], check=True, capture_output=True, timeout=20)
        subprocess.run(["git", "-C", str(BACKUPS), "commit", "-q", "-m", f"Backup before saving {aid}"],
                       check=True, capture_output=True, timeout=20)
    except (subprocess.SubprocessError, OSError):
        raise HAError("Couldn't save the backup, so nothing was changed.") from None
    return name


def _find_entity(aid):
    ws = Client().ws()
    try:
        for e in ws.call(type="config/entity_registry/list"):
            if e.get("platform") == "automation" and e.get("unique_id") == aid:
                return e["entity_id"]
    finally:
        ws.close()
    return None


def _loaded_ok(aid):
    """True when HA reports the automation as loaded (on or off), not unavailable."""
    for _ in range(8):
        time.sleep(0.75)
        eid = _find_entity(aid)
        if eid:
            try:
                st = Client().get(f"/api/states/{eid}")["state"]
            except HAError:
                continue
            if st in ("on", "off"):
                return eid, st
    return None, None


def save(cfg, aid, expect_yaml_sha, expect_existing_sha, other_aliases, block_reason=None):
    if not write_enabled():
        raise HAError("Saving is turned off.")
    if not re.fullmatch(r"sp_[a-z0-9_]{1,60}", aid):
        raise HAError("Bad automation id.")
    if yaml_sha(cfg) != expect_yaml_sha:
        raise HAError("What you confirmed isn't what would be saved now. Look at the preview again.")
    info = inspect(cfg, aid, other_aliases, block_reason)
    if info["blocked"]:
        raise HAError(info["blocked"])
    if info["existing_sha"] != expect_existing_sha:
        raise HAError("This automation changed in Home Assistant after you opened the preview. "
                      "Reload the preview and check it again.")
    c = Client()
    old = read_existing(aid, c)
    backup = _backup(aid, old)  # raises (and nothing is written) if it fails
    path = f"/api/config/automation/config/{aid}"
    c.write("POST", path, cfg)
    eid, state = _loaded_ok(aid)
    if not eid:  # roll back
        try:
            if old is None:
                c.write("DELETE", path)
            else:
                c.write("POST", path, old)
        except HAError:
            raise HAError("Saved, but Home Assistant couldn't load it, and the automatic undo failed. "
                          f"Your old version is in backups/{backup}.") from None
        raise HAError("Home Assistant couldn't load the new automation, so I put things back. "
                      f"Nothing is changed. (Backup: backups/{backup}.)")
    return {"saved": True, "entity_id": eid, "state": state, "backup": backup,
            "did": info["will"]}


def retire(overview, entity_id, turn_on=False):
    """Switch an OLD automation off (or back on) once this app has made its replacement.

    Allowed only when: saving is on, every button it covers is now covered by an automation made here (and currently on). It is only
    switched, never edited or deleted. The old config is saved to backups/ first.
    """
    if not write_enabled():
        raise HAError("Saving is turned off.")
    row = None
    for sw in overview["switches"]:
        for a in sw["automations"]:
            if a["entity_id"] == entity_id:
                row = a
    if (not row or row.get("managed") or not row.get("replaced_aliases")):
        raise HAError("That automation isn't one this app has replaced, so I won't touch it.")
    c = Client()
    states = {}
    for sw in overview["switches"]:
        for a in sw["automations"]:
            if a["managed"] and a["alias"] in row["replaced_aliases"]:
                states[a["alias"]] = a["state"]
    if not turn_on and (set(states) != set(row["replaced_aliases"]) or any(v != "on" for v in states.values())):
        raise HAError("The new version isn't switched on, so I won't switch the old one off.")
    st = c.get("/api/states/" + entity_id)
    cfg = c.get("/api/config/automation/config/" + st["attributes"]["id"])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{entity_id.split('.', 1)[1]}.before-{'on' if turn_on else 'off'}.{stamp}.json"
    BACKUPS.mkdir(exist_ok=True)
    (BACKUPS / name).write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n")
    try:
        if (BACKUPS / ".git").is_dir(): subprocess.run(["git", "-C", str(BACKUPS), "add", name], check=True, capture_output=True, timeout=20)
        if (BACKUPS / ".git").is_dir(): subprocess.run(["git", "-C", str(BACKUPS), "commit", "-q", "-m",
                        f"Backup before switching {'on' if turn_on else 'off'} {entity_id}"],
                       check=True, capture_output=True, timeout=20)
    except (subprocess.SubprocessError, OSError):
        raise HAError("Couldn't save the backup, so nothing was changed.") from None
    c.set_automation_enabled(entity_id, turn_on)
    time.sleep(1.0)
    now = c.get("/api/states/" + entity_id)["state"]
    if now != ("on" if turn_on else "off"):
        raise HAError(f"I asked Home Assistant, but it still shows the automation as '{now}'. Check it there.")
    return {"entity_id": entity_id, "state": now, "backup": name}
