# Managed Git worktrees

`orchestration.git_manager.GitManager` is the explicit local write boundary.
Its operations make real Git changes, even while agent runtime execution and
cost telemetry are marked **SIMULATION**. The scheduler does not automatically
merge a task result or push anything.

## Contract

```python
manager = GitManager(repo, state_dir)
record = manager.create(agent_id, base="HEAD")
records = manager.list()
integration = manager.integrate(agent_id)
result = manager.remove(agent_id)
```

`create` accepts an ASCII agent ID and either `HEAD` or a full commit SHA.
It creates `codex/agentgraph-<namespace>/<agent>-<random>` and checks it out
under `<state_dir>/worktrees/<agent>`. Repeating a request for an existing,
verified worktree returns the same record. An unborn repository has no base
commit and must receive its first commit before creating agent worktrees.

`integrate` requires a clean, owned agent worktree. It explicitly merges that
branch into a separate `codex/agentgraph-integration-<namespace>` checkout at
`<state_dir>/worktrees/integration`. The integration checkout initially starts
from the first integrated agent's base commit. Later merges accumulate there.
The user's current checkout, branch and dirty files remain untouched.
Conflicts abort the merge; if abort or verification fails the error requires
inspection of the integration worktree before retrying. Nothing automatically
updates main, commits user files, rebases, force-deletes, fetches or pushes.

`remove` refuses a dirty, missing or identity-changed worktree and never forces
removal. It retains the branch and commits for manual recovery. Integration
worktrees cannot be removed through the agent removal operation.

## Persistence, locking and recovery

SQLite ownership rows live in `<state_dir>/git-manager.sqlite3`. Every connection
is explicitly closed. Writes are serialized with a thread lock and POSIX flock,
including across a standalone MCP process and an HTTP process. The namespace is
derived from the absolute state directory, avoiding branch collisions between
independent platform installations.

Creation journals ownership before invoking Git. If the process dies during
creation, `list()` reports a missing or changed checkout as `available: false`.
No recovery action removes files automatically. Inspect the recorded branch,
`git worktree list --porcelain`, and the managed path to recover a partial
operation. After a successful checkout but a process interruption, a repeat
create verifies the checkout and returns the persisted record.

The runtime database and Git ownership database intentionally have separate
transactions. A coordinator should inspect these records if a process dies
between creating an agent and provisioning its worktree.

## Safety boundary

All commands use argument arrays with bounded output and deadlines from the
existing Git reader. They never invoke a shell. For manager operations Git
uses an isolated environment, ignores global/system config, disables hooks,
fsmonitor, configured clean/smudge/process filters, configured external merge
drivers, submodule recursion, network protocols and GPG signing. Every operation
verifies the checkout root, branch and common Git directory before modification.
Paths containing traversal and symlinked worktree locations are rejected.

Worktrees isolate file changes; they are **not an operating-system sandbox**.
The mock runtime executes no agent shell, network call or arbitrary code.
A future real runtime must add process/container isolation, per-run credentials,
network policy and resource enforcement before executing untrusted instructions.
An untrusted local user who can rewrite the state database or Git administrative
files is outside this local application's trust boundary.
