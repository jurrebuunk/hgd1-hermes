"""CalDAV for phones: the board's tasks as iCalendar, for the Radicale server
in the same pod (../dav, at kanban.buunk.org/dav), plus app passwords and the
iPhone profile.

Each person who connects sees lists (calendars) named after boards: their
own, each colleague's, and each agent's, each with its own colour (a phone
may change colours and names; they're kept per person). Every open task is a VTODO (Reminders on an
iPhone); a task with a start time is also a VEVENT (Calendar). There are no
alarms: nothing on the phone pings unless its owner adds one. Each agent's
cron jobs for the coming weeks are a read-only "<agent>: routines" calendar.

Changes on the phone come back as the board's own operations: a new item is
a new task (in triage for an agent, todo for a person), ticking it off is
done, a due date or start time is the task's time, deleting it archives the
task, and moving it to another list hands it to that agent or person. Titles
and descriptions can be edited on people's boards only (Hermes's intake
doesn't edit them).

Radicale calls the loopback API (board.py's DAV listener, 127.0.0.1 only):

  POST   /auth                          {user, password} -> {ok}
  GET    /collections/<user>            [{name, displayname, color, readonly, props}]
  PUT    /meta/<user>/<board>           {props}: what the phone set on the list
  GET    /items/<user>/<board>          [{href, ics, modified}]
  PUT    /items/<user>/<board>/<href>   text/calendar -> {href, ics}
  DELETE /items/<user>/<board>/<href>
  POST   /move/<user>/<board>/<href>    {"to": <board>}

Phones choose their own file names (hrefs) for what they create; the
dav_refs table keeps which href is which task, so items never jump.
"""
import hashlib
import json
import hmac
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

B = None  # board.py, set by attach()

# Phones reach Radicale on the board's own host, under /dav.
HOST = os.environ.get("DAV_HOST", "kanban.buunk.org")
PREFIX = "/dav"
TZ = ZoneInfo(os.environ.get("DAV_TZ", "Europe/Amsterdam"))
# Each agent's cron jobs: a read-only list "routines-<agent>".
ROUTINES = "routines-"
DONE_DAYS = 14          # done tasks stay on the phone this long
ROUTINE_DAYS = 28       # cron occurrences shown ahead
PBKDF2_ROUNDS = 120_000
# Defaults (a phone may change them; dav_meta keeps that per person): you
# green, each colleague and each agent a colour of their own.
ME_COLOR = "#34C759"
PEOPLE_COLORS = ["#FF9500", "#FF2D55", "#AF52DE", "#A2845E", "#FFCC00", "#64D2FF"]
AGENT_COLORS = ["#7C5CFF", "#0A84FF", "#30B0C7", "#5E5CE6", "#FF6B6B"]
# What a phone may set on a list (PROPPATCH), kept per person.
META_KEYS = {"ICAL:calendar-color", "D:displayname", "ICAL:calendar-order", "C:calendar-description"}
HREF = re.compile(r"^[A-Za-z0-9_.@:+-]{1,200}\.ics$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id          TEXT PRIMARY KEY,
    user        TEXT NOT NULL,
    name        TEXT NOT NULL,
    salt        TEXT NOT NULL,
    hash        TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    last_used   INTEGER
);
-- Which href a phone uses for which task (and as todo or event).
CREATE TABLE IF NOT EXISTS dav_refs (
    board   TEXT NOT NULL,
    href    TEXT NOT NULL,
    task_id TEXT NOT NULL,
    kind    TEXT NOT NULL CHECK (kind IN ('todo', 'event')),
    uid     TEXT,
    PRIMARY KEY (board, href)
);
CREATE INDEX IF NOT EXISTS dav_refs_task ON dav_refs (board, task_id, kind);
-- What a person's phone set on a list (colour, name, order), per person.
CREATE TABLE IF NOT EXISTS dav_meta (
    user  TEXT NOT NULL,
    board TEXT NOT NULL,
    props TEXT NOT NULL,
    PRIMARY KEY (user, board)
);
"""


def attach(board_module):
    global B
    B = board_module
    if B.STORE:
        with B.STORE.lock:
            B.STORE.db.executescript(SCHEMA)


# --- app passwords ---------------------------------------------------------

def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()


def devices(user):
    with B.STORE.lock:
        rows = B.STORE.db.execute(
            "SELECT id, name, created_at, last_used FROM devices WHERE user = ? ORDER BY created_at", (user,)).fetchall()
    return [dict(r) for r in rows]


def add_device(user, name):
    """A new app password for user: (device, password). The password is
    only ever returned here."""
    password = "-".join(secrets.token_urlsafe(6)[:6] for _ in range(4))
    salt = secrets.token_hex(16)
    device = {"id": "d_" + secrets.token_hex(4), "name": name.strip()[:60] or "iPhone",
              "created_at": int(time.time()), "last_used": None}
    with B.STORE.lock:
        B.STORE.db.execute(
            "INSERT INTO devices (id, user, name, salt, hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (device["id"], user, device["name"], salt, _hash(password, salt), device["created_at"]))
    B.STORE.save()
    return device, password


def revoke(user, device_id):
    with B.STORE.lock:
        gone = B.STORE.db.execute("DELETE FROM devices WHERE id = ? AND user = ?", (device_id, user)).rowcount
    B.STORE.save()
    return bool(gone)


def check(user, password):
    """Whether password is one of user's app passwords (and note its use)."""
    if not (isinstance(user, str) and isinstance(password, str) and B.is_person(user)):
        return False
    with B.STORE.lock:
        rows = B.STORE.db.execute("SELECT id, salt, hash FROM devices WHERE user = ?", (user,)).fetchall()
    for row in rows:
        if hmac.compare_digest(_hash(password, row["salt"]), row["hash"]):
            with B.STORE.lock:
                B.STORE.db.execute("UPDATE devices SET last_used = ? WHERE id = ?", (int(time.time()), row["id"]))
            return True
    return False


