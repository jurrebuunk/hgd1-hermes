"""Temporary MCP proxy: drops invalid outputSchemas from tools/list. See README.md.

Hermes's MCP SDK (mcp-types 2.3.0, spec 2025-11-25 models) rejects a whole
tools/list when one tool's outputSchema root is not type "object", e.g. GitHub's
nullable ["object", "null"]. This forwards everything to Bifrost unchanged,
except that it removes such outputSchemas from tools/list results.
"""
import http.client
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

UPSTREAM = urlsplit(os.environ.get("UPSTREAM", "http://api.bifrost.svc.cluster.local"))
LISTEN = int(os.environ.get("LISTEN_PORT", "8090"))
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "host"}


def fix_message(msg):
    tools = msg.get("result", {}).get("tools") if isinstance(msg, dict) else None
    for tool in tools or []:
        schema = tool.get("outputSchema")
        if schema is not None and (not isinstance(schema, dict) or schema.get("type") != "object"):
            del tool["outputSchema"]
    return msg


def fix_body(body, content_type):
    if "text/event-stream" in content_type:
        lines = []
        for line in body.decode().split("\n"):
            if line.startswith("data:") and '"outputSchema"' in line:
                line = "data: " + json.dumps(fix_message(json.loads(line[5:])))
            lines.append(line)
        return "\n".join(lines).encode()
    data = json.loads(body)
    return json.dumps([fix_message(m) for m in data] if isinstance(data, list) else fix_message(data)).encode()


class Proxy(BaseHTTPRequestHandler):
    def forward(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            req = json.loads(body) if body else {}
            reqs = req if isinstance(req, list) else [req]
            lists_tools = any(isinstance(r, dict) and r.get("method") == "tools/list" for r in reqs)
        except ValueError:
            lists_tools = False
        conn = http.client.HTTPConnection(UPSTREAM.hostname, UPSTREAM.port or 80, timeout=600)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        conn.request(self.command, self.path, body=body or None, headers=headers)
        resp = conn.getresponse()
        out = {k: v for k, v in resp.getheaders() if k.lower() not in HOP}
        self.send_response(resp.status)
        for k, v in out.items():
            self.send_header(k, v)
        if lists_tools and resp.status == 200:
            data = fix_body(resp.read(), resp.getheader("Content-Type", ""))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:  # stream as-is (SSE included), ending the body by closing the connection
            self.send_header("Connection", "close")
            self.end_headers()
            while chunk := resp.read1(65536):
                self.wfile.write(chunk)
                self.wfile.flush()
            self.close_connection = True
        conn.close()

    do_GET = do_POST = do_DELETE = forward

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("127.0.0.1", LISTEN), Proxy).serve_forever()
