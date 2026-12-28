"""Switch Programmer server (Step 4b).

- Binds to 127.0.0.1 only.
- GET/HEAD for reading. The only POST is /api/save, and it is off unless SWITCH_PROGRAMMER_WRITE=1.
- /api/save needs a same-origin request, a JSON body and the per-run token.
- Rejects wrong Host headers (DNS rebinding) and foreign Origins.
- The HA token never leaves the server process.
"""
import json
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from urllib.parse import parse_qs  # noqa: E402

import builder  # noqa: E402
import connect  # noqa: E402
import history  # noqa: E402
import importer  # noqa: E402
import saver  # noqa: E402
from collect import collect, lights as collect_lights  # noqa: E402
from ha_client import HAError  # noqa: E402

import os  # noqa: E402

HOST, PORT = os.environ.get("BIND", "127.0.0.1"), int(os.environ.get("SP_PORT", "8765"))
# "*" is only for Umbrel, where Umbrel's login sits in front of the app.
ANY_HOST = os.environ.get("ALLOWED_HOSTS") == "*"
WEB = Path(__file__).resolve().parent.parent / "web"
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/editor.js": ("editor.js", "text/javascript; charset=utf-8"),
          "/connect.js": ("connect.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}
CACHE_SECONDS = 20
LIGHTS_SECONDS = 60
_cache = {"at": 0, "data": None}
_lights = {"at": 0, "data": None}
_lock = threading.Lock()
_save_lock = threading.Lock()


def light_list():
    with _lock:
        if not _lights["data"] or time.time() - _lights["at"] > LIGHTS_SECONDS:
            _lights["data"] = collect_lights()
            _lights["at"] = time.time()
        return _lights["data"]


def _prepare(spec):
    ov = overview()
    sw = next((s for s in ov["switches"] if s["id"] == spec.get("switch_id")), None)
    known = {x["entity_id"]: x.get("name") for x in light_list()}
    clean = builder.validate(spec, sw, known)  # raises SpecError
    if clean.get("zw"):
        cfg = builder.build_zw(clean, sw["name"])
        aid = builder.automation_id_zw(clean["entity"])
    else:
        cfg = builder.build(clean, sw["name"], sw["ieee"])
        aid = builder.automation_id(sw["ieee"], clean["button"])
    others = {a["alias"] for s in ov["switches"] for a in s["automations"] if not a.get("managed")}
    reason = None  # an old read-only automation on this button is now a warning, not a block
    return ov, sw, clean, cfg, aid, others, reason


def _OLD_ALIASES(sw, clean):
    """Aliases of old simple automations on THIS button. They may share our name; that's fine for a replace."""
    return {a["alias"] for a in sw["automations"] if not a.get("managed") and a.get("editable")
            and any(b["device"] == sw["id"] and b["button"] == clean["button"] for b in a.get("bindings", []))}


def preview(spec):
    """Validate a spec against live data and return the config + YAML. Pure read: no HA writes."""
    ov, sw, clean, cfg, aid, others, reason = _prepare(spec)
    warnings = []
    if sw["health"]["level"] == "bad":
        warnings.append(f"{sw['name']} is {sw['health']['label'].lower()}. This automation won't fire until it's back.")
    elif sw["health"]["level"] == "warn":
        warnings.append(f"{sw['name']}: {sw['health']['label'].lower()}.")
    for a in sw["automations"]:
        if not a.get("managed") and a["state"] == "on" and any(
                b["device"] == sw["id"] and b["button"] == clean["button"] for b in a.get("bindings", [])):
            buttons = {b["button"] for b in a.get("bindings", [])}
            msg = (f"This button already runs \"{a['alias']}\". After you save, both will run until you "
                   "switch the old one off (do that soon after testing). While both run, a light may skip its fade-off.")
            if len(buttons) > 1:
                msg += (" That old automation also covers other buttons. Replace those too before switching it off, "
                        "or they'll stop working.")
            if not a.get("editable"):
                msg += " It's read-only here, so it will only be switched off, never changed."
            warnings.append(msg)
    info = saver.inspect(cfg, aid, others - _OLD_ALIASES(sw, clean), reason)
    return {"alias": cfg["alias"], "summary": builder.describe(clean),
            "yaml": "\n".join(builder.to_yaml(cfg)), "warnings": warnings, "save": info}


def do_save(body):
    spec = body.get("spec")
    if not isinstance(spec, dict):
        raise builder.SpecError("Couldn't read the request.")
    _, sw, clean, cfg, aid, others, reason = _prepare(spec)
    res = saver.save(cfg, aid, str(body.get("yaml_sha", "")), body.get("existing_sha"),
                     others - _OLD_ALIASES(sw, clean), reason)
    with _lock:
        _cache["data"] = None  # next read shows the new automation
    return res


def overview(force=False):
    with _lock:
        if force or not _cache["data"] or time.time() - _cache["at"] > CACHE_SECONDS:
            _cache["data"] = collect()
            _cache["at"] = time.time()
        return _cache["data"]


class Handler(BaseHTTPRequestHandler):
    server_version = "SwitchProgrammer"
    sys_version = ""

    def log_message(self, fmt, *args):  # no request logging (keeps logs free of anything sensitive)
        pass

    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _guard(self):
        if ANY_HOST:
            return True
        if self.headers.get("Host", "") not in ALLOWED_HOSTS:
            self._send(403, '{"error":"bad host"}')
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            self._send(403, '{"error":"bad origin"}')
            return False
        return True

    def do_GET(self):
        if not self._guard():
            return
        path, _, query = self.path.partition("?")
        if path in STATIC:
            name, ctype = STATIC[path]
            self._send(200, (WEB / name).read_bytes(), ctype)
        elif path == "/api/session":
            self._send(200, json.dumps({"write_enabled": saver.write_enabled(), "csrf": saver.CSRF}))
        elif path == "/api/connection":
            self._send(200, json.dumps(connect.status()))
        elif path == "/api/import":
            try:
                ent = parse_qs(query).get("automation", [""])[0]
                if not re.fullmatch(r"automation\.[a-z0-9_]{1,80}", ent):
                    raise importer.ImportError_("Bad automation name.")
                known = {x["entity_id"] for x in light_list()}
                self._send(200, json.dumps(importer.analyze(overview(force=True), ent, known)))
            except importer.ImportError_ as e:
                self._send(400, json.dumps({"error": str(e)}))
            except HAError as e:
                self._send(502, json.dumps({"error": str(e)}))
            except Exception:
                self._send(500, '{"error":"Something went wrong reading Home Assistant."}')
        elif path in ("/api/overview", "/api/lights", "/api/preview"):
            try:
                if path == "/api/overview":
                    self._send(200, json.dumps(overview(force="refresh=1" in query)))
                elif path == "/api/lights":
                    self._send(200, json.dumps(light_list()))
                else:
                    raw = parse_qs(query).get("spec", [""])[0]
                    if not raw or len(raw) > 4000:
                        raise builder.SpecError("Missing or oversized request.")
                    try:
                        spec = json.loads(raw)
                    except ValueError:
                        raise builder.SpecError("Couldn't read the request.") from None
                    if not isinstance(spec, dict):
                        raise builder.SpecError("Couldn't read the request.")
                    self._send(200, json.dumps(preview(spec)))
            except builder.SpecError as e:
                self._send(400, json.dumps({"error": str(e)}))
            except HAError as e:
                self._send(502, json.dumps({"error": str(e)}))
            except Exception:
                self._send(500, '{"error":"Something went wrong reading Home Assistant."}')
        else:
            self._send(404, '{"error":"not found"}')

    do_HEAD = do_GET

    def _no(self):
        self._send(405, '{"error":"not allowed"}', extra={"Allow": "GET, HEAD, POST"})

    def do_POST(self):
        if not self._guard():
            return
        if self.path not in ("/api/save", "/api/settings", "/api/retire", "/api/connect"):
            return self._no()
        # Must be a same-origin browser request carrying our per-run token.
        if not ANY_HOST and self.headers.get("Origin") not in ALLOWED_ORIGINS:
            return self._send(403, '{"error":"bad origin"}')
        if not secrets.compare_digest(self.headers.get("X-SP-Token", ""), saver.CSRF):
            return self._send(403, '{"error":"bad token"}')
        if self.path in ("/api/save", "/api/retire") and not saver.write_enabled():
            return self._send(403, '{"error":"Saving is turned off. See the README to turn it on."}')
        if "application/json" not in self.headers.get("Content-Type", ""):
            return self._send(415, '{"error":"JSON only"}')
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 8000:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send(400, '{"error":"Couldn\'t read the request."}')
        if self.path == "/api/connect":
            try:
                connect.save(body)
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e)}))
            with _lock:
                _cache["data"] = _lights["data"] = None
            return self._send(200, '{"saved":true}')
        if self.path == "/api/settings":  # local alert thresholds only; never touches Home Assistant
            try:
                out = history.save_settings(body)
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e)}))
            with _lock:
                _cache["data"] = None
            return self._send(200, json.dumps(out))
        if self.path == "/api/retire":
            ent = body.get("entity_id")
            if not isinstance(ent, str) or not re.fullmatch(r"automation\.[a-z0-9_]{1,80}", ent):
                return self._send(400, '{"error":"Bad automation name."}')
            try:
                with _save_lock:
                    out = saver.retire(overview(force=True), ent, turn_on=bool(body.get("turn_on")))
                with _lock:
                    _cache["data"] = None
                return self._send(200, json.dumps(out))
            except HAError as e:
                return self._send(409, json.dumps({"error": str(e)}))
            except Exception:
                return self._send(500, '{"error":"Something went wrong. Check Home Assistant before trying again."}')
        try:
            with _save_lock:  # one save at a time
                self._send(200, json.dumps(do_save(body)))
        except builder.SpecError as e:
            self._send(400, json.dumps({"error": str(e)}))
        except HAError as e:
            self._send(409, json.dumps({"error": str(e)}))
        except Exception:
            self._send(500, '{"error":"Something went wrong. Check Home Assistant before trying again."}')

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _no


def _logger():
    """Keep the health log going while the server is up, even if no browser is open."""
    while True:
        time.sleep(history.EVERY)
        try:
            overview(force=True)
        except Exception:
            pass


if __name__ == "__main__":
    history.prune()
    threading.Thread(target=_logger, daemon=True).start()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Switch Programmer (saving {'ON' if saver.write_enabled() else 'off'}) on http://{HOST}:{PORT}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
