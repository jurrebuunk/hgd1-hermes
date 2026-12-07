// People and agents as assignees: who a card is for, the picker, and the
// New task dialog. People's tasks live on one agent's board (board.py's
// PEOPLE_BOARD), assigned to their username; no agent starts them.
import { useEffect, useState } from "react";
import { Alert, Avatar, Button, Checkbox, Dialog, Field, Input, Select, Textarea } from "@flatwork-ui/react";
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
  // The agent keeping people's tasks; none means no people.
  peopleBoard: string | null;
};

export const personLabel = (name: string, me: string) => (name === me ? `${name} (you)` : name);

// A native select of everyone: people first, then agents, then "Someone
// else…", which shows a username field.
export function AssigneeSelect({
  dir,
  value,
  onChange,
  id,
  disabled,
  label,
}: {
  dir: Directory;
  value: string;
  onChange: (value: string) => void;
  id?: string;
  disabled?: boolean;
  label?: string;
}) {
  const people = dir.peopleBoard ? [...new Set([dir.me, ...dir.people].filter(Boolean))] : [];
  return (
    <Select id={id} aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      {people.length > 0 && (
        <optgroup label="People">
          {people.map((p) => (
            <option key={p} value={`person:${p}`}>
              {personLabel(p, dir.me)}
            </option>
          ))}
          <option value={OTHER}>Someone else…</option>
        </optgroup>
      )}
      <optgroup label="Agents">
        {dir.agents.map((a) => (
          <option key={a} value={`agent:${a}`}>
            {a}
          </option>
        ))}
      </optgroup>
    </Select>
  );
}

export type CreateFn = (task: {
  title: string;
  body: string;
  tenant: string;
  priority: number;
  triage: boolean;
  assignee: Assignee;
}) => Promise<string | null>;

export function NewTaskDialog({
  open,
  dir,
  onCreate,
  onClose,
}: {
  open: boolean;
  dir: Directory;
  onCreate: CreateFn;
  onClose: () => void;
}) {
  const first = dir.peopleBoard && dir.me ? `person:${dir.me}` : dir.agents[0] ? `agent:${dir.agents[0]}` : "";
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [who, setWho] = useState(first);
  const [other, setOther] = useState("");
  const [priority, setPriority] = useState(0);
  const [tenant, setTenant] = useState("");
  const [triage, setTriage] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tried, setTried] = useState(false);

  // A fresh form each time it opens.
  useEffect(() => {
    if (!open) return;
    setTitle("");
    setBody("");
    setWho(first);
    setOther("");
    setPriority(0);
    setTenant("");
    setTriage(false);
    setError(null);
    setTried(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const assignee: Assignee | null = who === OTHER ? (usernameOk(other) ? { kind: "person", name: other } : null) : assigneeOf(who);
  const toAgent = assignee?.kind === "agent";
  const help = !assignee
    ? ""
    : toAgent
      ? triage
        ? `Waits in ${assignee.name}'s triage until you move it to Ready.`
        : `${assignee.name} starts on it right away.`
      : `Kept on ${dir.peopleBoard}'s board for ${assignee.name}. No agent starts it.`;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (!title.trim() || !assignee) return;
    setBusy(true);
    setError(null);
    const err = await onCreate({ title: title.trim(), body, tenant, priority, triage: toAgent && triage, assignee });
    setBusy(false);
    if (err) setError(err);
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="New task"
      footer={
        <>
          <Button variant="secondary" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="new-task" loading={busy}>
            Create task
          </Button>
        </>
      }
    >
      <form id="new-task" className="board-form" onSubmit={submit} noValidate>
        {error && (
          <Alert tone="error" title="Couldn't create the task" onDismiss={() => setError(null)}>
            {error}
          </Alert>
        )}
        <Field label="Title" error={tried && !title.trim() ? "What needs doing?" : undefined}>
          <Input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} placeholder="What needs doing?" autoFocus />
        </Field>
        <Field label="Description" optional>
          <Textarea rows={3} value={body} onChange={(e) => setBody(e.target.value)} placeholder="Context, links, what done looks like" />
        </Field>
        <Field label="For" help={help}>
          <AssigneeSelect dir={dir} value={who} onChange={setWho} />
        </Field>
        {who === OTHER && (
          <Field label="Username" error={tried && !usernameOk(other) ? "Their sign-in name, lowercase" : undefined}>
            <Input mono value={other} onChange={(e) => setOther(e.target.value.trim())} placeholder="username" />
          </Field>
        )}
        <div className="board-form-row">
          <Field label="Priority">
            <Select value={priority} onChange={(e) => setPriority(Number(e.target.value))}>
              {PRIORITIES.map(([v, label]) => (
                <option key={v} value={v}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Tag" optional>
            <Input mono value={tenant} maxLength={64} onChange={(e) => setTenant(e.target.value)} placeholder="ops, repo, home…" />
          </Field>
        </div>
        {toAgent && (
          <Checkbox
            label="Wait in triage"
            description="The agent doesn't start until you move it to Ready."
            checked={triage}
            onChange={(e) => setTriage(e.target.checked)}
          />
        )}
      </form>
    </Dialog>
  );
}

// Hermes dispatches higher first; 0 is the default (no badge).
export const PRIORITIES: Array<[number, string]> = [
  [0, "Normal"],
  [1, "P1"],
  [2, "P2"],
  [3, "P3 · urgent"],
];

// "jurre (you) · kept by bitch" or the agent's name.
export function AssigneeLabel({ person, agent, me }: { person: string | null; agent: string; me: string }) {
  if (!person) return <>{agent}</>;
  return (
    <span className="board-person">
      <span>{personLabel(person, me)}</span>
      <span className="fw-t-muted board-tiny">kept by {agent}</span>
    </span>
  );
}
