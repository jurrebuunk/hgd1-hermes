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
  Progress,
  SegmentedControl,
  Select,
  TopNav,
  type BadgeTone,
} from "@flatwork-ui/react";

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
};
type Board = { agents: Agent[]; columns: string[]; tasks: Task[] };
// GET /api/me (board.py, from the Keycloak ID token): who is signed in.
type User = { name: string; username: string; email: string; picture: string };

const REFRESH_MS = 15000;
// Columns a card can be moved to (board.py and the intake allow the same).
// Not running (only an agent's dispatcher claims) or scheduled (needs a time).
const MOVABLE = new Set(["triage", "todo", "ready", "review", "blocked", "done"]);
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

// One look per agent, in AGENTS order: the first filled with the accent, the
// rest outlined in a status colour, so agents with the same initial differ.
const AGENT_STYLES = [
  { background: "var(--fw-accent)", borderColor: "var(--fw-accent)", color: "var(--fw-on-accent)" },
  { background: "var(--fw-surface-2)", borderColor: "var(--fw-border-strong)", color: "var(--fw-heading)" },
  { background: "var(--fw-info-bg)", borderColor: "var(--fw-info-border)", color: "var(--fw-heading)" },
  { background: "var(--fw-success-bg)", borderColor: "var(--fw-success-border)", color: "var(--fw-heading)" },
  { background: "var(--fw-warning-bg)", borderColor: "var(--fw-warning-border)", color: "var(--fw-heading)" },
];

const columnName = (s: string) => s.replace(/[_-]/g, " ").replace(/^./, (c) => c.toUpperCase());

function initials(name: string): string {
  return name
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");
}

function age(ts: number | null): string {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

const when = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleString() : "");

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

function AgentAvatar({ agent, index, size }: { agent: string; index: number; size?: "sm" | "md" }) {
  return (
    <Avatar size={size ?? "sm"} aria-hidden="true" style={AGENT_STYLES[index % AGENT_STYLES.length]}>
      {agent.slice(0, 1).toUpperCase()}
    </Avatar>
  );
}

function TaskCard({
  task,
  agentIndex,
  onOpen,
  onDrag,
  moving,
}: {
  task: Task;
  agentIndex: number;
  onOpen: () => void;
  onDrag: (task: Task | null) => void;
  moving: boolean;
}) {
  const p = task.priority ?? 0;
  const note = task.status === "blocked" ? task.latest_summary : null;
  return (
    <Card
      className={moving ? "board-card board-card-moving" : "board-card"}
      draggable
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
        <Alert tone="error" icon={null} className="board-note">
          {note.length > 140 ? note.slice(0, 140) + "…" : note}
        </Alert>
      )}
      {task.progress && task.progress.total > 0 && (
        <div className="board-progress">
          <Progress value={task.progress.done} max={task.progress.total} aria-label="Subtasks done" />
          <span className="fw-t-mono fw-t-muted board-tiny">
            {task.progress.done}/{task.progress.total}
          </span>
        </div>
      )}
      <div className="board-card-foot">
        <AgentAvatar agent={task.agent} index={agentIndex} />
        <span className="board-agent">{task.agent}</span>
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

