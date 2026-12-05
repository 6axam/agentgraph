# Security policy

AgentGraph is a single-user local development application. Bind the server only
to loopback. Remote exposure, multi-tenant deployment and untrusted real code
execution are not supported. The orchestration runtime is an offline simulator;
Git Manager operations are real and must remain confined to managed worktrees.

## Reporting a vulnerability

Do not disclose credentials, private prompts or exploit details in public issues,
pull requests or logs. If this repository's Security tab offers **Report a
vulnerability**, use that private reporting channel. Otherwise contact the
repository owner privately through an existing agreed channel before sharing
sensitive details. No dedicated security mailbox is currently published.

Include the affected commit, reproduction steps in a disposable repository,
expected/observed behavior and an explanation of the trust boundary crossed.
Remove tokens, personal paths and private data. A response timeline is not
guaranteed for this early-stage project.

## Scope

Reports about management API authorization, origin checks, local secret exposure,
Git path isolation, executable Git configuration, recovery and budget enforcement
are useful. Worktrees alone are not process sandboxes; future live runtimes need
OS isolation and explicit capability enforcement before they may be enabled.

Keep local state and token files out of version control. Historical demonstration
records are simulations, not live execution telemetry. Supported configurations
and remaining limitations are documented in the README and architecture notes.
