# External coordinator over MCP

AgentGraph exposes a local stdio tool server for an external GPT/Codex
coordinator. It uses the same `Platform` service as the UI, either through the
existing loopback HTTP API or as its standalone owner. It makes no model
requests and advertises no sampling, shell or external-network capability.

## Share the running UI backend (recommended)

Start the UI backend with an explicit private token file, then start the MCP
stdio proxy from the project directory:

```sh
python backend.py --repo /absolute/path/to/repository --port 8765 \
  --token-file /absolute/private/path/agentgraph.token
python -m orchestration.mcp_server --url http://127.0.0.1:8765 \
  --token-file /absolute/private/path/agentgraph.token
```

The backend writes the token with mode `0600`. The proxy reads that file
explicitly; it never requests a bootstrap token. Both UI and MCP then control
the **same scheduler and persistent state**. The proxy creates no second
`Platform`, SQLite connection, owner lock or worker pool. HTTP already records
Git audit events, so the proxy does not append duplicate events.

Only the literal loopback origin `http://127.0.0.1:PORT` is accepted. Hostnames,
credentials, non-root paths, queries, fragments and non-HTTP schemes are
rejected. Redirects are refused. Direct stdlib HTTP connections ignore
environment proxies and cannot switch to another host. Each request closes
its connection; socket timeout defaults to 5 seconds and can be set with
`--timeout` between 0.1 and 30 seconds. Responses are bounded at 32 MiB.

Example client server entry (adapt its location to your coordinator):

```json
{
  "mcpServers": {
    "agentgraph": {
      "command": "python",
      "args": [
        "-m", "orchestration.mcp_server",
        "--url", "http://127.0.0.1:8765",
        "--token-file", "/absolute/private/path/agentgraph.token"
      ],
      "cwd": "/absolute/path/to/AgentGraph"
    }
  }
}
```

## Standalone mode

For a coordinator without a running UI backend:

```sh
python -m orchestration.mcp_server --repo /absolute/path/to/repository
# Optional alternate persistent state directory:
python -m orchestration.mcp_server --repo /absolute/path/to/repository \
  --state-dir /absolute/path/to/state
```

Standalone mode owns the scheduler and state directory. Stop the HTTP server
before using the same directory in this mode, or use the proxy mode above.
The owner lock refuses simultaneous standalone schedulers. `--url` and
`--repo` are mutually exclusive; `--state-dir` belongs to standalone mode.

## Protocol scope

The implementation deliberately supports the initialization-era MCP revisions
`2025-11-25` and `2025-06-18`. It does not claim support for later protocol
revisions. A client requesting another revision receives the supported
`2025-11-25` revision and must check compatibility.

The transport is UTF-8 JSON-RPC 2.0, one JSON message per line. Stdout contains
only protocol responses. The client sends `initialize` with `protocolVersion`,
`capabilities` and `clientInfo`, then `notifications/initialized`. Tool calls
before that handshake are rejected. `ping`, `tools/list` and `tools/call` are
implemented. Shutdown is EOF on stdin. Request frames are bounded at 1 MiB.
Batch requests, sampling, resources, prompts, task-augmented MCP calls and
server-originated requests are not advertised or implemented.

The wire format and handshake follow the official
[MCP stdio transport specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
and [lifecycle specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle).
Tool discovery and structured/text results follow the official
[tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).

## Tools

| Tool | Behavior |
| --- | --- |
| `state`, `events` | Read the persistent platform snapshot or events after a cursor |
| `create_agent`, `update_agent` | Register and configure mock agents |
| `create_session` | Set simulation depth, concurrency and session budget |
| `create_task`, `update_task`, `delegate` | Construct/edit the acyclic task DAG and bounded child tasks |
| `control` | Start, stop, cancel or retry `agents`, `sessions` or `tasks` |
| `upsert_catalog` | Store model, skill, MCP server or permission profile metadata |
| `git_list` | Inspect real managed Git worktrees |
| `git_create` | Explicitly provision a real isolated worktree/branch |
| `git_integrate` | Explicitly merge into the isolated integration branch only |

`tools/list` exposes exact JSON input schemas. Invalid tool parameters produce
JSON-RPC `-32602`; failed domain operations produce tool results with
`isError: true`. Simulated execution/usage remains labelled **SIMULATION**.
Model catalog entries and MCP server definitions are metadata: saving them
does not connect to a provider or execute a configured MCP command.

The local process launch is the trust grant. Private stdin/stdout needs no
MCP bearer token and opens no listening TCP port. Proxy mode separately uses
the explicit token file to authenticate its loopback HTTP requests. Exposing
these streams over an unauthenticated network is unsupported. The coordinator
must obtain the user's approval before an integration invocation; the tool
description explicitly calls out its real Git effects. See
[managed Git worktrees](git-manager.md) for isolation guarantees and limits.

DeepSeek Harness SDK is not imported or impersonated here. A future adapter
must implement the runtime contract and its security requirements before it
can be registered. No speculative SDK API names are embedded in this server.
