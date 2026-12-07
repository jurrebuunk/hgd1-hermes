// A card's details: a panel on the right (a sheet from the bottom on
// phones). Status, assignee and priority change in place and save right
// away, with an Undo; a new assignee on another board asks first.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Alert, Avatar, Button, Drawer, Icon, Popover, type IconName } from "@flatwork-ui/react";
import { PersonAvatar, boardText, personLabel, usernameOk, type Assignee, type Directory } from "./Assign";
import { AGENT_STYLES, age, when } from "./shared";
import { WhenFields, whenText, overdue, type Schedule, type When } from "./When";

export type PanelTask = {
  id: string;
  title: string | null;
  status: string;
  agent: string;
  person: string | null;
  tenant: string | null;
  priority: number | null;
  created_at: number | null;
  started_at: number | null;
  completed_at: number | null;
  body: string | null;
  latest_summary: string | null;
  // Its time on the board, if any (and if the board keeps times).
  schedule?: Schedule | null;
};

// Resolve to the refusal, or null when it worked.
export type MoveFn = (task: PanelTask, status: string) => Promise<string | null>;
export type RemoveFn = (task: PanelTask) => Promise<string | null>;
export type UpdateFn = (task: PanelTask, change: { assignee?: Assignee; priority?: number }) => Promise<string | null>;
export type SetWhenFn = (task: PanelTask, when: When | null) => Promise<string | null>;

// What each column means; columns Hermes adds later still show, plainly.
export const STATUS_INFO: Record<string, { name: string; dot: string; hint: string; locked?: string }> = {
  triage: { name: "Triage", dot: "var(--fw-muted)", hint: "Waiting for someone to OK it" },
  todo: { name: "Todo", dot: "var(--fw-border-strong)", hint: "Planned, not started" },
  scheduled: { name: "Scheduled", dot: "var(--fw-info)", hint: "Waits for its time", locked: "Set a time under When" },
  ready: { name: "Ready", dot: "var(--fw-info)", hint: "Agent starts now; for people: doing it" },
  running: { name: "Running", dot: "var(--fw-accent)", hint: "The agent is on it", locked: "Only the agent sets this" },
  blocked: { name: "Blocked", dot: "var(--fw-error)", hint: "Stuck on something" },
  review: { name: "Review", dot: "var(--fw-warning)", hint: "Done, needs a look" },
  done: { name: "Done", dot: "var(--fw-success)", hint: "Finished" },
};
export const statusInfo = (s: string) =>
  STATUS_INFO[s] ?? { name: s.replace(/[_-]/g, " ").replace(/^./, (c) => c.toUpperCase()), dot: "var(--fw-muted)", hint: "" };

// Hermes dispatches higher first; 0 is the default.
export const PRIORITY_LEVELS: Array<{ value: number; label: string; icon: IconName; color: string }> = [
  { value: 0, label: "None", icon: "remove", color: "var(--fw-muted)" },
  { value: 1, label: "Low", icon: "signal_cellular_alt_1_bar", color: "var(--fw-muted)" },
  { value: 2, label: "Medium", icon: "signal_cellular_alt_2_bar", color: "var(--fw-warning)" },
  { value: 3, label: "Urgent", icon: "priority_high", color: "var(--fw-error)" },
];

export function AgentMark({ agent, index }: { agent: string; index: number }) {
  return (
    <Avatar size="sm" square aria-hidden="true" style={AGENT_STYLES[index % AGENT_STYLES.length]}>
      {agent.slice(0, 1).toUpperCase()}
    </Avatar>
  );
}

// One entry in the assignee list.
type Choice = { assignee: Assignee; label: string; sub: string; board: string };

export function choicesFor(dir: Directory, extraPeople: string[] = []): { people: Choice[]; agents: Choice[] } {
  const people = dir.peopleOn
    ? [...new Set([dir.me, ...dir.people, ...extraPeople].filter(Boolean))].map((p) => ({
        assignee: { kind: "person" as const, name: p },
        label: personLabel(p, dir.me),
        sub: boardText(p, p, dir.me),
        board: p,
      }))
    : [];
  const agents = dir.agents.map((a) => ({
    assignee: { kind: "agent" as const, name: a },
    label: a,
    sub: "starts on it when Ready",
    board: a,
  }));
  return { people, agents };
}

