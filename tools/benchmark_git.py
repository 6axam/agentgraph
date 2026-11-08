#!/usr/bin/env python3
"""Reproducible local Git fixture benchmark; no network or LLM calls."""

import argparse
import importlib.util
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import git_reader  # noqa: E402


def git(repo, *args, data=None):
    return subprocess.run(["git", "-C", str(repo), *args], input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True).stdout


def fixture(repo, count, extra_refs):
    git(repo, "init", "-q", "-b", "main")
    stream = bytearray()
    for index in range(count):
        blob_mark, commit_mark = index * 2 + 1, index * 2 + 2
        blob = f"version {index}\n".encode()
        message = f"Commit {index}".encode()
        stream.extend(f"blob\nmark :{blob_mark}\ndata {len(blob)}\n".encode() + blob + b"\n")
        stream.extend(f"commit refs/heads/main\nmark :{commit_mark}\ncommitter Bench <bench@example.invalid> {1700000000+index} +0000\ndata {len(message)}\n".encode() + message + b"\n")
        if index:
            stream.extend(f"from :{commit_mark - 2}\n".encode())
        stream.extend(f"M 100644 :{blob_mark} data.txt\n\n".encode())
    stream.extend(b"done\n")
    git(repo, "fast-import", "--quiet", data=bytes(stream))
    for index in range(extra_refs):
        git(repo, "update-ref", f"refs/heads/bench-{index}", "refs/heads/main")


def percentile(values, fraction):
    values = sorted(values)
    return values[max(0, int((len(values) * fraction) + .999999) - 1)]


def legacy_from_zip(path):
    if not path:
        return None
    with zipfile.ZipFile(path) as archive:
        name = next(name for name in archive.namelist() if name.endswith('/backend.py'))
        source = archive.read(name)
    spec = importlib.util.spec_from_loader("baseline_backend", loader=None)
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, name, "exec"), module.__dict__)
    return module


def measure(repo, count, extra_refs, samples, legacy):
    row = {"commits_in_repo": count, "additional_refs": extra_refs}
    if legacy:
        calls = [0]
        original = legacy.git
        def counted(*args):
            calls[0] += 1
            return original(*args)
        legacy.git = counted
        try:
            start = time.perf_counter()
            graph = legacy.graph(repo)
            row["baseline_ms_single"] = round((time.perf_counter() - start) * 1000, 2)
            row["baseline_git_calls"] = calls[0]
            row["baseline_nodes"] = len(graph["commits"])
        finally:
            legacy.git = original
    calls = [0]
    original = git_reader.run_git
    def counted(*args, **kwargs):
        calls[0] += 1
        return original(*args, **kwargs)
    git_reader.run_git = counted
    try:
        reader = git_reader.GitReader(repo, limit=2000)
        start = time.perf_counter()
        graph = reader.snapshot()
        row["cold_ms"] = round((time.perf_counter() - start) * 1000, 2)
        row["cold_git_calls"] = calls[0]
        calls[0] = 0
        timings = []
        for _ in range(samples):
            start = time.perf_counter()
            reader.snapshot()
            timings.append((time.perf_counter() - start) * 1000)
        row["warm_ms_p50"] = round(statistics.median(timings), 2)
        row["warm_ms_p95"] = round(percentile(timings, .95), 2)
        row["warm_git_calls"] = calls[0] // samples
        row["warm_samples"] = samples
        row["nodes"] = len(graph["commits"])
        row["history_rebuilds"] = reader.rebuilds
    finally:
        git_reader.run_git = original
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-zip")
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("samples must be positive")
    legacy = legacy_from_zip(args.baseline_zip)
    rows = []
    with tempfile.TemporaryDirectory(prefix="agentgraph-bench-") as directory:
        for count in (20, 200, 1000, 2000):
            for refs in (1, 4, 16):
                repo = Path(directory) / f"c{count}-r{refs}"
                repo.mkdir()
                fixture(repo, count, refs)
                row = measure(repo, count, refs, args.samples, legacy)
                rows.append(row)
                print(f"{count} commits + {refs} refs: cold {row['cold_ms']} ms, warm p95 {row['warm_ms_p95']} ms", flush=True)
    result = {"method": "linear histories, distinct file contents, extra refs point to tip; Python process on local machine",
              "baseline_note": "legacy graph is capped at 200 commits; single sample per fixture",
              "children_cpu_seconds": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime + resource.getrusage(resource.RUSAGE_CHILDREN).ru_stime, 3),
              "python_peak_rss_kib_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
              "rows": rows}
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
