import http.client
import json
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import sqlite3

import backend
from orchestration.service import Platform


class ControlAPITests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="agentgraph-api-")
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)
        self.platform = Platform(self.repo, start_scheduler=False)
        self.addCleanup(self.platform.close)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: backend.Handler(*a, repo=self.repo))
        self.server.daemon_threads = True
        self.server.platform = self.platform
        self.server.control_token = secrets.token_urlsafe(32)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def request(self, path, method="GET", data=None, headers=None, auth=True, raw=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        default = {"Origin": self.origin}
        if auth:
            default["Authorization"] = "Bearer " + self.server.control_token
        if data is not None or raw is not None:
            default["Content-Type"] = "application/json"
        default.update(headers or {})
        body = raw if raw is not None else json.dumps(data) if data is not None else None
        connection.request(method, path, body=body, headers=default)
        response = connection.getresponse()
        status, value = response.status, json.loads(response.read())
        connection.close()
        return status, value

    def test_bootstrap_and_no_token_leak_in_state(self):
        status, bootstrap = self.request("/api/v1/bootstrap", auth=False)
        self.assertEqual(status, 200)
        self.assertTrue(bootstrap["simulation"])
        self.assertEqual(bootstrap["token"], self.server.control_token)
        status, state = self.request("/api/v1/state", auth=False)
        self.assertEqual(status, 200)
        self.assertNotIn(self.server.control_token, json.dumps(state))

    def test_unauthenticated_and_cross_origin_mutations_refused(self):
        status, _ = self.request("/api/v1/agents", "POST", {"name": "Refused"}, auth=False)
        self.assertEqual(status, 401)
        for headers in ({"Origin": "https://evil.invalid"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "same-site"}, {"Host": "attacker.invalid"}):
            with self.subTest(headers=headers):
                status, _ = self.request("/api/v1/agents", "POST", {"name": "Refused"}, headers=headers)
                self.assertEqual(status, 403)
        self.assertEqual(self.platform.state()["agents"], [])

    def test_host_malformed_or_wrong_port_and_bootstrap_cross_origin(self):
        for host in ("[", "localhost:1", "user@localhost:123", "127.0.0.1", "localhost:bad"):
            with self.subTest(host=host):
                status, _ = self.request("/api/v1/bootstrap", headers={"Host": host})
                self.assertEqual(status, 403)
        status, _ = self.request("/api/v1/bootstrap", headers={"Origin": "null"})
        self.assertEqual(status, 403)

    def test_invalid_json_types_sizes_and_content_type(self):
        for raw in ("[1]", '{"name":NaN}', '{"name":', '"not an object"', "{" * 2000):
            with self.subTest(raw=raw[:20]):
                status, _ = self.request("/api/v1/agents", "POST", raw=raw)
                self.assertEqual(status, 400)
        for headers in ({"Content-Type": "text/plain"}, {"Content-Length": "1048577"}, {"Transfer-Encoding": "chunked"}):
            with self.subTest(headers=headers):
                status, _ = self.request("/api/v1/agents", "POST", {}, headers=headers)
                self.assertEqual(status, 400)

    def test_create_edit_dag_and_lifecycle_contract(self):
        status, agent = self.request("/api/v1/agents", "POST", {"name": "SIMULATION Engineer"})
        self.assertEqual(status, 201)
        status, session = self.request("/api/v1/sessions", "POST", {"name": "Session"})
        self.assertEqual(status, 201)
        self.assertEqual(session["status"], "stopped")
        status, task = self.request("/api/v1/tasks", "POST", {"title": "Mock task", "session_id": session["id"], "agent_id": agent["id"]})
        self.assertEqual(status, 201)
        status, _ = self.request(f"/api/v1/tasks/{task['id']}", "PATCH", {"depends_on": [task["id"]]})
        self.assertEqual(status, 400)
        status, agent = self.request(f"/api/v1/agents/{agent['id']}", "PATCH", {"config": {"master_prompt": "Updated"}})
        self.assertEqual(status, 200)
        self.assertEqual(agent["config"]["master_prompt"], "Updated")
        status, task = self.request(f"/api/v1/tasks/{task['id']}/cancel", "POST", {})
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "cancelled")

    def test_permission_escalation_and_live_runtime_refused(self):
        for config in ({"runtime": "deepseek"}, {"permissions": {"shell": True}}, {"resources": {"max_parallel": 999}},
                       {"resources": {"memory_mb": 10**1000}}):
            with self.subTest(config=config):
                status, _ = self.request("/api/v1/agents", "POST", {"name": "Unsafe", "config": config})
                self.assertEqual(status, 400)
        self.assertEqual(len(self.platform.agents), 0)

    def test_unknown_routes_and_entities_are_json_errors(self):
        for path, method, data, expected in (("/api/v1/unknown", "GET", None, 404),
                                              ("/api/v1/agents/missing/start", "POST", {}, 404),
                                              ("/api/v1/agents", "POST", {"unknown": True}, 400),
                                              ("/api/agents", "POST", {}, 404),
                                              ("/api/v1/events?after=-1", "GET", None, 400)):
            with self.subTest(path=path):
                status, value = self.request(path, method, data)
                self.assertEqual(status, expected)
                self.assertIn("error", value)

    def test_git_and_sqlite_errors_are_sanitized(self):
        from git_reader import GitError
        with patch.object(self.platform.git, "list", side_effect=GitError("secret path")):
            status, value = self.request("/api/v1/git/worktrees")
            self.assertEqual(status, 409)
            self.assertNotIn("secret", json.dumps(value))
        with patch.object(self.platform, "state", side_effect=sqlite3.OperationalError("secret")):
            status, value = self.request("/api/v1/state")
            self.assertEqual(status, 503)
            self.assertNotIn("secret", json.dumps(value))
        self.assertEqual(self.request("/api/v1/state")[0], 200)

    def test_durable_sse_replay_and_invalid_cursor_resync(self):
        before = self.platform.store.revision()
        self.platform.create_agent({"name": "SIMULATION Stream"})
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        connection.request("GET", "/api/v1/events/stream", headers={"Last-Event-ID": str(before)})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.readline().decode().strip(), f"id: {before + 1}")
        self.assertEqual(response.readline().decode().strip(), "event: state")
        self.assertIn("agent.created", response.readline().decode())
        connection.close()
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        connection.request("GET", "/api/v1/events/stream", headers={"Last-Event-ID": "future:invalid"})
        response = connection.getresponse()
        self.assertTrue(response.readline().decode().startswith("id:"))
        self.assertEqual(response.readline().decode().strip(), "event: state")
        self.assertIn('"resync": true', response.readline().decode())
        connection.close()


if __name__ == "__main__":
    unittest.main()
