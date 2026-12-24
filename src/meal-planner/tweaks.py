"""On-the-fly recipe tweaks ("added 2 hard-boiled eggs", "no celery").

A tweak lives on one meal slot in the plan (the Original is never touched until the user saves it as a variation).
It is a list of mods: {"text", "target", "items": [{"kind": "add"|"remove", "line", "g", "food"}]}.
`target` is the recipe the change applies to: the slot's own recipe, or a component recipe it uses
(a sandwich that has "4 ounces tuna salad" can have the eggs added to the tuna salad, so the nutrition flows through).
Nutrition is recomputed with nutrition_calc, from the recipe's own ingredient lines, so it matches the per-100 g sections.
"""
import re
import nutrition_calc as N
from recipes import load_recipes, split_fm, VAULT, safe_write
import add_nutrition as AN

WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "half": 0.5}
REMOVE = re.compile(r"^(?:no|without|skip|omit|remove|hold the|minus|drop|leave out|leave off|-)\s+", re.I)
SPLIT = re.compile(r"\s*(?:,|;|\s\+\s|\s&\s)\s*|\s+and\s+(?=(?:\d|an?\s|one |two |three |four |five |six |half |no |add |extra |without |skip |omit |remove ))", re.I)
KEYMAP = {"kcal": "calories", "fat": "fat", "sat": "saturated", "chol": "cholesterol", "na": "sodium", "carb": "carbs", "fib": "fiber", "sug": "sugar", "prot": "protein"}

def _recipe(name):
    r = load_recipes().get(name)
    if not r or not r["content"]: raise ValueError("That recipe has no ingredient list to tweak.")
    return r

def _text_of(r):
    """The note text for this recipe or variation, used for servings and cooking method."""
    t = open(r["abs"], encoding="utf-8").read()
    if r.get("variation_of"):
        m = re.search(r"^### " + re.escape(r["name"]) + r"\s*$(.*?)(?=^### |^## |\Z)", t, re.M | re.S)
        return m.group(1) if m else t
    return split_fm(t)[1].split("\n## Variations")[0]

def _lines(r): return [l for g, l in r["content"]["ingredients"]]

def component(line, own):
    """If an ingredient line is really another recipe ('4 ounces tuna salad'), return (recipe name, grams)."""
    s = re.sub(r"^\s*[-*]\s*", "", line)
    for k, v in N.UF.items(): s = re.sub(rf"(\d)\s*{k}", rf"\1 {v}", s).replace(k, v)
    m = re.match(r"^([\d\s/.]+)\s*(ounces?|oz|cups?|g|grams?|pounds?|lb)\b\s*(?:of\s+)?(.+)$", s, re.I)
    if not m: return None
    nm = re.sub(r"\(.*?\)", "", m.group(3)).split(",")[0].strip().lower()
    try: q = N._num(m.group(1).strip())
    except (ValueError, ZeroDivisionError): return None
    u = m.group(2).lower()
    grams = q * (28.35 if u.startswith(("oz", "ounce")) else 453.6 if u.startswith(("lb", "pound")) else 1 if u.startswith("g") else 240)
    for rn, r in load_recipes().items():
        if rn == own or not r["content"]: continue
        if len(nm.split()) >= 2 and re.search(r"(?:^|\s)" + re.escape(nm) + r"$", re.sub(r"\s+(recipe|for .*)$", "", rn.lower())): return rn, grams
    return None

def _food_of(line):
    g, f, note = N.parse_line(line); return f

def _removes(lines, phrase):
    f = N.match_food(phrase)
    hits = []
    for l in lines:
        lf = _food_of(l)
        if (f is not None and lf is not None and lf.name == f.name) or (phrase.lower() in l.lower()): hits.append(l)
    return hits

def parse(recipe, text, target=None):
    """Turn typed words into items for `target` (default: the recipe). Returns (items, problems)."""
    r = _recipe(target or recipe); lines = _lines(r)
    items, problems = [], []
    for piece in [p.strip(" .") for p in SPLIT.split(text) if p and p.strip(" .")]:
        if REMOVE.match(piece):
            phrase = REMOVE.sub("", piece).strip()
            hits = _removes(lines, phrase)
            if not hits: problems.append(f"Couldn't find '{phrase}' in {target or recipe} to remove."); continue
            for h in hits: items.append({"kind": "remove", "line": h, "g": None, "food": ""})
            continue
        piece = re.sub(r"^(?:add(?:ed)?|plus|extra|\+)\s+", "", piece, flags=re.I)
        m = re.match(r"^(an?|one|two|three|four|five|six|half)\s+(?!of\b)(.*)$", piece, re.I)
        if m and not re.match(r"^(?:cup|tbsp|tsp|tablespoon|teaspoon|ounce|oz|pound|lb|clove|slice|pinch|dash|handful)", m.group(2), re.I):
            piece = f"{WORDS[m.group(1).lower()]:g} {m.group(2)}"
        elif m: piece = f"{WORDS[m.group(1).lower()]:g} {m.group(2)}"
        piece = re.sub(r"^a handful of ", "1 cup ", piece, flags=re.I)
        g, f, note = N.parse_line(piece)
        if f is None: problems.append(f"Don't know '{piece}'. Try an amount and a food, like '2 hard-boiled eggs' or '50 g spinach'."); continue
        if g is None: problems.append(f"No amount for '{piece}'. Say how much, like '2 eggs', '1/2 cup' or '50 g'."); continue
        items.append({"kind": "add", "line": piece, "g": round(g), "food": f.name})
    return items, problems

