import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Avatar,
  Badge,
  Brand,
  Button,
  ButtonLink,
  Card,
  DescriptionList,
  Dialog,
  FlatworkRoot,
  Icon,
  Input,
  Progress,
  SegmentedControl,
  Select,
  Tab,
  TabList,
  TabPanel,
  Tabs,
  TopNav,
  type BadgeTone,
} from "@flatwork-ui/react";
import { SessionsPage, workingCount, type SessionsData } from "./Sessions";
import { AgentAvatar, age, initials, useNarrow, useRoute, when } from "./shared";
import {
  AssigneeLabel,
  AssigneeSelect,
  NewTaskDialog,
  OTHER,
  PRIORITIES,
  PersonAvatar,
  assigneeOf,
  usernameOk,
  type Assignee,
  type CreateFn,
  type Directory,
} from "./Assign";

// GET /api/board (board.py): every agent's board, merged.
type Agent = { name: string; ok: boolean; error: string | null };
type Task = {
  id: string;
  title: string | null;
  status: string;
  agent: string;
  assignee: string | null;
  tenant: string | null;
  priority: number | null;
  created_at: number | null;
  started_at: number | null;
  completed_at: number | null;
  body: string | null;
  latest_summary: string | null;
  comment_count: number | null;
  progress: { done: number; total: number } | null;
  warnings: { count: number } | null;
  // The person it's for (a username), or null when it's the agent's own.
  person: string | null;
};
type Board = { agents: Agent[]; columns: string[]; tasks: Task[]; people_board?: string | null };
// GET /api/me (board.py, from the Keycloak ID token): who is signed in.
type User = { name: string; username: string; email: string; picture: string };

const REFRESH_MS = 15000;
// Sessions change slower, and the nav's "live" count needs no more.
const SESSIONS_REFRESH_MS = 30000;
// Moves a card; resolves to the refusal, or null when it moved.
type MoveFn = (task: Task, status: string) => Promise<string | null>;
// Removes a card from the board; resolves to the refusal, or null when it's gone.
type RemoveFn = (task: Task) => Promise<string | null>;
// Changes a card's assignee or priority; resolves to the refusal, or null.
type UpdateFn = (task: Task, change: { assignee?: Assignee; priority?: number }) => Promise<string | null>;
// Columns a card can be moved to (board.py and the intake allow the same).
// Not running (only an agent's dispatcher claims) or scheduled (needs a time).
const MOVABLE = new Set(["triage", "todo", "ready", "review", "blocked", "done"]);
// Removing a card archives it on its agent's board: Hermes keeps it (the
// agent's `hermes kanban list --archived` still shows it), but leaves it off
// the board.
const REMOVED = "archived";
const taskKey = (t: { agent: string; id: string }) => `${t.agent}/${t.id}`;
const modeKey = "board.mode";

// Hermes's columns; anything new still shows, with a neutral dot.
const DOTS: Record<string, string> = {
  triage: "var(--fw-muted)",
  todo: "var(--fw-border-strong)",
  scheduled: "var(--fw-info)",
  ready: "var(--fw-info)",
  running: "var(--fw-accent)",
  blocked: "var(--fw-error)",
  review: "var(--fw-warning)",
  done: "var(--fw-success)",
};

const columnName = (s: string) => s.replace(/[_-]/g, " ").replace(/^./, (c) => c.toUpperCase());

// Hermes dispatches higher priorities first; 0 is the default, so no badge.
function priorityTone(p: number): BadgeTone {
  if (p >= 3) return "error";
  if (p === 2) return "warning";
  return "neutral";
}

// Within a column, as each agent's dispatcher orders it: priority, then
// oldest first. Done is history: newest completed first.
function sortColumn(status: string, tasks: Task[]): Task[] {
  return [...tasks].sort((a, b) =>
    status === "done"
      ? (b.completed_at ?? 0) - (a.completed_at ?? 0)
      : (b.priority ?? 0) - (a.priority ?? 0) || (a.created_at ?? 0) - (b.created_at ?? 0),
  );
}

function loadMode(): "dark" | "light" {
  try {
    const m = localStorage.getItem(modeKey);
    if (m === "dark" || m === "light") return m;
  } catch {
    // no storage: the design's default
  }
  return "dark";
}

