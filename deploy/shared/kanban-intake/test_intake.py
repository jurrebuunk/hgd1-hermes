"""Tests for intake.py: python3 deploy/shared/kanban-intake/test_intake.py -v

Two fake backends stand in for Hermes on loopback: the kanban management API
(9119) and the agent API (8642). They record what reaches them, so the tests
check both what the intake refuses and what it forwards or returns.
"""
import http.client
import json
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


SEEN = []  # (port name, method, path, auth, body)

SESSION = {
    "id": "api-1", "source": "api_server", "title": "Plan the UPS swap", "started_at": 1.0,
    "ended_at": None, "last_active": 2.0, "message_count": 12, "tool_call_count": 3,
    "input_tokens": 100, "output_tokens": 50, "estimated_cost_usd": 0.01,
    "preview": "SECRET message text", "user_id": "u1", "has_system_prompt": True,
}
JOB = {
    "id": "j1", "name": "Morning brief", "schedule": {"kind": "cron", "expr": "0 8 * * 1-5"},
    "schedule_display": "0 8 * * 1-5", "enabled": True, "next_run_at": "2026-12-08T08:00:00+00:00",
    "prompt": "SECRET prompt", "deliver": "matrix:!room", "skills": ["x"], "live_execution": {"id": 1},
}
WORKER = {"run_id": 7, "task_id": "t_1", "task_title": "Refactor", "profile": "default",
          "worker_pid": 1234, "claim_lock": "SECRET lock", "started_at": 3}


