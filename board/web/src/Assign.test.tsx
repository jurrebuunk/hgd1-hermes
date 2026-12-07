import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const task = (agent: string, id: string, title: string, person: string | null, status = "todo", kind = "agent") => ({
  id,
  title,
  status,
  agent,
  assignee: person ?? "default",
  person,
  board_kind: kind,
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

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Post = { url: string; body: unknown };

function server(answers: Record<string, unknown> = {}) {
  const posts: Post[] = [];
  const tasks = [
    // Kept on bitch's board, as 0.7 did (until migrated).
    task("bitch", "t_1", "Call the ISP", "jurre"),
    task("bob", "t_2", "Bump flatwork", null),
    // On jurre's own board.
    task("jurre", "p_1", "Swap the UPS battery", "jurre", "todo", "person"),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        posts.push({ url, body: JSON.parse(String(init.body)) });
        return json(200, answers[url] ?? { ok: true });
      }
      if (url === "api/board")
        return json(200, {
          agents: [
            { name: "bitch", ok: true, error: null },
            { name: "bob", ok: true, error: null },
          ],
          columns: ["triage", "todo", "ready", "done"],
          tasks,
          people: true,
          people_boards: ["jurre"],
        });
      if (url === "api/me") return json(200, { name: "Jurre", username: "jurre", email: "", picture: "" });
      return json(404, { error: "not found" });
    }),
  );
  return posts;
}

const openCard = async (title: string) => {
  fireEvent.click(await screen.findByRole("button", { name: title }));
  return screen.getByRole("dialog");
};

