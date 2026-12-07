"""People's boards: one kanban board per person, kept by the board app.

Agents' boards live in Hermes; a person has no agent, so their board lives
here, in SQLite. It answers the same requests as an agent's kanban intake
(deploy/shared/kanban-intake), with the same shapes, so board.py and the
agents' agent-board command treat jurre's board like bob's:

  GET   /board        {"columns": [{"name", "tasks": [...]}]}  (no archived)
  GET   /tasks/<id>   {"task": {...}}
  POST  /tasks        title (required), body, assignee, tenant, priority,
                      triage, idempotency_key -> {"task": {...}}
  PATCH /tasks/<id>   status, assignee and/or priority -> {"task": {...}}

Nobody runs a person's task, so there is no running column. After every
change the database is copied to SNAPSHOT (SQLite's backup API, then an
atomic rename), which the pod's backup sidecar syncs to S3.
"""
import json
import os
import re
import secrets
import sqlite3
import threading
import time

# Scheduled joins with times (phase 4); until then a person's task can't be
# parked there, as on an agent's board without a time.
COLUMNS = ["triage", "todo", "ready", "blocked", "review", "done"]
STATUSES = set(COLUMNS) | {"archived"}
CREATE_FIELDS = {
    "title", "body", "assignee", "tenant", "priority", "triage",
    "idempotency_key", "max_runtime_seconds", "skills",
}
PATCH_FIELDS = {"status", "assignee", "priority"}
TASK_PATH = re.compile(r"^/tasks/([A-Za-z0-9_.:-]{1,128})$")
ASSIGNEE = re.compile(r"^(|[a-z0-9][a-z0-9._-]{0,63})$")
MAX_TITLE = 300
MAX_TEXT = 64 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    board           TEXT NOT NULL,
    title           TEXT NOT NULL,
    body            TEXT,
    status          TEXT NOT NULL,
    assignee        TEXT,
    tenant          TEXT,
    priority        INTEGER NOT NULL DEFAULT 0,
    created_by      TEXT,
    created_at      INTEGER NOT NULL,
    started_at      INTEGER,
    completed_at    INTEGER,
    updated_at      INTEGER NOT NULL,
    idempotency_key TEXT
);
CREATE INDEX IF NOT EXISTS tasks_board ON tasks (board, status);
CREATE UNIQUE INDEX IF NOT EXISTS tasks_key ON tasks (board, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
"""


class Store:
    def __init__(self, path, snapshot=None):
        self.path, self.snapshot = path, snapshot
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    # --- reading ---

    def boards(self):
        """Every person with a board (a task, archived ones too)."""
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT DISTINCT board FROM tasks ORDER BY board")]

    def task(self, board, task_id):
        with self.lock:
            row = self.db.execute("SELECT * FROM tasks WHERE board = ? AND id = ?", (board, task_id)).fetchone()
        return card(row) if row else None

    def board(self, board):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM tasks WHERE board = ? AND status != 'archived' "
                "ORDER BY priority DESC, created_at", (board,)).fetchall()
        tasks = [card(r) for r in rows]
        return {"columns": [{"name": c, "tasks": [t for t in tasks if t["status"] == c]} for c in COLUMNS]}

    # --- writing ---

    def create(self, board, body, created_by=None, created_at=None):
        now = int(time.time())
        key = body.get("idempotency_key") or None
        with self.lock:
            if key:
                row = self.db.execute(
                    "SELECT * FROM tasks WHERE board = ? AND idempotency_key = ?", (board, key)).fetchone()
                if row:
                    return card(row)
            task_id = "p_" + secrets.token_hex(4)
            status = body.get("status") or ("triage" if body.get("triage") else "ready")
            self.db.execute(
                "INSERT INTO tasks (id, board, title, body, status, assignee, tenant, priority, created_by,"
                " created_at, started_at, completed_at, updated_at, idempotency_key)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, board, body["title"].strip(), body.get("body") or None, status,
                 body.get("assignee") or board, body.get("tenant") or None, int(body.get("priority") or 0),
                 created_by, int(created_at or now), now if status == "ready" else None,
                 now if status == "done" else None, now, key))
            row = self.db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        self.save()
        return card(row)

    def patch(self, board, task_id, change):
        now = int(time.time())
        with self.lock:
            row = self.db.execute("SELECT * FROM tasks WHERE board = ? AND id = ?", (board, task_id)).fetchone()
            if not row:
                return None
            sets, args = ["updated_at = ?"], [now]
            if "status" in change:
                sets.append("status = ?")
                args.append(change["status"])
                if change["status"] == "ready" and not row["started_at"]:
                    sets.append("started_at = ?")
                    args.append(now)
                if change["status"] == "done":
                    sets.append("completed_at = ?")
                    args.append(now)
                elif row["status"] == "done":
                    sets.append("completed_at = NULL")
            if "assignee" in change:
                sets.append("assignee = ?")
                args.append(change["assignee"] or board)
            if "priority" in change:
                sets.append("priority = ?")
                args.append(change["priority"])
            self.db.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", (*args, task_id))
            row = self.db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        self.save()
        return card(row)

    def save(self):
        """Copy the database to the snapshot the backup sidecar uploads."""
        if not self.snapshot:
            return
        os.makedirs(os.path.dirname(self.snapshot), exist_ok=True)
        tmp = self.snapshot + ".tmp"
        with self.lock:
            out = sqlite3.connect(tmp)
            try:
                self.db.backup(out)
            finally:
                out.close()
        os.replace(tmp, self.snapshot)

    # --- the intake-shaped API ---

    def handle(self, board, method, path, body=None, created_by=None):
        """(status, payload) for one intake-shaped request on a board."""
        path = path.split("?", 1)[0]
        if method == "GET" and path == "/board":
            return 200, self.board(board)
        match = TASK_PATH.match(path)
        if method == "GET" and match:
            task = self.task(board, match.group(1))
            return (200, {"task": task}) if task else (404, {"error": "no such task"})
        if method == "POST" and path == "/tasks":
            error = check_create(body)
            if error:
                return 400, {"error": error}
            return 200, {"task": self.create(board, body, created_by=created_by)}
        if method == "PATCH" and match:
            error = check_patch(body)
            if error:
                return 400, {"error": error}
            task = self.patch(board, match.group(1), body)
            return (200, {"task": task}) if task else (404, {"error": "no such task"})
        return 404, {"error": "not found"}


def card(row):
    task = dict(row)
    task.pop("idempotency_key", None)
    task.pop("updated_at", None)
    task.update({"latest_summary": None, "comment_count": 0, "progress": None, "warnings": None})
    return task


def check_create(body):
    if not isinstance(body, dict):
        return "body must be a JSON object"
    unknown = sorted(set(body) - CREATE_FIELDS)
    if unknown:
        return f"fields not allowed: {', '.join(unknown)}"
    title = body.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        return f"a title of 1..{MAX_TITLE} characters is required"
    for key in ("body", "tenant", "idempotency_key"):
        if key in body and body[key] is not None and (not isinstance(body[key], str) or len(body[key]) > MAX_TEXT):
            return f"{key} must be text"
    if "assignee" in body and not (isinstance(body["assignee"], str) and ASSIGNEE.match(body["assignee"])):
        return "assignee must be a lowercase username or profile"
    if "priority" in body and not (isinstance(body["priority"], int) and not isinstance(body["priority"], bool)
                                   and -1000 <= body["priority"] <= 1000):
        return "priority must be a whole number"
    if "triage" in body and not isinstance(body["triage"], bool):
        return "triage must be true or false"
    return None


def check_patch(body):
    if not isinstance(body, dict) or not body or set(body) - PATCH_FIELDS:
        return f"only {', '.join(sorted(PATCH_FIELDS))} may change"
    if "status" in body and body["status"] not in STATUSES:
        return f"status must be one of {', '.join(sorted(STATUSES))}"
    if "assignee" in body and not (isinstance(body["assignee"], str) and ASSIGNEE.match(body["assignee"])):
        return "assignee must be a lowercase username or profile, or empty"
    if "priority" in body and not (isinstance(body["priority"], int) and not isinstance(body["priority"], bool)
                                   and -1000 <= body["priority"] <= 1000):
        return "priority must be a whole number"
    return None


def dumps(payload):
    return json.dumps(payload).encode()
