"""Kanban board: one read-only view of every Hermes agent's kanban board.

Behind OAuth2 Proxy (Keycloak, /admins) on loopback. For each agent in AGENTS
it reads GET /board from that agent's kanban intake sidecar with the shared
read-only token, and merges the columns. The page is the React app in web/,
built into DIST. See README.md.

  GET /            the page (DIST/index.html), and its files under /assets/
  GET /api/board   {agents: [...], columns: [...], tasks: [...]}
  GET /api/me      {name, username, email, picture}: who is signed in
  GET /healthz     liveness
"""
import base64
import http.client
import json
import mimetypes
import os
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = int(os.environ.get("LISTEN_PORT", "8080"))
AGENTS = os.environ.get("AGENTS", "").split()
TOKEN = os.environ.get("KANBAN_READ_TOKEN", "")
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


def read_board(agent):
    url = urllib.parse.urlsplit(AGENT_URL.format(agent=agent))
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=10)
    try:
        conn.request("GET", "/board", headers={"Authorization": f"Bearer {TOKEN}"})
        response = conn.getresponse()
        raw = response.read()
    except OSError as error:
        return agent, None, f"unreachable: {error}"
    finally:
        conn.close()
    try:
        payload = json.loads(raw)
    except ValueError:
        return agent, None, f"HTTP {response.status}, not JSON"
    if response.status != 200:
        return agent, None, f"HTTP {response.status}: {payload.get('error', '')}"[:200]
    return agent, payload, None


def merged():
    with ThreadPoolExecutor(max_workers=max(1, len(AGENTS))) as pool:
        results = list(pool.map(read_board, AGENTS))
    agents, columns, tasks = [], [], []
    for agent, board, error in results:
        agents.append({"name": agent, "ok": error is None, "error": error})
        for column in (board or {}).get("columns", []):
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
