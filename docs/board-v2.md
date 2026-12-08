# Board v2: people next to agents, calendar, sessions

Design: canvas "Agent Kanban Board" (https://claude.ai/artifact/4MqtbuxtJyPFcWu1RwEvHk),
rows "v2" (desktop: Board, Calendar, Sessions) and "v2 mobile" (Board,
Calendar, Sessions, Connect your iPhone).

## Goals

1. Assign a task to a **person** (Jurre now, colleagues later) or an **agent**
   (bitch, bob) from the board, and change it later.
2. bitch **manages people's tasks**: she sees them, plans, reschedules, closes.
3. A **calendar** of everything with a time: my tasks, scheduled agent tasks,
   agent cron jobs, due dates, and agent runs as they happen.
4. **CalDAV**: create and see tasks from the iPhone's Calendar and Reminders.
5. A **sessions page**: every session of every agent, old and current, and which
   ones the agent is working in now. Only metadata, never the contents.

## What Hermes already gives us (checked in v0.23.5 source)

| Need | Hermes | Gap |
|---|---|---|
| Person as assignee | `assignee` is free text. The dispatcher skips assignees that are not a profile (`skipped_nonspawnable`, logged once per task), so an agent never starts `jurre`'s task. | Intake only lets the board change `status`. |
| Scheduled tasks | Status `scheduled` exists (`schedule_task`: from todo/ready/running/blocked; dragging to ready calls `unblock_task`). | **No time is stored.** Nothing moves it back at a time. |
| Due dates | none | Not in Hermes. |
| Cron jobs | `GET /api/jobs` on the agent API (8642): name, schedule, `next_run_at`, last run. | Not reachable by the board. |
| Sessions | `GET /api/sessions` on 8642: id, source, title, started/ended, `last_active`, message/tool counts, tokens, cost, `parent_session_id`, plus `preview` (message text). | Not reachable by the board; needs `API_SERVER_KEY`. |
| Running work | `GET /workers/active` on 9119: open runs with task id, title, started, heartbeat. | Not exposed by the intake. |

## Decisions

**People have their own boards** (since 0.8.0; 0.7 kept them on bitch's
board). The board app keeps them in SQLite (`board/people.py`), backed up to
S3 like an agent's home, and serves them in the same shape as an agent's
kanban intake: in the board every request for a board that isn't an agent's
goes there, and bitch reaches them on port 8651 with the peer token, so
`agent-board show jurre` works like `show bob`. `board.py migrate-people
bitch` moved 0.7's people's tasks over.

**People list:** no list in Git (people stay out of Git). The board knows the
signed-in person (`/api/me`) and every non-agent assignee on the boards; New
task and the Assignee picker take any other username. Only
`PEOPLE_BOARD=bitch` is configured.

**Reassigning** on the same board (person ↔ bitch) is a `PATCH assignee`.
Across boards (anything ↔ bob) it is: create on the target board (same title,
body, priority, tag; `idempotency_key = move:<agent>/<id>`), then archive the
original. The card gets a new id; the dialog says where it came from.

**Times are kept by the board**, because Hermes has no column for them: a
`schedule` table in the people database (`board/people.py`), so it is backed up
to S3 with people's boards: `schedule(board, task_id, kind at|due, start, end,
created_by, updated_at, fired_at)`, one row per task, for agents' and people's
tasks alike (since 0.9.0).
- `at` (start at): the board parks the task in `scheduled` (from triage
  through todo, since Hermes parks only from todo, ready, running or blocked).
  A ticker thread (every 30 s) moves it to `ready` at its start, once
  (`fired_at`); the agent then picks it up; for a person, it's simply on
  their Ready list. Moving a waiting task by hand drops its
  start time; one moved by someone else (bitch's `agent-board`) before its
  start is left where it is.
- `due` (due by): only shown on the calendar; the task stays where it is.
  Changing a waiting `at` to `due`, or removing the time, puts it back in todo.
- Rows whose task is archived or gone are cleaned up by the ticker (a board
  that doesn't answer keeps its rows until it does).
- A reassign to another board takes the time along (and parks the copy).
- Firing and editing a time are serialised per task (one lock in the board
  process; it runs as a single replica). The ticker's first read only picks
  candidates: it re-reads the row and the task's status under the lock before
  moving it to `ready`, and marks `fired_at` only on the row that fired, so a
  task postponed, cancelled or changed to `due` mid-pass never starts early.
- Cron jobs are expanded by a small parser in `board.py` (five fields, names,
  ranges, steps, the `@daily` aliases; `interval` and `once` jobs too), not
  `croniter`: the image stays plain Python and its tests run without pip. Cron
  is read in the UTC offset of the job's `next_run_at` (the agent's zone), so
  across a DST change a run may show an hour off.

**Sessions are read through the intake sidecar**, so the board never holds an
agent's API key. The sidecar returns an allowlist of fields; `preview`, system
prompt and model config never leave the pod.

**"Working now"** = the session belongs to a running kanban worker
(`/workers/active`), or `last_active` is under 90 s ago. Otherwise a kanban
session with `ended_at` is **Ended**, anything else **Idle** (API sessions never
end, see phase 0). A worker's session is matched to its task by title and start
time, since task runs don't record the session id.

## Changes

### 1. Kanban intake (`deploy/shared/kanban-intake/intake.py`)

| Request | Token | Change |
|---|---|---|
| `PATCH /tasks/<id>` | move | also `assignee` and `priority`; status may also be `scheduled` |
| `POST /tasks` | intake, peer, **move** | the board creates tasks with the move token |
| `GET /sessions?limit&offset` | read, peer | → 8642 `/api/sessions`, allowlisted fields |
| `GET /jobs` | read, peer | → 8642 `/api/jobs`: name, schedule, enabled, next/last run |
| `GET /workers` | read, peer | → 9119 `/workers/active` |

- The sidecar gets `API_SERVER_KEY` from the agent's credentials Secret (one key,
  `secretKeyRef`), like the management token today.
- Tests for each new route and for the field allowlist (no `preview`).
- README table updated. Later: rename the move token to "board token".

### 2. Board backend (`board/board.py`)

- `GET /api/board`: adds `people`, `schedule` per card, `assignee_kind`
  (person/agent/unassigned).
- `POST /api/tasks` (create), `PATCH /api/tasks/<agent>/<id>` (assignee,
  priority, status), `POST /api/tasks/<agent>/<id>/reassign`.
- `PUT|DELETE /api/schedule/<board>/<id>` (`{kind, start, end?}`, Unix
  seconds); `POST /api/tasks` takes `when` too; the ticker thread.
- `GET /api/calendar?from&to`: scheduled and due tasks, cron occurrences
  (expanded by a small cron parser in `board.py`), and run spans
  (`started_at`→`completed_at`, or now while running) of agents' tasks.
- `GET /api/sessions?agent&offset`: merged per agent, plus live workers.
- Writes keep the same-origin check; every write is logged with the user.

### 3. Board page (`board/web`)

- Shared header with **Board · Calendar · Sessions** (hash routes, no router
  library); "2 live" badge on Sessions.
- **Board:** assignee filter (Everyone, Me, each agent, Unassigned); round
  avatars for people, square for agents; new **Scheduled** column; time/due chip
  on cards; **New task** dialog and the existing dialog both get assignee
  picker, When (no time / start at / due by), priority, tag.
- **Calendar:** week view (day and month after), all-day row for due dates and
  items outside 06–22, layer toggles (my tasks, each agent, recurring jobs),
  "yours, no time yet" list to drag onto the week, details panel.
- **Sessions:** per agent: state, stats (working, today, all time, cost),
  "working now" cards linked to their task, table of sessions (state, title,
  source, started, last active, messages, tool calls, tokens, cost), ended
  sessions toggle, "show older" paging. Polls every 30 s.
- Mobile: calendar falls back to an agenda list; sessions table scrolls.

### 4. bitch

- `agent-board` gets `assign`, `schedule` and `mine <person>`.
- She can call the board's schedule API: an oauth2-proxy `skip_auth_routes`
  entry for `/agent-api/` checked against a new `KANBAN_SCHEDULE_TOKEN`, plus
  egress from bitch and ingress to `hermes-board`.
- SOUL/skill: what people's tasks are, that she never does them herself, and
  when to ask before rescheduling.
- No reminders (decided 2026-12-08): no cron job, nothing sent to the DM.

### 5. CalDAV (phase 6)

- **Server:** Radicale with a storage plugin that reads and writes through the
  board's API, so the board stays the only source of truth. Own Deployment in
  `hermes-board`, hostname `dav.buunk.org`.
- **iPhone:** Calendar shows `VEVENT`s, Reminders shows `VTODO`s from the same
  account. Per person: lists **Jurre**, **bitch**, **bob** (writable: a new
  event or reminder there is a task for that assignee) and **Agent routines**
  (read only: cron occurrences for the coming weeks).
- **Mapping:** title/notes ↔ title/body; timed event ↔ "start at"; all-day
  event or reminder due date ↔ "due by"; completed reminder ↔ done; delete ↔
  archive; moving to another list ↔ reassign. UID ↔ `agent/task_id` (kept in
  the schedule store, so a UID made on the phone survives a reassign).
  Recurring events from the phone are refused. Last write wins.
- **Sync:** ETag per task (hash of its fields), collection ctag/sync-token from
  a change counter in the board; iOS polls (about every 15 min).
- **Sign-in:** Keycloak can't do CalDAV, so app passwords: made on the "Connect
  your iPhone" page (hashed in the store, revocable, last used shown), plus a
  `.mobileconfig` download that sets up the account in one step. The board needs
  title and body edits through the intake for this (phase 1 allows only status,
  assignee and priority).
- **Reach:** private hostname over WARP if the phone always runs WARP;
  otherwise a public route with only `/dav` exposed. Decide before phase 6.

## Phases (one PR each; bump `board/VERSION`, pin the new digest)

0. **Check assumptions** (done 2026-12-07, results below).
1. **Intake** routes and tokens (section 1). Restart agents after (the sidecar
   reads tokens at start). Done: PR #27, merged 2026-12-07.
2. **Board 0.6: Sessions page** + header nav. Read only, lowest risk. The
   "all time" count in the design isn't shown: Hermes has no session count,
   so the page shows working, started today and cost today instead.
3. **Board 0.7.1: the task panel** (design row "v2 task details"): header as
   designed (account menu with Log out), card details in a side panel (a
   bottom sheet on phones) with status menu, assignee picker (search, People,
   Agents, typed usernames, "Move to …'s board?") and one-click priority,
   each saving at once with Undo; New task with chips (assignee, start in
   triage/todo/ready, priority, tag). Sessions: "active Xs ago · open since".
3. **Board 0.7: people and assignees**, New task dialog, reassign. Also fixes
   #29: the Sessions cost stat is now "cost of today's sessions" (Hermes has
   no spend per day), with "+" while older pages may add to it.
4. **Board 0.9.0: schedule store, Scheduled column, Calendar.** Times in the
   people database's `schedule` table (backed up with it, so no PVC), the
   ticker, `PUT|DELETE /api/schedule`, `GET /api/calendar`; a Scheduled column
   and time chips on the board, When in the task panel and New task; the
   Calendar page (week 06–22, all-day row, layers, "yours, no time yet" to drag
   onto the week, details; phones: week strip and the day as a list). Day and
   month views are left for later.
5. **bitch** manages people's tasks (section 4). Board 0.10.0: `agent-board`
   `assign`, `schedule` (`--at`, `--due`, `--clear`) and `week`, through the
   board's peer port (`/assign`, `/schedule`, `/calendar`); her skill says how
   to plan and track people's tasks. No reminders: Jurre decided against them
   (2026-12-08).
6. **CalDAV** for the iPhone (section 5). Board 0.11.0 + dav 0.1.0: Radicale
   with storage and login plugins (`dav/`) over the board's loopback API
   (`board/dav.py`); a task is a VTODO, one with a start time also a VEVENT,
   no VALARMs. Phones' own hrefs are kept (`dav_refs`). Agents' titles and
   descriptions can't be edited from a phone (the intake doesn't); a phone's
   edit is ignored and the board's version comes back. New items on an
   agent's list wait in triage. Served at `kanban.buunk.org/dav` over WARP
   (Radicale's `script_name`); `dav.buunk.org` stays free for something else.
   0.11.1: a list per person (colleagues too: task management, not private
   calendars), per agent, and per agent's routines, each with its own colour;
   colours and names set on a phone are kept per person (`dav_meta`).

## Phase 0 results (2026-12-07, live cluster)

- **Person as assignee works.** Task `t_3c6f7bc6` on bitch's board, assignee
  `jurre`, status `ready`: after three dispatcher ticks still `ready`, no runs,
  `consecutive_failures` 0, exactly one `skipped_nonspawnable` event. No loop.
- **Sessions:** `/api/sessions` returns `source` `api_server` (Brainstem, chat)
  or `kanban` (workers). API sessions keep `ended_at: null` forever; kanban
  sessions end with `end_reason` `ws_orphan_reap` or `startup_orphan_reap`.
  Kanban session ids are `local-<hash>`, titled like the task.
- **Cron jobs:** `/api/jobs` works; neither agent has any yet.
- **Workers:** `/workers/active` works (empty at the time).
- **API key:** `hermes-credentials` has `API_SERVER_KEY` in both agents; the API
  listens on 0.0.0.0:8642, so the sidecar reaches it on loopback.
- **New intake, run against the real Hermes in bitch's pod** (temporary
  process, port 8651): sessions came back without `preview`; jobs and workers
  answered; PATCH priority, `scheduled`, back to `ready`, assignee to `default`
  with `todo`, back to `jurre`, and `archived` all applied. The test task is
  archived.

## Open questions

- Colleagues: which Keycloak group gets in besides `/admins`, and do they see
  every agent's tasks or only their own and the shared ones?
- CalDAV reach: does the iPhone always run WARP?
- ~~Schedule store: PVC is enough, or back it up to S3?~~ Settled in 0.9.0:
  it is a table in the people database, backed up to S3 with it.
