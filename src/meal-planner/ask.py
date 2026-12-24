"""Plain-English meal requests: 'For Tuesday, change dinner to something with chicken breast.'
Runs entirely on this computer: it finds the day and meal, separates what you want from what you
don't, and ranks your own recipes against those words."""
import re
from planner import *

DAYS = {"mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "weds": 2, "wednesday": 2,
        "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4, "sat": 5, "saturday": 5, "sun": 6, "sunday": 6}
MEALWORDS = {"breakfast": "b", "brunch": "b", "lunch": "l", "dinner": "d", "supper": "d", "tonight": "d"}
STOP = set("""monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur thurs fri sat sun breakfast brunch lunch dinner supper a an the and or but so to of for on in at by with as is are be been am i im i'm me my we our us let lets let's
want wanted like would some something anything any one it its this that these those there here than then too very just
please give suggest suggestion find pick choose make change swap switch replace instead rather different new other another
recipe recipes meal meals dish dishes food main ingredient ingredients has have having use using used can could should
where which what how that do does dont don't not no never mood feel feeling today tonight tomorrow day night
morning afternoon evening week this next also maybe really still already just got bought brought home sale lbs lb pounds pound oz
need needs needed more less much many want wants cook cooking eat eating fix fixing prefer idea ideas go going get ground""".split())
NEG = re.compile(r"\b(?:not in the mood for|not in the mood to have|not in the mood|don'?t want|do not want|don'?t feel like|no more|sick of|tired of|"
                 r"instead of|rather than|without|skip|avoid|no|not|never)\b", re.I)

SYN = {"pasta": {"spaghetti", "penne", "macaroni", "lasagna", "fettuccine", "rigatoni", "linguine", "ziti", "tortelloni", "noodle"},
       "noodle": {"pasta", "spaghetti", "ramen"}, "burger": {"hamburger", "patty"}, "steak": {"beef"}, "soup": {"chowder", "stew"}}

def stem(w):
    w = w.lower().strip("'")
    for a, b in (("ies", "y"), ("oes", "o")):
        if w.endswith(a) and len(w) > 4: return w[:-3] + b
    return w[:-1] if w.endswith("s") and len(w) > 3 and not w.endswith("ss") else w

def words(s):
    return [stem(w) for w in re.findall(r"[a-zA-Z']+", re.sub(r"\([^)]*\)", lambda m: m.group(0)[1:-1], s))]

def terms(s):
    return [w for w in words(s) if w not in STOP and stem(w) not in STOP and len(w) > 1]

def parse(text, today_idx):
    t = text.lower()
    day = meal = None
    m = re.search(r"\b(" + "|".join(sorted(DAYS, key=len, reverse=True)) + r")\b", t)
    if m: day = DAYS[m.group(1)]
    elif re.search(r"\b(tonight|today)\b", t): day = today_idx
    elif "tomorrow" in t and today_idx is not None and today_idx < 6: day = today_idx + 1
    for w, k in MEALWORDS.items():
        if re.search(r"\b" + w + r"\b", t): meal = k; break
    wants, avoid = [], []
    for clause in re.split(r"[.;!?\n]+|,\s*(?=instead(?!\s+of)|but|and i)|\binstead\b(?!\s+of)\s*,?", text):
        c = clause.strip()
        if not c: continue
        n = NEG.search(c)
        if n:
            after = c[n.end():]
            avoid.append(terms(after))
            wants.append(terms(c[:n.start()]))
        else:
            ts = terms(c)
            if ts: wants.append(ts)
    return day, meal or "d", [w for g in wants for w in g], [g for g in avoid if g]

def _hay(r):
    name = set(terms(r["name"]))
    main = set(terms(r["main_ingredient"] or ""))
    c = r.get("content") or {}
    ing = set()
    for _, line in (c.get("ingredients") or []): ing |= set(terms(line))
    return name, main, ing

def suggest(plan, text, today_idx=None):
    day, meal, wants, avoid = parse(text, today_idx)
    if day is None:
        return {"ok": False, "message": "Which day is this for? Name it, like “Tuesday” or “tonight”, and I’ll try again."}
    avoid = [g for g in avoid if not (set(g) <= set(wants))]
    wants = [w for w in dict.fromkeys(wants) if not any(w in g for g in avoid)]
    if not wants:
        return {"ok": False, "message": "I couldn’t tell what you’d like. Name an ingredient or dish, like “chicken breast” or “pasta with ground beef”."}
    recs = load_recipes()
    cur = ((plan["days"][day].get("slots") or {}).get(meal) or {}).get("recipe")
    base = [r for r in recs.values() if r["plannable"] and not NONMEAL.search(r["name"]) and r["main_ingredient"] not in ("sauce", "seasoning", "other")
            and r["category"] not in ("Sides", "Appetizers", "Dessert & Baked Goods") and r["name"] != cur]
    pool = [r for r in base if MEALNAME[meal] in r["meals"]] or base
    scored = []
    for r in pool:
        name, main, ing = _hay(r)
        if any(set(g) <= (name | main) for g in avoid): continue
        hit, sc = 0, 0.0
        for w in wants:
            ws = {w} | SYN.get(w, set())
            s = 3 if ws & name else 3 if ws & main else 1 if ws & ing else 0
            if s: hit += 1; sc += s
        if hit: scored.append((hit, sc + (1.5 if r["favorite"] else 0), r["name"]))
    if not scored:
        return {"ok": False, "day": day, "meal": meal, "message": "None of your recipes matches " + " + ".join(wants) + (" without " + ", ".join(" ".join(g) for g in avoid) if avoid else "") + ". Try fewer words, or pick from the list."}
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    top = scored[0][0]
    # shuffle among near-equals so asking again gives variety
    best = [s for s in scored if s[0] == top and s[1] >= scored[0][1] - 1.5]
    random.shuffle(best)
    rest = [s for s in scored if s not in best]
    picks = [s[2] for s in best + rest][:4]
    return {"ok": True, "day": day, "meal": meal, "picks": picks, "exact": top == len(wants), "wants": wants,
            "avoid": [" ".join(g) for g in avoid]}
