// Calendar (#/calendar): everything with a time, a week at a time. Desktop:
// layers and "yours, no time yet" on the left, the week (06–22) with an
// all-day row for due dates and anything outside those hours. Phones: a week
// strip and the chosen day as a list. Data: GET /api/calendar (board.py).
import { useCallback, useEffect, useMemo, useState, type DragEvent } from "react";
import { Alert, Badge, Button, Checkbox, Drawer, Icon } from "@flatwork-ui/react";
import { PersonAvatar, personLabel } from "./Assign";
import { AGENT_STYLES, AgentAvatar } from "./shared";
import { addDays, clock, dateValue, dayStart, isEndOfDay, sameDay, type When } from "./When";

export type CalItem = {
  type: "task" | "run" | "job";
  kind?: "at" | "due";
  board: string;
  id: string;
  title: string | null;
  status?: string;
  person: string | null;
  board_kind: "agent" | "person";
  tenant?: string | null;
  priority?: number | null;
  start: number;
  end: number | null;
  running?: boolean;
  schedule?: string | null;
  last_status?: string | null;
};
export type CalendarData = { from: number; to: number; now: number; items: CalItem[]; errors: string[]; times?: boolean };

// A board card, as much as the calendar needs of it.
export type CalTask = {
  id: string;
  agent: string;
  title: string | null;
  status: string;
  person: string | null;
  tenant: string | null;
  schedule?: { kind: "at" | "due"; start: number; end?: number | null } | null;
};

export const FIRST_HOUR = 6;
export const LAST_HOUR = 22;
const HOUR_PX = 48;
const REFRESH_MS = 30000;
// A moment (a cron run, a start without a length) is drawn this long.
const POINT_MINUTES = 30;
const MIN_MINUTES = 15;

// Monday of the week a day is in.
export function weekStart(d: Date): Date {
  const day = dayStart(d);
  return addDays(day, -((day.getDay() + 6) % 7));
}

// Which layer an item is on: "me", "person:<name>", "agent:<name>" or "jobs".
export function layerOf(item: CalItem, me: string): string {
  if (item.type === "job") return "jobs";
  if (item.person) return item.person === me ? "me" : `person:${item.person}`;
  return `agent:${item.board}`;
}

// One day's piece of an item.
type Piece = { item: CalItem; start: number; end: number; allDay: boolean; lane: number; lanes: number };

const toSec = (d: Date) => Math.floor(d.getTime() / 1000);

// Split items over the week's days: timed pieces within 06–22, and the
// all-day row for due dates and anything entirely outside those hours.
export function layoutDay(items: CalItem[], day: Date): { allDay: CalItem[]; timed: Piece[] } {
  const d0 = toSec(day);
  const d1 = toSec(addDays(day, 1));
  const open = d0 + FIRST_HOUR * 3600;
  const close = d0 + LAST_HOUR * 3600;
  const allDay: CalItem[] = [];
  const timed: Piece[] = [];
  for (const item of items) {
    if (item.type === "task" && item.kind === "due") {
      // A due date is a day: the one it falls on.
      if (item.start >= d0 && item.start < d1) allDay.push(item);
      continue;
    }
    const end = item.end ?? item.start + POINT_MINUTES * 60;
    if (!(item.start < d1 && end > d0)) continue;
    // The part of it between 06 and 22; none (a 03:00 job) goes on the all-day row.
    const s = Math.max(item.start, open);
    const e = Math.min(end, close);
    if (e <= s) allDay.push(item);
    else timed.push({ item, start: s, end: Math.min(close, Math.max(e, s + MIN_MINUTES * 60)), allDay: false, lane: 0, lanes: 1 });
  }
  // Side by side where they overlap: lanes per cluster of overlapping pieces.
  timed.sort((a, b) => a.start - b.start || b.end - a.end);
  let cluster: Piece[] = [];
  let clusterEnd = 0;
  const close_ = () => {
    const lanes = Math.max(1, ...cluster.map((p) => p.lane + 1));
    cluster.forEach((p) => (p.lanes = lanes));
    cluster = [];
  };
  for (const p of timed) {
    if (cluster.length && p.start >= clusterEnd) close_();
    const used = new Set(cluster.filter((q) => q.end > p.start).map((q) => q.lane));
    let lane = 0;
    while (used.has(lane)) lane++;
    p.lane = lane;
    cluster.push(p);
    clusterEnd = Math.max(clusterEnd, p.end);
  }
  close_();
  return { allDay, timed };
}

