# Architecture and security boundary

```mermaid
flowchart LR
  UI[Engineering workspace] --> HTTP[Versioned HTTP API]
  MCP[External coordinator / stdio MCP] --> HTTP
  HTTP --> Platform[Platform service]
  Platform --> SQLite[(SQLite entities + events)]
  Platform --> Scheduler[Bounded DAG scheduler]
  Scheduler --> Runtime[AgentRuntime]
  Runtime --> Mock[MockAdapter: SIMULATION]
  Platform --> Git[GitManager: explicit real local Git]
  Git --> Worktrees[Agent worktrees + isolated integration branch]
  Legacy[Original Git viewer] --> Readers[Git / JSONL / optional Bridge readers]
  Readers --> SSE[Preserved legacy SSE]
```

## Modules

| Component | Responsibility |
| --- | --- |
| `backend.py` | Local server, static files, preserved legacy endpoints |
| `orchestration/http_api.py` | v1 routing, request validation, bearer protection, durable SSE replay |
| `orchestration/service.py` | Registry, sessions, lifecycle, recursive delegation, admission and recovery |
| `orchestration/store.py` | Versioned SQLite schema, atomic state/audit persistence, explicit connection closing |
| `orchestration/config.py` | Configuration and bounded mock-delegation validation |
| `orchestration/runtime.py` | Abstract adapter contract, cancellation and offline deterministic simulator |
| `orchestration/git_manager.py` | Owned worktrees, serialized mutations, isolated integration |
| `orchestration/mcp_server.py` | JSON-RPC tools over stdio; standalone or shared HTTP service |
| `frontend/workspace*.js` | Agent/Task layouts, canvas, inspector and configuration managers |
| `frontend/git.html`, existing modules | Original real Git graph and telemetry |

## State and scheduling

The state directory defaults to `REPO/.agentgraph/control`. `state.sqlite3`
contains version 1 `entities(kind,id,data)` and `events(seq,timestamp,type,data)`.
`git-manager.sqlite3` journals ownership of real Git checkouts. The platform
holds `owner.lock` for its lifetime; Git also serializes mutations independently.
No connection survives a transaction. Back up state after stopping the owner.
Prompt/skill content is local private data, stored without encryption; use a
private state directory. Do not commit state, tokens or traces with private data.

Creation registers agents and queues tasks without executing. Sessions begin
stopped. Scheduling requires a running session, an enabled agent and completed
dependencies. Dependencies stay within a session; edits reject cycles.
Failed/cancelled/interrupted dependencies block downstream tasks. A successful
explicit retry makes those tasks eligible again. Task hierarchy is distinct
from dependency edges: a delegated task can have its own dependencies.

Concurrency is bounded globally at 8 workers, per session at 1–8 and per agent
at 1–8 across sessions. Delegation depth is 0–8; registries and mock payload
branching are bounded. Automatic mock delegation creates child agents inheriting
the origin's configuration. Delegation requests pass through the service, never
directly through an executor. A parent task cancellation propagates to its task
descendants. Session stop/cancel applies to every task in the session.
Agent stop/cancel also stops/cancels its registered descendants. If a session
has no live or pending work and contains unsuccessful tasks, it becomes failed;
the UI exposes session Retry. Starting a parent does not silently re-enable
stopped descendants.

Before dispatch, a conservative usage reservation must fit the agent's lifetime
token/cost budget and session cumulative cost budget, including running tasks.
Usage from retries is cumulative. The mock charges the full synthetic estimate
for each admitted attempt, including cancellation/failure, intentionally
conservative. Tariffs and cache fractions are invented, labelled simulations,
and have no relationship to current provider prices or real caching.

Stop/cancel cooperatively signals a worker, with explicit terminal state winning
completion races. Retry waits for the old worker to exit. Active configurations
are snapshots. Completed tasks are never automatically retried. Explicit retry
of a delegated producer is a new attempt and can create new child tasks.

At startup running tasks become `interrupted`, outstanding reservations are
conservatively charged, and running sessions become stopped. Queued tasks and
finished results persist. Graceful shutdown cancels mock execution and stops
sessions; abrupt process death follows the interrupted recovery path. Recovery
and every state transition have persistent audit events.
Automatic completion and all requested child agents/tasks commit in one SQLite
transaction. Invalid delegation rejects the entire child batch. Storage failure
stops scheduling, signals active workers and exposes `scheduler_error`; restart
is required instead of continuing with memory-only execution state.

## Security

The server binds only to `127.0.0.1`. v1 routes validate the exact local Host
and port, Origin and Fetch Metadata. Every mutation requires a randomly
generated bearer token. Same-origin bootstrap exposes that token to the local
workspace; it stays in memory, and optional coordinator token files are 0600.
No CORS is enabled. Reads are local and do not require the bearer. This is a
single-user development boundary, not multi-user/remote authentication. A local
process running as the user is trusted. Tokens rotate at server start.

JSON body size is limited to 1 MiB; non-object bodies, non-finite numbers,
unsupported transfer encoding and unknown fields are rejected. CSP limits
scripts and connections to self; same-origin frames support the preserved Git
view. Both SSE transports share an eight-stream cap. v1 events use persistent
integer IDs and bounded replay pages; legacy events retain their epoch cursors.

Only `runtime=mock` is admitted. Network, shell and filesystem execution
permissions cannot be enabled. MCP configuration entries remain disabled and
are never launched. SKILL.md and AGENTS.md are saved text, not commands.
Timeout and concurrency are enforced; configured memory is explicitly metadata,
not actual memory enforcement or usage. Mock runtime does not need a worktree.

Git writes are separately explicit and real. They operate only in managed
worktrees and isolated branches. Git hooks, filters, external merge drivers and
signature programs are disabled for managed operations. Integration never
switches the user's checkout, updates main, pushes or performs a forced reset.
Conflicts are aborted in the integration checkout; dirty worktrees are protected.

## Operational limits

The built-in threaded HTTP server is for local engineering use. There is no
remote RBAC, OS process sandbox, multi-tenant deployment, provider authentication
or real LLM adapter. The durable event journal currently has no retention or
compaction policy. Entity registries are bounded, and state snapshots send all
entities; large-scale pagination and canvas virtualization need measurement.
Browser node positions are local to the profile, not synced to SQLite.
Existing performance measurements apply to the historical Git renderer, not to
new orchestration scale. MCP protocol support is explicitly documented separately.
