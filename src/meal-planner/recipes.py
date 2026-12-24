"""Recipe loading and parsing for the Meal Planner. Reads the Obsidian vault; writes only frontmatter (favorite, meals).
Recipes come from wiki/Food and Cooking/Recipes/Originals/ (one self-contained note each). Dated meal-plan snapshots
in Recipes/Meal Plan Versions/ are never planned from; they are viewable per recipe via /api/recipe?version=plan."""
import os, re, difflib, datetime, tempfile, unicodedata
from fractions import Fraction

VAULT = os.environ.get("MEAL_PLANNER_VAULT", "/vault")
FOOD = os.path.join(VAULT, "wiki", "Food and Cooking")
ORIG = os.path.join(FOOD, "Recipes", "Originals")            # reusable recipes: what the app plans from
PLANV = os.path.join(FOOD, "Recipes", "Meal Plan Versions")  # dated, week-specific snapshots (shown on request only)
CHANGELOG = os.path.join(VAULT, "_System", "changelog.md")

def nfc(s): return unicodedata.normalize("NFC", s)   # accented file names: macOS and Linux store them differently

def vault_ready(): return os.path.isdir(ORIG) and os.path.isfile(CHANGELOG)

def safe_write(path, text):
    """Replace a note in one step, so an interrupted write or a sync never sees half a file."""
    d = os.path.dirname(path); mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, mode); os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp): os.unlink(tmp)
        raise

def log(action, name, detail):
    now = datetime.datetime.now().strftime("%m-%d-%Y %H:%M")
    with open(CHANGELOG, "a", encoding="utf-8") as f:
        f.write(f"| {now} | Meal Planner | {name} | {action} | {detail} | high |\n")

# ---------- frontmatter ----------
def split_fm(text):
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            return text[4:end], text[end + 4:].lstrip("\n") if False else text[end + 4:]
    return None, text

def parse_fm(fm):
    d, key = {}, None
    for line in (fm or "").splitlines():
        m = re.match(r"^([A-Za-z_][\w ]*):\s*(.*)$", line)
        if m:
            key = m.group(1).strip(); v = m.group(2).strip()
            d[key] = v if v else []
        elif key and line.strip().startswith("- "):
            if not isinstance(d.get(key), list): d[key] = []
            d[key].append(line.strip()[2:].strip().strip('"'))
    return d

def set_fm_key(path, key, value):
    text = open(path, encoding="utf-8").read()
    fm, body = split_fm(text)
    line = f"{key}: {value}"
    if fm is None:
        text = f"---\n{line}\n---\n" + text
    else:
        if re.search(rf"^{re.escape(key)}:.*$", fm, re.M):
            fm = re.sub(rf"^{re.escape(key)}:.*$", line, fm, count=1, flags=re.M)
        else:
            fm = fm.rstrip("\n") + "\n" + line
        text = "---\n" + fm + "\n---" + body
    safe_write(path, text)

def remove_fm_key(path, key):
    text = open(path, encoding="utf-8").read()
    fm, body = split_fm(text)
    if fm is None: return
    fm = re.sub(rf"^{re.escape(key)}:.*\n?", "", fm, flags=re.M).rstrip("\n")
    safe_write(path, "---\n" + fm + "\n---" + body)

# ---------- quantities ----------
UF = {"½":"1/2","⅓":"1/3","⅔":"2/3","¼":"1/4","¾":"3/4","⅛":"1/8","⅜":"3/8","⅝":"5/8","⅞":"7/8"}
UNITS = {"cup":"cup","cups":"cup","c":"cup","tbsp":"tbsp","tablespoon":"tbsp","tablespoons":"tbsp","tbsps":"tbsp",
 "tsp":"tsp","teaspoon":"tsp","teaspoons":"tsp","tsps":"tsp","oz":"oz","ounce":"oz","ounces":"oz","lb":"lb","lbs":"lb",
 "pound":"lb","pounds":"lb","g":"g","gram":"g","grams":"g","ml":"ml","milliliter":"ml","milliliters":"ml","kg":"kg",
 "clove":"clove","cloves":"clove","can":"can","cans":"can","slice":"slice","slices":"slice","stick":"stick","sticks":"stick",
 "bunch":"bunch","head":"head","sprig":"sprig","sprigs":"sprig","pinch":"pinch","package":"package","packages":"package","packet":"packet","bag":"bag","jar":"jar","quart":"quart","quarts":"quart","pint":"pint","pints":"pint"}

