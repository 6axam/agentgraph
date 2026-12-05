# AgentGraph

[![Checks](https://github.com/6axam/agentgraph/actions/workflows/ci.yml/badge.svg?branch=codex%2Forchestration-platform&event=pull_request)](https://github.com/6axam/agentgraph/actions/workflows/ci.yml)

[Issues](https://github.com/6axam/agentgraph/issues) ·
[Architecture](docs/architecture.md) · [API](docs/control-api.md) ·
[MCP](docs/mcp.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

AgentGraph is a local multi-agent orchestration workspace with Agent DAG,
Task DAG and a live Git DAG. This release executes **offline simulations only**:
MockAdapter generates deterministic results, synthetic tokens, cache statistics
and invented costs. Actual model/API spend is zero. No provider SDK is imported.
The application uses Python's standard library, Git and browser-native JavaScript.

![AgentGraph engineering workspace — SIMULATION](docs/screenshots/orchestration-workspace.png)

The orchestration upgrade is developed on `codex/orchestration-platform` and
reviewed through a pull request. The default branch retains the stable Git viewer
until the owner authorizes that integration.

## Run

Requires Linux (POSIX file locks), Python 3.10 or newer, Git with `--diff-merges=first-parent` support,
and a current Chromium, Firefox or compatible browser.

```sh
python backend.py --repo /path/to/repository --port 8765
```

Open <http://127.0.0.1:8765/>. Create a session, register agents, add tasks and
dependencies, then press **Run**. The **Simulation example** button creates a
labelled, stopped pipeline for exploration. The inspector edits configuration;
the bottom dock contains logs, errors, a simulation console and resource data.
Git DAG retains real commit details, diff paging, navigation and live SSE.

State and the durable event journal live in `.agentgraph/control/` (gitignored).
Use `--state-dir /private/path` to keep them outside the inspected repository.
Only one orchestrator can own a state directory. A process restart stops active
sessions and marks running tasks interrupted; retry them explicitly. Finished
tasks, cumulative simulated spend, configurations and events survive restart.

Management requests require a bearer token and pass Host/Origin/Fetch Metadata
checks. Browser bootstrap obtains the token in memory; no CORS is enabled.
For a local coordinator, `--token-file /private/path/token` writes a fresh token
with mode 0600. Do not expose this development server through a reverse proxy.
Read [security and architecture](docs/architecture.md) before adding executors.

Mock agents cannot access shell, network or files. Skills and MCP settings are
declarative configuration; no external process is launched. Resource memory is
a declaration, not an OS sandbox or a measured RSS value. Git Manager is a
separate **real local Git** facility: explicit commands create isolated worktrees
and merge only into its dedicated review branch, never into main and never push.
See [Git operations](docs/git-manager.md) and [MCP coordinator](docs/mcp.md).

For the original read-only mode, run with `--read-only` and open `/git.html`.
Local Git inspection keeps optional index writes and fsmonitor disabled.

To include existing OpenCode Bridge 0.3 task records, opt in to the local
read-only database adapter:

```sh
python backend.py --repo /path/to/repository --port 8765 \
  --bridge-db "$HOME/.local/state/opencode-mcp-bridge/tasks.sqlite3"
```

The adapter is tied to the currently inspected Bridge schema. It queries only
the chosen project and does not read prompts or return raw result diffs. A
readable database is not proof that the Bridge process is currently running.
The adapter does not dispatch, resume, switch or cancel models. If the database
is unavailable or the schema changes, the Git graph remains usable.

## Graph and telemetry

- Time runs left to right; the main first-parent chain is centred. Cards in
  parallel generations occupy separate lanes above and below it. Lines are
  built from actual Git parents; a missing parent is marked as outside the
  visible history. Ref labels appear at tips only.
- Commit statistics are relative to the first parent, or to the empty tree for
  a root commit. Binary files count as files without invented line totals.
  Statistics at a shallow boundary are marked unavailable.
- `Working files` separates Git working-tree status from reported task files.
  Neither is represented as a Git commit or attributed to an unnamed agent.
  The original 200-commit window can be extended to 2000 with **Older**.
- Search, ref/status filters, lineage, zoom, fit and pan operate locally. Click
  a card for changed files and a paged read-only diff. The viewport and selected
  commit are kept across refreshes where the commit remains available.
- Optional events are JSON Lines in `.agentgraph/events.jsonl`. Events without
  a fresh timestamp cannot prove a task is active. The stale threshold defaults
  to 120 seconds and can be changed with `--stale-after`. Legacy `task_demo_*`
  entries are marked DEMO and are not attributed to real commits.
- New Git commits trigger automatic refresh. Isolated Bridge work is shown with
  dashed snapshot links and is not represented as a project commit.
- SSE transport health, JSONL age and Bridge database availability are separate
  signals. Reported checks remain reported claims rather than local test results.

See [versioned management API](docs/control-api.md), [legacy API and telemetry](docs/api.md),
[architecture](docs/architecture.md), [handoff and SDK integration](HANDOFF.md),
[historical architecture decision](docs/adr/0001-agentgraph-v2.md), and
[performance measurements](docs/performance.md).

## Tests

```sh
python -m unittest discover -s tests -v
node --test tests/*.test.mjs
npm ci
npx playwright install chromium
npm run test:e2e
git diff --check
```

Node 22 or newer is recommended for browser test tooling, but is not required to run the app.
The test fixtures use temporary Git repositories. Performance scripts in
`tools/` also use temporary repositories and never invoke external models.
CI and browser coverage are documented in [testing](docs/testing.md).
