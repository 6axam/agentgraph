# AgentGraph v2 working packages

The active model is `gpt-6.1-terra`; the usable context and remaining token
budget are not exposed to this repository, so numerical token estimates would
be guesses. Each large package is split into smaller independently testable
changes. No outside model writes or tests project code.

| Package | Scope and dependencies | Size/risk | Completion and checkpoint |
| --- | --- | --- | --- |
| P0-A | Baseline, fixtures, ADR, reproducible measurements | M; baseline must represent the dirty worktree | Existing changes backed up; tests and baseline documented |
| P0-B1 | Batched Git history, tip refs, cache and localhost | L; Git formats and merge stats | Fixtures cover parents, merge, binary, empty, cache and binding |
| P0-B2 | Bounded, validated diff and structured API failures | M; compatibility and large output | On-demand details, limits and error cases tested |
| P0-C | Incremental JSONL, stale/demo tasks and SSE recovery | L; partial writes, rotation and concurrency | Event lifecycle and reconnect tests pass |
| P0-D | Modular graph layout and incremental frontend store | L; edge topology and stable viewport | Parent-edge, collision and idle update tests pass |
| P0-E | Cards, navigation, filters, details and responsive UI | L; accessibility and interaction regressions | Real desktop and mobile browser scenarios pass |
| P1-F | Read-only model sizing/advisor | M; unknown prices and capabilities | Synthetic catalog and policy tests; no paid calls |
| P1-G | Browser E2E, performance and regression matrix | L; reproducible fixtures and instrumentation | Results, screenshots, limits and before/after data recorded |
| P2-H | Optional polish | S–M; depends on P0/P1 | Only after functional and performance acceptance |

Run Python tests with `python -m unittest discover -s tests` and JavaScript
tests with the documented Node command when those modules exist. Run browser
checks against a real temporary Git repository and the local server. Each
checkpoint must record what is complete and what remains; syntax checks alone
do not establish correctness.
