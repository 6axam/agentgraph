#!/usr/bin/env python3
"""Local HTTP transport for Git observability and offline orchestration."""

import argparse
import hashlib
import json
import secrets
import signal
import threading
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bridge_reader import BridgeReader
from events_reader import EventReader
from git_reader import GitError, GitReader
from orchestration.http_api import handle as handle_control_api


FRONTEND = Path(__file__).resolve().parent / "frontend"
_readers = {}
_readers_lock = threading.Lock()
_event_readers = {}
_event_readers_lock = threading.Lock()
_stream_slots = threading.BoundedSemaphore(8)
_bridge_readers = {}


def reader_for(repo, limit=200):
    path = Path(repo).resolve()
    key = (path, limit)
    with _readers_lock:
        if key not in _readers:
            if len(_readers) >= 12:
                _readers.pop(next(iter(_readers)))
            _readers[key] = GitReader(path, limit=limit)
        return _readers[key]


def event_reader_for(repo, stale_seconds=120):
    path = Path(repo).resolve()
    with _event_readers_lock:
        if path not in _event_readers:
            _event_readers[path] = EventReader(path, stale_seconds=stale_seconds)
        return _event_readers[path]


def events(repo):
    return event_reader_for(repo).snapshot()


def task_summary(repo):
    tasks = event_reader_for(repo).tasks()
    bridge = _bridge_readers.get(Path(repo).resolve())
    if bridge is None:
        return tasks
    by_key = {(task["task_id"], task.get("attempt", "1")): task for task in tasks}
    for record in bridge.snapshot():
        key = (record["task_id"], record["attempt"])
        task = by_key.get(key)
        if task is None:
            tasks.append(record)
            continue
        # Only join records with the same task and attempt; preserve fields the
        # Bridge does not report. The most recent timestamp owns the status.
        event_age, bridge_age = task.get("last_event_age_seconds"), record.get("last_event_age_seconds")
        if bridge_age is not None and (event_age is None or bridge_age <= event_age):
            for name in ("status", "reported_status", "stale_reason", "error", "last_event_age_seconds"):
                if name in record:
                    task[name] = record[name]
        task["model"] = record.get("model") or task.get("model")
        task["source"] = "jsonl+bridge_db"
        if record.get("workspace"):
            task["workspace"] = record["workspace"]
        if record.get("base_sha"):
            task["base_sha"] = record["base_sha"]
        for name in ("tests", "verification"):
            if name in record:
                task[name] = record[name]
        for sha in record.get("commits", []):
            if sha not in task["commits"]:
                task["commits"].append(sha)
        for name in record["files"]:
            if name not in task["files"]:
                task["files"].append(name)
    return tasks


def source_health(repo):
    source = event_reader_for(repo).health()
    bridge = _bridge_readers.get(Path(repo).resolve())
    source["bridge"] = bridge.health() if bridge else {"record_source": "disabled", "bridge_process_available": None}
    return source


def _duration(task):
    reported = task.get("duration_seconds")
    if isinstance(reported, (int, float)) and not isinstance(reported, bool) and 0 <= reported < 10**9:
        return reported
    try:
        start = datetime.fromisoformat(task["started_at"].replace("Z", "+00:00"))
        finish = datetime.fromisoformat(task["finished_at"].replace("Z", "+00:00"))
        return max(0, (finish - start).total_seconds())
    except (KeyError, TypeError, ValueError):
        return None


def _telemetry(commits, tasks):
    result = {}
    for task in tasks:
        if task.get("demo"):
            continue
        for value in task["commits"]:
            if len(value) < 4 or any(c not in "0123456789abcdefABCDEF" for c in value):
                continue
            matches = [c["sha"] for c in commits if c["sha"].startswith(value.lower())]
            if len(matches) != 1:
                continue
            meta = {key: task[key] for key in ("task_id", "agent_id", "model", "status", "reviewer",
                    "outcome", "verification", "tests", "error", "retries", "demo") if task.get(key) is not None}
            duration = _duration(task)
            if duration is not None:
                meta["duration_seconds"] = duration
            # Ambiguous attribution is intentionally not assigned.
            sha = matches[0]
            if sha not in result:
                result[sha] = meta
            elif result[sha] != meta:
                result[sha] = None
    return result


