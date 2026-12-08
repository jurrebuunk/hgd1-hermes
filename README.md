# Hermes on hgd1

Plain Kustomize: **one shared component, one small folder per agent**.
No scripts, operator, Makefile, generators beyond Kustomize, or custom runtime.

```text
flux.yaml                       # copy to hgd1-k8s/apps/hermes.yaml
.sops.yaml                      # cluster + personal encryption recipients
deploy/
  kustomization.yaml            # list of deployed agents
  bifrost-access.yaml           # agents may call Bifrost's inference proxy
  shared/                       # reusable Kustomize component
    kustomization.yaml
    deployment.yaml             # Hermes + S3 restore/backup of its home + Nix
    nix/wrapper                 # nix* wrappers that garbage-collect over budget
    HERMES.md                   # environment notes every agent loads (Nix, home)
    mcp-schema-fix/             # TEMPORARY MCP proxy sidecar; see its README.md
    kanban-intake/              # sidecar: apps add kanban tasks (README.md there)
    skills/<name>/SKILL.md      # shared skills, read-only in every agent as category hgd1
    s3-credentials.sops.yaml    # S3 user hermes, bucket hermes-state
    service.yaml
    ingress-policy.yaml         # who may call the agent APIs
    egress-policy.yaml          # agent may call DNS, Bifrost, the internet (+ S3 for backups)
  bitch/                        # only this agent's settings
    kustomization.yaml
    namespace.yaml
    config.yaml
    SOUL.md
    credentials.sops.yaml       # Bifrost key + agent API/A2A tokens
    kanban-intake.sops.yaml     # token for the kanban intake (optional per agent)
  bob/                          # coding agent, same layout as bitch/, plus:
    git-ssh.sops.yaml           # SSH key on Jurre's GitHub account; commits as Bob <bob@buunk.org>
  board/                        # kanban board of all agents (kanban.buunk.org)
board/                          # the board's image: board.py + web/ (React, @flatwork-ui/react)
dav/                            # CalDAV for phones: Radicale with plugins that use the board
docs/board-v2.md                # plan: people, calendar, sessions, CalDAV (board v2)
```

## Change an agent

Edit its `config.yaml` (model, tools, MCP, settings) and `SOUL.md` (personality).
They become a ConfigMap; content changes automatically roll that agent's pod.
Hermes reads config through its read-only managed scope and SOUL from its home.
For a per-agent resource/image/env override, add a normal Kustomize `patches`
entry in that agent's `kustomization.yaml`; don't copy the Deployment.

## Add another agent

Copy **only** `deploy/bitch/` to, for example, `deploy/researcher/`.
Change the namespace in its `namespace.yaml` and `kustomization.yaml` to
`hermes-researcher`, edit its config/personality, and add `researcher` to
`deploy/kustomization.yaml` and to `AGENTS` in `deploy/board/deployment.yaml`.
Create fresh credentials; never copy another agent's encrypted Secret. That's
it: all workload/network YAML stays shared.

Each agent has its own namespace, pod, runtime state, ConfigMap and Secret.
The Service/Deployment are named `hermes` inside each namespace. Agent names
and A2A URLs derive from the namespace, not hardcoded agent settings.

## Kanban board

