"""Planning logic: settings note, auto-fill, shopping list, weekend prep plan."""
import math, os, re, random, datetime
from recipes import *

SETTINGS = os.path.join(FOOD, "Meal Planner Settings.md")
DEFAULT_SETTINGS = {
 "Pantry": ["Better Than Bouillon (beef, chicken)", "tomato paste", "canned whole tomatoes", "kosher salt", "black pepper", "olive oil", "vegetable oil", "all-purpose flour", "sugar", "brown sugar", "garlic powder", "onion powder", "dried thyme", "bay leaves", "baking powder", "baking soda", "soy sauce", "Worcestershire sauce"],
 "Pre-made meals": ["Kirkland lasagna", "Kirkland frozen meatballs with jarred marinara and spaghetti", "Tortelloni", "Beef chili"],
 "Daily targets": ["calories: ", "protein: ", "carbs: ", "fat: "],
 "Vegetable sides": ["Roasted broccoli", "Roasted Brussels sprouts", "Roasted potatoes", "Roasted asparagus", "Roasted carrots"],
}

def read_settings():
    if not os.path.exists(SETTINGS): write_settings(DEFAULT_SETTINGS, first=True)
    cur, out = None, {k: [] for k in DEFAULT_SETTINGS}
    for l in open(SETTINGS, encoding="utf-8").read().splitlines():
        m = re.match(r"^## (.+)$", l)
        if m: cur = m.group(1).strip(); out.setdefault(cur, []); continue
        if cur and l.startswith("- "): out[cur].append(l[2:].strip())
    return out

def write_settings(d, first=False):
    t = ("---\ntype: reference\ntopic: Food and Cooking\nstatus: active\nauthor: agent\nupdated: %s\n---\n# Meal Planner Settings\n\n"
         "Edited by the Meal Planner app (Settings tab). Pantry staples are left off shopping lists. Pre-made meals are the choices for tired nights.\n\n") % datetime.date.today().strftime("%m-%d-%Y")
    for k, v in d.items():
        t += f"## {k}\n" + "".join(f"- {x}\n" for x in v) + "\n"
    safe_write(SETTINGS, t)
    log("created" if first else "updated", "Meal Planner Settings.md", "wiki/Food and Cooking/Meal Planner Settings.md")

# ---------- week ----------
MEALS = ["b", "l", "d"]
MEALNAME = {"b": "breakfast", "l": "lunch", "d": "dinner"}
SIZE = {"little": 1, "two": 2, "lot": 4}

def dates(plan):
    s = datetime.date.fromisoformat(plan["start"])
    return [s + datetime.timedelta(days=i) for i in range(7)]

def people_for(plan, i):
    d = plan["days"][i]
    try: n = int(d.get("people") or plan.get("servings", 2))
    except (TypeError, ValueError): n = 2
    return 1 if n < 2 else 2

def planned_recipes(plan):
    """[(day_index, meal, recipe_name)] for slots that need cooking."""
    out = []
    for i, d in enumerate(plan["days"]):
        for m in MEALS:
            s = (d.get("slots") or {}).get(m)
            if d.get(m) and s and s.get("type") == "recipe" and s.get("recipe"):
                out.append((i, m, s["recipe"]))
    return out

# ---------- vegetable sides ----------
def ensure_sides(plan):
    """Every cooked dinner gets a roasted vegetable unless the recipe already has one. Leftover dinners keep theirs."""
    recs = load_recipes(); sides = read_settings().get("Vegetable sides", [])
    if not sides: return plan
    used = [d.get("side") for d in plan["days"] if d.get("side")]
    for d in plan["days"]:
        s = (d.get("slots") or {}).get("d") or {}
        if not d.get("d"): d["side"] = ""; continue
        if s.get("type") == "leftover": d["side"] = ""; continue
        if not ((s.get("type") == "recipe" and s.get("recipe")) or s.get("type") == "premade" or d.get("premade")): d["side"] = ""; d["sideIncluded"] = False; continue
        if s.get("type") == "recipe" and recs.get(s.get("recipe"), {}).get("veg_included"): d["side"] = ""; d["sideIncluded"] = True; continue
        d["sideIncluded"] = False
        if not d.get("side"):
            pick = min(sides, key=lambda v: (used.count(v), random.random())); d["side"] = pick; used.append(pick)
    return plan

NONMEAL = re.compile(r"marinade|sauce|seasoning|\\bdip\\b|dressing|chimichurri|salsa|spice|\\bbutter\\b|dough|\\brub\\b|curd", re.I)

