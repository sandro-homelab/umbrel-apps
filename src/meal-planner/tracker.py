"""Food and macro tracking: label OCR (Tesseract, on this server), saved foods, daily log, all stored as notes in the vault."""
import os, re, io, base64, hashlib, subprocess, tempfile, uuid, datetime
from recipes import VAULT, FOOD, log, load_recipes, split_fm, parse_fm, safe_write
from PIL import Image, ImageOps

HF = os.path.join(VAULT, "wiki", "Health and Fitness")
LOGDIR = os.path.join(HF, "Food Log")
FOODS = os.path.join(LOGDIR, "Saved Foods.md")
FIELDS = ["calories", "protein", "carbs", "fat", "fiber", "sugar", "sodium"]
UNITS = {"calories": "kcal", "protein": "g", "carbs": "g", "fat": "g", "fiber": "g", "sugar": "g", "sodium": "mg"}
MANIFEST = os.path.join(VAULT, "_System", "raw-manifest.csv")

# ---------- OCR + parsing ----------
def ocr_text(path):
    """Text one line at a time. Tries a few page layouts and keeps the one that yields the most label values."""
    bad = "Couldn't read that image. Try a sharper, well-lit photo of the label."
    best, bs = "", -1
    with tempfile.TemporaryDirectory() as d:
        clean = os.path.join(d, "clean.png")
        try:
            im = ImageOps.autocontrast(ImageOps.grayscale(ImageOps.exif_transpose(Image.open(path))))
            k = 1800 / max(im.size)
            if k > 1.1: im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
            im.save(clean, dpi=(300, 300))
        except (OSError, Image.DecompressionBombError): raise ValueError(bad)
        for psm in ("6", "4", "11"):
            try: r = subprocess.run(["tesseract", clean, "stdout", "-l", "eng", "--psm", psm], capture_output=True, text=True, timeout=60)
            except subprocess.TimeoutExpired: continue
            if r.returncode != 0: continue
            p = parse_label(r.stdout); score = sum(v is not None for v in p["nutrients"].values()) + (p["serving_g"] is not None)
            if score > bs: best, bs = r.stdout, score
            if score >= 8: break
    if not best.strip(): raise ValueError(bad)
    return best

NUM = r"(\d+(?:[.,]\d+)?)"
def _n(m): return float(m.group(1).replace(",", ".")) if m else None

def parse_label(text):
    t = text.replace("’", "'")
    low = t.lower()
    def grab(*pats, unit="g"):
        for p in pats:
            m = re.search(p + r"\W{0,12}?" + NUM + r"\s*" + unit, low)
            if m: return _n(m)
        return None
    out = {"calories": None}
    m = re.search(r"calories\W{0,6}" + NUM, low)
    if m: out["calories"] = _n(m)
    else:
        m = re.search(r"calories\s*\n\s*" + NUM, low)
        out["calories"] = _n(m)
    out["fat"] = grab(r"total fat", r"\bfat\b")
    out["carbs"] = grab(r"total carb\w*", r"carbohydrate\w*", r"\bcarbs?\b")
    out["fiber"] = grab(r"dietary fib\w*", r"\bfib\w*")
    out["sugar"] = grab(r"total sugars?", r"(?<!added )sugars?")
    out["protein"] = grab(r"protein")
    out["sodium"] = grab(r"sodium", unit="mg")
    serv, grams = "", None
    m = re.search(r"serving size\W*(.+)", t, re.I)
    if m:
        serv = m.group(1).strip()
        g = re.search(r"\(?\s*" + NUM + r"\s*g\b", serv)
        if g: grams = _n(g)
        elif re.fullmatch(r".*?" + NUM + r"\s*g", serv): grams = _n(re.search(NUM + r"\s*g", serv))
    spc = re.search(NUM + r"\s*servings? per", low) or re.search(r"servings? per (?:container|package)\W*(?:about\s*)?" + NUM, low)
    return {"nutrients": {k: out.get(k) for k in FIELDS}, "serving_desc": serv, "serving_g": grams,
            "servings_per_container": _n(spc) if spc else None}

def decode_image(data_url):
    m = re.match(r"^data:image/(\w+);base64,(.+)$", data_url, re.S)
    if not m: raise ValueError("That doesn't look like an image.")
    ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
    return ext, base64.b64decode(m.group(2))

def read_label(data_url):
    ext, raw = decode_image(data_url)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "label." + ext); open(p, "wb").write(raw)
        text = ocr_text(p)
    res = parse_label(text); res["text"] = text
    return res

