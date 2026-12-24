#!/usr/bin/env python3
"""Project Focus: a small local app that reads and updates the project notes
in the Obsidian vault (wiki/Projects). Python standard library only.

Run:  python3 server.py        then open http://127.0.0.1:8765
Set VAULT=/some/path to point it at a different vault (used for testing).
"""
import hashlib, threading, uuid
import json, os, re, sys, tempfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
VAULT = os.environ.get("VAULT", "/vault")
PROJ = os.path.join(VAULT, "wiki", "Projects")
CHANGELOG = os.path.join(VAULT, "_System", "changelog.md")
CURRENT = os.path.join(VAULT, "_System", "current-project.txt")
PORT = int(os.environ.get("PORT", "8765"))
BIND = os.environ.get("BIND", "127.0.0.1")  # 0.0.0.0 inside a container
NOTE_AUTHOR = os.environ.get("NOTE_AUTHOR", "")
# Extra host names this may be reached by, e.g. a Tailscale name. Comma separated.
# "*" accepts any name: use it only behind a proxy that requires a login.
ALLOWED_HOSTS = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}

# Fields the app is allowed to change in a note's frontmatter.
EDITABLE = {"status", "focus", "waiting_on", "next_action", "due", "who", "why",
            "done_looks_like", "category", "area"}
STATUSES = {"someday", "active", "paused", "done", "retired"}
FIELDS = ["status", "focus", "waiting_on", "next_action", "due", "who", "why",
          "done_looks_like", "category", "area", "last_touched"]

FM_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.S)


def today_iso():
    return datetime.now().strftime("%Y-%m-%d")


def today_us():
    return datetime.now().strftime("%m-%d-%Y")


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(v) >= 2 and v[0] == "'" and v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def quote_if_needed(v):
    v = " ".join(str(v).split())  # one line
    if v == "":
        return ""
    if v[0] in "\"'[{&*!|>%@`-?#" or ": " in v or " #" in v or v.endswith(":"):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return v


