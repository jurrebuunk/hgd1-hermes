"""Kanban intake: lets authorized apps put tasks on this agent's kanban board.

The board's REST API is only served on the native management port 9119, behind
the management token, which apps must never get. This sidecar exposes just these
operations, with their own tokens, and calls 9119 on loopback with the management
token, which stays in the pod. See README.md.

  POST /tasks       create a task (allowed fields only)       intake or peer token
  PATCH /tasks/<id> move a task: {"status": ...} only         move or peer token
  GET  /tasks/<id>  read a task                               intake, read or peer token
  GET  /board       the whole active board, read only         intake, read or peer token
  GET  /healthz     liveness, no auth

The peer token is shared by the agents, so they can put work on each
other's boards and move it (the agent-board command).
"""
import hmac
import http.client
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = int(os.environ.get("LISTEN_PORT", "8650"))
UPSTREAM_PORT = int(os.environ.get("UPSTREAM_PORT", "9119"))
UPSTREAM_TOKEN = os.environ.get("HERMES_DASHBOARD_SESSION_TOKEN", "")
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
# Statuses a task may be moved to. Not running (only the dispatcher claims)
# or scheduled (needs a time).
MOVE_TO = {"triage", "todo", "ready", "review", "blocked", "done", "archived"}
TASK_PATH = re.compile(r"^/tasks/([A-Za-z0-9_.:-]{1,128})$")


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

    def authorized(self, *tokens):
        tokens = [t for t in tokens if t]
        if not tokens or not UPSTREAM_TOKEN:
            self.reply(503, {"error": "kanban intake is not configured"})
            return False
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip().encode()
        # Check every token (no early exit), so timing doesn't tell which one is set.
        if not sum(hmac.compare_digest(given, t.encode()) for t in tokens):
            self.reply(401, {"error": "unauthorized"})
            return False
        return True

    def upstream(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", UPSTREAM_PORT, timeout=30)
        headers = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, PREFIX + path, body=data, headers=headers)
            response = conn.getresponse()
            raw = response.read()
        except OSError as error:
            self.reply(502, {"error": f"kanban backend unavailable: {error}"})
            return
        finally:
            conn.close()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {"error": raw[:500].decode(errors="replace")}
        self.reply(response.status, payload)

    def do_GET(self):
        if self.path == "/healthz":
            self.reply(200, {"ok": True})
            return
        if self.path == "/board":
            if self.authorized(TOKEN, READ_TOKEN, PEER_TOKEN):
                self.upstream("GET", "/board")
            return
        match = TASK_PATH.match(self.path)
        if not match:
            self.reply(404, {"error": "not found"})
            return
        if self.authorized(TOKEN, READ_TOKEN, PEER_TOKEN):
            self.upstream("GET", f"/tasks/{match.group(1)}")

    def do_POST(self):
        if self.path != "/tasks":
            self.reply(404, {"error": "not found"})
            return
        if not self.authorized(TOKEN, PEER_TOKEN):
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
        if set(body) != {"status"} or body["status"] not in MOVE_TO:
            self.reply(400, {"error": f"only {{\"status\": one of {', '.join(sorted(MOVE_TO))}}}"})
            return
        self.upstream("PATCH", f"/tasks/{match.group(1)}", {"status": body["status"]})

    def do_PUT(self):
        self.reply(405, {"error": "method not allowed"})

    do_DELETE = do_PUT


if __name__ == "__main__":
    print(f"kanban intake on :{LISTEN} -> 127.0.0.1:{UPSTREAM_PORT}{PREFIX}"
          f"{'' if TOKEN else ' (no KANBAN_INTAKE_TOKEN: refusing creates)'}"
          f"{'' if MOVE_TOKEN else ' (no KANBAN_MOVE_TOKEN: refusing moves)'}"
          f"{'' if PEER_TOKEN else ' (no KANBAN_PEER_TOKEN: no other agents)'}"
          f"{'' if TOKEN or READ_TOKEN or MOVE_TOKEN or PEER_TOKEN else ' (no tokens: refusing requests)'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", LISTEN), Handler).serve_forever()