def parse_qty(s):
    """Return (qty or None, rest). Handles 1 1/2, 1½, 1/3, ranges (uses the first number)."""
    s = s.strip()
    for k, v in UF.items(): s = re.sub(rf"(\d)\s*{k}", rf"\1 {v}", s).replace(k, v)
    m = re.match(r"^(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?))?\s*(.*)$", s)
    if not m: return None, s
    q = m.group(1)
    try:
        if " " in q:
            w, f = q.split(); val = float(int(w) + Fraction(f))
        elif "/" in q: val = float(Fraction(q))
        else: val = float(q)
    except Exception:
        return None, s
    return val, m.group(2)

def fmt_num(x):
    if x <= 0: return "0"
    whole = int(x); frac = x - whole
    best = min([(abs(frac - f), s) for f, s in [(0,""),(1/8,"⅛"),(1/4,"¼"),(1/3,"⅓"),(3/8,"⅜"),(1/2,"½"),(5/8,"⅝"),(2/3,"⅔"),(3/4,"¾"),(7/8,"⅞"),(1,"+")]])
    if best[1] == "+": whole += 1; sym = ""
    else: sym = best[1]
    if whole == 0 and not sym: return "a pinch"
    return f"{whole if whole else ''}{sym}" if not (whole and sym) else f"{whole}{sym}"

NOISE = {"fresh","large","medium","small","chopped","minced","diced","sliced","boneless","skinless","unsalted","salted","whole","ground","extra-virgin","extra","virgin","kosher","finely","coarsely","freshly","thinly","peeled","trimmed","cooked","raw","frozen","low-sodium","unbleached","optional","softened","melted","room","temperature","plus","more","about","additional","for","dusting","serving","divided","packed","lean","fat","dry","dried","half","halved","quartered","cut","into","inch","pieces","piece","and","or","of","the","a","to","taste","as","needed","thawed","drained","rinsed","toasted","shredded","grated","crushed"}

def parse_ingredient(line):
    line = re.sub(r"^\s*[-*]\s*(\[.\]\s*)?", "", line).strip()
    line = re.sub(r"\*\*|__", "", line)
    qty, rest = parse_qty(line)
    unit = ""
    m = re.match(r"^\(?(\d+(?:\.\d+)?)\s*(oz|ounce|ounces|lb|pound|g)\b\)?\s*(can|package|bag|jar)?\s*(.*)$", rest, re.I)
    words = rest.split(None, 1)
    if words and words[0].lower().strip(".") in UNITS:
        unit = UNITS[words[0].lower().strip(".")]; rest = words[1] if len(words) > 1 else ""
    elif qty is not None:
        mm = re.match(r"^\((\d+(?:\.\d+)?)[- ]?(oz|ounce|ounces|lb|pound|g)\)\s*(cans?|packages?|bags?|jars?)?\s*(.*)$", rest, re.I)
        if mm: unit = (mm.group(3) or "can").lower().rstrip("s"); rest = mm.group(4) + f" ({mm.group(1)} {mm.group(2)})"
    name = rest
    name = re.split(r"\s+\(on hand\)|;|\s+plus\s", name)[0]
    nm0 = re.sub(r"\([^)]*\)", lambda m: m.group(0) if (unit == "can" and re.match(r"^\(\d+(\.\d+)? ?(oz|ounce|lb|pound|g)", m.group(0))) else "", name)
    for _ in range(3): nm0 = re.sub(r"^\s*(bone-in|skin-on|boneless|skinless|large|medium|small|fresh|frozen|ripe|thick-cut|thin|thinly sliced)\s*,?\s*(and\s+)?", "", nm0, flags=re.I)
    nm0 = nm0.split(",")[0]
    if ":" in nm0 and len(nm0.split(":")[0]) < 40: nm0 = nm0.split(":")[0]
    display = re.sub(r"\s+", " ", nm0).strip().rstrip(",")
    base = re.sub(r"\([^)]*\)", "", display)
    base = base.split(",")[0]
    base = re.sub(r"[^a-zA-Z\- ]", " ", base).lower()
    toks = [t for t in base.split() if t not in NOISE]
    def sing(t):
        if t.endswith("oes") and len(t) > 4: return t[:-2]
        if t.endswith("ies") and len(t) > 4: return t[:-3] + "y"
        return t[:-1] if t.endswith("s") and len(t) > 3 and not t.endswith("ss") else t
    key = " ".join(sing(t) for t in toks) or base.strip()
    return {"qty": qty, "unit": unit, "name": display, "key": key, "raw": line}

