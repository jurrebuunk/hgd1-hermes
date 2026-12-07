"""board.py: removing a card (moving it to archived) and keeping it off the
board; the sessions page's data; creating and reassigning tasks for people
and agents. `python3 board/test_board.py` (CI runs it)."""
import importlib.util
import json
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
        self.assertEqual(result["columns"][:3], ["triage", "todo", "ready"])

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


if __name__ == "__main__":
    unittest.main()
