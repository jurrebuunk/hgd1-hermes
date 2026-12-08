import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { groupAllDay, layerOf, layoutDay, weekStart, type CalItem } from "./Calendar";
import { fromInputs, whenText } from "./When";

// Local times, so the tests pass in any time zone: Monday 7 Dec 2026, 10:00.
const NOW = new Date(2026, 11, 7, 10, 0);
const at = (day: number, h: number, m = 0) => Math.floor(new Date(2026, 11, day, h, m).getTime() / 1000);

const task = (agent: string, id: string, title: string, person: string | null, status = "todo", schedule: unknown = null) => ({
  id,
  title,
  status,
  agent,
  assignee: person ?? "default",
  person,
  board_kind: person === agent ? "person" : "agent",
  tenant: null,
  priority: 0,
  created_at: 1,
  started_at: null,
  completed_at: null,
  body: null,
  latest_summary: null,
  comment_count: 0,
  progress: null,
  warnings: null,
  schedule,
});

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Call = { method: string; url: string; body: unknown };

function server({ times = true, items = [] as CalItem[], answers = {} as Record<string, unknown> } = {}) {
  const calls: Call[] = [];
  const tasks = [
    task("bob", "t_1", "Deploy the board", null, "scheduled", { kind: "at", start: at(7, 14), end: at(7, 15) }),
    task("bob", "t_2", "Bump flatwork", null),
    task("jurre", "p_1", "Renew passport", "jurre", "todo", { kind: "due", start: at(9, 23, 59), end: null }),
    task("jurre", "p_2", "Call the ISP", "jurre"),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method !== "GET") {
        calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : null });
        return json(200, answers[`${method} ${url}`] ?? { ok: true });
      }
      if (url === "api/board")
        return json(200, {
          agents: [
            { name: "bitch", ok: true, error: null },
            { name: "bob", ok: true, error: null },
          ],
          // No agent has a scheduled column yet; the page adds it.
          columns: ["triage", "todo", "ready", "done"].concat(times ? ["scheduled"] : []),
          tasks: times ? tasks : tasks.map((t) => ({ ...t, schedule: null, status: "todo" })),
          people: times,
          people_boards: ["jurre"],
          times,
        });
      if (url === "api/me") return json(200, { name: "Jurre", username: "jurre", email: "", picture: "" });
      if (url.startsWith("api/calendar")) {
        calls.push({ method, url, body: null });
        const q = new URLSearchParams(url.split("?")[1]);
        return json(200, { from: Number(q.get("from")), to: Number(q.get("to")), now: at(7, 10), items, errors: [], times });
      }
      if (url === "api/sessions") return json(200, { agents: [], now: 0 });
      return json(404, { error: "not found" });
    }),
  );
  return calls;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  location.hash = "";
});

afterEach(() => {
  vi.useRealTimers();
  location.hash = "";
});

describe("times", () => {
  it("reads the form's date and time as local time", () => {
    expect(fromInputs("2026-12-07", "14:30")).toBe(at(7, 14, 30));
    expect(fromInputs("2026-12-07", "")).toBeNull();
    expect(fromInputs("nope", "14:30")).toBeNull();
  });

  it("says when, relative to today", () => {
    expect(whenText({ kind: "at", start: at(7, 14), end: at(7, 15) })).toMatch(/^Today 14:00.15:00$/);
    expect(whenText({ kind: "at", start: at(8, 9), end: null })).toMatch(/^Tomorrow 09:00$/);
    expect(whenText({ kind: "due", start: at(8, 23, 59), end: null })).toBe("Due tomorrow");
    expect(whenText({ kind: "due", start: at(7, 17), end: null })).toMatch(/^Due today 17:00$/);
  });
});

