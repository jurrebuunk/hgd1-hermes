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
  POST /api/tasks  {title, body?, tenant?, priority?, start?, assignee}: a new
                   task; assignee {"kind": "agent"|"person", "name": ...};
                   start "triage", "todo" or "ready" (default)
  POST /api/tasks/<agent>/<id>  {assignee?, priority?}: change a card. A new
                   assignee on another board is a new task there (same title,
                   body, tag, priority) and the old one archived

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
# People's boards: the database and the snapshot the backup sidecar uploads.
PEOPLE_DB = os.environ.get("PEOPLE_DB", "")
STORE = people.Store(PEOPLE_DB, os.environ.get("PEOPLE_SNAPSHOT") or None) if PEOPLE_DB else None
# Agents with agent-board reach people's boards here, with the peer token.
PEER_LISTEN = int(os.environ.get("PEER_LISTEN_PORT", "0"))
PEER_TOKEN = os.environ.get("KANBAN_PEER_TOKEN", "")
PEER_PATH = re.compile(r"^/people/([a-z0-9][a-z0-9._-]{0,63})(/.*)$")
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


def create(body):
    """A new task on the assignee's board: (status, payload)."""
    if not isinstance(body, dict) or not set(body) <= {"title", "body", "tenant", "priority", "triage", "start", "assignee"}:
        return 400, {"error": "fields: title, body, tenant, priority, start, assignee"}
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
    status, payload = intake(agent, "PATCH", f"/tasks/{task_id}", MOVE_TOKEN, {"status": "archived"})
    if status != 200:
        why = payload if status is None else refusal(payload, status)
        result["warning"] = f"copied to {to_agent}, but the original on {agent} is still there: {why}"
    return 200, result


# Columns in this order on the page; anything new from Hermes comes after.
COLUMN_ORDER = ["triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done"]


def merged():
    boards = AGENTS + [p for p in (STORE.boards() if STORE else []) if is_person(p)]
    with ThreadPoolExecutor(max_workers=max(1, len(boards))) as pool:
        results = list(pool.map(read_board, boards))
    agents, people_boards, columns, tasks = [], [], [], []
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
                tasks.append(card)
    columns.sort(key=lambda c: COLUMN_ORDER.index(c) if c in COLUMN_ORDER else len(COLUMN_ORDER))
    return {"agents": agents, "people_boards": people_boards, "columns": columns, "tasks": tasks,
            "people": bool(STORE)}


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

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        move_match, task_match = MOVE_PATH.match(path), TASK_PATH.match(path)
        if not (move_match or task_match or path == "/api/tasks"):
            self.send(404, "application/json", b'{"error":"not found"}')
            return
        if not self.same_origin():
            self.send(403, "application/json", b'{"error":"cross-site request refused"}')
            return
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 64 * 1024:
            self.send(400, "application/json", b'{"error":"body must be small JSON"}')
            return
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            self.send(400, "application/json", b'{"error":"invalid JSON"}')
            return
        who = me(self.headers.get("Authorization", "")).get("username") or "?"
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
            status, payload = create(body)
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
        match = PEER_PATH.match(path)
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

    do_GET = do_POST = do_PATCH = handle_any

    def do_PUT(self):
        self.reply(405, {"error": "method not allowed"})

    do_DELETE = do_PUT


if __name__ == "__main__":
    if sys.argv[1:2] == ["migrate-people"]:
        if not STORE or len(sys.argv) != 3 or sys.argv[2] not in AGENTS:
            raise SystemExit("usage: board.py migrate-people <agent> (with PEOPLE_DB set)")
        migrate_people(sys.argv[2])
        raise SystemExit(0)
    if PEER_LISTEN:
        peer = ThreadingHTTPServer(("0.0.0.0", PEER_LISTEN), PeerHandler)
        threading.Thread(target=peer.serve_forever, daemon=True).start()
        print(f"people's boards for agents on :{PEER_LISTEN}", flush=True)
    print(f"kanban board on 127.0.0.1:{LISTEN} for agents: {' '.join(AGENTS) or '(none)'}"
          f"{'' if STORE else ' (no PEOPLE_DB: no people boards)'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", LISTEN), Handler).serve_forever()
