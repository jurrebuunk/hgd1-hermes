// What the board and sessions pages share: agent avatars, times, phone layout.
import { useEffect, useState } from "react";
import { Avatar } from "@flatwork-ui/react";

// Phones get the mobile design: one list at a time, a tab bar at the bottom.
export const narrowQuery = "(max-width: 720px)";

// Agents are square, people round. One look per agent, in AGENTS order: the first filled with the accent, the
// rest outlined in a status colour, so agents with the same initial differ.
export const AGENT_STYLES = [
  { background: "var(--fw-accent)", borderColor: "var(--fw-accent)", color: "var(--fw-on-accent)" },
  { background: "var(--fw-surface-2)", borderColor: "var(--fw-border-strong)", color: "var(--fw-heading)" },
  { background: "var(--fw-info-bg)", borderColor: "var(--fw-info-border)", color: "var(--fw-heading)" },
  { background: "var(--fw-success-bg)", borderColor: "var(--fw-success-border)", color: "var(--fw-heading)" },
  { background: "var(--fw-warning-bg)", borderColor: "var(--fw-warning-border)", color: "var(--fw-heading)" },
];

export function AgentAvatar({ agent, index, size }: { agent: string; index: number; size?: "sm" | "md" }) {
  return (
    <Avatar size={size ?? "sm"} square aria-hidden="true" style={AGENT_STYLES[index % AGENT_STYLES.length]}>
      {agent.slice(0, 1).toUpperCase()}
    </Avatar>
  );
}

export function initials(name: string): string {
  return name
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");
}

export function age(ts: number | null): string {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

export const when = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleString() : "");

export function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(() => matchMedia(narrowQuery).matches);
  useEffect(() => {
    const mq = matchMedia(narrowQuery);
    const update = () => setNarrow(mq.matches);
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  return narrow;
}

// The page, from the address: #/calendar, #/sessions, #/phone, else the board.
export type Route = "board" | "calendar" | "sessions" | "phone";
const routeOf = (hash: string): Route => {
  const page = hash.replace(/^#\/?/, "");
  return page === "sessions" || page === "calendar" || page === "phone" ? page : "board";
};

export function useRoute(): Route {
  const [route, setRoute] = useState(() => routeOf(location.hash));
  useEffect(() => {
    const update = () => setRoute(routeOf(location.hash));
    addEventListener("hashchange", update);
    return () => removeEventListener("hashchange", update);
  }, []);
  return route;
}
