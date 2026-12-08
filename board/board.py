"""Kanban board: one view of every Hermes agent's kanban board.

Behind OAuth2 Proxy (Keycloak, /admins) on loopback. For each agent in AGENTS
it reads GET /board from that agent's kanban intake sidecar with the shared
read-only token, and merges the columns. Moving a card between columns goes to
the agent's intake with the shared move token (status only). Removing a card
is moving it to archived: Hermes keeps it, but its GET /board leaves archived
tasks out, so it stays off the board. The page is the React app in web/,
built into DIST. See README.md.

  GET /            the page (DIST/index.html), and its files under /assets/
  GET /api/board   {agents: [...], columns: [...], tasks: [...]}
  GET /api/me      {name, username, email, picture}: who is signed in
  GET /api/sessions[?agent=&offset=]  {agents: [{name, ok, error, sessions,
                   has_more, offset}], now}: each agent's sessions, metadata
                   only, with a state (working, idle, ended) and, for a
                   running board task, its task id
  POST /api/tasks/<agent>/<id>/status  {"status": ...}: move a card
                                        ("archived" removes it from the board)
  POST /api/tasks  {title, body?, tenant?, priority?, start?, assignee, when?}:
                   a new task; assignee {"kind": "agent"|"person", "name": ...};
                   start "triage", "todo" or "ready" (default); when a time
                   as for PUT /api/schedule (start at: created in todo, then
                   parked, so no agent starts it first)
  POST /api/tasks/<agent>/<id>  {assignee?, priority?}: change a card. A new
                   assignee on another board is a new task there (same title,
                   body, tag, priority, time) and the old one archived
  PUT /api/schedule/<board>/<id>  {kind: "at"|"due", start, end?} (Unix
                   seconds): a task's time. "at" (start at) parks it in
                   scheduled until start; "due" (due by) only shows on the
                   calendar
  DELETE /api/schedule/<board>/<id>  no time: a task waiting in scheduled
                   goes back to todo
  GET /api/calendar?from=&to=  {items: [...], now}: scheduled and due tasks,
                   agents' cron job occurrences and task runs in [from, to)
                   (Unix seconds or ISO dates)

Times are kept here (Hermes stores none for scheduled), in the people
database's schedule table (people.py), so they are backed up with it. A
ticker thread moves "at" tasks to ready at their start, and drops the rows of
tasks that are archived or gone.

People are anyone assigned who isn't an agent. Each person has their own
board, kept here in SQLite (people.py, PEOPLE_DB) and answering like an
agent's kanban intake: every request for a board that isn't an agent's goes
to it. Agents that manage boards (bitch) reach the same boards on the peer
port (PEER_LISTEN_PORT) with the shared peer token, as with agent-board.

  python3 board.py migrate-people <agent>   moves people's tasks from that
                                            agent's board to their own boards
  GET /healthz     liveness
"""
import base64
import contextlib
import datetime
import hmac
import http.client
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import dav
import people
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = int(os.environ.get("LISTEN_PORT", "8080"))
AGENTS = os.environ.get("AGENTS", "").split()
TOKEN = os.environ.get("KANBAN_READ_TOKEN", "")
MOVE_TOKEN = os.environ.get("KANBAN_MOVE_TOKEN", "")
# Where a card may be dropped (the intake allows the same); archived is Remove.
MOVE_TO = {"triage", "todo", "ready", "review", "blocked", "done", "archived"}
MOVE_PATH = re.compile(r"^/api/tasks/([a-z0-9-]{1,63})/([A-Za-z0-9_.:-]{1,128})/status$")
TASK_PATH = re.compile(r"^/api/tasks/([a-z0-9-]{1,63})/([A-Za-z0-9_.:-]{1,128})$")
# A task's board may be an agent's or a person's (a username).
SCHEDULE_PATH = re.compile(r"^/api/schedule/([a-z0-9][a-z0-9._-]{0,63})/([A-Za-z0-9_.:-]{1,128})$")
# People's boards: the database and the snapshot the backup sidecar uploads.
PEOPLE_DB = os.environ.get("PEOPLE_DB", "")
STORE = people.Store(PEOPLE_DB, os.environ.get("PEOPLE_SNAPSHOT") or None) if PEOPLE_DB else None
# Agents with agent-board reach people's boards here, with the peer token.
PEER_LISTEN = int(os.environ.get("PEER_LISTEN_PORT", "0"))
# Radicale (../dav) in the same pod, on loopback only: dav.py's API.
DAV_LISTEN = int(os.environ.get("DAV_LISTEN_PORT", "0"))
DEVICE_PATH = re.compile(r"^/api/devices/(d_[0-9a-f]{8})/revoke$")
DAV_PATH = re.compile(r"^/(items|move|meta)/([a-z0-9][a-z0-9._-]{0,63})/([a-z0-9][a-z0-9._-]{0,63})(?:/([^/]{1,200}))?$")
PEER_TOKEN = os.environ.get("KANBAN_PEER_TOKEN", "")
PEER_PATH = re.compile(r"^/people/([a-z0-9][a-z0-9._-]{0,63})(/.*)$")
# Any board's task for agents: /assign/<board>/<id>, /schedule/<board>/<id>.
PEER_TASK_PATH = re.compile(r"^/(assign|schedule)/([a-z0-9][a-z0-9._-]{0,63})/([A-Za-z0-9_.:-]{1,128})$")
# A person's Keycloak username, as Hermes stores it in assignee.
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
# What an agent's own tasks carry as assignee (its profile).
AGENT_ASSIGNEES = {None, "", "default"}
MAX_TITLE = 300
# Each agent's kanban intake sidecar, by agent name.
AGENT_URL = os.environ.get("AGENT_URL", "http://hermes.hermes-{agent}.svc.cluster.local:8650")
DIST = os.path.realpath(os.environ.get("DIST", os.path.join(os.path.dirname(os.path.abspath(__file__)), "dist")))
# What a card shows; everything else on the board stays in the agent.
FIELDS = (
    "id", "title", "status", "assignee", "tenant", "priority", "created_at",
    "started_at", "completed_at", "body", "latest_summary", "comment_count",
    "progress", "warnings",
)
MAX_TEXT = 4000
# Removed cards: never shown, even if an agent's board lists them.
HIDDEN = {"archived"}
# Sessions: one page per agent; the intake already keeps message text in the pod.
SESSION_PAGE = 50
SESSION_FIELDS = (
    "id", "source", "title", "model", "started_at", "ended_at", "end_reason",
    "last_active", "message_count", "tool_call_count", "input_tokens",
    "output_tokens", "estimated_cost_usd", "actual_cost_usd", "parent_session_id",
)
# Active this recently: the agent is working in it now.
WORKING_SECONDS = 90
# A board task's worker session starts within this long of its run.
WORKER_MATCH_SECONDS = 600


