# AgentGraph

[![Checks](https://github.com/6axam/agentgraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/6axam/agentgraph/actions/workflows/ci.yml)

This default branch preserves the stable read-only Git viewer. The offline
orchestration platform is under review on
[`codex/orchestration-platform`](https://github.com/6axam/agentgraph/tree/codex/orchestration-platform).
It is not merged into main automatically.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) ·
[Issues](https://github.com/6axam/agentgraph/issues)

AgentGraph is a local, read-only view of a Git history and reported agent tasks.
It uses Python's standard library, Git and browser-native JavaScript. No model
or network service is required to inspect a repository.

## Run

Requires Python 3.10 or newer, Git with `--diff-merges=first-parent` support,
and a current Chromium, Firefox or compatible browser.

```sh
python backend.py --repo /path/to/repository --port 8765
```

Open <http://127.0.0.1:8765/>. The server binds only to `127.0.0.1`; other
hosts are rejected because there is no remote authentication. It does not
execute commands submitted by the UI or write to the repository. Local Git
status is read with optional index writes and fsmonitor disabled.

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

See [API and telemetry](docs/api.md), [model advisor](docs/model-advisor.md),
[architecture decision](docs/adr/0001-agentgraph-v2.md), and
[performance measurements](docs/performance.md).

## Tests

```sh
python -m unittest discover -s tests -v
node --test tests/*.test.mjs
git diff --check
```

Node 18 or newer is needed for the JavaScript tests, but not to run the app.
The test fixtures use temporary Git repositories. Performance scripts in
`tools/` also use temporary repositories and never invoke external models.
