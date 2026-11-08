"""Incremental JSONL ingestion and conservative task-state aggregation."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import os
import secrets
from pathlib import Path
import threading
import time


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)
        return result.timestamp()
    except (ValueError, OverflowError):
        return None


def event_time(event):
    for field in ("timestamp", "updated_at", "finished_at", "started_at"):
        value = parse_time(event.get(field))
        if value is not None:
            return value
    return None


class EventReader:
    """One shared reader per repository; consumers use numeric stream IDs.

    The in-memory replay buffer is bounded. Rotation/truncation restarts reading
    at byte zero and content IDs suppress duplicates retained in the buffer.
    """

    def __init__(self, repo, stale_seconds=120, capacity=2000, chunk_size=1024 * 1024, max_event_bytes=65536):
        self.path = Path(repo) / ".agentgraph" / "events.jsonl"
        self.stale_seconds = stale_seconds
        self.capacity = capacity
        self.chunk_size = chunk_size
        self.max_event_bytes = max_event_bytes
        self.lock = threading.RLock()
        self.identity = None
        self.offset = 0
        self.pending = b""
        self.boundary = b""
        self.mtime_ns = None
        self.records = deque()
        self.seen = set()
        self.sequence = 0
        self.epoch = secrets.token_hex(8)
        self.evicted = 0
        self.invalid = 0
        self.last_check = 0.0
        self.catching_up = False
        self.present = False

    def poll(self, force=False):
        with self.lock:
            now = time.monotonic()
            if not force and now - self.last_check < 0.25:
                return
            self.last_check = now
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                self.present = False
                return
            self.present = True
            identity = (stat.st_dev, stat.st_ino)
            if identity != self.identity or stat.st_size < self.offset:
                self.identity = identity
                self.offset = 0
                self.pending = b""
                self.boundary = b""
            try:
                with self.path.open("rb") as stream:
                    actual = os.fstat(stream.fileno())
                    if (actual.st_dev, actual.st_ino) != self.identity:
                        self.identity = (actual.st_dev, actual.st_ino)
                        self.offset = 0
                        self.pending = b""
                        self.boundary = b""
                    if self.offset and self.boundary and actual.st_mtime_ns != self.mtime_ns:
                        stream.seek(self.offset - len(self.boundary))
                        if stream.read(len(self.boundary)) != self.boundary:
                            self.offset = 0
                            self.pending = b""
                            self.boundary = b""
                    stream.seek(self.offset)
                    chunk = stream.read(self.chunk_size)
            except FileNotFoundError:
                self.present = False
                return
            self.offset += len(chunk)
            self.boundary = (self.boundary + chunk)[-64:]
            self.mtime_ns = actual.st_mtime_ns
            self.catching_up = self.offset < actual.st_size
            lines = (self.pending + chunk).split(b"\n")
            self.pending = lines.pop()
            if len(self.pending) > self.max_event_bytes:
                # Bound a malformed unterminated record. Its remaining bytes are
                # rejected until a newline arrives, rather than parsed as JSON.
                self.pending = b"\xff"
                self.invalid += 1
            for line in lines:
                if not line.strip():
                    continue
                try:
                    if len(line) > self.max_event_bytes:
                        raise ValueError("event exceeds size limit")
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError("event must be an object")
                    if event.get("schema_version", 1) not in (1, "1"):
                        raise ValueError("unsupported event schema")
                    for field in ("task_id", "agent_id", "model", "status", "timestamp", "started_at", "finished_at"):
                        if event.get(field) is not None and not isinstance(event[field], str):
                            raise ValueError("invalid event field")
                except (ValueError, UnicodeDecodeError):
                    self.invalid += 1
                    continue
                raw_id = event.get("event_id") or event.get("id")
                if not isinstance(raw_id, (str, int)) or not str(raw_id):
                    canonical = json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    raw_id = hashlib.sha256(canonical.encode()).hexdigest()
                event_id = str(raw_id)
                if event_id in self.seen:
                    continue
                self.sequence += 1
                self.records.append((self.sequence, event_id, event))
                self.seen.add(event_id)
                while len(self.records) > self.capacity:
                    _, removed_id, _ = self.records.popleft()
                    self.seen.discard(removed_id)
                    self.evicted += 1

    def snapshot(self):
        self.poll()
        with self.lock:
            return [record[2].copy() for record in self.records]

    def replay(self, after):
        self.poll()
        with self.lock:
            oldest = self.records[0][0] if self.records else self.sequence + 1
            if after < oldest - 1 or after > self.sequence:
                return None, self.sequence
            return [(seq, event.copy()) for seq, _, event in self.records if seq > after], self.sequence

    def health(self):
        self.poll()
        with self.lock:
            stamps = [stamp for _, _, event in self.records if (stamp := event_time(event)) is not None]
            now = time.time()
            skewed = any(stamp > now + 300 for stamp in stamps)
            latest = max((stamp for stamp in stamps if stamp <= now + 300), default=None)
            age = max(0, now - latest) if latest is not None else None
            return {"source": "jsonl", "file_present": self.present, "bridge_available": None,
                    "last_event_age_seconds": round(age, 1) if age is not None else None,
                    "status": "missing" if not self.present else "clock_skew" if age is None and skewed else "unknown" if age is None else
                              "recent" if age <= self.stale_seconds else "stale",
                    "clock_skew_detected": skewed,
                    "revision": self.sequence, "epoch": self.epoch, "invalid_events": self.invalid,
                    "history_truncated": self.evicted > 0,
                    "catching_up": self.catching_up}

    def tasks(self, now=None):
        now = time.time() if now is None else now
        records = list(enumerate(self.snapshot()))
        # Unknown timestamps retain arrival order but cannot prove freshness.
        records.sort(key=lambda item: (event_time(item[1]) if event_time(item[1]) is not None else float("-inf"), item[0]))
        tasks = {}
        for _, event in records:
            task_id = str(event.get("task_id") or "unknown")
            attempt = str(event.get("attempt") or "1")
            key = (task_id, attempt)
            task = tasks.setdefault(key, {"task_id": task_id, "attempt": attempt, "agent_id": None,
                "model": None, "status": "unknown", "events_count": 0, "files": [], "commits": [],
                "demo": task_id.startswith("task_demo_") or event.get("demo") is True, "source": "jsonl"})
            for field in ("status", "error", "started_at", "finished_at", "model", "agent_id", "tests",
                          "retries", "reviewer", "outcome", "verification", "duration_seconds",
                          "base_sha", "head_sha", "timestamp", "updated_at"):
                if event.get(field) is not None:
                    task[field] = event[field]
            if task["status"] not in ("unknown", "queued", "running", "started", "completed", "failed", "cancelled", "stale"):
                task["reported_status"] = task["status"]
                task["status"] = "unknown"
            for field in ("files", "commits"):
                values = event.get(field, [])
                if isinstance(values, list):
                    for value in values:
                        if isinstance(value, str) and value not in task[field]:
                            task[field].append(value)
            stamp = event_time(event)
            if stamp is not None:
                task["_last_stamp"] = max(task.get("_last_stamp", stamp), stamp)
            task["events_count"] += 1
            task["demo"] = task["demo"] or event.get("demo") is True
        for task in tasks.values():
            stamp = task.pop("_last_stamp", None)
            age = max(0, now - stamp) if stamp is not None else None
            task["last_event_age_seconds"] = round(age, 1) if age is not None else None
            if task["status"] in ("started", "running", "queued") and (age is None or age > self.stale_seconds or stamp > now + 300):
                task["reported_status"] = task["status"]
                task["status"] = "stale"
                task["stale_reason"] = "missing timestamp" if age is None else "clock skew" if stamp > now + 300 else "heartbeat expired"
        return list(tasks.values())