# ---------- autofill ----------
def autofill(plan, only_empty=False):
    recs = load_recipes()
    excl = {e.strip().lower() for e in plan.get("excludes", []) if e.strip()}
    used = {}
    for d in plan["days"]:
        for s in (d.get("slots") or {}).values():
            if s and s.get("recipe"): used[s["recipe"]] = used.get(s["recipe"], 0) + 1
    prot = {}
    for d in plan["days"]:
        d.setdefault("slots", {})
    for i, d in enumerate(plan["days"]):
        for m in MEALS:
            if not d.get(m): d["slots"].pop(m, None); continue
            cur = d["slots"].get(m)
            if m == "d" and d.get("premade"):
                d["slots"][m] = {"type": "premade", "choice": d.get("premadeChoice") or ""}; continue
            if cur and cur.get("type") in ("leftover",) : continue
            if only_empty and cur and cur.get("recipe"): continue
            want = MEALNAME[m]
            pool = [r for r in recs.values() if r["plannable"] and not NONMEAL.search(r["name"]) and r["main_ingredient"] not in ("sauce", "seasoning", "other") and r["category"] not in ("Sides", "Appetizers", "Dessert & Baked Goods") and want in r["meals"] and r["main_ingredient"].lower() not in excl]
            if not pool and m == "l": pool = [r for r in recs.values() if r["plannable"] and not NONMEAL.search(r["name"]) and r["main_ingredient"] not in ("sauce", "seasoning", "other") and r["category"] not in ("Sides", "Appetizers") and "dinner" in r["meals"] and r["main_ingredient"].lower() not in excl]
            if not pool: continue
            w = []
            for r in pool:
                x = 4.0 if r["favorite"] else 1.0
                x /= (1 + 3 * used.get(r["name"], 0))
                x /= (1 + 0.5 * prot.get(r["main_ingredient"], 0))
                w.append(x)
            pick = random.choices(pool, weights=w)[0]
            d["slots"][m] = {"type": "recipe", "recipe": pick["name"]}
            used[pick["name"]] = used.get(pick["name"], 0) + 1
            prot[pick["main_ingredient"]] = prot.get(pick["main_ingredient"], 0) + 1
    return ensure_sides(plan)

# ---------- store map learned from past plans ----------
_STOP = {"table","neutral","kirkland","signature","select","organic","fresh","frozen","pack","lb","oz","count","bag","box","can","large","small","whole","brand","the","and","with","for","from","pkg"}
def _toks(s):
    s = re.sub(r"\([^)]*\)|[^a-zA-Z ]", " ", s.lower())
    return {t[:-1] if t.endswith("s") and len(t) > 3 else t for t in s.split() if len(t) > 2 and t not in _STOP}

_storemap = {}
def store_map():
    if _storemap: return _storemap["m"]
    items = []
    for dp, dn, fn in [x for root in (os.path.join(VAULT, "raw", "Generated"), os.path.join(FOOD, "Recipes", "Meal Plan Versions")) for x in os.walk(root)]:
        for f in fn:
            if "Meal Plan" in f and f.endswith(".md"):
                cur = None
                for l in open(os.path.join(dp, f), encoding="utf-8").read().splitlines():
                    h = re.match(r"^###\s+(Costco|Safeway)\b", l)
                    if h: cur = h.group(1); continue
                    if l.startswith("#"): cur = None; continue
                    if cur and l.startswith("|") and not l.startswith("|--") and not l.startswith("| Item"):
                        items.append((_toks(l.strip("|").split("|")[0]), cur))
                    elif cur and l.startswith("- "): items.append((_toks(l[2:]), cur))
    _storemap["m"] = items
    return items

def store_for(key):
    t = _toks(key)
    best, bs = "Safeway", 0
    for toks, store in store_map():
        sc = len(t & toks)
        if sc > bs: best, bs = store, sc
    return best