def profile(user, password, device):
    """An iPhone configuration profile that adds the CalDAV account."""
    payload_id, account_id = str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()

    def x(s):
        return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
    <dict>
      <key>CalDAVAccountDescription</key><string>Kanban</string>
      <key>CalDAVHostName</key><string>{x(HOST)}</string>
      <key>CalDAVPort</key><integer>443</integer>
      <key>CalDAVUseSSL</key><true/>
      <key>CalDAVUsername</key><string>{x(user)}</string>
      <key>CalDAVPassword</key><string>{x(password)}</string>
      <key>CalDAVPrincipalURL</key><string>https://{x(HOST)}{PREFIX}/{x(user)}/</string>
      <key>PayloadDescription</key><string>Kanban tasks in Calendar and Reminders</string>
      <key>PayloadDisplayName</key><string>Kanban ({x(device["name"])})</string>
      <key>PayloadIdentifier</key><string>org.buunk.kanban.caldav.{account_id}</string>
      <key>PayloadType</key><string>com.apple.caldav.account</string>
      <key>PayloadUUID</key><string>{account_id}</string>
      <key>PayloadVersion</key><integer>1</integer>
    </dict>
  </array>
  <key>PayloadDisplayName</key><string>Kanban tasks</string>
  <key>PayloadDescription</key><string>Your board and the agents' boards in Calendar and Reminders.</string>
  <key>PayloadIdentifier</key><string>org.buunk.kanban.{payload_id}</string>
  <key>PayloadOrganization</key><string>buunk.org</string>
  <key>PayloadRemovalDisallowed</key><false/>
  <key>PayloadType</key><string>Configuration</string>
  <key>PayloadUUID</key><string>{payload_id}</string>
  <key>PayloadVersion</key><integer>1</integer>
