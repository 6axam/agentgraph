#!/usr/bin/env python3
"""HTTP/SSE benchmark against an explicitly temporary fixture repository."""

import argparse
from datetime import datetime, timezone
import http.client
import json
import math
import os
from pathlib import Path
import socket
import statistics
import tempfile
import threading
import time
from urllib.request import urlopen


def p95(values):
    return sorted(values)[math.ceil(len(values) * .95) - 1]


def request(url):
    start = time.perf_counter()
    with urlopen(url, timeout=15) as response:
        payload = response.read()
    return (time.perf_counter() - start) * 1000, len(payload)


def proc_stats(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    rss = next((int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS:")), None)
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return {"rss_kib": rss, "cpu_seconds": (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK")}


class Consumer:
    def __init__(self, host, port):
        self.connection = http.client.HTTPConnection(host, port, timeout=12)
        self.connection.request("GET", "/api/events/stream")
        self.response = self.connection.getresponse()
        if self.response.status != 200:
            raise RuntimeError(f"SSE failed with HTTP {self.response.status}")
        self.received = []
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while line := self.response.readline():
                if line.startswith(b"data: "):
                    event = json.loads(line[6:])
                    if isinstance(event, dict) and isinstance(event.get("event_id"), str):
                        self.received.append(event["event_id"])
        except (OSError, ValueError, socket.timeout):
            pass

    def close(self):
        self.connection.close()


def event_load(base, event_file, clients, rate, label):
    expected = [f"{label}-{index}" for index in range(rate)]
    duration = []
    def producer():
        started = time.perf_counter()
        with event_file.open("a", encoding="utf-8") as stream:
            for event_id in expected:
                stream.write(json.dumps({"event_id": event_id, "task_id": "benchmark",
                    "timestamp": datetime.now(timezone.utc).isoformat(), "status": "completed"}) + "\n")
                stream.flush()
                time.sleep(1 / rate)
        duration.append(time.perf_counter() - started)
    worker = threading.Thread(target=producer)
    worker.start()
    timings = [request(base + "/api/graph?limit=2000")[0] for _ in range(20)]
    worker.join()
    deadline = time.monotonic() + 5
    while expected and time.monotonic() < deadline and any(not set(expected).issubset(set(c.received)) for c in clients):
        time.sleep(.05)
    counts = [sum(event_id in set(c.received) for event_id in expected) for c in clients]
    duplicates = [len([event_id for event_id in c.received if event_id in expected]) - counts[index] for index, c in enumerate(clients)]
    return {"clients": len(clients), "events_per_second_target": rate, "sent": len(expected),
        "actual_events_per_second": round(len(expected) / duration[0], 1) if expected and duration[0] else 0,
        "received_per_client": counts, "duplicates_per_client": duplicates,
        "graph_http_ms_p50": round(statistics.median(timings), 2), "graph_http_ms_p95": round(p95(timings), 2)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    if not repo.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        parser.error("benchmark writes synthetic events and only accepts a temporary fixture repository")
    event_file = repo / ".agentgraph" / "events.jsonl"
    if event_file.exists():
        parser.error("fixture already has an event file; refusing to overwrite it")
    event_file.parent.mkdir(exist_ok=True)
    event_file.touch()
    base = f"http://127.0.0.1:{args.port}"
    start_stats = proc_stats(args.pid)
    started = time.perf_counter()
    history = []
    for limit in (20, 200, 1000, 2000):
        cold, size = request(f"{base}/api/graph?limit={limit}")
        timings = [request(f"{base}/api/graph?limit={limit}")[0] for _ in range(20)]
        history.append({"limit": limit, "cold_ms": round(cold, 2), "warm_ms_p50": round(statistics.median(timings), 2),
                        "warm_ms_p95": round(p95(timings), 2), "response_bytes": size, "warm_samples": len(timings)})
    consumers = []
    loads = []
    try:
        for count in (1, 5):
            while len(consumers) < count:
                consumers.append(Consumer("127.0.0.1", args.port))
            for rate in (0, 10, 100):
                loads.append(event_load(base, event_file, consumers, rate, f"c{count}-r{rate}"))
    finally:
        for consumer in consumers:
            consumer.close()
    result = {"method": "localhost HTTP; 20 warm requests per sample; synthetic JSONL events; measured server process",
              "elapsed_seconds": round(time.perf_counter() - started, 2),
              "history": history, "loads": loads, "server_before": start_stats, "server_after": proc_stats(args.pid)}
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