def safe_name(name):
    """A note name from the browser must be a plain file name inside PROJ."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError("bad name")
    path = os.path.join(PROJ, name + ".md")
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(PROJ):
        raise ValueError("bad name")
    return path


def split_note(text):
    m = FM_RE.match(text)
    if not m:
        return None, text
    return m.group(1), text[m.end():]


def parse_fm(fm):
    d = {}
    for line in fm.split("\n"):
        mm = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if mm:
            d[mm.group(1)] = unquote(mm.group(2))
    return d


def lane_of(p):
    st = p.get("status", "")
    if st in ("done", "retired"):
        return "done"
    if p.get("waiting_on"):
        return "waiting"
    if st in ("someday", "paused"):
        return "someday"
    return "next" if p.get("focus") == "next" else "now"


def read_project(name):
    path = safe_name(name)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    fm, body = split_note(text)
    if fm is None:
        return None
    d = parse_fm(fm)
    if d.get("type") != "project":
        return None
    out = {k: d.get(k, "") for k in FIELDS}
    out["name"] = name
    out["lane"] = lane_of(d)
    out["body"] = body
    return out


def list_projects():
    items = []
    for fn in sorted(os.listdir(PROJ)):
        if not fn.endswith(".md") or ".sync-conflict-" in fn:
            continue
        try:
            p = read_project(fn[:-3])
        except Exception:
            continue
        if p:
            p.pop("body")
            items.append(p)
    return items


def log_lines(body, n=4):
    m = re.search(r"^## Log\s*\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    if not m:
        return []
    return [l[2:].strip() for l in m.group(1).split("\n") if l.startswith("- ")][:n]


def intro(body):
    # first paragraph after the H1
    body = re.sub(r"^# .*\n", "", body.lstrip(), count=1)
    for para in body.split("\n\n"):
        para = para.strip()
        if para and not para.startswith("#") and not para.startswith("- ") and not para.startswith("<!--"):
            return para
    return ""


def link_lines(body, n=5):
    m = re.search(r"^## Links\s*\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    if not m:
        return []
    out = [l[2:].strip() for l in m.group(1).split("\n") if l.startswith("- ") and l[2:].strip()]
    return out[:n]


def atomic_write(path, text):
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    # keep the note's permissions (a temp file starts out owner-only)
    os.chmod(tmp, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644)
    os.replace(tmp, path)


def set_fm_value(fm, key, value):
    line = f"{key}: {quote_if_needed(value)}".rstrip()
    pat = re.compile(rf"^{re.escape(key)}:.*$", re.M)
    if pat.search(fm):
        return pat.sub(lambda m: line, fm, count=1)
    return fm + "\n" + line


def add_log(body, entry):
    line = f"- {today_us()}: {' '.join(entry.split())}\n"
    if re.search(r"^## Log\s*$", body, re.M):
        return re.sub(r"^(## Log\s*\n)", lambda m: m.group(1) + line, body, count=1, flags=re.M)
    return body.rstrip("\n") + "\n\n## Log\n" + line


def changelog(item, summary, filename):
    row = f"| {today_us()} | Project Focus app | {item} | {summary} | wiki/Projects/{filename} | high |\n"
    try:
        with open(CHANGELOG, "a", encoding="utf-8") as f:
            f.write(row)
    except OSError:
        pass


def update_project(name, sets, log):
    path = safe_name(name)
    with open(path, encoding="utf-8") as f:  # reread right before editing
        text = f.read()
    fm, body = split_note(text)
    if fm is None:
        raise ValueError("not a project note")
    changed = []
    for k, v in (sets or {}).items():
        if k not in EDITABLE:
            raise ValueError(f"field not allowed: {k}")
        if k == "status" and v not in STATUSES:
            raise ValueError("bad status")
        if k == "focus" and v not in ("", "now", "next"):
            raise ValueError("bad focus")
        fm = set_fm_value(fm, k, v)
        changed.append(k)
    status_set = (sets or {}).get("status")
    if status_set in ("done", "retired", "someday", "paused"):
        fm = set_fm_value(fm, "focus", "")
        fm = set_fm_value(fm, "waiting_on", "") if status_set in ("done", "retired") else fm
    fm = set_fm_value(fm, "last_touched", today_iso())
    fm = set_fm_value(fm, "updated", today_us())
    log_text = (log or "").strip()
    if not log_text and changed:
        bits = []
        for k in changed:
            v = sets[k]
            bits.append(f"{k.replace('_', ' ')} set to \"{v}\"" if v else f"{k.replace('_', ' ')} cleared")
        joined = "; ".join(bits)
        log_text = joined[:1].upper() + joined[1:] + "."
    if log_text:
        body = add_log(body, log_text)
    new = "---\n" + fm + "\n---\n" + body
    atomic_write(path, new)
    if "next_action" in changed or status_set in ("done", "retired"):
        UNDO.pop(name, None)
    changelog(name, "updated: " + (", ".join(changed) if changed else "added a log entry"), name + ".md")
    return read_project(name)


# ---- Tasks: a checklist under "## Tasks" in each note. next_action is the current step. ----
TASK_RE = re.compile(r"^- \[( |x|X)\] (.*)$")


def _section_range(lines, header):
    start = None
    for i, l in enumerate(lines):
        if l.strip() == header:
            start = i
            break
    if start is None:
        return None, None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return start, end


def tasks_of(body):
    lines = body.split("\n")
    s, e = _section_range(lines, "## Tasks")
    done, todo = [], []
    if s is None:
        return todo, done
    for l in lines[s + 1:e]:
        m = TASK_RE.match(l)
        if m:
            (done if m.group(1).lower() == "x" else todo).append(m.group(2).strip())
    return todo, done


def add_task_line(body, text):
    lines = body.split("\n")
    new = f"- [ ] {text}"
    s, e = _section_range(lines, "## Tasks")
    if s is None:
        at = None
        for hdr in ("## Links", "## Log"):
            a, _ = _section_range(lines, hdr)
            if a is not None:
                at = a
                break
        block = ["## Tasks", new, ""]
        if at is None:
            return body.rstrip("\n") + "\n\n" + "\n".join(block[:2]) + "\n"
        lines[at:at] = block
        return "\n".join(lines)
    last = s
    for i in range(s + 1, e):
        if TASK_RE.match(lines[i]):
            last = i
    lines.insert(last + 1, new)
    return "\n".join(lines)


def check_task_line(body, text):
    lines = body.split("\n")
    s, e = _section_range(lines, "## Tasks")
    if s is None:
        return body, False
    for i in range(s + 1, e):
        m = TASK_RE.match(lines[i])
        if m and m.group(1) == " " and m.group(2).strip() == text:
            lines[i] = f"- [x] {text}"
            return "\n".join(lines), True
    return body, False


# Keep only a single reversible operation per note, in this server process.
# Never restore the whole note. Log entries and unrelated edits must survive.
UNDO = {}
write_lock = threading.RLock()


def task_state(body, current):
    lines = body.split("\n")
    s, e = _section_range(lines, "## Tasks")
    block = lines[s+1:e] if s is not None else None
    return block, current


def revision(state):
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def task_info(p, body):
    state = task_state(body, p["next_action"])
    p["task_version"] = revision(state)
    entry = UNDO.get(p["name"])
    if entry and entry["after"] == state:
        p["undo"] = {k: entry[k] for k in ("id", "label", "text")}


def task_op(name, action, text, request=None):
    request = request or {}
    path = safe_name(name)
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    fm, body = split_note(raw)
    if fm is None or parse_fm(fm).get("type") != "project":
        raise ValueError("Not a project note.")
    fields = parse_fm(fm)
    if lane_of(fields) == "done":
        raise ValueError("This project is closed.")
    cur = fields.get("next_action", "")
    before = task_state(body, cur)
    if action not in ("add", "complete", "start") or "version" in request:
        if request.get("version") != revision(before):
            raise ValueError("The checklist changed. Reload before trying again.")
    if not isinstance(text, str):
        raise ValueError("Enter task text.")
    lines = body.split("\n")
    s, e = _section_range(lines, "## Tasks")
    rows = [(i, TASK_RE.match(lines[i])) for i in range(s+1, e)] if s is not None else []
    rows = [(i, m) for i, m in rows if m]
    opened = [(i, m.group(2).strip()) for i, m in rows if m.group(1) == " "]
    current_row = next((i for i, t in opened if t == cur and cur), None)
    label = log = target = ""
    clean = " ".join(text.split())
    if action == "undo":
        entry = UNDO.get(name)
        if not entry or entry["after"] != before or entry["id"] != request.get("undo_id"):
            raise ValueError("Undo is no longer available. Reload the project.")
        block, cur = entry["before"]
        if block is not None:
            lines[s+1:e] = block
            body = "\n".join(lines)
        log = "Undid " + entry["label"] + ": " + entry["text"]
        summary = "task change undone"
    elif action == "add":
        if not clean:
            raise ValueError("Enter a task.")
        if clean in [t for _, t in opened]:
            raise ValueError("That task is already open.")
        body = add_task_line(body, clean)
        cur = cur or clean
        summary = "task added"
    elif action == "start":
        if not text.strip():
            raise ValueError("Enter a task.")
        cur = text.strip()
        summary = "current step changed"
    elif action == "complete":
        target = text.strip() or cur
        if not target:
            raise ValueError("Nothing to finish.")
        if text and target == cur and sum(t == cur for _, t in opened) > 1:
            raise ValueError("Rename the duplicate task first under Manage tasks.")
        body, found = check_task_line(body, target)
        if not found and target != cur:
            raise ValueError("Task no longer open. Reload the project.")
        if target == cur:
            cur = next((x for x in tasks_of(body)[0] if x), "")
        log = "Finished: " + target
        label, summary = "completion", "task finished"
    elif action in ("edit", "delete", "up", "down"):
        done = request.get("done") is True
        group = [(i, m) for i, m in rows if (m.group(1) != " ") == done]
        index = request.get("index")
        if type(index) != int or not 0 <= index < len(group):
            raise ValueError("Select an existing task.")
        pos, match = group[index]
        target = match.group(2).strip()
        if action == "edit":
            if not clean:
                raise ValueError("Enter a task.")
            if not done and (any(t == clean and i != pos for i, t in opened)
                             or (pos != current_row and clean == cur)):
                raise ValueError("Choose a different name. That step is already open.")
            lines[pos] = lines[pos][:match.start(2)] + clean
            if pos == current_row:
                cur = clean
            label, summary = "edit", "task edited"
        elif action == "delete":
            del lines[pos]
            if pos == current_row:
                cur = next((t for i, t in opened if i != pos and t), "")
            label, summary = "deletion", "task deleted"
            log = "Deleted task: " + target
        else:
            slots = [i for i, _ in group if i != current_row]
            if pos not in slots:
                raise ValueError("Switch steps to change the current task.")
            dest = slots.index(pos) + (1 if action == "down" else -1)
            if not 0 <= dest < len(slots):
                raise ValueError("Cannot move any farther.")
            other = slots[dest]
            lines[pos], lines[other] = lines[other], lines[pos]
            label, summary = "move", "task moved"
        body = "\n".join(lines)
    else:
        raise ValueError("Unknown task action.")
    if log:
        body = add_log(body, log)
    if cur != before[1]:
        fm = set_fm_value(fm, "next_action", cur)
    fm = set_fm_value(fm, "last_touched", today_iso())
    fm = set_fm_value(fm, "updated", today_us())
    with open(path, encoding="utf-8") as f:
        if raw != f.read():
            raise ValueError("The note changed. Reload before trying again.")
    atomic_write(path, "---\n" + fm + "\n---\n" + body)
    UNDO.pop(name, None)
    if label:
        UNDO[name] = dict(id=uuid.uuid4().hex, before=before, after=task_state(body, cur),
                          label=label, text=target)
    changelog(name, "updated: " + summary, name + ".md")
    return read_project(name)


def create_project(title, area):
    title = re.sub(r"[\\/:*?\"<>|#^\[\]]", "", title)
    title = " ".join(title.split()).strip(". ")
    if not title:
        raise ValueError("need a title")
    path = safe_name(title)
    if os.path.exists(path):
        raise ValueError("a project with that name exists")
    area = area if area in ("work", "personal") else "personal"
    text = f"""---