const sameAssignee = (a: Assignee, b: Assignee) => a.kind === b.kind && a.name === b.name;

export function WhoAvatar({ who, dir, picture }: { who: Assignee; dir: Directory; picture?: string }) {
  return who.kind === "person" ? (
    <PersonAvatar name={who.name} picture={who.name === dir.me ? picture : undefined} />
  ) : (
    <AgentMark agent={who.name} index={Math.max(0, dir.agents.indexOf(who.name))} />
  );
}

// Search, People, Agents, and any typed username. `fromBoard` marks the
// choices that move the task to another board.
export function AssigneeList({
  dir,
  current,
  fromBoard,
  extraPeople,
  picture,
  onPick,
}: {
  dir: Directory;
  current: Assignee | null;
  fromBoard: string | null;
  extraPeople?: string[];
  picture?: string;
  onPick: (who: Assignee) => void;
}) {
  const [query, setQuery] = useState("");
  const { people, agents } = useMemo(() => choicesFor(dir, extraPeople), [dir, extraPeople]);
  const q = query.trim().toLowerCase();
  const match = (c: Choice) => !q || c.assignee.name.includes(q) || c.label.toLowerCase().includes(q);
  const typed =
    dir.peopleOn && usernameOk(q) && !people.some((c) => c.assignee.name === q) && !agents.some((c) => c.assignee.name === q)
      ? { assignee: { kind: "person" as const, name: q }, label: q, sub: "a new board", board: q }
      : null;
  const groups: Array<[string, Choice[]]> = [
    ["People", [...people.filter(match), ...(typed ? [typed] : [])]],
    ["Agents", agents.filter(match)],
  ];
  const option = (c: Choice) => {
    const isCurrent = current !== null && sameAssignee(c.assignee, current);
    const moves = fromBoard !== null && c.board !== fromBoard && !isCurrent;
    return (
      <li key={`${c.assignee.kind}:${c.assignee.name}`}>
        <button
          type="button"
          role="option"
          aria-selected={isCurrent}
          className="fw-menu-item panel-option"
          onClick={() => onPick(c.assignee)}
        >
          <WhoAvatar who={c.assignee} dir={dir} picture={picture} />
          <span className="panel-option-text">
            <span>{c === typed ? `Assign to ${c.label}` : c.label}</span>
            <span className="fw-t-muted board-tiny">{moves ? `moves to ${c.board}'s board` : c.sub}</span>
          </span>
          {isCurrent && <Icon name="check" size={16} className="panel-check" />}
          {moves && (
            <span className="fw-badge panel-other">
              <Icon name="swap_horiz" size={13} />
              other board
            </span>
          )}
        </button>
      </li>
    );
  };
  return (
    <div className="panel-picker">
      <div className="panel-search">
        <label className="fw-input panel-search-box">
          <Icon name="search" size={18} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Find a person or agent, or type a username"
            placeholder={dir.peopleOn ? "Find, or type a username…" : "Find an agent…"}
            autoFocus
          />
        </label>
      </div>
      <div className="panel-options" role="listbox" aria-label="Assign to">
        {groups.map(([label, list]) =>
          list.length === 0 ? null : (
            <div key={label}>
              <div className="fw-menu-label">{label}</div>
              <ul>{list.map(option)}</ul>
            </div>
          ),
        )}
        {groups.every(([, list]) => list.length === 0) && (
          <p className="fw-t-caption panel-none">No one matches. A person is their lowercase username.</p>
        )}
      </div>
    </div>
  );
}