function saveMode(m: string) {
  try {
    localStorage.setItem(modeKey, m);
  } catch {
    // not remembered, that's all
  }
}

function TaskCard({
  task,
  agentIndex,
  me,
  onOpen,
  onDrag,
  moving,
  mobile,
}: {
  task: Task;
  agentIndex: number;
  me: { username: string; picture: string };
  onOpen: () => void;
  onDrag: (task: Task | null) => void;
  moving: boolean;
  mobile?: boolean;
}) {
  const p = task.priority ?? 0;
  const note = task.status === "blocked" ? task.latest_summary : null;
  return (
    <Card
      className={moving ? "board-card board-card-moving" : "board-card"}
      // Phones have no drag and drop; there the dialog moves a card.
      draggable={!mobile}
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", `${task.agent}/${task.id}`);
        onDrag(task);
      }}
      onDragEnd={() => onDrag(null)}
    >
      <div className="board-card-top">
        <span className="fw-t-mono fw-t-muted board-small">{task.id}</span>
        {p > 0 && <Badge tone={priorityTone(p)}>P{p}</Badge>}
      </div>
      {/* The title is the card's button; its ::after covers the whole card. */}
      <button type="button" className="board-card-title" onClick={onOpen}>
        {task.title || "(untitled)"}
      </button>
      {note && (
        <Alert tone="error" icon={mobile ? <Icon name="block" size={16} /> : null} className="board-note">
          {note.length > 140 ? note.slice(0, 140) + "…" : note}
        </Alert>
      )}
      {task.progress && task.progress.total > 0 && (
        <div className="board-progress">
          <Progress value={task.progress.done} max={task.progress.total} aria-label="Subtasks done" />
          <span className="fw-t-mono fw-t-muted board-tiny">
            {task.progress.done}/{task.progress.total}
            {mobile && " subtasks"}
          </span>
        </div>
      )}
      <div className="board-card-foot">
        {task.person ? (
          <PersonAvatar name={task.person} picture={task.person === me.username ? me.picture : undefined} />
        ) : (
          <AgentAvatar agent={task.agent} index={agentIndex} />
        )}
        <span className="board-agent">
          <AssigneeLabel person={task.person} agent={task.agent} me={me.username} />
        </span>
        {task.tenant && <span className="fw-t-mono fw-t-muted board-tiny">#{task.tenant}</span>}
        <span className="fw-t-mono fw-t-muted board-tiny board-card-meta">
          {(task.warnings?.count ?? 0) > 0 && (
            <span className="board-meta-item board-warn" title="Warnings">
              <Icon name="warning" size={14} label="Warnings" />
              {task.warnings!.count}
            </span>
          )}
          <span className="board-meta-item" title="Comments">
            <Icon name="chat_bubble" size={14} label="Comments" />
            {task.comment_count ?? 0}
          </span>
          <span title={when(task.created_at)}>{age(task.created_at)}</span>
        </span>
      </div>
    </Card>
  );
}

// The task's status as a picker: choosing another column moves the card
// right away, the same as dragging it. Columns a card can't be moved to
// (running, scheduled) show, but can't be picked.
function StatusPicker({
  task,
  columns,
  onMove,
  onRefused,
}: {
  task: Task;
  columns: string[];
  onMove: MoveFn;
  onRefused: (reason: string | null) => void;
}) {
  const [status, setStatus] = useState(task.status);
  const [busy, setBusy] = useState(false);
  useEffect(() => setStatus(task.status), [task.agent, task.id, task.status]);
  const options = columns.includes(task.status) ? columns : [task.status, ...columns];
  return (
    <div className="board-status">
      <div className="board-status-row">
        <span className="board-dot" style={{ background: DOTS[status] ?? "var(--fw-muted)" }} />
        <Select
          aria-label="Change status"
          value={status}
          disabled={busy}
          onChange={async (e) => {
            const next = e.target.value;
            const before = status;
            setStatus(next);
            onRefused(null);
            setBusy(true);
            const err = await onMove(task, next);
            setBusy(false);
            if (err) {
              setStatus(before);
              onRefused(err);
            }
          }}
        >
          {options.map((c) => (
            <option key={c} value={c} disabled={c !== status && !MOVABLE.has(c)}>
              {columnName(c)}
              {c !== status && !MOVABLE.has(c) ? " (set by the agent)" : ""}
            </option>
          ))}
        </Select>
      </div>
    </div>
  );
}

