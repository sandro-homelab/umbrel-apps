#!/usr/bin/env python3
"""Add nutrition sections to recipes in Recipes/Originals/ (new recipes from compile, or all of them).

For every base recipe and every variation that has an ingredient list it adds
  - '#### Nutritional Information' (per serving) when the recipe has no table and states its servings, and
  - '#### Nutrition per 100 g' (estimated from nutrition_calc.py's USDA values and a cooked-weight estimate).
Idempotent: a recipe that already has a per-100 g section is left alone.
Usage: python3 add_nutrition.py            # dry run, whole folder
       python3 add_nutrition.py --run      # write, and log to _System/changelog.md
Test against a vault copy with MEAL_PLANNER_VAULT.
"""
import sys, os, re, glob, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nutrition_calc as N, recipes as R
O = R.ORIG
def servings(text,name):
    m=re.search(r"Makes\s+(\d+(?:\s+\d/\d)?)\s+dozen",text)
    if m:
        v=m.group(1).split(); n=float(v[0])+(eval(v[1]) if len(v)>1 else 0); return int(round(n*12))
    m=re.search(r"Makes\s+(\d+)(?:\s+to\s+(\d+))?\s+(?:large |small |3-inch )?(cookies|biscuits|knots|pretzels|bars|rolls)",text)
    if m: return int(m.group(1)) if not m.group(2) else (int(m.group(1))+int(m.group(2)))//2
    if re.search(r"two 8-inch loaves, each serving 4",text): return 8
    m=re.search(r"Serves\s+(\d+)(?:\s+to\s+(\d+))?",text,re.I)
    if m: return int(m.group(2) or m.group(1))
    m=re.search(r"(\d+)\s+portions?",text)
    if m: return int(m.group(1))
    m=re.search(r"Makes[^\n]*?(\d+)\s+(?:cups|servings|sandwich)",text)
    if m: return int(m.group(1))
    return 0
def units():
    out=[]
    for p in sorted(glob.glob(O+"/*.md")):
        t=open(p,encoding="utf-8").read(); fm,body=R.split_fm(t)
        base=body.split("\n## Variations")[0]
        n=os.path.basename(p)[:-3]
        ings,_=R.extract_from_text(base)
        if not ings:
            ings,_=[( "",l.strip()) for l in base.splitlines() if l.strip().startswith("- ")],None
            ings=[x for x in ings if re.match(r"^- (\d|[¼½¾⅓⅔⅛])",x[1])]
        out.append(dict(file=p,name=n,var=None,text=base,ings=[l for g,l in ings]))
        m=re.search(r"^## Variations\s*\n(.*?)(?=^## |\Z)",body,re.M|re.S)
        if m:
            for part in re.split(r"^### ",m.group(1),flags=re.M)[1:]:
                title=part.split("\n",1)[0].strip(); c,_=R.extract_from_text(part)
                if c: out.append(dict(file=p,name=n,var=title,text=part,ings=[l for g,l in c]))
    return out

RUN = "--run" in sys.argv and __name__ == "__main__"
V = R.VAULT
NOTE = "Estimated from USDA FoodData Central (SR Legacy) ingredient values."
LOG, SKIPPED, DONE = [], [], []

def estimate_unit(u):
    """N.estimate, except that an ingredient which is another recipe ('4 ounces tuna salad') uses that recipe's per-100 g values."""
    import tweaks
    if any(tweaks.component(l, u["var"] or u["name"]) for l in u["ings"]): return tweaks._estimate(u["var"] or u["name"], [])
    return N.estimate(u["ings"], u["text"])

