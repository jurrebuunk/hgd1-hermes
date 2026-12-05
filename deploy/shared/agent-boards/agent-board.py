#!/usr/bin/env python3
"""agent-board: every agent's kanban board (component deploy/shared/agent-boards).

Talks to each agent's kanban intake (port 8650) with the shared peer token
(KANBAN_PEER_TOKEN). It can read boards, add tasks and move them between
columns; it can't edit or delete them.

  agent-board agents                          the agents and whether their board answers
  agent-board show <agent>                    the agent's board, by column
  agent-board task <agent> <id>               one task, with its body
  agent-board add <agent> --title T [--body B | --body-file F] [--ready] [--priority N]
                                              add a task; it waits in triage for Jurre
                                              unless --ready (only when Jurre said so)
  agent-board move <agent> <id> <status>      triage, todo, ready, review, blocked, done, archived
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

AGENTS = os.environ.get("AGENT_BOARD_AGENTS", "bitch bob").split()
URL = os.environ.get("AGENT_BOARD_URL", "http://hermes.hermes-{agent}.svc.cluster.local:8650")
MOVE_TO = ["triage", "todo", "ready", "review", "blocked", "done", "archived"]
TOKEN = os.environ.get("KANBAN_PEER_TOKEN", "")
ME = os.environ.get("POD_NAMESPACE", "").removeprefix("hermes-") or "an agent"


def url(agent, path):
    if agent not in AGENTS:
        sys.exit(f"unknown agent {agent!r}; agents: {', '.join(AGENTS)}")
    return URL.format(agent=agent) + path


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
    args = parser.parse_args()

    if args.command == "agents":
        for agent in AGENTS:
            try:
                board = call(agent, "GET", "/board")
                open_tasks = sum(len(c.get("tasks", [])) for c in board.get("columns", []) if c["name"] != "done")
                print(f"{agent}: {open_tasks} open tasks" + ("  (you)" if agent == ME else ""))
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


if __name__ == "__main__":
    main()