// The all-day row: one chip per job a day, however often it runs outside
// 06–22 ("Remind people ×2").
export function groupAllDay(items: CalItem[]): Array<{ item: CalItem; times: number[] }> {
  const out: Array<{ item: CalItem; times: number[] }> = [];
  const jobs = new Map<string, { item: CalItem; times: number[] }>();
  for (const item of items) {
    if (item.type !== "job") {
      out.push({ item, times: [item.start] });
      continue;
    }
    const key = `${item.board}/${item.id}`;
    const seen = jobs.get(key);
    if (seen) seen.times.push(item.start);
    else {
      const group = { item, times: [item.start] };
      jobs.set(key, group);
      out.push(group);
    }
  }
  return out;
}

export const itemTitle = (i: CalItem) => i.title || i.id;

function itemTime(i: CalItem): string {
  const s = new Date(i.start * 1000);
  if (i.type === "task" && i.kind === "due") return isEndOfDay(s) ? "due" : `due ${clock(s)}`;
  if (i.type === "run" && i.running) return `${clock(s)}–now`;
  return i.end ? `${clock(s)}–${clock(new Date(i.end * 1000))}` : clock(s);
}

function itemIcon(i: CalItem) {
  if (i.type === "job") return "repeat" as const;
  if (i.type === "run") return i.running ? ("play_arrow" as const) : ("check" as const);
  return i.kind === "due" ? ("flag" as const) : ("schedule" as const);
}

// As designed: people's tasks a light pill, each agent its own fill (the
// first the accent), recurring jobs dashed and see-through.
function layerStyle(layer: string, agentIndex: Map<string, number>): React.CSSProperties {
  if (layer === "jobs") return { background: "transparent", borderColor: "var(--fw-border-strong)", color: "var(--fw-text)" };
  if (layer === "me" || layer.startsWith("person:")) {
    return { background: "var(--fw-surface-2)", borderColor: "var(--fw-border-strong)", color: "var(--fw-heading)", borderRadius: 10 };
  }
  // The board's second agent style is the people's grey; skip it here so
  // agents and people never look alike (bitch accent, bob blue, ...).
  const styles = [AGENT_STYLES[0]!, ...AGENT_STYLES.slice(2)];
  const s = styles[(agentIndex.get(layer.slice(6)) ?? 0) % styles.length]!;
  return { background: s.background, borderColor: s.borderColor, color: s.color };
}

function itemStyle(i: CalItem, me: string, agentIndex: Map<string, number>) {
  return layerStyle(layerOf(i, me), agentIndex);
}

function Swatch({ layer, agentIndex }: { layer: string; agentIndex: Map<string, number> }) {
  const st = layerStyle(layer, agentIndex);
  return (
    <span
      aria-hidden="true"
      className={layer === "jobs" ? "cal-swatch cal-swatch-job" : "cal-swatch"}
      style={{ background: st.background, borderColor: st.borderColor, borderRadius: st.borderRadius ? 999 : 3 }}
    />
  );
}