</dict>
</plist>
"""


# --- iCalendar ---------------------------------------------------------------

def esc(text):
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def unesc(text):
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            n = text[i + 1]
            out.append("\n" if n in "nN" else n)
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def fold(line):
    """RFC 5545: lines of at most 75 octets, continued with a space."""
    data = line.encode()
    if len(data) <= 75:
        return line
    parts, current = [], b""
    for ch in line:
        b = ch.encode()
        if len(current) + len(b) > (75 if not parts else 74):
            parts.append(current.decode())
            current = b""
        current += b
    parts.append(current.decode())
    return "\r\n ".join(parts)


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def calendar(components):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//buunk.org//kanban board//EN", "CALSCALE:GREGORIAN"]
    lines += components
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


ICAL_PRIORITY = {3: 1, 2: 5, 1: 9}          # board -> iCalendar (1 high, 9 low)


def board_priority(value):
    if not value:
        return 0
    return 3 if value <= 4 else 2 if value == 5 else 1


def is_end_of_day(ts):
    local = datetime.fromtimestamp(ts, TZ)
    return (local.hour, local.minute) == (23, 59)


def vtodo(board, task, schedule, uid):
    now = utc(time.time())
    lines = ["BEGIN:VTODO", f"UID:{uid}", f"DTSTAMP:{now}", f"SUMMARY:{esc(task.get('title') or task['id'])}"]
    if task.get("body"):
        lines.append(f"DESCRIPTION:{esc(task['body'])}")
    if task.get("created_at"):
        lines.append(f"CREATED:{utc(task['created_at'])}")
    prio = ICAL_PRIORITY.get(task.get("priority") or 0)
    if prio:
        lines.append(f"PRIORITY:{prio}")
    if task.get("tenant"):
        lines.append(f"CATEGORIES:{esc(task['tenant'])}")
    status = task.get("status")
    if status == "done":
        lines += ["STATUS:COMPLETED", f"COMPLETED:{utc(task.get('completed_at') or time.time())}", "PERCENT-COMPLETE:100"]
    elif status in ("ready", "running", "review"):
        lines.append("STATUS:IN-PROCESS")
    else:
        lines.append("STATUS:NEEDS-ACTION")
    if schedule:
        if schedule["kind"] == "due":
            if is_end_of_day(schedule["start"]):
                day = datetime.fromtimestamp(schedule["start"], TZ).strftime("%Y%m%d")
                lines.append(f"DUE;VALUE=DATE:{day}")
            else:
                lines.append(f"DUE:{utc(schedule['start'])}")
        else:
            lines.append(f"DTSTART:{utc(schedule['start'])}")
            lines.append(f"DUE:{utc(schedule.get('end') or schedule['start'])}")
    lines.append(f"URL:https://kanban.buunk.org/#/")
    lines.append("END:VTODO")
    return lines


def vevent(task, schedule, uid):
    start, end = schedule["start"], schedule.get("end") or schedule["start"] + 3600
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{utc(time.time())}", f"DTSTART:{utc(start)}", f"DTEND:{utc(end)}",
             f"SUMMARY:{esc(task.get('title') or task['id'])}"]
    if task.get("body"):
        lines.append(f"DESCRIPTION:{esc(task['body'])}")
    lines.append("STATUS:CONFIRMED")
    lines.append("TRANSP:OPAQUE")
    lines.append("END:VEVENT")
    return lines


def parse(text):
    """The first VTODO or VEVENT of an iCalendar text: (kind, {NAME: [(params, value)]})."""
    raw = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = []
    for line in raw:
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    kind, props, depth = None, {}, 0
    for line in lines:
        name_part, _, value = line.partition(":")
        name, *params = name_part.split(";")
        name = name.upper()
        if name == "BEGIN":
            if kind is None and value.upper() in ("VTODO", "VEVENT"):
                kind = value.upper()
                depth = 1
            elif kind is not None:
                depth += 1
            continue
        if name == "END":
            if kind is not None:
                depth -= 1
                if depth == 0:
                    break
            continue
        if kind is not None and depth == 1:
            pdict = {}
            for p in params:
                k, _, v = p.partition("=")
                pdict[k.upper()] = v.strip('"')
            props.setdefault(name, []).append((pdict, value))
    if kind is None:
        raise ValueError("no VTODO or VEVENT")
    return kind, props


def first(props, name):
    values = props.get(name)
    return values[0] if values else (None, None)


def when_of(props, name):
    """(Unix seconds, whether it was a date without a time), or (None, False)."""
    params, value = first(props, name)
    if not value:
        return None, False
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        day = datetime.strptime(value[:8], "%Y%m%d")
        return int(day.replace(hour=23, minute=59, tzinfo=TZ).timestamp()), True
    if value.endswith("Z"):
        return int(datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()), False
    try:
        tz = ZoneInfo(params.get("TZID", "")) if params.get("TZID") else TZ
    except Exception:  # an unknown time zone name: local time
        tz = TZ
    return int(datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=tz).timestamp()), False


def text_of(props, name):
    _, value = first(props, name)
    return unesc(value) if value is not None else None


# --- collections and items ---------------------------------------------------

def is_routines(board):
    return board.startswith(ROUTINES) and board[len(ROUTINES):] in B.AGENTS


def people():
    """Everyone with a board, in a fixed order (so colours don't move)."""
    return sorted(p for p in (B.STORE.boards() if B.STORE else []) if B.is_person(p) and not p.startswith(ROUTINES))


def collections(user):
    """The lists a person sees: their own board, each colleague's, each
    agent's, and each agent's routines (read-only). With what their phone
    set on them (colour, name, order) over the defaults."""
    if not B.is_person(user):
        return []
    out = [{"name": user, "displayname": user.capitalize(), "color": ME_COLOR, "readonly": False, "kind": "me"}]
    others = [p for p in people() if p != user]
    for i, person in enumerate(others):
        out.append({"name": person, "displayname": person.capitalize(),
                    "color": PEOPLE_COLORS[i % len(PEOPLE_COLORS)], "readonly": False, "kind": "person"})
    for i, agent in enumerate(B.AGENTS):
        out.append({"name": agent, "displayname": agent, "color": AGENT_COLORS[i % len(AGENT_COLORS)],
                    "readonly": False, "kind": "agent"})
    for i, agent in enumerate(B.AGENTS):
        out.append({"name": ROUTINES + agent, "displayname": f"{agent}: routines",
                    "color": AGENT_COLORS[i % len(AGENT_COLORS)], "readonly": True, "kind": "routines"})
    stored = saved_meta(user)
    for c in out:
        c["props"] = stored.get(c["name"], {})
    return out


def saved_meta(user):
    with B.STORE.lock:
        rows = B.STORE.db.execute("SELECT board, props FROM dav_meta WHERE user = ?", (user,)).fetchall()
    return {r["board"]: json.loads(r["props"]) for r in rows}


def set_meta(user, board, props):
    """Keep what a phone set on a list (only colour, name, order, description)."""
    if not allowed(user, board) or not isinstance(props, dict):
        return 403, {"error": "not your list"}
    kept = {k: str(v)[:200] for k, v in props.items() if k in META_KEYS and v is not None}
    with B.STORE.lock:
        B.STORE.db.execute("INSERT OR REPLACE INTO dav_meta (user, board, props) VALUES (?, ?, ?)",
                           (user, board, json.dumps(kept)))
    B.STORE.save()
    return 200, {"props": kept}


def allowed(user, board):
    """A person sees every person's board (task management, not private
    calendars), every agent's, and the agents' routines."""
    if not B.is_person(user) or not isinstance(board, str):
        return False
    if board.startswith(ROUTINES):  # reserved for agents' routines, never a person
        return is_routines(board)
    return board in B.AGENTS or B.is_person(board)


def _refs(board):
    with B.STORE.lock:
        rows = B.STORE.db.execute("SELECT href, task_id, kind, uid FROM dav_refs WHERE board = ?", (board,)).fetchall()
    return [dict(r) for r in rows]


def _ref(board, href):
    with B.STORE.lock:
        row = B.STORE.db.execute("SELECT href, task_id, kind, uid FROM dav_refs WHERE board = ? AND href = ?",
                                 (board, href)).fetchone()
    return dict(row) if row else None


def _set_ref(board, href, task_id, kind, uid):
    with B.STORE.lock:
        B.STORE.db.execute("INSERT OR REPLACE INTO dav_refs (board, href, task_id, kind, uid) VALUES (?, ?, ?, ?, ?)",
                           (board, href, task_id, kind, uid))
    B.STORE.save()


def _drop_refs(board, task_id, kind=None):
    with B.STORE.lock:
        if kind:
            B.STORE.db.execute("DELETE FROM dav_refs WHERE board = ? AND task_id = ? AND kind = ?", (board, task_id, kind))
        else:
            B.STORE.db.execute("DELETE FROM dav_refs WHERE board = ? AND task_id = ?", (board, task_id))
    B.STORE.save()


def board_tasks(board):
    """The tasks of one board a phone shows: open ones, and done ones from
    the last DONE_DAYS days."""
    _, payload, error = B.read_board(board)
    if error:
        raise RuntimeError(error)
    cutoff = time.time() - DONE_DAYS * 86400
    tasks = []
    for column in payload.get("columns", []):
        if column["name"] in B.HIDDEN:
            continue
        for task in column.get("tasks", []):
            task = {**task, "status": column["name"]}
            if task["status"] == "done" and (task.get("completed_at") or 0) < cutoff:
                continue
            tasks.append(task)
    return tasks


def items(user, board):
    """[{href, ics, modified}] of one list."""
    if is_routines(board):
        return routine_items(board[len(ROUTINES):])
    refs = _refs(board)
    by_task = {(r["task_id"], r["kind"]): r for r in refs}
    out = []
    for task in board_tasks(board):
        schedule = B.STORE.schedule_of(board, task["id"]) if B.STORE else None
        todo = by_task.get((task["id"], "todo"))
        uid = (todo or {}).get("uid") or f"{board}-{task['id']}@kanban.buunk.org"
        href = (todo or {}).get("href") or f"{task['id']}.ics"
        modified = task.get("completed_at") or task.get("started_at") or task.get("created_at") or 0
        out.append({"href": href, "ics": calendar(vtodo(board, task, schedule, uid)), "modified": modified})
        if schedule and schedule["kind"] == "at":
            event = by_task.get((task["id"], "event"))
            euid = (event or {}).get("uid") or f"{board}-{task['id']}-at@kanban.buunk.org"
            ehref = (event or {}).get("href") or f"{task['id']}-at.ics"
            out.append({"href": ehref, "ics": calendar(vevent(task, schedule, euid)),
                        "modified": schedule.get("updated_at") or modified})
    return out


def routine_items(agent):
    now = time.time()
    status, payload = B.calendar({"from": [str(int(now) - 86400)], "to": [str(int(now) + ROUTINE_DAYS * 86400)]})
    out = []
    for item in (payload.get("items", []) if status == 200 else []):
        if item.get("type") != "job" or item.get("board") != agent:
            continue
        start = int(item["start"])
        uid = f"job-{item['board']}-{item.get('id')}-{start}@kanban.buunk.org"
        task = {"id": uid, "title": f"{item['board']}: {item.get('title') or item.get('id')}"}
        out.append({"href": f"job-{item['board']}-{item.get('id')}-{start}.ics",
                    "ics": calendar(vevent(task, {"start": start, "end": start + 900}, uid)), "modified": start})
    return out


def _task_of(board, href):
    """(task_id, kind) for an href of this board, or (None, None)."""
    ref = _ref(board, href)
    if ref:
        return ref["task_id"], ref["kind"]
    m = re.fullmatch(r"(.+?)(-at)?\.ics", href)
    if not m:
        return None, None
    return m.group(1), ("event" if m.group(2) else "todo")


def put(user, board, href, text, who):
    """A phone's new or changed item: (status, payload)."""
    if is_routines(board):
        return 403, {"error": "Agent routines are read-only"}
    if not HREF.match(href):
        return 400, {"error": "bad href"}
    try:
        kind, props = parse(text)
    except ValueError as error:
        return 400, {"error": str(error)}
    if props.get("RRULE"):
        return 400, {"error": "repeating items aren't supported; the agents' routines are their own"}
    uid = text_of(props, "UID") or f"{uuid.uuid4()}@phone"
    task_id, ref_kind = _task_of(board, href)
    current, task = B.task_status(board, task_id) if task_id else (None, None)
    if current is None or current in B.HIDDEN:
        return _create(user, board, href, kind, props, uid, who)
    return _update(board, href, task_id, task, current, kind, props, uid, who)


def _when(kind, props):
    """The board's when for an item: {"kind", "start", "end"} or None."""
    if kind == "VEVENT":
        start, _ = when_of(props, "DTSTART")
        end, _ = when_of(props, "DTEND")
        return {"kind": "at", "start": start, "end": end or start + 3600} if start else None
    due, _ = when_of(props, "DUE")
    start, start_is_date = when_of(props, "DTSTART")
    if start and due and not start_is_date and due > start:
        return {"kind": "at", "start": start, "end": due}
    if due:
        return {"kind": "due", "start": due}
    return None


def _create(user, board, href, kind, props, uid, who):
    title = (text_of(props, "SUMMARY") or "").strip() or "(untitled)"
    person = B.is_person(board)
    body = {"title": title[:300], "assignee": {"kind": "person" if person else "agent", "name": board},
            # An agent starts what's in ready: from a phone it waits in triage for an OK.
            "start": "todo" if person else "triage"}
    if text_of(props, "DESCRIPTION"):
        body["body"] = text_of(props, "DESCRIPTION")[:60000]
    prio = first(props, "PRIORITY")[1]
    if prio and prio.isdigit():
        body["priority"] = board_priority(int(prio))
    when = _when(kind, props)
    if when:
        body["when"] = when
    status, payload = B.create(body, who=who)
    if status != 200:
        return status, payload
    task_id = payload["task"]["id"]
    _set_ref(board, href, task_id, "todo" if kind == "VTODO" else "event", uid)
    done = (first(props, "STATUS")[1] or "").upper() == "COMPLETED"
    if done and kind == "VTODO":
        B.set_status(board, task_id, "done")
    return 201, {"href": href, "task": task_id}


def _update(board, href, task_id, task, current, kind, props, uid, who):
    _set_ref(board, href, task_id, "todo" if kind == "VTODO" else "event", uid)
    problems = []
    if kind == "VTODO":
        title, body = text_of(props, "SUMMARY"), text_of(props, "DESCRIPTION")
        edits = {}
        if title is not None and title.strip() and title.strip() != (task.get("title") or ""):
            edits["title"] = title.strip()[:300]
        if body is not None and body != (task.get("body") or "") and (body or task.get("body")):
            edits["body"] = body[:60000]
        if edits and not B.is_person(board):
            # Hermes's intake doesn't edit them: the board's version stays,
            # and the phone shows it again on its next sync.
            print(f"dav: {board}/{task_id}: title/description edits of an agent's task ignored", flush=True)
        elif edits:
            B.STORE.patch(board, task_id, edits)
        prio = first(props, "PRIORITY")[1]
        if prio is not None and prio.strip().isdigit():
            new = board_priority(int(prio))
            if new != (task.get("priority") or 0):
                B.update(board, task_id, {"priority": new})
        state = (first(props, "STATUS")[1] or "").upper()
        if state == "COMPLETED" and current != "done":
            why = B.set_status(board, task_id, "done")
            if why:
                problems.append(f"not done: {why}")
        elif state in ("NEEDS-ACTION", "IN-PROCESS", "") and current == "done":
            B.set_status(board, task_id, "todo")
    when = _when(kind, props)
    schedule = B.STORE.schedule_of(board, task_id)
    if when:
        same = schedule and schedule["kind"] == when["kind"] and schedule["start"] == when["start"] \
            and (when["kind"] == "due" or schedule.get("end") == when.get("end"))
        if not same:
            status, payload = B.put_schedule(board, task_id, when, who=who)
            if status != 200:
                problems.append(payload.get("error", f"HTTP {status}"))
    elif kind == "VTODO" and schedule and schedule["kind"] == "due":
        B.delete_schedule(board, task_id, who=who)
    for problem in problems:
        # The phone gets the board's state back on its next sync.
        print(f"dav: {board}/{task_id}: {problem}", flush=True)
    return 200, {"href": href, "task": task_id}


def delete(user, board, href, who):
    if is_routines(board):
        return 403, {"error": "Agent routines are read-only"}
    task_id, kind = _task_of(board, href)
    if not task_id:
        return 404, {"error": "not found"}
    if kind == "event":
        # The calendar event of a start time: no time, the task stays.
        status, payload = B.delete_schedule(board, task_id, who=who)
        _drop_refs(board, task_id, "event")
        return (204, {}) if status in (200, 404) else (status, payload)
    why = B.set_status(board, task_id, "archived")
    if why:
        return 409, {"error": why}
    _drop_refs(board, task_id)
    return 204, {}


def move(user, board, href, to, who):
    """Moving an item to another list hands the task to that board."""
    if is_routines(board) or not isinstance(to, str) or is_routines(to) or not allowed(user, to):
        return 403, {"error": "can't move there"}
    task_id, _ = _task_of(board, href)
    if not task_id:
        return 404, {"error": "not found"}
    assignee = {"kind": "person" if B.is_person(to) else "agent", "name": to}
    status, payload = B.update(board, task_id, {"assignee": assignee})
    if status != 200:
        return status, payload
    _drop_refs(board, task_id)
    new_board, new_id = payload["agent"], (payload.get("task") or {}).get("id") or task_id
    _set_ref(new_board, href, new_id, "todo", None)
    return 200, {"href": href, "task": new_id, "board": new_board}
