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
  GET /healthz     liveness
"""
import base64
import http.client
import json
import mimetypes
import os
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = int(os.environ.get("LISTEN_PORT", "8080"))
AGENTS = os.environ.get("AGENTS", "").split()
TOKEN = os.environ.get("KANBAN_READ_TOKEN", "")
MOVE_TOKEN = os.environ.get("KANBAN_MOVE_TOKEN", "")
# Where a card may be dropped (the intake allows the same); archived is Remove.
MOVE_TO = {"triage", "todo", "ready", "review", "blocked", "done", "archived"}
MOVE_PATH = re.compile(r"^/api/tasks/([a-z0-9-]{1,63})/([A-Za-z0-9_.:-]{1,128})/status$")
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


def intake(agent, method, path, token, body=None):
    """(status, payload) from the agent's kanban intake, or (None, error)."""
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
    if agent not in AGENTS:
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


def merged():
    with ThreadPoolExecutor(max_workers=max(1, len(AGENTS))) as pool:
        results = list(pool.map(read_board, AGENTS))
    agents, columns, tasks = [], [], []
    for agent, board, error in results:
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
                tasks.append(card)
    return {"agents": agents, "columns": columns, "tasks": tasks}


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
        match = MOVE_PATH.match(self.path)
        if not match:
            self.send(404, "application/json", b'{"error":"not found"}')
            return
        if not self.same_origin():
            self.send(403, "application/json", b'{"error":"cross-site request refused"}')
            return
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 1024:
            self.send(400, "application/json", b'{"error":"body must be small JSON"}')
            return
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            self.send(400, "application/json", b'{"error":"invalid JSON"}')
            return
        agent, task_id = match.groups()
        status, payload = move(agent, task_id, body)
        who = me(self.headers.get("Authorization", "")).get("username") or "?"
        print(f"move {agent}/{task_id} -> {body.get('status') if isinstance(body, dict) else '?'} by {who}: {status}", flush=True)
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


if __name__ == "__main__":
    print(f"kanban board on 127.0.0.1:{LISTEN} for agents: {' '.join(AGENTS) or '(none)'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", LISTEN), Handler).serve_forever()