describe("the calendar's layout", () => {
  const item = (over: Partial<CalItem>): CalItem => ({
    type: "task",
    kind: "at",
    board: "bob",
    id: "t",
    title: "x",
    person: null,
    board_kind: "agent",
    start: at(7, 9),
    end: at(7, 10),
    ...over,
  });
  const monday = new Date(2026, 11, 7);

  it("starts weeks on Monday", () => {
    expect(weekStart(new Date(2026, 11, 13, 22)).getTime()).toBe(monday.getTime());
    expect(weekStart(monday).getTime()).toBe(monday.getTime());
  });

  it("puts due dates and items outside 06–22 in the all-day row", () => {
    const due = item({ id: "due", kind: "due", start: at(7, 23, 59), end: null });
    const night = item({ id: "night", type: "job", kind: undefined, start: at(7, 3), end: null });
    const meeting = item({ id: "meeting" });
    const tomorrow = item({ id: "tomorrow", start: at(8, 9), end: at(8, 10) });
    const { allDay, timed } = layoutDay([due, night, meeting, tomorrow], monday);
    expect(allDay.map((i) => i.id)).toEqual(["due", "night"]);
    expect(timed.map((p) => p.item.id)).toEqual(["meeting"]);
  });

  it("puts overlapping items side by side and clips them to 06–22", () => {
    const a = item({ id: "a", start: at(7, 9), end: at(7, 11) });
    const b = item({ id: "b", start: at(7, 10), end: at(7, 12) });
    const c = item({ id: "c", start: at(7, 13), end: at(7, 14) });
    const late = item({ id: "late", type: "run", kind: undefined, start: at(7, 21), end: at(8, 2) });
    const { timed } = layoutDay([a, b, c, late], monday);
    const lanes = Object.fromEntries(timed.map((p) => [p.item.id, [p.lane, p.lanes]]));
    expect(lanes).toEqual({ a: [0, 2], b: [1, 2], c: [0, 1], late: [0, 1] });
    expect(timed.find((p) => p.item.id === "late")!.end).toBe(at(7, 22));
  });

  it("shows a job that runs often at night once a day, with how often", () => {
    const job = (h: number) => item({ id: "j", type: "job", kind: undefined, start: at(7, h), end: null });
    const due = item({ id: "due", kind: "due", start: at(7, 23, 59), end: null });
    const groups = groupAllDay(layoutDay([job(0), job(4), due, job(23)], monday).allDay);
    expect(groups.map((g) => [g.item.id, g.times.length])).toEqual([["j", 3], ["due", 1]]);
  });

  it("knows which layer an item is on", () => {
    expect(layerOf(item({ person: "jurre" }), "jurre")).toBe("me");
    expect(layerOf(item({ person: "rinze" }), "jurre")).toBe("person:rinze");
    expect(layerOf(item({}), "jurre")).toBe("agent:bob");
    expect(layerOf(item({ type: "job" }), "jurre")).toBe("jobs");
  });
});

