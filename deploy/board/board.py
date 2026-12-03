"""Kanban board: one read-only view of every Hermes agent's kanban board.

Behind OAuth2 Proxy (Keycloak, /admins) on loopback. For each agent in AGENTS
it reads GET /board from that agent's kanban intake sidecar with the shared
read-only token, and merges the columns. See README.md.

  GET /            the page (index.html)
  GET /api/board   {agents: [...], columns: [...], tasks: [...]}
  GET /healthz     liveness
"""
import http.client
import json
import os
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = int(os.environ.get("LISTEN_PORT", "8080"))
AGENTS = os.environ.get("AGENTS", "").split()
TOKEN = os.environ.get("KANBAN_READ_TOKEN", "")
# Each agent's kanban intake sidecar, by agent name.
AGENT_URL = os.environ.get("AGENT_URL", "http://hermes.hermes-{agent}.svc.cluster.local:8650")
PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), "rb").read()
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


class Handler(BaseHTTPRequestHandler):
    server_version = "kanban-board"

    def log_message(self, fmt, *args):
        pass

    def send(self, status, content_type, data):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            self.send(200, "text/html; charset=utf-8", PAGE)
        elif self.path == "/api/board":
            self.send(200, "application/json", json.dumps(merged()).encode())
        elif self.path == "/healthz":
            self.send(200, "application/json", b'{"ok":true}')
        else:
            self.send(404, "application/json", b'{"error":"not found"}')


if __name__ == "__main__":
    print(f"kanban board on 127.0.0.1:{LISTEN} for agents: {' '.join(AGENTS) or '(none)'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", LISTEN), Handler).serve_forever()
