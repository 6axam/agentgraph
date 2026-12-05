# AgentGraph management API v1

All paths below begin `/api/v1`. The legacy API remains in [api.md](api.md).
Only same-origin loopback access is supported. Mutations require
`Authorization: Bearer TOKEN`, `Content-Type: application/json`, a finite JSON
object body no larger than 1 MiB and an exact local Host/Origin. For CLI clients,
Origin can be absent. No CORS is enabled.

`GET /bootstrap` returns `{api_version:"v1", simulation:true, token:"..."}`.
Token retrieval is limited to the same local origin; it is not remote login.
The browser keeps it in memory. `--token-file` provides the same token privately
to an external coordinator. GET `/state` contains no token.

| Method | Path | Body / result |
| --- | --- | --- |
| GET | `/state` | agents, sessions, tasks, catalog, metrics, last 200 events, limits, persistent revision, scheduler_error |
| GET | `/agents`, `/sessions`, `/tasks` | collection under its plural key |
| POST | `/agents` | `{name,config?,parent_id?}` → created raw agent |
| PATCH | `/agents/:id` | `{name?,config?}` → raw agent; configuration merges nested sections |
| POST | `/sessions` | `{name,max_depth?,max_parallel?,budget_usd?}` → stopped session |
| POST | `/tasks` | `{session_id,agent_id,title,depends_on?,parent_id?,mock?}` → queued task |
| PATCH | `/tasks/:id` | `{title?,depends_on?,mock?}` → pending/stopped task; rejects cycles |
| POST | `/tasks/:id/delegate` | `{title,agent_id?,mock?,depends_on?}` → child task; omitted agent creates child agent |
| POST | `/{agents,sessions,tasks}/:id/{start,stop,cancel,retry}` | `{}` → raw controlled entity |
| POST | `/catalog` | `{kind,item}` → stored item; kinds: models, skills, mcp_servers, permission_profiles |
| GET | `/events?after=N` | next up to 500 durable events after sequence N |
| GET | `/events/stream` | SSE `event: state` with durable integer id and event payload |
| GET | `/git/worktrees` | real managed worktree records |
| POST | `/git/worktrees` | `{agent_id,base?:"HEAD" or full SHA}` → real checkout, registered agent required |
| POST | `/git/integrate` | `{agent_id}` → real merge into isolated integration branch only |
| DELETE | `/git/worktrees/:agent_id` | `{}` → remove clean checkout, retain branch |

Creates return 201; other successes 200. Validation failures return 400,
missing bearer 401, invalid origin/host 403, unknown routes/entities 404,
refused/failed Git operations 409, unavailable storage 503. Errors are
`{error:"message"}`; real Git diagnostics are withheld at the HTTP boundary.
Every simulated entity/usage snapshot is labelled `simulation:true`. Real Git
audit events explicitly use `simulation:false`.

## Configuration and execution

```json
{
  "runtime": "mock",
  "model": "mock-engineer",
  "reasoning_effort": "low",
  "master_prompt": "Work within the assigned scope.",
  "skills": ["engineering"],
  "agents_md": "# AGENTS.md\nLocal instructions.",
  "mcp_servers": [],
  "permissions": {"network": false, "shell": false, "write": false},
  "resources": {"max_parallel": 1, "timeout_seconds": 30, "memory_mb": 256},
  "budget": {"max_tokens": 10000, "max_cost_usd": 1.0}
}
```

Models, skills and MCP IDs must exist in the catalog. Reasoning values are
none/low/medium/high. Only mock runtime and denied execution permissions are
accepted. Memory is a declaration; no actual process is launched. Skill catalog
`content` can contain SKILL.md text; AGENTS.md/master prompt are saved content.
Editing a running agent is refused. MCP records are always saved disabled.

Mock options are `{duration_ms:500, fail:false, output?:"SIMULATION ...",
delegate:[{title:"child",agent_id?:"...",mock?:{...}}]}`. Duration is 10–600000 ms,
children at most 8 per task and nested specification depth at most 8. Runtime
results and costs are entirely synthetic. No arbitrary code, command or model
endpoint can be supplied. Session max_depth defaults to 3, max_parallel to 3,
budget_usd to 1.0. Agent/session budgets include previous attempts and active
reservations; retry does not reset spend.

Agents begin idle; sessions stopped; tasks queued. Tasks can become running,
completed, failed, blocked, stopped, cancelled or interrupted. `start` resumes
pending/stopped work, `retry` explicitly resets failed/cancelled/interrupted work
after workers exit. A finished task requires retry. Stopped/cancelled agents
must be separately enabled. Session start does not bypass dependency checks.

## Event recovery

An initial SSE connection sends a state notification at the latest durable
revision; clients fetch `/state`. Reconnecting with `Last-Event-ID: N` replays
events after N in pages of 500. Invalid/future cursors send `resync:true` at the
latest revision. Heartbeats arrive every five seconds. v1 event IDs persist
across restart and are independent from legacy JSONL SSE epoch IDs. Treat
events as refresh triggers; authoritative entity state comes from `/state`.
