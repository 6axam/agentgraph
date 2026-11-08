# Model advisor and Bridge capability check

The application does not dispatch tasks or change a model. `model_policy.py`
provides an offline estimator and a dry-run policy for supplied metadata and
measurements. It distinguishes unknown availability, missing output limits,
unverified capabilities, non-verified zero cost, insufficient context,
rate-limited/unavailable models and insufficient valid timing samples. Defaults
reserve 40% of both declared input and output limits; predicted duration uses
TTFT p95 and output throughput p25 only after at least three valid completed
samples. Byte-based token estimates are explicitly approximate. Policy
thresholds are configurable through `Policy`.

On 2026-11-08 the configured local Bridge reported version `0.3.0`, mode
`isolated_worktree_execution`, detected OpenCode and bubblewrap, and reported
that agent sandbox verification was incomplete. Its health response did not
report an OpenRouter environment key. `list_free_models` returned provider
catalog metadata for 12 entries and reported zero prompt/completion prices for
the returned free entries. That metadata does not establish present model
availability, output limits, execution capability, throughput, a usable key or
future price. The catalog inspection itself made no generation request. Two later explicitly requested demonstration tasks used a listed free model; both ended with a Bridge executor error. No paid request was made.

Bridge exposes `list_tasks` through its MCP server, but the standalone web
application has no connected MCP client or live catalog. An explicit read-only
adapter for the locally inspected Bridge database supplies task records only.
The runtime UI therefore reports the advisor as disabled. Task migration,
restart, dispatch and switching are not implemented or simulated. Offline
fixtures in `tests/test_model_policy.py` exercise recommendations and blocking
without contacting a provider.
