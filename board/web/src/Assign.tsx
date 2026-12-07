// People and agents as assignees: who a card is for. People's tasks live on one agent's board (board.py's
// PEOPLE_BOARD), assigned to their username; no agent starts them.
import { useState } from "react";
import { Avatar } from "@flatwork-ui/react";
import { initials } from "./shared";

// What board.py's POST /api/tasks and /api/tasks/<agent>/<id> take.
export type Assignee = { kind: "agent" | "person"; name: string };

// A select value: "agent:bob", "person:jurre", or OTHER (type a username).
export const OTHER = "other";
export const valueOf = (a: Assignee) => `${a.kind}:${a.name}`;
export function assigneeOf(value: string): Assignee | null {
  const [kind, ...rest] = value.split(":");
  const name = rest.join(":");
  return (kind === "agent" || kind === "person") && name ? { kind, name } : null;
}
// Keycloak usernames, as board.py accepts them.
export const usernameOk = (s: string) => /^[a-z0-9][a-z0-9._-]{0,63}$/.test(s);

// Round, like the signed-in user's; agents are square (AgentAvatar).
export function PersonAvatar({ name, picture, size }: { name: string; picture?: string; size?: "sm" | "md" }) {
  const [failed, setFailed] = useState(false);
  return (
    <Avatar size={size ?? "sm"} aria-hidden="true" className="board-user-avatar">
      {picture && !failed ? (
        <img src={picture} alt="" referrerPolicy="no-referrer" onError={() => setFailed(true)} />
      ) : (
        initials(name) || "?"
      )}
    </Avatar>
  );
}

export type Directory = {
  // The signed-in person's username, if known.
  me: string;
  people: string[];
  agents: string[];
  // People have their own boards (board.py's people store).
  peopleOn: boolean;
};

export const personLabel = (name: string, me: string) => (name === me ? `${name} (you)` : name);

// Hermes dispatches higher first; 0 is the default (no badge).
export const PRIORITIES: Array<[number, string]> = [
  [0, "Normal"],
  [1, "P1"],
  [2, "P2"],
  [3, "P3 · urgent"],
];

// Whose board a person's task is on: their own, or (0.7) an agent's.
export const boardText = (board: string, person: string, me: string) =>
  board !== person ? `kept by ${board}` : person === me ? "your board" : `${person}'s board`;

// "jurre (you) · your board" or the agent's name.
export function AssigneeLabel({ person, agent, me }: { person: string | null; agent: string; me: string }) {
  if (!person) return <>{agent}</>;
  return (
    <span className="board-person">
      <span>{personLabel(person, me)}</span>
      <span className="fw-t-muted board-tiny">{boardText(agent, person, me)}</span>
    </span>
  );
}