def scale_line(line, factor):
    if abs(factor - 1) < 1e-6: return re.sub(r"^\s*[-*]\s*(\[.\]\s*)?", "", line).strip()
    l = re.sub(r"^\s*[-*]\s*(\[.\]\s*)?", "", line).strip()
    ls = l
    for k, v in UF.items(): ls = re.sub(rf"(\d)\s*{k}", rf"\1 {v}", ls).replace(k, v)
    m = re.match(r"^(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?))?(\s.*|$)", ls)
    if not m: return l
    q, _ = parse_qty(ls)
    if q is None: return l
    return fmt_num(q * factor) + m.group(2)

# ---------- recipe content ----------
def src_paths(fm):
    out = []
    for s in fm.get("sources", []) if isinstance(fm.get("sources"), list) else []:
        m = re.match(r"\[\[([^\]|]+)", s)
        if m:
            p = os.path.join(VAULT, m.group(1))
            if not os.path.exists(p): p = nfc(p)
            if p.lower().endswith(".md") and os.path.exists(p): out.append(p)
    return out

def section(text, names, stop_level=None):
    """Return lines of the first heading matching names, until a heading of same or higher level."""
    lines = text.splitlines()
    for i, l in enumerate(lines):
        m = re.match(r"^(#{2,4})\s+\**(.+?)\**\s*$", l) or re.match(r"^\*\*(.+?)\*\*:?\s*$", l)
        if not m: continue
        title = (m.group(2) if m.lastindex == 2 else m.group(1)).strip().strip("*:").lower()
        if title in names:
            level = len(m.group(1)) if m.lastindex == 2 else 9
            out = []
            for l2 in lines[i + 1:]:
                m2 = re.match(r"^(#{1,4})\s", l2)
                if m2 and len(m2.group(1)) <= (level if level < 9 else 4): break
                if level == 9 and re.match(r"^\*\*(Method|Directions|Instructions|Tip|Notes?)\b", l2): break
                if l2.strip() == "---" and level != 9: break
                out.append(l2)
            return out
    return []

def extract_from_text(text):
    ing_lines = section(text, {"ingredients"})
    ings, group = [], ""
    for l in ing_lines:
        s = l.strip()
        if not s or s.startswith("!["): continue
        if re.match(r"^#{3,4}\s", s): group = s.lstrip("# ").strip("*: "); continue
        if s.startswith(("- ", "* ")): ings.append((group, s))
        elif re.match(r"^\*\*.+\*\*:?$", s) or (len(s) < 60 and not s.endswith(".")): group = s.strip("*: ")
    if not ings:  # double-batch cards: a table whose first column is the 2-portion amounts
        lines = text.splitlines()
        for i, l in enumerate(lines):
            if re.match(r"^\|\s*\d+ portions?\s*\|", l):
                for r in lines[i + 2:]:
                    if not r.startswith("|"): break
                    cell = re.sub(r"\*\*", "", r.strip().strip("|").split("|")[0]).strip()
                    if cell: ings.append(("", "- " + cell))
                break
    steps = [re.sub(r"^\d+\.\s*", "", l.strip()) for l in section(text, {"instructions", "method", "directions", "method (sunday, nov 29)"}) if re.match(r"^\s*\d+\.\s", l)]
    if not steps:
        steps = [re.sub(r"^\d+\.\s*", "", l.strip()) for l in text.splitlines() if re.match(r"^\d+\.\s", l.strip()) and len(l) > 25]
    return ings, steps

P100 = re.compile(r"^#{3,4}\s*Nutrition per 100 g\s*\n(.*?)(?=^#{1,4}\s|^---\s*$|\Z)", re.M | re.S)
_TROW = re.compile(r"^\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*([^|\n]+?)\s*\|\s*$", re.M)

def _rows(text):
    return [r for r in _TROW.findall(text) if r[0] != "Nutrient" and not set(r[0]) <= set("-")]

def nutrition(text):
    """Per-serving table: (rows, estimated?, servings). The 'Nutrition per 100 g' section is left out; see nutrition100()."""
    text = P100.sub("", text)
    m = re.search(r"Per Serving \((?:Serves|Makes) (\d+)\)", text)
    return _rows(text), bool(re.search(r"Estimated from USDA", text)), (m.group(1) if m else "")

def nutrition100(text):
    """Per-100 g table: {'rows', 'serving_g'} or None."""
    m = P100.search(text)
    if not m or not _rows(m.group(1)): return None
    g = re.search(r"About (\d+) g per serving", m.group(1))
    return {"rows": _rows(m.group(1)), "serving_g": int(g.group(1)) if g else 0}

