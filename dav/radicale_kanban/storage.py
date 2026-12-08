"""Radicale storage that is the kanban board: nothing is kept here.

Every request goes to the board's loopback API (board/dav.py, KANBAN_DAV_API):
a person's principal holds one calendar per board they may see (their own,
each colleague's, each agent's, and each agent's read-only routines), and each calendar's items
are that board's tasks as iCalendar. Uploads, deletes and moves become the
board's own operations. The calendars themselves come from the board, so
phones can't create, rename or delete them (MKCALENDAR is refused).
"""
import contextlib
import email.utils
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request

from radicale import item as radicale_item
from radicale import storage

API = os.environ.get("KANBAN_DAV_API", "http://127.0.0.1:8652")
_local = threading.local()


class BoardError(ValueError):
    """The board refused (Radicale answers 400 for a ValueError)."""


def api(method, path, body=None, text=None):
    data, headers = None, {}
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    elif text is not None:
        data, headers["Content-Type"] = text.encode(), "text/calendar; charset=utf-8"
    request = urllib.request.Request(API + urllib.parse.quote(path), method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("error")
        except ValueError:
            detail = error.reason
        raise BoardError(f"board: HTTP {error.code}: {detail}") from None


def http_date(ts):
    return email.utils.formatdate(ts or 0, usegmt=True)


class Collection(storage.BaseCollection):
    def __init__(self, storage_, path, meta=None):
        self._storage = storage_
        self._path = path
        self._meta = meta
        self._cache = None

    @property
    def path(self):
        return self._path

    # A calendar: user/board. The root and the principal have no meta.
    def _board(self):
        parts = self._path.split("/")
        return (parts[0], parts[1]) if len(parts) == 2 else (None, None)

    def _fetch(self):
        if self._cache is None:
            user, board = self._board()
            self._cache = api("GET", f"/items/{user}/{board}").get("items", []) if board else []
        return self._cache

    def _item(self, raw):
        return radicale_item.Item(collection=self, href=raw["href"], text=raw["ics"],
                                  last_modified=http_date(raw.get("modified")))

    def get_all(self):
        for raw in self._fetch():
            yield self._item(raw)

    def get_multi(self, hrefs):
        by_href = {raw["href"]: raw for raw in self._fetch()}
        for href in hrefs:
            raw = by_href.get(href)
            yield href, (self._item(raw) if raw else None)

    def upload(self, href, item):
        user, board = self._board()
        if not board:
            raise BoardError("not a calendar")
        old = dict(self.get_multi([href])).get(href)
        api("PUT", f"/items/{user}/{board}/{href}", text=item.serialize())
        self._cache = None
        new = dict(self.get_multi([href])).get(href)
        # Not on the board's list (e.g. done long ago): what the phone sent.
        return (new or radicale_item.Item(collection=self, href=href, text=item.serialize())), old

    def delete(self, href=None):
        user, board = self._board()
        if not board or href is None:
            raise BoardError("lists come from the board and can't be deleted")
        api("DELETE", f"/items/{user}/{board}/{href}")
        self._cache = None

    def get_meta(self, key=None):
        meta = {}
        if self._meta is not None:
            meta = {"tag": "VCALENDAR", "D:displayname": self._meta["displayname"],
                    "ICAL:calendar-color": self._meta.get("color") or "#5AA9E6",
                    "C:supported-calendar-component-set": "VEVENT" if self._meta.get("readonly") else "VEVENT,VTODO",
                    "C:calendar-description": "read-only" if self._meta.get("readonly") else "kanban.buunk.org"}
            # What this person's phone set (colour, name, order) wins.
            meta.update(self._meta.get("props") or {})
        return meta if key is None else meta.get(key)

    def set_meta(self, props):
        """A phone changed a list's colour, name or order: kept by the
        board, per person, so it sticks and shows on their other devices."""
        user, board = self._board()
        if not board:
            return
        kept = api("PUT", f"/meta/{user}/{board}", body={"props": dict(props)}).get("props", {})
        if self._meta is not None:
            self._meta = {**self._meta, "props": kept}

    @property
    def last_modified(self):
        return http_date(max((raw.get("modified") or 0 for raw in self._fetch()), default=0))


class Storage(storage.BaseStorage):
    def discover(self, path, depth="0", child_context_manager=None, user_groups=set()):
        parts = [p for p in path.strip("/").split("/") if p]
        user = getattr(_local, "user", "")
        if not parts:
            yield Collection(self, "")
            if depth != "0" and user:
                yield Collection(self, user)
            return
        if parts[0] != user:
            return
        lists = {c["name"]: c for c in api("GET", f"/collections/{user}").get("collections", [])}
        if len(parts) == 1:
            yield Collection(self, user)
            if depth != "0":
                for name, meta in lists.items():
                    yield Collection(self, f"{user}/{name}", meta)
            return
        meta = lists.get(parts[1])
        if meta is None:
            return
        collection = Collection(self, f"{user}/{parts[1]}", meta)
        if len(parts) == 2:
            yield collection
            if depth != "0":
                yield from collection.get_all()
            return
        if len(parts) == 3:
            item = dict(collection.get_multi([parts[2]])).get(parts[2])
            if item is not None:
                yield item

    def move(self, item, to_collection, to_href):
        user, board = item.collection._board()
        _, to_board = to_collection._board()
        if not board or not to_board:
            raise BoardError("can only move between lists")
        api("POST", f"/move/{user}/{board}/{item.href}", body={"to": to_board})

    def move_collection(self, collection, to_path):
        raise BoardError("lists come from the board")

    def create_collection(self, href, items=None, props=None):
        raise BoardError("lists come from the board; add a task to one of them instead")

    @contextlib.contextmanager
    def acquire_lock(self, mode, user="", *args, **kwargs):
        _local.user = user
        try:
            yield
        finally:
            _local.user = ""

    def verify(self):
        return True