export function CalendarPage({
  me,
  agents,
  agentIndex,
  tasks,
  narrow,
  version,
  onOpenTask,
  onSchedule,
}: {
  me: string;
  agents: string[];
  agentIndex: Map<string, number>;
  tasks: CalTask[];
  narrow: boolean;
  // Bumped by the page after a change: read the calendar again.
  version: number;
  onOpenTask: (board: string, id: string) => void;
  onSchedule: (task: CalTask, when: When) => Promise<string | null>;
}) {
  const [week, setWeek] = useState(() => weekStart(new Date()));
  const [day, setDay] = useState(() => dayStart(new Date()));
  const [data, setData] = useState<CalendarData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<CalItem | null>(null);
  const [dropError, setDropError] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const from = toSec(week);
  const to = toSec(addDays(week, 7));

  const load = useCallback(async () => {
    try {
      const r = await fetch(`api/calendar?from=${from}&to=${to}`, { cache: "no-store", credentials: "same-origin" });
      if (r.redirected || r.status === 401 || r.status === 403) {
        location.reload();
        return;
      }
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
      setData(body);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [from, to]);

  useEffect(() => {
    load();
    const t = setInterval(() => !document.hidden && load(), REFRESH_MS);
    return () => clearInterval(t);
  }, [load, version]);

  const items = useMemo(() => (data && data.from === from ? data.items : []), [data, from]);
  const people = [...new Set(items.map((i) => i.person).filter((p): p is string => !!p && p !== me))].sort();
  const layers: Array<{ key: string; label: string; avatar: React.ReactNode }> = [
    ...(me ? [{ key: "me", label: "My tasks", avatar: <PersonAvatar name={me} /> }] : []),
    ...people.map((p) => ({ key: `person:${p}`, label: p, avatar: <PersonAvatar name={p} /> })),
    ...agents.map((a) => ({
      key: `agent:${a}`,
      label: a,
      avatar: <AgentAvatar agent={a} index={agentIndex.get(a) ?? 0} />,
    })),
    { key: "jobs", label: "Recurring jobs", avatar: <Icon name="repeat" size={18} /> },
  ];
  const shown = items.filter((i) => !hidden.has(layerOf(i, me)));
  const toggle = (key: string) =>
    setHidden((h) => {
      const next = new Set(h);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const days = Array.from({ length: 7 }, (_, n) => addDays(week, n));
  const today = dayStart(new Date());
  const now = data?.now ?? Date.now() / 1000;
  const noTime = tasks.filter((t) => t.person === me && !!me && !t.schedule && t.status !== "done");

  const goWeek = (n: number) => {
    const next = addDays(week, 7 * n);
    setWeek(next);
    setDay(n === 0 ? today : next);
  };
  const goToday = () => {
    setWeek(weekStart(today));
    setDay(today);
  };
  const click = (i: CalItem) => (i.type === "job" ? setOpen(i) : onOpenTask(i.board, i.id));
  const label = rangeLabel(week);

  // "Yours, no time yet" dropped on the week: start at that half hour, for an hour.
  const drop = async (e: DragEvent<HTMLDivElement>, d: Date) => {
    e.preventDefault();
    setOver(null);
    const key = e.dataTransfer.getData("text/x-board-task");
    const task = tasks.find((t) => `${t.agent}/${t.id}` === key);
    if (!task) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const minutes = Math.max(0, Math.min((LAST_HOUR - FIRST_HOUR) * 60 - 30, ((e.clientY - rect.top) / HOUR_PX) * 60));
    const start = toSec(d) + FIRST_HOUR * 3600 + Math.floor(minutes / 30) * 1800;
    const err = await onSchedule(task, { kind: "at", start, end: start + 3600 });
    setDropError(err ? `${task.title || task.id}: ${err}` : null);
    if (!err) load();
  };

  const chip = (i: CalItem, withTime = true, times: number[] = [i.start]) => (
    <button
      key={`${i.type}:${i.board}:${i.id}:${i.start}`}
      type="button"
      className={`cal-chip cal-${i.type}${i.kind === "due" ? " cal-due" : ""}${i.running ? " cal-running" : ""}`}
      style={itemStyle(i, me, agentIndex)}
      onClick={() => click(i)}
      title={`${itemTitle(i)} · ${times.length > 1 ? times.map((t) => clock(new Date(t * 1000))).join(", ") : itemTime(i)}`}
    >
      <Icon name={itemIcon(i)} size={13} />
      <span className="cal-chip-title">{itemTitle(i)}</span>
      {withTime && (
        <span className="fw-t-mono board-tiny cal-chip-time">{times.length > 1 ? `×${times.length}` : itemTime(i)}</span>
      )}
    </button>
  );

  const details = open && (
    <Drawer open onClose={() => setOpen(null)} title={itemTitle(open)} subtitle={`${open.board} · recurring job`} className="panel">
      <dl className="panel-props">
        <dt className="fw-t-muted panel-label">Agent</dt>
        <dd className="panel-value cal-detail-row">
          <AgentAvatar agent={open.board} index={agentIndex.get(open.board) ?? 0} />
          {open.board}
        </dd>
        <dt className="fw-t-muted panel-label">Runs</dt>
        <dd className="panel-value fw-t-mono">{open.schedule || "—"}</dd>
        <dt className="fw-t-muted panel-label">This run</dt>
        <dd className="panel-value">{new Date(open.start * 1000).toLocaleString()}</dd>
        {open.last_status && (
          <>
            <dt className="fw-t-muted panel-label">Last run</dt>
            <dd className="panel-value">
              <Badge tone={open.last_status === "ok" ? "success" : open.last_status === "error" ? "error" : "neutral"}>
                {open.last_status}
              </Badge>
            </dd>
          </>
        )}
      </dl>
      <p className="fw-t-caption">Cron jobs are the agent's own; change them in the agent (hermes cron).</p>
    </Drawer>
  );

  const alerts = (
    <>
      {error && (
        <Alert tone="error" title="Couldn't read the calendar">
          {error}. Retrying every {REFRESH_MS / 1000} seconds.
        </Alert>
      )}
      {dropError && (
        <Alert tone="error" title="Couldn't schedule it" onDismiss={() => setDropError(null)}>
          {dropError}
        </Alert>
      )}
      {data && data.errors.length > 0 && (
        <Alert tone="warning" title="Some agents' jobs are missing">
          {data.errors.join(" · ")}
        </Alert>
      )}
      {data && data.times === false && (
        <Alert tone="info">This board keeps no times (no people database): only jobs and runs show.</Alert>
      )}
    </>
  );

  const layerToggles = (
    <div className="cal-layers" role="group" aria-label="Layers">
      {layers.map((l) => (
        <label key={l.key} className="cal-layer">
          <Checkbox checked={!hidden.has(l.key)} onChange={() => toggle(l.key)} aria-label={l.label} />
          <Swatch layer={l.key} agentIndex={agentIndex} />
          <span>{l.label}</span>
          <span className="fw-t-mono fw-t-muted board-tiny cal-layer-count">
            {items.filter((i) => layerOf(i, me) === l.key).length}
          </span>
        </label>
      ))}
    </div>
  );

  const noTimeList = (
    <section className="cal-notime" aria-labelledby="cal-notime">
      <h2 id="cal-notime" className="fw-t-label">
        Yours, no time yet <span className="fw-t-mono fw-t-muted board-tiny">{noTime.length}</span>
      </h2>
      {noTime.length === 0 ? (
        <p className="fw-t-caption">Nothing open without a time.</p>
      ) : (
        <ul>
          {noTime.map((t) => (
            <li key={`${t.agent}/${t.id}`}>
              <button
                type="button"
                className="cal-notime-item"
                draggable={!narrow}
                onDragStart={(e) => {
                  e.dataTransfer.effectAllowed = "move";
                  e.dataTransfer.setData("text/x-board-task", `${t.agent}/${t.id}`);
                }}
                onClick={() => onOpenTask(t.agent, t.id)}
              >
                {!narrow && <Icon name="drag_indicator" size={16} className="fw-t-muted" />}
                <span className="cal-chip-title">{t.title || t.id}</span>
                {t.tenant && <span className="fw-t-mono fw-t-muted board-tiny">#{t.tenant}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {!narrow && noTime.length > 0 && <p className="fw-t-caption">Drag one onto the week to give it a start time.</p>}
    </section>
  );

  const nav = (
    <div className="cal-nav">
      <Button variant="ghost" size="sm" iconOnly aria-label="Previous week" onClick={() => goWeek(-1)}>
        <Icon name="chevron_left" />
      </Button>
      <Button variant="secondary" size="sm" onClick={goToday}>
        Today
      </Button>
      <Button variant="ghost" size="sm" iconOnly aria-label="Next week" onClick={() => goWeek(1)}>
        <Icon name="chevron_right" />
      </Button>
    </div>
  );

  if (narrow) {
    const { allDay, timed } = layoutDay(shown, day);
    // The day as a list: due dates first, then everything in time order.
    const list = [...allDay, ...timed.map((p) => p.item)].sort(
      (a, b) => Number(b.kind === "due") - Number(a.kind === "due") || a.start - b.start,
    );
    return (
      <main className="board-main cal-main cal-mobile">
        <div className="board-head-mobile cal-title">
          {/* The week is the title on phones too, as on desktop. */}
          <h1 className="fw-t-title">{label}</h1>
        </div>
        <div className="cal-strip" role="tablist" aria-label="Days">
          <Button variant="ghost" size="sm" iconOnly aria-label="Previous week" onClick={() => goWeek(-1)}>
            <Icon name="chevron_left" />
          </Button>
          {days.map((d) => {
            const laid = layoutDay(shown, d);
            const count = laid.allDay.length + laid.timed.length;
            return (
              <button
                key={dateValue(d)}
                type="button"
                role="tab"
                aria-selected={sameDay(d, day)}
                aria-label={d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}
                className={`cal-strip-day${sameDay(d, today) ? " cal-today" : ""}`}
                onClick={() => setDay(d)}
              >
                <span className="board-tiny">{d.toLocaleDateString([], { weekday: "narrow" })}</span>
                <span className="cal-strip-date">{d.getDate()}</span>
                <span className={count ? "cal-strip-dot" : "cal-strip-dot cal-strip-dot-none"} />
              </button>
            );
          })}
          <Button variant="ghost" size="sm" iconOnly aria-label="Next week" onClick={() => goWeek(1)}>
            <Icon name="chevron_right" />
          </Button>
        </div>
        <div className="cal-mobile-scroll">
          {alerts}
          <details className="cal-mobile-layers">
            <summary className="fw-t-label">Layers</summary>
            {layerToggles}
          </details>
          <h2 className="fw-t-label cal-day-title">
            {sameDay(day, today) ? "Today" : day.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}
          </h2>
          {list.length === 0 ? (
            <div className="fw-t-caption board-empty board-empty-mobile">Nothing on this day</div>
          ) : (
            <ul className="cal-agenda" aria-label="This day">
              {list.map((i) => (
                <li key={`${i.type}:${i.board}:${i.id}:${i.start}`}>
                  <span className="fw-t-mono fw-t-muted board-small cal-agenda-time">{itemTime(i)}</span>
                  {chip(i, false)}
                </li>
              ))}
            </ul>
          )}
          {noTimeList}
        </div>
        {details}
      </main>
    );
  }

  const hours = Array.from({ length: LAST_HOUR - FIRST_HOUR }, (_, n) => FIRST_HOUR + n);
  const nowDate = new Date(now * 1000);
  const nowTop = ((nowDate.getHours() + nowDate.getMinutes() / 60 - FIRST_HOUR) * HOUR_PX);
  return (
    <main className="board-main cal-main">
      <div className="board-head cal-head-row">
        <div className="cal-title">
          <h1 className="fw-t-title">{label}</h1>
          {nav}
        </div>
      </div>
      {alerts}
      <div className="cal-layout">
        <aside className="cal-side">
          <section aria-label="Layers">
            <h2 className="fw-t-label">Layers</h2>
            {layerToggles}
          </section>
          {me && noTimeList}
        </aside>
        <div className="cal-week" role="grid" aria-label={`Week of ${label}`}>
          <div className="cal-row cal-head" role="row">
            <div className="cal-gutter" />
            {days.map((d) => (
              <div key={dateValue(d)} role="columnheader" className={`cal-dayhead${sameDay(d, today) ? " cal-today" : ""}`}>
                <span className="board-tiny fw-t-muted">{d.toLocaleDateString([], { weekday: "short" })}</span>
                <span className="cal-dayhead-date">{d.getDate()}</span>
              </div>
            ))}
          </div>
          <div className="cal-row cal-allday" role="row">
            <div className="cal-gutter fw-t-muted board-tiny">all day</div>
            {days.map((d) => (
              <div key={dateValue(d)} role="gridcell" className="cal-allday-cell" aria-label={`${d.toDateString()}, all day`}>
                {groupAllDay(layoutDay(shown, d).allDay).map((g) => chip(g.item, true, g.times))}
              </div>
            ))}
          </div>
          <div className="cal-scroll">
            <div className="cal-row cal-body" style={{ height: hours.length * HOUR_PX }}>
              <div className="cal-gutter cal-hours">
                {hours.map((h) => (
                  <span key={h} className="fw-t-mono fw-t-muted board-tiny" style={{ top: (h - FIRST_HOUR) * HOUR_PX }}>
                    {String(h).padStart(2, "0")}:00
                  </span>
                ))}
              </div>
              {days.map((d) => {
                const key = dateValue(d);
                const base = toSec(d) + FIRST_HOUR * 3600;
                return (
                  <div
                    key={key}
                    role="gridcell"
                    aria-label={d.toDateString()}
                    className={`cal-day${sameDay(d, today) ? " cal-today" : ""}${over === key ? " cal-over" : ""}`}
                    onDragOver={(e) => {
                      if (!e.dataTransfer.types.includes("text/x-board-task")) return;
                      e.preventDefault();
                      if (over !== key) setOver(key);
                    }}
                    onDragLeave={() => setOver(null)}
                    onDrop={(e) => drop(e, d)}
                  >
                    {hours.map((h) => (
                      <div key={h} className="cal-hourline" style={{ top: (h - FIRST_HOUR) * HOUR_PX }} />
                    ))}
                    {layoutDay(shown, d).timed.map((p) => (
                      <button
                        key={`${p.item.type}:${p.item.board}:${p.item.id}:${p.item.start}`}
                        type="button"
                        className={`cal-event cal-${p.item.type}${p.item.running ? " cal-running" : ""}${((p.end - p.start) / 3600) * HOUR_PX < 36 ? " cal-event-short" : ""}`}
                        style={{
                          ...itemStyle(p.item, me, agentIndex),
                          top: ((p.start - base) / 3600) * HOUR_PX,
                          height: Math.max(18, ((p.end - p.start) / 3600) * HOUR_PX - 2),
                          left: `calc(${(p.lane / p.lanes) * 100}% + 2px)`,
                          width: `calc(${100 / p.lanes}% - 4px)`,
                        }}
                        onClick={() => click(p.item)}
                        title={`${itemTitle(p.item)} · ${itemTime(p.item)}`}
                      >
                        <span className="cal-event-title">
                          <Icon name={itemIcon(p.item)} size={13} />
                          {itemTitle(p.item)}
                        </span>
                        <span className="fw-t-mono board-tiny cal-event-time">
                          {itemTime(p.item)}
                          {p.item.person && p.item.person !== me ? ` · ${personLabel(p.item.person, me)}` : ""}
                          {!p.item.person ? ` · ${p.item.board}` : ""}
                        </span>
                      </button>
                    ))}
                    {sameDay(d, nowDate) && nowTop >= 0 && nowTop <= hours.length * HOUR_PX && (
                      <div className="cal-now" style={{ top: nowTop }} aria-hidden="true" />
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
      {details}
    </main>
  );
}

function rangeLabel(week: Date): string {
  const end = addDays(week, 6);
  const month = (d: Date) => d.toLocaleDateString([], { month: "long" });
  return week.getMonth() === end.getMonth()
    ? `${week.getDate()} – ${end.getDate()} ${month(end)} ${end.getFullYear()}`
    : `${week.getDate()} ${month(week)} – ${end.getDate()} ${month(end)} ${end.getFullYear()}`;
}
