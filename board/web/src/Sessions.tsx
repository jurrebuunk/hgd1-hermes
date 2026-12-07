// The sessions page: every agent's sessions, and which ones it is working in
// now. Metadata only: what was said stays in the agent (the intake never
// passes it on).
import { useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  Icon,
  SegmentedControl,
  Select,
  Spinner,
  Switch,
  Table,
  type BadgeTone,
  type IconName,
} from "@flatwork-ui/react";
import { AgentAvatar, age, when } from "./shared";

// GET /api/sessions (board.py).
export type Session = {
  id: string;
  source: string | null;
  title: string | null;
  model: string | null;
  started_at: number | null;
  ended_at: number | null;
  end_reason: string | null;
  last_active: number | null;
  message_count: number | null;
  tool_call_count: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: number | null;
  actual_cost_usd: number | null;
  parent_session_id: string | null;
  state: "working" | "idle" | "ended";
  task_id: string | null;
};
export type AgentSessions = {
  name: string;
  ok: boolean;
  error: string | null;
  sessions: Session[];
  has_more: boolean;
  offset: number;
};
export type SessionsData = { agents: AgentSessions[]; now: number };

const PAGE = 50; // board.py's SESSION_PAGE

// Where a session came from, by Hermes's source; anything new shows as is.
type Source = { label: string; icon: IconName };
const SOURCES: Record<string, Source> = {
  kanban: { label: "Board task", icon: "view_kanban" },
  api_server: { label: "API", icon: "hub" },
  cron: { label: "Cron job", icon: "repeat" },
  cli: { label: "Terminal", icon: "terminal" },
  matrix: { label: "Matrix", icon: "chat" },
};
const sourceOf = (s: string | null): Source => SOURCES[s ?? ""] ?? { label: s || "Other", icon: "forum" };

const STATES: Record<Session["state"], { label: string; tone: BadgeTone }> = {
  working: { label: "Working", tone: "accent" },
  idle: { label: "Idle", tone: "success" },
  ended: { label: "Ended", tone: "neutral" },
};

// The working ones are counted wherever the page is (the nav's "live" badge).
export const workingCount = (data: SessionsData | null) =>
  (data?.agents ?? []).reduce((n, a) => n + a.sessions.filter((s) => s.state === "working").length, 0);

// 09:41 today, Sun 20:00 this week, else 3 Dec.
function shortTime(ts: number | null): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const now = new Date();
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return hm;
  if (now.getTime() - d.getTime() < 6 * 86400000) return `${d.toLocaleDateString([], { weekday: "short" })} ${hm}`;
  return d.toLocaleDateString([], { day: "numeric", month: "short" });
}

