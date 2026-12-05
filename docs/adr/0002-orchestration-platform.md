# ADR 0002: Offline orchestration platform

Status: implemented, mock execution only.

The previous read-only application becomes a controller, while real Git history
and observed Bridge telemetry retain their existing semantics. We keep the
standard-library backend and native JS modules to avoid a framework migration
during the domain change.

`orchestration.service.Platform` owns registry, session state, dependency checks,
bounded scheduling, delegation, usage admission and recovery. HTTP and stdio MCP
are transports. `AgentRuntime` isolates execution and has one concrete adapter:
`MockAdapter`. There is no SDK-shaped placeholder pretending to execute DeepSeek.

SQLite atomically commits entity updates and audit events. Connections are
explicitly closed. A POSIX owner lock prevents two schedulers from recovering
or running the same tasks. Restart never blindly replays active execution.
An external MCP coordinator can connect to the same server through its local
HTTP proxy, or run a standalone scheduler against an unowned state directory.

The workspace has separate Agent and Task canvases. The original Git renderer
runs in a lazy-loaded same-origin frame, preserving its independent layout,
selection, diff and SSE behavior. Entity placement persists in browser storage.
This boundary avoids changing the semantics of Git nodes into task execution.

Mock execution provides safety through absence of execution capabilities.
Managed Git worktrees isolate files but are not OS sandboxes. Actual provider
execution requires a separate security design, capability policy and resource
enforcement before the runtime allowlist can be expanded. See HANDOFF.md.
