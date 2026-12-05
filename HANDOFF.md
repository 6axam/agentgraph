# AgentGraph orchestration platform handoff

## Current delivery

The read-only Git viewer has become a local engineering workspace backed by an
offline orchestration service. **All agent execution, results, token accounting,
cache metrics and costs are SIMULATION. No paid API or real model runtime is
connected.** Git inspection and explicit managed Git operations are real and
labelled separately. This release does not import DeepSeek Harness SDK.

Work is in `codex/orchestration-platform`, published for review separately from
the default `main` branch. Main retains the stable Git viewer and repository
policies; orchestration integration requires a pull request and owner approval.
Pre-existing changes in backend, Bridge reader, agent labels and Bridge tests
were preserved. Local presentation builds, runtime state and developer-tool
output are excluded from version control. The Git history is retained.

## Run and first workflow

Linux/POSIX, Python 3.10+, Git and a current browser are sufficient to run:

```sh
python backend.py --repo /absolute/path/to/repository --port 8765
```

Open `http://127.0.0.1:8765/`. Register an agent, create a session, create tasks
with dependencies, select a session and press Run. Alternatively build the
explicitly labelled simulation example; it starts stopped. The inspector edits
agent/task configuration. Use Retry after a failed/cancelled/interrupted attempt.
The bottom dock shows logs, problems, resource declarations and a mock console.

For legacy read-only use, pass `--read-only`; `/` redirects to `/git.html`.
The existing `--bridge-db` and `--stale-after` options remain supported.
Use `--state-dir /private/path` to keep orchestration state outside the repo.
Only one live Platform owner can use each state directory.

For simultaneous UI and an external MCP coordinator:

```sh
python backend.py --repo /absolute/path/to/repository --port 8765 \
  --token-file /absolute/private/path/agentgraph.token
python -m orchestration.mcp_server --url http://127.0.0.1:8765 \
  --token-file /absolute/private/path/agentgraph.token
```

The token parent directory must already exist. The server generates a new token
at startup, writes it with mode 0600, and the MCP proxy reads it explicitly.
Restart the proxy after backend restart/token rotation. The proxy shares the
HTTP service's scheduler; it creates no second owner. Standalone stdio mode is
also available for a coordinator without the UI backend. See [MCP](docs/mcp.md).

## Implemented architecture

The core is `orchestration.service.Platform`; it knows nothing about HTTP or
MCP. It owns registries, sessions, bounded DAG scheduling, lifecycle controls,
recursive delegation, budget admission and crash recovery. The current executor
is `MockAdapter`, implementing the abstract `AgentRuntime` contract. HTTP v1 and
stdio JSON-RPC MCP expose the same domain operations.

| Area | Implemented behavior |
| --- | --- |
| Runtime | Abstract estimate/run interface, copied per-attempt snapshots, cancellation, timeout, deterministic simulator |
| Agents | Persistent registry, parent hierarchy, prompt/model/reasoning/SKILL.md/AGENTS.md/MCP/permissions/resources/budget configuration |
| Tasks | Session-scoped dependency DAG, cycle checks on edits, dependency failure blocking, explicit retries and accumulated attempt usage |
| Delegation | Manual and automatic recursive children; bounded depth/branching/entity counts; child agents inherit configuration |
| Concurrency | Global 8 workers, per-session and per-agent limits; agent limits apply across sessions |
| Budgets | Lifetime agent token/cost and cumulative session cost, conservative reservations for active attempts |
| Lifecycle | Creation, start, stop, cancel, retry; parent task cancellation cascades, agent stop/cancel affects descendant agents |
| SQLite | Schema v1, entities plus durable sequenced audit journal, explicit close on every transaction |
| Recovery | Active sessions stop; running tasks become interrupted; reservations charged conservatively; explicit retry required |
| Atomicity | Runtime completion and all automatic children commit together; invalid child batches create no partial DAG |
| Failure handling | Storage/scheduler failure stops admissions, signals workers and appears in UI Problems; restart required |
| Git Manager | Journalled owned worktrees, isolated branches and integration checkout, serialized writes, conflict abort, dirty protection, branch retention |
| HTTP | `/api/v1` management, bearer-protected writes, loopback Host/Origin/Fetch Metadata checks, bounded JSON input, durable SSE replay |
| MCP | Stdio tools for registry, DAG, lifecycle, metadata and explicit Git; strict loopback HTTP proxy or standalone Platform |
| Workspace | Agent DAG, Task DAG and preserved Git DAG; grid canvas, pan/zoom/fit/drag, mini-map, inspector and local node positions |
| Managers | Editable model/skill/MCP/permission metadata; no provider connection or configured command execution |
| Diagnostics | Logs, errors, mock console, synthetic usage/cost/cache, declared resources, clearly separated real Git controls |
| Verification | Python/JS unit and integration tests, real Chromium E2E, GitHub Actions CI, reviewed screenshots |

The original Git graph modules remain operational: real parent topology,
first-parent stats, paged diffs, Bridge observations and legacy SSE are retained.
The Git renderer is hosted in a lazy-loaded same-origin frame so its existing
viewport math runs only when visible. Runtime tasks never become invented commits.

## State and safety contract

Default state is `.agentgraph/control/state.sqlite3`, with a separate Git
ownership journal and worktree root in the same private directory. Every entity
transition commits alongside an audit event. Event IDs survive process restart.
The UI stores node positions in browser localStorage, not in the database.
The optional Bridge reader now explicitly closes its SQLite connection on both
successful reads and schema errors; test fixtures were fixed likewise.