def graph(repo, limit=200):
    if not 1 <= limit <= 2000:
        raise ValueError("History limit must be between 1 and 2000")
    snapshot = reader_for(repo, limit=limit).snapshot()
    tasks = task_summary(repo)
    telemetry = _telemetry(snapshot["commits"], tasks)
    commits = [{**commit, "telemetry": telemetry.get(commit["sha"])} for commit in snapshot["commits"]]
    working = []
    isolated = []
    project_shas = {commit["sha"] for commit in commits}
    for task in tasks:
        if not task.get("demo") and task.get("workspace") is not None:
            workspace = task["workspace"]
            ongoing = task.get("status") in ("running", "started", "queued", "stale")
            if ongoing or workspace.get("files") or workspace.get("commits"):
                base_sha = workspace.get("base_sha")
                isolated.append({"task_id": task["task_id"], "attempt": task.get("attempt", "1"),
                    "model": task.get("model"), "agent_id": task.get("agent_id"),
                    "status": task.get("status"), "source": "bridge_db", "base_sha": base_sha,
                    "base_visible": base_sha in project_shas, "workspace_available": workspace.get("available", False),
                    "workspace_reason": workspace.get("reason"), "files": workspace.get("files", []),
                    "commits": workspace.get("commits", []), "isolated_head": workspace.get("isolated_head"),
                    "fingerprint": workspace.get("fingerprint"), "last_file_change_at": workspace.get("last_file_change_at")})
        if task.get("demo") or task.get("status") not in ("running", "started", "queued"):
            continue
        for name in task["files"]:
            identity = json.dumps([task["task_id"], task.get("agent_id"), name], ensure_ascii=False)
            working.append({"id": "task-" + hashlib.sha256(identity.encode()).hexdigest()[:20], "type": "task",
                            "file": name, "task_id": task["task_id"], "agent_id": task.get("agent_id"),
                            "model": task.get("model"), "status": task.get("status"),
                            "demo": task.get("demo", False), "base_sha": task.get("base_sha"),
                            "head_sha": task.get("head_sha")})
    try:
        local, truncated = reader_for(repo, limit=limit).working_tree()
        working.extend(local)
        working_error = None
    except GitError:
        truncated = False
        working_error = "Working-tree status is unavailable"
    return {**snapshot, "commits": commits, "working": working, "isolated": isolated,
            "working_tree_truncated": truncated, "working_tree_error": working_error}


