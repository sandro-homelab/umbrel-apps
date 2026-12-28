"""The Home Assistant connection form (used on Umbrel). The token is write-only: never sent back."""
import os
import re

import ha_client


def _current():
    try:
        return ha_client._env_values()
    except ha_client.HAError:
        return {}


def status():
    v = _current()
    return {"editable": bool(os.environ.get("SP_DATA")), "url": v.get("HASS_URL", ""),
            "has_token": bool(v.get("HASS_TOKEN")), "write": v.get("SWITCH_PROGRAMMER_WRITE") == "1"}


def save(body):
    if not os.environ.get("SP_DATA"):
        raise ValueError("On this computer, edit the .env file instead.")
    old = _current()
    url = str(body.get("url", "")).strip().rstrip("/")
    token = str(body.get("token", "")).strip()
    if not re.fullmatch(r"http://[A-Za-z0-9.\-]+(:\d{1,5})?", url):
        raise ValueError("The address should look like http://homeassistant.local:8123")
    if not token:
        # Never send a stored token to a different address.
        if url != old.get("HASS_URL"):
            raise ValueError("Paste the token again when you change the address.")
        token = old.get("HASS_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9._\-]{20,1000}", token):
        raise ValueError("That doesn't look like a Home Assistant token.")
    write = "1" if body.get("write") is True else "0"
    path = ha_client.ENV_PATH
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(f"HASS_URL={url}\nHASS_TOKEN={token}\nSWITCH_PROGRAMMER_WRITE={write}\n")
    os.replace(tmp, path)
