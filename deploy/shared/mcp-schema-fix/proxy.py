"""Temporary MCP proxy between Hermes and Bifrost. See README.md.

Hermes's MCP SDK (mcp-types 2.3.0, spec 2025-11-25) falls short of GitHub's MCP
server in two ways; everything else is forwarded unchanged:
1. It rejects a whole tools/list when one tool's outputSchema root is not
   type "object" (GitHub's nullable ["object", "null"]): those are dropped.
2. It doesn't send the Mcp-Param-<name> headers GitHub requires for parameters
   annotated "x-mcp-header": "<name>": they're added to tools/call requests,
   from the annotations seen in tools/list.
"""
import http.client
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

UPSTREAM = urlsplit(os.environ.get("UPSTREAM", "http://api.bifrost.svc.cluster.local"))
LISTEN = int(os.environ.get("LISTEN_PORT", "8090"))
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "host"}
PARAM_HEADERS = {}  # tool name -> {argument: Mcp-Param-* header suffix}
# Global MCP routes: MCP_ALIASES="github=bitch-github,..." sends /mcp/github to
# Bifrost's Virtual MCP /mcp/bitch-github for every agent, so agents name the
# route and the shared component picks the Virtual MCP.
ALIASES = dict(
    pair.split("=", 1) for pair in os.environ.get("MCP_ALIASES", "").replace(" ", "").split(",") if "=" in pair)


def upstream_path(path):
    parts = path.split("/", 3)  # "", "mcp", "<slug>", rest
    if len(parts) >= 3 and parts[1] == "mcp" and parts[2].split("?")[0] in ALIASES:
        slug, _, query = parts[2].partition("?")
        parts[2] = ALIASES[slug] + (f"?{query}" if query else "")
    return "/".join(parts)


def fix_message(msg):
    tools = msg.get("result", {}).get("tools") if isinstance(msg, dict) else None
    for tool in tools or []:
        props = (tool.get("inputSchema") or {}).get("properties") or {}
        PARAM_HEADERS[tool.get("name")] = {
            arg: spec["x-mcp-header"] for arg, spec in props.items()
            if isinstance(spec, dict) and isinstance(spec.get("x-mcp-header"), str)}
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
            reqs = [r for r in (req if isinstance(req, list) else [req]) if isinstance(r, dict)]
        except ValueError:
            reqs = []
        lists_tools = any(r.get("method") == "tools/list" for r in reqs)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        for r in reqs:
            if r.get("method") == "tools/call":
                params = r.get("params") or {}
                args = params.get("arguments") or {}
                for arg, name in PARAM_HEADERS.get(params.get("name"), {}).items():
                    if isinstance(args.get(arg), (str, int, float, bool)):
                        headers["Mcp-Param-" + name] = str(args[arg])
        conn = http.client.HTTPConnection(UPSTREAM.hostname, UPSTREAM.port or 80, timeout=600)
        conn.request(self.command, upstream_path(self.path), body=body or None, headers=headers)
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
