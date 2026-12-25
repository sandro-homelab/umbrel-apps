#!/usr/bin/env python3
"""Meal Planner: a local page that plans a week of meals from the Obsidian recipe notes. Umbrel edition: run it only behind a proxy that requires a login."""
import json, os, sys, datetime, threading, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from recipes import *
from recipes import log as recipes_log
import planner, pdfs, tracker, ask, tweaks

PORT = int(os.environ.get("MEAL_PLANNER_PORT", "5002"))
BIND = os.environ.get("BIND", "127.0.0.1")  # 0.0.0.0 inside a container
# "*" accepts any name: use it only behind a proxy that requires a login.
ALLOWED_HOSTS = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()} | {"127.0.0.1", "localhost"}
MAX_BODY = 25 * 1024 * 1024
WRITE = threading.RLock()  # two devices can use the app at once; one change at a time
READONLY = ("/api/label", "/api/pdf/packet", "/api/pdf/cards", "/api/ask", "/api/autofill", "/api/sides", "/api/shopping", "/api/prep")
SETUP_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Meal Planner</title>
<body style="font:18px system-ui;max-width:36em;margin:15vh auto;padding:0 1em">
<h1>Connect your vault</h1><p>In umbrelOS, open this app's settings and choose your vault folder under folder access.
It must contain <code>wiki/Food and Cooking/Recipes/Originals</code>. Then reload this page.</p>"""
HERE = os.path.dirname(os.path.abspath(__file__))
WEEK = os.path.join(os.environ.get("MEAL_PLANNER_DATA", "/data"), "week.json")  # the current week, shared by every device

def read_week():
    try:
        with open(WEEK, encoding="utf-8") as f: return json.load(f)
    except FileNotFoundError: return {"rev": "", "plan": None}

def save_week(b):
    """Save only if the sender had the latest week; otherwise hand back the latest so the page can merge."""
    pl = b.get("plan")
    if not isinstance(pl, dict) or not isinstance(pl.get("days"), list) or len(pl["days"]) != 7: raise ValueError("That isn't a weekly plan.")
    datetime.date.fromisoformat(str(pl.get("start")))
    cur = read_week()
    if cur["plan"] is not None and b.get("rev") != cur["rev"]: return dict(cur, conflict=True)
    new = {"rev": uuid.uuid4().hex, "plan": pl}
    safe_write(WEEK, json.dumps(new, ensure_ascii=False))
    return {"rev": new["rev"]}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        elif isinstance(body, str): body = body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def _local_ok(self):
        return "*" in ALLOWED_HOSTS or (self.headers.get("Host") or "").split(":")[0].lower() in ALLOWED_HOSTS
    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/healthz": return self._send(200, {"ok": True, "vault": vault_ready()})
        if not self._local_ok(): return self._send(403, {"error": "host not allowed"})
        if not vault_ready(): return self._send(503, {"error": "The vault folder is not connected."}) if p.startswith("/api/") else self._send(503, SETUP_PAGE, "text/html; charset=utf-8")
        if p in ("/", "/plan"): return self._send(200, open(os.path.join(HERE, "index.html"), "rb").read(), "text/html; charset=utf-8")
        if p == "/api/recipes":
            load_recipes(force=True)
            return self._send(200, sorted([public(r) for r in load_recipes().values()], key=lambda r: r["name"].lower()))
        if p == "/api/settings": return self._send(200, planner.read_settings())
        if p == "/api/foods": return self._send(200, tracker.foods())
        if p == "/api/log":
            q = parse_qs(urlparse(self.path).query); date = (q.get("date") or [datetime.date.today().isoformat()])[0]
            return self._send(200, tracker.day_summary(date, tracker.parse_targets(planner.read_settings().get("Daily targets", []))))
        if p == "/api/recipe":
            q = parse_qs(urlparse(self.path).query); name = (q.get("name") or [""])[0]
            try: sv = 1 if int((q.get("servings") or ["2"])[0]) < 2 else 2
            except ValueError: sv = 2
            r = load_recipes().get(name)
            if not r or not r["content"]: return self._send(404, {"error": "No ingredient list for this recipe."})
            c = r["content"]
            if (q.get("version") or [""])[0] == "plan" and r.get("plan_version"):
                from recipes import _content_from, split_fm
                pc = _content_from(split_fm(open(r["plan_version"], encoding="utf-8").read())[1], r["plan_version"])
                if pc: c = pc
            base = c["servings"] or 0; f = sv / base if base else 1
            return self._send(200, {"name": name, "main_ingredient": r["main_ingredient"], "servings": sv,
                "note": (f"Scaled from {c['yield'] or str(base) + ' portions'} to {sv}" if abs(f - 1) > .01 else (c["yield"] or "")),
                "ingredients": [{"g": g, "line": planner.scale_line(line, f)} for g, line in c["ingredients"]],
                "steps": c["steps"], "tip": c["tip"], "rows": c["rows"], "nserv": c["nserv"], "per100": c.get("per100"), "has_plan_version": bool(r.get("plan_version")), "version": "plan" if c is not r["content"] else "original"})
        if p == "/api/plan": return self._send(200, read_week())
        if p == "/api/week":
            d = datetime.date.today(); d += datetime.timedelta(days=(7 - d.weekday()) % 7 or 7)
            return self._send(200, {"nextMonday": d.isoformat()})
        self._send(404, {"error": "not found"})
    def do_POST(self):
        # Other websites can't add this header, so they can't send changes through your browser.
        if not self._local_ok() or self.headers.get("X-Meal-Planner") != "1": return self._send(403, {"error": "request not allowed"})
        if not vault_ready(): return self._send(503, {"error": "The vault folder is not connected."})
        p = urlparse(self.path).path
        if p in READONLY: return self._post(p)
        with WRITE: return self._post(p)
    def _post(self, p):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY: self.close_connection = True; return self._send(413, {"error": "That file is too large."})
            b = json.loads(self.rfile.read(n) or b"{}")
            if p == "/api/plan": return self._send(200, save_week(b))
            if p == "/api/favorite":
                r = load_recipes().get(b["name"]); 
                if not r: return self._send(404, {"error": "unknown recipe"})
                if b["favorite"]: set_fm_key(r["abs"], "favorite", "true")
                else: remove_fm_key(r["abs"], "favorite")
                r["favorite"] = bool(b["favorite"])
                log("updated", r["name"] + ".md", f"favorite: {'true' if b['favorite'] else 'removed'}")
                return self._send(200, {"ok": True})
            if p == "/api/meals":
                r = load_recipes().get(b["name"])
                if not r: return self._send(404, {"error": "unknown recipe"})
                ms = [m for m in b["meals"] if m in ("breakfast", "lunch", "dinner")]
                set_fm_key(r["abs"], "meals", "[" + ", ".join(ms) + "]"); r["meals"] = ms
                log("updated", r["name"] + ".md", "meals: " + ", ".join(ms))
                return self._send(200, {"ok": True})
            if p == "/api/settings":
                cur = planner.read_settings(); cur.update({k: [x.strip() for x in v if x.strip()] for k, v in b.items() if k in cur})
                planner.write_settings(cur); return self._send(200, cur)
            if p == "/api/tweak/preview": return self._send(200, tweaks.preview(b["recipe"], b.get("text", ""), b.get("target"), b.get("mods")))
            if p == "/api/tweak/nutrition": return self._send(200, tweaks.nutrition(b["recipe"], b.get("mods")))
            if p == "/api/tweak/save":
                path, nm = tweaks.save_variation(b["recipe"], b["mods"], b.get("name", ""))
                import add_nutrition; add_nutrition.RUN = True
                try: add_nutrition.main()
                finally: add_nutrition.RUN = False
                recipes_log("updated", os.path.basename(path), f"variation '{nm}' saved from a plan tweak (nutrition added)")
                load_recipes(force=True); return self._send(200, {"name": nm})
            if p == "/api/ask": return self._send(200, ask.suggest(b["plan"], b.get("text", ""), b.get("today")))
            if p == "/api/autofill": return self._send(200, planner.autofill(b["plan"], b.get("onlyEmpty", False)))
            if p == "/api/label": return self._send(200, tracker.read_label(b["image"]))
            if p == "/api/food/save": return self._send(200, tracker.save_food(b))
            if p == "/api/food/delete":
                fl = [f for f in tracker.foods() if f["id"] != b["id"]]; tracker.write_foods(fl); recipes_log("updated", "Saved Foods.md", "removed a saved food"); return self._send(200, {"ok": True})
            if p == "/api/log/food": return self._send(200, tracker.log_food(b))
            if p == "/api/log/planned": return self._send(200, tracker.log_planned(b))
            if p == "/api/log/manual": return self._send(200, tracker.add_entry(b["date"], b["name"], b.get("amount", ""), b["nutrients"], "manual"))
            if p == "/api/log/delete": tracker.delete_entry(b["date"], b["id"]); return self._send(200, {"ok": True})
            if p == "/api/sides": return self._send(200, planner.ensure_sides(b.get("plan", b)))
            if p == "/api/shopping": return self._send(200, planner.shopping(b["plan"]))
            if p == "/api/prep": return self._send(200, planner.prep_plan(b["plan"]))
            if p == "/api/saveplan":
                path = planner.save_plan_note(b["plan"], planner.shopping(b["plan"]), planner.prep_plan(b["plan"]))
                return self._send(200, {"path": path})
            if p == "/api/pdf/packet":
                pl = b["plan"]; pdf = pdfs.packet_pdf(pl, planner.shopping(pl), planner.prep_plan(pl))
                return self._send(200, pdf, "application/pdf", {"Content-Disposition": "inline; filename=meal-plan.pdf"})
            if p == "/api/pdf/cards":
                pdf = pdfs.cards_pdf(b["names"], b.get("servings", 2))
                return self._send(200, pdf, "application/pdf", {"Content-Disposition": "inline; filename=recipe-cards.pdf"})
        except ValueError as e: return self._send(400, {"error": str(e)})
        except Exception as e:
            import traceback; traceback.print_exc(); return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        self._send(404, {"error": "not found"})

if __name__ == "__main__":
    if vault_ready(): load_recipes(); planner.read_settings()
    else: print("No vault connected yet; showing the setup page", file=sys.stderr, flush=True)
    print(f"Meal Planner running at http://{BIND}:{PORT}/ (Ctrl+C to stop)", flush=True)
    ThreadingHTTPServer((BIND, PORT), H).serve_forever()