describe("times on the board", () => {
  it("has a Scheduled column between Todo and Ready, and a time on cards", async () => {
    server();
    render(<App />);
    const card = (await screen.findByRole("button", { name: "Deploy the board" })).closest(".board-card") as HTMLElement;
    expect(within(card).getByText(/^Today 14:00.15:00$/)).toBeTruthy();
    const passport = screen.getByRole("button", { name: "Renew passport" }).closest(".board-card") as HTMLElement;
    expect(within(passport).getByText(/^Due Wed/)).toBeTruthy();
    const heads = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(heads.slice(0, 4)).toEqual(["Triage", "Todo", "Scheduled", "Ready"]);
  });

  it("without times there is no Scheduled column and no When", async () => {
    server({ times: false });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Bump flatwork" }));
    expect(screen.queryByRole("heading", { name: "Scheduled" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^When/ })).toBeNull();
  });

  it("sets a start time from the task panel", async () => {
    const calls = server({
      answers: {
        "PUT api/schedule/bob/t_2": {
          ok: true,
          schedule: { kind: "at", start: at(8, 9), end: at(8, 10) },
          task: { id: "t_2", status: "scheduled" },
        },
      },
    });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Bump flatwork" }));
    const panel = screen.getByRole("dialog");
    fireEvent.click(within(panel).getByRole("button", { name: "When: no time" }));
    fireEvent.click(screen.getByRole("radio", { name: "Start at" }));
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-08" } });
    fireEvent.change(screen.getByLabelText("Time"), { target: { value: "09:00" } });
    fireEvent.change(screen.getByLabelText("Duration"), { target: { value: "60" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    expect(calls).toEqual([{ method: "PUT", url: "api/schedule/bob/t_2", body: { kind: "at", start: at(8, 9), end: at(8, 10) } }]);
    expect(within(panel).getByText(/^Starts: Tomorrow 09:00.10:00\.$/)).toBeTruthy();
    expect(within(panel).getByRole("button", { name: /^Status: Scheduled/ })).toBeTruthy();
  });

  it("removes a time, with an undo that puts it back", async () => {
    const calls = server({
      answers: {
        "PUT api/schedule/bob/t_1": {
          ok: true,
          schedule: { kind: "at", start: at(7, 14), end: at(7, 15) },
          task: { id: "t_1", status: "scheduled" },
        },
      },
    });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Deploy the board" }));
    const panel = screen.getByRole("dialog");
    fireEvent.click(within(panel).getByRole("button", { name: /^When: Today 14:00/ }));
    fireEvent.click(screen.getByRole("radio", { name: "No time" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    expect(calls[0]).toEqual({ method: "DELETE", url: "api/schedule/bob/t_1", body: {} });
    expect(within(panel).getByText("Time removed.")).toBeTruthy();
    await act(async () => {
      fireEvent.click(within(panel).getByRole("button", { name: "Undo" }));
    });
    expect(calls[1]).toEqual({ method: "PUT", url: "api/schedule/bob/t_1", body: { kind: "at", start: at(7, 14), end: at(7, 15) } });
  });

  it("creates a task with a due date from New task", async () => {
    const calls = server({ answers: { "POST api/tasks": { ok: true, agent: "jurre", task: { id: "p_9" } } } });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Title"), { target: { value: "File taxes" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "When: no time" }));
    fireEvent.click(screen.getByRole("radio", { name: "Due by" }));
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-11" } });
    fireEvent.change(screen.getByLabelText("Time (optional)"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(within(dialog).getByRole("button", { name: /^When: Due Fri/ })).toBeTruthy();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    });
    expect(calls).toEqual([
      {
        method: "POST",
        url: "api/tasks",
        body: {
          title: "File taxes",
          body: "",
          tenant: "",
          priority: 0,
          start: "todo",
          assignee: { kind: "person", name: "jurre" },
          when: { kind: "due", start: at(11, 23, 59), end: null },
        },
      },
    ]);
  });

  it("New task with a start time says it waits in Scheduled", async () => {
    server();
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "For: jurre" }));
    fireEvent.click(screen.getByRole("option", { name: /^bob/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "When: no time" }));
    fireEvent.click(screen.getByRole("radio", { name: "Start at" }));
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-08" } });
    fireEvent.change(screen.getByLabelText("Time"), { target: { value: "09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(within(dialog).getByText(/^Waits in Scheduled until Tomorrow 09:00.*, then bob starts on it\.$/)).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: /^Start in/ })).toBeNull();
  });
});

describe("the calendar page", () => {
  const items: CalItem[] = [
    { type: "task", kind: "at", board: "bob", id: "t_1", title: "Deploy the board", person: null, board_kind: "agent",
      status: "scheduled", start: at(7, 14), end: at(7, 15) },
    { type: "task", kind: "due", board: "jurre", id: "p_1", title: "Renew passport", person: "jurre", board_kind: "person",
      status: "todo", start: at(9, 23, 59), end: null },
    { type: "job", board: "bitch", id: "j1", title: "Morning brief", person: null, board_kind: "agent",
      schedule: "0 8 * * 1-5", start: at(8, 8), end: null, last_status: "ok" },
    { type: "run", board: "bob", id: "t_5", title: "Refactor", person: null, board_kind: "agent",
      start: at(7, 9), end: at(7, 10), running: true },
  ];

  it("shows the week, with layers, details and the tasks without a time", async () => {
    location.hash = "#/calendar";
    const calls = server({ items });
    render(<App />);
    // The week is the page title, as designed (e.g. "7 – 13 December 2026").
    expect(await screen.findByRole("heading", { level: 1, name: / – .* \d{4}$/ })).toBeTruthy();
    // This week, Monday to Monday.
    await waitFor(() => expect(calls.some((c) => c.url === `api/calendar?from=${at(7, 0)}&to=${at(14, 0)}`)).toBe(true));
    expect(screen.getByRole("link", { name: "Calendar" }).getAttribute("aria-current")).toBe("page");
    const week = screen.getByRole("grid");
    expect(await within(week).findByRole("button", { name: /Deploy the board/ })).toBeTruthy();
    expect(within(week).getByRole("button", { name: /Renew passport/ }).closest(".cal-allday-cell")).toBeTruthy();
    expect(within(week).getByRole("button", { name: /Morning brief/ })).toBeTruthy();
    expect(within(week).getByRole("button", { name: /Refactor/ }).textContent).toContain("–now");

    // Yours, no time yet: Call the ISP (Renew passport has a due date).
    const noTime = screen.getByRole("region", { name: /Yours, no time yet/ });
    expect(within(noTime).getByRole("button", { name: /Call the ISP/ })).toBeTruthy();
    expect(within(noTime).queryByRole("button", { name: /Renew passport/ })).toBeNull();

    // Layers: hide recurring jobs.
    fireEvent.click(screen.getByRole("checkbox", { name: "Recurring jobs" }));
    expect(within(week).queryByRole("button", { name: /Morning brief/ })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "Recurring jobs" }));

    // A job's details; a task opens its panel.
    fireEvent.click(within(week).getByRole("button", { name: /Morning brief/ }));
    const details = screen.getByRole("dialog");
    expect(within(details).getByText("0 8 * * 1-5")).toBeTruthy();
    fireEvent.click(within(details).getByRole("button", { name: /close/i }));
    fireEvent.click(within(week).getByRole("button", { name: /Deploy the board/ }));
    expect(await screen.findByRole("button", { name: /^Status: Scheduled/ })).toBeTruthy();

    // Next week asks for next week.
    fireEvent.click(screen.getByRole("button", { name: "Next week" }));
    await waitFor(() => expect(calls.some((c) => c.url === `api/calendar?from=${at(14, 0)}&to=${at(21, 0)}`)).toBe(true));
  });

  it("on a phone: a week strip and the day as a list", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: true,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    location.hash = "#/calendar";
    server({ items });
    render(<App />);
    const strip = await screen.findByRole("tablist", { name: "Days" });
    expect(within(strip).getAllByRole("tab")).toHaveLength(7);
    const today = await screen.findByRole("list", { name: "This day" });
    await waitFor(() => expect(within(today).getByRole("button", { name: /Deploy the board/ })).toBeTruthy());
    expect(within(today).getByRole("button", { name: /Refactor/ })).toBeTruthy();
    // Wednesday: the passport's due date.
    fireEvent.click(within(strip).getByRole("tab", { name: /Wednesday/ }));
    const wed = screen.getByRole("list", { name: "This day" });
    expect(within(wed).getByRole("button", { name: /Renew passport/ })).toBeTruthy();
    expect(within(wed).queryByRole("button", { name: /Deploy the board/ })).toBeNull();
    // The tab bar has the calendar too.
    const tabs = screen.getByRole("navigation", { name: "Pages" });
    expect(within(tabs).getByRole("link", { name: "Calendar" }).getAttribute("aria-current")).toBe("page");
    // The week is the title on phones too.
    expect(screen.getByRole("heading", { level: 1, name: / – .* \d{4}$/ })).toBeTruthy();
  });
});
