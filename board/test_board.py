"""board.py: removing a card (moving it to archived) and keeping it off the
board; the sessions page's data; creating and reassigning tasks for people
and agents; task times, the ticker and the calendar. `python3
board/test_board.py` (CI runs it)."""
import importlib.util
import json
import threading
import os
import unittest
from unittest import mock

os.environ.setdefault("AGENTS", "bob bitch")
os.environ.setdefault("KANBAN_MOVE_TOKEN", "move-token")

# board.py next to this file (not the board/ directory, from the repo root).
_spec = importlib.util.spec_from_file_location("board", os.path.join(os.path.dirname(os.path.abspath(__file__)), "board.py"))
assert _spec and _spec.loader
board = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(board)


class Remove(unittest.TestCase):
    def test_archives_the_task_on_its_agent(self):
        calls = []

        def intake(agent, method, path, token, body=None):
            calls.append((agent, method, path, token, body))
            return 200, {"task": {"id": "t_1", "status": "archived", "title": "x"}}

        with mock.patch.object(board, "intake", intake), mock.patch.object(board, "MOVE_TOKEN", "move-token"):
            status, payload = board.move("bob", "t_1", {"status": "archived"})
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "task": {"id": "t_1", "status": "archived"}})
        self.assertEqual(calls, [("bob", "PATCH", "/tasks/t_1", "move-token", {"status": "archived"})])

    def test_a_refusal_comes_back_as_the_error(self):
        def intake(agent, method, path, token, body=None):
            return 409, {"detail": "status transition to 'archived' not valid from current state"}

        with mock.patch.object(board, "intake", intake), mock.patch.object(board, "MOVE_TOKEN", "move-token"):
            status, payload = board.move("bob", "t_1", {"status": "archived"})
        self.assertEqual(status, 409)
        self.assertEqual(payload, {"error": "status transition to 'archived' not valid from current state"})

    def test_an_unreachable_agent_is_a_502(self):
        def intake(agent, method, path, token, body=None):
            return None, "unreachable: connection refused"

        with mock.patch.object(board, "intake", intake), mock.patch.object(board, "MOVE_TOKEN", "move-token"):
            status, payload = board.move("bob", "t_1", {"status": "archived"})
        self.assertEqual((status, payload), (502, {"error": "unreachable: connection refused"}))

    def test_unknown_agent_and_unconfigured_token(self):
        self.assertEqual(board.move("nobody", "t_1", {"status": "archived"})[0], 404)
        with mock.patch.object(board, "MOVE_TOKEN", ""):
            self.assertEqual(board.move("bob", "t_1", {"status": "archived"})[0], 503)


class Merged(unittest.TestCase):
    def test_archived_tasks_never_show(self):
        boards = {
            "bob": {"columns": [
                {"name": "todo", "tasks": [{"id": "t_1", "title": "Keep"}]},
                # What an agent's board looks like with include_archived on.
                {"name": "archived", "tasks": [{"id": "t_2", "title": "Removed"}]},
            ]},
            "bitch": {"columns": [{"name": "done", "tasks": [{"id": "t_3", "title": "Done"}]}]},
        }
        with mock.patch.object(board, "AGENTS", ["bob", "bitch"]), \
                mock.patch.object(board, "read_board", lambda a: (a, boards[a], None)):
            result = board.merged()
        self.assertEqual(result["columns"], ["todo", "done"])
        self.assertEqual([(t["agent"], t["id"]) for t in result["tasks"]], [("bob", "t_1"), ("bitch", "t_3")])


NOW = 1_000_000.0


def sessions_intake(sessions, workers=(), status=200, workers_status=200):
    calls = []

    def intake(agent, method, path, token, body=None):
        calls.append((agent, method, path, token))
        if path.startswith("/sessions"):
            if status is None:
                return None, "unreachable: connection refused"
            return status, ({"sessions": sessions, "has_more": True} if status == 200 else {"error": "nope"})
        if path == "/workers":
            return workers_status, {"workers": list(workers)}
        return 404, {"error": "not found"}

    return intake, calls


class Sessions(unittest.TestCase):
    def run_sessions(self, intake, query=None):
        with mock.patch.object(board, "intake", intake), mock.patch.object(board, "AGENTS", ["bob", "bitch"]), \
                mock.patch.object(board, "TOKEN", "read-token"), mock.patch.object(board.time, "time", lambda: NOW):
            return board.all_sessions(query or {})

    def test_states_and_task_link(self):
        sessions = [
            # A board task's worker, running now: matched by title and start.
            {"id": "local-1", "source": "kanban", "title": "Refactor", "started_at": NOW - 300, "last_active": NOW - 200},
            # Chat that was just active.
            {"id": "api-1", "source": "api_server", "title": "Plan", "started_at": NOW - 900, "last_active": NOW - 30},
            # Chat from yesterday: API sessions never end, so idle.
            {"id": "api-2", "source": "api_server", "title": "Old", "started_at": NOW - 90000, "last_active": NOW - 86000},
            # A finished worker with the same title as the running one, long before.
            {"id": "local-0", "source": "kanban", "title": "Refactor", "started_at": NOW - 9000,
             "last_active": NOW - 8000, "ended_at": NOW - 7000, "preview": "SECRET"},
        ]
        workers = [{"task_id": "t_9", "task_title": "Refactor", "started_at": NOW - 290}]
        intake, calls = sessions_intake(sessions, workers)
        status, payload = self.run_sessions(intake, {"agent": ["bob"]})
        self.assertEqual(status, 200)
        (bob,) = payload["agents"]
        got = {s["id"]: (s["state"], s["task_id"]) for s in bob["sessions"]}
        self.assertEqual(got, {
            "local-1": ("working", "t_9"), "api-1": ("working", None),
            "api-2": ("idle", None), "local-0": ("ended", None),
        })
        self.assertTrue(bob["has_more"])
        self.assertNotIn("preview", bob["sessions"][3])
        self.assertIn(("bob", "GET", "/sessions?limit=50&offset=0", "read-token"), calls)

    def test_every_agent_and_offset(self):
        intake, calls = sessions_intake([])
        status, payload = self.run_sessions(intake, {"offset": ["50"]})
        self.assertEqual(status, 200)
        self.assertEqual([a["name"] for a in payload["agents"]], ["bob", "bitch"])
        self.assertEqual(payload["now"], NOW)
        self.assertIn(("bitch", "GET", "/sessions?limit=50&offset=50", "read-token"), calls)

    def test_unreachable_agent_and_no_workers(self):
        intake, _ = sessions_intake([], status=None)
        (bob, _bitch) = self.run_sessions(intake)[1]["agents"]
        self.assertFalse(bob["ok"])
        self.assertIn("unreachable", bob["error"])
        # Workers refused: sessions still show, by activity alone.
        intake, _ = sessions_intake([{"id": "local-1", "source": "kanban", "title": "x", "started_at": NOW - 10,
                                      "last_active": NOW - 5}], workers_status=401)
        bob = self.run_sessions(intake)[1]["agents"][0]
        self.assertEqual((bob["ok"], bob["sessions"][0]["state"]), (True, "working"))

    def test_bad_queries(self):
        intake, calls = sessions_intake([])
        self.assertEqual(self.run_sessions(intake, {"agent": ["nobody"]})[0], 404)
        self.assertEqual(self.run_sessions(intake, {"offset": ["-1"]})[0], 400)
        self.assertEqual(self.run_sessions(intake, {"offset": ["x"]})[0], 400)
        self.assertEqual(calls, [])


