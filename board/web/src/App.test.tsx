import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const task = (id: string, title: string, status = "todo") => ({
  id,
  title,
  status,
  agent: "bob",
  assignee: "default",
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
});

const board = (tasks: ReturnType<typeof task>[]) => ({
  agents: [{ name: "bob", ok: true, error: null }],
  columns: ["triage", "todo", "ready", "running", "blocked", "review", "done"],
  tasks,
});

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Removal = { url: string; body: unknown };

// A fake board.py: GET api/board answers from `listed`, the remove (status
// archived) answers with `answer`, and every request is recorded.
function server(listed: () => ReturnType<typeof task>[], answer: () => Response | Promise<Response>) {
  const removals: Removal[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "api/board") return json(200, board(listed()));
    if (url === "api/me") return json(200, { name: "Jurre", username: "jurre", email: "", picture: "" });
    if (url.endsWith("/status") && init?.method === "POST") {
      removals.push({ url, body: JSON.parse(String(init.body)) });
      return answer();
    }
    return json(404, { error: "not found" });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, removals, boardReads: () => fetchMock.mock.calls.filter(([u]) => String(u) === "api/board").length };
}

async function openCard(title: string) {
  fireEvent.click(await screen.findByRole("button", { name: title }));
  return screen.getByRole("dialog");
}

describe("removing a card", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("asks first, archives the task on its agent's board, and takes it off the board", async () => {
    let tasks = [task("t_1", "Fix the backup"), task("t_2", "Write docs")];
    const api = server(
      () => tasks,
      () => {
        // The agent's board no longer lists it once archived.
        tasks = tasks.filter((t) => t.id !== "t_1");
        return json(200, { ok: true, task: { id: "t_1", status: "archived" } });
      },
    );
    render(<App />);
    const dialog = await openCard("Fix the backup");

    // A clearly labelled action, which doesn't remove anything by itself.
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove from board" }));
    expect(api.removals).toHaveLength(0);
    expect(within(dialog).getByText("Remove this task from the board?")).toBeTruthy();

    // Cancel backs out without a request.
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(api.removals).toHaveLength(0);
    expect(within(dialog).queryByText("Remove this task from the board?")).toBeNull();

    fireEvent.click(within(dialog).getByRole("button", { name: "Remove from board" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    await waitFor(() => expect(screen.queryByRole("button", { name: "Fix the backup" })).toBeNull());
    expect(api.removals).toEqual([{ url: "api/tasks/bob/t_1/status", body: { status: "archived" } }]);
    // The card can go before the dialog closes (a board read can drop it first).
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByRole("button", { name: "Write docs" })).toBeTruthy();
  });

  it("keeps a removed card hidden when a poll that started before the removal lists it", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let tasks = [task("t_1", "Fix the backup"), task("t_2", "Write docs")];
    // Board reads answer right away, unless `hold` parks them.
    let hold = false;
    const parked: Array<() => void> = [];
    const api = server(
      () => tasks,
      () => {
        tasks = tasks.filter((t) => t.id !== "t_1");
        return json(200, { ok: true, task: { id: "t_1", status: "archived" } });
      },
    );
    const answer = api.fetchMock.getMockImplementation()!;
    api.fetchMock.mockImplementation(async (input, init) => {
      if (String(input) === "api/board" && hold) {
        const listed = board(tasks);
        await new Promise<void>((resolve) => parked.push(resolve));
        return json(200, listed);
      }
      return answer(input, init);
    });
    render(<App />);
    const dialog = await openCard("Fix the backup");

    // The 15-second poll starts, still listing the card, and is slow.
    hold = true;
    act(() => vi.advanceTimersByTime(15000));
    await waitFor(() => expect(parked).toHaveLength(1));
    hold = false;

    fireEvent.click(within(dialog).getByRole("button", { name: "Remove from board" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Fix the backup" })).toBeNull());

    // The old poll lands after the removal: the card doesn't come back.
    await act(async () => parked[0]!());
    await act(async () => {});
    expect(screen.queryByRole("button", { name: "Fix the backup" })).toBeNull();
    expect(screen.getByRole("button", { name: "Write docs" })).toBeTruthy();

    // A later poll that still lists it (say it was restored) is believed again.
    tasks = [task("t_1", "Fix the backup"), task("t_2", "Write docs")];
    act(() => vi.advanceTimersByTime(15000));
    expect(await screen.findByRole("button", { name: "Fix the backup" })).toBeTruthy();
  });

  it("shows why the removal failed and keeps the card until then", async () => {
    let release: (r: Response) => void = () => {};
    const tasks = [task("t_1", "Fix the backup")];
    const api = server(
      () => tasks,
      () =>
        new Promise<Response>((resolve) => {
          release = resolve;
        }),
    );
    render(<App />);
    const dialog = await openCard("Fix the backup");
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove from board" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(api.removals).toHaveLength(1));

    // Still waiting on the agent: the card is not hidden prematurely.
    expect(screen.getByRole("button", { name: "Fix the backup" })).toBeTruthy();
    expect(screen.getByRole("dialog")).toBeTruthy();

    await act(async () => release(json(502, { error: "unreachable: connection refused" })));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain("Couldn't remove the task");
    expect(alert.textContent).toContain("unreachable: connection refused");
    expect(screen.getByRole("button", { name: "Fix the backup" })).toBeTruthy();
    // Back to the plain action, to retry.
    expect(within(dialog).getByRole("button", { name: "Remove from board" })).toBeTruthy();
  });

  it("reports a network failure the same way", async () => {
    const tasks = [task("t_1", "Fix the backup")];
    server(
      () => tasks,
      () => Promise.reject(new TypeError("Failed to fetch")),
    );
    render(<App />);
    const dialog = await openCard("Fix the backup");
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove from board" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain("Failed to fetch");
    expect(screen.getByRole("button", { name: "Fix the backup" })).toBeTruthy();
  });
});