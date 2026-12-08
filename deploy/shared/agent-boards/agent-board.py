#!/usr/bin/env python3
"""agent-board: every agent's and person's kanban board (component deploy/shared/agent-boards).

Talks to each agent's kanban intake (port 8650), and to people's boards on
the kanban board (hermes-board, port 8651), with the shared peer token
(KANBAN_PEER_TOKEN). A person's board answers the same requests as an
agent's, so <agent> below can also be a person's username (jurre). It can
read boards, add tasks and move them between columns, and set who a task is
for and its priority; it can't edit or delete them.

  agent-board agents                          the agents and people, and whether their board answers
  agent-board show <agent>                    the agent's board, by column
  agent-board task <agent> <id>               one task, with its body
  agent-board add <agent> --title T [--body B | --body-file F] [--ready] [--priority N]
                                              add a task; it waits in triage for Jurre
                                              unless --ready (only when Jurre said so)
  agent-board move <agent> <id> <status>      triage, todo, ready, review, blocked, done, archived
  agent-board priority <agent> <id> <n>       0 (none) .. 3 (urgent)
  agent-board assign <agent> <id> <who>       another agent or a person (username); another
                                              board gets a copy, the original is archived
  agent-board schedule <agent> <id> --at "YYYY-MM-DD HH:MM" [--minutes N]
  agent-board schedule <agent> <id> --due YYYY-MM-DD[ HH:MM]
  agent-board schedule <agent> <id> --clear   start at (parks it until then), due by, or no time
  agent-board week [<who>] [--days N]         what has a time, from today (local time)

Times are local (AGENT_BOARD_TZ, default Europe/Amsterdam). assign, schedule
and week go through the kanban board (it keeps the times), on the same port
as people's boards.
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import urllib.error
import urllib.request

AGENTS = os.environ.get("AGENT_BOARD_AGENTS", "bitch bob").split()
URL = os.environ.get("AGENT_BOARD_URL", "http://hermes.hermes-{agent}.svc.cluster.local:8650")
# People's boards on the kanban board: /people/<username>/board, /tasks, ...
PEOPLE_URL = os.environ.get("AGENT_BOARD_PEOPLE_URL", "http://kanban-board.hermes-board.svc.cluster.local:8651")
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
TZ = ZoneInfo(os.environ.get("AGENT_BOARD_TZ", "Europe/Amsterdam"))
MOVE_TO = ["triage", "todo", "ready", "review", "blocked", "done", "archived"]
TOKEN = os.environ.get("KANBAN_PEER_TOKEN", "")
ME = os.environ.get("POD_NAMESPACE", "").removeprefix("hermes-") or "an agent"


def url(agent, path):
    if agent in AGENTS:
        return URL.format(agent=agent) + path
    if USERNAME.match(agent):
        return f"{PEOPLE_URL}/people/{agent}{path}"
    sys.exit(f"unknown board {agent!r}: an agent ({', '.join(AGENTS)}) or a person's lowercase username")


def board_call(method, path, body=None):
    """The kanban board's own API for agents (assign, schedule, calendar)."""
    if not TOKEN:
        sys.exit("no KANBAN_PEER_TOKEN in this pod: agent boards aren't set up")
    request = urllib.request.Request(
        PEOPLE_URL + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("error")
        except ValueError:
            detail = error.reason
        sys.exit(f"kanban board: HTTP {error.code}: {detail}")
    except OSError as error:
        sys.exit(f"kanban board unreachable: {error}")


def local(text):
    """Unix seconds of a local "YYYY-MM-DD[ HH:MM]"; a date alone is the end of that day."""
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            when = datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d":
            when = when.replace(hour=23, minute=59)
        return int(when.replace(tzinfo=TZ).timestamp())
    sys.exit(f"bad time {text!r}: use YYYY-MM-DD HH:MM or YYYY-MM-DD (local time)")


def shown(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%a %d %b %H:%M")


def people():
    """Everyone with a board on the kanban board, or [] when it can't say."""
    try:
        request = urllib.request.Request(f"{PEOPLE_URL}/people", headers={"Authorization": f"Bearer {TOKEN}"})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read()).get("people", [])
    except (OSError, ValueError) as error:
        print(f"people's boards: unreachable: {error}")
        return []


def call(agent, method, path, body=None):
    if not TOKEN:
        sys.exit("no KANBAN_PEER_TOKEN in this pod: agent boards aren't set up")
    request = urllib.request.Request(
        url(agent, path),
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read())
            detail = detail.get("detail") or detail.get("error") or detail
        except ValueError:
            detail = error.reason
        sys.exit(f"{agent}: HTTP {error.code}: {detail}")
    except OSError as error:
        sys.exit(f"{agent}: board unreachable: {error}")


def line(task):
    extra = [f"p{task['priority']}"] if task.get("priority") else []
    if task.get("tenant"):
        extra.append(task["tenant"])
    return f"  {task['id']}  {task.get('title', '')}" + (f"  ({', '.join(extra)})" if extra else "")


def main():
    parser = argparse.ArgumentParser(prog="agent-board", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("agents")
    show = sub.add_parser("show")
    show.add_argument("agent")
    task = sub.add_parser("task")
    task.add_argument("agent")
    task.add_argument("id")
    add = sub.add_parser("add")
    add.add_argument("agent")
    add.add_argument("--title", required=True)
    text = add.add_mutually_exclusive_group()
    text.add_argument("--body", default="")
    text.add_argument("--body-file")
    add.add_argument("--ready", action="store_true", help="start without Jurre's approval")
    add.add_argument("--priority", type=int)
    add.add_argument("--key", help="idempotency key: the same key returns the existing task")
    move = sub.add_parser("move")
    move.add_argument("agent")
    move.add_argument("id")
    move.add_argument("status", choices=MOVE_TO)
    prio = sub.add_parser("priority")
    prio.add_argument("agent")
    prio.add_argument("id")
    prio.add_argument("priority", type=int, choices=range(0, 4))
    assign = sub.add_parser("assign")
    assign.add_argument("agent")
    assign.add_argument("id")
    assign.add_argument("who")
    sched = sub.add_parser("schedule")
    sched.add_argument("agent")
    sched.add_argument("id")
    when = sched.add_mutually_exclusive_group(required=True)
    when.add_argument("--at", help='start at "YYYY-MM-DD HH:MM" (local)')
    when.add_argument("--due", help="due by YYYY-MM-DD[ HH:MM] (local)")
    when.add_argument("--clear", action="store_true", help="no time")
    sched.add_argument("--minutes", type=int, default=60, help="how long, for --at (default 60)")
    week = sub.add_parser("week")
    week.add_argument("who", nargs="?")
    week.add_argument("--days", type=int, default=7)
    args = parser.parse_args()

    if args.command == "agents":
        for agent in AGENTS + people():
            try:
                board = call(agent, "GET", "/board")
                open_tasks = sum(len(c.get("tasks", [])) for c in board.get("columns", []) if c["name"] != "done")
                kind = "agent" if agent in AGENTS else "person"
                print(f"{agent} ({kind}): {open_tasks} open tasks" + ("  (you)" if agent == ME else ""))
            except SystemExit as error:
                print(error)
    elif args.command == "show":
        board = call(args.agent, "GET", "/board")
        for column in board.get("columns", []):
            tasks = column.get("tasks", [])
            if tasks:
                print(f"{column['name']} ({len(tasks)})")
                print("\n".join(line(t) for t in tasks))
        if not any(c.get("tasks") for c in board.get("columns", [])):
            print(f"{args.agent}'s board is empty")
    elif args.command == "task":
        print(json.dumps(call(args.agent, "GET", f"/tasks/{args.id}").get("task", {}), indent=2))
    elif args.command == "add":
        body = open(args.body_file).read() if args.body_file else args.body
        note = f"Added by {ME}." if args.agent != ME else ""
        payload = {
            "title": args.title,
            "body": "\n\n".join(part for part in (body.strip(), note) if part),
            "triage": not args.ready,
        }
        if args.priority is not None:
            payload["priority"] = args.priority
        if args.key:
            payload["idempotency_key"] = args.key
        created = call(args.agent, "POST", "/tasks", payload).get("task", {})
        print(f"added {created.get('id')} to {args.agent}'s board in {created.get('status', 'triage' if not args.ready else 'ready')}")
    elif args.command == "move":
        moved = call(args.agent, "PATCH", f"/tasks/{args.id}", {"status": args.status}).get("task", {})
        print(f"moved {args.id} on {args.agent}'s board to {moved.get('status', args.status)}")
    elif args.command == "assign":
        kind = "agent" if args.who in AGENTS else "person"
        if kind == "person" and not USERNAME.match(args.who):
            sys.exit(f"{args.who!r} is neither an agent ({', '.join(AGENTS)}) nor a lowercase username")
        result = board_call("POST", f"/assign/{args.agent}/{args.id}", {"assignee": {"kind": kind, "name": args.who}})
        task = result.get("task") or {}
        if result.get("agent") != args.agent:
            print(f"moved {args.id} from {args.agent}'s board to {result.get('agent')}'s as {task.get('id')}"
                  + (f" ({result['warning']})" if result.get("warning") else ""))
        else:
            print(f"assigned {args.id} on {args.agent}'s board to {args.who}")
    elif args.command == "schedule":
        if args.clear:
            board_call("DELETE", f"/schedule/{args.agent}/{args.id}")
            print(f"{args.id} on {args.agent}'s board has no time now")
        else:
            kind, start = ("at", local(args.at)) if args.at else ("due", local(args.due))
            body = {"kind": kind, "start": start}
            if kind == "at":
                body["end"] = start + max(1, args.minutes) * 60
            board_call("PUT", f"/schedule/{args.agent}/{args.id}", body)
            print(f"{args.id} on {args.agent}'s board: " + (f"starts {shown(start)}" if kind == "at" else f"due {shown(start)}"))
    elif args.command == "week":
        start = int(datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        end = start + max(1, min(args.days, 62)) * 86400
        items = board_call("GET", f"/calendar?from={start}&to={end}").get("items", [])
        items = [i for i in items if i.get("type") in ("task", "job")
                 and (not args.who or args.who in (i.get("person"), i.get("board")))]
        if not items:
            print("nothing with a time" + (f" for {args.who}" if args.who else ""))
        for i in sorted(items, key=lambda i: i["start"]):
            what = "due" if i.get("kind") == "due" else ("job" if i["type"] == "job" else "at")
            who = i.get("person") or i.get("board")
            ident = f"  {i.get('board')}/{i.get('id')}" if i["type"] == "task" else ""
            print(f"{shown(i['start'])}  {what:3}  {who}: {i.get('title') or i.get('name', '')}{ident}")
    elif args.command == "priority":
        call(args.agent, "PATCH", f"/tasks/{args.id}", {"priority": args.priority})
        print(f"set {args.id} on {args.agent}'s board to priority {args.priority}")


if __name__ == "__main__":
    main()
