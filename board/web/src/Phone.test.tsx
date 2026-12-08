import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function server() {
  const posts: Array<{ url: string; body: unknown }> = [];
  let devices: Array<{ id: string; name: string; created_at: number; last_used: number | null }> = [{ id: "d_00000001", name: "iPhone", created_at: Date.now() / 1000 - 86400, last_used: Date.now() / 1000 - 240 }];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "POST") {
        posts.push({ url, body: JSON.parse(String(init.body)) });
        if (url === "api/devices") {
          const device = { id: "d_00000002", name: "Phone", created_at: Date.now() / 1000, last_used: null };
          devices = [...devices, device];
          return json(200, { device, server: "kanban.buunk.org", username: "jurre", password: "abc123-def456", profile: "<plist/>" });
        }
        if (url.endsWith("/revoke")) {
          devices = devices.filter((d) => !url.includes(d.id));
          return json(200, { ok: true });
        }
      }
      if (url === "api/devices")
        return json(200, {
          devices, server: "kanban.buunk.org", username: "jurre", enabled: true,
          lists: [
            { name: "jurre", displayname: "Jurre", color: "#34C759", readonly: false, kind: "me", props: {} },
            { name: "rinze", displayname: "Rinze", color: "#FF9500", readonly: false, kind: "person", props: {} },
            { name: "bob", displayname: "bob", color: "#0A84FF", readonly: false, kind: "agent", props: { "D:displayname": "Bob" } },
            { name: "routines-bob", displayname: "bob: routines", color: "#0A84FF", readonly: true, kind: "routines", props: {} },
          ],
        });
      if (url === "api/board") return json(200, { agents: [{ name: "bitch", ok: true, error: null }, { name: "bob", ok: true, error: null }], columns: [], tasks: [], people: true, people_boards: [] });
      if (url === "api/me") return json(200, { name: "Jurre", username: "jurre", email: "", picture: "" });
      return json(404, { error: "not found" });
    }),
  );
  return posts;
}

describe("your phone", () => {
  beforeEach(() => {
    location.hash = "#/phone";
  });
  afterEach(() => {
    location.hash = "";
  });

  it("downloads a profile with a new app password", async () => {
    const posts = server();
    const created = vi.fn(() => "blob:profile");
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Tasks on your iPhone" })).toBeTruthy();
    // The lists: mine, each colleague, each agent (as renamed on the phone),
    // each agent's read-only routines.
    for (const name of ["Jurre", "Rinze", "Bob", "bob: routines"]) expect(await screen.findByText(name)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Download profile" }));
    });
    expect(posts[0]!.url).toBe("api/devices");
    expect(created).toHaveBeenCalled();
    expect(click).toHaveBeenCalled();
    expect(await screen.findByText(/Profile downloaded/)).toBeTruthy();
  });

  it("shows a manual app password once, and revokes a device after asking", async () => {
    const posts = server();
    render(<App />);
    await screen.findByText("kanban.buunk.org");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Make an app password" }));
    });
    expect(screen.getByText("abc123-def456")).toBeTruthy();
    const device = (await screen.findByText("iPhone")).closest(".phone-device") as HTMLElement;
    fireEvent.click(within(device).getByRole("button", { name: "Revoke" }));
    expect(posts.filter((p) => p.url.endsWith("/revoke"))).toHaveLength(0);
    await act(async () => {
      fireEvent.click(within(device).getAllByRole("button", { name: "Revoke" }).at(-1)!);
    });
    expect(posts.at(-1)!.url).toBe("api/devices/d_00000001/revoke");
  });
});