export function StatusList({
  statuses,
  current,
  onPick,
}: {
  statuses: string[];
  current: string;
  onPick: (status: string) => void;
}) {
  return (
    <ul className="panel-options" role="listbox" aria-label="Status">
      {statuses.map((s) => {
        const info = statusInfo(s);
        const isCurrent = s === current;
        const locked = !isCurrent && info.locked;
        return (
          <li key={s}>
            <button
              type="button"
              role="option"
              aria-selected={isCurrent}
              aria-disabled={locked ? true : undefined}
              className={`fw-menu-item panel-option${locked ? " panel-locked" : ""}`}
              onClick={() => !locked && onPick(s)}
            >
              <span className="board-dot" style={{ background: info.dot }} />
              <span className="panel-option-text">
                <span>{info.name}</span>
                <span className="fw-t-muted board-tiny">{locked || info.hint}</span>
              </span>
              {isCurrent && <Icon name="check" size={16} className="panel-check" />}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function PriorityButtons({
  value,
  onChange,
  compact,
  disabled,
}: {
  value: number;
  onChange: (value: number) => void;
  compact?: boolean;
  disabled?: boolean;
}) {
  const known = PRIORITY_LEVELS.some((p) => p.value === value);
  return (
    <div className={`fw-segmented panel-prio${compact ? " panel-prio-compact" : ""}`} role="radiogroup" aria-label="Priority">
      {PRIORITY_LEVELS.map((p) => {
        const on = p.value === value || (!known && p.value === 3 && value > 3);
        return (
          <button
            key={p.value}
            type="button"
            role="radio"
            aria-checked={on}
            aria-label={p.label}
            title={p.label}
            disabled={disabled}
            className={on ? "fw-seg is-active" : "fw-seg"}
            onClick={() => onChange(p.value)}
          >
            <Icon name={p.icon} size={16} style={{ color: p.color }} />
            {(!compact || on) && <span>{p.label}</span>}
          </button>
        );
      })}
    </div>
  );
}

// A property row: label on the left, a button that opens its picker.
function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="fw-t-muted panel-label">{label}</dt>
      <dd className="panel-value">{children}</dd>
    </>
  );
}

type Undo = { text: string; run: (() => Promise<string | null>) | null };

export function TaskPanel({
  task,
  columns,
  dir,
  picture,
  narrow,
  onMove,
  onRemove,
  onUpdate,
  onSetWhen,
  onClose,
}: {
  task: PanelTask | null;
  columns: string[];
  dir: Directory;
  picture: string;
  narrow: boolean;
  onMove: MoveFn;
  onRemove: RemoveFn;
  onUpdate: UpdateFn;
  // Absent when the board keeps no times (no people database).
  onSetWhen?: SetWhenFn;
  onClose: () => void;
}) {
  // Desktop: which popover is open. Phones: which sheet is showing.
  const [open, setOpen] = useState<"status" | "who" | "when" | null>(null);
  // The When picker's unsaved value: undefined while nothing changed.
  const [draft, setDraft] = useState<{ when: When | null; valid: boolean } | undefined>(undefined);
  const [pending, setPending] = useState<Assignee | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorTitle, setErrorTitle] = useState("That didn't work");
  const [done, setDone] = useState<Undo | null>(null);
  const [confirmingRemove, setConfirmingRemove] = useState(false);
  const key = task ? `${task.agent}/${task.id}` : "";
  const lastKey = useRef(key);

  useEffect(() => {
    if (lastKey.current === key) return;
    lastKey.current = key;
    setOpen(null);
    setPending(null);
    setDraft(undefined);
    setError(null);
    setDone(null);
    setConfirmingRemove(false);
  }, [key]);

  if (!task) return <Drawer open={false} onClose={onClose} title="" />;

  const who: Assignee = task.person ? { kind: "person", name: task.person } : { kind: "agent", name: task.agent };
  const boardOf = (a: Assignee) => a.name;
  const boardTitle = (a: Assignee) => (a.kind === "person" && a.name === dir.me ? "your board" : `${a.name}'s board`);
  const statuses = columns.includes(task.status) ? columns : [task.status, ...columns];
  const status = statusInfo(task.status);
  const priority = task.priority ?? 0;

  const act = async (run: () => Promise<string | null>, undo: Undo | null) => {
    setBusy(true);
    setError(null);
    const err = await run();
    setBusy(false);
    if (err) {
      setErrorTitle("That didn't work");
      setError(err);
    }
    else setDone(undo);
    return err;
  };

  const pickStatus = (s: string) => {
    setOpen(null);
    if (s === task.status) return;
    const before = task.status;
    act(() => onMove(task, s), {
      text: `Moved to ${statusInfo(s).name}.`,
      run: statusInfo(before).locked ? null : () => onMove({ ...task, status: s }, before),
    });
  };

  const pickWho = (to: Assignee) => {
    if (sameAssignee(to, who)) {
      setOpen(null);
      return;
    }
    if (boardOf(to) !== task.agent) {
      setPending(to);
      return;
    }
    setOpen(null);
    act(() => onUpdate(task, { assignee: to }), {
      text: `Assigned to ${to.kind === "person" ? personLabel(to.name, dir.me) : to.name}.`,
      run: () => onUpdate({ ...task, person: to.kind === "person" ? to.name : null }, { assignee: who }),
    });
  };

  const confirmMove = async () => {
    if (!pending) return;
    // The task gets a new id on the other board; App closes this panel.
    const err = await act(() => onUpdate(task, { assignee: pending }), null);
    if (!err) {
      setPending(null);
      setOpen(null);
    }
  };

  const pickPriority = (p: number) => {
    if (p === priority) return;
    const label = PRIORITY_LEVELS.find((l) => l.value === p)?.label.toLowerCase() ?? String(p);
    act(() => onUpdate(task, { priority: p }), {
      text: `Priority ${label}.`,
      run: () => onUpdate({ ...task, priority: p }, { priority }),
    });
  };

  const schedule: When | null = task.schedule
    ? { kind: task.schedule.kind, start: task.schedule.start, end: task.schedule.end ?? null }
    : null;
  const saveWhen = async () => {
    if (!onSetWhen || !draft || !draft.valid) return;
    const next = draft.when;
    const err = await act(() => onSetWhen(task, next), {
      text: next ? `${next.kind === "at" ? "Starts" : "Due"}: ${whenText(next)}.` : "Time removed.",
      run: () => onSetWhen({ ...task, schedule: next ? { ...next } : null }, schedule),
    });
    if (!err) {
      setOpen(null);
      setDraft(undefined);
    }
  };
  const openWhen = (o: boolean) => {
    setDraft(undefined);
    setOpen(o ? "when" : null);
  };

  const remove = async () => {
    setBusy(true);
    const err = await onRemove(task);
    setBusy(false);
    if (err) {
      setConfirmingRemove(false);
      setErrorTitle("Couldn't remove the task");
      setError(err);
    }
  };

  const whoLabel = who.kind === "person" ? personLabel(who.name, dir.me) : who.name;
  const whoSub = who.kind === "person" ? boardText(task.agent, who.name, dir.me) : "agent";

  const moveConfirm = pending && (
    <div className="panel-confirm">
      <div className="panel-confirm-avatars">
        <WhoAvatar who={who} dir={dir} picture={picture} />
        <Icon name="arrow_forward" size={18} />
        <WhoAvatar who={pending} dir={dir} picture={picture} />
      </div>
      <h3 className="panel-confirm-title">Move to {boardTitle(pending)}?</h3>
      <p className="fw-t-body panel-confirm-text">
        It moves to {boardTitle(pending)} with the same title, description, tag and priority. This one is archived
        on {task.agent}'s board, and its id changes.
      </p>
      {task.status === "running" && (
        <Alert tone="warning">{task.agent} is working on it and stops.</Alert>
      )}
      <div className="panel-confirm-actions">
        <Button variant="secondary" size={narrow ? "lg" : "sm"} disabled={busy} onClick={() => setPending(null)}>
          Back
        </Button>
        <Button size={narrow ? "lg" : "sm"} loading={busy} onClick={confirmMove}>
          Move to {boardOf(pending)}
        </Button>
      </div>
    </div>
  );

  const statusButton = (
    <button type="button" className="panel-row-btn" aria-haspopup="listbox" aria-expanded={open === "status"} aria-label={`Status: ${status.name}`}
      onClick={() => setOpen(open === "status" ? null : "status")}>
      <span className="board-dot" style={{ background: status.dot }} />
      <span className="panel-strong">{status.name}</span>
      <Icon name={narrow ? "chevron_right" : "keyboard_arrow_down"} size={18} className="panel-chevron" />
    </button>
  );
  const whoButton = (
    <button type="button" className="panel-row-btn" aria-haspopup="dialog" aria-expanded={open === "who"} aria-label={`Assignee: ${whoLabel}`}
      onClick={() => {
        setPending(null);
        setOpen(open === "who" ? null : "who");
      }}>
      <WhoAvatar who={who} dir={dir} picture={picture} />
      <span className="panel-option-text">
        <span className="panel-strong">{whoLabel}</span>
        <span className="fw-t-muted board-tiny">{whoSub}</span>
      </span>
      <Icon name={narrow ? "chevron_right" : "keyboard_arrow_down"} size={18} className="panel-chevron" />
    </button>
  );

  const late = schedule ? overdue(schedule, task.status) : false;
  const whenButton = (
    <button type="button" className="panel-row-btn" aria-haspopup="dialog" aria-expanded={open === "when"}
      aria-label={`When: ${schedule ? whenText(schedule) : "no time"}`} onClick={() => openWhen(open !== "when")}>
      <Icon name={schedule?.kind === "due" ? "flag" : schedule ? "schedule" : "calendar_add_on"} size={18}
        className={late ? "when-late" : "panel-when-icon"} />
      <span className="panel-option-text">
        <span className={schedule ? "panel-strong" : "fw-t-muted"}>{schedule ? whenText(schedule) : "No time"}</span>
        {schedule && (
          <span className={`board-tiny ${late ? "when-late" : "fw-t-muted"}`}>
            {schedule.kind === "at"
              ? task.schedule?.fired_at ? "started at its time" : "start at · waits in Scheduled"
              : late ? "due by · overdue" : "due by"}
          </span>
        )}
      </span>
      <Icon name={narrow ? "chevron_right" : "keyboard_arrow_down"} size={18} className="panel-chevron" />
    </button>
  );
  const whenPicker = (
    <div className="panel-when">
      <WhenFields value={schedule} idPrefix={`when-${task.id}`} onChange={(w, valid) => setDraft({ when: w, valid })} />
      <div className="panel-confirm-actions">
        <Button variant="secondary" size={narrow ? "lg" : "sm"} disabled={busy} onClick={() => openWhen(false)}>
          Cancel
        </Button>
        <Button size={narrow ? "lg" : "sm"} loading={busy} disabled={!draft || !draft.valid} onClick={saveWhen}>
          Save
        </Button>
      </div>
    </div>
  );

  const assigneeList = (
    <AssigneeList
      dir={dir}
      current={who}
      fromBoard={task.agent}
      extraPeople={task.person ? [task.person] : []}
      picture={picture}
      onPick={pickWho}
    />
  );

  // Phones: a picker replaces the sheet's content, with a back arrow.
  const subview = narrow && open && (
    <div className="panel-subview">
      <div className="panel-subview-head">
        <Button variant="ghost" iconOnly size="lg" aria-label="Back" onClick={() => (pending ? setPending(null) : setOpen(null))}>
          <Icon name="arrow_back" />
        </Button>
        <span className="panel-strong">{open === "status" ? "Status" : open === "when" ? "When" : "Assign to"}</span>
      </div>
      {open === "status" ? (
        <StatusList statuses={statuses} current={task.status} onPick={pickStatus} />
      ) : open === "when" ? (
        whenPicker
      ) : pending ? (
        moveConfirm
      ) : (
        assigneeList
      )}
    </div>
  );

  return (
    <Drawer
      open
      onClose={onClose}
      className={narrow ? "panel panel-sheet" : "panel"}
      title={task.title || "(untitled)"}
      subtitle={`${task.id} · ${task.agent}'s board`}
      footer={
        confirmingRemove ? (
          <>
            <span className="fw-t-caption panel-foot-text">Archive it on {task.agent}'s board?</span>
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => setConfirmingRemove(false)}>
              Cancel
            </Button>
            <Button variant="danger" size="sm" loading={busy} onClick={remove}>
              Remove
            </Button>
          </>
        ) : (
          <>
            <span className="fw-t-caption panel-foot-text">
              {task.created_at ? `Created ${age(task.created_at)} ago · ` : ""}changes save right away
            </span>
            <Button variant="ghost" size="sm" className="panel-remove" leadingIcon={<Icon name="delete" size={16} />}
              onClick={() => setConfirmingRemove(true)}>
              Remove from board
            </Button>
          </>
        )
      }
    >
      {subview || (
        <div className="panel-body">
          {done && (
            <Alert tone="success" onDismiss={() => setDone(null)}>
              <span className="panel-done">
                {done.text}
                {done.run && (
                  <Button variant="link" size="sm" disabled={busy} onClick={() => {
                    const run = done.run!;
                    act(run, null);
                  }}>
                    Undo
                  </Button>
                )}
              </span>
            </Alert>
          )}
          {error && (
            <Alert tone="error" title={errorTitle} onDismiss={() => setError(null)}>
              {error}
            </Alert>
          )}
          {confirmingRemove && (
            <Alert tone="warning" title="Remove this task from the board?">
              It is archived on {task.agent}'s board and no longer shows here.
              {task.status === "running" ? ` ${task.agent} stops working on it.` : ""}
            </Alert>
          )}

          <dl className="panel-props">
            <Row label="Status">
              {narrow ? statusButton : (
                <Popover trigger={statusButton} open={open === "status"} onOpenChange={(o) => setOpen(o ? "status" : null)} label="Status" className="panel-pop">
                  <StatusList statuses={statuses} current={task.status} onPick={pickStatus} />
                </Popover>
              )}
            </Row>
            <Row label="Assignee">
              {narrow ? whoButton : (
                <Popover trigger={whoButton} open={open === "who"} onOpenChange={(o) => { setPending(null); setOpen(o ? "who" : null); }}
                  label="Assign to" className="panel-pop panel-pop-wide">
                  {pending ? moveConfirm : assigneeList}
                </Popover>
              )}
            </Row>
            {onSetWhen && (
              <Row label="When">
                {narrow ? whenButton : (
                  <Popover trigger={whenButton} open={open === "when"} onOpenChange={openWhen} label="When"
                    className="panel-pop panel-pop-wide">
                    {whenPicker}
                  </Popover>
                )}
              </Row>
            )}
            <Row label="Priority">
              <div className="panel-prio-row">
                <PriorityButtons value={priority} onChange={pickPriority} disabled={busy} />
              </div>
            </Row>
            {task.tenant && (
              <Row label="Tag">
                <span className="fw-t-mono panel-tag">#{task.tenant}</span>
              </Row>
            )}
          </dl>

          {task.body && (
            <section className="panel-section">
              <h3 className="fw-t-label">Description</h3>
              <p className="panel-text">{task.body}</p>
            </section>
          )}
          {task.latest_summary && (
            <section className="panel-section">
              <h3 className="fw-t-label">Latest summary</h3>
              <p className="panel-text">{task.latest_summary}</p>
            </section>
          )}
          {(task.started_at || task.completed_at) && (
            <section className="panel-section">
              <h3 className="fw-t-label">Activity</h3>
              <ul className="panel-activity">
                {task.created_at && <li><span className="fw-t-mono fw-t-muted">{when(task.created_at)}</span> created</li>}
                {task.started_at && <li><span className="fw-t-mono fw-t-muted">{when(task.started_at)}</span> started</li>}
                {task.completed_at && <li><span className="fw-t-mono fw-t-muted">{when(task.completed_at)}</span> completed</li>}
              </ul>
            </section>
          )}
        </div>
      )}
    </Drawer>
  );
}
