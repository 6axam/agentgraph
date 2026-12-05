# API and event contract

This document describes the preserved **read-only legacy endpoints**.
The orchestration management contract is [v1](control-api.md). Both are served
on loopback. Host headers must name
`127.0.0.1` or `localhost`; unsupported hosts and network binding are rejected.

- `GET /health`: server status and separate JSONL/Bridge source diagnostics.
- `GET /api/graph?limit=N`: up to 200 by default; 1–2000 accepted. `commits`
  are real Git commits with `sha`, `parents`, tip-only `branches`, first-parent
  `stats`, `missing_parents`, and optional reported `telemetry`. `revision`
  changes when refs, HEAD, shallow boundaries or the requested window change.
  `working` contains Git working-tree and reported task files separately.
  `isolated` contains separately labelled Bridge workspace observations, never
  invented project commits.
- `GET /api/commits/:sha?offset=N&limit=N`: validated commit SHA, metadata,
  up to 500 changed paths on the first page, and a bounded UTF-8 diff page.
  The default page is 65536 bytes, maximum 131072; a page may extend by up to
  three bytes to avoid splitting a UTF-8 character. `diff_next_offset` is a
  byte cursor. Reading past 4 MiB is not supported. File lists and stats at a
  shallow boundary may be unavailable.
- `GET /api/events` and `/api/tasks`: bounded JSONL snapshot and aggregated
  task state. `/api/tasks` can include explicitly enabled Bridge DB records.
- `GET /api/events/stream`: shared JSONL tail, heartbeat and up to eight
  concurrent clients. SSE IDs include a process epoch and sequence. Reconnect
  replays retained events after `Last-Event-ID`; a stale cursor or process
  restart emits `resync`. Bridge DB changes send a separate snapshot signal;
  Git ref changes send a `git` event via a shared periodic watcher.
- `GET /api/model-advisor`: reports the runtime advisor as disabled until a
  verified catalog and measured model capabilities are connected.

The legacy endpoint names are retained. One semantic migration is intentional:
uncommitted files are now in `working`, not as invented SHA values in
`commits`. `repo` is a basename rather than an absolute filesystem path.

## JSONL input

Each complete UTF-8 line is one object. `schema_version` may be omitted for
legacy events or set to `1`. Useful fields include `event_id`, `task_id`,
`attempt`, `agent_id`, `model`, `status`, `timestamp`, `started_at`,
`finished_at`, `files`, `commits`, `tests`, `error`, `retries`, `reviewer`,
`outcome`, `verification`, `duration_seconds`, `base_sha` and `head_sha`. File
and commit collections must be arrays of strings.
Timestamps should be ISO 8601 with an offset; legacy timestamps without an
offset are interpreted as UTC. Checks and statuses are reported data.

The reader tails a shared byte offset, waits for incomplete final lines,
deduplicates by event ID or canonical-content hash, detects rotation and
truncation, and ignores malformed/unsupported records. It retains up to 2000
events of at most 64 KiB each; source diagnostics report truncated history,
invalid records and catch-up status. Task state is reconstructed from that
bounded window, so very old task details can age out. An SSE snapshot/resync is
required after the replay window is exceeded. A stale running record is shown
as stale, including clock-skew and missing-timestamp reasons.

## Limits

The Bridge 0.3 database adapter polls at most 100 most recently updated records
for the selected repository; only a limited set of fields and relative file
names is exposed. Up to five recent isolated workspaces are inspected read-only;
workspace links represent snapshots, not Git parent edges. Task names are not fabricated if the Bridge does not provide
them. Git working-tree changes are polled and are not push notifications.
Diff is text decoded with replacement for non-UTF-8 bytes; it is not a binary
patch export. Remote access remains disabled; the local v1 management API uses
a bearer token and same-origin checks.
