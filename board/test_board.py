"""board.py: removing a card (moving it to archived) and keeping it off the
board; the sessions page's data; creating and reassigning tasks for people
and agents. `python3 board/test_board.py` (CI runs it)."""
import importlib.util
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
    """Each agent's intake: records calls, answers creates with a new id."""

    def __init__(self, tasks=None, refuse=None):
        self.calls, self.tasks, self.refuse = [], tasks or {}, refuse or {}

    def __call__(self, agent, method, path, token, body=None):
        self.calls.append((agent, method, path, token, body))
        if (agent, method) in self.refuse:
            return self.refuse[(agent, method)]
        if method == "POST":
            return 200, {"task": {"id": f"t_new_{agent}", "status": "triage" if body.get("triage") else "ready",
                                  "assignee": body.get("assignee")}}
        if method == "GET":
            return 200, {"task": self.tasks[path.rsplit("/", 1)[1]]}
        return 200, {"task": {"id": path.rsplit("/", 1)[1]}}


class People(unittest.TestCase):
    def setUp(self):
        self.patches = [
            mock.patch.object(board, "AGENTS", ["bitch", "bob"]),
            mock.patch.object(board, "PEOPLE_BOARD", "bitch"),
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

    def test_person_on_a_card(self):
        self.assertEqual(board.person_of("jurre", "bitch"), "jurre")
        for agent_assignee in (None, "", "default", "bitch", "bob"):
            self.assertIsNone(board.person_of(agent_assignee, "bitch"))

    def test_create_for_a_person_goes_to_the_people_board(self):
        fake = FakeBoards()
        status, payload = self.run_with(fake, board.create, {
            "title": " Call the ISP ", "body": "static IP", "tenant": "home", "priority": 2,
            "assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual(status, 200)
        self.assertEqual(payload["agent"], "bitch")
        self.assertEqual(fake.calls, [("bitch", "POST", "/tasks", "move-token", {
            "title": "Call the ISP", "assignee": "jurre", "body": "static IP", "tenant": "home", "priority": 2})])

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

    def test_create_ready_and_bad_start(self):
        fake = FakeBoards()
        self.run_with(fake, board.create, {"title": "Go", "start": "ready", "assignee": {"kind": "agent", "name": "bob"}})
        self.assertNotIn("triage", fake.calls[0][4])
        self.assertEqual(self.run_with(fake, board.create, {"title": "x", "start": "done",
                                                             "assignee": {"kind": "agent", "name": "bob"}})[0], 400)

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
            {"title": "x", "workspace_path": "/", "assignee": {"kind": "agent", "name": "bob"}},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.run_with(fake, board.create, body)[0], 400)
        self.assertEqual(fake.calls, [])
        with mock.patch.object(board, "PEOPLE_BOARD", ""):
            status, _ = self.run_with(fake, board.create, {"title": "x", "assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual(status, 400)

    def test_reassign_on_the_same_board_is_a_patch(self):
        fake = FakeBoards()
        status, payload = self.run_with(fake, board.update, "bitch", "t_1",
                                        {"assignee": {"kind": "person", "name": "jurre"}, "priority": 0})
        self.assertEqual((status, payload["agent"]), (200, "bitch"))
        self.assertEqual(fake.calls, [("bitch", "PATCH", "/tasks/t_1", "move-token", {"assignee": "jurre", "priority": 0})])
        fake = FakeBoards()
        self.run_with(fake, board.update, "bitch", "t_1", {"assignee": {"kind": "agent", "name": "bitch"}})
        self.assertEqual(fake.calls[0][4], {"assignee": "default"})

    def test_reassign_to_another_board_copies_and_archives(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "Bump flatwork", "body": "in the board",
                                         "tenant": "repo", "priority": 1, "assignee": "jurre"}})
        status, payload = self.run_with(fake, board.update, "bitch", "t_1", {"assignee": {"kind": "agent", "name": "bob"}})
        self.assertEqual(status, 200)
        self.assertEqual(payload["agent"], "bob")
        self.assertEqual(payload["moved_from"], "bitch/t_1")
        self.assertNotIn("warning", payload)
        self.assertEqual(fake.calls, [
            ("bitch", "GET", "/tasks/t_1", "read-token", None),
            ("bob", "POST", "/tasks", "move-token", {"title": "Bump flatwork", "assignee": "default",
                                                     "idempotency_key": "move:bitch/t_1->bob/default",
                                                     "body": "in the board",
                                                     "tenant": "repo", "priority": 1}),
            ("bitch", "PATCH", "/tasks/t_1", "move-token", {"status": "archived"}),
        ])

    def test_a_failed_copy_leaves_the_original(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "x"}}, refuse={("bob", "POST"): (None, "unreachable")})
        status, _ = self.run_with(fake, board.update, "bitch", "t_1", {"assignee": {"kind": "agent", "name": "bob"}})
        self.assertEqual(status, 502)
        self.assertNotIn(("bitch", "PATCH"), [(c[0], c[1]) for c in fake.calls])

    def test_a_failed_archive_is_a_warning(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "x"}},
                          refuse={("bob", "PATCH"): (409, {"detail": "running"})})
        status, payload = self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "jurre"}})
        self.assertEqual((status, payload["agent"]), (200, "bitch"))
        self.assertIn("still there: running", payload["warning"])

    def test_moving_the_same_original_to_someone_else_is_a_new_copy(self):
        fake = FakeBoards(tasks={"t_1": {"id": "t_1", "title": "x"}},
                          refuse={("bob", "PATCH"): (409, {"detail": "running"})})
        self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "jurre"}})
        self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "rinze"}})
        keys = [c[4]["idempotency_key"] for c in fake.calls if c[1] == "POST"]
        self.assertEqual(keys, ["move:bob/t_1->bitch/jurre", "move:bob/t_1->bitch/rinze"])

    def test_a_copy_for_someone_else_never_archives_the_original(self):
        # An earlier copy came back for the key (Hermes returns the existing task).
        class Stale(FakeBoards):
            def __call__(self, agent, method, path, token, body=None):
                if method == "POST":
                    self.calls.append((agent, method, path, token, body))
                    return 200, {"task": {"id": "t_old", "assignee": "jurre"}}
                return super().__call__(agent, method, path, token, body)

        fake = Stale(tasks={"t_1": {"id": "t_1", "title": "x"}})
        status, payload = self.run_with(fake, board.update, "bob", "t_1", {"assignee": {"kind": "person", "name": "rinze"}})
        self.assertEqual(status, 409)
        self.assertIn("t_old", payload["error"])
        self.assertNotIn(("bob", "PATCH"), [(c[0], c[1]) for c in fake.calls])

    def test_update_refuses(self):
        fake = FakeBoards()
        self.assertEqual(self.run_with(fake, board.update, "nobody", "t_1", {"priority": 1})[0], 404)
        for body in ({}, {"status": "done"}, {"priority": -1}, {"assignee": {"kind": "agent", "name": "x"}}):
            with self.subTest(body=body):
                self.assertEqual(self.run_with(fake, board.update, "bob", "t_1", body)[0], 400)
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
