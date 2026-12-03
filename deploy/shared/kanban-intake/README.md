# Kanban intake

Lets authorized apps put tasks on an agent's kanban board without the
management token.

**Why:** Hermes serves the board's REST API (`/api/plugins/kanban/...`) only on
the native management port 9119, behind `HERMES_DASHBOARD_SESSION_TOKEN`. That
token controls the whole agent, so apps never get it, and the ingress policy
doesn't admit apps to 9119. The API server on 8642 has no kanban routes
(Hermes v0.23.5).

**What:** a native sidecar on port 8650 with its own token
(`KANBAN_INTAKE_TOKEN`), plus a read-only token (`KANBAN_READ_TOKEN`) for
the kanban board (`../../board`). It allows three operations and calls 9119 on loopback
with the management token, which never leaves the pod:

| Request | Forwards to |
|---|---|
| `POST /tasks` | `POST /api/plugins/kanban/tasks`, fields `title` (required), `body`, `assignee`, `tenant`, `priority`, `triage`, `idempotency_key`, `max_runtime_seconds`, `skills` only |
| `GET /tasks/<id>` | `GET /api/plugins/kanban/tasks/<id>` (intake or read token) |
| `GET /board` | `GET /api/plugins/kanban/board`, the active board (intake or read token) |
| `GET /healthz` | nothing; no auth |

- **Assignee:** tasks without an `assignee` get `KANBAN_DEFAULT_ASSIGNEE`, the agent's own profile `default`, so the board's dispatcher picks them up.
- **Retries:** `idempotency_key` makes a retried create return the existing task.
- **Refused:** everything else (edit, delete, runs, terminate, config) gets 404 or 405.

**Per agent:** the token is the optional Secret `hermes-kanban-intake` (key
`KANBAN_INTAKE_TOKEN`) in the agent's namespace, e.g. `deploy/bitch/kanban-intake.sops.yaml`.
Without it the sidecar runs but refuses creates (503).

**Read token:** one for all agents, Secret `hermes-kanban-read` from
`../kanban-read.sops.yaml`; `deploy/board/secrets.sops.yaml` holds the same
value. It can only read (`GET /board`, `GET /tasks/<id>`), and only the board's
pod is admitted with it by the ingress policy.

Callers authenticate with `Authorization: Bearer <KANBAN_INTAKE_TOKEN>`:

```sh
curl -X POST http://hermes.hermes-bitch.svc.cluster.local:8650/tasks \
  -H "Authorization: Bearer $KANBAN_INTAKE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"title": "Look into the failed backup", "body": "...", "tenant": "brainstem", "idempotency_key": "..."}'
```
