"""Step 6: a small local record of how each switch is doing, plus the alert settings.

Home Assistant only keeps about 10 days of history, so a switch that goes quiet for a month
leaves no clues. This keeps our own log in data/ (local files only, nothing secret in them).

- data/health-history.jsonl : one line per switch about every 10 minutes while the server runs.
- data/settings.json        : battery and "quiet" thresholds you can change on the dashboard.
"""
import json
import os
import time
from pathlib import Path

DATA = Path(os.environ.get("SP_DATA") or Path(__file__).resolve().parent.parent / "data")
HISTORY = DATA / "health-history.jsonl"
SETTINGS = DATA / "settings.json"
EVERY = 600            # seconds between samples per switch
KEEP_DAYS = 60
DEFAULTS = {"low": 20, "critical": 10, "quiet_hours": 24}
_last_at = {}


def settings():
    s = dict(DEFAULTS)
    try:
        saved = json.loads(SETTINGS.read_text())
        for k in DEFAULTS:
            if isinstance(saved.get(k), int):
                s[k] = saved[k]
    except (OSError, ValueError):
        pass
    return s


def save_settings(new):
    """Validate and store. Raises ValueError with a message that is safe to show."""
    out = {}
    for k in DEFAULTS:
        v = new.get(k)
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("Use whole numbers.")
        out[k] = v
    if not 1 <= out["critical"] <= 50:
        raise ValueError("Critical battery must be between 1 and 50.")
    if not out["critical"] < out["low"] <= 80:
        raise ValueError("Low battery must be above critical and at most 80.")
    if not 2 <= out["quiet_hours"] <= 720:
        raise ValueError("Quiet hours must be between 2 and 720.")
    DATA.mkdir(exist_ok=True)
    SETTINGS.write_text(json.dumps(out, indent=2) + "\n")
    return out


def record(switches, now=None):
    """Append a sample for each switch that hasn't had one recently."""
    now = now or time.time()
    lines = []
    for s in switches:
        if now - _last_at.get(s["id"], 0) < EVERY:
            continue
        _last_at[s["id"]] = now
        lines.append(json.dumps({
            "t": int(now), "id": s["id"], "name": s["name"], "ok": bool(s["available"]),
            "bat": s.get("battery"), "v": s.get("voltage"), "lqi": s.get("lqi"),
            "rssi": s.get("rssi"), "seen": s.get("last_seen")}, separators=(",", ":")))
    if lines:
        DATA.mkdir(exist_ok=True)
        with HISTORY.open("a") as f:
            f.write("\n".join(lines) + "\n")


def prune(now=None):
    """Drop samples older than KEEP_DAYS. Called once when the server starts."""
    now = now or time.time()
    cutoff = now - KEEP_DAYS * 86400
    try:
        rows = HISTORY.read_text().splitlines()
    except OSError:
        return
    keep = []
    for r in rows:
        try:
            if json.loads(r)["t"] >= cutoff:
                keep.append(r)
        except (ValueError, KeyError):
            pass
    HISTORY.write_text("\n".join(keep) + ("\n" if keep else ""))


def _load():
    by = {}
    try:
        for r in HISTORY.read_text().splitlines():
            try:
                x = json.loads(r)
                by.setdefault(x["id"], []).append(x)
            except (ValueError, KeyError):
                pass
    except OSError:
        pass
    return by


def trends(now=None):
    """{device_id: summary} from our own log. Empty summary if there's nothing yet."""
    now = now or time.time()
    out = {}
    for did, rows in _load().items():
        rows.sort(key=lambda r: r["t"])
        recent = [r for r in rows if r["t"] >= now - 30 * 86400]
        offline_events, longest, start = 0, 0.0, None
        prev_ok = True
        for r in recent:
            if not r["ok"] and prev_ok:
                offline_events += 1
                start = r["t"]
            if r["ok"] and not prev_ok and start is not None:
                longest = max(longest, r["t"] - start)
                start = None
            prev_ok = r["ok"]
        if start is not None:
            longest = max(longest, now - start)
        week_ago = next((r for r in rows if r["t"] >= now - 7 * 86400 and r.get("bat") is not None), None)
        volts = [r["v"] for r in recent if r.get("v") is not None]
        out[did] = {
            "since": rows[0]["t"], "samples": len(rows),
            "offline_events_30d": offline_events,
            "longest_offline_hours": round(longest / 3600, 1),
            "bat_week_ago": week_ago["bat"] if week_ago else None,
            "min_voltage_30d": min(volts) if volts else None,
        }
    return out
