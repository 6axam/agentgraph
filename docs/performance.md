# Performance measurements

## Baseline: 2026-11-08

Measured on the user's machine against the existing working tree based on
`38699301fe43c95f18cef237c9609d1fe1c02698`. The test called `backend.graph()`
three times on temporary repositories with a linear history and multiple local
refs pointing at the tip. Files were changed in every commit. Git subprocesses
were counted by wrapping `subprocess.check_output`; timings include process
creation and Git work, but exclude HTTP, browser rendering and fixture creation.
The original master ref is present in addition to the numbered test refs.

| Commits | Additional refs | Median graph time | Git processes per call |
| ---: | ---: | ---: | ---: |
| 20 | 1 | 104.2 ms | 26 |
| 20 | 4 | 130.5 ms | 32 |
| 20 | 16 | 228.8 ms | 56 |
| 200 | 1 | 922.5 ms | 206 |
| 200 | 4 | 912.5 ms | 212 |
| 200 | 16 | 1074.9 ms | 236 |

The existing implementation limits history to 200 commits. These are three
samples, not reliable p95 estimates. CPU, memory, browser frame rate, SSE load,
HTTP latency and 1000/2000-commit behaviour still need independent measurement.
Do not infer those values from this table. The current UI replaces all commit
and edge elements every five seconds and after each SSE event by inspection.
Follow-up measurements must use the same fixture shape and describe cache state.

## Git reader checkpoint

The same six temporary repositories were measured after introducing the
batched reader. These numbers measure `GitReader.snapshot()` rather than HTTP
or browser rendering; no events were present in these fixtures. Three warm
samples were taken, following one cold index build.

| Commits | Additional refs | Cold index | Warm median | Cold/warm Git processes |
| ---: | ---: | ---: | ---: | ---: |
| 20 | 1 | 19.2 ms | 10.9 ms | 4 / 3 |
| 20 | 4 | 16.4 ms | 11.6 ms | 4 / 3 |
| 20 | 16 | 18.9 ms | 10.5 ms | 4 / 3 |
| 200 | 1 | 29.3 ms | 11.0 ms | 4 / 3 |
| 200 | 4 | 34.6 ms | 8.2 ms | 4 / 3 |
| 200 | 16 | 39.1 ms | 9.6 ms | 4 / 3 |

The previous 200-commit baseline took 912.5–1074.9 ms per full graph call.
The scopes differ slightly: the baseline called `backend.graph()` while the
checkpoint measured only `GitReader.snapshot()`; both used repositories with
no event files. These figures are not an end-to-end latency or frame-rate test.

## Repeatable fixture measurements

`python tools/benchmark_git.py --baseline-zip /path/to/AgentGraph-review.zip --samples 20 --output docs/performance-data.json`
creates fresh linear Git histories with 20, 200, 1000 and 2000 commits and
1, 4 or 16 additional refs. The machine-readable file contains all 12 cases.
The baseline is one sample per fixture and is capped at 200 displayed commits;
it is not a comparable full 1000/2000-commit workload. Warm reader p95 uses 20
samples, with three Git processes for ref/HEAD checks; cold indexing uses five.
For 200 commits and 16 additional refs the legacy call took 1047.87 ms and 236
Git processes; the new cold reader took 30.08 ms and five processes, with warm
reader p95 13.64 ms and three processes. These are local measurements, not
general hardware guarantees. The benchmark process reported a combined peak
RSS of 602952 KiB while creating fixtures and running both implementations;
that number is not an isolated application-server memory measurement.

## HTTP and SSE checkpoint

`tools/benchmark_http.py` measured a separate server against a temporary
2000-commit fixture with 16 additional refs. The HTTP request includes JSON
transfer and working-tree status. Each warm p95 uses 20 requests; complete raw
results are in `http-performance-data.json`.

| History window | Cold HTTP | Warm HTTP p50 | Warm HTTP p95 |
| ---: | ---: | ---: | ---: |
| 20 | 66.17 ms | 19.75 ms | 22.25 ms |
| 200 | 45.15 ms | 22.52 ms | 24.64 ms |
| 1000 | 81.50 ms | 27.39 ms | 30.78 ms |
| 2000 | 97.50 ms | 33.50 ms | 42.68 ms |

For one and five concurrent SSE clients, bursts targeted 0, 10 and 100 events/s.
The 100-event cases achieved approximately 97.9 events/s; every client received
all 100 distinct events and zero duplicates in those short runs. With five
clients and the 100-event burst, warm 2000-commit graph HTTP p95 was 43.61 ms.
The server process RSS observed before and after the full 9.48-second benchmark
was 27136 and 40408 KiB; its CPU time increased by 4.10 seconds. These RSS
snapshots are not a peak-memory profile, and server CPU excludes Git child
processes. Longer runs, adversarial repositories and network conditions remain
unmeasured.

## Browser checkpoint

In an in-app Chromium session at 1280×720, a temporary 2000-commit linear
history was expanded from the initial 200-commit window. During two pointer
drags and zoom in/out, the optional `?perf=1` instrumentation recorded 84
frame intervals: p95 16.7 ms, mean approximately 60 FPS, one long task over the
entire session, three visible HTML commit cards and 1999 SVG edges. The first
visible render was 207.4 ms for the initial 200-commit window, after a warm
server; it is not a 2000-commit cold-start measurement. These observations are
one short local run, not a general FPS guarantee. Browser baseline frame
timings and a full CPU flamegraph were not captured.

Real browser checks also exercised 14 commits with three branches and three
merge commits, search, ref filter, lineage, details/diff, pointer pan, zoom,
event updates without card replacement and the 390×844 layout. The images in
`screenshots/branches-*.png` show the temporary fixture; their commits are not
from the user's repository.