type: project
topic: Projects
status: someday
author: {NOTE_AUTHOR}
updated: {today_us()}
category: project
area: {area}
experiment: false
focus:
waiting_on:
who:
why:
done_looks_like:
due:
started: {today_iso()}
last_touched: {today_iso()}
next_action:
depends_on: []
related: []
---
# {title}

One or two lines: what is this?

## Tasks

## Links
-

## Log
- {today_us()}: Created from the Project Focus app.
"""
    atomic_write(path, text)
    changelog(title, "created: project note, someday", title + ".md")
    return read_project(title)


def get_current():
    try:
        with open(CURRENT, encoding="utf-8") as f:
            name = f.read().strip()
        if name and os.path.exists(safe_name(name)):
            return name
    except (OSError, ValueError):
        pass
    return ""


def set_current(name):
    if name:
        safe_name(name)
    atomic_write(CURRENT, (name or "") + "\n")  # app state, not logged in the changelog


SETUP_PAGE = b"""<!doctype html><meta charset="utf-8"><title>Project Focus</title>
<body style="font:18px system-ui;max-width:36em;margin:15vh auto;padding:0 1em">
<h1>Connect your vault</h1><p>In umbrelOS, open this app's settings and choose your
vault folder under folder access. It must contain <code>wiki/Projects</code>. Then reload this page.</p>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj, ctype="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        host = self.headers.get("Host", "")
        return host in (f"127.0.0.1:{PORT}", f"localhost:{PORT}") or "*" in ALLOWED_HOSTS or host.lower() in ALLOWED_HOSTS

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        u = urlparse(self.path)
        if u.path == "/healthz":
            return self._send(200, {"ok": True, "vault": os.path.isdir(PROJ)})
        if not os.path.isdir(PROJ):
            return self._send(503, SETUP_PAGE, "text/html; charset=utf-8")
        try:
            if u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                return self._send(200, {"projects": list_projects(), "current": get_current(),
                                        "today": today_us()})
            if u.path == "/api/project":
                name = parse_qs(u.query).get("name", [""])[0]
                p = read_project(name)
                if not p:
                    return self._send(404, {"error": "not found"})
                body = p.pop("body")
                task_info(p, body)
                p["intro"] = intro(body)
                p["log"] = log_lines(body)
                p["links"] = link_lines(body)
                p["tasks_open"], p["tasks_done"] = tasks_of(body)
                return self._send(200, p)
        except (ValueError, FileNotFoundError):
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        with write_lock:
            self._post()

    def _post(self):
        # Local-only guard: right host and a custom header a web page can't add cross-site.
        if not self._host_ok() or self.headers.get("X-Project-Focus") != "1":
            return self._send(403, {"error": "forbidden"})
        if not os.path.isdir(PROJ):
            return self._send(503, {"error": "The vault folder is not connected."})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(n) or b"{}")
            path = urlparse(self.path).path
            if path == "/api/update":
                p = update_project(data.get("name", ""), data.get("set"), data.get("log"))
                p.pop("body", None)
                return self._send(200, p)
            if path == "/api/task":
                p = task_op(data.get("name", ""), data.get("action", ""), data.get("text", ""), data)
                p.pop("body", None)
                return self._send(200, p)
            if path == "/api/focus":
                set_current(data.get("name", ""))
                return self._send(200, {"current": get_current()})
            if path == "/api/new":
                p = create_project(data.get("title", ""), data.get("area", "personal"))
                p.pop("body", None)
                return self._send(200, p)
        except (ValueError, FileNotFoundError) as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


if __name__ == "__main__":
    if not os.path.isdir(PROJ):
        print(f"Can't find {PROJ} yet; showing the setup page", file=sys.stderr, flush=True)
    srv = ThreadingHTTPServer((BIND, PORT), Handler)
    print(f"Project Focus is running at http://{BIND}:{PORT}  (Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