function tokens(s: Session): string {
  const n = (s.input_tokens ?? 0) + (s.output_tokens ?? 0);
  if (!n) return "—";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${Math.round(n / 1e3)}k`;
  return String(n);
}

const costOf = (s: Session) => s.actual_cost_usd ?? s.estimated_cost_usd;
const money = (n: number | null) => (n === null || n === undefined ? "—" : `$${n.toFixed(2)}`);

// Hermes reports a session, not its runs: how recently it moved is what
// "working" means here, not how long the session has been open.
function activeText(last: number | null, now: number): string {
  if (!last) return "active";
  const s = Math.max(0, Math.round(now - last));
  return s < 60 ? `active ${s}s ago` : `active ${Math.round(s / 60)}m ago`;
}

type Older = { sessions: Session[]; next: number; more: boolean; loading: boolean; error: string | null };

export function SessionsPage({
  data,
  error,
  agentIndex,
  narrow,
}: {
  data: SessionsData | null;
  error: string | null;
  agentIndex: Map<string, number>;
  narrow: boolean;
}) {
  const agents = data?.agents ?? [];
  const [picked, setPicked] = useState("all");
  const [source, setSource] = useState("all");
  const [showEnded, setShowEnded] = useState(true);
  const [older, setOlder] = useState<Record<string, Older>>({});

  // Phones show one agent at a time.
  const agentFilter = narrow && (picked === "all" || !agents.some((a) => a.name === picked)) ? (agents[0]?.name ?? "all") : picked;
  const sources = [...new Set(agents.flatMap((a) => a.sessions.map((s) => s.source ?? "")))].filter(Boolean).sort();

  const loadOlder = async (agent: AgentSessions) => {
    const before = older[agent.name];
    const offset = before?.next ?? agent.offset + PAGE;
    setOlder((o) => ({ ...o, [agent.name]: { ...(before ?? { sessions: [], next: offset, more: true }), loading: true, error: null } }));
    try {
      const r = await fetch(`api/sessions?agent=${encodeURIComponent(agent.name)}&offset=${offset}`, {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (r.redirected || r.status === 401 || r.status === 403) {
        location.reload();
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const page: SessionsData = await r.json();
      const got = page.agents[0];
      if (!got?.ok) throw new Error(got?.error || "no answer");
      setOlder((o) => ({
        ...o,
        [agent.name]: {
          sessions: [...(o[agent.name]?.sessions ?? []), ...got.sessions],
          next: offset + PAGE,
          more: got.has_more,
          loading: false,
          error: null,
        },
      }));
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setOlder((o) => ({ ...o, [agent.name]: { ...o[agent.name]!, loading: false, error: message } }));
    }
  };

  const now = data?.now ?? Date.now() / 1000;
  const startOfToday = new Date(new Date().toDateString()).getTime() / 1000;
  const shown = agents.filter((a) => agentFilter === "all" || a.name === agentFilter);

  return (
    <main className="board-main sessions-main">
      <div className="board-head">
        <div>
          <h1 className="fw-t-title">Sessions</h1>
          {!narrow && (
            <p className="fw-t-caption">
              Every conversation each agent has had, and which ones it is working in right now. Only the outline: what
              was said stays in the agent.
            </p>
          )}
        </div>
        <div className="sessions-controls">
          {agents.length > 0 && (
            <SegmentedControl
              label="Agent"
              value={agentFilter}
              onValueChange={setPicked}
              className={narrow ? "sessions-agent-filter" : undefined}
              options={[
                ...(narrow ? [] : [{ value: "all", label: "All agents" }]),
                ...agents.map((a) => ({
                  value: a.name,
                  label: (
                    <span className="board-filter">
                      {a.name}
                      {a.sessions.some((s) => s.state === "working") && (
                        <span className="sessions-live-dot" aria-label="working" />
                      )}
                    </span>
                  ),
                })),
              ]}
            />
          )}
          {!narrow && (
            <Select aria-label="Started from" value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="all">All sources</option>
              {sources.map((s) => (
                <option key={s} value={s}>
                  {sourceOf(s).label}
                </option>
              ))}
            </Select>
          )}
          <Switch label="Show ended" checked={showEnded} onChange={(e) => setShowEnded(e.target.checked)} />
        </div>
      </div>

      {error && (
        <Alert tone="error" title="Couldn't refresh the sessions">
          {error}. Retrying every 30 seconds.
        </Alert>
      )}
      {!data && !error && (
        <div className="sessions-loading">
          <Spinner label="Loading sessions" />
        </div>
      )}

      {shown.map((agent) => {
        const index = agentIndex.get(agent.name) ?? agents.indexOf(agent);
        const extra = older[agent.name];
        const firstIds = new Set(agent.sessions.map((s) => s.id));
        const all = [...agent.sessions, ...(extra?.sessions ?? []).filter((s) => !firstIds.has(s.id))];
        const bySource = all.filter((s) => source === "all" || s.source === source);
        const live = bySource.filter((s) => s.state === "working");
        const rows = bySource.filter((s) => s.state !== "working" && (showEnded || s.state !== "ended"));
        const today = all.filter((s) => (s.started_at ?? 0) >= startOfToday);
        const costs = today.map(costOf).filter((c): c is number => typeof c === "number");
        const working = all.filter((s) => s.state === "working").length;
        const more = extra ? extra.more : agent.has_more;
        return (
          <section key={agent.name} className="sessions-agent" aria-label={`${agent.name} sessions`}>
            <div className="sessions-agent-head">
              <AgentAvatar agent={agent.name} index={index} size="md" />
              <h2 className="sessions-agent-name">{agent.name}</h2>
              <Badge tone={working ? "accent" : "success"} dot>
                {working ? `Working in ${working} session${working > 1 ? "s" : ""}` : "Idle"}
              </Badge>
              <div className="sessions-stats">
                <Stat value={String(working)} label="working" />
                <Stat value={String(today.length) + (more && today.length === all.length ? "+" : "")} label="today" />
                {/* Hermes keeps one total per session, not spend per day: this is
                    what the sessions started today cost so far, and "+" while
                    older pages may hold more of them (#29). */}
                <Stat
                  value={costs.length ? money(costs.reduce((a, b) => a + b, 0)) + (more && today.length === all.length ? "+" : "") : "—"}
                  label="cost of today's sessions"
                />
              </div>
            </div>

            {!agent.ok && (
              <Alert tone="warning" title={`${agent.name} unreachable`}>
                {agent.error}
              </Alert>
            )}

            {live.length > 0 && (
              <div className="sessions-live">
                {live.map((s) => (
                  <Card key={s.id} className="sessions-live-card">
                    <span className="sessions-live-top">
                      <Spinner aria-hidden="true" />
                      <span className="sessions-live-label">Working now</span>
                      <span className="fw-t-mono fw-t-muted board-tiny sessions-push" title={when(s.started_at)}>
                        {activeText(s.last_active, now)} · open since {shortTime(s.started_at)}
                      </span>
                    </span>
                    <span className="sessions-live-title">{s.title || "(untitled)"}</span>
                    <span className="sessions-live-meta">
                      <Badge>
                        <Icon name={sourceOf(s.source).icon} size={14} />
                        {sourceOf(s.source).label}
                      </Badge>
                      {s.task_id && (
                        <a className="fw-badge fw-badge-accent sessions-task" href="#/">
                          {s.task_id}
                        </a>
                      )}
                      <span className="fw-t-mono fw-t-muted board-tiny sessions-push">
                        {s.message_count ?? 0} msgs · {s.tool_call_count ?? 0} tools
                      </span>
                    </span>
                  </Card>
                ))}
              </div>
            )}

            {narrow ? (
              <ul className="sessions-list">
                {rows.map((s) => (
                  <li key={s.id}>
                    <span className="sessions-list-top">
                      <Icon name={sourceOf(s.source).icon} size={16} />
                      <span className="sessions-list-title">{s.title || "(untitled)"}</span>
                      <Badge tone={STATES[s.state].tone}>{STATES[s.state].label}</Badge>
                    </span>
                    <span className="fw-t-mono fw-t-muted board-tiny sessions-list-meta">
                      <span>{sourceOf(s.source).label}</span>
                      <span>{shortTime(s.started_at)}</span>
                      <span>{s.message_count ?? 0} msgs</span>
                      <span>{tokens(s)} tok</span>
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              rows.length > 0 && (
                <div className="sessions-table">
                  <Table>
                    <thead>
                      <tr>
                        <th scope="col">State</th>
                        <th scope="col">Session</th>
                        <th scope="col">Started from</th>
                        <th scope="col">Started</th>
                        <th scope="col">Last active</th>
                        <th scope="col" className="fw-num">
                          Messages
                        </th>
                        <th scope="col" className="fw-num">
                          Tool calls
                        </th>
                        <th scope="col" className="fw-num">
                          Tokens
                        </th>
                        <th scope="col" className="fw-num">
                          Cost
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((s) => (
                        <tr key={s.id}>
                          <td>
                            <Badge tone={STATES[s.state].tone} dot>
                              {STATES[s.state].label}
                            </Badge>
                          </td>
                          <td>
                            <span className="sessions-cell-title">
                              <span className="sessions-title">{s.title || "(untitled)"}</span>
                              <span className="fw-t-mono fw-t-muted board-tiny">
                                {s.id.length > 18 ? `${s.id.slice(0, 18)}…` : s.id}
                                {s.parent_session_id ? " · sub-agent" : ""}
                              </span>
                            </span>
                          </td>
                          <td>
                            <span className="sessions-source">
                              <Icon name={sourceOf(s.source).icon} size={16} />
                              {sourceOf(s.source).label}
                            </span>
                          </td>
                          <td className="fw-mono" title={when(s.started_at)}>
                            {shortTime(s.started_at)}
                          </td>
                          <td className="fw-mono" title={when(s.last_active)}>
                            {s.last_active ? `${age(s.last_active)} ago` : ""}
                          </td>
                          <td className="fw-num">{s.message_count ?? 0}</td>
                          <td className="fw-num">{s.tool_call_count ?? 0}</td>
                          <td className="fw-num">{tokens(s)}</td>
                          <td className="fw-num">{money(costOf(s))}</td>
                        </tr>
                      ))}
                    </tbody>
                  </Table>
                </div>
              )
            )}

            {agent.ok && rows.length === 0 && live.length === 0 && (
              <div className="fw-t-caption board-empty">No sessions{showEnded ? "" : " that are still open"}</div>
            )}
            {extra?.error && (
              <Alert tone="error" title="Couldn't load older sessions">
                {extra.error}
              </Alert>
            )}
            {more && (
              <Button
                variant={narrow ? "secondary" : "ghost"}
                size="sm"
                className="sessions-more"
                loading={extra?.loading}
                onClick={() => loadOlder(agent)}
              >
                Show older sessions
              </Button>
            )}
          </section>
        );
      })}
    </main>
  );
}

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <div className="sessions-stat">
      <span className="fw-t-mono sessions-stat-value">{value}</span>
      <span className="fw-t-muted board-tiny">{label}</span>
    </div>
  );
}
