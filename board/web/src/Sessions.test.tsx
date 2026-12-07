import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const NOW = Date.now() / 1000;

const session = (id: string, title: string, state: "working" | "idle" | "ended", extra = {}) => ({
  id,
  source: "api_server",
  title,
  model: null,
  started_at: NOW - 600,
  ended_at: state === "ended" ? NOW - 60 : null,
  end_reason: null,
  last_active: NOW - 30,
  message_count: 12,
  tool_call_count: 3,
  input_tokens: 150000,
  output_tokens: 32000,
  estimated_cost_usd: 0.5,
  actual_cost_usd: null,
  parent_session_id: null,
  state,
  task_id: null,
  ...extra,
});

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function server(pages: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "api/board") return json(200, { agents: [{ name: "bitch", ok: true, error: null }, { name: "bob", ok: true, error: null }], columns: ["todo"], tasks: [] });
    if (url === "api/me") return json(200, { name: "Jurre", username: "jurre", email: "", picture: "" });
    if (url in pages) return json(200, pages[url]);
    return json(404, { error: "not found" });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const firstPage = {
  now: NOW,
  agents: [
    {
      name: "bitch",
      ok: true,
      error: null,
      has_more: true,
      offset: 0,
      sessions: [
        session("api-1", "Plan the UPS swap", "idle"),
        session("local-1", "Summarise alerts", "working", { source: "kanban", task_id: "t_3e92" }),
        session("local-0", "Clean up worktrees", "ended", { source: "kanban" }),
      ],
    },
    { name: "bob", ok: false, error: "unreachable: connection refused", has_more: false, offset: 0, sessions: [] },
  ],
};

describe("sessions page", () => {
  beforeEach(() => {
    location.hash = "#/sessions";
  });
  afterEach(() => {
    location.hash = "";
  });

  it("shows what each agent is working in now, and the rest as a table without contents", async () => {
    server({ "api/sessions": firstPage });
    render(<App />);
    const bitch = await screen.findByRole("region", { name: "bitch sessions" });

    // The working session is a card, linked to its board task.
    expect(within(bitch).getByText("Working now")).toBeTruthy();
    expect(within(bitch).getByText("Summarise alerts")).toBeTruthy();
    expect(within(bitch).getByRole("link", { name: "t_3e92" })).toBeTruthy();
    // How recently it moved, not how long the session has been open.
    const card = within(bitch).getByText("Working now").closest(".sessions-live-card") as HTMLElement;
    expect(card.textContent).toContain("active 30s ago");
    expect(card.textContent).toContain("open since");
    expect(card.textContent).not.toMatch(/for \d+ (min|h)/);

    const table = within(bitch).getByRole("table");
    expect(within(table).getByText("Plan the UPS swap")).toBeTruthy();
    expect(within(table).getByText("Clean up worktrees")).toBeTruthy();
    expect(within(table).getAllByText("182k")).toHaveLength(2);

    // The nav counts the live ones, and marks this page as current.
    const current = screen.getByRole("link", { current: "page" });
    expect(current.textContent).toContain("Sessions");
    expect(current.textContent).toContain("1 live");

    // An unreachable agent says so instead of looking idle.
    const bob = screen.getByRole("region", { name: "bob sessions" });
    expect(within(bob).getByText("unreachable: connection refused")).toBeTruthy();
  });

  it("labels the cost as what today's sessions cost, and marks it open-ended while older pages may add to it", async () => {
    const today = (id: string) => session(id, id, "idle", { started_at: NOW - 60 });
    server({
      "api/sessions": {
        now: NOW,
        agents: [{ name: "bitch", ok: true, error: null, has_more: true, offset: 0, sessions: [today("a"), today("b")] }],
      },
    });
    render(<App />);
    const bitch = await screen.findByRole("region", { name: "bitch sessions" });
    // Hermes has no per-day spend: the label says what it is (#29).
    const stat = within(bitch).getByText("cost of today's sessions").parentElement!;
    expect(stat.textContent).toContain("$1.00+");
    expect(within(bitch).queryByText("cost today")).toBeNull();
  });

  it("hides ended sessions on request", async () => {
    server({ "api/sessions": firstPage });
    render(<App />);
    await screen.findByText("Clean up worktrees");
    fireEvent.click(screen.getByRole("switch", { name: "Show ended" }));
    expect(screen.queryByText("Clean up worktrees")).toBeNull();
    expect(screen.getByText("Plan the UPS swap")).toBeTruthy();
  });

  it("loads older sessions for one agent at the next offset", async () => {
    const fetchMock = server({
      "api/sessions": firstPage,
      "api/sessions?agent=bitch&offset=50": {
        now: NOW,
        agents: [{ name: "bitch", ok: true, error: null, has_more: false, offset: 50, sessions: [session("api-0", "Last week's chat", "idle")] }],
      },
    });
    render(<App />);
    const bitch = await screen.findByRole("region", { name: "bitch sessions" });
    await act(async () => {
      fireEvent.click(within(bitch).getByRole("button", { name: "Show older sessions" }));
    });
    await waitFor(() => expect(within(bitch).getByText("Last week's chat")).toBeTruthy());
    expect(fetchMock.mock.calls.map(([u]) => String(u))).toContain("api/sessions?agent=bitch&offset=50");
    // That was the last page.
    expect(within(bitch).queryByRole("button", { name: "Show older sessions" })).toBeNull();
  });

  it("goes back to the board from the nav", async () => {
    server({ "api/sessions": firstPage });
    render(<App />);
    await screen.findByRole("region", { name: "bitch sessions" });
    await act(async () => {
      location.hash = "#/";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(await screen.findByRole("heading", { name: "Board" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "bitch sessions" })).toBeNull();
  });
});
