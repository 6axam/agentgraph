import json
from contextlib import closing
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from workspace_reader import inspect_workspace
from bridge_reader import BridgeReader


class WorkspaceReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agentgraph-workspace-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.artifacts = self.root / "artifacts"
        self.task_id = "task_" + "a" * 32
        self.task_root = self.artifacts / self.task_id
        self.snapshot = self.task_root / "snapshot"
        self.workspace = self.task_root / "workspace"
        self.snapshot.mkdir(parents=True)
        self.git(self.snapshot, "init", "-q", "-b", "main")
        self.git(self.snapshot, "config", "user.name", "Test author")
        self.git(self.snapshot, "config", "user.email", "test@example.invalid")
        (self.snapshot / "file.txt").write_text("base\n")
        self.git(self.snapshot, "add", "file.txt")
        self.git(self.snapshot, "commit", "-qm", "Sanitized snapshot")
        self.snapshot_sha = self.git(self.snapshot, "rev-parse", "HEAD")
        self.git(self.snapshot, "worktree", "add", "-qb", "bridge/test", str(self.workspace), "HEAD")
        (self.task_root / "manifest.json").write_text(json.dumps({"base_commit": "a" * 40}))

    def git(self, repo, *args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.PIPE).strip()

    def test_actual_uncommitted_files_and_isolated_commits(self):
        (self.workspace / "file.txt").write_text("base\nchanged\n")
        first = inspect_workspace(self.artifacts, self.task_id)
        self.assertTrue(first["available"])
        self.assertEqual(first["base_sha"], "a" * 40)
        self.assertEqual(first["files"][0]["path"], "file.txt")
        self.assertEqual(first["commits"], [])
        (self.workspace / "file.txt").write_text("base\nchanged again\n")
        second = inspect_workspace(self.artifacts, self.task_id)
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])
        self.git(self.workspace, "add", "file.txt")
        self.git(self.workspace, "commit", "-qm", "Isolated work")
        commit = self.git(self.workspace, "rev-parse", "HEAD")
        third = inspect_workspace(self.artifacts, self.task_id)
        self.assertEqual([entry["sha"] for entry in third["commits"]], [commit])
        self.assertEqual(third["commits"][0]["parents"], [self.snapshot_sha])
        self.assertEqual(third["files"], [])

    def test_rejects_workspace_pointing_at_an_unrelated_git_directory(self):
        marker = self.workspace / ".git"
        marker.write_text(f"gitdir: {self.snapshot / '.git'}\n")
        result = inspect_workspace(self.artifacts, self.task_id)
        self.assertFalse(result["available"])
        self.assertIn("safely", result["reason"])

    def test_bridge_reports_live_workspace_without_exposing_a_project_commit(self):
        database = self.root / "tasks.sqlite3"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("CREATE TABLE tasks (id TEXT, project TEXT, model TEXT, status TEXT, created REAL, updated REAL, result TEXT, error TEXT, attempts INTEGER, parent_task TEXT)")
            connection.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?)", (self.task_id, str(self.root), "model", "running", time.time(), time.time(), None, None, 1, None))
        (self.workspace / "file.txt").write_text("base\nlive change\n")
        reader = BridgeReader(self.root, database)
        reader.poll(force=True)
        reader.probe_thread.join(timeout=5)
        self.assertFalse(reader.probe_thread.is_alive())
        reader.poll(force=True)
        task = reader.snapshot()[0]
        self.assertEqual(task["files"], ["file.txt"])
        self.assertEqual(task["workspace"]["base_sha"], "a" * 40)
        self.assertEqual(task["workspace"]["commits"], [])
        reader.probe_thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
