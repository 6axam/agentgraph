"""Optional read-only adapter for the local OpenCode Bridge 0.3 task database.

This is an implementation-specific integration, not an MCP event subscription.
It never starts the Bridge and never reads the prompt column. Unknown schemas
are reported as unavailable instead of being interpreted optimistically.
"""

from datetime import datetime, timezone
from contextlib import closing
import hashlib
import json
from pathlib import Path, PurePosixPath
import sqlite3
import threading
import time

from workspace_reader import inspect_workspace


class BridgeReader:
    def __init__(self, repo, database, stale_seconds=120):
        self.repo = str(Path(repo).resolve())
        self.database = Path(database).expanduser().resolve()
        self.stale_seconds = stale_seconds
        self.lock = threading.RLock()
        self.last_poll = 0.0
        self.records = []
        self.status = "unknown"
        self.revision = ""
        self.workspaces = {}
        self.probe_thread = None

    def _probe_workspaces(self, candidates):
        results = {}
        for task_id, origin in candidates:
            try:
                results[task_id] = inspect_workspace(self.database.parent / "artifacts", origin)
            except Exception as exc:
                results[task_id] = {"available": False, "reason": f"Workspace inspection failed ({type(exc).__name__})"}
        with self.lock:
            self.workspaces = results

    def poll(self, force=False):
        with self.lock:
            if not force and time.monotonic() - self.last_poll < 1:
                return
            self.last_poll = time.monotonic()
            try:
                if not self.database.is_file():
                    raise FileNotFoundError("Bridge database not found")
                with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
                    db.execute("PRAGMA query_only=ON")
                    columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
                    required = {"id", "project", "model", "status", "created", "updated", "result", "error", "attempts"}
                    if not required.issubset(columns):
                        raise ValueError("Unsupported Bridge database schema")
                    parent_column = "parent_task" if "parent_task" in columns else "NULL"
                    rows = db.execute("SELECT id,model,status,created,updated,"
                        "CASE WHEN length(result) <= 262144 THEN result ELSE NULL END,error,attempts," + parent_column + " "
                        "FROM tasks WHERE project=? ORDER BY updated DESC LIMIT 100", (self.repo,)).fetchall()
                records = []
                parents = {row[0]: row[8] for row in rows}
                candidates = []
                now = time.time()
                for task_id, model, reported, created, updated, result, error, attempts, parent in rows:
                    if not isinstance(task_id, str) or not isinstance(updated, (float, int)):
                        continue
                    status = reported if reported in {"queued", "running", "completed", "failed", "cancelled"} else "unknown"
                    if reported in {"timed_out", "interrupted"}:
                        status = "failed"
                    age = max(0, now - updated)
                    record = {"task_id": task_id, "attempt": str(attempts or 1), "agent_id": None,
                        "model": model, "status": status, "reported_status": reported, "source": "bridge_db",
                        "demo": model == "git-factory/offline-mock:free", "files": [], "commits": [], "events_count": 1,
                        "last_event_age_seconds": round(age, 1),
                        "created_at": datetime.fromtimestamp(created, timezone.utc).isoformat() if isinstance(created, (int, float)) else None,
                        "updated_at": datetime.fromtimestamp(updated, timezone.utc).isoformat()}
                    if status in {"running", "queued"} and (age > self.stale_seconds or updated > now + 300):
                        record["status"] = "stale"
                        record["stale_reason"] = "no recent Bridge update; execution state is unconfirmed"
                    if error:
                        safe = str(error)
                        known = ("Executor failed (", "Task exceeded its timeout", "Cancelled by user", "Bridge restarted;",
                                 "AUTH_FAILED (credential); details withheld", "SANDBOX_SETUP_FAILED (binary_discovery); details withheld",
                                 "BROKER_START_FAILED (broker_start); details withheld", "TOOL_EXECUTION_FAILED (sandbox_or_opencode); details withheld",
                                 "PROVIDER_TIMEOUT (model_catalog); details withheld", "MODEL_UNAVAILABLE (model_catalog); details withheld",
                                 "MODEL_UNAVAILABLE (model_verification); details withheld", "WORKSPACE_PREPARE_FAILED (workspace_prepare); details withheld",
                                 "INTERNAL_ERROR (unknown); details withheld")
                        record["error"] = safe[:300] if safe.startswith(known[:4]) or safe in known[4:] else "Bridge reported an error; details withheld"
                    if result:
                        try:
                            parsed = json.loads(result)
                            if isinstance(parsed, dict) and parsed.get("demo") is True:
                                record["demo"] = True
                            changes = parsed.get("changes", {}) if isinstance(parsed, dict) else {}
                            factory_commit = parsed.get("factory_commit") if isinstance(parsed, dict) else None
                            if isinstance(factory_commit, dict):
                                sha = factory_commit.get("commit_sha")
                                digest = factory_commit.get("review_digest")
                                if (isinstance(sha, str) and len(sha) in (40, 64)
                                        and all(c in "0123456789abcdef" for c in sha)
                                        and isinstance(digest, str) and digest == parsed.get("review_digest")):
                                    record["commits"].append(sha)
                            checks = parsed.get("tests") if isinstance(parsed, dict) else None
                            if (isinstance(checks, dict) and checks.get("review_digest") == parsed.get("review_digest")
                                    and checks.get("suite") == "python_unittest" and isinstance(checks.get("passed"), bool)
                                    and type(checks.get("tests_run")) is int and 0 <= checks["tests_run"] <= 1000000):
                                record["tests"] = {"suite": "python_unittest", "passed": checks["passed"], "tests_run": checks["tests_run"]}
                            merge = parsed.get("factory_merge") if isinstance(parsed, dict) else None
                            if isinstance(merge, dict) and isinstance(factory_commit, dict):
                                sha = merge.get("merge_commit")
                                check = merge.get("tests")
                                if (merge.get("feature_commit") == factory_commit.get("commit_sha")
                                        and isinstance(sha, str) and len(sha) in (40, 64)
                                        and all(c in "0123456789abcdef" for c in sha)
                                        and isinstance(check, dict) and check.get("suite") == "python_unittest"
                                        and check.get("passed") is True and type(check.get("tests_run")) is int
                                        and 0 < check["tests_run"] <= 1000000):
                                    record["verification"] = f"Merge {sha[:12]}: {check['tests_run']} integration tests passed (reported)"
                            files = changes.get("files", []) if isinstance(changes, dict) else []
                            for item in files if isinstance(files, list) else []:
                                name = item.get("path") if isinstance(item, dict) else None
                                if isinstance(name, str) and len(name) <= 512:
                                    path = PurePosixPath(name)
                                    if not path.is_absolute() and ".." not in path.parts:
                                        record["files"].append(name)
                        except (ValueError, TypeError):
                            pass
                    if reported in {"queued", "running"} or (reported in {"completed", "failed", "timed_out"} and age <= 600):
                        origin = task_id
                        visited = set()
                        while parents.get(origin) and origin not in visited and len(visited) < 10:
                            visited.add(origin)
                            origin = parents[origin]
                        if origin in visited or parents.get(origin) or (parent and origin not in parents):
                            record["workspace"] = {"available": False, "reason": "Workspace origin is unavailable"}
                        elif len(candidates) >= 5:
                            record["workspace"] = {"available": False, "reason": "Workspace monitoring limit reached"}
                        else:
                            candidates.append((task_id, origin))
                            record["workspace"] = self.workspaces.get(task_id, {"available": False, "reason": "Waiting for workspace"})
                            if record["workspace"].get("base_sha"):
                                record["base_sha"] = record["workspace"]["base_sha"]
                            for item in record["workspace"].get("files", []):
                                if item["path"] not in record["files"]:
                                    record["files"].append(item["path"])
                    records.append(record)
                self.records = records
                self.status = "available"
                if candidates and (self.probe_thread is None or not self.probe_thread.is_alive()):
                    self.probe_thread = threading.Thread(target=self._probe_workspaces, args=(candidates,), daemon=True)
                    self.probe_thread.start()
            except (sqlite3.Error, OSError, ValueError, OverflowError):
                self.records = []
                self.status = "unavailable"
            # Age changes alone do not generate a stream event every second.
            comparable = [{k: v for k, v in row.items() if k != "last_event_age_seconds"} for row in self.records]
            self.revision = hashlib.sha256(json.dumps([self.status, comparable], sort_keys=True).encode()).hexdigest()

    def snapshot(self):
        self.poll()
        with self.lock:
            return [record.copy() for record in self.records]

    def health(self):
        self.poll()
        with self.lock:
            return {"record_source": self.status, "bridge_process_available": None, "revision": self.revision}