def servings_from(text):
    m = re.search(r"^Serves\s+(\d+)", text, re.M | re.I)
    if m: return int(m.group(1))
    m = re.search(r"(\d+)\s+portions?", text)
    if m: return int(m.group(1))
    m = re.search(r"\*\*Serves:\*\*\s*(\d+)", text)
    if m: return int(m.group(1))
    return 0

def plan_section(text, name):
    """Find a '### Title' recipe section inside a multi-recipe meal plan file by fuzzy title match."""
    parts = re.split(r"^### ", text, flags=re.M)[1:]
    best, bs = None, 0.0
    for p in parts:
        title = p.split("\n", 1)[0].strip()
        r = difflib.SequenceMatcher(None, title.lower().replace("&", "and"), name.lower().replace("&", "and")).ratio()
        if r > bs: best, bs = p, r
    return ("### " + best) if best is not None and bs >= 0.75 else ""

def _content_from(text, source):
    ings, steps = extract_from_text(text)
    if not ings: return None
    rows, est, nserv = nutrition(text)
    t = re.search(r"^\*\*Tip:\*\*\s*(.+)$", text, re.M)
    why = ""
    w = section(text, {"why this recipe works"})
    if w: why = " ".join(re.split(r"(?<=\.)\s", " ".join(w).strip().split("\n\n")[0])[:2])
    yld = re.search(r"^((?:Serves|Makes|Yield)[^\n]*)$", text, re.M)
    return {"ingredients": ings, "steps": steps, "rows": rows, "est": est, "nserv": nserv,
            "per100": nutrition100(text), "servings": servings_from(text), "yield": yld.group(1) if yld else "",
            "tip": (t.group(1) if t else why), "source": source}

def recipe_content(path, name, fm):
    body = open(path, encoding="utf-8").read()
    own = _content_from(split_fm(body)[1].split("\n## Variations")[0], os.path.relpath(path, VAULT))   # an Original carries its own recipe (variations are read separately)
    if own: return own
    for sp in src_paths(fm):
        text = open(sp, encoding="utf-8").read()
        if "Meal Plan" in os.path.basename(sp) and "### " in text and len(text) > 30000:
            text = plan_section(text, name)
            if not text: continue
        ings, steps = extract_from_text(text)
        if ings:
            rows, est, nserv = nutrition(text)
            t = re.search(r"^\*\*Tip:\*\*\s*(.+)$", text, re.M)
            why = ""
            w = section(text, {"why this recipe works"})
            if w: why = " ".join(re.split(r"(?<=\.)\s", " ".join(w).strip().split("\n\n")[0])[:2])
            yld = re.search(r"^((?:Serves|Makes|Yield)[^\n]*)$", text, re.M)
            return {"ingredients": ings, "steps": steps, "rows": rows, "est": est, "nserv": nserv,
                    "per100": nutrition100(text), "servings": servings_from(text), "yield": yld.group(1) if yld else "",
                    "tip": (t.group(1) if t else why), "source": os.path.relpath(sp, VAULT)}
    # fallback: the note itself (hand-written recipes)
    b = split_fm(body)[1].split("\n## Variations")[0]
    ings = [("", l.strip()) for l in b.splitlines() if l.strip().startswith("- ") and re.match(r"^- (\d|[¼½¾⅓⅔⅛]|\w+ \d+ ?(g|gr|oz)\b|[A-Z][\w ]+ \d+ ?(gr?|oz))", l.strip())]
    steps = [re.sub(r"^\d+\.\s*", "", l.strip()) for l in b.splitlines() if re.match(r"^\s*\d+\.\s", l)]
    if ings:
        rows, est, nserv = nutrition(b)
        return {"ingredients": ings, "steps": steps, "rows": rows, "est": est, "nserv": nserv, "per100": nutrition100(b), "servings": 0, "yield": "", "tip": "", "source": os.path.relpath(path, VAULT)}
    return None

# ---------- discovery ----------
BREAKFAST = re.compile(r"oats|oatmeal|scramble|egg|hash|granola|pancake|waffle|french toast|^breakfast", re.I)
LUNCH = re.compile(r"sandwich|salad|soup|wrap|bowl|tacos?\b|burrito", re.I)

def infer_meals(name, mi):
    if re.match(r"^breakfast", name, re.I): return ["breakfast"]
    if BREAKFAST.search(name) and not re.search(r"sandwich|salad", name, re.I): return ["breakfast"]
    m = ["dinner"]
    if LUNCH.search(name): m.append("lunch")
    return m