# ---------- raw image filing ----------
def file_image(data_url, title):
    ext, raw = decode_image(data_url)
    h = hashlib.sha256(raw).hexdigest()
    rows = open(MANIFEST, encoding="utf-8").read().splitlines() if os.path.exists(MANIFEST) else []
    for r in rows:
        if r.startswith(h + ","): return r.split(",")[1]
    now = datetime.date.today(); safe = re.sub(r"[^\w \-]", "", title).strip().title()[:50] or "Food"
    rel = f"raw/Images/{now.year}/Food Label {safe} {now.strftime('%m-%d-%Y')}.{ext}"
    dst = os.path.join(VAULT, rel); os.makedirs(os.path.dirname(dst), exist_ok=True)
    k = 2
    while os.path.exists(dst):
        rel = rel.rsplit(".", 1)[0] + f" ({k})." + ext; dst = os.path.join(VAULT, rel); k += 1
    open(dst, "wb").write(raw)
    with open(MANIFEST, "a", encoding="utf-8") as f: f.write(f"{h},{rel},Meal Planner label upload,{now.strftime('%m-%d-%Y')}\n")
    log("filed", os.path.basename(rel), rel)
    return rel

# ---------- table notes ----------
def esc(s): return str(s).replace("|", "/").replace("\n", " ").strip()
def num(x):
    try: return round(float(x), 1)
    except (TypeError, ValueError): return 0.0
def fm(title, extra=""):
    return f"---\ntype: log\ntopic: Health and Fitness\nstatus: active\nauthor: agent\nupdated: {datetime.date.today().strftime('%m-%d-%Y')}\n{extra}---\n# {title}\n\n"

def read_table(path):
    if not os.path.exists(path): return []
    rows, head = [], None
    for l in open(path, encoding="utf-8").read().splitlines():
        if not l.startswith("|"): continue
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if head is None: head = cells; continue
        if set("".join(cells)) <= set("-: "): continue
        rows.append(dict(zip(head, cells)))
    return rows

# ---------- saved foods ----------
FH = ["ID", "Food", "Serving", "Serving g", "Calories", "Protein g", "Carbs g", "Fat g", "Fiber g", "Sugar g", "Sodium mg", "Label"]
def foods():
    out = []
    for r in read_table(FOODS):
        out.append({"id": r["ID"], "name": r["Food"], "serving_desc": r["Serving"], "serving_g": num(r["Serving g"]) or None,
                    "nutrients": {"calories": num(r["Calories"]), "protein": num(r["Protein g"]), "carbs": num(r["Carbs g"]), "fat": num(r["Fat g"]),
                                  "fiber": num(r["Fiber g"]), "sugar": num(r["Sugar g"]), "sodium": num(r["Sodium mg"])}, "label": r.get("Label", "")})
    return sorted(out, key=lambda f: f["name"].lower())

def write_foods(fl):
    t = fm("Saved Foods") + "Foods whose nutrition labels you photographed. Values are per serving. Managed by the Meal Planner app.\n\n| " + " | ".join(FH) + " |\n|" + "---|" * len(FH) + "\n"
    for f in fl:
        n = f["nutrients"]
        t += "| " + " | ".join([f["id"], esc(f["name"]), esc(f.get("serving_desc", "")), str(f.get("serving_g") or ""), *[str(n.get(k, 0)) for k in FIELDS], f.get("label", "")]) + " |\n"
    os.makedirs(LOGDIR, exist_ok=True); safe_write(FOODS, t)

def save_food(b):
    name = b["name"].strip()
    if not name: raise ValueError("Give the food a name.")
    fl = foods()
    label = file_image(b["image"], name) if b.get("image") else ""
    f = {"id": uuid.uuid4().hex[:8], "name": name, "serving_desc": b.get("serving_desc", ""), "serving_g": num(b.get("serving_g")) or None,
         "nutrients": {k: num(b["nutrients"].get(k)) for k in FIELDS}, "label": f"[[{label}]]" if label else ""}
    fl = [x for x in fl if x["name"].lower() != name.lower()] + [f]
    new = not os.path.exists(FOODS); write_foods(fl)
    log("created" if new else "updated", "Saved Foods.md", f"saved food: {name}")
    return f

# ---------- daily log ----------
LH = ["ID", "Time", "Item", "Amount", "Calories", "Protein g", "Carbs g", "Fat g", "Fiber g", "Sugar g", "Sodium mg", "Source"]
def day_path(date): 
    d = datetime.date.fromisoformat(date); return os.path.join(LOGDIR, f"Food Log {d.strftime('%m-%d-%Y')}.md")

def entries(date):
    out = []
    for r in read_table(day_path(date)):
        out.append({"id": r["ID"], "time": r["Time"], "name": r["Item"], "amount": r["Amount"], "source": r.get("Source", ""),
                    "nutrients": {"calories": num(r["Calories"]), "protein": num(r["Protein g"]), "carbs": num(r["Carbs g"]), "fat": num(r["Fat g"]),
                                  "fiber": num(r["Fiber g"]), "sugar": num(r["Sugar g"]), "sodium": num(r["Sodium mg"])}})
    return out

def totals(es):
    return {k: round(sum(e["nutrients"][k] for e in es), 1) for k in FIELDS}

