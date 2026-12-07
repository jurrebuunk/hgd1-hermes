"""board.py: removing a card (moving it to archived) and keeping it off the
board; the sessions page's data. `python3 board/test_board.py` (CI runs it)."""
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


if __name__ == "__main__":
    unittest.main()
