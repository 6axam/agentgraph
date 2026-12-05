# Contributing to AgentGraph

AgentGraph is a local engineering tool. The orchestration upgrade lives on
`codex/orchestration-platform` until its pull request is reviewed and merged.
The runtime must remain mock-only unless real execution is explicitly approved.

## Development workflow

1. Open an issue describing a reproducible problem or scoped proposal.
2. Create a branch from the appropriate base: `codex/<short-description>` for
   agent-assisted work, or `fix/<short-description>` / `feat/<short-description>`.
3. Keep changes focused; preserve Git parent topology, legacy API and SSE behavior.
4. Run the checks relevant to your change and describe the results in a PR.
5. Merge through a pull request after checks pass and the owner approves the change.
   Do not force-push or directly modify `main`.

Repository owner: [@6axam](https://github.com/6axam). New licensing terms and
public distribution require the owner's decision; no open-source license is
currently granted by this repository.

## Local checks

Use Linux, Python 3.10+ and a current Git. Node 22+ is recommended for tests.

```sh
python -m unittest discover -s tests -p 'test_*.py' -v
node --test tests/*.test.mjs
git diff --check
```

On the orchestration branch, install the development-only browser tooling and
run the integration suite too:

```sh
npm ci
npx playwright install chromium
npm run test:e2e
```

Fixtures must use disposable repositories and state. Do not run tests against
the developer's live worktree, browser profile, credentials or provider accounts.
Label simulated results, costs and examples explicitly. Real Git worktree
operations must remain isolated from the user's checkout and main branch.

## Pull request expectations

Explain the problem, changed behavior and validation. Add regression tests for
meaningful behavior changes. Include screenshots for UI changes and update
architecture/API documentation if contracts change. Do not include state files,
tokens, local JSONL telemetry, node_modules, browser traces or presentation builds.

Report sensitive vulnerabilities through the process in [SECURITY.md](SECURITY.md),
not through a public issue. Avoid enabling paid services or making external
model calls as part of tests or CI.