def write_day(date, es):
    d = datetime.date.fromisoformat(date); tt = totals(es)
    t = fm(f"Food Log {d.strftime('%m-%d-%Y')}", f"date: {date}\n")
    t += f"**Totals:** {tt['calories']:.0f} kcal · {tt['protein']} g protein · {tt['carbs']} g carbs · {tt['fat']} g fat · {tt['fiber']} g fiber · {tt['sugar']} g sugar · {tt['sodium']:.0f} mg sodium\n\n"
    t += "| " + " | ".join(LH) + " |\n|" + "---|" * len(LH) + "\n"
    for e in es:
        n = e["nutrients"]
        t += "| " + " | ".join([e["id"], e["time"], esc(e["name"]), esc(e["amount"]), *[str(n[k]) for k in FIELDS], esc(e.get("source", ""))]) + " |\n"
    t += "\nSee [[Health and Fitness MOC]] and [[Saved Foods]].\n"
    os.makedirs(LOGDIR, exist_ok=True)
    new = not os.path.exists(day_path(date)); safe_write(day_path(date), t)
    return new

def add_entry(date, name, amount, nutrients, source):
    es = entries(date)
    e = {"id": uuid.uuid4().hex[:8], "time": datetime.datetime.now().strftime("%H:%M"), "name": name, "amount": amount,
         "nutrients": {k: num(nutrients.get(k)) for k in FIELDS}, "source": source}
    es.append(e); new = write_day(date, es)
    log("created" if new else "updated", os.path.basename(day_path(date)), f"logged: {name} ({amount})")
    return e

def delete_entry(date, eid):
    es = [e for e in entries(date) if e["id"] != eid]; write_day(date, es)
    log("updated", os.path.basename(day_path(date)), "removed an entry")

def log_food(b):
    f = next((x for x in foods() if x["id"] == b["food_id"]), None)
    if not f: raise ValueError("That saved food no longer exists.")
    if b.get("grams"):
        if not f["serving_g"]: raise ValueError("This food has no serving weight saved, so log it by servings.")
        k = float(b["grams"]) / f["serving_g"]; amt = f"{float(b['grams']):g} g"
    else:
        k = float(b.get("servings") or 1); amt = f"{k:g} serving" + ("" if k == 1 else "s") + (f" ({f['serving_desc']})" if f["serving_desc"] else "")
    return add_entry(b["date"], f["name"], amt, {x: f["nutrients"][x] * k for x in FIELDS}, "label")

# ---------- meals from the plan ----------
def recipe_nutrition(name, mods=None):
    r = load_recipes().get(name)
    if not r: raise ValueError("Unknown recipe.")
    out, partial = {k: 0.0 for k in FIELDS}, False
    if mods:
        import tweaks
        s = tweaks.nutrition(name, mods)["serving"]
        if s: return {"calories": s["calories"], "protein": s["protein"], "carbs": s["carbs"], "fat": s["fat"], "fiber": s["fiber"], "sugar": s["sugar"], "sodium": s["sodium"]}, False
    rows = (r["content"] or {}).get("rows", [])
    if rows:
        d = {}
        for a, b, c, e in rows: d[a.lower()] = b; d[c.lower()] = e
        g = lambda *ks: next((num(re.sub(r"[^\d.]", "", d[k])) for k in ks if k in d), 0.0)
        out = {"calories": g("calories"), "protein": g("protein"), "carbs": g("carbs", "carbohydrates"), "fat": g("fat"), "fiber": g("dietary fiber", "fiber"), "sugar": g("sugar", "sugars"), "sodium": g("sodium")}
    else:
        text = open(r["abs"], encoding="utf-8").read()
        m = re.search(r"about (\d[\d,]*) calories and (\d+) g protein", text)
        if m: out["calories"], out["protein"] = float(m.group(1).replace(",", "")), float(m.group(2)); partial = True
        else: raise ValueError("This recipe has no nutrition information to log. Use Quick add instead.")
    return out, partial

def log_planned(b):
    n, partial = recipe_nutrition(b["recipe"], b.get("mods")); k = float(b.get("portions") or 1)
    e = add_entry(b["date"], b["recipe"], f"{k:g} portion" + ("" if k == 1 else "s"), {x: n[x] * k for x in FIELDS}, "meal plan" + (" (with your changes)" if b.get("mods") else "") + (" (calories and protein only)" if partial else ""))
    return e

def day_summary(date, targets):
    es = entries(date); return {"date": date, "entries": es, "totals": totals(es), "targets": targets}

def parse_targets(lines):
    t = {}
    for l in lines:
        m = re.match(r"^\s*(calories|protein|carbs|fat|fiber|sugar|sodium)\s*:\s*(\d+(?:\.\d+)?)", l, re.I)
        if m: t[m.group(1).lower()] = float(m.group(2))
    return t
