"""Kanban intake: lets authorized apps put tasks on this agent's kanban board.

The board's REST API is only served on the native management port 9119, behind
the management token, which apps must never get. This sidecar exposes just these
operations, with their own tokens, and calls 9119 on loopback with the management
token, which stays in the pod. Sessions and cron jobs come from the agent API on
8642, with its API key, which also stays in the pod. See README.md.

  POST  /tasks       create a task (allowed fields only)        intake, move or peer token
  PATCH /tasks/<id>  status, assignee and/or priority           move or peer token
  GET   /tasks/<id>  read a task                                intake, read or peer token
  GET   /board       the whole active board, read only          intake, read or peer token
  GET   /sessions    the agent's sessions, metadata only        read or peer token
  GET   /jobs        the agent's cron jobs, without their prompt read or peer token
  GET   /workers     kanban workers running right now           read or peer token
  GET   /healthz     liveness, no auth

The peer token is shared by the agents, so they can put work on each
other's boards and move it (the agent-board command). The move token is the
kanban board's (../../board): it moves, assigns and creates tasks.
"""
import hmac
import http.client
import json
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = int(os.environ.get("LISTEN_PORT", "8650"))
UPSTREAM_PORT = int(os.environ.get("UPSTREAM_PORT", "9119"))
UPSTREAM_TOKEN = os.environ.get("HERMES_DASHBOARD_SESSION_TOKEN", "")
API_PORT = int(os.environ.get("API_PORT", "8642"))
API_KEY = os.environ.get("API_SERVER_KEY", "")
TOKEN = os.environ.get("KANBAN_INTAKE_TOKEN", "")
READ_TOKEN = os.environ.get("KANBAN_READ_TOKEN", "")
MOVE_TOKEN = os.environ.get("KANBAN_MOVE_TOKEN", "")
PEER_TOKEN = os.environ.get("KANBAN_PEER_TOKEN", "")
DEFAULT_ASSIGNEE = os.environ.get("KANBAN_DEFAULT_ASSIGNEE", "")
PREFIX = "/api/plugins/kanban"
MAX_BODY = 256 * 1024
FIELDS = {
    "title", "body", "assignee", "tenant", "priority", "triage",
    "idempotency_key", "max_runtime_seconds", "skills",
}
# Statuses a task may be moved to. Not running: only the dispatcher claims.
# scheduled parks a task until something moves it to ready (the board does that
# at the task's time; Hermes stores no time).
MOVE_TO = {"triage", "todo", "scheduled", "ready", "review", "blocked", "done", "archived"}
# What a PATCH may change.
PATCH_FIELDS = {"status", "assignee", "priority"}
# An agent profile or a person's (Keycloak) username; "" unassigns.
ASSIGNEE = re.compile(r"^(|[a-z0-9][a-z0-9._-]{0,63})$")
TASK_PATH = re.compile(r"^/tasks/([A-Za-z0-9_.:-]{1,128})$")
SOURCE = re.compile(r"^[a-z0-9_-]{1,32}$")
# The only session fields that leave the pod: no preview (message text), system
# prompt, model config or user id.
SESSION_FIELDS = (
    "id", "source", "title", "model", "started_at", "ended_at", "end_reason",
    "last_active", "message_count", "tool_call_count", "api_call_count",
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "reasoning_tokens", "estimated_cost_usd", "actual_cost_usd",
    "parent_session_id", "pinned", "archived",
)
# Cron job fields: when and whether it runs, never what it does (prompt,
# script, skills, delivery target).
JOB_FIELDS = (
    "id", "name", "schedule", "schedule_display", "enabled", "state",
    "next_run_at", "last_run_at", "last_status", "repeat",
)
WORKER_FIELDS = (
    "run_id", "task_id", "task_title", "task_status", "task_assignee", "profile",
    "started_at", "last_heartbeat_at", "max_runtime_seconds",
)


