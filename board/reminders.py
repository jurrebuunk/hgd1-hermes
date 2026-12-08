"""Reminders for people's tasks, sent as bitch in each person's Matrix DM.

bitch has no clock of her own (no cron) and only talks through Brainstem's
replies, so the board, which keeps the times, sends the reminders, as her
Matrix account, in the DM she already has with the person. Brainstem's DM
input ignores bitch's own messages, so a reminder starts no run; bitch still
sees it in the chat's history.

  now     when the ticker moves a person's "start at" task to ready:
          "⏰ Now: Swap the UPS battery (09:00–10:00)"
  digest  once a day from DIGEST_HOUR (local time), per person with open
          tasks due today or overdue: one message listing them

Each reminder is sent once (people.Store.remind). A person is
@<username>:<DOMAIN>. Off when REMIND_HOMESERVER or REMIND_TOKEN is unset.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HOMESERVER = os.environ.get("REMIND_HOMESERVER", "").rstrip("/")
TOKEN = os.environ.get("REMIND_TOKEN", "")
DOMAIN = os.environ.get("REMIND_DOMAIN", "buunk.org")
TZ = ZoneInfo(os.environ.get("REMIND_TZ", "Europe/Amsterdam"))
DIGEST_HOUR = int(os.environ.get("REMIND_DIGEST_HOUR", "8"))
BOARD_URL = os.environ.get("BOARD_URL", "https://kanban.buunk.org")

_me = None
_rooms = {}


def enabled():
    return bool(HOMESERVER and TOKEN)


def matrix(method, path, body=None):
    request = urllib.request.Request(
        HOMESERVER + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read() or b"{}")


def user_of(person):
    return f"@{person}:{DOMAIN}"


def dm_room(person):
    """The DM between bitch and the person: from bitch's m.direct, joined."""
    global _me
    user = user_of(person)
    if user in _rooms:
        return _rooms[user]
    if _me is None:
        _me = matrix("GET", "/_matrix/client/v3/account/whoami")["user_id"]
    try:
        direct = matrix("GET", f"/_matrix/client/v3/user/{urllib.parse.quote(_me)}/account_data/m.direct")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            direct = {}
        else:
            raise
    joined = set(matrix("GET", "/_matrix/client/v3/joined_rooms").get("joined_rooms", []))
    room = next((r for r in direct.get(user, []) if r in joined), None)
    if room:
        _rooms[user] = room
    return room


def send(person, text, html):
    room = dm_room(person)
    if not room:
        raise RuntimeError(f"no DM with {user_of(person)} (bitch's m.direct has none she's in)")
    txn = f"board-{time.time_ns()}"
    matrix("PUT", f"/_matrix/client/v3/rooms/{urllib.parse.quote(room)}/send/m.room.message/{txn}",
           {"msgtype": "m.text", "body": text, "format": "org.matrix.custom.html", "formatted_body": html})


def clock(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


def esc(text):
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(person):
    return f'<a href="{BOARD_URL}/#/">{esc(person)}\'s board</a>'


def now_text(title, start, end):
    span = f"{clock(start)}–{clock(end)}" if end else clock(start)
    text = f"⏰ Now: {title} ({span})"
    return text, f"⏰ Now: <b>{esc(title)}</b> ({span})"


def digest_text(person, due_today, overdue):
    lines, html = [], []
    for title, when in overdue:
        lines.append(f"• {title} (was due {when})")
        html.append(f"<li><b>{esc(title)}</b> (was due {esc(when)})</li>")
    for title, when in due_today:
        lines.append(f"• {title} (due {when})")
        html.append(f"<li><b>{esc(title)}</b> (due {esc(when)})</li>")
    head = "📋 Due today" if due_today and not overdue else "📋 Due today and overdue" if due_today else "📋 Overdue"
    return (f"{head}:\n" + "\n".join(lines),
            f"{head}:<ul>{''.join(html)}</ul>{link(person)}")


def due_label(start, today):
    local = datetime.fromtimestamp(start, TZ)
    if local.date() == today and (local.hour, local.minute) not in ((23, 59), (0, 0)):
        return local.strftime("%H:%M")
    return "today" if local.date() == today else local.strftime("%a %-d %b")


def digests(store, tasks, now=None):
    """Once a day per person, from DIGEST_HOUR: open tasks due today or
    earlier. tasks: the merged board's cards. Returns what was sent."""
    now = time.time() if now is None else now
    local = datetime.fromtimestamp(now, TZ)
    if local.hour < DIGEST_HOUR:
        return []
    today = local.date()
    end_of_today = datetime.combine(today + timedelta(days=1), datetime.min.time(), TZ).timestamp()
    by_person = {}
    for t in tasks:
        s = t.get("schedule")
        if t.get("board_kind") != "person" or not s or s.get("kind") != "due" or t.get("status") == "done":
            continue
        if s["start"] >= end_of_today:
            continue
        lists = by_person.setdefault(t["agent"], ([], []))
        overdue = datetime.fromtimestamp(s["start"], TZ).date() < today
        lists[1 if overdue else 0].append((t.get("title") or t["id"], due_label(s["start"], today)))
    sent = []
    for person, (due_today, overdue) in sorted(by_person.items()):
        key = f"digest:{today.isoformat()}"
        if store.reminded(person, "", key):
            continue
        text, html = digest_text(person, due_today, overdue)
        send(person, text, html)
        store.remind(person, "", key)
        sent.append(("digest", person, len(due_today) + len(overdue)))
    return sent


def now_reminder(store, person, task_id, title, schedule):
    key = f"now:{schedule['start']}"
    if store.reminded(person, task_id, key):
        return None
    text, html = now_text(title or task_id, schedule["start"], schedule.get("end"))
    send(person, text, html)
    store.remind(person, task_id, key)
    return ("now", person, task_id)