function TaskDialog({
  task,
  agentIndex,
  columns,
  onMove,
  onClose,
}: {
  task: Task | null;
  agentIndex: number;
  columns: string[];
  onMove: (task: Task, status: string) => void;
  onClose: () => void;
}) {
  const targets = task ? columns.filter((c) => MOVABLE.has(c) && c !== task.status) : [];
  const [target, setTarget] = useState("");
  useEffect(() => setTarget(""), [task?.agent, task?.id]);
  const items = task
    ? [
        { term: "Status", value: columnName(task.status) },
        {
          term: "Assignee",
          value: (
            <span className="board-assignee">
              <AgentAvatar agent={task.agent} index={agentIndex} />
              {task.assignee && task.assignee !== "default" ? `${task.agent} (profile ${task.assignee})` : task.agent}
            </span>
          ),
        },
        ...(task.tenant ? [{ term: "Tenant", value: task.tenant, mono: true }] : []),
        ...((task.priority ?? 0) > 0 ? [{ term: "Priority", value: `P${task.priority}` }] : []),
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
      subtitle={task ? `${task.agent} · ${task.id}` : undefined}
    >
      {task && (
        <div className="board-detail">
          <DescriptionList items={items} />
          {targets.length > 0 && (
            <div className="board-move">
              <Select aria-label="Move to column" value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="">Move to…</option>
                {targets.map((c) => (
                  <option key={c} value={c}>
                    {columnName(c)}
                  </option>
                ))}
              </Select>
              <Button
                variant="secondary"
                disabled={!target}
                onClick={() => {
                  onMove(task!, target);
                  onClose();
                }}
              >
                Move
              </Button>
            </div>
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
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<Task | null>(null);
  const [dragging, setDragging] = useState<Task | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [moving, setMoving] = useState<Set<string>>(new Set());
  const [moveError, setMoveError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const r = await fetch("api/board", { cache: "no-store", credentials: "same-origin" });
      // Session expired: OAuth2 Proxy answers with its sign-in; start over.
      if (r.redirected || r.status === 401 || r.status === 403) {
        location.reload();
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setBoard(await r.json());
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

  useEffect(() => {
    fetch("api/me", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then(setUser)
      .catch(() => setUser(null));
  }, []);

  // Move a card: shown in its new column right away, then the agent's board
  // decides; a refusal (e.g. a parent that isn't done) puts it back.
  const moveTask = useCallback(
    async (task: Task, status: string) => {
      if (task.status === status || !MOVABLE.has(status)) return;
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
          return;
        }
        if (!r.ok) {
          const body = await r.json().catch(() => ({}));
          throw new Error(body.error || `HTTP ${r.status}`);
        }
      } catch (e) {
        setMoveError(
          `${task.title || task.id} (${task.agent}) can't move to ${columnName(status)}: ${e instanceof Error ? e.message : String(e)}`,
        );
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

  const agentIndex = useMemo(() => {
    const m = new Map<string, number>();
    board?.agents.forEach((a, i) => m.set(a.name, i));
    return m;
  }, [board]);

  const agents = board?.agents ?? [];
  const tasks = board?.tasks ?? [];
  const openCount = (agent: string) =>
    tasks.filter((t) => t.status !== "done" && (agent === "all" || t.agent === agent)).length;
  const visible = tasks.filter((t) => filter === "all" || t.agent === filter);
  const down = agents.filter((a) => !a.ok);
  const userName = user?.name || user?.username || user?.email || "";

  const toggleMode = () => {
    const next = mode === "dark" ? "light" : "dark";
    setMode(next);
    saveMode(next);
  };

  return (
    <FlatworkRoot mode={mode} className="board-root">
      <TopNav
        brand={
          <Brand href="./" mark={<Icon name="view_kanban" size={16} />}>
            Agent board
          </Brand>
        }
        end={
          <div className="board-nav-end">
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
            <ButtonLink variant="secondary" href="oauth2/sign_out" leadingIcon={<Icon name="logout" />}>
              Log out
            </ButtonLink>
            {userName && <UserAvatar name={userName} picture={user?.picture ?? ""} />}
          </div>
        }
      />

      <main className="board-main">
        <div className="board-head">
          <div>
            <h1 className="fw-t-title">Queue</h1>
            <p className="fw-t-caption">
              Everything queued by {agents.length === 2 ? "both agents" : "all agents"} · sorted by priority, then
              oldest first · drag a card to another column to move it
            </p>
          </div>
          {agents.length > 0 && (
            <SegmentedControl
              label="Filter by agent"
              value={filter}
              onValueChange={setFilter}
              options={[
                { value: "all", label: <FilterLabel name="All agents" count={openCount("all")} /> },
                ...agents.map((a) => ({
                  value: a.name,
                  label: <FilterLabel name={a.name} count={openCount(a.name)} />,
                })),
              ]}
            />
          )}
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
        {down.length > 0 && (
          <Alert tone="warning" title={`${down.map((a) => a.name).join(", ")} unreachable`}>
            {down.map((a) => `${a.name}: ${a.error}`).join(" · ")}
          </Alert>
        )}

        <div className="board-scroll">
          <div className="board-columns">
            {(board?.columns ?? []).map((status) => {
              const list = sortColumn(
                status,
                visible.filter((t) => t.status === status),
              );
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
                    list.map((t) => (
                      <TaskCard
                        key={`${t.agent}/${t.id}`}
                        task={t}
                        agentIndex={agentIndex.get(t.agent) ?? 0}
                        onOpen={() => setOpen(t)}
                        onDrag={setDragging}
                        moving={moving.has(`${t.agent}/${t.id}`)}
                      />
                    ))
                  )}
                </section>
              );
            })}
            {board && board.columns.length === 0 && (
              <div className="fw-t-caption board-empty">No board could be read.</div>
            )}
          </div>
        </div>
      </main>

      <TaskDialog
        task={open}
        agentIndex={open ? (agentIndex.get(open.agent) ?? 0) : 0}
        columns={board?.columns ?? []}
        onMove={moveTask}
        onClose={() => setOpen(null)}
      />
    </FlatworkRoot>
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