class FakeBoards:
    """Each agent's intake: records calls, answers creates with a new id.
    A person's board goes to the real (in-memory) people store."""

    def __init__(self, tasks=None, refuse=None):
        self.calls, self.tasks, self.refuse = [], tasks or {}, refuse or {}

    def __call__(self, agent, method, path, token, body=None):
        self.calls.append((agent, method, path, token, body))
        if agent not in ("bitch", "bob"):
            return board.STORE.handle(agent, method, path, body)
        if (agent, method) in self.refuse:
            return self.refuse[(agent, method)]
        if method == "POST":
            return 200, {"task": {"id": f"t_new_{agent}", "status": "triage" if body.get("triage") else "ready",
                                  "assignee": body.get("assignee")}}
        if method == "GET" and path == "/board":
            return 200, {"columns": [{"name": "todo", "tasks": list(self.tasks.values())}]}
        if method == "GET":
            return 200, {"task": self.tasks[path.rsplit("/", 1)[1]]}
        return 200, {"task": {"id": path.rsplit("/", 1)[1]}}


class People(unittest.TestCase):
    def setUp(self):
        self.store = board.people.Store(":memory:")
        self.patches = [
            mock.patch.object(board, "AGENTS", ["bitch", "bob"]),
            mock.patch.object(board, "STORE", self.store),
            mock.patch.object(board, "MOVE_TOKEN", "move-token"),
            mock.patch.object(board, "TOKEN", "read-token"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_with(self, fake, fn, *args):
        with mock.patch.object(board, "intake", fake):
            return fn(*args)

    def jurres(self):
        return [t for c in self.store.board("jurre")["columns"] for t in c["tasks"]]

    def test_whose_card(self):
        self.assertEqual(board.person_of("jurre", "bitch"), "jurre")  # 0.7: kept on an agent's board
        self.assertEqual(board.person_of(None, "jurre"), "jurre")     # their own board
        for agent_assignee in (None, "", "default", "bitch", "bob"):
            self.assertIsNone(board.person_of(agent_assignee, "bitch"))
        self.assertFalse(board.is_person("bob"))
        self.assertFalse(board.is_person("Jurre"))
        with mock.patch.object(board, "STORE", None):
            self.assertFalse(board.is_person("jurre"))

    def test_create_for_a_person_goes_to_their_own_board(self):
        fake = FakeBoards()
        status, payload = self.run_with(fake, board.create, {
            "title": " Call the ISP ", "body": "static IP", "tenant": "home", "priority": 2, "start": "todo",
            "assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual((status, payload["agent"], payload["task"]["status"]), (200, "jurre", "todo"))
        (task,) = self.jurres()
        self.assertEqual((task["title"], task["body"], task["tenant"], task["priority"], task["status"]),
                         ("Call the ISP", "static IP", "home", 2, "todo"))
        # Nothing went to an agent.
        self.assertEqual({c[0] for c in fake.calls}, {"jurre"})

    def test_people_boards_show_up_merged(self):
        self.store.create("jurre", {"title": "Mine"})
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "Bob's"}})
        with mock.patch.object(board, "read_board", lambda a: (a, fake(a, "GET", "/board", "")[1], None)):
            result = board.merged()
        self.assertEqual([a["name"] for a in result["agents"]], ["bitch", "bob"])
        self.assertEqual(result["people_boards"], ["jurre"])
        mine = [t for t in result["tasks"] if t["agent"] == "jurre"]
        self.assertEqual([(t["title"], t["person"], t["board_kind"]) for t in mine], [("Mine", "jurre", "person")])
        self.assertEqual(result["columns"][:4], ["triage", "todo", "scheduled", "ready"])
        self.assertIsNone(mine[0]["schedule"])

    def test_create_for_an_agent_in_triage(self):
        fake = FakeBoards()
        status, payload = self.run_with(fake, board.create, {
            "title": "Write tests", "body": "  ", "triage": True, "assignee": {"kind": "agent", "name": "bob"}})
        self.assertEqual((status, payload["task"]["status"]), (200, "triage"))
        self.assertEqual(fake.calls[0][:3], ("bob", "POST", "/tasks"))
        self.assertEqual(fake.calls[0][4], {"title": "Write tests", "assignee": "default", "triage": True})

    def test_create_in_todo_goes_through_triage(self):
        fake = FakeBoards()
        status, payload = self.run_with(fake, board.create, {
            "title": "Plan it", "start": "todo", "assignee": {"kind": "agent", "name": "bob"}})
        self.assertEqual((status, payload["task"]["status"]), (200, "todo"))
        self.assertEqual([(c[1], c[2], c[4]) for c in fake.calls], [
            ("POST", "/tasks", {"title": "Plan it", "assignee": "default", "triage": True}),
            ("PATCH", "/tasks/t_new_bob", {"status": "todo"}),
        ])

    def test_create_refuses(self):
        fake = FakeBoards()
        for body in (
            {"assignee": {"kind": "agent", "name": "bob"}},
            {"title": "x" * 301, "assignee": {"kind": "agent", "name": "bob"}},
            {"title": "x", "assignee": {"kind": "agent", "name": "nobody"}},
            {"title": "x", "assignee": {"kind": "person", "name": "Jurre B"}},
            {"title": "x", "assignee": {"kind": "person", "name": "bob"}},
            {"title": "x", "assignee": {"kind": "person", "name": "default"}},
            {"title": "x", "assignee": {"kind": "robot", "name": "bob"}},
            {"title": "x", "assignee": "bob"},
            {"title": "x", "priority": 12, "assignee": {"kind": "agent", "name": "bob"}},
            {"title": "x", "start": "done", "assignee": {"kind": "agent", "name": "bob"}},
            {"title": "x", "workspace_path": "/", "assignee": {"kind": "agent", "name": "bob"}},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.run_with(fake, board.create, body)[0], 400)
        self.assertEqual(fake.calls, [])

    def test_move_and_priority_on_a_persons_board(self):
        task = self.store.create("jurre", {"title": "Mine"})
        fake = FakeBoards()
        self.assertEqual(self.run_with(fake, board.move, "jurre", task["id"], {"status": "done"})[0], 200)
        self.assertEqual(self.run_with(fake, board.update, "jurre", task["id"], {"priority": 3})[0], 200)
        got = self.store.task("jurre", task["id"])
        self.assertEqual((got["status"], got["priority"]), ("done", 3))
        self.assertIsNotNone(got["completed_at"])

    def test_agent_to_person_copies_to_their_board_and_archives(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "Bump flatwork", "body": "in the board",
                                         "tenant": "repo", "priority": 1}})
        status, payload = self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual((status, payload["agent"], payload["moved_from"]), (200, "jurre", "bob/t_1"))
        (task,) = self.jurres()
        self.assertEqual((task["title"], task["body"], task["tenant"], task["priority"]),
                         ("Bump flatwork", "in the board", "repo", 1))
        self.assertIn(("bob", "PATCH", "/tasks/t_1", "move-token", {"status": "archived"}), fake.calls)

    def test_person_to_agent_copies_and_archives_here(self):
        mine = self.store.create("jurre", {"title": "Let bob do it", "tenant": "repo"})
        fake = FakeBoards()
        status, payload = self.run_with(fake, board.update, "jurre", mine["id"], {"assignee": {"kind": "agent", "name": "bob"}})
        self.assertEqual((status, payload["agent"]), (200, "bob"))
        self.assertEqual(self.store.task("jurre", mine["id"])["status"], "archived")
        post = next(c for c in fake.calls if c[1] == "POST")
        self.assertEqual(post[0], "bob")
        self.assertEqual(post[4]["idempotency_key"], f"move:jurre/{mine['id']}->bob/default")

    def test_moving_the_same_original_to_someone_else_is_a_new_copy(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "x"}},
                          refuse={("bob", "PATCH"): (409, {"detail": "running"})})
        self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "jurre"}})
        self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "rinze"}})
        keys = [c[4]["idempotency_key"] for c in fake.calls if c[1] == "POST"]
        self.assertEqual(keys, ["move:bob/t_1->jurre/jurre", "move:bob/t_1->rinze/rinze"])

    def test_a_failed_copy_leaves_the_original(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "x"}}, refuse={("bitch", "POST"): (None, "unreachable")})
        status, _ = self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "agent", "name": "bitch"}})
        self.assertEqual(status, 502)
        self.assertNotIn(("bob", "PATCH"), [(c[0], c[1]) for c in fake.calls])

    def test_a_failed_archive_is_a_warning(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "x"}},
                          refuse={("bob", "PATCH"): (409, {"detail": "running"})})
        status, payload = self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual((status, payload["agent"]), (200, "jurre"))
        self.assertIn("still there: running", payload["warning"])

    def test_update_refuses(self):
        fake = FakeBoards()
        self.assertEqual(self.run_with(fake, board.update, "Nobody", "t_1", {"priority": 1})[0], 404)
        for body in ({}, {"status": "done"}, {"priority": -1}, {"assignee": {"kind": "agent", "name": "x"}}):
            with self.subTest(body=body):
                self.assertEqual(self.run_with(fake, board.update, "bob", "t_1", body)[0], 400)
        self.assertEqual(fake.calls, [])

    def test_migrate_moves_people_tasks_off_an_agent_board(self):
        fake = FakeBoards(tasks={
            "t_1": {"id": "t_1", "title": "UPS battery", "assignee": "jurre", "priority": 2, "created_at": 100},
            "t_2": {"id": "t_2", "title": "bitch's own", "assignee": "default"},
        })
        with mock.patch.object(board, "intake", fake), mock.patch("builtins.print"):
            board.migrate_people("bitch")
            board.migrate_people("bitch")  # again: the same copy, not a second one
        (task,) = self.jurres()
        self.assertEqual((task["title"], task["status"], task["priority"], task["created_at"]), ("UPS battery", "todo", 2, 100))
        archived = [c[2] for c in fake.calls if c[1] == "PATCH"]
        self.assertEqual(archived, ["/tasks/t_1", "/tasks/t_1"])


