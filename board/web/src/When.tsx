// A task's time, kept by the board (board.py's schedule table): "at" (start
// at: it waits in Scheduled until then) or "due" (due by: only on the
// calendar). Times are Unix seconds; the page shows them in local time.
import { useEffect, useState } from "react";
import { Icon, Input, Select, type IconName } from "@flatwork-ui/react";

export type When = { kind: "at" | "due"; start: number; end: number | null };
// What GET /api/board adds to a card.
export type Schedule = When & { fired_at?: number | null; by?: string | null };
// Saves a time (or none); resolves to the refusal, or null.
export type ScheduleFn = (when: When | null) => Promise<string | null>;

const pad = (n: number) => String(n).padStart(2, "0");
export const dateValue = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const timeValue = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

// Local midnight of a day.
export function dayStart(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate());
}
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
export const sameDay = (a: Date, b: Date) => dateValue(a) === dateValue(b);

// Due dates without a time are due at the end of that day.
export const END_OF_DAY = "23:59";
export const isEndOfDay = (d: Date) => d.getHours() === 23 && d.getMinutes() === 59;

export function fromInputs(date: string, time: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const t = /^(\d{2}):(\d{2})$/.exec(time);
  if (!m || !t) return null;
  const d = new Date(+m[1]!, +m[2]! - 1, +m[3]!, +t[1]!, +t[2]!);
  return Number.isNaN(d.getTime()) ? null : Math.floor(d.getTime() / 1000);
}

function dayLabel(d: Date, now: Date): string {
  if (sameDay(d, now)) return "Today";
  if (sameDay(d, addDays(now, 1))) return "Tomorrow";
  if (sameDay(d, addDays(now, -1))) return "Yesterday";
  const sameYear = d.getFullYear() === now.getFullYear();
  return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }) });
}

// 24-hour, like the calendar's 06–22 grid.
export const clock = (d: Date) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

// "Today 14:00–15:00", "Due Fri 12 Dec", "Due tomorrow 17:00".
export function whenText(w: When, now = new Date()): string {
  const start = new Date(w.start * 1000);
  if (w.kind === "due") {
    const day = dayLabel(start, now);
    return `Due ${day === "Today" || day === "Tomorrow" || day === "Yesterday" ? day.toLowerCase() : day}${isEndOfDay(start) ? "" : " " + clock(start)}`;
  }
  const end = w.end ? new Date(w.end * 1000) : null;
  return `${dayLabel(start, now)} ${clock(start)}${end ? "–" + (sameDay(start, end) ? clock(end) : `${dayLabel(end, now)} ${clock(end)}`) : ""}`;
}

// A due date that has passed while the task is still open.
export const overdue = (w: When, status: string, now = Date.now() / 1000) =>
  w.kind === "due" && w.start < now && status !== "done";

export function WhenChip({ when, status }: { when: When; status: string }) {
  const late = overdue(when, status);
  return (
    <span className={`when-chip${late ? " when-chip-late" : ""}${when.kind === "due" ? " when-chip-due" : ""}`} title={late ? "Overdue" : undefined}>
      <Icon name={when.kind === "due" ? "flag" : "schedule"} size={13} />
      {whenText(when)}
    </span>
  );
}

// Lengths a start-at time can have; 0 is just a moment.
export const DURATIONS: Array<[number, string]> = [
  [0, "No length"],
  [15, "15 min"],
  [30, "30 min"],
  [60, "1 hour"],
  [90, "1.5 hours"],
  [120, "2 hours"],
  [180, "3 hours"],
  [240, "4 hours"],
  [480, "All day (8 h)"],
];

type Kind = "none" | "at" | "due";

// No time / Start at / Due by, then date, time and (start at) a length.
// Changes report up at once: a When, or null for no time (or an incomplete one).
export function WhenFields({
  value,
  onChange,
  idPrefix,
}: {
  value: When | null;
  onChange: (w: When | null, valid: boolean) => void;
  idPrefix: string;
}) {
  const initial = () => {
    const now = new Date();
    const start = value ? new Date(value.start * 1000) : null;
    // A fresh time: the next whole hour.
    const next = new Date(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours() + 1);
    return {
      kind: (value?.kind ?? "none") as Kind,
      date: dateValue(start ?? next),
      time: start ? (value?.kind === "due" && isEndOfDay(start) ? "" : timeValue(start)) : timeValue(next),
      length: value?.end ? Math.round((value.end - value.start) / 60) : value ? 0 : 60,
    };
  };
  const [f, setF] = useState(initial);
  // Another task, or a saved change: start from what it has.
  const key = value ? `${value.kind}:${value.start}:${value.end}` : "none";
  useEffect(() => setF(initial()), [key]); // eslint-disable-line react-hooks/exhaustive-deps

  const report = (next: typeof f) => {
    setF(next);
    if (next.kind === "none") return onChange(null, true);
    const start = fromInputs(next.date, next.time || (next.kind === "due" ? END_OF_DAY : ""));
    if (start === null) return onChange(null, false);
    const end = next.kind === "at" && next.length > 0 ? start + next.length * 60 : null;
    onChange({ kind: next.kind, start, end }, true);
  };

  const kinds: Array<[Kind, string, IconName]> = [
    ["none", "No time", "block"],
    ["at", "Start at", "schedule"],
    ["due", "Due by", "flag"],
  ];
  const lengths = DURATIONS.some(([m]) => m === f.length) ? DURATIONS : [...DURATIONS, [f.length, `${f.length} min`] as [number, string]];
  return (
    <div className="when-fields">
      <div className="fw-segmented when-kinds" role="radiogroup" aria-label="When">
        {kinds.map(([k, label, icon]) => (
          <button
            key={k}
            type="button"
            role="radio"
            aria-checked={f.kind === k}
            className={f.kind === k ? "fw-seg is-active" : "fw-seg"}
            onClick={() => report({ ...f, kind: k })}
          >
            <Icon name={icon} size={16} />
            <span>{label}</span>
          </button>
        ))}
      </div>
      {f.kind !== "none" && (
        <div className="when-inputs">
          <div className="when-input">
            <label className="fw-t-muted board-tiny" htmlFor={`${idPrefix}-date`}>Date</label>
            <Input id={`${idPrefix}-date`} type="date" value={f.date} required
              onChange={(e) => report({ ...f, date: e.target.value })} />
          </div>
          <div className="when-input">
            <label className="fw-t-muted board-tiny" htmlFor={`${idPrefix}-time`}>
              {f.kind === "due" ? "Time (optional)" : "Time"}
            </label>
            <Input id={`${idPrefix}-time`} type="time" value={f.time} required={f.kind === "at"}
              onChange={(e) => report({ ...f, time: e.target.value })} />
          </div>
          {f.kind === "at" && (
            <div className="when-input">
              <label className="fw-t-muted board-tiny" htmlFor={`${idPrefix}-length`}>Duration</label>
              <Select id={`${idPrefix}-length`} value={f.length}
                onChange={(e) => report({ ...f, length: Number(e.target.value) })}>
                {lengths.map(([m, label]) => (
                  <option key={m} value={m}>{label}</option>
                ))}
              </Select>
            </div>
          )}
        </div>
      )}
      <p className="fw-t-caption when-hint">
        {f.kind === "at"
          ? "Waits in Scheduled, then moves to Ready at this time (an agent starts on it then)."
          : f.kind === "due"
            ? "Shows on the calendar; the task stays where it is."
            : "No time: the task isn't on the calendar."}
      </p>
    </div>
  );
}