def is_person(name):
    """A person's board: a username, not an agent, with people's boards on."""
    return bool(STORE) and isinstance(name, str) and bool(USERNAME.match(name)) \
        and name not in AGENTS and name != "default"


def known(name):
    return name in AGENTS or is_person(name)


def intake(agent, method, path, token, body=None):
    """(status, payload) from the agent's kanban intake, or (None, error).
    A person's board answers the same requests from the people store."""
    if agent not in AGENTS:
        if is_person(agent):
            return STORE.handle(agent, method, path, body, created_by="board")
        return None, f"unknown board {agent}"
    url = urllib.parse.urlsplit(AGENT_URL.format(agent=agent))
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=10)
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        raw = response.read()
    except OSError as error:
        return None, f"unreachable: {error}"
    finally:
        conn.close()
    try:
        return response.status, json.loads(raw)
    except ValueError:
        return response.status, {"error": f"HTTP {response.status}, not JSON"}


def read_board(agent):
    status, payload = intake(agent, "GET", "/board", TOKEN)
    if status is None:
        return agent, None, payload
    if status != 200:
        return agent, None, f"HTTP {status}: {payload.get('error', '')}"[:200]
    return agent, payload, None


def move(agent, task_id, body):
    """Move a card: (status, payload) for the page."""
    if not known(agent):
        return 404, {"error": f"unknown agent {agent}"}
    if not isinstance(body, dict) or set(body) != {"status"} or body["status"] not in MOVE_TO:
        return 400, {"error": f"status must be one of {', '.join(sorted(MOVE_TO))}"}
    if not MOVE_TOKEN:
        return 503, {"error": "moving cards is not configured (no KANBAN_MOVE_TOKEN)"}
    status, payload = intake(agent, "PATCH", f"/tasks/{task_id}", MOVE_TOKEN, {"status": body["status"]})
    if status is None:
        return 502, {"error": payload}
    if status != 200:
        # Hermes explains refusals in detail (e.g. a parent that isn't done).
        detail = payload.get("detail") or payload.get("error") or f"HTTP {status}"
        return status, {"error": detail if isinstance(detail, str) else json.dumps(detail)}
    # Moved by hand: a start time it was waiting for no longer applies (a due
    # date stays); archived, the ticker drops the row anyway.
    if STORE:
        with schedule_lock(agent, task_id):
            old = STORE.schedule_of(agent, task_id)
            if old and old["kind"] == "at" and not old["fired_at"]:
                STORE.drop_schedule(agent, task_id)
    return 200, {"ok": True, "task": {k: (payload.get("task") or {}).get(k) for k in ("id", "status")}}


def person_of(task_assignee, agent):
    """The person a card is for, or None when it's the agent's own."""
    if is_person(agent):
        return agent
    if task_assignee in AGENT_ASSIGNEES or task_assignee == agent or task_assignee in AGENTS:
        return None
    return task_assignee


def target(assignee):
    """(board, assignee to store) for {"kind", "name"}, or (None, error)."""
    if not isinstance(assignee, dict) or set(assignee) != {"kind", "name"}:
        return None, 'assignee must be {"kind": "agent" or "person", "name": ...}'
    kind, name = assignee["kind"], assignee["name"]
    if kind == "agent":
        if name not in AGENTS:
            return None, f"unknown agent {name}"
        return name, "default"
    if kind == "person":
        if not STORE:
            return None, "people's boards are not configured (no PEOPLE_DB)"
        if not is_person(name):
            return None, "a person is a lowercase username"
        return name, name
    return None, 'assignee kind must be "agent" or "person"'