<https://kanban.buunk.org> over WARP, Keycloak `/admins` only: one board with
every agent's tasks, each card showing which agent it belongs to. Drag a card
to another column (or use Move in its dialog) to move it, e.g. from triage to
ready so the agent starts on it. **Remove from board** in a card's dialog
(after a confirmation) archives the task on its agent's board: Hermes keeps it,
but its board, and so this one, leaves archived tasks out (`hermes kanban list
--archived` on the agent still lists them). **People and agents:** a task is for an agent or a person. Each person has
their own board, kept by the board itself in SQLite (`board/people.py`):
restored from and backed up to `s3://hermes-state/hermes-board/people.db` by
the pod's restore and backup containers, like an agent's home. A person's
board answers the same requests as an agent's kanban intake, so bitch manages
it with `agent-board` like bob's (`agent-board show jurre`), on the board's
peer port 8651 with the shared peer token (only pods with the
`hermes.buunk.org/board-manager` label get in). There is no list of people in
Git: a board exists once someone has a task, and **New task** or a card's
Assignee takes any username. Changing the assignee to another board copies
the task there and archives the original. Round avatars are people, square
ones agents. **Times:** a task can have one, set under **When** in its panel
or in New task: **start at** (it waits in the Scheduled column, and the board
moves it to Ready at that time, so an agent starts on it then) or **due by**
(only on the calendar; the task stays where it is). Hermes stores no times,
so the board keeps them in the same SQLite file as people's boards (table
`schedule`, backed up with it); a ticker thread checks every 30 seconds and
drops the times of archived tasks. Moving a waiting task by hand drops its
start time. **Calendar** (`#/calendar`) shows the week (06–22, with an
all-day row for due dates and anything outside those hours): start times, due
dates, the agents' cron jobs (read from each intake's `GET /jobs`, expanded
by the board's own small cron parser) and task runs; layers switch people,
agents and recurring jobs on and off, and your tasks without a time can be
dragged onto the week. Phones get a week strip and the day as a list.
bitch plans and tracks people's tasks with `agent-board schedule`, `assign`
and `week`. **Phones** (`#/phone`, in the account menu): CalDAV for Calendar and
Reminders, at `kanban.buunk.org/dav` (over WARP, like the board; the ingress
sends `/dav` and `/.well-known/caldav` to Radicale, not OAuth2 Proxy). Radicale (`dav/`, image `ghcr.io/jurrebuunk/hgd1-hermes-dav`) keeps
nothing: its plugins ask the board, on loopback (`board/dav.py`,
`DAV_LISTEN_PORT`), for the lists (your board, each colleague's, each agent's, and each agent's
read-only routines; each its own colour, and a colour or name changed on the
phone is kept per person) and the tasks as iCalendar, and turn what the phone changes
into the board's own operations. A person logs in with an app password made
on that page (PBKDF2-hashed in the people database, revocable); "Download
profile" gives an iPhone configuration profile with one. No alarms are sent.
**Sessions** (`#/sessions`) lists
every agent's sessions, metadata only, and which ones it is working in now
(active in the last 90 s, or a running board task's worker); "Show older"
pages back 50 at a time. The page asks `GET /api/sessions` every 30 seconds,
which reads each agent's `/sessions` and `/workers` from its intake. Tests: `npm test` in `board/web` and
`python3 board/test_board.py`; the image build and CI run both.
`deploy/board/` (namespace `hermes-board`) is OAuth2 Proxy in front of the
board on loopback: image `ghcr.io/jurrebuunk/hgd1-hermes-board`, built from
`board/` (`board.py` and a React page with `@flatwork-ui/react` in `board/web`)
by `.github/workflows/board-image.yml`. Bump `board/VERSION` with every change
there, then point `deploy/board/deployment.yaml` at the new tag and digest. Every 15 seconds the page asks the board,
which reads `GET /board` from each agent in `AGENTS` through its kanban intake
sidecar (port 8650) with the shared read-only token `KANBAN_READ_TOKEN`, and
moves cards with the shared `KANBAN_MOVE_TOKEN` (status only). Triage cards wait
for that move: `kanban.auto_decompose` is off in the agents' config. The
management token never leaves the agents. The Keycloak client `hermes-board`,
the CoreDNS name and the route list live in hgd1-k8s; the private hostname
route `kanban.buunk.org` is on tunnel `hgd1-internal` in Cloudflare Zero Trust.

## How other systems use Bitch

**No public route, ingress controller or end-user UI.** These are private
cluster addresses; they do not resolve from an ordinary laptop or the internet.

| Interface | Bitch agent address | Intended caller |
|---|---|---|
| OpenAI-compatible agent API | `http://hermes.hermes-bitch.svc.cluster.local:8642/v1` | services, applications, OpenAI SDKs |
| A2A | `http://hermes.hermes-bitch.svc.cluster.local:9900` | other agents and task orchestrators |
| Kanban intake | `http://hermes.hermes-bitch.svc.cluster.local:8650` | apps adding tasks to the board ([kanban-intake](deploy/shared/kanban-intake/README.md)) |
| Native management | port 9119, through port-forward | Jurre's Hermes Desktop client |

These interfaces run **the full agent**, including its server-side tools, not
just a raw model. Tools execute in Bitch's pod, not on the caller's machine.
Only trusted systems should have these credentials.

### 1. Authorize a calling app

In the calling app's own manifests, add the label to its existing **Namespace**:

```yaml
metadata:
  labels:
    hermes.buunk.org/client: "true"
```

Also add it to the **Deployment's pod template**, not just Deployment metadata:

```yaml
spec:
  template:
    metadata:
      labels:
        hermes.buunk.org/client: "true"
```

Both labels are required. Commit those changes through that app's normal
GitOps workflow. Its own egress policy must permit DNS and connections to
`hermes-bitch` pods on TCP 8642 and/or 9900. Labels grant network access to the
agent APIs, **not** management port 9119, and do not replace token authentication.
The current label rule admits callers to all similarly configured Hermes agents;
credentials remain separate for each agent. Narrow the policy if a caller should
have network access to just one agent.

Put the required client token in a SOPS-encrypted Secret **in the calling app's
namespace**. Kubernetes Secret references cannot cross namespaces. Give the app
only its agent-API or A2A token, never Bitch's Bifrost key or native management token.

### 2. OpenAI-compatible apps and SDKs

Configure the calling app with:

```text
OPENAI_BASE_URL=http://hermes.hermes-bitch.svc.cluster.local:8642/v1
OPENAI_API_KEY=<Bitch's API_SERVER_KEY, injected from the calling app's Secret>
model=hermes-bitch
```

`OPENAI_API_KEY` on the **caller** is the agent API token. Despite the environment
variable's name, this is not an OpenAI provider key and not Bitch's Bifrost key.

For example, inside an authorized application pod:

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="http://hermes.hermes-bitch.svc.cluster.local:8642/v1",
    api_key=os.environ["BITCH_API_TOKEN"],  # injected from this app's Secret
)
answer = client.chat.completions.create(
    model="hermes-bitch",
    messages=[{"role": "user", "content": "Describe what you can help with."}],
)
print(answer.choices[0].message.content)
```

Supported entry points include:

- `GET /v1/models`: authenticated connectivity/model-name check; no inference.
- `POST /v1/chat/completions`: familiar OpenAI messages, with optional SSE streaming.
- `POST /v1/responses`: Responses format; `previous_response_id` supports
  server-side conversation continuation.

Chat Completions callers send their conversation history on each turn. Allow
long request timeouts for tool work. All current OpenAI callers share this
agent's API token; it is not per-application authorization or untrusted-user isolation.

### 3. Other agents through A2A

Discovery card:
`GET http://hermes.hermes-bitch.svc.cluster.local:9900/.well-known/agent-card.json`.
It advertises the cluster-reachable RPC URL and auth requirements.