def pick(item, fields):
    return {k: item.get(k) for k in fields if k in item} if isinstance(item, dict) else {}


def call(port, token, method, path, body=None):
    """(status, payload) from a loopback API, or (502, error)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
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
        return 502, {"error": f"backend unavailable: {error}"}
    finally:
        conn.close()
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        payload = {"error": raw[:500].decode(errors="replace")}
    return response.status, payload


def check_patch(body):
    """An error message for a PATCH body, or None when it may pass."""
    if not body or set(body) - PATCH_FIELDS:
        return f"only {', '.join(sorted(PATCH_FIELDS))} may change"
    if "status" in body and body["status"] not in MOVE_TO:
        return f"status must be one of {', '.join(sorted(MOVE_TO))}"
    if "assignee" in body and not (isinstance(body["assignee"], str) and ASSIGNEE.match(body["assignee"])):
        return "assignee must be a profile or username (lowercase), or empty to unassign"
    if "priority" in body and not (
        isinstance(body["priority"], int) and not isinstance(body["priority"], bool)
        and -1000 <= body["priority"] <= 1000
    ):
        return "priority must be a whole number from -1000 to 1000"
    return None


def int_param(query, name, default, maximum):
    """A non-negative int query parameter, or None when it is not one."""
    raw = query.get(name, [str(default)])[-1]
    if not raw.isdigit():
        return None
    return min(int(raw), maximum)


class Handler(BaseHTTPRequestHandler):
    server_version = "kanban-intake"

    def log_message(self, fmt, *args):
        print("%s %s" % (self.address_string(), fmt % args), flush=True)

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self, *tokens, api=False):
        """The request carries one of tokens, and the backend it needs (the
        agent API when api, else the kanban API) is configured."""
        tokens = [t for t in tokens if t]
        if not tokens or not (API_KEY if api else UPSTREAM_TOKEN):
            self.reply(503, {"error": "kanban intake is not configured"})
            return False
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip().encode()
        # Check every token (no early exit), so timing doesn't tell which one is set.
        if not sum(hmac.compare_digest(given, t.encode()) for t in tokens):
            self.reply(401, {"error": "unauthorized"})
            return False
        return True

    def upstream(self, method, path, body=None):
        self.reply(*call(UPSTREAM_PORT, UPSTREAM_TOKEN, method, PREFIX + path, body))

    def sessions(self, query):
        limit = int_param(query, "limit", 50, 200)
        offset = int_param(query, "offset", 0, 1_000_000)
        source = query.get("source", [""])[-1]
        if limit is None or offset is None or (source and not SOURCE.match(source)):
            self.reply(400, {"error": "limit and offset are whole numbers; source is a short name"})
            return
        params = {"limit": limit, "offset": offset, **({"source": source} if source else {})}
        status, payload = call(API_PORT, API_KEY, "GET", "/api/sessions?" + urllib.parse.urlencode(params))
        if status != 200:
            self.reply(status, {"error": payload.get("error", f"HTTP {status}") if isinstance(payload, dict) else f"HTTP {status}"})
            return
        self.reply(200, {
            "sessions": [pick(s, SESSION_FIELDS) for s in payload.get("data", [])],
            "has_more": bool(payload.get("has_more")), "limit": limit, "offset": offset,
        })

    def jobs(self):
        status, payload = call(API_PORT, API_KEY, "GET", "/api/jobs?include_disabled=true")
        if status != 200:
            self.reply(status, {"error": payload.get("error", f"HTTP {status}") if isinstance(payload, dict) else f"HTTP {status}"})
            return
        jobs = []
        for job in payload.get("jobs", []):
            item = pick(job, JOB_FIELDS)
            item["running"] = bool(isinstance(job, dict) and job.get("live_execution"))
            jobs.append(item)
        self.reply(200, {"jobs": jobs})

    def workers(self):
        status, payload = call(UPSTREAM_PORT, UPSTREAM_TOKEN, "GET", PREFIX + "/workers/active")
        if status != 200:
            self.reply(status, {"error": f"HTTP {status}"})
            return
        self.reply(200, {
            "workers": [pick(w, WORKER_FIELDS) for w in payload.get("workers", [])],
            "checked_at": payload.get("checked_at"),
        })

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path, urllib.parse.parse_qs(url.query)
        if path == "/healthz":
            self.reply(200, {"ok": True})
            return
        if path == "/board":
            if self.authorized(TOKEN, READ_TOKEN, PEER_TOKEN):
                self.upstream("GET", "/board")
            return
        if path == "/sessions":
            if self.authorized(READ_TOKEN, PEER_TOKEN, api=True):
                self.sessions(query)
            return
        if path == "/jobs":
            if self.authorized(READ_TOKEN, PEER_TOKEN, api=True):
                self.jobs()
            return
        if path == "/workers":
            if self.authorized(READ_TOKEN, PEER_TOKEN):
                self.workers()
            return
        match = TASK_PATH.match(path)
        if not match:
            self.reply(404, {"error": "not found"})
            return
        if self.authorized(TOKEN, READ_TOKEN, PEER_TOKEN):
            self.upstream("GET", f"/tasks/{match.group(1)}")

    def do_POST(self):
        if self.path != "/tasks":
            self.reply(404, {"error": "not found"})
            return
        if not self.authorized(TOKEN, MOVE_TOKEN, PEER_TOKEN):
            return
        body = self.read_json()
        if body is None:
            return
        if not isinstance(body.get("title"), str) or not body["title"].strip():
            self.reply(400, {"error": "title is required"})
            return
        unknown = sorted(set(body) - FIELDS)
        if unknown:
            self.reply(400, {"error": f"fields not allowed: {', '.join(unknown)}"})
            return
        if "assignee" in body and not (isinstance(body["assignee"], str) and ASSIGNEE.match(body["assignee"])):
            self.reply(400, {"error": "assignee must be a profile or username (lowercase)"})
            return
        if DEFAULT_ASSIGNEE and not body.get("assignee"):
            body["assignee"] = DEFAULT_ASSIGNEE
        self.upstream("POST", "/tasks", body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self.reply(400, {"error": f"body must be 1..{MAX_BODY} bytes of JSON"})
            return None
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            self.reply(400, {"error": "invalid JSON"})
            return None
        if not isinstance(body, dict):
            self.reply(400, {"error": "body must be a JSON object"})
            return None
        return body

    def do_PATCH(self):
        match = TASK_PATH.match(self.path)
        if not match:
            self.reply(404, {"error": "not found"})
            return
        if not self.authorized(MOVE_TOKEN, PEER_TOKEN):
            return
        body = self.read_json()
        if body is None:
            return
        error = check_patch(body)
        if error:
            self.reply(400, {"error": error})
            return
        self.upstream("PATCH", f"/tasks/{match.group(1)}", {k: body[k] for k in PATCH_FIELDS if k in body})

    def do_PUT(self):
        self.reply(405, {"error": "method not allowed"})

    do_DELETE = do_PUT


if __name__ == "__main__":
    print(f"kanban intake on :{LISTEN} -> 127.0.0.1:{UPSTREAM_PORT}{PREFIX}, sessions/jobs -> 127.0.0.1:{API_PORT}"
          f"{'' if TOKEN else ' (no KANBAN_INTAKE_TOKEN: apps cannot create)'}"
          f"{'' if MOVE_TOKEN else ' (no KANBAN_MOVE_TOKEN: the board cannot move or create)'}"
          f"{'' if PEER_TOKEN else ' (no KANBAN_PEER_TOKEN: no other agents)'}"
          f"{'' if API_KEY else ' (no API_SERVER_KEY: no sessions or jobs)'}"
          f"{'' if TOKEN or READ_TOKEN or MOVE_TOKEN or PEER_TOKEN else ' (no tokens: refusing requests)'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", LISTEN), Handler).serve_forever()
