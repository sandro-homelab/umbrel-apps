"""Printable recipe cards and the weekly packet, rendered to PDF with headless Chrome."""
import os, re, html, subprocess, tempfile, datetime
from recipes import *
from planner import *

CHROME = os.environ.get("CHROME", "/usr/bin/chromium")
def esc(s):
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(str(s)))

CSS = """@page{size:Letter;margin:0}*{box-sizing:border-box}html,body{margin:0}body{font-family:Helvetica,Arial,"Liberation Sans",sans-serif;color:#222}
.card{height:11in;overflow:hidden;position:relative;page-break-after:always;font-size:var(--fs)}
.bar{height:14px;background:#8c3b2e}.pg{padding:26px 42px 20px}.k{font-size:9px;letter-spacing:2px;color:#8c3b2e;font-weight:700;text-transform:uppercase}
h1{font-family:Georgia,"Liberation Serif",serif;font-size:30px;margin:6px 0 4px}.sub{font-family:Georgia,"Liberation Serif",serif;font-style:italic;color:#555;font-size:11.5px;margin:0 0 12px}
.stats{display:flex;border-top:1px solid #ccc;border-bottom:1px solid #ccc;margin:10px 0 14px}.stats div{flex:1;text-align:center;padding:9px 0;border-right:1px solid #ddd}.stats div:last-child{border:0}
.stats b{display:block;font-size:17px;font-weight:600}.stats span{font-size:8px;letter-spacing:1.5px;color:#777;text-transform:uppercase}
.cols{display:flex;gap:26px}.l{width:36%}.r{flex:1}
h2{font-size:9px;letter-spacing:2.5px;color:#444;border-bottom:2px solid #222;padding-bottom:5px;margin:0 0 9px}
.l p{margin:0;padding:5px 0;border-bottom:1px solid #eee;line-height:1.3}.l p.h{font-weight:700;color:#8c3b2e;border:0;padding-top:10px}
.s{display:flex;gap:9px;margin-bottom:9px;line-height:1.4}.s i{flex:none;width:17px;height:17px;border-radius:50%;background:#222;color:#fff;font-style:normal;font-size:9px;font-weight:700;text-align:center;line-height:17px;margin-top:1px}
.tip{background:#f6f4ee;padding:9px 11px;margin-top:12px;font-size:.92em;line-height:1.4}.tip b{display:block;font-size:8px;letter-spacing:2px;color:#777;margin-bottom:3px}
.nu{position:absolute;left:42px;right:42px;bottom:34px}.nu h2{margin-bottom:4px}.nu table{width:100%;border-collapse:collapse;font-size:.92em}.nu td{padding:3px 8px;border-bottom:1px solid #eee;width:25%}.nu td:nth-child(even){font-weight:700;text-align:right;padding-right:22px}.nu small{display:block;color:#888;font-size:8px;margin-top:4px}
.ft{position:absolute;bottom:14px;left:42px;right:42px;font-size:8px;color:#999;display:flex;justify-content:space-between;border-top:1px solid #eee;padding-top:5px}
.pk{padding:34px 44px;page-break-after:always;font-size:12px;line-height:1.4}.pk h1{font-size:26px}.pk h3{margin:14px 0 4px;font-size:13px;color:#8c3b2e}
.pk table{border-collapse:collapse;width:100%}.pk td,.pk th{border:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}.pk th{background:#f6f4ee;font-size:10px;letter-spacing:1px;text-transform:uppercase}
.cb{display:inline-block;width:10px;height:10px;border:1.3px solid #444;margin-right:7px;vertical-align:-1px}.pk li{list-style:none;margin:3px 0}.pk ul{padding:0;margin:0}.tg{font-size:9px;background:#8c3b2e;color:#fff;padding:1px 6px;border-radius:8px;margin-left:6px}
"""

