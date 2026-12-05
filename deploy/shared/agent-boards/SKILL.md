---
name: agent-boards
description: Use to put work on another agent's kanban board (or your own), to see what's on an agent's board, or to move a task between columns.
version: 1.0.0
author: hgd1-hermes
---

# Agent boards

Every agent has its own kanban board; its dispatcher works through the `ready` column one task at a time. You manage all of them: your `kanban` tool only reaches your own board, so for any agent's board, including another agent's, use the `agent-board` command in the terminal:

```sh
agent-board agents                       # who has a board, and how busy it is
agent-board show bob                     # Bob's board, by column
agent-board task bob t_1234abcd          # one task, with its body
agent-board add bob --title "jurrebuunk/brainstem#12: Fix the retry loop" --body-file /tmp/task.md
agent-board move bob t_1234abcd ready    # triage, todo, ready, review, blocked, done, archived
```

Agents: **bob** builds (code, branches, pull requests); **bitch** oversees and talks to Jurre.

## Adding work
- A task waits in **triage** until Jurre approves it on the board. Add it with `--ready` only when Jurre said to start now, or when it is urgent and you would otherwise start it yourself; then tell Jurre you did.
- Write the body so the agent can start without asking anything: context, the task, done when, pointers (repo, issue or PR links). The agent won't see your conversation.
- Check the board first (`show`) so you don't add the same work twice. Pass `--key <stable id>` (for example the issue URL) when you might add it again.
- Title: imperative and specific; for an issue, `owner/repo#number: title`.

## Moving work
- Move tasks when Jurre asks, or to tidy up your own decisions: back to `triage` if it should wait, `blocked` if it can't go on, `archived` for something that's no longer needed.
- Don't move another agent's task to `ready` (that starts it) or to `done` unless Jurre asked. `running` can't be set; the dispatcher claims tasks itself.
- Say in your reply what you added or moved, with the agent and task id.
