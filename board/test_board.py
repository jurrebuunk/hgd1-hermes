"""board.py: removing a card (moving it to archived) and keeping it off the
board. `python3 board/test_board.py` (CI runs it)."""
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


if __name__ == "__main__":
    unittest.main()