SECTIONS = [("Spices & seasonings", r"allspice|cinnamon|cumin|paprika|oregano|chili powder|cayenne|nutmeg|coriander|fennel|spice blend|seasoning|red pepper flake|msg|bay leaf|bay leave|curry|turmeric|cloves"),
 ("Meat & seafood", r"beef|chuck|pork|chicken|turkey|bacon|sausage|\bham\b|steak|fish|tuna|salmon|shrimp|sardine|anchov|meatball|brisket|ribs"),
 ("Dairy & eggs", r"milk|cream|butter|cheese|cheddar|mozzarella|parmesan|yogurt|egg|sour cream|half-and-half|feta|goat"),
 ("Produce", r"onion|garlic|carrot|celery|potato|tomato|pepper|lettuce|spinach|kale|broccoli|cabbage|cucumber|zucchini|squash|mushroom|lemon|lime|orange|apple|banana|berry|cilantro|parsley|basil|thyme|rosemary|mint|ginger|scallion|shallot|avocado|corn|bean sprout|jalape|herb|cranberr|grape|pineapple"),
 ("Bakery", r"bread|bun|roll|tortilla|sourdough|bagel|naan|pita"),
 ("Frozen", r"frozen|ice cream"),
 ("Canned & jarred", r"canned|can |broth|stock|beans|salsa|sauce|paste|olive|pickle|jar|vinegar|mayo|mustard|ketchup|marinara"),
 ("Dry goods & pantry", r"rice|pasta|noodle|orzo|oat|flour|sugar|oil|salt|spice|powder|seasoning|nut|walnut|almond|raisin|honey|syrup|cereal|bouillon|extract|cocoa|chocolate")]
def section_for(name):
    n = name.lower()
    for s, rx in SECTIONS:
        if re.search(rx, n): return s
    return "Other"

# ---------- shopping list ----------
VOL = {"tsp": 1, "tbsp": 3, "cup": 48}
WT = {"oz": 1, "lb": 16}
def fmt_amount(totals):
    parts = []
    vol = sum(q * VOL[u] for u, q in totals.items() if u in VOL)
    if vol:
        if vol >= 48 * 0.24 * 4 or vol >= 12: parts.append(fmt_num(vol / 48) + (" cup" if vol / 48 <= 1.01 else " cups"))
        elif vol >= 3: parts.append(fmt_num(vol / 3) + " tbsp")
        else: parts.append(fmt_num(vol) + " tsp")
    wt = sum(q * WT[u] for u, q in totals.items() if u in WT)
    if wt: parts.append(f"{fmt_num(math.ceil(wt / 4 - 1e-9) / 4)} lb")  # weights round up to the next 1/4 lb
    for u, q in totals.items():
        if u in VOL or u in WT: continue
        parts.append((fmt_num(q) + (" " + u if u else "")) if q else "")
    return " + ".join(p for p in parts if p)

STAPLES = {"salt", "pepper", "flour", "sugar", "oil", "water", "thyme", "oregano", "neutral"}
def in_pantry(key, name, pantry):
    k = _toks(key + " " + name)
    for p in pantry:
        pt = _toks(p)
        if pt and pt <= k: return True
        if k and k <= pt and k <= STAPLES: return True
    return False

def _merge_names(key, nm):
    """Fold look-alike ingredients into one shopping row: lean percentages are dropped, long-grain rice is basmati."""
    def clean(s):
        s0 = s
        s = re.sub(r"\b\d{2}\s*[- ]?\s*percent(?:\s+lean)?\b|\b\d{2}\s*/\s*\d{2}\b|\blean\b|-?percent\b", " ", s, flags=re.I)
        s = re.sub(r"\blong[- ]grain(?:\s+white)?\b", "basmati", s, flags=re.I)
        s = re.sub(r"\s+", " ", s).strip()
        return s[:1].upper() + s[1:] if s0[:1].isupper() else s
    return clean(key), clean(nm)

