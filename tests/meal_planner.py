"""Container test: made-up recipe and label only. Run on the host against 127.0.0.1:5002."""
import base64, json, subprocess, time, urllib.request as u
def call(p, b=None, raw=False):
    r = u.Request("http://127.0.0.1:5002" + p, data=None if b is None else json.dumps(b).encode(), headers={"Content-Type": "application/json", "X-Meal-Planner": "1"})
    d = u.urlopen(r, timeout=120).read()
    return d if raw else json.loads(d)
assert call("/healthz") == {"ok": True, "vault": True}
name = "Jalapeño Test Burgers"
assert [r["name"] for r in call("/api/recipes")] == [name]
pdf = call("/api/pdf/cards", {"names": [name]}, raw=True)
assert pdf[:4] == b"%PDF", pdf[:200]
open("out/card.pdf", "wb").write(pdf)
label = """<body style="margin:0;background:#fff"><div style="font:24px Helvetica;width:420px;border:3px solid #000;padding:12px;margin:20px">
<b style="font-size:46px">Nutrition Facts</b><br>8 servings per container<br><b>Serving size 1 bar (55g)</b><hr style="border:6px solid #000">
<b style="font-size:38px">Calories 230</b><hr><b>Total Fat</b> 8g <b>10%</b><hr>Saturated Fat 1g 5%<hr><b>Sodium</b> 160mg <b>7%</b><hr>
<b>Total Carbohydrate</b> 37g <b>13%</b><hr>Dietary Fiber 4g 14%<hr>Total Sugars 12g<hr>Includes 10g Added Sugars 20%<hr><b>Protein</b> 3g</div>"""
open("out/label.html", "w").write(label)
def dx(*a): return subprocess.run(["docker", *a], check=True)
dx("cp", "out/label.html", "mptest:/tmp/label.html")
dx("exec", "mptest", "chromium", "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--user-data-dir=/tmp/shot", "--window-size=500,760", "--screenshot=/tmp/label.png", "file:///tmp/label.html")
dx("cp", "mptest:/tmp/label.png", "out/label.png")
res = call("/api/label", {"image": "data:image/png;base64," + base64.b64encode(open("out/label.png", "rb").read()).decode()})
print(json.dumps(res, indent=1))
want = {"calories": 230, "protein": 3, "carbs": 37, "fat": 8, "fiber": 4, "sugar": 12, "sodium": 160}
miss = {k: (res["nutrients"][k], v) for k, v in want.items() if res["nutrients"][k] != v}
assert not miss and res["serving_g"] == 55, (miss, res["serving_g"])
call("/api/favorite", {"name": name, "favorite": True})
assert call("/api/recipes")[0]["favorite"]
plan = {"start": "2027-01-04", "days": [{} for _ in range(7)]}
assert call("/api/plan")["plan"] is None
first = call("/api/plan", {"rev": "", "plan": plan})
subprocess.run(["docker", "restart", "mptest"], check=True); time.sleep(4)
assert call("/api/plan") == {"rev": first["rev"], "plan": plan}, "week must survive a restart"
assert call("/api/plan", {"rev": "stale", "plan": plan})["conflict"]
print("container test passed")
