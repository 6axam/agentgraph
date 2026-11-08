# AgentGraph

Local observability UI for multi-agent Git development.

## MVP contracts

- Backend serves `GET /api/graph`, `GET /api/commits/:sha`, `GET /api/tasks`, and `GET /api/events`.
- Frontend consumes those endpoints and renders a dark interactive Git DAG.
- Events are JSON Lines in `.agentgraph/events.jsonl` with `agent_id`, `model`, `task_id`, `status`, `started_at`, `finished_at`, `files`, `commits`, `tests`, `error`, `retries`, and `reviewer`.

The first implementation is intentionally dependency-light and local-only.