Only mock runtime is accepted. Shell, network and filesystem execution grants
are rejected; MCP metadata is always disabled. No executor process or external
MCP server is launched. Skills and instructions are text/configuration only.
Memory is a declared allowance, not an enforced OS limit or measured consumption.
The mock charges its complete synthetic estimate on every admitted attempt,
including failures/cancellation. The synthetic tariffs must never be treated as
provider prices. Actual model/API spend remains zero.

Git Manager makes real local changes only after an explicit action. The UI
presents a concrete confirmation dialog; the external coordinator must obtain
user authorization before integration. Integration merges into the managed
`codex/agentgraph-integration-*` branch in its own checkout, never main, and
never pushes. Hooks, executable filters, signature programs and custom external
merge drivers are disabled. Worktrees are file separation, **not process
sandboxes**. No new model adapter may infer permission to run arbitrary code
merely because a worktree exists.

This server is single-user and local. Read endpoints are accessible to local
clients; writes require the control token. Bootstrap is same-origin guarded.
Local processes under the same user are trusted. This is not remote RBAC or a
multi-tenant service. Prompts/skills are stored locally without encryption.
See [architecture and threat boundary](docs/architecture.md).

## Validation

```sh
python -W error::ResourceWarning -m unittest discover -s tests -p 'test_*.py'
npm ci
npm run test:unit
npx playwright install chromium
npm run test:e2e
git diff --check
```

The delivery was checked with 85 Python tests, 17 JavaScript tests and 7
Chromium E2E scenarios. The E2Es run disposable Git repositories and cover:

- Preserved Git graph, paged details, zoom and real commit SSE updates.
- Creating/editing agents, sessions and tasks, mock execution and restart persistence.
- Dependency order, cancellation, retry and recursive delegation in both DAGs.
- Actual SIGKILL while running, interrupted recovery and explicit retry.
- Drag/pan/zoom/mini-map, saved node placement, catalog editing and mock console.
- Explicit Git confirmation cancellation, worktree creation, real isolated
  commit integration and clean checkout removal, with original main HEAD intact.

CI configuration is in `.github/workflows/ci.yml`; remote results are available
on the repository's [Actions page](https://github.com/6axam/agentgraph/actions).
Screenshots are in
`docs/screenshots/orchestration-workspace.png` and
`docs/screenshots/orchestration-agent-dag.png`. They were visually inspected.
See [testing](docs/testing.md) for fixture isolation and diagnostics.

## DeepSeek Harness SDK integration: remaining work

No concrete SDK methods, package versions, protocol guarantees or prices are
assumed. The next implementation must verify the actual installed SDK and its
official contract before adding an adapter. The repository contains no provider
key, hidden paid fallback or environment-driven switch to a real model.

1. **Pin and verify the SDK.** Confirm the package/version, authentication,
   request/stream event formats, cancellation, resume IDs, usage accounting,
   tools and delegation capabilities. Record sources and adapter contract tests.
2. **Implement a real executor boundary.** Use a separate process/container with
   a managed worktree, minimal environment, explicit filesystem mounts, network
   allowlist, CPU/memory/pid limits and reliable termination. The in-process mock
   worker/thread model is insufficient for untrusted code or SDK tools.
3. **Resolve configuration safely.** Map model/reasoning to verified SDK fields,
   assemble master prompt/AGENTS.md/SKILL.md with provenance, validate MCP
   commands and permissions, and prevent children from elevating capabilities.
   Add executable permission policies only after the sandbox can enforce them.
4. **Adapt SDK output to AgentRuntime.** Produce serializable results, logs and
   child task requests; delegate through Platform so DAG, limits and audit apply.
   Expose durable provider execution IDs and checkpoints without storing secrets.
5. **Replace synthetic accounting.** Use verified model catalogs and actual
   reported usage/cache signals. Handle streaming usage, conservative estimates,
   reservation reconciliation, unknown costs, currency and budget overrun stops.
   Never reuse MockAdapter tariffs as real prices.
6. **Define external execution recovery.** An interrupted provider process may
   still run after the coordinator dies. Implement fencing/leases, idempotency
   keys, provider reconciliation and orphan termination before supporting resume.
   Keep explicit retry as the safe default; do not blindly rerun paid actions.
7. **Review integration provenance.** Gate real agent commits on scoped file
   review and test results, add conflict review and approval records. Current
   GitManager safely confines merges, but does not validate the semantic quality
   of code, verify tests for an agent commit or authorize main-branch promotion.
8. **Enable with explicit opt-in.** Keep mock default and deny live runtime until
   permissions, secret storage and budgets are reviewed. Run contract tests with
   recorded/fixture responses first; live provider tests need user authorization.

## Further engineering work

Add SQLite migration tooling/backups, journal retention/compaction, archived
entity cleanup and pagination before long-running large installations. Measure
new canvas performance and add virtualization as needed; old Git benchmarks do
not establish orchestration scale. Add keyboard node positioning, dock resizing,
graph-port connection gestures and multi-profile layout persistence if needed.
Current dependency editing uses the inspector rather than dragging a connection
between ports. Model/skill/MCP/permission managers edit configuration records;
they are not installation or execution managers. MCP deliberately supports only
the documented protocol subset, without sampling or task-augmented calls.

Do not claim remote deployment, Windows support, OS memory enforcement,
production sandboxing or verified DeepSeek behavior from this offline delivery.
