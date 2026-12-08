// Your phone: the board in Calendar and Reminders over CalDAV (board/dav.py).
// One tap downloads an iPhone profile with a new app password; by hand, the
// server, username and an app password shown once. Every device can be
// revoked.
import { useCallback, useEffect, useState } from "react";
import { Alert, Badge, Button, Card, Icon, Spinner } from "@flatwork-ui/react";
import { age } from "./shared";

type Device = { id: string; name: string; created_at: number; last_used: number | null };
type PhoneList = {
  name: string;
  displayname: string;
  color: string;
  readonly: boolean;
  kind: "me" | "person" | "agent" | "routines";
  props?: Record<string, string>;
};
type Devices = { devices: Device[]; server: string; username: string; enabled: boolean; lists?: PhoneList[] };
type Created = { device: Device; server: string; username: string; password: string; profile: string };

function deviceName(): string {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Macintosh/.test(ua)) return "Mac";
  return "Phone";
}

function download(profile: string) {
  const url = URL.createObjectURL(new Blob([profile], { type: "application/x-apple-aspen-config" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "kanban.mobileconfig";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

export function PhonePage({ narrow }: { agents?: string[]; narrow: boolean }) {
  const [data, setData] = useState<Devices | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"profile" | "manual" | null>(null);
  const [downloaded, setDownloaded] = useState(false);
  const [manual, setManual] = useState<Created | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fetch("api/devices", { cache: "no-store", credentials: "same-origin" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setData(await r.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const post = async (url: string, body: unknown) => {
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(payload.error || `HTTP ${r.status}`);
    return payload;
  };

  const create = async (how: "profile" | "manual") => {
    setBusy(how);
    setError(null);
    try {
      const created: Created = await post("api/devices", { name: deviceName() });
      if (how === "profile") {
        download(created.profile);
        setDownloaded(true);
      } else {
        setManual(created);
      }
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const revoke = async (id: string) => {
    setError(null);
    try {
      await post(`api/devices/${id}/revoke`, {});
      setRevoking(null);
      if (manual?.device.id === id) setManual(null);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  // The lists as the phone gets them: each its own colour (or the one set on
  // the phone), so they can be told apart and hidden one by one.
  const describe = (l: PhoneList) =>
    l.kind === "me"
      ? "Your tasks. New events and reminders here become your tasks."
      : l.kind === "person"
        ? `${l.displayname}'s tasks. Add one here to give it to them.`
        : l.kind === "agent"
          ? `Add one here to give ${l.name} a task (it waits in triage).`
          : "Recurring jobs. Read only.";
  const lists = (data?.lists ?? []).map((l) => ({
    key: l.name,
    name: l.props?.["D:displayname"] || l.displayname,
    does: describe(l),
    color: (l.props?.["ICAL:calendar-color"] || l.color).slice(0, 7),
    dashed: l.readonly,
    round: l.kind === "me" || l.kind === "person",
    access: l.readonly ? "Read only" : "Calendar + Reminders",
  }));

  return (
    <main className="board-main phone-main">
      <div className="phone-col">
        <div className="phone-head">
          <h1 className="fw-t-title">Tasks on your iPhone</h1>
          <p className="fw-t-caption">Calendar shows what has a start time; Reminders shows every task. Nothing alerts you unless you add an alert yourself.</p>
        </div>

        {error && (
          <Alert tone="error" title="That didn't work" onDismiss={() => setError(null)}>
            {error}
          </Alert>
        )}
        {!data && !error && (
          <div className="sessions-loading">
            <Spinner label="Loading" />
          </div>
        )}
        {data && !data.enabled && <Alert tone="warning">Phones aren't set up on this board (no people database).</Alert>}

        {data?.enabled && (
          <>
            <Card className="phone-card">
              <h2 className="phone-h2">Add to this iPhone</h2>
              <p className="fw-t-body phone-p">
                Downloads a profile that adds the account to Calendar and Reminders, with a new app password for this phone.
              </p>
              <Button size="lg" className="phone-block" loading={busy === "profile"} leadingIcon={<Icon name="download" />} onClick={() => create("profile")}>
                Download profile
              </Button>
              {downloaded ? (
                <Alert tone="success">Profile downloaded. Open Settings › Profile Downloaded › Install to finish.</Alert>
              ) : (
                <p className="fw-help phone-p">Then open Settings › Profile Downloaded › Install.</p>
              )}
            </Card>

            <details className="fw-card phone-card phone-manual">
              <summary className="phone-h2">Set it up by hand instead</summary>
              <ol className="fw-t-body phone-steps">
                <li>Settings › Calendar › Accounts › Add Account › Other</li>
                <li>Add CalDAV Account, and fill in:</li>
              </ol>
              <dl className="phone-dl">
                <dt className="fw-t-muted">Server</dt>
                <dd className="fw-t-mono">{data.server}</dd>
                <dt className="fw-t-muted">User name</dt>
                <dd className="fw-t-mono">{data.username}</dd>
                <dt className="fw-t-muted">Password</dt>
                <dd>
                  {manual ? (
                    <span className="phone-password">
                      <code className="fw-t-mono">{manual.password}</code>
                      <Button size="sm" variant="ghost" iconOnly aria-label="Copy password" onClick={() => navigator.clipboard?.writeText(manual.password)}>
                        <Icon name="content_copy" />
                      </Button>
                    </span>
                  ) : (
                    <Button size="sm" variant="secondary" loading={busy === "manual"} onClick={() => create("manual")}>
                      Make an app password
                    </Button>
                  )}
                </dd>
              </dl>
              {manual && <p className="fw-help phone-p">Shown only now. Revoke it below if you lose it.</p>}
            </details>

            <section className="phone-section">
              <h2 className="fw-t-label">What you'll see</h2>
              <ul className="phone-list">
                {lists.map((l) => (
                  <li key={l.key}>
                    <span
                      aria-hidden="true"
                      className={l.dashed ? "phone-swatch phone-swatch-job" : "phone-swatch"}
                      style={{ background: l.dashed ? "transparent" : l.color, borderColor: l.color, borderRadius: l.round ? 999 : 3 }}
                    />
                    <span className="phone-list-text">
                      <span className="panel-strong">{l.name}</span>
                      <span className="fw-t-muted board-tiny">{l.does}</span>
                    </span>
                    <Badge>{l.access}</Badge>
                  </li>
                ))}
              </ul>
              <p className="fw-help phone-p">
                Each list has its own colour; hide any of them in Calendar (Calendars) or Reminders. A colour or name you
                change on the phone is kept. Moving a reminder to another list hands the task over; deleting it takes it off
                the board.
              </p>
            </section>

            <section className="phone-section">
              <h2 className="fw-t-label">App passwords</h2>
              {data.devices.length === 0 && <p className="fw-t-caption phone-p">None yet.</p>}
              {data.devices.map((d) => (
                <div key={d.id} className="phone-device">
                  <Icon name={d.name === "Mac" ? "laptop_mac" : "mobile"} />
                  <span className="phone-list-text">
                    <span className="panel-strong">{d.name}</span>
                    <span className="fw-t-muted board-tiny">
                      {d.last_used ? `Last synced ${age(d.last_used)} ago` : "Not used yet"} · added {age(d.created_at)} ago
                    </span>
                  </span>
                  {revoking === d.id ? (
                    <span className="phone-revoke">
                      <Button size="sm" variant="secondary" onClick={() => setRevoking(null)}>
                        Cancel
                      </Button>
                      <Button size="sm" variant="danger" onClick={() => revoke(d.id)}>
                        Revoke
                      </Button>
                    </span>
                  ) : (
                    <Button size="sm" variant="ghost" className="panel-remove" onClick={() => setRevoking(d.id)}>
                      Revoke
                    </Button>
                  )}
                </div>
              ))}
              {revoking && <p className="fw-help phone-p">That device stops syncing right away.</p>}
            </section>
          </>
        )}
        {narrow && <div className="phone-bottom-space" />}
      </div>
    </main>
  );
}