VEGRE = re.compile(r"broccoli|brussels|asparagus|carrot|green bean|cauliflower|zucchini|potato|bok choy|cabbage|squash|beet|kale|spinach|slaw|romaine", re.I)
def veg_included(name, content):
    if VEGRE.search(name): return True
    if content:
        return any(VEGRE.search(l) for _, l in content["ingredients"])
    return False

INGONLY = re.compile(r"not a meal recipe|recipe makes an \*?ingredient\*? for other meals", re.I)
def is_ingredient_only(text, fm):
    if INGONLY.search(text): return True
    for sp in src_paths(fm):
        try:
            if INGONLY.search(open(sp, encoding="utf-8").read()): return True
        except OSError: pass
    return False

def variations(text, path):
    """Yield (name, content, main_ingredient, favorite) for each '### Name' under '## Variations' that has its own ingredient list."""
    m = re.search(r"^## Variations\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m: return []
    out = []
    for part in re.split(r"^### ", m.group(1), flags=re.M)[1:]:
        title = part.split("\n", 1)[0].strip()
        c = _content_from(part, os.path.relpath(path, VAULT))
        if not c: continue
        mk = re.search(r"<!--\s*(.*?)\s*-->", part)
        mi = (re.search(r"main_ingredient:\s*([^;]+)", mk.group(1)).group(1).strip() if mk and "main_ingredient" in mk.group(1) else "")
        out.append((title, c, mi, bool(mk and "favorite: true" in mk.group(1)), bool(INGONLY.search(part))))
    return out

_cache = {}
def load_recipes(force=False):
    if _cache and not force: return _cache["r"]
    out = {}
    root = ORIG if os.path.isdir(ORIG) else FOOD     # old layout still works (e.g. an old vault copy)
    pv = {}
    if os.path.isdir(PLANV):
        for f in os.listdir(PLANV):
            if f.endswith(".md"):
                fmv = parse_fm(split_fm(open(os.path.join(PLANV, f), encoding="utf-8").read())[0])
                b = re.sub(r'^\[\[|\]\]$', '', str(fmv.get("base", "")).strip('"'))
                if b: pv[nfc(b)] = os.path.join(PLANV, f)
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith("_") and not d.endswith("_images")]
        for f in fn:
            if not f.endswith(".md"): continue
            p = os.path.join(dp, f)
            text = open(p, encoding="utf-8").read()
            fm = parse_fm(split_fm(text)[0])
            if fm.get("type") != "recipe" and fm.get("Collection") != "Recipes" and "main_ingredient" not in fm: continue
            if fm.get("kind") == "plan-version" or fm.get("type") == "recipe-plan-version": continue
            name = nfc(f[:-3])
            cm = re.search(r"\*\*Site category:\*\*\s*(.+)", text); category = cm.group(1).strip() if cm else ""
            content = recipe_content(p, name, fm)
            ing_only = is_ingredient_only(text, fm)
            mi = fm.get("main_ingredient", "") or ""
            meals = fm.get("meals")
            meals = [x.strip() for x in (meals.strip("[]").split(",") if isinstance(meals, str) else [])] if meals else infer_meals(name, mi)
            out[name] = {"name": name, "path": os.path.relpath(p, VAULT), "abs": p, "main_ingredient": mi if isinstance(mi, str) else "",
                         "category": category, "favorite": str(fm.get("favorite", "")).lower() == "true", "meals": meals,
                         "ingredient_only": ing_only, "plannable": bool(mi) and content is not None and not ing_only,
                         "has_ingredients": content is not None, "plan_version": pv.get(name, ""), "veg_included": veg_included(name, content), "servings": (content or {}).get("servings", 0), "content": content}
            for vn, vc, vmi, vfav, ving in variations(text, p):
                if vn in out: continue
                vmeals = infer_meals(vn, vmi or mi)
                out[vn] = dict(out[name], name=vn, content=vc, main_ingredient=vmi or (mi if isinstance(mi, str) else ""), favorite=vfav or out[name]["favorite"],
                               meals=vmeals, ingredient_only=ving, has_ingredients=True, plan_version=pv.get(vn, ""), variation_of=name,
                               plannable=bool(vmi or mi) and not ving, veg_included=veg_included(vn, vc), servings=vc.get("servings", 0))
    _cache["r"] = out
    return out

def public(r):
    r = dict(r, has_plan_version=bool(r.get("plan_version")))
    return {k: r.get(k) for k in ("name", "category", "veg_included", "path", "main_ingredient", "favorite", "meals", "plannable", "ingredient_only", "has_ingredients", "servings", "has_plan_version", "variation_of")}