def shopping(plan):
    recs = load_recipes(); st = read_settings(); pantry = st.get("Pantry", [])
    sv = plan.get("servings", 2)
    agg, warn = {}, []
    for i, m, name in planned_recipes(plan):
        pp = people_for(plan, i)
        r = recs.get(name)
        if not r or not r["content"]: warn.append(f"{name}: no ingredient list found, add its items by hand."); continue
        c = r["content"]; base = c["servings"] or pp
        if base == 0: base = pp
        f = pp / base if c["servings"] else 1
        for g, line in c["ingredients"]:
            ing = parse_ingredient(line)
            if not ing["key"]: continue
            if ing["qty"] is not None: ing["qty"] *= f
            key, unit, qty, nm = ing["key"], ing["unit"], ing["qty"], ing["name"]
            if re.fullmatch(r"(?:(?:cold|warm|hot|lukewarm|boiling|ice|ice-cold|tap|filtered|room temperature)\s+)*water", key): continue  # water is never bought
            key, nm = _merge_names(key, nm)
            if unit == "g" and qty: qty, unit = qty / 28.35, "oz"
            elif unit == "kg" and qty: qty, unit = qty * 35.27, "oz"
            if re.search(r"\b(broth|stock)\b", key):
                kind = "beef" if "beef" in key else "chicken" if "chicken" in key else "vegetable"
                key, nm = f"better than bouillon {kind}", f"Better Than Bouillon, {kind}"
                if unit == "cup" and qty: qty, unit = qty, "tsp"
                else: qty, unit = None, ""
            a = agg.setdefault(key, {"key": key, "name": re.sub(r"\s+", " ", nm).strip(), "tot": {}, "uses": [], "n": 0})
            if qty is not None: a["tot"][unit] = a["tot"].get(unit, 0) + qty
            else: a["n"] += 1
            if name not in a["uses"]: a["uses"].append(name)
    for i, d in enumerate(plan["days"]):  # roasted vegetable side with every dinner
        side = d.get("side")
        if d.get("d") and side:
            pp = people_for(plan, i)
            ing = parse_ingredient(f"{6 * pp} oz {re.sub(r'^roasted ', '', side, flags=re.I)}")
            a = agg.setdefault(ing["key"], {"key": ing["key"], "name": ing["name"], "tot": {}, "uses": [], "n": 0})
            a["tot"]["oz"] = a["tot"].get("oz", 0) + 6 * pp; a["uses"].append(f"roasted side, {DAYN[i]} dinner")
    stores = {}; skipped = []
    ov = plan.get("storeOverrides", {}); have = set(plan.get("have", []))
    for k, a in sorted(agg.items()):
        amt = fmt_amount(a["tot"])
        row = {"key": k, "name": a["name"], "amount": amt, "uses": a["uses"]}
        if in_pantry(k, a["name"], pantry) or k in have: skipped.append(row); continue
        store = ov.get(k) or store_for(k)
        stores.setdefault(store, {}).setdefault(section_for(a["name"]), []).append(row)
    return {"stores": stores, "skipped": skipped, "warnings": warn}

# ---------- weekend prep plan ----------
COOKAHEAD = re.compile(r"stew|soup|braise|pot roast|ragu|carbonnade|chili|barbacoa|pulled|shredded|chowder|casserole|meatballs|baked macaroni|beans", re.I)
DAYN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
def prep_plan(plan):
    recs = load_recipes(); ds = dates(plan)
    sat = ds[0] - datetime.timedelta(days=2); sun = ds[0] - datetime.timedelta(days=1)
    P = {"Saturday": {"date": sat.isoformat(), "title": "Cook ahead", "tasks": []}, "Sunday": {"date": sun.isoformat(), "title": "Prep components", "tasks": []}}
    seen, chop, rice, oats = set(), {}, 0, []
    for i, m, name in planned_recipes(plan):
        r = recs.get(name)
        if not r or name in seen and m != "b": continue
        seen.add(name)
        use = f"{DAYN[i]} {MEALNAME[m]}"
        cat = (r["content"] or {}).get("source", "")
        if m == "b" and re.search(r"oats|oatmeal", name, re.I):
            oats.append(f"{name} ({use})"); continue
        if m == "b": continue
        mc = re.search(r"\*\*Tip:\*\*|Double batch", "")
        if COOKAHEAD.search(name) and not re.search(r"sandwich|salad|taco|burrito", name, re.I):
            if i <= 2:
                P["Saturday"]["tasks"].append({"t": f"Cook {name} for {use}. Cool, portion and refrigerate.", "tag": "fridge", "recipe": name})
            else:
                P["Saturday"]["tasks"].append({"t": f"Cook {name} for {use}. Cool, portion, vacuum-seal and freeze. Move to the fridge the night before ({DAYN[i-1]}).", "tag": "vacuum-seal + freeze", "recipe": name})
        for g, line in (r["content"] or {}).get("ingredients", []):
            if re.search(r"\b(chopped|diced|sliced|minced|grated|cut)\b", line, re.I) and i <= 3:
                ing = parse_ingredient(line)
                if re.search(r"onion|garlic|celery|bell pepper|jalape|carrot|cilantro|parsley|scallion|shallot|potato|broccoli|cabbage|zucchini|herb|mushroom|cucumber|tomato|romaine|lettuce", ing["key"]): chop.setdefault(name, []).append(re.sub(r"[*_]", "", re.sub(r"^[-*]\s*", "", line.strip())))
            if re.search(r"\brice\b", line, re.I) and "cooked" in line.lower() or re.search(r"basmati|rice", ing_key(line)): rice += 1
    if oats: P["Sunday"]["tasks"].insert(0, {"t": "Cook a batch of plain steel-cut oats for the week's oat breakfasts: " + "; ".join(oats) + ". Portion into containers; add toppings fresh. Freeze extra portions.", "tag": "fridge"})
    for name, lines in chop.items():
        P["Sunday"]["tasks"].append({"t": f"Chop for {name}: " + "; ".join(lines[:5]) + (" …" if len(lines) > 5 else ""), "tag": "fridge", "recipe": name})
    if rice: P["Sunday"]["tasks"].append({"t": "Cook rice for the week (cooked rice keeps 4 days refrigerated; vacuum-seal and freeze the rest).", "tag": "fridge"})
    for d in plan["days"]:
        pass
    vs = [(DAYN[i], d["side"]) for i, d in enumerate(plan["days"]) if d.get("d") and d.get("side")]
    if vs: P["Sunday"]["tasks"].append({"t": "Wash, trim and cut the vegetables for the roasted sides (" + "; ".join(f"{n}: {v.lower()}" for n, v in vs) + "). Store each in its own container. Roast fresh at 425°F, tossed in olive oil and salt: 20 to 30 minutes for broccoli, carrots and potatoes, 25 to 35 for Brussels sprouts, 10 to 15 for asparagus.", "tag": "fridge"})
    P["Sunday"]["tasks"].append({"t": "Label and portion every container with the meal and the day it is for. Vacuum-seal anything used after Wednesday.", "tag": "vacuum-seal"})
    if not P["Saturday"]["tasks"]: P["Saturday"]["tasks"].append({"t": "Nothing to cook ahead this week.", "tag": ""})
    return P