def card_html(name, servings=2):
    r = load_recipes().get(name)
    if not r or not r["content"]: return ""
    c = r["content"]
    base = c["servings"] or 0
    f = servings / base if base and c["servings"] else 1
    L = sum(len(x) for _, x in c["ingredients"]) + sum(len(s) for s in c["steps"])
    fs = 11.5 if L < 2200 else 10.5 if L < 3200 else 9.5 if L < 4200 else 8.8
    stats = [(str(servings), "Portions")]
    nut = {a: b for a, b, _, _ in c["rows"]}; nut.update({cc: d for _, _, cc, d in c["rows"]})
    if "Calories" in nut: stats.append(("~" + nut["Calories"].strip(), "Calories / portion"))
    if "Protein" in nut: stats.append((nut["Protein"].replace(" ", ""), "Protein / portion"))
    st = "".join(f"<div><b>{esc(a)}</b><span>{b}</span></div>" for a, b in stats)
    ing, last = "", None
    for g, line in c["ingredients"]:
        if g and g != last: ing += f'<p class="h">{esc(g)}</p>'; last = g
        ing += f"<p>{esc(scale_line(line, f))}</p>"
    stp = "".join(f"<div class=s><i>{i}</i><div>{esc(s)}</div></div>" for i, s in enumerate(c["steps"], 1))
    if not stp: stp = "<p style='color:#777'>See the full method in the source note.</p>"
    tip = f'<div class=tip><b>NOTE</b>{esc(c["tip"])}</div>' if c["tip"] else ""
    nu = ""
    if c["rows"]:
        tr = "".join("<tr>" + "".join(f"<td>{esc(x)}</td>" for x in row) + "</tr>" for row in c["rows"])
        per = f"Per serving (serves {c['nserv']})" if c["nserv"] else "Per serving"
        nu = f'<div class=nu><h2>NUTRITIONAL DATA · {per.upper()}</h2><table>{tr}</table>' + ('<small>Estimated from USDA FoodData Central ingredient values.</small>' if c["est"] else "") + "</div>"
    p100 = c.get("per100")
    if p100:
        tr = "".join("<tr>" + "".join(f"<td>{esc(x)}</td>" for x in row) + "</tr>" for row in p100["rows"])
        g = f" (about {p100['serving_g']} g per serving)" if p100["serving_g"] else ""
        nu = (nu[:-6] if nu.endswith("</div>") else '<div class=nu>') + f'<h2 style="margin-top:8px">NUTRITIONAL DATA · PER 100 G{g}</h2><table>{tr}</table><small>Estimated from USDA FoodData Central ingredient values and cooked weight.</small></div>'
    note = f"Scaled from {c['yield'] or str(base) + ' portions'} to {servings} portions" if abs(f - 1) > .01 else (c["yield"] or "")
    cat = r["main_ingredient"] or "recipe"
    return (f"<div class=card style='--fs:{fs}px'><div class=bar></div><div class=pg><div class=k>{esc(cat)} · Recipe Card</div><h1>{esc(name)}</h1>"
            f"<p class=sub>{esc(note)}</p><div class=stats>{st}</div><div class=cols><div class=l><h2>INGREDIENTS</h2>{ing}</div><div class=r><h2>METHOD</h2>{stp}{tip}</div></div></div>"
            f"{nu}<div class=ft><span>Meal Planner</span><span>From your vault: {esc(name)}</span></div></div>")

def to_pdf(body):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        h = os.path.join(d, "x.html"); out = os.path.join(d, "x.pdf")
        open(h, "w", encoding="utf-8").write(f"<html><head><meta charset=utf-8><style>{CSS}</style></head><body>{body}</body></html>")
        # No Chromium sandbox inside a container; the page is our own escaped text with no scripts.
        r = subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", f"--user-data-dir={d}/profile", "--no-pdf-header-footer", f"--print-to-pdf={out}", "file://" + h], capture_output=True, text=True, timeout=90)
        if not os.path.exists(out): raise RuntimeError("The PDF could not be made. " + r.stderr.strip()[-300:])
        return open(out, "rb").read()

def cards_pdf(names, servings=2):
    # names: list of str, or list of {"name":..., "servings":...}
    body = "".join(card_html(n["name"], n.get("servings", servings)) if isinstance(n, dict) else card_html(n, servings) for n in names)
    if not body: raise ValueError("None of the selected recipes has an ingredient list, so no card can be made.")
    return to_pdf(body)

def packet_pdf(plan, shop, prep):
    ds = dates(plan); sv = plan.get("servings", 2)
    cal = "<table><tr><th>Day</th><th>Breakfast</th><th>Lunch</th><th>Dinner</th></tr>"
    for i, d in enumerate(plan["days"]):
        cells = ""
        for m in MEALS:
            if not d.get(m): cells += "<td style='color:#aaa'>-</td>"; continue
            s = (d.get("slots") or {}).get(m) or {}
            if s.get("type") == "recipe": v = esc(s.get("recipe", "")) + (f"<br><small>with {esc(d.get('side','').lower())}</small>" if m == "d" and d.get("side") else "")
            elif s.get("type") == "leftover": v = "Leftover: " + esc(s.get("recipe", ""))
            elif s.get("type") == "premade": v = "Pre-made: " + esc(s.get("choice") or d.get("premadeChoice", "")) + (f"<br><small>with {esc(d.get('side','').lower())}</small>" if d.get("side") else "")
            else: v = "<i>not chosen</i>"
            cells += f"<td>{v}</td>"
        one = "<br><small>1 person</small>" if people_for(plan, i) == 1 else ""
        cal += f"<tr><td><b>{DAYN[i]}</b><br>{ds[i].strftime('%b %d')}{one}</td>{cells}</tr>"
    cal += "</table>"
    pk = f"<div class=pk><h1>Meal plan: {ds[0].strftime('%b %d')} to {ds[-1].strftime('%b %d, %Y')}</h1><p>Usually {sv} people; days marked 1 person are scaled down</p>{cal}</div>"
    pr = "<div class=pk><h1>Weekend prep plan</h1>"
    for day, blk in prep.items():
        pr += f"<h3>{day}, {blk['date']}: {esc(blk['title'])}</h3><ul>" + "".join(f"<li><span class=cb></span>{esc(x['t'])}" + (f"<span class=tg>{esc(x['tag'])}</span>" if x["tag"] else "") + "</li>" for x in blk["tasks"]) + "</ul>"
    pr += "</div>"
    sh = ""
    for store, secs in shop["stores"].items():
        sh += f"<div class=pk><h1>Shopping list: {esc(store)}</h1>"
        for sec, rows in secs.items():
            sh += f"<h3>{esc(sec)}</h3><ul>" + "".join(f"<li><span class=cb></span>{esc((r['amount'] + ' ' + r['name']).strip())}</li>" for r in rows) + "</ul>"
        sh += "</div>"
    return to_pdf(pk + pr + sh)
