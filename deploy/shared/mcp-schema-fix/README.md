# mcp-schema-fix (temporary workaround)

**What:** a tiny proxy sidecar (`proxy.py`, standard-library Python) between Hermes
and Bifrost's MCP gateway. Agents point their MCP servers at
`http://127.0.0.1:8090/mcp/<slug>` instead of Bifrost directly. It forwards every
request unchanged, except for two things Hermes's MCP SDK doesn't do yet:

1. In `tools/list` results it removes any tool `outputSchema` whose root is not
   `type: "object"`.
2. On `tools/call` it adds the `Mcp-Param-<name>` headers that tools ask for with
   `"x-mcp-header": "<name>"` on a parameter (learned from `tools/list`). GitHub
   requires them (`owner`, `repo` on 40 of its tools) and otherwise answers
   `header mismatch: missing Mcp-Param-owner header`. Bifrost forwards them
   because the `GitHub_Remote` MCP client allows them in `allowed_extra_headers`
   (set in the Bifrost dashboard).

**Global routes:** `MCP_ALIASES` (in `sidecar.yaml`) maps a route to a Bifrost
Virtual MCP for every agent: `github=bitch-github` sends `/mcp/github` to
`/mcp/bitch-github`. Agents use `http://127.0.0.1:8090/mcp/github`, so which
Virtual MCP they share is set in one place. Every agent's virtual key must be
granted that Virtual MCP in Bifrost (`Hermes-bitch` and `Hermes-bob` are).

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

**Remove it** once a Hermes release both loads GitHub's tool list and sends
`Mcp-Param-*` headers itself (check: point an agent at Bifrost directly, look for
"validation errors for ListToolsResult" in `/opt/data/logs/gateway.log`, and try
a call with `owner`/`repo`, e.g. reading an issue):
1. Delete this folder.
2. Delete `- mcp-schema-fix` from `../kustomization.yaml`.
3. In each agent's `config.yaml`, change MCP URLs from
   `http://127.0.0.1:8090/mcp/<route>` to
   `http://api.bifrost.svc.cluster.local/mcp/<slug>`, with the Virtual MCP slug
   from `MCP_ALIASES` (`/mcp/github` -> `/mcp/bitch-github`), or move the global
   route to its replacement.