const valueOfTarget = (a: Assignee) => `${a.kind}:${a.name}`;

// Who the task is for, as a picker: another agent (or a person, when it's an
// agent's own task on another board) means a new task there; the dialog says so.
function AssigneePicker({ task, dir, onUpdate }: { task: Task; dir: Directory; onUpdate: UpdateFn }) {
  const current = task.person ? `person:${task.person}` : `agent:${task.agent}`;
  const [value, setValue] = useState(current);
  const [other, setOther] = useState("");
  // A typed username waits for Assign; on another board, then for Move it.
  const [otherPicked, setOtherPicked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setValue(current);
    setOther("");
    setOtherPicked(false);
    setError(null);
  }, [task.agent, task.id, current]);
  const save = async (to: Assignee) => {
    setBusy(true);
    setError(null);
    const err = await onUpdate(task, { assignee: to });
    setBusy(false);
    if (err) {
      setValue(current);
      setOtherPicked(false);
      setError(err);
    }
  };
  const board = (a: Assignee) => (a.kind === "agent" ? a.name : dir.peopleBoard);
  // The chosen assignee: from the list, or the typed username once Assign is clicked.
  const target: Assignee | null =
    value === OTHER ? (otherPicked && usernameOk(other) ? { kind: "person", name: other } : null) : assigneeOf(value);
  const moves = target !== null && board(target) !== task.agent && valueOfTarget(target) !== current;
  const cancel = () => {
    setValue(current);
    setOther("");
    setOtherPicked(false);
  };
  return (
    <div className="board-status">
      <AssigneeSelect
        dir={{ ...dir, people: task.person ? [...dir.people, task.person] : dir.people }}
        value={value}
        disabled={busy}
        label="Assignee"
        onChange={(next) => {
          setValue(next);
          setOtherPicked(false);
          const to = assigneeOf(next);
          // Same board: right away. Another board asks first (below).
          if (to && next !== current && board(to) === task.agent) save(to);
        }}
      />
      {value === OTHER && !otherPicked && (
        <div className="board-status-row">
          <Input mono aria-label="Username" placeholder="username" value={other} onChange={(e) => setOther(e.target.value.trim())} />
          <Button
            size="sm"
            disabled={!usernameOk(other) || busy}
            onClick={() => {
              const to: Assignee = { kind: "person", name: other };
              if (board(to) === task.agent) save(to);
              else setOtherPicked(true);
            }}
          >
            Assign
          </Button>
        </div>
      )}
      {moves && target && (
        <Alert tone="warning" title={`Move to ${board(target)}'s board?`}>
          {board(target)} gets a new task for {target.name} with the same title, description, tag and priority, and this
          one is archived on {task.agent}'s board.
          {task.status === "running" ? ` ${task.agent} stops working on it.` : ""}
          <span className="board-status-row">
            <Button size="sm" loading={busy} onClick={() => save(target)}>
              Move it
            </Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          </span>
        </Alert>
      )}
      {error && (
        <Alert tone="error" title="Couldn't change the assignee" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
    </div>
  );
}

function PriorityPicker({ task, onUpdate }: { task: Task; onUpdate: UpdateFn }) {
  const [value, setValue] = useState(task.priority ?? 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setValue(task.priority ?? 0), [task.agent, task.id, task.priority]);
  const known = PRIORITIES.some(([v]) => v === value) ? PRIORITIES : [...PRIORITIES, [value, `P${value}`] as [number, string]];
  return (
    <div className="board-status">
      <Select
        aria-label="Priority"
        value={value}
        disabled={busy}
        onChange={async (e) => {
          const next = Number(e.target.value);
          const before = value;
          setValue(next);
          setBusy(true);
          setError(null);
          const err = await onUpdate(task, { priority: next });
          setBusy(false);
          if (err) {
            setValue(before);
            setError(err);
          }
        }}
      >
        {known.map(([v, label]) => (
          <option key={v} value={v}>
            {label}
          </option>
        ))}
      </Select>
      {error && (
        <Alert tone="error" title="Couldn't change the priority" onDismiss={() => setError(null)}>
          {error}
        </Alert>
      )}
    </div>
  );
}

function TaskDialog({
  task,
  columns,
  dir,
  onMove,
  onRemove,
  onUpdate,
  onClose,
}: {
  task: Task | null;
  columns: string[];
  dir: Directory;
  onMove: MoveFn;
  onRemove: RemoveFn;
  onUpdate: UpdateFn;
  onClose: () => void;
}) {
  const [refused, setRefused] = useState<string | null>(null);
  // Remove asks first; the card stays until its agent's board has archived it.
  const [confirming, setConfirming] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  useEffect(() => {
    setRefused(null);
    setConfirming(false);
    setRemoving(false);
    setRemoveError(null);
  }, [task?.agent, task?.id]);
  const remove = async () => {
    if (!task) return;
    setRemoveError(null);
    setRemoving(true);
    const err = await onRemove(task);
    setRemoving(false);
    if (err) {
      setConfirming(false);
      setRemoveError(err);
    }
    // Removed: App closes the dialog.
  };
  const footer = !task ? undefined : confirming ? (
    <>
      <Button variant="secondary" disabled={removing} onClick={() => setConfirming(false)}>
        Cancel
      </Button>
      <Button variant="danger" loading={removing} leadingIcon={<Icon name="delete" />} onClick={remove}>
        Remove
      </Button>
    </>
  ) : (
    <Button
      variant="danger"
      leadingIcon={<Icon name="delete" />}
      onClick={() => {
        setRemoveError(null);
        setConfirming(true);
      }}
    >
      Remove from board
    </Button>
  );
  const items = task
    ? [
        {
          term: "Status",
          value: <StatusPicker task={task} columns={columns} onMove={onMove} onRefused={setRefused} />,
        },
        { term: "Assignee", value: <AssigneePicker task={task} dir={dir} onUpdate={onUpdate} /> },
        { term: "Priority", value: <PriorityPicker task={task} onUpdate={onUpdate} /> },
        ...(task.person ? [{ term: "Kept by", value: task.agent }] : []),
        ...(task.tenant ? [{ term: "Tag", value: task.tenant, mono: true }] : []),
        ...(task.created_at ? [{ term: "Created", value: when(task.created_at) }] : []),
        ...(task.started_at ? [{ term: "Started", value: when(task.started_at) }] : []),
        ...(task.completed_at ? [{ term: "Completed", value: when(task.completed_at) }] : []),
      ]
    : [];
  return (
    <Dialog
      open={task !== null}
      onClose={onClose}
      title={task?.title || "(untitled)"}
      subtitle={task ? `${task.agent}'s board · ${task.id}` : undefined}
      footer={footer}
    >
      {task && (
        <div className="board-detail">
          {confirming && (
            <Alert tone="warning" title="Remove this task from the board?">
              {task.title || task.id} is archived on {task.agent}'s board and no longer shows here.
              {task.status === "running" ? ` ${task.agent} stops working on it.` : ""}
            </Alert>
          )}
          {removeError && (
            <Alert tone="error" title="Couldn't remove the task" onDismiss={() => setRemoveError(null)}>
              {removeError}
            </Alert>
          )}
          <DescriptionList items={items} />
          {refused && (
            <Alert tone="error" title="Move refused" onDismiss={() => setRefused(null)}>
              {refused}
            </Alert>
          )}
          {task.body && (
            <section>
              <h3 className="fw-t-label">Description</h3>
              <pre className="board-pre">{task.body}</pre>
            </section>
          )}
          {task.latest_summary && (
            <section>
              <h3 className="fw-t-label">Latest summary</h3>
              <pre className="board-pre">{task.latest_summary}</pre>
            </section>
          )}
        </div>
      )}
    </Dialog>
  );
}

export function App() {
  const [mode, setMode] = useState(loadMode);
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updated, setUpdated] = useState<Date | null>(null);
  const [user, setUser] = useState<User | null>(null);
  // "all", "person:<username>" or "agent:<name>".
  const [filter, setFilter] = useState("all");
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [open, setOpen] = useState<Task | null>(null);
  const [dragging, setDragging] = useState<Task | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [moving, setMoving] = useState<Set<string>>(new Set());
  const [moveError, setMoveError] = useState<string | null>(null);
  // Cards removed here, by when. A board read that started before a removal
  // can still list the card; it stays hidden until a read that started after.
  const [removed, setRemoved] = useState<Map<string, number>>(new Map());
  const narrow = useNarrow();
  const route = useRoute();
  const [sessions, setSessions] = useState<SessionsData | null>(null);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  // The status tab on phones; none picked yet means the first busy one.
  const [tab, setTab] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const started = performance.now();
    try {
      const r = await fetch("api/board", { cache: "no-store", credentials: "same-origin" });
      // Session expired: OAuth2 Proxy answers with its sign-in; start over.
      if (r.redirected || r.status === 401 || r.status === 403) {
        location.reload();
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const next: Board = await r.json();
      setBoard(next);
      // The agent's board answered after these removals: it decides now.
      setRemoved((gone) => {
        const still = new Map([...gone].filter(([, at]) => at > started));
        return still.size === gone.size ? gone : still;
      });
      setUpdated(new Date());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(() => !document.hidden && refresh(), REFRESH_MS);
    return () => clearInterval(t);
  }, [refresh]);

  const refreshSessions = useCallback(async () => {
    try {
      const r = await fetch("api/sessions", { cache: "no-store", credentials: "same-origin" });
      if (r.redirected || r.status === 401 || r.status === 403) {
        location.reload();
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setSessions(await r.json());
      setSessionsError(null);
    } catch (e) {
      setSessionsError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    refreshSessions();
    const t = setInterval(() => !document.hidden && refreshSessions(), SESSIONS_REFRESH_MS);
    return () => clearInterval(t);
  }, [refreshSessions]);

  useEffect(() => {
    fetch("api/me", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then(setUser)
      .catch(() => setUser(null));
  }, []);

  // Move a card: shown in its new column right away, then the agent's board
  // decides; a refusal (e.g. a parent that isn't done) puts it back.
  const moveTask = useCallback(
    async (task: Task, status: string): Promise<string | null> => {
      if (task.status === status || !MOVABLE.has(status)) return null;
      const key = `${task.agent}/${task.id}`;
      setMoveError(null);
      setMoving((m) => new Set(m).add(key));
      setBoard((b) =>
        b ? { ...b, tasks: b.tasks.map((t) => (t.agent === task.agent && t.id === task.id ? { ...t, status } : t)) } : b,
      );
      try {
        const r = await fetch(`api/tasks/${encodeURIComponent(task.agent)}/${encodeURIComponent(task.id)}/status`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status }),
        });
        if (r.redirected || r.status === 401) {
          location.reload();
          return null;
        }
        if (!r.ok) {
          const body = await r.json().catch(() => ({}));
          throw new Error(body.error || `HTTP ${r.status}`);
        }
        // The open dialog shows the card in its new column.
        setOpen((o) => (o && o.agent === task.agent && o.id === task.id ? { ...o, status } : o));
        return null;
      } catch (e) {
        const reason = e instanceof Error ? e.message : String(e);
        setMoveError(`${task.title || task.id} (${task.agent}) can't move to ${columnName(status)}: ${reason}`);
        return reason;
      } finally {
        setMoving((m) => {
          const next = new Set(m);
          next.delete(key);
          return next;
        });
        refresh();
      }
    },
    [refresh],
  );

  // Remove a card (after the dialog's confirmation): archived on its agent's
  // board first, and only then taken off this one. A refusal leaves it where
  // it is and comes back as the reason.
  const removeTask = useCallback(
    async (task: Task): Promise<string | null> => {
      const key = taskKey(task);
      setMoving((m) => new Set(m).add(key));
      try {
        const r = await fetch(`api/tasks/${encodeURIComponent(task.agent)}/${encodeURIComponent(task.id)}/status`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: REMOVED }),
        });
        if (r.redirected || r.status === 401) {
          location.reload();
          return null;
        }
        if (!r.ok) {
          const body = await r.json().catch(() => ({}));
          throw new Error(body.error || `HTTP ${r.status}`);
        }
        setRemoved((gone) => new Map(gone).set(key, performance.now()));
        setBoard((b) => (b ? { ...b, tasks: b.tasks.filter((t) => taskKey(t) !== key) } : b));
        setOpen((o) => (o && taskKey(o) === key ? null : o));
        refresh();
        return null;
      } catch (e) {
        return e instanceof Error ? e.message : String(e);
      } finally {
        setMoving((m) => {
          const next = new Set(m);
          next.delete(key);
          return next;
        });
      }
    },
    [refresh],
  );

  const postJson = async (url: string, body: unknown) => {
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (r.redirected || r.status === 401) {
      location.reload();
      throw new Error("signed out");
    }
    const payload = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(payload.error || `HTTP ${r.status}`);
    return payload;
  };

  // Assignee or priority. On another board the task is new there: the
  // dialog closes and a notice says where it went.
  const updateTask: UpdateFn = useCallback(
    async (task, change) => {
      try {
        const res = await postJson(`api/tasks/${encodeURIComponent(task.agent)}/${encodeURIComponent(task.id)}`, change);
        if (res.agent !== task.agent) {
          setOpen(null);
          setRemoved((gone) => new Map(gone).set(taskKey(task), performance.now()));
          setNotice(
            `${task.title || task.id} moved to ${res.agent}'s board as ${res.task?.id}.` + (res.warning ? ` ${res.warning}` : ""),
          );
        } else {
          const person = change.assignee ? (change.assignee.kind === "person" ? change.assignee.name : null) : task.person;
          const priority = change.priority ?? task.priority;
          const patch = (t: Task) => (t.agent === task.agent && t.id === task.id ? { ...t, person, priority } : t);
          setBoard((b) => (b ? { ...b, tasks: b.tasks.map(patch) } : b));
          setOpen((o) => (o ? patch(o) : o));
        }
        refresh();
        return null;
      } catch (e) {
        return e instanceof Error ? e.message : String(e);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [refresh],
  );

  const createTask: CreateFn = useCallback(
    async (task) => {
      try {
        const res = await postJson("api/tasks", task);
        setCreating(false);
        setNotice(`Created ${res.task?.id} on ${res.agent}'s board.`);
        refresh();
        return null;
      } catch (e) {
        return e instanceof Error ? e.message : String(e);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [refresh],
  );

  const agentIndex = useMemo(() => {
    const m = new Map<string, number>();
    board?.agents.forEach((a, i) => m.set(a.name, i));
    return m;
  }, [board]);

  const agents = board?.agents ?? [];
  const tasks = (board?.tasks ?? []).filter((t) => !removed.has(taskKey(t)));
  const me = { username: user?.username ?? "", picture: user?.picture ?? "" };
  const peopleBoard = board?.people_board ?? null;
  const dir: Directory = {
    me: me.username,
    people: [...new Set(tasks.map((t) => t.person).filter((p): p is string => !!p))].sort(),
    agents: agents.map((a) => a.name),
    peopleBoard,
  };
  const matches = (t: Task, f: string) =>
    f === "all" || (f.startsWith("person:") ? t.person === f.slice(7) : !t.person && t.agent === f.slice(6));
  const openCount = (f: string) => tasks.filter((t) => t.status !== "done" && matches(t, f)).length;
  const visible = tasks.filter((t) => matches(t, filter));
  const filterPeople = peopleBoard ? [...new Set([me.username, ...dir.people].filter(Boolean))] : [];
  const filterOptions = [
    { value: "all", name: "Everyone" },
    ...filterPeople.map((p) => ({ value: `person:${p}`, name: p === me.username ? "Me" : p })),
    ...agents.map((a) => ({ value: `agent:${a.name}`, name: a.name })),
  ].map((o) => ({ ...o, count: openCount(o.value) }));
  const down = agents.filter((a) => !a.ok);
  const userName = user?.name || user?.username || user?.email || "";
  const columns = board?.columns ?? [];
  const currentTab =
    tab && columns.includes(tab)
      ? tab
      : (["running", "ready", "todo", "triage", "blocked", "review"].find((s) => visible.some((t) => t.status === s)) ??
        columns[0] ??
        "");
  const cardsFor = (status: string) =>
    sortColumn(
      status,
      visible.filter((t) => t.status === status),
    );
  const card = (t: Task) => (
    <TaskCard
      key={`${t.agent}/${t.id}`}
      task={t}
      agentIndex={agentIndex.get(t.agent) ?? 0}
      me={me}
      onOpen={() => setOpen(t)}
      onDrag={setDragging}
      moving={moving.has(`${t.agent}/${t.id}`)}
      mobile={narrow}
    />
  );

  const live = workingCount(sessions);

  const toggleMode = () => {
    const next = mode === "dark" ? "light" : "dark";
    setMode(next);
    saveMode(next);
  };

  return (
    <FlatworkRoot mode={mode} className="board-root">
      <TopNav
        brand={
          <Brand href="#/" mark={<Icon name="view_kanban" size={16} />}>
            Kanban
          </Brand>
        }
        navLabel="Pages"
        end={
          <div className="board-nav-end">
            {!narrow && agents.length > 0 && (
              <Button leadingIcon={<Icon name="add" />} onClick={() => setCreating(true)}>
                New task
              </Button>
            )}
            <span className="fw-t-mono fw-t-muted board-small board-hide-narrow">
              {agents.length} {agents.length === 1 ? "agent" : "agents"}
              {updated && ` · updated ${updated.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`}
            </span>
            <Button
              variant="ghost"
              iconOnly
              aria-label={mode === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              onClick={toggleMode}
            >
              <Icon name={mode === "dark" ? "light_mode" : "dark_mode"} />
            </Button>
            {narrow ? (
              <ButtonLink variant="ghost" iconOnly href="oauth2/sign_out" aria-label="Log out">
                <Icon name="logout" />
              </ButtonLink>
            ) : (
              <ButtonLink variant="secondary" href="oauth2/sign_out" leadingIcon={<Icon name="logout" />}>
                Log out
              </ButtonLink>
            )}
            {userName && <UserAvatar name={userName} picture={user?.picture ?? ""} />}
          </div>
        }
      >
        {!narrow && <PageLinks route={route} live={live} />}
      </TopNav>

      {route === "sessions" ? (
        <SessionsPage data={sessions} error={sessionsError} agentIndex={agentIndex} narrow={narrow} />
      ) : (

      <main className="board-main">
        <div className="board-head">
          {narrow ? (
            <div className="board-head-mobile">
              <h1 className="fw-t-title">Board</h1>
              <span className="fw-t-mono fw-t-muted board-small">{openCount(filter)} open</span>
            </div>
          ) : (
            <div>
              <h1 className="fw-t-title">Board</h1>
              <p className="fw-t-caption">
                Work for people and agents · round avatars are people, square ones agents · drag a card to another
                column, or open it to change who it's for
              </p>
            </div>
          )}
          {agents.length > 0 &&
            (narrow ? (
              <Select aria-label="Assigned to" value={filter} onChange={(e) => setFilter(e.target.value)}>
                {filterOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.name} ({o.count})
                  </option>
                ))}
              </Select>
            ) : (
              <SegmentedControl
                label="Assigned to"
                value={filter}
                onValueChange={setFilter}
                className="board-agent-filter"
                options={filterOptions.map((o) => ({ value: o.value, label: <FilterLabel name={o.name} count={o.count} /> }))}
              />
            ))}
        </div>

        {error && (
          <Alert tone="error" title="Couldn't refresh the board">
            {error}. Retrying every {REFRESH_MS / 1000} seconds.
          </Alert>
        )}
        {moveError && (
          <Alert tone="error" title="Move refused" onDismiss={() => setMoveError(null)}>
            {moveError}
          </Alert>
        )}
        {notice && (
          <Alert tone="success" onDismiss={() => setNotice(null)}>
            {notice}
          </Alert>
        )}
        {down.length > 0 && (
          <Alert tone="warning" title={`${down.map((a) => a.name).join(", ")} unreachable`}>
            {down.map((a) => `${a.name}: ${a.error}`).join(" · ")}
          </Alert>
        )}

        {narrow ? (
          <Tabs value={currentTab} onValueChange={setTab}>
            <div className="board-tabs">
              <TabList aria-label="Status columns">
                {columns.map((status) => (
                  <Tab key={status} value={status}>
                    <span className="board-dot" style={{ background: DOTS[status] ?? "var(--fw-muted)" }} />
                    {columnName(status)}
                    <Badge>{cardsFor(status).length}</Badge>
                  </Tab>
                ))}
              </TabList>
            </div>
            {columns.map((status) => {
              const list = cardsFor(status);
              return (
                <TabPanel key={status} value={status} className="board-list">
                  {list.length === 0 ? (
                    <div className="fw-t-caption board-empty board-empty-mobile">Nothing queued here</div>
                  ) : (
                    list.map(card)
                  )}
                </TabPanel>
              );
            })}
          </Tabs>
        ) : (
          <div className="board-scroll">
            <div className="board-columns">
              {columns.map((status) => {
                const list = cardsFor(status);
                const droppable = dragging !== null && MOVABLE.has(status) && dragging.status !== status;
                return (
                  <section
                    key={status}
                    className={[
                      "board-column",
                      droppable ? "board-column-droppable" : "",
                      droppable && over === status ? "board-column-over" : "",
                    ].join(" ")}
                    aria-labelledby={`col-${status}`}
                    onDragOver={(e) => {
                      if (!droppable) return;
                      e.preventDefault();
                      e.dataTransfer.dropEffect = "move";
                      if (over !== status) setOver(status);
                    }}
                    onDragLeave={(e) => {
                      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(null);
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      setOver(null);
                      if (droppable && dragging) moveTask(dragging, status);
                      setDragging(null);
                    }}
                  >
                    <div className="board-column-head">
                      <span className="board-dot" style={{ background: DOTS[status] ?? "var(--fw-muted)" }} />
                      <h2 id={`col-${status}`} className="fw-t-label board-column-name">
                        {columnName(status)}
                      </h2>
                      <span className="fw-t-mono fw-t-muted board-small board-column-count">{list.length}</span>
                    </div>
                    {list.length === 0 ? (
                      <div className="fw-t-caption board-empty">Nothing queued</div>
                    ) : (
                      list.map(card)
                    )}
                  </section>
                );
              })}
              {board && board.columns.length === 0 && (
                <div className="fw-t-caption board-empty">No board could be read.</div>
              )}
            </div>
          </div>
        )}
      </main>
      )}

      {narrow && (
        <nav className="board-bottom-nav" aria-label="Pages">
          <PageLinks route={route} live={live} />
        </nav>
      )}

      {narrow && route === "board" && agents.length > 0 && (
        <Button className="board-fab" iconOnly aria-label="New task" onClick={() => setCreating(true)}>
          <Icon name="add" />
        </Button>
      )}

      <TaskDialog
        task={open}
        columns={columns}
        dir={dir}
        onMove={moveTask}
        onRemove={removeTask}
        onUpdate={updateTask}
        onClose={() => setOpen(null)}
      />
      <NewTaskDialog open={creating} dir={dir} onCreate={createTask} onClose={() => setCreating(false)} />
    </FlatworkRoot>
  );
}

// Board and Sessions, in the top bar or (on phones) the bottom tab bar.
function PageLinks({ route, live }: { route: string; live: number }) {
  return (
    <>
      <a href="#/" aria-current={route === "board" ? "page" : undefined}>
        <Icon name="view_kanban" size={18} />
        Board
      </a>
      <a href="#/sessions" aria-current={route === "sessions" ? "page" : undefined}>
        <Icon name="forum" size={18} />
        Sessions
        {live > 0 && <Badge tone="accent">{live} live</Badge>}
      </a>
    </>
  );
}

// The Keycloak profile picture; initials when there is none or it won't load.
function UserAvatar({ name, picture }: { name: string; picture: string }) {
  const [failed, setFailed] = useState(false);
  return (
    <Avatar online title={name} className="board-user-avatar">
      {picture && !failed ? (
        <img src={picture} alt="" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
      ) : (
        initials(name)
      )}
    </Avatar>
  );
}

function FilterLabel({ name, count }: { name: string; count: number }) {
  return (
    <span className="board-filter">
      {name}
      <span className="fw-t-mono fw-t-muted board-tiny">{count}</span>
    </span>
  );
}
