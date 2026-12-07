import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const task = (agent: string, id: string, title: string, person: string | null, status = "todo") => ({
  id,
  title,
  status,
  agent,
  assignee: person ?? "default",
  person,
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
  const tasks = [task("bitch", "t_1", "Call the ISP", "jurre"), task("bob", "t_2", "Bump flatwork", null)];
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
          people_board: "bitch",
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
  it("shows a person's card as theirs, kept by the people board's agent, and filters on Me", async () => {
    server();
    render(<App />);
    const card = (await screen.findByRole("button", { name: "Call the ISP" })).closest(".board-card") as HTMLElement;
    expect(within(card).getByText("jurre (you)")).toBeTruthy();
    expect(within(card).getByText("kept by bitch")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: /Me/ }));
    expect(screen.getByRole("button", { name: "Call the ISP" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Bump flatwork" })).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: /bob/ }));
    expect(screen.queryByRole("button", { name: "Call the ISP" })).toBeNull();
    expect(screen.getByRole("button", { name: "Bump flatwork" })).toBeTruthy();
  });

  it("creates a task for an agent, waiting in triage", async () => {
    const posts = server({ "api/tasks": { ok: true, agent: "bob", task: { id: "t_9", status: "triage" } } });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = screen.getByRole("dialog");

    // Nothing is sent without a title.
    fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    expect(posts).toHaveLength(0);

    fireEvent.change(within(dialog).getByLabelText("Title"), { target: { value: "Write the CalDAV plugin" } });
    fireEvent.change(within(dialog).getByLabelText("For"), { target: { value: "agent:bob" } });
    fireEvent.change(within(dialog).getByLabelText("Priority"), { target: { value: "2" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Wait in triage/ }));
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
          triage: true,
          assignee: { kind: "agent", name: "bob" },
        },
      },
    ]);
    expect(await screen.findByText("Created t_9 on bob's board.")).toBeTruthy();
  });

  it("creates a task for someone not on the board yet by username", async () => {
    const posts = server({ "api/tasks": { ok: true, agent: "bitch", task: { id: "t_8" } } });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Title"), { target: { value: "Review the plan" } });
    fireEvent.change(within(dialog).getByLabelText("For"), { target: { value: "other" } });
    fireEvent.change(within(dialog).getByLabelText("Username"), { target: { value: "Not Valid" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    expect(posts).toHaveLength(0);
    fireEvent.change(within(dialog).getByLabelText("Username"), { target: { value: "rinze" } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));
    });
    expect((posts[0]!.body as { assignee: unknown }).assignee).toEqual({ kind: "person", name: "rinze" });
  });

  it("reassigns on the same board right away", async () => {
    const posts = server({ "api/tasks/bitch/t_1": { ok: true, agent: "bitch", task: { id: "t_1" } } });
    render(<App />);
    const dialog = await openCard("Call the ISP");
    await act(async () => {
      fireEvent.change(within(dialog).getByLabelText("Assignee"), { target: { value: "agent:bitch" } });
    });
    expect(posts).toEqual([{ url: "api/tasks/bitch/t_1", body: { assignee: { kind: "agent", name: "bitch" } } }]);
  });

  it("asks before moving a task to another board, then says where it went", async () => {
    const posts = server({
      "api/tasks/bob/t_2": { ok: true, agent: "bitch", task: { id: "t_7" }, moved_from: "bob/t_2" },
    });
    render(<App />);
    const dialog = await openCard("Bump flatwork");
    fireEvent.change(within(dialog).getByLabelText("Assignee"), { target: { value: "person:jurre" } });
    expect(posts).toHaveLength(0);
    expect(within(dialog).getByText("Move to bitch's board?")).toBeTruthy();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Move it" }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2", body: { assignee: { kind: "person", name: "jurre" } } }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("Bump flatwork moved to bitch's board as t_7.")).toBeTruthy();
  });

  it("asks before moving to another board for a typed username too", async () => {
    const posts = server({
      "api/tasks/bob/t_2": { ok: true, agent: "bitch", task: { id: "t_6" }, moved_from: "bob/t_2" },
    });
    render(<App />);
    const dialog = await openCard("Bump flatwork");
    fireEvent.change(within(dialog).getByLabelText("Assignee"), { target: { value: "other" } });
    fireEvent.change(within(dialog).getByLabelText("Username"), { target: { value: "rinze" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Assign" }));
    expect(posts).toHaveLength(0);
    expect(within(dialog).getByText("Move to bitch's board?")).toBeTruthy();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Move it" }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2", body: { assignee: { kind: "person", name: "rinze" } } }]);
  });

  it("assigns a typed username on the same board right away", async () => {
    const posts = server({ "api/tasks/bitch/t_1": { ok: true, agent: "bitch", task: { id: "t_1" } } });
    render(<App />);
    const dialog = await openCard("Call the ISP");
    fireEvent.change(within(dialog).getByLabelText("Assignee"), { target: { value: "other" } });
    fireEvent.change(within(dialog).getByLabelText("Username"), { target: { value: "rinze" } });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Assign" }));
    });
    expect(posts).toEqual([{ url: "api/tasks/bitch/t_1", body: { assignee: { kind: "person", name: "rinze" } } }]);
  });

  it("changes the priority", async () => {
    const posts = server({ "api/tasks/bob/t_2": { ok: true, agent: "bob", task: { id: "t_2" } } });
    render(<App />);
    const dialog = await openCard("Bump flatwork");
    await act(async () => {
      fireEvent.change(within(dialog).getByLabelText("Priority"), { target: { value: "3" } });
    });
    expect(posts).toEqual([{ url: "api/tasks/bob/t_2", body: { priority: 3 } }]);
  });
});
