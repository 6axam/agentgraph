# ADR 0001: AgentGraph v2 architecture

Status: historical read-only baseline. The executor/advisor boundary is
superseded by [ADR 0002](0002-orchestration-platform.md); Git graph semantics
and legacy API compatibility remain in force.

## Context and decision

AgentGraph is an existing local Python and vanilla JavaScript application. The
working tree at baseline `38699301fe43c95f18cef237c9609d1fe1c02698` also contains
uncommitted UI changes. Preserve those changes and evolve the existing app in
small, tested steps. A copy of the initial diff is kept outside the repository
at `../AgentGraph-v2-preexisting.patch`.

Keep the Python standard library backend and browser-native JavaScript modules.
The current bottlenecks are repeated Git processes and full DOM replacement,
not a demonstrated need for a framework. A framework, build system or additional
renderer would add dependencies and migration risk without a measured benefit.
Revisit this decision if the performance tests show that a modular SVG/HTML
renderer with viewport culling cannot meet the documented targets.

The backend is split by responsibility: a bounded Git reader and revision
cache; a JSONL event reader; task aggregation; and an HTTP/SSE API. Git history
and telemetry have independent revisions. Commit metadata and edges come only
from Git parents; refs identify tips, not historical branch ownership. Task and
working nodes are separate from commits. Diff is loaded on demand and bounded.
Bind to loopback by default. Existing endpoints remain supported as the UI
transitions; incompatible additions require an explicitly versioned contract.

The frontend separates data access, graph layout, state and rendering. It keeps
viewport and selection during updates and changes existing elements only when
their data changes. Historical edges are generated exclusively from Git parent
IDs; truncated parents have an explicit continuation indicator. Telemetry is
displayed as reported data with an age and source state, not proof of activity.

Model selection is an optional read-only advisory module. Unknown price,
capability, context and throughput remain unknown. No external model requests
or dispatch are needed to view a local repository. Any future write/dispatch
integration requires a documented Bridge capability and explicit opt-in.

## Data flows and acceptance

`Git -> bounded Git reader/cache -> JSON API -> graph store -> layout/canvas`

`events.jsonl/Bridge -> incremental reader -> task state -> API/SSE -> UI`

Each module is accepted only with fixtures covering its boundaries and failure
states. The integration needs real browser tests, screenshots and comparable
before/after measurements. The remaining work is tracked in `docs/work-plan.md`;
the initial measurements and their limitations are in `docs/performance.md`.