class Handler(SimpleHTTPRequestHandler):
    stream_slots = _stream_slots

    def __init__(self, *args, repo=None, **kwargs):
        self.repo = Path(repo)
        super().__init__(*args, directory=str(FRONTEND), **kwargs)

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; frame-ancestors 'self'")
        super().end_headers()

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            if handle_control_api(self, "GET"):
                return
            host = urlsplit("http://" + self.headers.get("Host", "")).hostname
            if host not in ("127.0.0.1", "localhost"):
                return self.send_json({"error": "Invalid local Host header"}, 403)
            if url.path == "/" and getattr(self.server, "read_only", False):
                self.send_response(302)
                self.send_header("Location", "/git.html")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if url.path == "/health":
                return self.send_json({"status": "ok", "repo": self.repo.name,
                                       "telemetry": source_health(self.repo)})
            if url.path == "/api/graph":
                limit = int(parse_qs(url.query).get("limit", ["200"])[0])
                return self.send_json(graph(self.repo, limit=limit))
            if url.path == "/api/events":
                return self.send_json({"events": events(self.repo), "source": source_health(self.repo)})
            if url.path == "/api/tasks":
                return self.send_json({"tasks": task_summary(self.repo), "source": source_health(self.repo)})
            if url.path == "/api/model-advisor":
                return self.send_json({"status": "disabled", "dispatch": "disabled",
                    "reason": "No verified runtime catalog or model measurements are connected"})
            if url.path == "/api/events/stream":
                return self.stream_events()
            if url.path.startswith("/api/commits/"):
                value = url.path.removeprefix("/api/commits/")
                query = parse_qs(url.query)
                offset = int(query.get("offset", ["0"])[0])
                limit = int(query.get("limit", ["65536"])[0])
                reader = reader_for(self.repo)
                sha, commit = reader.details(value)
                telemetry = _telemetry(reader.snapshot()["commits"], task_summary(self.repo)).get(sha)
                files, files_truncated = (None, False) if commit.get("shallow_boundary") or offset else reader.changed_files(sha)
                return self.send_json({"commit": {**commit, "telemetry": telemetry},
                                       "changed_files": files, "files_truncated": files_truncated,
                                       **reader.diff_page(sha, offset, limit)})
            if url.path.startswith("/api/"):
                return self.send_json({"error": "Unknown API endpoint"}, 404)
            return super().do_GET()
        except (BrokenPipeError, ConnectionResetError):
            return
        except ValueError as exc:
            return self.send_json({"error": str(exc)}, 400)
        except LookupError as exc:
            return self.send_json({"error": str(exc)}, 404)
        except (GitError, OSError) as exc:
            message = str(exc).replace(str(self.repo), self.repo.name)
            return self.send_json({"error": message}, 500)

    def log_message(self, *args):
        pass

    def do_POST(self):
        if not handle_control_api(self, "POST"):
            self.send_json({"error": "Unknown management endpoint"}, 404)

    def do_PATCH(self):
        if not handle_control_api(self, "PATCH"):
            self.send_json({"error": "Unknown management endpoint"}, 404)

    def do_DELETE(self):
        if not handle_control_api(self, "DELETE"):
            self.send_json({"error": "Unknown management endpoint"}, 404)

    def stream_events(self):
        if not _stream_slots.acquire(blocking=False):
            return self.send_json({"error": "Too many event streams"}, 503)
        try:
            reader = event_reader_for(self.repo)
            bridge = _bridge_readers.get(self.repo.resolve())
            git_reader = reader_for(self.repo)
            reader.poll(force=True)
            raw_last = self.headers.get("Last-Event-ID")
            resync = False
            try:
                if raw_last is None:
                    last = None
                else:
                    epoch, sequence = raw_last.split(":", 1)
                    if epoch != reader.epoch:
                        resync = True
                        last = None
                    else:
                        last = int(sequence)
                if last is not None and last < 0:
                    last = None
                    resync = True
            except ValueError:
                last = None
                resync = raw_last is not None
            try:
                git_revision = git_reader.watch_revision()
            except GitError:
                git_revision = None
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            if last is None:
                last = reader.health()["revision"]
                kind = "resync" if resync else "snapshot"
                self.wfile.write(f"id: {reader.epoch}:{last}\nevent: {kind}\ndata: {{}}\n\n".encode())
                self.wfile.flush()
            heartbeat = time.monotonic()
            bridge_revision = bridge.health()["revision"] if bridge else None
            # Bridge snapshots have an independent revision; always refresh on
            # connect, even when JSONL events can be replayed from a cursor.
            if bridge:
                self.wfile.write(b"event: bridge\ndata: {}\n\n")
                self.wfile.flush()
            while True:
                try:
                    current_git = git_reader.watch_revision()
                    if current_git != git_revision:
                        self.wfile.write(b"event: git\ndata: {}\n\n")
                        self.wfile.flush()
                        git_revision = current_git
                except GitError:
                    if git_revision is not None:
                        self.wfile.write(b"event: git\ndata: {}\n\n")
                        self.wfile.flush()
                        git_revision = None
                records, latest = reader.replay(last)
                if records is None:
                    last = latest
                    self.wfile.write(f"id: {reader.epoch}:{last}\nevent: resync\ndata: {{}}\n\n".encode())
                    self.wfile.flush()
                else:
                    for seq, event in records:
                        data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                        self.wfile.write(f"id: {reader.epoch}:{seq}\ndata: {data}\n\n".encode())
                        last = seq
                    if records:
                        self.wfile.flush()
                if bridge:
                    current = bridge.health()["revision"]
                    if current != bridge_revision:
                        self.wfile.write(b"event: bridge\ndata: {}\n\n")
                        self.wfile.flush()
                        bridge_revision = current
                if time.monotonic() - heartbeat >= 5:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    heartbeat = time.monotonic()
                time.sleep(0.5)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            _stream_slots.release()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--stale-after", type=int, default=120, help="task heartbeat timeout in seconds")
    parser.add_argument("--bridge-db", help="optional read-only path to an OpenCode Bridge 0.3 task database")
    parser.add_argument("--state-dir", help="orchestration state directory (default: REPO/.agentgraph/control)")
    parser.add_argument("--token-file", help="optional path to persist the local management token (mode 0600)")
    parser.add_argument("--read-only", action="store_true", help="disable all orchestration and keep legacy Git inspection")
    args = parser.parse_args()
    if args.host != "127.0.0.1":
        parser.error("Only 127.0.0.1 is supported; remote management is disabled")
    repo = Path(args.repo).resolve()
    try:
        reader_for(repo).snapshot()
    except (GitError, OSError, ValueError) as exc:
        parser.error(f"Repository is unavailable: {exc}")
    if args.stale_after < 1:
        parser.error("--stale-after must be positive")
    event_reader_for(repo, stale_seconds=args.stale_after)
    if args.bridge_db:
        _bridge_readers[repo] = BridgeReader(repo, args.bridge_db, stale_seconds=args.stale_after)
    server = ThreadingHTTPServer((args.host, args.port), lambda *a: Handler(*a, repo=repo))
    server.daemon_threads = True
    server.read_only = args.read_only
    platform = None
    if not args.read_only:
        from orchestration.service import Platform
        try:
            platform = Platform(repo, args.state_dir)
        except (ValueError, OSError) as exc:
            server.server_close()
            parser.error(str(exc))
        server.platform = platform
        server.control_token = secrets.token_urlsafe(32)
        if args.token_file:
            import os
            # O_NOFOLLOW prevents overwriting a symlink target with a secret.
            fd = os.open(args.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as token_file:
                os.fchmod(token_file.fileno(), 0o600)
                token_file.write(server.control_token + "\n")
    def shutdown_signal(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, shutdown_signal)
    print(f"AgentGraph: http://{args.host}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if platform:
            platform.close()


if __name__ == "__main__":
    main()