def _item_line(it):
    return f"{it['g']:g} g {it['food']}" if it["kind"] == "add" and it.get("g") and it.get("food") else it["line"]

def _estimate(name, mods, depth=0):
    r = _recipe(name); text = _text_of(r); lines = _lines(r)
    mine = [it for md in mods or [] if (md.get("target") or "") in ("", name) for it in md["items"]] if True else []
    mine = [it for md in mods or [] if (md.get("target") in (None, "", name)) for it in md["items"]]
    for it in mine:
        if it["kind"] == "remove": lines = [l for l in lines if l.strip() != it["line"].strip()]
    lines = lines + [_item_line(it) for it in mine if it["kind"] == "add"]
    plain, comps = [], []
    for l in lines:
        c = component(l, name) if depth < 2 else None
        (comps if c else plain).append(c or l)
    res = N.estimate(plain, text)
    for cname, grams in comps:
        sub = _estimate(cname, mods, depth + 1)
        k = grams / 100.0
        p100 = N.per(sub, 100)
        for key in N.KEYS: res[key] += p100[key] * k
        res["cooked_g"] += grams; res["raw_g"] += grams; res["counted"] += 1
    return res

def nutrition(recipe, mods=None):
    """{'per100': {...}, 'serving': {...}, 'serving_g': n} for the recipe as tweaked."""
    r = _recipe(recipe); text = _text_of(r)
    res = _estimate(recipe, mods)
    sv = AN.servings(text, recipe) or 0
    per100 = N.per(res, 100)
    out = {"per100": {KEYMAP[k]: round(per100[k], 1) for k in KEYMAP}, "serving": None, "serving_g": 0, "weight_g": round(res["cooked_g"])}
    if sv:
        ps = N.per(res, res["cooked_g"] / sv)
        out["serving"] = {KEYMAP[k]: round(ps[k], 1) for k in KEYMAP}; out["serving_g"] = round(res["cooked_g"] / sv)
    return out

def components_of(recipe):
    r = _recipe(recipe)
    return [c[0] for c in (component(l, recipe) for l in _lines(r)) if c]

def preview(recipe, text, target=None, mods=None):
    comps = components_of(recipe)
    tgt = target if target in comps else (recipe if target in (None, "", recipe) else recipe)
    items, problems = parse(recipe, text, tgt)
    base = nutrition(recipe, [m for m in (mods or [])])
    new_mod = {"text": text, "target": tgt, "items": items}
    now = nutrition(recipe, (mods or []) + [new_mod]) if items else base
    return {"items": items, "problems": problems, "target": tgt, "targets": [recipe] + comps, "before": base, "after": now}

def save_variation(recipe, mods, name):
    """Write the tweaked recipe into the Variations section of the note it targets. Returns the note path."""
    import os, datetime
    groups = {}
    for md in mods:
        groups.setdefault(md.get("target") or recipe, []).extend(md["items"])
    if len(groups) != 1: raise ValueError("Save one recipe's tweaks at a time.")
    tgt, items = next(iter(groups.items()))
    r = _recipe(tgt)
    path = r["abs"]; t = open(path, encoding="utf-8").read()
    base_name = r.get("variation_of") or tgt
    lines = _lines(r)
    for it in items:
        if it["kind"] == "remove": lines = [l for l in lines if l.strip() != it["line"].strip()]
    lines += [f"{it['g']:g} g {it['food']}" if it.get("g") else it["line"] for it in items if it["kind"] == "add"]
    name = re.sub(r"[\\/:*?\"<>|#\[\]]", "", name).strip() or f"{tgt} variation"
    if re.search(r"^### " + re.escape(name) + r"\s*$", t, re.M): raise ValueError("A variation with that name already exists.")
    steps = r["content"]["steps"]
    mi = r["main_ingredient"] or ""
    block = f"### {name}\n<!-- main_ingredient: {mi} -->\n\n**Ingredients**\n\n" + "\n".join("- " + re.sub(r"^\s*[-*]\s*", "", l) for l in lines) + "\n\n**Method**\n\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) + "\n"
    if "\n## Variations" in t: t = t.rstrip("\n") + "\n\n" + block
    else: t = t.rstrip("\n") + "\n\n## Variations\n\n" + block
    safe_write(path, t)
    return path, name