def fake(name, token):
    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def handle_any(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            auth = self.headers.get("Authorization")
            SEEN.append((name, self.command, self.path, auth, body))
            if auth != f"Bearer {token}":
                self.answer(401, {"error": "bad backend token"})
            elif self.path.startswith("/api/sessions"):
                self.answer(200, {"object": "list", "data": [SESSION], "has_more": True})
            elif self.path.startswith("/api/jobs"):
                self.answer(200, {"jobs": [JOB]})
            elif self.path.endswith("/workers/active"):
                self.answer(200, {"workers": [WORKER], "count": 1, "checked_at": 9})
            else:
                self.answer(200, {"task": {"id": "t_1", **(body or {})}})

        do_GET = do_POST = do_PATCH = handle_any

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


KANBAN = fake("kanban", "mgmt")
API = fake("api", "apikey")
os.environ.update({
    "UPSTREAM_PORT": str(KANBAN.server_address[1]), "HERMES_DASHBOARD_SESSION_TOKEN": "mgmt",
    "API_PORT": str(API.server_address[1]), "API_SERVER_KEY": "apikey",
    "KANBAN_INTAKE_TOKEN": "intake", "KANBAN_READ_TOKEN": "read",
    "KANBAN_MOVE_TOKEN": "move", "KANBAN_PEER_TOKEN": "peer",
    "KANBAN_DEFAULT_ASSIGNEE": "default",
})
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import intake  # noqa: E402

INTAKE = ThreadingHTTPServer(("127.0.0.1", 0), intake.Handler)
intake.Handler.log_message = lambda *args: None
threading.Thread(target=INTAKE.serve_forever, daemon=True).start()


def request(method, path, token=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", INTAKE.server_address[1], timeout=10)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    response = conn.getresponse()
    payload = json.loads(response.read() or b"{}")
    conn.close()
    return response.status, payload


class Patch(unittest.TestCase):
    def setUp(self):
        SEEN.clear()

    def test_status_assignee_priority_pass(self):
        status, _ = request("PATCH", "/tasks/t_1", "move", {"status": "scheduled", "assignee": "jurre", "priority": 2})
        self.assertEqual(status, 200)
        self.assertEqual(SEEN[-1][1:3], ("PATCH", "/api/plugins/kanban/tasks/t_1"))
        self.assertEqual(SEEN[-1][3], "Bearer mgmt")
        self.assertEqual(SEEN[-1][4], {"status": "scheduled", "assignee": "jurre", "priority": 2})

    def test_unassign(self):
        self.assertEqual(request("PATCH", "/tasks/t_1", "peer", {"assignee": ""})[0], 200)
        self.assertEqual(SEEN[-1][4], {"assignee": ""})

    def test_refused_fields_and_values(self):
        for body in (
            {}, {"title": "x"}, {"status": "running"}, {"status": "done", "body": "x"},
            {"assignee": "Jurre"}, {"assignee": "../x"}, {"assignee": 3},
            {"priority": "1"}, {"priority": True}, {"priority": 5000},
        ):
            with self.subTest(body=body):
                self.assertEqual(request("PATCH", "/tasks/t_1", "move", body)[0], 400)
        self.assertEqual(SEEN, [])

    def test_tokens(self):
        for token in (None, "read", "intake", "nope"):
            with self.subTest(token=token):
                self.assertEqual(request("PATCH", "/tasks/t_1", token, {"status": "done"})[0], 401)
        self.assertEqual(SEEN, [])


class Create(unittest.TestCase):
    def setUp(self):
        SEEN.clear()

    def test_board_creates_for_a_person(self):
        status, _ = request("POST", "/tasks", "move", {"title": "Call the ISP", "assignee": "jurre"})
        self.assertEqual(status, 200)
        self.assertEqual(SEEN[-1][4], {"title": "Call the ISP", "assignee": "jurre"})

    def test_default_assignee(self):
        request("POST", "/tasks", "intake", {"title": "x"})
        self.assertEqual(SEEN[-1][4]["assignee"], "default")

    def test_refused(self):
        self.assertEqual(request("POST", "/tasks", "read", {"title": "x"})[0], 401)
        self.assertEqual(request("POST", "/tasks", "move", {"title": "x", "workspace_path": "/"})[0], 400)
        self.assertEqual(request("POST", "/tasks", "move", {"title": "x", "assignee": "A B"})[0], 400)
        self.assertEqual(SEEN, [])


class Reads(unittest.TestCase):
    def setUp(self):
        SEEN.clear()

    def test_sessions_metadata_only(self):
        status, payload = request("GET", "/sessions?limit=500&offset=10&source=kanban", "read")
        self.assertEqual(status, 200)
        self.assertEqual(SEEN[-1][0], "api")
        self.assertEqual(SEEN[-1][2], "/api/sessions?limit=200&offset=10&source=kanban")
        self.assertEqual(SEEN[-1][3], "Bearer apikey")
        session = payload["sessions"][0]
        self.assertEqual(session["title"], "Plan the UPS swap")
        self.assertEqual(session["message_count"], 12)
        for leaked in ("preview", "user_id", "has_system_prompt"):
            self.assertNotIn(leaked, session)
        self.assertNotIn("SECRET", json.dumps(payload))
        self.assertTrue(payload["has_more"])

    def test_sessions_bad_query(self):
        for q in ("limit=-1", "offset=x", "source=a%20b", "source=" + "a" * 40):
            with self.subTest(q=q):
                self.assertEqual(request("GET", "/sessions?" + q, "read")[0], 400)
        self.assertEqual(SEEN, [])

    def test_jobs_without_prompt(self):
        status, payload = request("GET", "/jobs", "peer")
        self.assertEqual(status, 200)
        job = payload["jobs"][0]
        self.assertEqual(job["name"], "Morning brief")
        self.assertTrue(job["running"])
        self.assertNotIn("SECRET", json.dumps(payload))
        self.assertNotIn("matrix", json.dumps(payload))

    def test_workers(self):
        status, payload = request("GET", "/workers", "read")
        self.assertEqual(status, 200)
        self.assertEqual(payload["workers"][0]["task_id"], "t_1")
        self.assertNotIn("worker_pid", payload["workers"][0])
        self.assertNotIn("SECRET", json.dumps(payload))

    def test_read_tokens(self):
        for path in ("/sessions", "/jobs", "/workers"):
            for token in (None, "intake", "move"):
                with self.subTest(path=path, token=token):
                    self.assertEqual(request("GET", path, token)[0], 401)
        self.assertEqual(SEEN, [])

    def test_board_and_task_still_work(self):
        self.assertEqual(request("GET", "/board", "read")[0], 200)
        self.assertEqual(request("GET", "/tasks/t_1?x=1", "intake")[0], 200)
        self.assertEqual(SEEN[-1][2], "/api/plugins/kanban/tasks/t_1")

    def test_no_api_key_is_503(self):
        key, intake.API_KEY = intake.API_KEY, ""
        try:
            self.assertEqual(request("GET", "/sessions", "read")[0], 503)
            self.assertEqual(request("GET", "/board", "read")[0], 200)
        finally:
            intake.API_KEY = key

if __name__ == "__main__":
    unittest.main()