def usable(res):
    return res["counted"] >= 2 and res["cooked_g"] >= 30 and res["kcal"] > 0 and len(res["unmatched"]) <= max(2, res["counted"] // 2)

def blocks(u, res, sv, have_serving):
    out = ""
    cooked = res["cooked_g"]
    if not have_serving and sv > 0:
        word = "Makes" if re.search(r"Makes\s+\d+(?:\s+\d/\d)?(?:\s+to\s+\d+)?\s+(?:dozen|(?:large |small |3-inch )?(?:cookies|biscuits|knots|pretzels|bars|rolls|muffins))", u["text"]) else "Serves"
        t = N.fmt_table(N.per(res, cooked / sv))
        out += f"\n---\n\n#### Nutritional Information\n\nPer Serving ({word} {sv})\n\n{t}\n\n{NOTE}\n\n---\n"
    t100 = N.fmt_table(N.per(res, 100))
    desc = (f"About {round(cooked / sv)} g per serving. " if sv > 0 else "") + f"The finished recipe weighs about {round(cooked, -1):.0f} g (cooked weight is estimated)."
    out += f"\n#### Nutrition per 100 g\n\n{desc}\n\n{t100.replace('Amount', 'Per 100 g')}\n\n{NOTE}\n"
    return out

def insert_base(base, add):
    m = re.search(r"\n## (Notes|Related)\b", base)
    if m: return base[:m.start()].rstrip("\n") + "\n" + add + base[m.start():]
    return base.rstrip("\n") + "\n" + add

def main():
    global RUN
    LOG.clear(); DONE.clear(); SKIPPED.clear()
    files = {}
    for u in units(): files.setdefault(u["file"], []).append(u)
    for path, us in sorted(files.items()):
        t = open(path, encoding="utf-8").read()
        pre = t[:t.index("\n---\n", 3) + 5] if t.startswith("---\n") else ""; body = t[len(pre):]
        head, sep, vtxt = body.partition("\n## Variations")
        changed = False; added = []
        for u in us:
            title = u["var"] or u["name"]
            if not u["ings"]: SKIPPED.append((title, "no ingredient list")); continue
            res = estimate_unit(u); sv = servings(u["text"], u["name"])
            if not usable(res): SKIPPED.append((title, f"too few weighable ingredients ({res['counted']} counted, {len(res['unmatched'])} unmatched)")); continue
            rows, est, ns = R.nutrition(u["text"])
            if R.nutrition100(u["text"]): continue
            add = blocks(u, res, sv, bool(rows))
            if u["var"] is None:
                head = insert_base(head, add)
            else:
                m = re.search(r"^### " + re.escape(u["var"]) + r"\s*$", vtxt, re.M)
                nxt = re.search(r"^### ", vtxt[m.end():], re.M)
                end = m.end() + nxt.start() if nxt else len(vtxt)
                vtxt = vtxt[:end].rstrip("\n") + "\n" + add + ("\n" if nxt else "") + vtxt[end:]
            changed = True; added.append(title + (" (+per serving)" if not rows and sv > 0 else ""))
            DONE.append((title, sv, round(res["cooked_g"]), round(N.per(res, 100)["kcal"])))
        if changed:
            new = pre + head + sep + vtxt
            new = re.sub(r"^updated: .*$", "updated: " + datetime.date.today().strftime("%m-%d-%Y"), new, count=1, flags=re.M)
            if RUN: R.safe_write(path, new)
            LOG.append(f"| {datetime.date.today().strftime('%m-%d-%Y')} 13:00 | Claude Code (recipe nutrition) | {os.path.basename(path)[:-3]} | updated | nutrition per 100 g added for: {', '.join(added)} | wiki/Food and Cooking/Recipes/Originals/{os.path.basename(path)} | medium |")
    if RUN and LOG:
        with open(V + "/_System/changelog.md", "a", encoding="utf-8") as f: f.write("\n".join(LOG) + "\n")
    print("RUN" if RUN else "DRY", "files", len(LOG), "sections", len(DONE), "skipped", len(SKIPPED))
    for s in SKIPPED: print("  skip:", s)
    if not RUN:
        for d in DONE[:12]: print("  ", d)


if __name__ == "__main__":
    main()
