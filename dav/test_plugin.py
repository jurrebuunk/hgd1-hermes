"""The Radicale plugins against a fake board: python3 dav/test_plugin.py -v
(needs radicale installed; CI's dav-image workflow runs it).

A fake board API (as board/dav.py serves it) runs on loopback; Radicale runs
with the plugins and the real config; the tests speak CalDAV to it.
"""
import base64
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
TODO = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\nBEGIN:VTODO\r\nUID:{uid}\r\n"
        "DTSTAMP:20261208T090000Z\r\nSUMMARY:{title}\r\nEND:VTODO\r\nEND:VCALENDAR\r\n")
SEEN = []
META = {}
ITEMS = {"jurre": {"p_1.ics": TODO.format(uid="p_1", title="Swap the UPS battery")}, "bob": {}}


class FakeBoard(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n).decode() if n else ""

    def handle_any(self):
        path = self.path
        body = self.body() if self.command in ("POST", "PUT") else ""
        SEEN.append((self.command, path))
        if path == "/auth":
            given = json.loads(body)
            return self.reply(200, {"ok": given == {"user": "jurre", "password": "app-pass"}})
        if path == "/collections/jurre":
            return self.reply(200, {"collections": [
                {"name": "jurre", "displayname": "Jurre", "color": "#34C759", "readonly": False, "props": META.get("jurre", {})},
                {"name": "bob", "displayname": "bob", "color": "#0A84FF", "readonly": False, "props": META.get("bob", {})},
                {"name": "routines-bob", "displayname": "bob: routines", "color": "#0A84FF", "readonly": True,
                 "props": META.get("routines-bob", {})}]})
        m = re.fullmatch(r"/meta/jurre/([\w-]+)", path)
        if m and self.command == "PUT":
            META[m.group(1)] = {k: v for k, v in json.loads(body)["props"].items() if k == "ICAL:calendar-color"}
            return self.reply(200, {"props": META[m.group(1)]})
        m = re.fullmatch(r"/items/jurre/([\w-]+)(?:/(.+))?", path)
        if m:
            board, href = m.groups()
            items = ITEMS.setdefault(board, {})
            if self.command == "GET":
                return self.reply(200, {"items": [{"href": h, "ics": t, "modified": 1796720000} for h, t in items.items()]})
            if self.command == "PUT":
                if board.startswith("routines-"):
                    return self.reply(403, {"error": "read-only"})
                items[href] = body
                return self.reply(201, {"href": href})
            if self.command == "DELETE":
                items.pop(href, None)
                return self.reply(204, {})
        m = re.fullmatch(r"/move/jurre/(\w+)/(.+)", path)
        if m:
            board, href = m.groups()
            ITEMS.setdefault(json.loads(body)["to"], {})[href] = ITEMS[board].pop(href)
            return self.reply(200, {"href": href})
        return self.reply(404, {"error": "not found"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


BOARD = ThreadingHTTPServer(("127.0.0.1", 0), FakeBoard)
threading.Thread(target=BOARD.serve_forever, daemon=True).start()
PORT = free_port()
RADICALE = subprocess.Popen(
    [sys.executable, "-m", "radicale", "--config", os.path.join(HERE, "config"), "--server-hosts", f"127.0.0.1:{PORT}"],
    env={**os.environ, "PYTHONPATH": HERE, "KANBAN_DAV_API": f"http://127.0.0.1:{BOARD.server_address[1]}"},
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(100):
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
        break
    except OSError:
        time.sleep(0.1)


def dav(method, path, body=None, password="app-pass", headers=None, prefix="/dav"):
    """A request as Traefik passes it on: under /dav, with X-Forwarded-For."""
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    auth = base64.b64encode(f"jurre:{password}".encode()).decode()
    conn.request(method, prefix + path, body=body.encode() if body else None,
                 headers={"Authorization": f"Basic {auth}", "X-Forwarded-For": "10.0.0.1",
                          "X-Forwarded-Proto": "https", **(headers or {})})
    r = conn.getresponse()
    return r.status, r.read().decode()


PROPFIND = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            "<d:prop><d:displayname/><d:resourcetype/><c:supported-calendar-component-set/></d:prop></d:propfind>")


class Plugin(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        RADICALE.terminate()

    def test_login_with_an_app_password_only(self):
        self.assertEqual(dav("PROPFIND", "/jurre/", PROPFIND, password="wrong", headers={"Depth": "0"})[0], 401)
        self.assertEqual(dav("PROPFIND", "/jurre/", PROPFIND, headers={"Depth": "0"})[0], 207)

    def test_the_lists_come_from_the_board(self):
        status, xml = dav("PROPFIND", "/jurre/", PROPFIND, headers={"Depth": "1"})
        self.assertEqual(status, 207)
        for name in ("Jurre", "bob", "bob: routines"):
            self.assertIn(f"<displayname>{name}</displayname>", xml)
        self.assertIn('name="VTODO"', xml)
        # Phones can't make lists of their own.
        self.assertGreaterEqual(dav("MKCALENDAR", "/jurre/new/")[0], 400)

    def test_items_read_written_moved_and_deleted_through_the_board(self):
        status, text = dav("GET", "/jurre/jurre/p_1.ics")
        self.assertEqual(status, 200)
        self.assertIn("Swap the UPS battery", text)
        status, _ = dav("PUT", "/jurre/jurre/new-1.ics", TODO.format(uid="new-1", title="Buy cable ties"),
                        headers={"Content-Type": "text/calendar"})
        self.assertIn(status, (201, 204))
        self.assertIn(("PUT", "/items/jurre/jurre/new-1.ics"), SEEN)
        status, _ = dav("MOVE", "/jurre/jurre/new-1.ics",
                        headers={"Destination": f"http://127.0.0.1:{PORT}/dav/jurre/bob/new-1.ics"})
        self.assertIn(status, (201, 204))
        self.assertIn("new-1.ics", ITEMS["bob"])
        self.assertEqual(dav("DELETE", "/jurre/bob/new-1.ics")[0], 200)
        self.assertNotIn("new-1.ics", ITEMS["bob"])
        # The board refuses: the phone gets an error, nothing is stored here.
        self.assertGreaterEqual(dav("PUT", "/jurre/routines-bob/x.ics", TODO.format(uid="x", title="x"),
                                    headers={"Content-Type": "text/calendar"})[0], 400)

    def test_served_under_dav_and_found_from_well_known(self):
        status, xml = dav("PROPFIND", "/jurre/", PROPFIND, headers={"Depth": "1"})
        self.assertIn("<href>/dav/jurre/jurre/</href>", xml)
        # A phone given only the host name asks /.well-known/caldav first.
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        conn.request("PROPFIND", "/.well-known/caldav", headers={"X-Forwarded-For": "10.0.0.1"})
        r = conn.getresponse()
        self.assertEqual((r.status, r.getheader("Location")), (301, "/dav/"))

    def test_a_colour_set_on_the_phone_is_kept_by_the_board(self):
        patch = ('<?xml version="1.0"?><d:propertyupdate xmlns:d="DAV:" xmlns:a="http://apple.com/ns/ical/">'
                 "<d:set><d:prop><a:calendar-color>#FF2D55FF</a:calendar-color></d:prop></d:set></d:propertyupdate>")
        self.assertEqual(dav("PROPPATCH", "/jurre/bob/", patch)[0], 207)
        self.assertEqual(META.get("bob"), {"ICAL:calendar-color": "#FF2D55FF"})
        find = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:a="http://apple.com/ns/ical/">'
                "<d:prop><a:calendar-color/></d:prop></d:propfind>")
        self.assertIn("#FF2D55FF", dav("PROPFIND", "/jurre/bob/", find, headers={"Depth": "0"})[1])

    def test_someone_elses_lists_are_not_there(self):
        self.assertIn(dav("PROPFIND", "/rinze/", PROPFIND, headers={"Depth": "1"})[0], (403, 404))


if __name__ == "__main__":
    unittest.main()
