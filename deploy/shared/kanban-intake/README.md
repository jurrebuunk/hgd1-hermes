# Kanban intake

Lets authorized apps put tasks on an agent's kanban board without the
management token.

**Why:** Hermes serves the board's REST API (`/api/plugins/kanban/...`) only on
the native management port 9119, behind `HERMES_DASHBOARD_SESSION_TOKEN`. That
token controls the whole agent, so apps never get it, and the ingress policy
doesn't admit apps to 9119. The API server on 8642 has no kanban routes
(Hermes v0.23.5).

**What:** a native sidecar on port 8650 with its own token
(`KANBAN_INTAKE_TOKEN`), plus a read-only token (`KANBAN_READ_TOKEN`) and a
move token (`KANBAN_MOVE_TOKEN`) for the kanban board (`../../board`). It allows four operations and calls 9119 on loopback
with the management token, which never leaves the pod:

| Request | Forwards to |
|---|---|
| `POST /tasks` | `POST /api/plugins/kanban/tasks`, fields `title` (required), `body`, `assignee`, `tenant`, `priority`, `triage`, `idempotency_key`, `max_runtime_seconds`, `skills` only |
| `PATCH /tasks/<id>` | `PATCH /api/plugins/kanban/tasks/<id>` with `{"status": ...}` only: triage, todo, ready, review, blocked, done or archived (move token) |
| `GET /tasks/<id>` | `GET /api/plugins/kanban/tasks/<id>` (intake or read token) |
| `GET /board` | `GET /api/plugins/kanban/board`, the active board (intake or read token) |
| `GET /healthz` | nothing; no auth |

- **Assignee:** tasks without an `assignee` get `KANBAN_DEFAULT_ASSIGNEE`, the agent's own profile `default`, so the board's dispatcher picks them up.
- **Retries:** `idempotency_key` makes a retried create return the existing task.
- **Refused:** everything else (edits other than status, delete, runs, terminate, config) gets 400, 404 or 405.

**Per agent:** the token is the optional Secret `hermes-kanban-intake` (key
`KANBAN_INTAKE_TOKEN`) in the agent's namespace, e.g. `deploy/bitch/kanban-intake.sops.yaml`.
Without it the sidecar runs but refuses creates (503).

**Read token:** one for all agents, Secret `hermes-kanban-read` from
`../kanban-read.sops.yaml`; `deploy/board/secrets.sops.yaml` holds the same
value. It can only read (`GET /board`, `GET /tasks/<id>`), and only the board's
pod is admitted with it by the ingress policy.

Apps authenticate with `Authorization: Bearer <KANBAN_INTAKE_TOKEN>`:

```sh
curl -X POST http://hermes.hermes-bitch.svc.cluster.local:8650/tasks \
  -H "Authorization: Bearer $KANBAN_INTAKE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"title": "Look into the failed backup", "body": "...", "tenant": "brainstem", "idempotency_key": "..."}'
```

**Move token:** one for all agents, Secret `hermes-kanban-move` from
`../kanban-move.sops.yaml`; `deploy/board/kanban-move.sops.yaml` holds the same
value. It can only change a task's status, not running (the dispatcher claims)
or scheduled.

**Peer token:** one for all agents, Secret `hermes-kanban-peer` from
`../kanban-peer.sops.yaml`. Every intake accepts it, but only agents with the
`../agent-boards` component (bitch) have it in their Hermes container: they
read, add and move tasks on every agent's board with the `agent-board`
command. It allows the same operations as the intake, read and move tokens
together, nothing more. The ingress policy admits only those agents' pods
(label `hermes.buunk.org/board-manager`) to 8650, and only they may reach 8650
of other agents.
