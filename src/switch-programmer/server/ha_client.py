"""Home Assistant client (standard library only). Reads freely; writes only sp_ automations.

The token is read from switch-programmer/.env into memory. It is never printed,
logged, returned to the browser, or put in an error message.
"""
import base64
import json
import os
import re
import socket
import struct
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ENV_PATH = (Path(os.environ["SP_DATA"]) / "connection.env" if os.environ.get("SP_DATA")
            else Path(__file__).resolve().parent.parent / ".env")


class HAError(Exception):
    """Safe-to-show error. Never contains the token or the URL."""

    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def _env_values():
    vals = {}
    try:
        for line in ENV_PATH.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        raise HAError("Can't read the .env file.")
    return vals


def setting(name):
    """A non-secret setting: a real environment variable wins, then .env. Never printed."""
    if name in os.environ:
        return os.environ[name]
    try:
        return _env_values().get(name, "")
    except HAError:
        return ""


def load_config():
    vals = _env_values()
    url, token = vals.get("HASS_URL", ""), vals.get("HASS_TOKEN", "")
    if not url or not token:
        raise HAError("HASS_URL or HASS_TOKEN is empty in .env.")
    return url.rstrip("/"), token


class Client:
    def __init__(self):
        self._url, self._token = load_config()

    # ---- REST (GET only) ----
    def get(self, path):
        req = urllib.request.Request(
            self._url + path, headers={"Authorization": "Bearer " + self._token}
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise HAError(f"HA answered HTTP {e.code}.", e.code) from None
        except Exception:
            raise HAError("Couldn't reach Home Assistant.") from None

    # ---- REST writes: ONLY our own automations (id must start with "sp_") ----
    def write(self, method, path, body=None):
        if method not in ("POST", "DELETE") or not re.fullmatch(
                r"/api/config/automation/config/sp_[a-z0-9_]{1,60}", path):
            raise HAError("Blocked: this app may only write its own automations (ids starting sp_).")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self._url + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self._token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise HAError(f"HA refused the change (HTTP {e.code}).", e.code) from None
        except Exception:
            raise HAError("Couldn't reach Home Assistant.") from None

    def set_automation_enabled(self, entity_id, on):
        """Switch an automation on or off (nothing else). Callers must already have checked it's allowed."""
        if not re.fullmatch(r"automation\.[a-z0-9_]{1,80}", entity_id or ""):
            raise HAError("Blocked: bad automation name.")
        path = "/api/services/automation/" + ("turn_on" if on else "turn_off")
        req = urllib.request.Request(
            self._url + path, data=json.dumps({"entity_id": entity_id}).encode(), method="POST",
            headers={"Authorization": "Bearer " + self._token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise HAError(f"HA refused the change (HTTP {e.code}).", e.code) from None
        except Exception:
            raise HAError("Couldn't reach Home Assistant.") from None

    # ---- WebSocket (read commands only) ----
    def ws(self):
        return _WS(self._url, self._token)


READ_ONLY_PREFIXES = ("zha/devices", "config/device_registry/list",
                      "config/entity_registry/list", "config/area_registry/list",
                      "device_automation/trigger/list")


class _WS:
    def __init__(self, url, token):
        u = urlparse(url)
        try:
            self.s = socket.create_connection((u.hostname, u.port or 80), timeout=20)
        except OSError:
            raise HAError("Couldn't reach Home Assistant.") from None
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((
            f"GET /api/websocket HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise HAError("Home Assistant closed the connection.")
            buf += chunk
        self.rest = buf.split(b"\r\n\r\n", 1)[1]
        self.id = 0
        self.recv()  # auth_required
        self._send({"type": "auth", "access_token": token})
        if self.recv().get("type") != "auth_ok":
            raise HAError("Home Assistant refused the token.")

    def _read(self, n):
        while len(self.rest) < n:
            c = self.s.recv(65536)
            if not c:
                raise HAError("Home Assistant closed the connection.")
            self.rest += c
        d, self.rest = self.rest[:n], self.rest[n:]
        return d

    def _send(self, obj, op=0x1):
        data = json.dumps(obj).encode()
        hdr = bytearray([0x80 | op])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126); hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127); hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        out = b""
        while True:
            b1, b2 = self._read(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            if op == 0x9:  # ping -> pong
                mask = os.urandom(4)
                pl = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
                self.s.sendall(bytes([0x8A, 0x80 | len(payload)]) + mask + pl)
                continue
            if op == 0x8:
                raise HAError("Home Assistant closed the connection.")
            out += payload
            if fin:
                return json.loads(out)

    def call(self, **cmd):
        # Guard: this client only ever sends the read commands listed above.
        if not cmd.get("type", "").startswith(READ_ONLY_PREFIXES):
            raise HAError("Blocked: this dashboard is read-only.")
        self.id += 1
        cmd["id"] = self.id
        self._send(cmd)
        while True:
            m = self.recv()
            if m.get("id") == self.id and m.get("type") == "result":
                if not m.get("success"):
                    raise HAError("HA rejected a read request.")
                return m["result"]

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass
