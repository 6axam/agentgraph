import json
from contextlib import closing
import http.client
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import backend
from bridge_reader import BridgeReader


class BridgeReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agentgraph-bridge-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve()
        self.db = self.repo / "tasks.sqlite3"
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("CREATE TABLE tasks (id TEXT, project TEXT, prompt TEXT, model TEXT, status TEXT, created REAL, updated REAL, result TEXT, error TEXT, attempts INTEGER)")
            result = json.dumps({"summary": "SECRET SUMMARY", "changes": {"files": [{"path": "src/a.py"}, {"path": "../unsafe"}]}, "diff": "SECRET DIFF"})
            connection.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?)", ("task-1", str(self.repo), "SECRET PROMPT", "model", "completed", time.time()-5, time.time(), result, None, 1))
            connection.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?)", ("task-2", str(self.repo), "SECRET PROMPT", "model", "running", time.time()-500, time.time()-500, None, "SECRET ERROR", 1))

    def test_read_only_adapter_whitelists_fields_and_marks_stale(self):
        reader = BridgeReader(self.repo, self.db, stale_seconds=60)
        records = {item["task_id"]: item for item in reader.snapshot()}
        self.assertEqual(reader.health()["record_source"], "available")
        self.assertEqual(records["task-1"]["files"], ["src/a.py"])
        self.assertEqual(records["task-2"]["status"], "stale")
        self.assertNotIn("SECRET", json.dumps(records))
        self.assertIsNone(records["task-1"]["agent_id"])

    def test_backend_uses_adapter_only_when_enabled(self):
        self.assertEqual(backend.task_summary(self.repo), [])
        backend._bridge_readers[self.repo] = BridgeReader(self.repo, self.db)
        self.addCleanup(backend._bridge_readers.pop, self.repo, None)
        self.assertEqual(len(backend.task_summary(self.repo)), 2)

    def test_missing_database_reports_unavailable(self):
        self.assertEqual(BridgeReader(self.repo, self.repo / "missing.db").health()["record_source"], "unavailable")

    def test_poll_closes_connections_in_success_and_schema_failure(self):
        connect = sqlite3.connect
        connections = []
        def track(*args, **kwargs):
            db = connect(*args, **kwargs)
            connections.append(db)
            return db
        with patch("bridge_reader.sqlite3.connect", side_effect=track):
            reader = BridgeReader(self.repo, self.db)
            reader.poll(force=True)
            with closing(connect(self.db)) as db, db:
                db.execute("DROP TABLE tasks")
            reader.poll(force=True)
            self.assertEqual(reader.status, "unavailable")
        self.assertEqual(len(connections), 2)
        for db in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")

    def test_safe_error_code_is_shown_but_appended_data_is_not(self):
        safe = "AUTH_FAILED (credential); details withheld"
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE tasks SET error=? WHERE id='task-1'", (safe,))
            connection.execute("UPDATE tasks SET error=? WHERE id='task-2'", (safe + ' SECRET',))
        records = {item['task_id']: item for item in BridgeReader(self.repo, self.db).snapshot()}
        self.assertEqual(records['task-1']['error'], safe)
        self.assertNotIn('SECRET', records['task-2']['error'])

    def test_factory_commit_requires_matching_review_digest(self):
        sha, digest = 'a' * 40, 'b' * 64
        good = {'review_digest': digest, 'factory_commit': {'commit_sha': sha, 'review_digest': digest}}
        bad = {'review_digest': digest, 'factory_commit': {'commit_sha': sha, 'review_digest': 'c' * 64}}
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE tasks SET result=? WHERE id='task-1'", (json.dumps(good),))
            connection.execute("UPDATE tasks SET result=? WHERE id='task-2'", (json.dumps(bad),))
        records = {item['task_id']: item for item in BridgeReader(self.repo, self.db).snapshot()}
        self.assertEqual(records['task-1']['commits'], [sha])
        self.assertEqual(records['task-2']['commits'], [])

    def test_factory_checks_and_merge_are_sanitized(self):
        sha, merge, digest = 'a' * 40, 'c' * 40, 'b' * 64
        data = {'review_digest': digest, 'factory_commit': {'commit_sha': sha, 'review_digest': digest},
                'tests': {'suite': 'python_unittest', 'passed': True, 'tests_run': 2, 'review_digest': digest, 'output': 'SECRET'},
                'factory_merge': {'feature_commit': sha, 'merge_commit': merge,
                                  'tests': {'suite': 'python_unittest', 'passed': True, 'tests_run': 3, 'output': 'SECRET'}}}
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE tasks SET result=? WHERE id='task-1'", (json.dumps(data),))
        record = next(item for item in BridgeReader(self.repo, self.db).snapshot() if item['task_id'] == 'task-1')
        self.assertEqual(record['tests']['tests_run'], 2)
        self.assertIn(merge[:12], record['verification'])
        self.assertNotIn('SECRET', json.dumps(record))

    def test_bridge_database_changes_notify_sse_without_dispatch(self):
        backend._bridge_readers[self.repo] = BridgeReader(self.repo, self.db)
        self.addCleanup(backend._bridge_readers.pop, self.repo, None)
        server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: backend.Handler(*args, repo=self.repo))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request("GET", "/api/events/stream")
        response = connection.getresponse()
        seen_bridge = False
        while not seen_bridge:
            seen_bridge = response.readline().decode().strip() == "event: bridge"
        with closing(sqlite3.connect(self.db)) as database, database:
            database.execute("UPDATE tasks SET status='failed',updated=? WHERE id='task-1'", (time.time(),))
        while True:
            if response.readline().decode().strip() == "event: bridge":
                break
        self.assertEqual(next(t for t in backend.task_summary(self.repo) if t["task_id"] == "task-1")["status"], "failed")
        connection.close()


if __name__ == "__main__":
    unittest.main()
