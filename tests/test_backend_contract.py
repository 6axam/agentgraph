"""Small Git fixtures protecting the existing graph contract."""

import subprocess
import tempfile
import json
import http.client
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen
from http.server import ThreadingHTTPServer

import backend
import git_reader


class GraphContractTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="agentgraph-test-")
        self.repo = Path(self.directory.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Graph Tester")
        self.git("config", "user.email", "graph@example.invalid")

    def tearDown(self):
        self.directory.cleanup()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args], text=True, stderr=subprocess.PIPE
        ).strip()

    def commit(self, message, content):
        (self.repo / "file.txt").write_text(content)
        self.git("add", "file.txt")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def test_empty_repository(self):
        self.assertEqual(backend.graph(self.repo)["commits"], [])

    def test_real_parents_and_stats(self):
        parent = self.commit("first", "one\n")
        child = self.commit("second", "one\ntwo\n")
        commits = {item["sha"]: item for item in backend.graph(self.repo)["commits"]}
        self.assertEqual(set(commits), {parent, child})
        self.assertEqual(commits[child]["parents"], [parent])
        self.assertEqual(commits[child]["stats"]["insertions"], 1)
        self.assertEqual(commits[child]["stats"]["files"], 1)

    def test_merge_has_real_parents_and_first_parent_stats(self):
        base = self.commit("base", "one\n")
        self.git("branch", "feature", base)
        self.commit("main work", "one\nmain\n")
        first_parent = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "feature")
        (self.repo / "feature.txt").write_text("feature\n")
        self.git("add", "feature.txt")
        self.git("commit", "-qm", "feature work")
        second_parent = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "-")
        self.git("merge", "--no-ff", "-qm", "merge feature", "feature")
        result = backend.graph(self.repo)
        commits = {c["sha"]: c for c in result["commits"]}
        merge = commits[self.git("rev-parse", "HEAD")]
        self.assertEqual(merge["parents"], [first_parent, second_parent])
        self.assertTrue(merge["is_merge"])
        self.assertEqual(merge["stats"]["relative_to"], "first_parent")
        self.assertEqual(merge["stats"]["insertions"], 1)
        changed, truncated = backend.reader_for(self.repo).changed_files(merge["sha"])
        self.assertEqual(changed, [{"status": "A", "path": "feature.txt"}])
        self.assertFalse(truncated)
        self.assertIn("feature", commits[second_parent]["branches"])
        self.assertNotIn("feature", commits[base]["branches"])

    def test_octopus_merge_and_remote_only_ref(self):
        base = self.commit("base", "base\n")
        initial_branch = self.git("branch", "--show-current")
        self.git("switch", "-qc", "feature-one", base)
        (self.repo / "one.txt").write_text("one\n")
        self.git("add", "one.txt"); self.git("commit", "-qm", "one")
        first = self.git("rev-parse", "HEAD")
        self.git("switch", "-qc", "feature-two", base)
        (self.repo / "two.txt").write_text("two\n")
        self.git("add", "two.txt"); self.git("commit", "-qm", "two")
        second = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", initial_branch)
        self.git("merge", "--no-ff", "-qm", "octopus", "feature-one", "feature-two")
        merge = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/feature-one", first)
        self.git("branch", "-D", "feature-one")
        commits = {c["sha"]: c for c in backend.graph(self.repo)["commits"]}
        self.assertEqual(commits[merge]["parents"], [base, first, second])
        self.assertEqual(commits[merge]["stats"]["files"], 2)
        self.assertIn("origin/feature-one", commits[first]["branches"])
        self.assertNotIn("feature-one", commits[first]["branches"])

    def test_unusual_file_names_are_parsed_without_splitting(self):
        self.commit("base", "base\n")
        name = "with\ttab\nand-newline.txt"
        (self.repo / name).write_text("one\ntwo\n")
        self.git("add", name); self.git("commit", "-qm", "unusual file")
        sha = self.git("rev-parse", "HEAD")
        commit = backend.graph(self.repo)["commits"][0]
        self.assertEqual(commit["stats"]["files"], 1)
        self.assertEqual(commit["stats"]["insertions"], 2)
        self.assertEqual(backend.reader_for(self.repo).changed_files(sha)[0][0]["path"], name)

    def test_binary_stats_and_unlinked_working_nodes(self):
        self.commit("text", "line\n")
        (self.repo / "binary.dat").write_bytes(b"\x00\x01")
        self.git("add", "binary.dat")
        self.git("commit", "-qm", "binary")
        events = self.repo / ".agentgraph" / "events.jsonl"
        events.parent.mkdir()
        events.write_text("\n".join(json.dumps({"task_id": task, "agent_id": task,
                           "status": "running", "timestamp": datetime.now(timezone.utc).isoformat(),
                           "files": ["file.txt"]}) for task in ("a", "b")) + "\n")
        graph = backend.graph(self.repo)
        self.assertEqual(graph["commits"][0]["stats"]["binary_files"], 1)
        task_working = [item for item in graph["working"] if item["type"] == "task"]
        self.assertEqual(len(task_working), 2)
        self.assertNotEqual(task_working[0]["id"], task_working[1]["id"])
        self.assertTrue(all(not c["sha"].startswith("working-") for c in graph["commits"]))

    def test_working_tree_changes_are_separate_from_commits(self):
        sha = self.commit("first", "one\n")
        (self.repo / "file.txt").write_text("one\ntwo\n")
        (self.repo / "new.txt").write_text("new\n")
        index_before = (self.repo / ".git" / "index").read_bytes()
        graph = backend.graph(self.repo)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index_before)
        self.assertEqual([item["sha"] for item in graph["commits"]], [sha])
        changes = {item["file"]: item["status"] for item in graph["working"] if item["type"] == "working_tree"}
        self.assertEqual(changes, {"file.txt": "modified", "new.txt": "untracked"})

    def test_cached_history_ref_change_and_truncated_parent(self):
        parent = self.commit("first", "one\n")
        child = self.commit("second", "one\ntwo\n")
        reader = git_reader.GitReader(self.repo, limit=1)
        with patch("git_reader.run_git", wraps=git_reader.run_git) as call:
            first = reader.snapshot()
            reader.snapshot()
            log_calls = [c for c in call.call_args_list if "log" in c.args]
            self.assertEqual(len(log_calls), 1)
            self.assertEqual(first["commits"][0]["missing_parents"], [parent])
            self.git("branch", "added")
            self.assertNotEqual(reader.snapshot()["revision"], first["revision"])
            self.assertEqual(reader.rebuilds, 2)
        self.assertEqual(first["commits"][0]["sha"], child)

    def test_diff_is_paged_and_sha_is_validated(self):
        sha = self.commit("first", "one\ntwo\n")
        reader = git_reader.GitReader(self.repo)
        resolved, commit = reader.details(sha[:8])
        self.assertEqual(resolved, sha)
        self.assertEqual(commit["sha"], sha)
        page = reader.diff_page(sha, limit=16)
        self.assertEqual(page["diff_next_offset"], 16)
        self.assertTrue(page["diff_truncated"])
        self.assertEqual(len(page["diff"].encode()), 16)
        with self.assertRaises(ValueError):
            reader.resolve("--all")
        with self.assertRaises(LookupError):
            reader.resolve("0" * 40)

    def test_diff_pages_do_not_split_utf8_characters(self):
        sha = self.commit("Unicode 🎯", "line\n")
        reader = git_reader.GitReader(self.repo)
        full = reader.diff_page(sha, limit=65536)["diff"].encode("utf-8")
        offset = full.index("🎯".encode("utf-8"))
        page = reader.diff_page(sha, offset=offset, limit=1)
        self.assertEqual(page["diff"], "🎯")
        self.assertEqual(page["diff_next_offset"], offset + 4)

    def test_demo_telemetry_is_not_attributed_to_real_commits(self):
        sha = self.commit("first", "one\n")
        task = {"task_id": "task_demo_1", "demo": True, "commits": [sha], "agent_id": "invented"}
        self.assertEqual(backend._telemetry([{"sha": sha}], [task]), {})

    def test_shallow_boundary_reports_real_missing_parent(self):
        parent = self.commit("first", "one\n")
        child = self.commit("second", "one\ntwo\n")
        with tempfile.TemporaryDirectory(prefix="agentgraph-shallow-") as folder:
            clone = Path(folder) / "clone"
            subprocess.run(["git", "clone", "-q", "--depth=1", self.repo.as_uri(), str(clone)], check=True)
            graph = git_reader.GitReader(clone).snapshot()
            self.assertTrue(graph["shallow"])
            self.assertEqual(graph["commits"][0]["sha"], child)
            self.assertEqual(graph["commits"][0]["parents"], [parent])
            self.assertEqual(graph["commits"][0]["missing_parents"], [parent])
            self.assertIsNone(graph["commits"][0]["stats"]["insertions"])

    def test_detached_head_is_included_and_tag_points_to_commit(self):
        parent = self.commit("first", "one\n")
        self.git("tag", "-am", "tagged", "v1", parent)
        self.git("switch", "-q", "--detach")
        child = self.commit("detached", "two\n")
        graph = git_reader.GitReader(self.repo).snapshot()
        commits = {item["sha"]: item for item in graph["commits"]}
        self.assertIn(child, commits)
        self.assertIsNone(graph["head_ref"])
        self.assertIn("tag:v1", commits[parent]["branches"])
        self.assertIn({"name": "tag:v1", "kind": "tag"}, commits[parent]["refs"])

    def test_api_errors_and_static_assets_for_external_repo(self):
        self.commit("first", "one\n")
        server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: backend.Handler(*args, repo=self.repo))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        with urlopen(base + "/") as response:
            self.assertIn(b"AgentGraph", response.read())
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request("GET", "/api/graph", headers={"Host": "example.invalid"})
        self.assertEqual(connection.getresponse().status, 403)
        connection.close()
        for path, status in (("/api/commits/--all", 400), ("/api/commits/" + "0" * 40, 404),
                             ("/api/graph?limit=2001", 400),
                             ("/api/missing", 404)):
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                urlopen(base + path)
            self.assertEqual(error.exception.code, status)
            error.exception.close()

    def test_sse_reconnect_replays_and_unknown_epoch_resyncs(self):
        self.commit("first", "one\n")
        events = self.repo / ".agentgraph" / "events.jsonl"
        events.parent.mkdir()
        events.write_text(json.dumps({"event_id": "one", "task_id": "one"}) + "\n")
        reader = backend.event_reader_for(self.repo)
        reader.poll(force=True)
        server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: backend.Handler(*args, repo=self.repo))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def connect(last):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            connection.request("GET", "/api/events/stream", headers={"Last-Event-ID": last})
            return connection, connection.getresponse()
        first, response = connect(f"{reader.epoch}:0")
        self.assertEqual(response.readline().decode().strip(), f"id: {reader.epoch}:1")
        self.assertIn('"task_id":"one"', response.readline().decode())
        first.close()
        with events.open("a") as out:
            out.write(json.dumps({"event_id": "two", "task_id": "two"}) + "\n")
        reader.poll(force=True)
        second, response = connect(f"{reader.epoch}:1")
        self.assertEqual(response.readline().decode().strip(), f"id: {reader.epoch}:2")
        self.assertIn('"task_id":"two"', response.readline().decode())
        second.close()
        third, response = connect("previous-process:2")
        self.assertEqual(response.readline().decode().strip(), f"id: {reader.epoch}:2")
        self.assertEqual(response.readline().decode().strip(), "event: resync")
        third.close()

    def test_new_git_commit_pushes_a_stream_notification(self):
        self.commit("first", "one\n")
        server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: backend.Handler(*args, repo=self.repo))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request("GET", "/api/events/stream")
        response = connection.getresponse()
        while response.readline() != b'\n':
            pass
        sha = self.commit("second", "one\ntwo\n")
        while response.readline().decode().strip() != "event: git":
            pass
        self.assertEqual(backend.graph(self.repo)["head"], sha)
        connection.close()


if __name__ == "__main__":
    unittest.main()