def priority_ok(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 9


def create(body, who="?"):
    """A new task on the assignee's board: (status, payload)."""
    if not isinstance(body, dict) or not set(body) <= {"title", "body", "tenant", "priority", "triage", "start", "assignee", "when"}:
        return 400, {"error": "fields: title, body, tenant, priority, start, assignee, when"}
    when = body.get("when")
    if when is not None:
        if not STORE:
            return 400, {"error": "times are not configured (no PEOPLE_DB)"}
        checked, error = check_when(when)
        if checked is None:
            return 400, {"error": error}
        # Waiting for its start: never ready (an agent would claim it first).
        if checked[0] == "at":
            body = {**body, "start": "todo"}
    title = body.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        return 400, {"error": f"a title of 1..{MAX_TITLE} characters is required"}
    for key in ("body", "tenant"):
        if key in body and not isinstance(body[key], str):
            return 400, {"error": f"{key} must be text"}
    if "priority" in body and not priority_ok(body["priority"]):
        return 400, {"error": "priority must be 0..9"}
    if "triage" in body and not isinstance(body["triage"], bool):
        return 400, {"error": "triage must be true or false"}
    start = body.get("start", "triage" if body.get("triage") else "ready")
    if start not in ("triage", "todo", "ready"):
        return 400, {"error": "start must be triage, todo or ready"}
    agent, assignee = target(body.get("assignee"))
    if agent is None:
        return 400, {"error": assignee}
    if not MOVE_TOKEN:
        return 503, {"error": "creating tasks is not configured (no KANBAN_MOVE_TOKEN)"}
    new = {"title": title.strip(), "assignee": assignee}
    for key in ("body", "tenant"):
        if body.get(key, "").strip():
            new[key] = body[key].strip()
    if body.get("priority"):
        new["priority"] = body["priority"]
    # Todo starts in triage and is moved right after: created as ready, an
    # agent's dispatcher could claim it first.
    if start in ("triage", "todo"):
        new["triage"] = True
    status, payload = intake(agent, "POST", "/tasks", MOVE_TOKEN, new)
    if status is None:
        return 502, {"error": payload}
    if status not in (200, 201):
        return status, {"error": refusal(payload, status)}
    task = payload.get("task") or {}
    result = {"ok": True, "agent": agent, "task": {k: task.get(k) for k in ("id", "status", "assignee")}}
    if start == "todo" and task.get("id"):
        status, payload = intake(agent, "PATCH", f"/tasks/{task['id']}", MOVE_TOKEN, {"status": "todo"})
        if status == 200:
            result["task"]["status"] = "todo"
        else:
            why = payload if status is None else refusal(payload, status)
            result["warning"] = f"created in triage, not todo: {why}"
    if when is not None and task.get("id"):
        status, payload = put_schedule(agent, task["id"], when, who)
        if status == 200:
            result["task"]["status"] = payload["task"]["status"]
            result["schedule"] = payload["schedule"]
        else:
            result["warning"] = f"created, but without its time: {payload.get('error')}"
    return 200, result


def refusal(payload, status):
    detail = payload.get("detail") or payload.get("error") or f"HTTP {status}"
    return detail if isinstance(detail, str) else json.dumps(detail)


def update(agent, task_id, body):
    """Change a card's assignee and/or priority: (status, payload). Another
    board means a new task there and the old one archived."""
    if not known(agent):
        return 404, {"error": f"unknown agent {agent}"}
    if not isinstance(body, dict) or not body or not set(body) <= {"assignee", "priority"}:
        return 400, {"error": "fields: assignee, priority"}
    if "priority" in body and not priority_ok(body["priority"]):
        return 400, {"error": "priority must be 0..9"}
    if not MOVE_TOKEN:
        return 503, {"error": "changing tasks is not configured (no KANBAN_MOVE_TOKEN)"}
    to_agent, assignee = (agent, None)
    if "assignee" in body:
        to_agent, assignee = target(body["assignee"])
        if to_agent is None:
            return 400, {"error": assignee}
    if to_agent == agent:
        patch = {k: v for k, v in (("assignee", assignee), ("priority", body.get("priority"))) if v is not None}
        status, payload = intake(agent, "PATCH", f"/tasks/{task_id}", MOVE_TOKEN, patch)
        if status is None:
            return 502, {"error": payload}
        if status != 200:
            return status, {"error": refusal(payload, status)}
        return 200, {"ok": True, "agent": agent, "task": {"id": task_id}}
    # Another board: copy it there, then archive the original.
    status, payload = intake(agent, "GET", f"/tasks/{task_id}", TOKEN)
    if status is None:
        return 502, {"error": payload}
    if status != 200:
        return status, {"error": refusal(payload, status)}
    old = payload.get("task") or {}
    # The key names the target too: a retry of this move returns its copy,
    # a move of the same original to someone else makes a new one.
    new = {"title": old.get("title") or task_id, "assignee": assignee,
           "idempotency_key": f"move:{agent}/{task_id}->{to_agent}/{assignee}"}
    if old.get("body"):
        new["body"] = old["body"]
    if old.get("tenant"):
        new["tenant"] = old["tenant"]
    priority = body.get("priority", old.get("priority"))
    if priority:
        new["priority"] = priority
    status, payload = intake(to_agent, "POST", "/tasks", MOVE_TOKEN, new)
    if status is None:
        return 502, {"error": payload}
    if status not in (200, 201):
        return status, {"error": refusal(payload, status)}
    task = payload.get("task") or {}
    # Never archive the original unless the copy is for whom it was asked.
    if task.get("assignee") != assignee:
        return 409, {"error": f"the copy on {to_agent} ({task.get('id')}) is assigned to "
                              f"{task.get('assignee')!r}, not {assignee!r}; the original is left as it is"}
    result = {"ok": True, "agent": to_agent, "task": {"id": task.get("id"), "status": task.get("status")},
              "moved_from": f"{agent}/{task_id}"}
    # Its time comes along; a start time it still waits for parks the copy.
    if STORE and task.get("id"):
        with schedule_lock(agent, task_id), schedule_lock(to_agent, task["id"]):
            old_time = STORE.schedule_of(agent, task_id)
            moved = STORE.move_schedule(agent, task_id, to_agent, task["id"]) if old_time else None
            if moved and moved["kind"] == "at" and not moved["fired_at"]:
                why = park(to_agent, task["id"], task.get("status"))
                if why:
                    result["warning"] = f"its start time came along, but it couldn't wait in scheduled: {why}"
                else:
                    result["task"]["status"] = "scheduled"
    status, payload = intake(agent, "PATCH", f"/tasks/{task_id}", MOVE_TOKEN, {"status": "archived"})
    if status != 200:
        why = payload if status is None else refusal(payload, status)
        result["warning"] = f"copied to {to_agent}, but the original on {agent} is still there: {why}"
    return 200, result

# --- Times: "at" (start at) and "due" (due by), kept in the schedule table ---

KINDS = ("at", "due")
# How often the ticker looks for tasks whose start has come.
TICK_SECONDS = 30
# A time this far from now is a typo, not a plan.
MAX_AHEAD = 5 * 366 * 86400
MAX_LENGTH = 14 * 86400
# What a task may be parked from (Hermes: schedule_task); the people store
# takes anything, but a finished task has nothing left to start.
UNSTARTABLE = {"done", "archived"}

# One task's time is changed (PUT/DELETE, a move, a reassignment) or fired by
# the ticker under its lock, from the row and status read inside it: the
# ticker never starts a task from a row an edit has replaced or removed.
_SCHEDULE_LOCKS = {}
_SCHEDULE_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def schedule_lock(board_name, task_id):
    key = (board_name, task_id)
    with _SCHEDULE_LOCKS_GUARD:
        entry = _SCHEDULE_LOCKS.setdefault(key, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _SCHEDULE_LOCKS_GUARD:
            entry[1] -= 1
            if not entry[1]:
                del _SCHEDULE_LOCKS[key]


def schedule_view(row):
    """What a card and the calendar show of a schedule row."""
    if not row:
        return None
    return {"kind": row["kind"], "start": row["start"], "end": row["end"], "fired_at": row.get("fired_at"),
            "updated_at": row.get("updated_at"), "by": row.get("created_by")}


def check_when(body):
    """(kind, start, end) from {kind, start, end?}, or (None, error)."""
    if not isinstance(body, dict) or not {"kind", "start"} <= set(body) <= {"kind", "start", "end"}:
        return None, 'a time is {"kind": "at" or "due", "start": <Unix seconds>, "end"?: <Unix seconds>}'
    kind, start, end = body["kind"], body["start"], body.get("end")
    if kind not in KINDS:
        return None, 'kind must be "at" (start at) or "due" (due by)'
    whole = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v == v
    if not whole(start) or abs(start - time.time()) > MAX_AHEAD:
        return None, "start must be a time (Unix seconds) within five years of now"
    if end is not None and (not whole(end) or not 0 < end - start <= MAX_LENGTH):
        return None, "end must be after start, at most 14 days later"
    return (kind, int(start), None if end is None else int(end)), None


def task_status(board_name, task_id):
    """(status, task) of one task, or (None, (http status, error))."""
    status, payload = intake(board_name, "GET", f"/tasks/{task_id}", TOKEN)
    if status is None:
        return None, (502, payload)
    if status != 200:
        return None, (status, refusal(payload, status))
    task = payload.get("task") or {}
    return task.get("status"), task


def set_status(board_name, task_id, status):
    """PATCH a task's status with the move token: None, or the refusal."""
    code, payload = intake(board_name, "PATCH", f"/tasks/{task_id}", MOVE_TOKEN, {"status": status})
    if code == 200:
        return None
    return payload if code is None else refusal(payload, code)


def park(board_name, task_id, current):
    """Put a task in scheduled. Hermes parks only from todo, ready, running
    or blocked, so triage goes through todo. None, or the refusal."""
    if current == "scheduled":
        return None
    if current == "triage":
        why = set_status(board_name, task_id, "todo")
        if why:
            return why
    return set_status(board_name, task_id, "scheduled")


def put_schedule(board_name, task_id, body, who="?"):
    """PUT /api/schedule/<board>/<id>: (status, payload)."""
    if not STORE:
        return 503, {"error": "times are not configured (no PEOPLE_DB)"}
    if not known(board_name):
        return 404, {"error": f"unknown board {board_name}"}
    when, error = check_when(body)
    if when is None:
        return 400, {"error": error}
    if not MOVE_TOKEN:
        return 503, {"error": "changing tasks is not configured (no KANBAN_MOVE_TOKEN)"}
    with schedule_lock(board_name, task_id):
        return _put_schedule(board_name, task_id, when, who)


def _put_schedule(board_name, task_id, when, who):
    kind, start, end = when
    current, task = task_status(board_name, task_id)
    if current is None:
        return task[0], {"error": task[1]}
    old = STORE.schedule_of(board_name, task_id)
    moved_to = current
    if kind == "at":
        if current in UNSTARTABLE:
            return 409, {"error": f"the task is {current}: there is nothing left to start"}
        why = park(board_name, task_id, current)
        if why:
            return 409, {"error": f"can't park it in scheduled: {why}"}
        moved_to = "scheduled"
    elif old and old["kind"] == "at" and current == "scheduled":
        # It waited for its start; with only a due date it waits for nothing.
        why = set_status(board_name, task_id, "todo")
        if why:
            return 409, {"error": f"can't take it out of scheduled: {why}"}
        moved_to = "todo"
    row = STORE.set_schedule(board_name, task_id, kind, start, end, created_by=who)
    return 200, {"ok": True, "schedule": schedule_view(row), "task": {"id": task_id, "status": moved_to}}


def delete_schedule(board_name, task_id, who="?"):
    """DELETE /api/schedule/<board>/<id>: no time. A task parked for its
    start goes back to todo."""
    if not STORE:
        return 503, {"error": "times are not configured (no PEOPLE_DB)"}
    if not known(board_name):
        return 404, {"error": f"unknown board {board_name}"}
    with schedule_lock(board_name, task_id):
        return _delete_schedule(board_name, task_id)


def _delete_schedule(board_name, task_id):
    old = STORE.schedule_of(board_name, task_id)
    if not old:
        return 200, {"ok": True, "schedule": None, "task": {"id": task_id}}
    result = {"ok": True, "schedule": None, "task": {"id": task_id}}
    if old["kind"] == "at" and not old["fired_at"]:
        current, _ = task_status(board_name, task_id)
        if current == "scheduled":
            if not MOVE_TOKEN:
                return 503, {"error": "changing tasks is not configured (no KANBAN_MOVE_TOKEN)"}
            why = set_status(board_name, task_id, "todo")
            if why:
                return 409, {"error": f"can't take it out of scheduled: {why}"}
            result["task"]["status"] = "todo"
    STORE.drop_schedule(board_name, task_id)
    return 200, result


def tick(now=None):
    """One pass of the ticker: "at" tasks whose start has come move from
    scheduled to ready (once), and rows of tasks that are archived or gone
    are dropped. A board that can't be read is left for the next pass.
    Returns what it did, for the log and the tests.

    The rows and boards read first only say which tasks to look at: each one
    is decided under its schedule lock from its row and status as they are
    then, so an edit in between (postponed, cancelled, moved) wins."""
    if not STORE:
        return []
    now = time.time() if now is None else now
    rows = STORE.schedules()
    done = []
    for board_name in sorted({r["board"] for r in rows}):
        if not known(board_name):
            continue
        _, board, error = read_board(board_name)
        if error or board is None:
            continue
        statuses = {t.get("id"): c["name"] for c in board.get("columns", []) if c["name"] not in HIDDEN
                    for t in c.get("tasks", [])}
        for row in (r for r in rows if r["board"] == board_name):
            task_id = row["task_id"]
            if task_id not in statuses:
                item = drop_gone(board_name, task_id)
            elif due(row, now):
                item = fire(board_name, task_id, now)
            else:
                continue
            if item:
                done.append(item)
    return done


def due(row, now):
    return bool(row) and row["kind"] == "at" and not row["fired_at"] and row["start"] <= now


def drop_gone(board_name, task_id):
    """Drop the time of a task that is archived or gone, if it still is."""
    with schedule_lock(board_name, task_id):
        if not STORE.schedule_of(board_name, task_id):
            return None
        current, task = task_status(board_name, task_id)
        if current is None and task[0] != 404:
            return None  # can't tell now; the next pass tries again
        if current is not None and current not in HIDDEN:
            return None
        STORE.drop_schedule(board_name, task_id)
        return ("dropped", board_name, task_id)


def fire(board_name, task_id, now):
    """Start one task whose start has come, from its row and status as they
    are now; mark exactly that row fired."""
    with schedule_lock(board_name, task_id):
        row = STORE.schedule_of(board_name, task_id)
        if not due(row, now):
            return None  # postponed, cancelled or fired meanwhile
        current, _ = task_status(board_name, task_id)
        if current is None:
            return None
        if current != "scheduled":
            # Someone moved it already; nothing to start.
            STORE.fired(board_name, task_id, now, row)
            return ("passed", board_name, task_id)
        if not MOVE_TOKEN:
            return None
        why = set_status(board_name, task_id, "ready")
        if why is not None:
            return ("refused", board_name, task_id, why)
        STORE.fired(board_name, task_id, now, row)
        return ("ready", board_name, task_id)


def ticker():
    while True:
        try:
            for item in tick():
                print("schedule " + " ".join(str(x) for x in item), flush=True)
        except Exception as error:  # keep ticking; the next pass tries again
            print(f"schedule ticker: {error!r}", flush=True)
        time.sleep(TICK_SECONDS)


# --- Cron: enough of cron to place agents' jobs on the calendar ---

CRON_NAMES = {
    3: {n: i for i, n in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)},
    4: {n: i for i, n in enumerate(["sun", "mon", "tue", "wed", "thu", "fri", "sat"])},
}
CRON_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
CRON_ALIASES = {
    "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *", "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@hourly": "0 * * * *",
}
# A job that runs more often than this in the asked window is shown this often.
MAX_OCCURRENCES = 300


def cron_field(text, index):
    """The set of values one cron field allows (and whether it was "*")."""
    low, high = CRON_RANGES[index]
    names = CRON_NAMES.get(index, {})
    value = lambda s: names[s.lower()] if s.lower() in names else int(s)
    out = set()
    for part in text.split(","):
        part, _, step = part.partition("/")
        step = int(step) if step else 1
        if step < 1:
            raise ValueError(f"bad step in {text!r}")
        if part == "*":
            a, b = low, high
        elif "-" in part:
            a, b = (value(x) for x in part.split("-", 1))
        else:
            a = value(part)
            b = high if step > 1 else a
        if not (low <= a <= high and low <= b <= high) or a > b:
            raise ValueError(f"{text!r} is out of range")
        out.update(range(a, b + 1, step))
    if index == 4 and 7 in out:  # Sunday is 0 and 7
        out.discard(7)
        out.add(0)
    return out, text.startswith("*")


def cron_parse(expr):
    """minute, hour, day of month, month, day of week (+ the @ aliases)."""
    expr = CRON_ALIASES.get(expr.strip().lower(), expr)
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError("a cron expression has five fields")
    return [cron_field(p, i) for i, p in enumerate(parts)]


def cron_times(expr, start, end, offset=0, limit=MAX_OCCURRENCES):
    """Unix times in [start, end) when the cron expression fires, read in a
    fixed UTC offset (seconds). Day of month and day of week: either one
    matches when both are restricted, as in cron (and croniter)."""
    (minutes, _), (hours, _), (doms, dom_any), (months, _), (dows, dow_any) = cron_parse(expr)
    tz = datetime.timezone(datetime.timedelta(seconds=offset))
    day = datetime.datetime.fromtimestamp(start, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    last = datetime.datetime.fromtimestamp(end, tz)
    out = []
    while day <= last and len(out) < limit:
        weekday = (day.weekday() + 1) % 7  # cron: Sunday is 0
        if dom_any or dow_any:
            day_ok = day.day in doms and weekday in dows
        else:
            day_ok = day.day in doms or weekday in dows
        if day.month in months and day_ok:
            for h in sorted(hours):
                for m in sorted(minutes):
                    t = int(day.replace(hour=h, minute=m).timestamp())
                    if start <= t < end:
                        out.append(t)
                        if len(out) >= limit:
                            return out
        day += datetime.timedelta(days=1)
    return out


def iso_time(value):
    """Unix seconds and the UTC offset (seconds) of an ISO time, or (None, 0)."""
    if not isinstance(value, str) or not value:
        return None, 0
    try:
        t = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None, 0
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return t.timestamp(), int(t.utcoffset().total_seconds())


def job_times(job, start, end):
    """When an agent's cron job runs in [start, end): (times, error). Cron
    is read in the UTC offset of the job's next run (Hermes keeps it in the
    agent's time zone), so across a DST change a run can show an hour off."""
    schedule = job.get("schedule") or {}
    next_run, offset = iso_time(job.get("next_run_at"))
    kind = schedule.get("kind")
    try:
        if kind == "cron":
            return cron_times(schedule.get("expr") or "", start, end, offset), None
        if kind == "interval":
            step = int(schedule.get("minutes") or 0) * 60
            if step <= 0 or next_run is None:
                return [], None
            # Back from the next run to the window's start, then forward.
            first = next_run - ((next_run - start) // step) * step
            return [int(t) for t in range(int(first), int(end), step)][:MAX_OCCURRENCES], None
        if kind == "once":
            at, _ = iso_time(schedule.get("run_at")) if schedule.get("run_at") else (next_run, 0)
            return ([int(at)] if at is not None and start <= at < end else []), None
    except (ValueError, TypeError, OverflowError) as error:
        return [], f"{job.get('name') or job.get('id')}: {error}"
    return [], None


def time_param(query, name):
    """A query time: Unix seconds, or an ISO date/time (UTC unless it says)."""
    raw = query.get(name, [""])[-1]
    if re.fullmatch(r"\d{1,12}(\.\d+)?", raw):
        return float(raw)
    value, _ = iso_time(raw)
    return value


def read_jobs(agent):
    status, payload = intake(agent, "GET", "/jobs", TOKEN)
    if status != 200:
        error = payload if status is None else f"HTTP {status}: {payload.get('error', '')}"
        return agent, None, str(error)[:200]
    return agent, payload.get("jobs", []), None


def calendar(query):
    """GET /api/calendar?from=&to=: everything with a time in [from, to)."""
    start, end = time_param(query, "from"), time_param(query, "to")
    if start is None or end is None or not 0 < end - start <= 62 * 86400:
        return 400, {"error": "from and to are Unix seconds or ISO dates, at most 62 days apart"}
    now = time.time()
    board = merged()
    items = []
    for t in board["tasks"]:
        s = t.get("schedule")
        if s:
            last = s["end"] or s["start"]
            if s["start"] < end and last >= start:
                items.append({"type": "task", "kind": s["kind"], "board": t["agent"], "id": t["id"],
                              "title": t["title"], "status": t["status"], "person": t["person"],
                              "board_kind": t["board_kind"], "tenant": t["tenant"], "priority": t["priority"],
                              "start": s["start"], "end": s["end"]})
        # A run: an agent working on its own task, from its start until done.
        if t["board_kind"] == "agent" and t.get("started_at") and (t["status"] == "running" or t.get("completed_at")):
            run_end = now if t["status"] == "running" else t["completed_at"]
            if t["started_at"] < end and run_end >= start and run_end >= t["started_at"]:
                items.append({"type": "run", "board": t["agent"], "id": t["id"], "title": t["title"],
                              "status": t["status"], "person": t["person"], "board_kind": "agent",
                              "start": t["started_at"], "end": run_end, "running": t["status"] == "running"})
    with ThreadPoolExecutor(max_workers=max(1, len(AGENTS))) as pool:
        results = list(pool.map(read_jobs, AGENTS))
    errors = []
    for agent, jobs, error in results:
        if error:
            errors.append(f"{agent}: {error}")
            continue
        for job in jobs or []:
            if job.get("enabled") is False:
                continue
            times, why = job_times(job, start, end)
            if why:
                errors.append(f"{agent}: {why}")
            for t in times:
                items.append({"type": "job", "board": agent, "id": job.get("id"), "title": job.get("name") or job.get("id"),
                              "schedule": job.get("schedule_display") or (job.get("schedule") or {}).get("expr"),
                              "start": t, "end": None, "board_kind": "agent", "person": None,
                              "last_status": job.get("last_status")})
    items.sort(key=lambda i: (i["start"], i["type"], str(i["id"])))
    return 200, {"from": start, "to": end, "now": now, "items": items, "agents": board["agents"],
                 "errors": errors, "times": bool(STORE)}


# Columns in this order on the page; anything new from Hermes comes after.
COLUMN_ORDER = ["triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done"]


def merged():
    boards = AGENTS + [p for p in (STORE.boards() if STORE else []) if is_person(p)]
    with ThreadPoolExecutor(max_workers=max(1, len(boards))) as pool:
        results = list(pool.map(read_board, boards))
    agents, people_boards, columns, tasks = [], [], [], []
    times = {(s["board"], s["task_id"]): s for s in STORE.schedules()} if STORE else {}
    for agent, board, error in results:
        person_board = agent not in AGENTS
        if person_board:
            people_boards.append(agent)
        else:
            agents.append({"name": agent, "ok": error is None, "error": error})
        for column in (board or {}).get("columns", []):
            if column["name"] in HIDDEN:
                continue
            if column["name"] not in columns:
                columns.append(column["name"])
            for task in column.get("tasks", []):
                card = {k: task.get(k) for k in FIELDS}
                for k in ("body", "latest_summary"):
                    if isinstance(card[k], str):
                        card[k] = card[k][:MAX_TEXT]
                card["status"] = column["name"]
                card["agent"] = agent
                card["board_kind"] = "person" if person_board else "agent"
                card["person"] = person_of(card["assignee"], agent)
                card["schedule"] = schedule_view(times.get((agent, card["id"])))
                tasks.append(card)
    columns.sort(key=lambda c: COLUMN_ORDER.index(c) if c in COLUMN_ORDER else len(COLUMN_ORDER))
    return {"agents": agents, "people_boards": people_boards, "columns": columns, "tasks": tasks,
            "people": bool(STORE), "times": bool(STORE)}


def migrate_people(agent):
    """Move people's tasks off an agent's board (where 0.7 kept them) onto
    their own boards: copy each (same title, body, tag, priority, status,
    created time), then archive the original. Safe to run again."""
    status, payload = intake(agent, "GET", "/board", TOKEN)
    if status != 200:
        raise SystemExit(f"{agent}: {payload}")
    moved = 0
    for column in payload.get("columns", []):
        for task in column.get("tasks", []):
            person = person_of(task.get("assignee"), agent)
            if not person or column["name"] in HIDDEN:
                continue
            state = column["name"] if column["name"] in people.STATUSES else "ready"
            copy = STORE.create(person, {
                "title": task.get("title") or task["id"], "body": task.get("body"), "tenant": task.get("tenant"),
                "priority": task.get("priority") or 0, "assignee": person, "status": state,
                "idempotency_key": f"migrate:{agent}/{task['id']}",
            }, created_by=f"migrated from {agent}", created_at=task.get("created_at"))
            status, result = intake(agent, "PATCH", f"/tasks/{task['id']}", MOVE_TOKEN, {"status": "archived"})
            note = "archived" if status == 200 else f"NOT archived: {result}"
            print(f"{agent}/{task['id']} -> {person}/{copy['id']} ({state}); original {note}", flush=True)
            moved += 1
    print(f"moved {moved} task(s) from {agent}", flush=True)


def session_state(session, workers, now):
    """(state, task_id): working, idle or ended, and the board task a
    working kanban session belongs to. A task run doesn't record its session,
    so a worker is matched by title and start time."""
    task = None
    if session.get("source") == "kanban":
        for w in workers:
            if (w.get("task_title") == session.get("title")
                    and abs((w.get("started_at") or 0) - (session.get("started_at") or 0)) < WORKER_MATCH_SECONDS):
                task = w.get("task_id")
                break
    last = session.get("last_active") or 0
    if task or (not session.get("ended_at") and now - last < WORKING_SECONDS):
        return "working", task
    # API sessions never end in Hermes; only worker sessions get an ended_at.
    return ("ended" if session.get("ended_at") else "idle"), None


def read_sessions(agent, offset, now):
    status, payload = intake(agent, "GET", f"/sessions?limit={SESSION_PAGE}&offset={offset}", TOKEN)
    if status != 200:
        error = payload if status is None else f"HTTP {status}: {payload.get('error', '')}"
        return {"name": agent, "ok": False, "error": str(error)[:200], "sessions": [], "has_more": False, "offset": offset}
    # Without workers, kanban sessions only show as working by their activity.
    wstatus, wpayload = intake(agent, "GET", "/workers", TOKEN)
    workers = wpayload.get("workers", []) if wstatus == 200 else []
    sessions = []
    for raw in payload.get("sessions", []):
        session = {k: raw.get(k) for k in SESSION_FIELDS}
        session["state"], session["task_id"] = session_state(session, workers, now)
        sessions.append(session)
    return {"name": agent, "ok": True, "error": None, "sessions": sessions,
            "has_more": bool(payload.get("has_more")), "offset": offset}


def all_sessions(query):
    """GET /api/sessions: every agent's first page, or one agent's page at offset."""
    agent = query.get("agent", [""])[-1]
    raw_offset = query.get("offset", ["0"])[-1]
    if agent and agent not in AGENTS:
        return 404, {"error": f"unknown agent {agent}"}
    if not raw_offset.isdigit() or int(raw_offset) > 1_000_000:
        return 400, {"error": "offset must be a whole number"}
    now = time.time()
    names = [agent] if agent else AGENTS
    with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
        agents = list(pool.map(lambda a: read_sessions(a, int(raw_offset), now), names))
    return 200, {"agents": agents, "now": now}


def me(authorization):
    """The signed-in person, from the ID token OAuth2 Proxy passes as Bearer
    (pass_authorization_header). The proxy has checked it, and only the proxy
    reaches this loopback port, so the claims are read, not re-verified."""
    try:
        payload = authorization.removeprefix("Bearer ").split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}
    picture = claims.get("picture") or ""
    return {
        "name": claims.get("name") or claims.get("preferred_username") or "",
        "username": claims.get("preferred_username") or "",
        "email": claims.get("email") or "",
        # Keycloak's picture attribute: an https:// address (the hub's /avatars).
        "picture": picture if picture.startswith("https://") else "",
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "kanban-board"

    def log_message(self, fmt, *args):
        pass

    def send(self, status, content_type, data, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data: https:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def same_origin(self):
        """A write must come from this page: JSON (a cross-site form can't
        send it without a CORS preflight, which is never answered) and, when
        the browser says where it came from, from this host."""
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return False
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return False
        origin = self.headers.get("Origin")
        return origin is None or urllib.parse.urlsplit(origin).netloc == self.headers.get("Host", "")

    def read_body(self):
        """The JSON body of a write, or None after answering why not."""
        if not self.same_origin():
            self.send(403, "application/json", b'{"error":"cross-site request refused"}')
            return None
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 64 * 1024:
            self.send(400, "application/json", b'{"error":"body must be small JSON"}')
            return None
        try:
            return json.loads(self.rfile.read(length))
        except ValueError:
            self.send(400, "application/json", b'{"error":"invalid JSON"}')
            return None

    def who(self):
        return me(self.headers.get("Authorization", "")).get("username") or "?"

    def do_PUT(self):
        match = SCHEDULE_PATH.match(self.path.split("?", 1)[0])
        if not match:
            self.send(404, "application/json", b'{"error":"not found"}')
            return
        body = self.read_body()
        if body is None:
            return
        board_name, task_id = match.groups()
        who = self.who()
        status, payload = put_schedule(board_name, task_id, body, who)
        kind = body.get("kind") if isinstance(body, dict) else "?"
        print(f"schedule {board_name}/{task_id} {kind} {body.get('start') if isinstance(body, dict) else ''} by {who}: {status}",
              flush=True)
        self.send(status, "application/json", json.dumps(payload).encode())

    def do_DELETE(self):
        match = SCHEDULE_PATH.match(self.path.split("?", 1)[0])
        if not match:
            self.send(404, "application/json", b'{"error":"not found"}')
            return
        # Like every write: JSON from this page (the body may be empty).
        if not self.same_origin():
            self.send(403, "application/json", b'{"error":"cross-site request refused"}')
            return
        self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 64 * 1024))
        board_name, task_id = match.groups()
        who = self.who()
        status, payload = delete_schedule(board_name, task_id, who)
        print(f"unschedule {board_name}/{task_id} by {who}: {status}", flush=True)
        self.send(status, "application/json", json.dumps(payload).encode())

    def devices_post(self, path):
        """POST /api/devices {name}: a new app password and the iPhone profile
        (both shown once); POST /api/devices/<id>/revoke."""
        body = self.read_body()
        if body is None:
            return
        user = self.who()
        if not (STORE and is_person(user)):
            self.send(503, "application/json", b'{"error":"phones are not configured (no PEOPLE_DB, or no username)"}')
            return
        match = DEVICE_PATH.match(path)
        if match:
            gone = dav.revoke(user, match.group(1))
            print(f"device {match.group(1)} revoked by {user}: {gone}", flush=True)
            self.send(200 if gone else 404, "application/json", json.dumps({"ok": gone}).encode())
            return
        name = body.get("name") if isinstance(body, dict) else None
        device, password = dav.add_device(user, name if isinstance(name, str) else "iPhone")
        print(f"device {device['id']} ({device['name']}) added by {user}", flush=True)
        self.send(200, "application/json", json.dumps({
            "device": device, "server": dav.HOST, "username": user, "password": password,
            "profile": dav.profile(user, password, device)}).encode())

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/devices" or DEVICE_PATH.match(path):
            self.devices_post(path)
            return
        move_match, task_match = MOVE_PATH.match(path), TASK_PATH.match(path)
        if not (move_match or task_match or path == "/api/tasks"):
            self.send(404, "application/json", b'{"error":"not found"}')
            return
        body = self.read_body()
        if body is None:
            return
        who = self.who()
        if move_match:
            agent, task_id = move_match.groups()
            status, payload = move(agent, task_id, body)
            print(f"move {agent}/{task_id} -> {body.get('status') if isinstance(body, dict) else '?'} by {who}: {status}", flush=True)
        elif task_match:
            agent, task_id = task_match.groups()
            status, payload = update(agent, task_id, body)
            print(f"update {agent}/{task_id} {sorted(body) if isinstance(body, dict) else '?'} by {who}: {status}"
                  f"{' -> ' + payload['agent'] + '/' + str(payload['task']['id']) if status == 200 else ''}", flush=True)
        else:
            status, payload = create(body, who)
            print(f"create on {payload.get('agent', '?')} by {who}: {status}", flush=True)
        self.send(status, "application/json", json.dumps(payload).encode())

    def static(self, name, cache):
        # Only files inside DIST; vite names assets by content hash.
        path = os.path.realpath(os.path.join(DIST, name))
        if not path.startswith(DIST + os.sep) or not os.path.isfile(path):
            self.send(404, "application/json", b'{"error":"not found"}')
            return
        with open(path, "rb") as f:
            data = f.read()
        kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind == "application/javascript":
            kind += "; charset=utf-8"
        self.send(200, kind, data, cache)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.static("index.html", "no-store")
        elif path.startswith("/assets/"):
            self.static(path.lstrip("/"), "public, max-age=31536000, immutable")
        elif path == "/api/sessions":
            status, payload = all_sessions(urllib.parse.parse_qs(self.path.partition("?")[2]))
            self.send(status, "application/json", json.dumps(payload).encode())
        elif path == "/api/calendar":
            status, payload = calendar(urllib.parse.parse_qs(self.path.partition("?")[2]))
            self.send(status, "application/json", json.dumps(payload).encode())
        elif path == "/api/devices":
            user = self.who()
            items = dav.devices(user) if STORE and is_person(user) else []
            lists = dav.collections(user) if STORE and is_person(user) else []
            self.send(200, "application/json", json.dumps({"devices": items, "server": dav.HOST, "username": user,
                                                           "enabled": bool(STORE), "lists": lists}).encode())
        elif path == "/api/me":
            self.send(200, "application/json", json.dumps(me(self.headers.get("Authorization", ""))).encode())
        elif self.path == "/api/board":
            self.send(200, "application/json", json.dumps(merged()).encode())
        elif self.path == "/healthz":
            self.send(200, "application/json", b'{"ok":true}')
        else:
            self.send(404, "application/json", b'{"error":"not found"}')


class PeerHandler(BaseHTTPRequestHandler):
    """People's boards for agents (agent-board), as an agent's intake:
    /people/<name>/board, /tasks, /tasks/<id>; GET /people lists them."""
    server_version = "kanban-board-people"

    def log_message(self, fmt, *args):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        if not PEER_TOKEN or not STORE:
            self.reply(503, {"error": "people's boards are not configured"})
            return False
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip().encode()
        if not hmac.compare_digest(given, PEER_TOKEN.encode()):
            self.reply(401, {"error": "unauthorized"})
            return False
        return True

    def handle_any(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self.reply(200, {"ok": True})
            return
        if not self.authorized():
            return
        if self.command == "GET" and path == "/people":
            self.reply(200, {"people": [p for p in STORE.boards() if is_person(p)]})
            return
        if self.command == "GET" and path == "/calendar":
            self.reply(*calendar(urllib.parse.parse_qs(self.path.partition("?")[2])))
            return
        board_match = PEER_TASK_PATH.match(path)
        if board_match:
            self.board_task(*board_match.groups())
            return
        match = PEER_PATH.match(path)
        if match and self.command not in ("GET", "POST", "PATCH"):
            self.reply(405, {"error": "method not allowed"})
            return
        if not match or not is_person(match.group(1)):
            self.reply(404, {"error": "not found (a person's board is /people/<username>/...)"})
            return
        body = None
        if self.command in ("POST", "PATCH"):
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= people.MAX_TEXT * 2:
                self.reply(400, {"error": "body must be JSON"})
                return
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                self.reply(400, {"error": "invalid JSON"})
                return
        person, rest = match.groups()
        status, payload = STORE.handle(person, self.command, rest, body, created_by="agent")
        print(f"people {self.command} {person}{rest}: {status}", flush=True)
        self.reply(status, payload)

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= people.MAX_TEXT * 2:
            self.reply(400, {"error": "body must be JSON"})
            return None
        try:
            return json.loads(self.rfile.read(length))
        except ValueError:
            self.reply(400, {"error": "invalid JSON"})
            return None

    def board_task(self, what, board_name, task_id):
        """Any board's task, as on the page: POST /assign (assignee and/or
        priority; another board copies and archives), PUT and DELETE /schedule."""
        if what == "assign" and self.command == "POST":
            body = self.read_body()
            if body is None:
                return
            status, payload = update(board_name, task_id, body)
        elif what == "schedule" and self.command == "PUT":
            body = self.read_body()
            if body is None:
                return
            status, payload = put_schedule(board_name, task_id, body, who="agent")
        elif what == "schedule" and self.command == "DELETE":
            status, payload = delete_schedule(board_name, task_id, who="agent")
        else:
            status, payload = 405, {"error": "method not allowed"}
        print(f"agent {self.command} {what} {board_name}/{task_id}: {status}", flush=True)
        self.reply(status, payload)

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any


class DavHandler(BaseHTTPRequestHandler):
    """dav.py's API for Radicale in the same pod (loopback only, no token:
    nothing else in the pod listens to it, and the Service doesn't expose it)."""
    server_version = "kanban-board-dav"

    def log_message(self, fmt, *args):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 256 * 1024:
            return None
        return self.rfile.read(length).decode("utf-8", "replace")

    def handle_any(self):
        path = urllib.parse.unquote(self.path.split("?", 1)[0])
        if not STORE:
            self.reply(503, {"error": "no PEOPLE_DB"})
            return
        try:
            if self.command == "POST" and path == "/auth":
                body = json.loads(self.body() or "{}")
                self.reply(200, {"ok": dav.check(body.get("user"), body.get("password"))})
                return
            if self.command == "GET" and path.startswith("/collections/"):
                self.reply(200, {"collections": dav.collections(path.rsplit("/", 1)[1])})
                return
            match = DAV_PATH.match(path)
            if not match:
                self.reply(404, {"error": "not found"})
                return
            what, user, board_name, href = match.groups()
            if not dav.allowed(user, board_name):
                self.reply(403, {"error": "not your list"})
                return
            who = f"{user} (phone)"
            if what == "items" and self.command == "GET" and not href:
                status, payload = 200, {"items": dav.items(user, board_name)}
            elif what == "items" and self.command == "PUT" and href:
                status, payload = dav.put(user, board_name, href, self.body() or "", who)
            elif what == "items" and self.command == "DELETE" and href:
                status, payload = dav.delete(user, board_name, href, who)
            elif what == "meta" and self.command == "PUT" and not href:
                status, payload = dav.set_meta(user, board_name, json.loads(self.body() or "{}").get("props"))
            elif what == "move" and self.command == "POST" and href:
                to = json.loads(self.body() or "{}").get("to")
                status, payload = dav.move(user, board_name, href, to, who)
            else:
                status, payload = 405, {"error": "method not allowed"}
        except Exception as error:  # Radicale shows a 500; the log says why
            print(f"dav {self.command} {path}: {error!r}", flush=True)
            self.reply(500, {"error": str(error)})
            return
        if self.command != "GET":
            print(f"dav {self.command} {path}: {status}", flush=True)
        self.reply(status, payload)

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


class _Board:
    """This module, as dav.py sees it: live (tests patch its globals)."""

    def __getattr__(self, name):
        return globals()[name]


dav.attach(_Board())


if __name__ == "__main__":
    if sys.argv[1:2] == ["migrate-people"]:
        if not STORE or len(sys.argv) != 3 or sys.argv[2] not in AGENTS:
            raise SystemExit("usage: board.py migrate-people <agent> (with PEOPLE_DB set)")
        migrate_people(sys.argv[2])
        raise SystemExit(0)
    if DAV_LISTEN:
        dav_server = ThreadingHTTPServer(("127.0.0.1", DAV_LISTEN), DavHandler)
        threading.Thread(target=dav_server.serve_forever, daemon=True).start()
        print(f"phones (Radicale) on 127.0.0.1:{DAV_LISTEN}", flush=True)
    if PEER_LISTEN:
        peer = ThreadingHTTPServer(("0.0.0.0", PEER_LISTEN), PeerHandler)
        threading.Thread(target=peer.serve_forever, daemon=True).start()
        print(f"people's boards for agents on :{PEER_LISTEN}", flush=True)
    if STORE:
        threading.Thread(target=ticker, daemon=True).start()
    print(f"kanban board on 127.0.0.1:{LISTEN} for agents: {' '.join(AGENTS) or '(none)'}"
          f"{'' if STORE else ' (no PEOPLE_DB: no people boards)'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", LISTEN), Handler).serve_forever()