describe("people and agents", () => {
  it("shows a person's card on their own board, and filters on Me", async () => {
    server();
    render(<App />);
    const card = (await screen.findByRole("button", { name: "Swap the UPS battery" })).closest(".board-card") as HTMLElement;
    expect(within(card).getByText("jurre (you)")).toBeTruthy();
    expect(within(card).getByText("your board")).toBeTruthy();
    // One still kept on an agent's board says so.
    const old = (await screen.findByRole("button", { name: "Call the ISP" })).closest(".board-card") as HTMLElement;
    expect(within(old).getByText("kept by bitch")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: /Me/ }));
    expect(screen.getByRole("button", { name: "Swap the UPS battery" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Call the ISP" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Bump flatwork" })).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: /bob/ }));
    expect(screen.queryByRole("button", { name: "Call the ISP" })).toBeNull();
    expect(screen.getByRole("button", { name: "Bump flatwork" })).toBeTruthy();
  });

  it("creates a task for an agent, starting in triage", async () => {
    const posts = server({ "api/tasks": { ok: true, agent: "bob", task: { id: "t_9", status: "triage" } } });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = screen.getByRole("dialog");

    // Nothing is sent without a title.
    fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    expect(posts).toHaveLength(0);

    fireEvent.change(within(dialog).getByLabelText("Title"), { target: { value: "Write the CalDAV plugin" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "For: jurre" }));
    fireEvent.click(screen.getByRole("option", { name: /^bob/ }));
    // The line under the form says what happens.
    expect(within(dialog).getByText("Goes on bob's board in Todo.")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Start in: Todo" }));
    fireEvent.click(screen.getByRole("option", { name: /^Triage/ }));
    fireEvent.click(within(dialog).getByRole("radio", { name: "Medium" }));
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    });
    expect(posts).toEqual([
      {
        url: "api/tasks",
        body: {
          title: "Write the CalDAV plugin",
          body: "",
          tenant: "",
          priority: 2,
          start: "triage",
          assignee: { kind: "agent", name: "bob" },
        },
      },
    ]);
    expect(await screen.findByText("Created t_9 on bob's board.")).toBeTruthy();
  });

  it("creates a task for someone not on the board yet by typing their username", async () => {
    const posts = server({ "api/tasks": { ok: true, agent: "bitch", task: { id: "t_8" } } });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Title"), { target: { value: "Review the plan" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "For: jurre" }));
    fireEvent.change(screen.getByLabelText("Find a person or agent, or type a username"), { target: { value: "Not Valid" } });
    expect(screen.queryByRole("option", { name: /Assign to/ })).toBeNull();
    fireEvent.change(screen.getByLabelText("Find a person or agent, or type a username"), { target: { value: "rinze" } });
    fireEvent.click(screen.getByRole("option", { name: /^Assign to rinze/ }));
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    });
    expect((posts[0]!.body as { assignee: unknown }).assignee).toEqual({ kind: "person", name: "rinze" });
  });

  it("reassigns on the same board right away, with an undo", async () => {
    const posts = server({ "api/tasks/bitch/t_1": { ok: true, agent: "bitch", task: { id: "t_1" } } });
    render(<App />);
    const panel = await openCard("Call the ISP");
    fireEvent.click(within(panel).getByRole("button", { name: "Assignee: jurre (you)" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("option", { name: /^bitch/ }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bitch/t_1", body: { assignee: { kind: "agent", name: "bitch" } } }]);
    expect(within(panel).getByText("Assigned to bitch.")).toBeTruthy();
    await act(async () => {
      fireEvent.click(within(panel).getByRole("button", { name: "Undo" }));
    });
    expect(posts[1]).toEqual({ url: "api/tasks/bitch/t_1", body: { assignee: { kind: "person", name: "jurre" } } });
  });

  it("asks before moving a task to another board, then says where it went", async () => {
    const posts = server({
      "api/tasks/bob/t_2": { ok: true, agent: "jurre", task: { id: "p_7" }, moved_from: "bob/t_2" },
    });
    render(<App />);
    const panel = await openCard("Bump flatwork");
    fireEvent.click(within(panel).getByRole("button", { name: "Assignee: bob" }));
    const option = screen.getByRole("option", { name: /^jurre \(you\)/ });
    expect(option.textContent).toContain("other board");
    fireEvent.click(option);
    expect(posts).toHaveLength(0);
    expect(screen.getByText("Move to your board?")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Move to jurre" }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2", body: { assignee: { kind: "person", name: "jurre" } } }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("Bump flatwork moved to jurre's board as p_7.")).toBeTruthy();
  });

  it("asks before moving to another board for a typed username too", async () => {
    const posts = server({
      "api/tasks/bob/t_2": { ok: true, agent: "rinze", task: { id: "p_6" }, moved_from: "bob/t_2" },
    });
    render(<App />);
    const panel = await openCard("Bump flatwork");
    fireEvent.click(within(panel).getByRole("button", { name: "Assignee: bob" }));
    fireEvent.change(screen.getByLabelText("Find a person or agent, or type a username"), { target: { value: "rinze" } });
    fireEvent.click(screen.getByRole("option", { name: /^Assign to rinze/ }));
    expect(posts).toHaveLength(0);
    expect(screen.getByText("Move to rinze's board?")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Move to rinze" }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2", body: { assignee: { kind: "person", name: "rinze" } } }]);
  });

  it("changes the status from its menu", async () => {
    const posts = server({ "api/tasks/bob/t_2/status": { ok: true, task: { id: "t_2", status: "ready" } } });
    render(<App />);
    const panel = await openCard("Bump flatwork");
    fireEvent.click(within(panel).getByRole("button", { name: "Status: Todo" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("option", { name: /^Ready/ }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2/status", body: { status: "ready" } }]);
  });

  it("changes the priority with one click", async () => {
    const posts = server({ "api/tasks/bob/t_2": { ok: true, agent: "bob", task: { id: "t_2" } } });
    render(<App />);
    const panel = await openCard("Bump flatwork");
    await act(async () => {
      fireEvent.click(within(panel).getByRole("radio", { name: "Urgent" }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2", body: { priority: 3 } }]);
    expect(within(panel).getByText("Priority urgent.")).toBeTruthy();
  });
});