Send JSON-RPC to `POST http://hermes.hermes-bitch.svc.cluster.local:9900/`, with
`Content-Type: application/json` and `Authorization: Bearer <peer-token>`:

```json
{
  "jsonrpc": "2.0",
  "id": "example-request",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "replace-with-a-fresh-uuid",
      "role": "ROLE_USER",
      "parts": [{"text": "Describe what you can help with."}]
    }
  }
}
```

This is A2A v1, not the old `tasks/send` API. Check for a JSON-RPC `error` even
when HTTP is 200. A completed task has
`result.task.status.state == "TASK_STATE_COMPLETED"`; its answer is in the task
artifacts. Reuse the returned `contextId` inside a later message to continue the
conversation; use a fresh `messageId` for each new message. For task progress,
use `SendStreamingMessage` or the task methods advertised by the agent card.

Initially only peer `jurre` is trusted. The Secret stores
`A2A_PEER_TOKENS=jurre:<token>`; the caller sends **only `<token>`**, without
`jurre:`. For separate app identities, extend that value with comma-separated
`name:token` entries and extend `A2A_TRUSTED_PEERS` through an agent-specific
workload patch. Do not share the management or OpenAI API token as an A2A token.

Inbound A2A works independently of outbound delegation. Bitch currently has no
configured peers and may initiate connections to DNS, Bifrost, S3 and the
internet, but not to other cluster workloads or the site. To let it call another
agent, configure that peer in `config.yaml` and add the necessary outbound
NetworkPolicy grant (and the destination's inbound grant). Webhooks on the
internet need nothing extra; cluster-internal callbacks need an explicit grant. Replies on existing inbound
connections do not need an extra egress rule.

### 4. Native client and local development

```sh
kubectl --kubeconfig ~/.kube/hgd1.yaml -n hermes-bitch \
  port-forward svc/hermes 9119:9119
```

In Hermes Desktop, add a **Remote gateway** at `http://127.0.0.1:9119`, using
`HERMES_DASHBOARD_SESSION_TOKEN` as the Session token. Do not append `/v1`.
The token's historical name does not mean a browser dashboard is enabled.
No Telegram/Discord/etc. is needed. The image's own s6 supervises the gateway;
`hermes serve` provides the headless native backend. Browser UIs stay off.

For OpenAI/A2A testing from your laptop, forward their ports as well:

```sh
kubectl --kubeconfig ~/.kube/hgd1.yaml -n hermes-bitch \
  port-forward svc/hermes 8642:8642 9900:9900
```

Use `http://127.0.0.1:8642/v1` or `http://127.0.0.1:9900` and the respective
client credential. The A2A card still advertises the canonical cluster URL;
for this local test, POST directly to the forwarded RPC endpoint rather than
following that cluster-only URL. Port-forwarding is an administrator's access
path, not a public endpoint or a way to grant other applications access.

## Credentials and deployment

Bitch has its credentials. For a new agent, create a SOPS-encrypted `credentials.sops.yaml` in the
agent folder and uncomment its resource entry. Secret name: `hermes-credentials`,
namespace: that agent's namespace. Its `stringData` keys are:

- `OPENAI_API_KEY`: that agent's Bifrost virtual key (`sk-bf-...`).
- `API_SERVER_KEY`: a separate OpenAI agent-API token.
- `HERMES_DASHBOARD_SESSION_TOKEN`: a separate native management token.
- `A2A_PEER_TOKENS`: `jurre:<separate-random-token>`.

Select an enabled Bifrost model in `config.yaml` (Bitch: `subscriptions/gpt-6.2-astra`).
There are no dummy credentials. Missing Secret = pod cannot start.

Deployment follows hgd1's [app procedure](https://jurrebuunk.github.io/hgd1-k8s/how-to/build-an-app/):

1. Publish this repo; copy `flux.yaml` to `hgd1-k8s/apps/hermes.yaml` and register
   that file in `apps/kustomization.yaml`. Flux includes the platform's existing
   `components/`; the shared Hermes component narrows its egress default to
   DNS, Bifrost and the internet (no other cluster workloads, no site).
2. Add the encrypted credentials and select the model.
3. Remove `suspend: true` from the Flux pointer when ready. Commit/push; Flux
   applies `./deploy`. No manual `kubectl apply` or additional deployment layer.

To render locally, follow the cluster docs: copy `../hgd1-k8s/components` to
`./components` (gitignored), then `kustomize build deploy`.

## State (S3)

Hermes only stores state as local files (SQLite databases, memory, skills,
workspace, cloned repos), and the platform allows neither single-node PVCs nor
Ceph block volumes. So the home is an `emptyDir` **cache of S3**, built into the
shared Deployment, so every agent gets it with no per-agent settings:

- **`restore`** (init container, before Hermes starts): copies
  `s3://hermes-state/<namespace>/` into the empty home. Any S3 error fails the
  pod rather than starting (and later backing up) an empty agent.
- **`backup`** (sidecar): every 10 minutes, and once more after Hermes has
  stopped, snapshots the SQLite databases (`db/`) and syncs the rest of the
  home (`files/`), uploading only changes. Skipped: logs, image/audio caches,
  lock/socket/pid files and `SOUL.md` (from Git).

If the node dies, at most ~10 minutes are lost. A normal restart or rollout
loses nothing. Bucket `hermes-state` (quota 50G) belongs to S3 user `hermes`
(`labctl s3 user create hermes`, `labctl s3 bucket create hermes-state --owner hermes`).
All agents share that credential; each writes below its own namespace.

```sh
kubectl -n hermes-bitch logs deploy/hermes -c restore   # what came back
kubectl -n hermes-bitch logs deploy/hermes -c backup    # "backup ok <time>"
```

To start an agent from scratch: scale it to 0, delete its prefix in the bucket,
scale back to 1. Deleting an agent's folder does **not** delete its backup.

## Nix

Every agent has single-user Nix (flakes on) for dev shells and any package, and
`shared/HERMES.md` (loaded into every agent's context) tells it so. `SOUL.md`
stays personality only.

- `/nix` is the pod's own scratch volume (`emptyDir`, limit 10 Gi), deleted with
  the pod and **not** backed up: packages are re-fetched from cache.nixos.org when
  needed. Tool caches (`XDG_CACHE_HOME`) live in `/nix/cache`.
- `nix`, `nix-shell`, `nix-build` and `nix-env` are wrappers (`shared/nix/wrapper`)
  that collect garbage before running when the store exceeds `NIX_STORE_BUDGET_MB`
  (5120) and empty `/nix/cache` past 1 GB. They run in the agent's container, so
  GC sees what its shells use, and only when the agent uses Nix: no timer.
- No build sandbox (`sandbox = false`, unprivileged pod).
