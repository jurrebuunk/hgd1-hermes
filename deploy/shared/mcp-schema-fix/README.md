# mcp-schema-fix (temporary workaround)

**What:** a tiny proxy sidecar (`proxy.py`, standard-library Python) between Hermes
and Bifrost's MCP gateway. Agents point their MCP servers at
`http://127.0.0.1:8090/mcp/<slug>` instead of Bifrost directly. It forwards every
request unchanged, except that in `tools/list` results it removes any tool
`outputSchema` whose root is not `type: "object"`. Tool calls are untouched.

**Why:** Hermes uses the Python MCP SDK 2.3.0, whose strict spec 2025-11-25
models (`mcp_types/_v2025_11_25`) require an `outputSchema` root of
`type: "object"`. GitHub's official MCP server declares nullable outputs
(`["object", "null"]`, or `oneOf` with `null`) on 33 of its 48 tools. Hermes then
rejects the **whole** tool list and parks the server, so no GitHub tools at all.
Other MCP clients don't validate this and work fine. Hermes doesn't need output
schemas to call tools.

Upstream, still open on 2026-12-01 (neither covers `["object", "null"]` fully):
- https://github.com/NousResearch/hermes-agent/pull/101804 (drop one bad tool
  instead of the whole server)
- https://github.com/NousResearch/hermes-agent/pull/142842 (repair schemas with a
  missing `type`)

**Remove it** once a Hermes release loads GitHub's tool list on its own (check:
point an agent at Bifrost directly and look for "failed initial connection" /
"validation errors for ListToolsResult" in `/opt/data/logs/gateway.log`):
1. Delete this folder.
2. Delete `- mcp-schema-fix` from `../kustomization.yaml`.
3. In each agent's `config.yaml`, change MCP URLs from
   `http://127.0.0.1:8090/mcp/<slug>` back to
   `http://api.bifrost.svc.cluster.local/mcp/<slug>`.
