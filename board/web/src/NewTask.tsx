// New task: a title, a description, and a row of chips for who it's for,
// where it starts, priority and tag. A line says what will happen.
import { useEffect, useState } from "react";
import { Alert, Button, Dialog, Icon, Popover } from "@flatwork-ui/react";
import { personLabel, type Assignee, type Directory } from "./Assign";
import { AssigneeList, PriorityButtons, StatusList, WhoAvatar, statusInfo } from "./TaskPanel";

// Where a new task starts; board.py's POST /api/tasks "start".
export type Start = "triage" | "todo" | "ready";
const STARTS: Start[] = ["triage", "todo", "ready"];

export type CreateFn = (task: {
  title: string;
  body: string;
  tenant: string;
  priority: number;
  start: Start;
  assignee: Assignee;
}) => Promise<string | null>;

export function NewTaskDialog({
  open,
  dir,
  picture,
  onCreate,
  onClose,
}: {
  open: boolean;
  dir: Directory;
  picture: string;
  onCreate: CreateFn;
  onClose: () => void;
}) {
  const first: Assignee | null =
    dir.peopleOn && dir.me ? { kind: "person", name: dir.me } : dir.agents[0] ? { kind: "agent", name: dir.agents[0] } : null;
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [who, setWho] = useState<Assignee | null>(first);
  const [start, setStart] = useState<Start>("todo");
  const [priority, setPriority] = useState(0);
  const [tenant, setTenant] = useState("");
  const [pop, setPop] = useState<"who" | "start" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tried, setTried] = useState(false);

  // A fresh form each time it opens.
  useEffect(() => {
    if (!open) return;
    setTitle("");
    setBody("");
    setWho(first);
    setStart("todo");
    setPriority(0);
    setTenant("");
    setPop(null);
    setError(null);
    setTried(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const isAgent = who?.kind === "agent";
  const help = !who
    ? "Pick who it's for."
    : isAgent
      ? start === "ready"
        ? `${who.name} starts on it as soon as it's created.`
        : `Goes on ${who.name}'s board in ${statusInfo(start).name}.`
      : who.name === dir.me
        ? "Goes on your board. No agent starts it."
        : `Goes on ${who.name}'s board. No agent starts it.`;

  const submit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    setTried(true);
    if (!title.trim() || !who) return;
    setBusy(true);
    setError(null);
    const err = await onCreate({ title: title.trim(), body, tenant: tenant.trim(), priority, start, assignee: who });
    setBusy(false);
    if (err) setError(err);
  };

  const chip = (children: React.ReactNode, label: string) => (
    <button type="button" className="nt-chip" aria-label={label}>
      {children}
    </button>
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="New task"
      className="nt-dialog"
      footer={
        <>
          <span className="fw-t-caption nt-help">{help}</span>
          <Button variant="secondary" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="new-task" loading={busy}>
            Create task
          </Button>
        </>
      }
    >
      <form id="new-task" className="nt-form" onSubmit={submit} noValidate>
        {error && (
          <Alert tone="error" title="Couldn't create the task" onDismiss={() => setError(null)}>
            {error}
          </Alert>
        )}
        <label className="nt-title">
          <span className="nt-hidden">Title</span>
          <input
            type="text"
            value={title}
            maxLength={300}
            placeholder="What needs doing?"
            aria-invalid={tried && !title.trim() ? true : undefined}
            onChange={(e) => setTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submit();
            }}
            autoFocus
          />
        </label>
        {tried && !title.trim() && <span className="fw-field-error">A title is needed.</span>}
        <label className="nt-body">
          <span className="nt-hidden">Description</span>
          <textarea
            rows={3}
            value={body}
            placeholder="Add a description: context, links, what done looks like"
            onChange={(e) => setBody(e.target.value)}
          />
        </label>

        <div className="nt-chips">
          <Popover
            trigger={chip(
              who ? (
                <>
                  <WhoAvatar who={who} dir={dir} picture={picture} />
                  {who.kind === "person" ? personLabel(who.name, dir.me) : who.name}
                  <Icon name="keyboard_arrow_down" size={16} />
                </>
              ) : (
                <>
                  <Icon name="person_add" size={16} />
                  Assign
                </>
              ),
              who ? `For: ${who.name}` : "Pick who it's for",
            )}
            open={pop === "who"}
            onOpenChange={(o) => setPop(o ? "who" : null)}
            label="Assign to"
            className="panel-pop panel-pop-wide"
          >
            <AssigneeList
              dir={dir}
              current={who}
              fromBoard={null}
              picture={picture}
              onPick={(a) => {
                setWho(a);
                setPop(null);
              }}
            />
          </Popover>

          <Popover
            trigger={chip(
              <>
                <span className="board-dot" style={{ background: statusInfo(start).dot }} />
                {statusInfo(start).name}
                <Icon name="keyboard_arrow_down" size={16} />
              </>,
              `Start in: ${statusInfo(start).name}`,
            )}
            open={pop === "start"}
            onOpenChange={(o) => setPop(o ? "start" : null)}
            label="Start in"
            className="panel-pop"
          >
            <div className="fw-menu-label">Start in</div>
            <StatusList
              statuses={STARTS}
              current={start}
              onPick={(s) => {
                setStart(s as Start);
                setPop(null);
              }}
            />
          </Popover>

          <PriorityButtons value={priority} onChange={setPriority} compact />

          <label className="nt-chip nt-tag">
            <Icon name="sell" size={16} />
            <span className="nt-hidden">Tag</span>
            <input value={tenant} maxLength={64} placeholder="tag" onChange={(e) => setTenant(e.target.value)} />
          </label>
        </div>
      </form>
    </Dialog>
  );
}