class PeopleStore(unittest.TestCase):
    """people.py answers like an agent's kanban intake."""

    def setUp(self):
        self.store = board.people.Store(":memory:")

    def test_intake_shapes(self):
        status, payload = self.store.handle("jurre", "POST", "/tasks", {"title": "Mine", "triage": True})
        self.assertEqual(status, 200)
        task_id = payload["task"]["id"]
        self.assertEqual(payload["task"]["status"], "triage")
        board_ = self.store.handle("jurre", "GET", "/board")[1]
        self.assertEqual([c["name"] for c in board_["columns"]], board.people.COLUMNS)
        self.assertEqual(self.store.handle("jurre", "GET", f"/tasks/{task_id}")[1]["task"]["title"], "Mine")
        self.assertEqual(self.store.handle("rinze", "GET", f"/tasks/{task_id}")[0], 404)
        self.assertEqual(self.store.handle("jurre", "PATCH", f"/tasks/{task_id}", {"status": "archived"})[0], 200)
        self.assertEqual(sum(len(c["tasks"]) for c in self.store.handle("jurre", "GET", "/board")[1]["columns"]), 0)

    def test_idempotency_and_refusals(self):
        a = self.store.handle("jurre", "POST", "/tasks", {"title": "x", "idempotency_key": "k"})[1]["task"]
        b = self.store.handle("jurre", "POST", "/tasks", {"title": "x", "idempotency_key": "k"})[1]["task"]
        self.assertEqual(a["id"], b["id"])
        for method, path, body in (
            ("POST", "/tasks", {}), ("POST", "/tasks", {"title": "x", "status": "done"}),
            ("PATCH", f"/tasks/{a['id']}", {"status": "running"}), ("PATCH", f"/tasks/{a['id']}", {"title": "y"}),
        ):
            with self.subTest(method=method, body=body):
                self.assertEqual(self.store.handle("jurre", method, path, body)[0], 400)
        self.assertEqual(self.store.handle("jurre", "DELETE", f"/tasks/{a['id']}")[0], 404)

    def test_snapshot_after_a_change(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            store = board.people.Store(os.path.join(d, "people.db"), os.path.join(d, "snap", "people.db"))
            store.handle("jurre", "POST", "/tasks", {"title": "Backed up"})
            copy = board.people.Store(os.path.join(d, "snap", "people.db"))
            self.assertEqual(copy.boards(), ["jurre"])


class PeerPort(unittest.TestCase):
    """What agent-board (bitch) sees: a person's board, intake-shaped."""

    def test_token_and_paths(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        store = board.people.Store(":memory:")
        with mock.patch.object(board, "STORE", store), mock.patch.object(board, "PEER_TOKEN", "peer"), \
                mock.patch.object(board, "AGENTS", ["bitch", "bob"]), mock.patch("builtins.print"):
            server = ThreadingHTTPServer(("127.0.0.1", 0), board.PeerHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def call(method, path, token="peer", body=None):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                data = json.dumps(body).encode() if body is not None else None
                conn.request(method, path, body=data, headers=headers)
                r = conn.getresponse()
                return r.status, json.loads(r.read() or b"{}")

            try:
                self.assertEqual(call("GET", "/healthz", token=None)[0], 200)
                self.assertEqual(call("GET", "/people", token=None)[0], 401)
                self.assertEqual(call("GET", "/people", token="nope")[0], 401)
                status, payload = call("POST", "/people/jurre/tasks", body={"title": "From bitch"})
                self.assertEqual(status, 200)
                task_id = payload["task"]["id"]
                self.assertEqual(call("GET", "/people")[1], {"people": ["jurre"]})
                self.assertEqual(call("PATCH", f"/people/jurre/tasks/{task_id}", body={"status": "done"})[0], 200)
                self.assertEqual(call("GET", f"/people/jurre/tasks/{task_id}")[1]["task"]["status"], "done")
                # An agent's name is not a person's board.
                self.assertEqual(call("GET", "/people/bob/board")[0], 404)
                self.assertEqual(call("DELETE", f"/people/jurre/tasks/{task_id}")[0], 405)
            finally:
                server.shutdown()


class AgentBoards:
    """Agents' intakes with real statuses, as Hermes keeps them: parking in
    scheduled only from todo, ready, running or blocked (schedule_task)."""

    PARK_FROM = {"todo", "ready", "running", "blocked"}

    def __init__(self, tasks):
        self.tasks = {(a, t["id"]): dict(t) for a, ts in tasks.items() for t in ts}
        self.calls, self.down, self.jobs = [], set(), {}

    def __call__(self, agent, method, path, token, body=None):
        self.calls.append((agent, method, path, token, body))
        if agent not in ("bitch", "bob"):
            return board.STORE.handle(agent, method, path, body)
        if agent in self.down:
            return None, "unreachable: connection refused"
        if path == "/jobs":
            return 200, {"jobs": self.jobs.get(agent, [])}
        if method == "POST" and path == "/tasks":
            new = {"id": f"t_new{len(self.tasks)}", "title": body["title"], "assignee": body.get("assignee"),
                   "status": "triage" if body.get("triage") else "ready"}
            self.tasks[(agent, new["id"])] = new
            return 200, {"task": dict(new)}
        if path == "/board":
            mine = [t for (a, _), t in self.tasks.items() if a == agent and t["status"] != "archived"]
            names = sorted({t["status"] for t in mine})
            return 200, {"columns": [{"name": n, "tasks": [t for t in mine if t["status"] == n]} for n in names]}
        task = self.tasks.get((agent, path.rsplit("/", 1)[1]))
        if task is None:
            return 404, {"error": "no such task"}
        if method == "GET":
            return 200, {"task": dict(task)}
        if method == "PATCH":
            to = body["status"]
            if to == "scheduled" and task["status"] not in self.PARK_FROM:
                return 409, {"detail": f"can't schedule from {task['status']}"}
            task["status"] = to
            return 200, {"task": dict(task)}
        return 404, {"error": "not found"}


HOUR = 3600


class Times(unittest.TestCase):
    """PUT/DELETE /api/schedule, the ticker, and the times on the board."""

    def setUp(self):
        self.store = board.people.Store(":memory:")
        self.now = 1_800_000_000
        self.fake = AgentBoards({"bob": [
            {"id": "t_1", "title": "Deploy", "status": "todo", "assignee": "default"},
            {"id": "t_2", "title": "Triage me", "status": "triage", "assignee": "default"},
            {"id": "t_3", "title": "Shipped", "status": "done", "assignee": "default"},
        ]})
        self.patches = [
            mock.patch.object(board, "AGENTS", ["bitch", "bob"]),
            mock.patch.object(board, "STORE", self.store),
            mock.patch.object(board, "MOVE_TOKEN", "move-token"),
            mock.patch.object(board, "TOKEN", "read-token"),
            mock.patch.object(board, "intake", self.fake),
            mock.patch.object(board.time, "time", lambda: self.now),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def status(self, agent, task_id):
        return self.fake.tasks[(agent, task_id)]["status"]

    def test_start_at_parks_the_task_and_the_ticker_starts_it(self):
        status, payload = board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR, "end": self.now + 2 * HOUR}, "jurre")
        self.assertEqual(status, 200)
        self.assertEqual((payload["task"]["status"], payload["schedule"]["kind"]), ("scheduled", "at"))
        self.assertEqual(self.status("bob", "t_1"), "scheduled")
        self.assertIn(("bob", "PATCH", "/tasks/t_1", "move-token", {"status": "scheduled"}), self.fake.calls)
        # The card carries its time.
        card = next(t for t in board.merged()["tasks"] if t["id"] == "t_1")
        self.assertEqual((card["schedule"]["start"], card["schedule"]["end"], card["schedule"]["by"]),
                         (self.now + HOUR, self.now + 2 * HOUR, "jurre"))
        # Not yet.
        self.assertEqual(board.tick(self.now + HOUR - 1), [])
        self.assertEqual(self.status("bob", "t_1"), "scheduled")
        # Its start: ready, once.
        self.assertEqual(board.tick(self.now + HOUR), [("ready", "bob", "t_1")])
        self.assertEqual(self.status("bob", "t_1"), "ready")
        self.assertEqual(board.tick(self.now + 2 * HOUR), [])
        self.assertIsNotNone(self.store.schedule_of("bob", "t_1")["fired_at"])

    def test_triage_goes_through_todo_and_done_cant_start(self):
        self.assertEqual(board.put_schedule("bob", "t_2", {"kind": "at", "start": self.now + 60})[0], 200)
        patches = [c[4]["status"] for c in self.fake.calls if c[1] == "PATCH"]
        self.assertEqual(patches, ["todo", "scheduled"])
        status, payload = board.put_schedule("bob", "t_3", {"kind": "at", "start": self.now + 60})
        self.assertEqual(status, 409)
        self.assertIn("done", payload["error"])
        self.assertIsNone(self.store.schedule_of("bob", "t_3"))

    def test_due_by_leaves_the_task_where_it_is(self):
        status, payload = board.put_schedule("bob", "t_3", {"kind": "due", "start": self.now + 86400})
        self.assertEqual((status, payload["task"]["status"]), (200, "done"))
        self.assertEqual([c for c in self.fake.calls if c[1] == "PATCH"], [])
        # The ticker never moves a due task.
        self.assertEqual(board.tick(self.now + 2 * 86400), [])
        self.assertEqual(self.status("bob", "t_3"), "done")

    def test_from_start_at_to_due_by_takes_it_out_of_scheduled(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        status, payload = board.put_schedule("bob", "t_1", {"kind": "due", "start": self.now + HOUR})
        self.assertEqual((status, payload["task"]["status"]), (200, "todo"))
        self.assertEqual(self.status("bob", "t_1"), "todo")

    def test_delete_puts_a_waiting_task_back_in_todo(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        status, payload = board.delete_schedule("bob", "t_1", "jurre")
        self.assertEqual((status, payload["task"].get("status")), (200, "todo"))
        self.assertEqual(self.status("bob", "t_1"), "todo")
        self.assertIsNone(self.store.schedule_of("bob", "t_1"))
        # Nothing to delete is fine too.
        self.assertEqual(board.delete_schedule("bob", "t_1")[0], 200)

    def test_moving_it_by_hand_drops_the_start_time(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        self.assertEqual(board.move("bob", "t_1", {"status": "ready"})[0], 200)
        self.assertIsNone(self.store.schedule_of("bob", "t_1"))
        # A due date stays.
        board.put_schedule("bob", "t_1", {"kind": "due", "start": self.now + HOUR})
        board.move("bob", "t_1", {"status": "blocked"})
        self.assertEqual(self.store.schedule_of("bob", "t_1")["kind"], "due")

    def test_ticker_drops_archived_and_gone_tasks_but_not_unreadable_boards(self):
        board.put_schedule("bob", "t_1", {"kind": "due", "start": self.now + HOUR})
        board.put_schedule("bob", "t_3", {"kind": "due", "start": self.now + HOUR})
        self.store.set_schedule("bob", "t_gone", "due", self.now)
        self.store.set_schedule("rinze", "p_gone", "at", self.now)
        self.fake.tasks[("bob", "t_3")]["status"] = "archived"
        done = board.tick(self.now)
        self.assertEqual(sorted(done), [("dropped", "bob", "t_3"), ("dropped", "bob", "t_gone"),
                                        ("dropped", "rinze", "p_gone")])
        self.assertEqual([(s["board"], s["task_id"]) for s in self.store.schedules()], [("bob", "t_1")])
        # bob down: his rows stay until he answers.
        self.fake.down.add("bob")
        self.store.set_schedule("bob", "t_9", "due", self.now)
        self.assertEqual(board.tick(self.now), [])
        self.assertEqual(len(self.store.schedules()), 2)

    def test_a_task_moved_by_hand_before_its_start_is_left_alone(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        self.fake.tasks[("bob", "t_1")]["status"] = "blocked"  # e.g. bitch, through agent-board
        self.assertEqual(board.tick(self.now + HOUR), [("passed", "bob", "t_1")])
        self.assertEqual(self.status("bob", "t_1"), "blocked")

    def test_a_persons_task_waits_in_scheduled_too(self):
        mine = self.store.create("jurre", {"title": "Call the ISP"})
        status, payload = board.put_schedule("jurre", mine["id"], {"kind": "at", "start": self.now + 60})
        self.assertEqual((status, payload["task"]["status"]), (200, "scheduled"))
        self.assertEqual(self.store.task("jurre", mine["id"])["status"], "scheduled")
        self.assertEqual(board.tick(self.now + 60), [("ready", "jurre", mine["id"])])
        self.assertEqual(self.store.task("jurre", mine["id"])["status"], "ready")

    def test_reassigning_keeps_the_time(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        status, payload = board.update("bob", "t_1", {"assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual((status, payload["agent"], payload["task"]["status"]), (200, "jurre", "scheduled"))
        new_id = payload["task"]["id"]
        self.assertEqual(self.store.schedule_of("jurre", new_id)["start"], self.now + HOUR)
        self.assertIsNone(self.store.schedule_of("bob", "t_1"))
        self.assertEqual(self.store.task("jurre", new_id)["status"], "scheduled")

    def test_create_with_a_time(self):
        # Start at: created in todo (never ready), then parked.
        status, payload = board.create({"title": "Upgrade", "start": "ready", "assignee": {"kind": "agent", "name": "bob"},
                                        "when": {"kind": "at", "start": self.now + HOUR}}, "jurre")
        self.assertEqual(status, 200, payload)
        self.assertEqual((payload["task"]["status"], payload["schedule"]["kind"]), ("scheduled", "at"))
        new = [c for c in self.fake.calls if c[1] == "POST"][0][4]
        self.assertTrue(new["triage"])  # through todo: no dispatcher claims it first
        self.assertEqual(self.store.schedule_of("bob", payload["task"]["id"])["created_by"], "jurre")
        # Due by on a person's board: stays where it starts.
        status, payload = board.create({"title": "Taxes", "start": "todo", "assignee": {"kind": "person", "name": "jurre"},
                                        "when": {"kind": "due", "start": self.now + 86400}})
        self.assertEqual((status, payload["task"]["status"]), (200, "todo"))
        # A bad time creates nothing.
        before = len(self.fake.calls)
        self.assertEqual(board.create({"title": "x", "assignee": {"kind": "agent", "name": "bob"},
                                       "when": {"kind": "later", "start": self.now}})[0], 400)
        self.assertEqual(len(self.fake.calls), before)

    def paused_tick(self, at):
        """Run tick(at) in a thread that stops right after it has read the
        schedule rows and bob's board (a stale snapshot): (thread, result,
        resume). The edit under test goes in between."""
        fake, reached, resume, result = self.fake, threading.Event(), threading.Event(), []

        def intake(agent, method, path, token, body=None):
            answer = fake(agent, method, path, token, body)
            if path == "/board" and not reached.is_set():
                reached.set()
                self.assertTrue(resume.wait(5), "the test never resumed the ticker")
            return answer

        def run():
            with mock.patch.object(board, "intake", intake):
                result.extend(board.tick(at))

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.assertTrue(reached.wait(5), "the ticker never read the board")
        return thread, result, resume

    def test_postponed_while_the_ticker_runs_does_not_start_early(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        thread, result, resume = self.paused_tick(self.now + HOUR)
        # The ticker holds the old, due row and saw it scheduled; postpone it.
        status, payload = board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + 3 * HOUR}, "jurre")
        self.assertEqual((status, payload["task"]["status"]), (200, "scheduled"))
        resume.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        # No early start, and the replacement is still to come.
        self.assertNotIn(("ready", "bob", "t_1"), result)
        self.assertNotIn({"status": "ready"}, [c[4] for c in self.fake.calls if c[1] == "PATCH"])
        self.assertEqual(self.status("bob", "t_1"), "scheduled")
        row = self.store.schedule_of("bob", "t_1")
        self.assertEqual((row["start"], row["fired_at"]), (self.now + 3 * HOUR, None))
        self.assertEqual(board.tick(self.now + 3 * HOUR - 1), [])
        self.assertEqual(self.status("bob", "t_1"), "scheduled")
        # At the new start: ready, once.
        self.assertEqual(board.tick(self.now + 3 * HOUR), [("ready", "bob", "t_1")])
        self.assertEqual(self.status("bob", "t_1"), "ready")
        self.assertEqual(board.tick(self.now + 4 * HOUR), [])
        self.assertEqual([c[4] for c in self.fake.calls if c[1] == "PATCH"].count({"status": "ready"}), 1)
        self.assertEqual(self.store.schedule_of("bob", "t_1")["fired_at"], self.now + 3 * HOUR)

    def test_cancelled_while_the_ticker_runs_does_not_start(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        thread, result, resume = self.paused_tick(self.now + HOUR)
        status, payload = board.delete_schedule("bob", "t_1", "jurre")
        self.assertEqual((status, payload["task"].get("status")), (200, "todo"))
        resume.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertNotIn(("ready", "bob", "t_1"), result)
        self.assertEqual(self.status("bob", "t_1"), "todo")
        self.assertIsNone(self.store.schedule_of("bob", "t_1"))

    def test_fired_marks_only_the_row_that_fired(self):
        old = self.store.set_schedule("bob", "t_1", "at", self.now)
        self.now += 1
        self.store.set_schedule("bob", "t_1", "at", self.now + HOUR)
        self.assertFalse(self.store.fired("bob", "t_1", self.now, old))
        self.assertIsNone(self.store.schedule_of("bob", "t_1")["fired_at"])
        self.assertTrue(self.store.fired("bob", "t_1", self.now, self.store.schedule_of("bob", "t_1")))
        self.assertFalse(self.store.fired("bob", "t_1", self.now + 5))  # once
        self.assertEqual(self.store.schedule_of("bob", "t_1")["fired_at"], self.now)

    def test_rescheduled_from_start_at_to_due_by_while_the_ticker_runs(self):
        board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now + HOUR})
        thread, result, resume = self.paused_tick(self.now + HOUR)
        self.assertEqual(board.put_schedule("bob", "t_1", {"kind": "due", "start": self.now + HOUR})[0], 200)
        resume.set()
        thread.join(5)
        self.assertEqual(result, [])
        self.assertEqual(self.status("bob", "t_1"), "todo")
        row = self.store.schedule_of("bob", "t_1")
        self.assertEqual((row["kind"], row["fired_at"]), ("due", None))

    def test_refusals(self):
        for body in (
            {}, {"kind": "at"}, {"start": self.now}, {"kind": "soon", "start": self.now},
            {"kind": "at", "start": "tomorrow"}, {"kind": "at", "start": True},
            {"kind": "at", "start": self.now + 10 * 366 * 86400},
            {"kind": "at", "start": self.now, "end": self.now - 1},
            {"kind": "at", "start": self.now, "end": self.now + 30 * 86400},
            {"kind": "at", "start": self.now, "extra": 1}, ["at"],
        ):
            with self.subTest(body=body):
                self.assertEqual(board.put_schedule("bob", "t_1", body)[0], 400)
        self.assertEqual(board.put_schedule("Nobody", "t_1", {"kind": "at", "start": self.now})[0], 404)
        self.assertEqual(board.put_schedule("bob", "t_404", {"kind": "at", "start": self.now})[0], 404)
        with mock.patch.object(board, "STORE", None):
            self.assertEqual(board.put_schedule("bob", "t_1", {"kind": "at", "start": self.now})[0], 503)
        self.assertEqual([c for c in self.fake.calls if c[1] == "PATCH"], [])


class Cron(unittest.TestCase):
    def utc(self, year, month, day):
        import calendar
        return calendar.timegm((year, month, day, 0, 0, 0))

    def test_fields_and_expressions(self):
        monday = self.utc(2026, 12, 7)  # a Monday
        week = monday + 7 * 86400
        self.assertEqual(len(board.cron_times("0 8 * * 1-5", monday, week)), 5)
        self.assertEqual(board.cron_times("0 8 * * 1-5", monday, week)[0], monday + 8 * HOUR)
        self.assertEqual(len(board.cron_times("*/15 * * * *", monday, monday + 86400)), 96)
        self.assertEqual(board.cron_times("30 9 * * sun", monday, week), [monday + 6 * 86400 + 9 * HOUR + 1800])
        self.assertEqual(board.cron_times("30 9 * * 7", monday, week), board.cron_times("30 9 * * 0", monday, week))
        self.assertEqual(board.cron_times("@daily", monday, monday + 2 * 86400), [monday, monday + 86400])
        # Day of month or day of week, when both are set (cron's rule).
        self.assertEqual(len(board.cron_times("0 0 1 * 1", monday, self.utc(2027, 1, 1) + 1)), 5)
        # In the job's time zone: 08:00 at +01:00 is 07:00 UTC.
        self.assertEqual(board.cron_times("0 8 * * 1", monday, week, offset=3600), [monday + 7 * HOUR])
        for bad in ("", "* * * *", "61 * * * *", "* * * * mon-xyz", "*/0 * * * *", "5-1 * * * *"):
            with self.subTest(expr=bad), self.assertRaises((ValueError, KeyError)):
                board.cron_times(bad, monday, week)

    def test_job_kinds(self):
        start = self.utc(2026, 12, 7)
        end = start + 86400
        cron = {"schedule": {"kind": "cron", "expr": "0 8 * * *"}, "next_run_at": "2026-12-07T08:00:00+01:00"}
        self.assertEqual(board.job_times(cron, start, end), ([start + 7 * HOUR], None))
        every = {"schedule": {"kind": "interval", "minutes": 360}, "next_run_at": "2026-12-07T15:00:00+00:00"}
        self.assertEqual(board.job_times(every, start, end)[0], [start + h * HOUR for h in (3, 9, 15, 21)])
        once = {"schedule": {"kind": "once", "run_at": "2026-12-07T12:00:00+00:00"}}
        self.assertEqual(board.job_times(once, start, end), ([start + 12 * HOUR], None))
        bad = {"name": "Broken", "schedule": {"kind": "cron", "expr": "nope"}}
        times, error = board.job_times(bad, start, end)
        self.assertEqual(times, [])
        self.assertIn("Broken", error)


class Calendar(unittest.TestCase):
    def setUp(self):
        self.store = board.people.Store(":memory:")
        self.start = 1_796_601_600  # 2026-12-07 00:00 UTC, a Monday
        self.now = self.start + 10 * HOUR
        self.fake = AgentBoards({"bob": [
            {"id": "t_1", "title": "Deploy", "status": "scheduled", "assignee": "default"},
            {"id": "t_2", "title": "Refactor", "status": "running", "assignee": "default", "started_at": self.start + 9 * HOUR},
            {"id": "t_3", "title": "Shipped", "status": "done", "assignee": "default",
             "started_at": self.start + 2 * HOUR, "completed_at": self.start + 3 * HOUR},
        ], "bitch": []})
        self.fake.jobs = {"bitch": [
            {"id": "j1", "name": "Morning brief", "schedule": {"kind": "cron", "expr": "0 8 * * 1-5"},
             "schedule_display": "0 8 * * 1-5", "enabled": True, "next_run_at": "2026-12-08T08:00:00+00:00"},
            {"id": "j2", "name": "Off", "schedule": {"kind": "cron", "expr": "0 * * * *"}, "enabled": False},
        ]}
        self.store.set_schedule("bob", "t_1", "at", self.start + 14 * HOUR, self.start + 15 * HOUR)
        mine = self.store.create("jurre", {"title": "Renew passport"})
        self.store.set_schedule("jurre", mine["id"], "due", self.start + 3 * 86400)
        self.mine = mine["id"]
        self.patches = [
            mock.patch.object(board, "AGENTS", ["bitch", "bob"]),
            mock.patch.object(board, "STORE", self.store),
            mock.patch.object(board, "TOKEN", "read-token"),
            mock.patch.object(board, "intake", self.fake),
            mock.patch.object(board.time, "time", lambda: self.now),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_one_week(self):
        status, payload = board.calendar({"from": [str(self.start)], "to": [str(self.start + 7 * 86400)]})
        self.assertEqual(status, 200)
        got = [(i["type"], i.get("kind"), i["board"], i["id"], i["start"], i["end"]) for i in payload["items"]]
        jobs = [g for g in got if g[0] == "job"]
        self.assertEqual([j[4] for j in jobs], [self.start + d * 86400 + 8 * HOUR for d in range(5)])
        self.assertIn(("task", "at", "bob", "t_1", self.start + 14 * HOUR, self.start + 15 * HOUR), got)
        self.assertIn(("task", "due", "jurre", self.mine, self.start + 3 * 86400, None), got)
        # Runs: done from start to completion, running until now.
        self.assertIn(("run", None, "bob", "t_3", self.start + 2 * HOUR, self.start + 3 * HOUR), got)
        self.assertIn(("run", None, "bob", "t_2", self.start + 9 * HOUR, self.now), got)
        self.assertEqual(payload["errors"], [])
        mine = next(i for i in payload["items"] if i["id"] == self.mine)
        self.assertEqual((mine["person"], mine["title"]), ("jurre", "Renew passport"))

    def test_window_and_errors(self):
        # ISO dates work; a window that misses everything is empty.
        status, payload = board.calendar({"from": ["2026-12-20"], "to": ["2026-12-21"]})
        self.assertEqual((status, [i for i in payload["items"] if i["type"] != "job"]), (200, []))
        self.fake.down.add("bitch")
        payload = board.calendar({"from": [str(self.start)], "to": [str(self.start + 86400)]})[1]
        self.assertEqual(len(payload["errors"]), 1)
        self.assertIn("bitch", payload["errors"][0])
        for query in ({}, {"from": ["x"], "to": ["1"]}, {"from": ["10"], "to": ["5"]},
                      {"from": ["0"], "to": [str(100 * 86400)]}):
            with self.subTest(query=query):
                self.assertEqual(board.calendar(query)[0], 400)


class ScheduleHttp(unittest.TestCase):
    """The routes: same-origin JSON, and the user in the log."""

    def test_put_delete_and_calendar_routes(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        calls = []
        with mock.patch.object(board, "put_schedule", lambda *a: (calls.append(("put",) + a), (200, {"ok": True}))[1]), \
                mock.patch.object(board, "delete_schedule", lambda *a: (calls.append(("delete",) + a), (200, {"ok": True}))[1]), \
                mock.patch.object(board, "calendar", lambda q: (200, {"q": q})), \
                mock.patch("builtins.print") as printed:
            server = ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            token = "x." + __import__("base64").urlsafe_b64encode(b'{"preferred_username":"jurre"}').decode().rstrip("=") + ".y"

            def call(method, path, body=None, headers=None):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
                h = {"Authorization": f"Bearer {token}", **(headers or {})}
                data = json.dumps(body).encode() if body is not None else None
                conn.request(method, path, body=data, headers=h)
                r = conn.getresponse()
                return r.status, json.loads(r.read() or b"{}")

            js = {"Content-Type": "application/json"}
            try:
                self.assertEqual(call("PUT", "/api/schedule/bob/t_1", {"kind": "at", "start": 1}, js)[0], 200)
                self.assertEqual(call("PUT", "/api/schedule/bob/t_1", {"kind": "at", "start": 1},
                                      {**js, "Sec-Fetch-Site": "cross-site"})[0], 403)
                self.assertEqual(call("PUT", "/api/schedule/bob/t_1", {"kind": "at"}, {"Content-Type": "text/plain"})[0], 403)
                self.assertEqual(call("DELETE", "/api/schedule/bob/t_1", None, js)[0], 200)
                self.assertEqual(call("DELETE", "/api/schedule/bob/t_1")[0], 403)
                self.assertEqual(call("PUT", "/api/schedule/Bob/t_1", {"kind": "at", "start": 1}, js)[0], 404)
                self.assertEqual(call("GET", "/api/calendar?from=1&to=2"), (200, {"q": {"from": ["1"], "to": ["2"]}}))
            finally:
                server.shutdown()
        self.assertEqual(calls, [("put", "bob", "t_1", {"kind": "at", "start": 1}, "jurre"), ("delete", "bob", "t_1", "jurre")])
        logged = " ".join(str(c.args[0]) for c in printed.call_args_list)
        self.assertIn("schedule bob/t_1 at 1 by jurre: 200", logged)
        self.assertIn("unschedule bob/t_1 by jurre: 200", logged)


class Phones(unittest.TestCase):
    """dav.py: tasks as iCalendar for Radicale, and app passwords."""

    def setUp(self):
        self.store = board.people.Store(":memory:")
        self.patches = [mock.patch.object(board, "STORE", self.store), mock.patch.object(board, "AGENTS", ["bitch", "bob"]),
                        mock.patch.object(board, "MOVE_TOKEN", "m"), mock.patch.object(board, "TOKEN", "r"),
                        mock.patch("builtins.print")]
        for p in self.patches:
            p.start()
        board.dav.attach(board._Board())
        self.dav = board.dav

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_app_passwords(self):
        device, password = self.dav.add_device("jurre", "iPhone")
        self.assertTrue(self.dav.check("jurre", password))
        self.assertFalse(self.dav.check("jurre", password + "x"))
        self.assertFalse(self.dav.check("rinze", password))
        self.assertFalse(self.dav.check("bob", password))  # agents never log in
        self.assertEqual([d["name"] for d in self.dav.devices("jurre")], ["iPhone"])
        self.assertIsNotNone(self.dav.devices("jurre")[0]["last_used"])
        profile = self.dav.profile("jurre", password, device)
        self.assertIn("<string>jurre</string>", profile)
        self.assertIn("com.apple.caldav.account", profile)
        self.assertTrue(self.dav.revoke("jurre", device["id"]))
        self.assertFalse(self.dav.check("jurre", password))
        # Hashed, never stored as given.
        self.assertNotIn(password, str([dict(r) for r in self.store.db.execute("SELECT * FROM devices")]))

    def test_lists_and_who_may_see_them(self):
        self.store.create("rinze", {"title": "Rinze's"})
        lists = self.dav.collections("jurre")
        self.assertEqual([c["name"] for c in lists],
                         ["jurre", "rinze", "bitch", "bob", "routines-bitch", "routines-bob"])
        self.assertEqual([c["displayname"] for c in lists],
                         ["Jurre", "Rinze", "bitch", "bob", "bitch: routines", "bob: routines"])
        # A colour each (the routines share their agent's), only routines read-only.
        self.assertEqual(len({c["color"] for c in lists[:4]}), 4)
        self.assertEqual(lists[4]["color"], lists[2]["color"])
        self.assertEqual([c["readonly"] for c in lists], [False] * 4 + [True] * 2)
        # Colleagues' boards too: task management, not private calendars.
        self.assertTrue(self.dav.allowed("jurre", "rinze"))
        self.assertTrue(self.dav.allowed("jurre", "routines-bob"))
        self.assertFalse(self.dav.allowed("jurre", "routines-nobody"))
        self.assertEqual(self.dav.collections("bob"), [])
        # Rinze sees Jurre's board (once it has a task) as a colleague's,
        # with her own in green.
        self.store.create("jurre", {"title": "Jurre's"})
        theirs = self.dav.collections("rinze")
        self.assertEqual([(c["name"], c["color"]) for c in theirs[:2]],
                         [("rinze", self.dav.ME_COLOR), ("jurre", self.dav.PEOPLE_COLORS[0])])

    def test_colours_and_names_set_on_a_phone_stick_per_person(self):
        status, payload = self.dav.set_meta("jurre", "bob", {"ICAL:calendar-color": "#FF0000FF", "D:displayname": "Bob",
                                                             "C:calendar-timezone": "dropped", "tag": "dropped"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["props"], {"ICAL:calendar-color": "#FF0000FF", "D:displayname": "Bob"})
        bob = next(c for c in self.dav.collections("jurre") if c["name"] == "bob")
        self.assertEqual(bob["props"], {"ICAL:calendar-color": "#FF0000FF", "D:displayname": "Bob"})
        self.store.create("rinze", {"title": "x"})
        self.assertEqual(next(c for c in self.dav.collections("rinze") if c["name"] == "bob")["props"], {})
        self.assertEqual(self.dav.set_meta("bob", "bob", {})[0], 403)

    def test_a_new_item_on_a_colleagues_list_is_theirs(self):
        ics = self.dav.calendar(["BEGIN:VTODO", "UID:c@phone", "SUMMARY:For Rinze", "END:VTODO"])
        status, payload = self.dav.put("jurre", "rinze", "C-1.ics", ics, "jurre (phone)")
        self.assertEqual(status, 201)
        task = self.store.task("rinze", payload["task"])
        self.assertEqual((task["title"], task["status"]), ("For Rinze", "todo"))

    def test_a_task_as_todo_and_event_and_back(self):
        task = self.store.create("jurre", {"title": "Swap the UPS; rack 1", "body": "Spare in B2,\nlabel it", "priority": 3})
        self.store.set_schedule("jurre", task["id"], "at", 1796893200, 1796896800)
        items = {i["href"]: i["ics"] for i in self.dav.items("jurre", "jurre")}
        todo, event = items[f"{task['id']}.ics"], items[f"{task['id']}-at.ics"]
        self.assertIn("BEGIN:VTODO", todo)
        self.assertIn("SUMMARY:Swap the UPS\\; rack 1", todo)
        self.assertIn("PRIORITY:1", todo)
        self.assertIn("DTSTART:20261210T090000Z", todo)
        self.assertNotIn("VALARM", todo + event)  # no reminders on the phone
        self.assertIn("BEGIN:VEVENT", event)
        kind, props = self.dav.parse(todo)
        self.assertEqual((kind, self.dav.text_of(props, "SUMMARY")), ("VTODO", "Swap the UPS; rack 1"))
        self.assertEqual(self.dav.text_of(props, "DESCRIPTION"), "Spare in B2,\nlabel it")

    def test_phone_edits_become_board_changes(self):
        task = self.store.create("jurre", {"title": "Old title"})
        href = f"{task['id']}.ics"
        ics = self.dav.calendar(["BEGIN:VTODO", "UID:x", "SUMMARY:New title", "STATUS:COMPLETED",
                                 "DUE;VALUE=DATE:20261211", "PRIORITY:5", "END:VTODO"])
        status, _ = self.dav.put("jurre", "jurre", href, ics, "jurre (phone)")
        self.assertEqual(status, 200)
        got = self.store.task("jurre", task["id"])
        self.assertEqual((got["title"], got["status"], got["priority"]), ("New title", "done", 2))
        row = self.store.schedule_of("jurre", task["id"])
        self.assertEqual(row["kind"], "due")
        self.assertTrue(self.dav.is_end_of_day(row["start"]))
        # Deleting it on the phone archives it.
        self.assertEqual(self.dav.delete("jurre", "jurre", href, "jurre (phone)")[0], 204)
        self.assertEqual(self.store.task("jurre", task["id"])["status"], "archived")

    def test_new_items_keep_the_phones_href(self):
        ics = self.dav.calendar(["BEGIN:VTODO", "UID:abc@phone", "SUMMARY:Buy cable ties", "END:VTODO"])
        status, payload = self.dav.put("jurre", "jurre", "ABC-123.ics", ics, "jurre (phone)")
        self.assertEqual(status, 201)
        hrefs = [i["href"] for i in self.dav.items("jurre", "jurre")]
        self.assertEqual(hrefs, ["ABC-123.ics"])
        self.assertEqual(self.store.task("jurre", payload["task"])["status"], "todo")

    def test_refusals(self):
        ics = self.dav.calendar(["BEGIN:VEVENT", "UID:r", "SUMMARY:x", "DTSTART:20261209T080000Z", "END:VEVENT"])
        self.assertEqual(self.dav.put("jurre", "routines-bob", "r.ics", ics, "p")[0], 403)
        repeating = self.dav.calendar(["BEGIN:VEVENT", "UID:r", "SUMMARY:x", "DTSTART:20261209T080000Z",
                                       "RRULE:FREQ=DAILY", "END:VEVENT"])
        self.assertEqual(self.dav.put("jurre", "jurre", "r.ics", repeating, "p")[0], 400)
        self.assertEqual(self.dav.put("jurre", "jurre", "../x.ics", ics, "p")[0], 400)
        self.assertEqual(self.dav.put("jurre", "jurre", "x.ics", "not ics", "p")[0], 400)

    def test_ics_lines_are_folded(self):
        text = self.dav.calendar(["BEGIN:VTODO", "SUMMARY:" + "é" * 100, "END:VTODO"])
        for line in text.split("\r\n"):
            self.assertLessEqual(len(line.encode()), 75)
        _, props = self.dav.parse(text)
        self.assertEqual(self.dav.text_of(props, "SUMMARY"), "é" * 100)

class PeerBoardRoutes(unittest.TestCase):
    """agent-board's assign, schedule and week: the board's own logic."""

    def test_routes_reach_update_schedule_and_calendar(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        calls = []
        patches = [
            mock.patch.object(board, "STORE", board.people.Store(":memory:")),
            mock.patch.object(board, "PEER_TOKEN", "peer"),
            mock.patch.object(board, "update", lambda *a: (calls.append(("update",) + a), (200, {"agent": "bob"}))[1]),
            mock.patch.object(board, "put_schedule", lambda *a, **k: (calls.append(("put",) + a + (k["who"],)), (200, {}))[1]),
            mock.patch.object(board, "delete_schedule", lambda *a, **k: (calls.append(("delete",) + a), (200, {}))[1]),
            mock.patch.object(board, "calendar", lambda q: (calls.append(("calendar", q)), (200, {"items": []}))[1]),
            mock.patch("builtins.print"),
        ]
        for p in patches:
            p.start()
        server = ThreadingHTTPServer(("127.0.0.1", 0), board.PeerHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def call(method, path, body=None, token="peer"):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                         headers={"Authorization": f"Bearer {token}"})
            r = conn.getresponse()
            r.read()
            return r.status

        try:
            self.assertEqual(call("POST", "/assign/jurre/p_1", {"assignee": {"kind": "agent", "name": "bob"}}), 200)
            self.assertEqual(call("PUT", "/schedule/bob/t_1", {"kind": "due", "start": 5}), 200)
            self.assertEqual(call("DELETE", "/schedule/bob/t_1"), 200)
            self.assertEqual(call("GET", "/calendar?from=1&to=2"), 200)
            self.assertEqual(call("GET", "/assign/bob/t_1"), 405)
            self.assertEqual(call("PUT", "/schedule/bob/t_1", {"kind": "due", "start": 5}, token="nope"), 401)
        finally:
            server.shutdown()
            for p in patches:
                p.stop()
        self.assertEqual(calls, [
            ("update", "jurre", "p_1", {"assignee": {"kind": "agent", "name": "bob"}}),
            ("put", "bob", "t_1", {"kind": "due", "start": 5}, "agent"),
            ("delete", "bob", "t_1"),
            ("calendar", {"from": ["1"], "to": ["2"]}),
        ])


if __name__ == "__main__":
    unittest.main()