def ing_key(line):
    return parse_ingredient(line)["key"]

# ---------- saved plan note ----------
def save_plan_note(plan, shop, prep):
    ds = dates(plan); name = "Meal Plan " + ds[0].strftime("%m-%d-%Y")
    folder = os.path.join(FOOD, "Meal Plans"); os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, name + ".md")
    t = f"---\ntype: log\ntopic: Food and Cooking\nstatus: active\nauthor: agent\nupdated: {datetime.date.today().strftime('%m-%d-%Y')}\n---\n# {name}\n\nWeek of {ds[0].strftime('%a %b %d')} to {ds[-1].strftime('%a %b %d, %Y')}, {plan.get('servings',2)} people by default, set per day below. Saved by the Meal Planner app.\n\n## Calendar\n"
    for i, d in enumerate(plan["days"]):
        t += f"\n**{DAYN[i]} {ds[i].strftime('%b %d')}**" + (" (1 person)" if people_for(plan, i) == 1 and any(plan["days"][i].get(m) for m in MEALS) else "") + "\n"
        for m in MEALS:
            if not d.get(m): continue
            s = (d.get("slots") or {}).get(m) or {}
            if s.get("type") == "recipe" and s.get("recipe"): v = f"[[{s['recipe']}]]"
            elif s.get("type") == "leftover": v = f"Leftover [[{s.get('recipe')}]]"
            elif s.get("type") == "premade": v = f"Pre-made: {s.get('choice') or d.get('premadeChoice','')}"
            else: v = "(none)"
            if m == "d" and d.get("side"): v += f", with {d['side'].lower()}"
            t += f"- {MEALNAME[m].capitalize()}: {v}\n"
    t += "\n## Weekend prep\n"
    for day, blk in prep.items():
        t += f"\n**{day}, {blk['date']}: {blk['title']}**\n" + "".join(f"- [ ] {x['t']}\n" for x in blk["tasks"])
    t += "\n## Shopping list\n"
    for store, secs in shop["stores"].items():
        t += f"\n### {store}\n"
        for sec, rows in secs.items():
            t += f"**{sec}**\n" + "".join(f"- [ ] {r['amount']} {r['name']}".replace("  ", " ") + "\n" for r in rows)
    t += "\nSee [[Food & Cooking MOC]].\n"
    new = not os.path.exists(p)
    safe_write(p, t)
    log("created" if new else "updated", name + ".md", "wiki/Food and Cooking/Meal Plans/" + name + ".md")
    return os.path.relpath(p, VAULT)
