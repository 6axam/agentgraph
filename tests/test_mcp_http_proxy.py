from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import backend
from orchestration.http_client import HTTPPlatform
from orchestration.mcp_server import MCPServer
from orchestration.service import Platform


class HTTPProxyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agentgraph-mcp-http-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "base"], check=True)
        self.token_file = Path(self.temp.name) / "control-token"
        self.token_file.write_text("explicit-test-control-token\n")
        self.platform = Platform(self.repo, Path(self.temp.name) / "state")
        self.addCleanup(self.platform.close)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: backend.Handler(*args, repo=self.repo))
        self.server.platform = self.platform
        self.server.control_token = self.token_file.read_text().strip()
        self.server.daemon_threads = True
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @staticmethod
    def initialized_server(client):
        server = MCPServer(client)
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}})
        server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return server

    def test_shared_http_scheduler_tools_and_single_git_audit(self):
        client = HTTPPlatform(self.url, self.token_file)
        server = self.initialized_server(client)

        def call(name, args=None):
            response = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": args or {}}})
            self.assertNotIn("error", response)
            result = response["result"]
            self.assertFalse(result["isError"], result)
            return result["structuredContent"]

        agent = call("create_agent", {"name": "Shared coordinator agent"})
        call("update_agent", {"agent_id": agent["id"], "data": {"name": "Edited"}})
        session = call("create_session", {"name": "Shared UI session", "max_parallel": 1})
        task = call("create_task", {"agent_id": agent["id"], "session_id": session["id"], "title": "Proxy task", "mock": {"duration_ms": 10}})
        call("update_task", {"task_id": task["id"], "data": {"title": "Updated proxy task"}})
        call("control", {"kind": "sessions", "id": session["id"], "action": "start"})
        deadline = time.monotonic() + 5
        while call("state")["tasks"][0]["status"] != "completed":
            if time.monotonic() > deadline:
                self.fail("Shared scheduler did not complete the mock task")
            time.sleep(.02)
        self.assertEqual(self.platform.state()["tasks"][0]["status"], "completed")
        call("git_create", {"agent_id": agent["id"]})
        self.assertEqual(len(call("git_list")["result"]), 1)
        call("git_integrate", {"agent_id": agent["id"]})
        events = call("events")["result"]
        for kind in ("git.worktree.created", "git.integrated"):
            self.assertEqual(sum(event["type"] == kind for event in events), 1)
        with self.assertRaisesRegex(ValueError, "active orchestrator"):
            Platform(self.repo, self.platform.state_dir)

    def test_proxy_cli_runs_while_backend_owns_state(self):
        frames = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "test", "version": "1"}, "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "create_agent", "arguments": {"name": "Proxy process agent"}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "state"}},
        ]
        completed = subprocess.run([sys.executable, "-m", "orchestration.mcp_server", "--url", self.url, "--token-file", str(self.token_file)],
                                   cwd=Path(__file__).resolve().parents[1], input="\n".join(json.dumps(frame) for frame in frames) + "\n", text=True,
                                   capture_output=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        responses = [json.loads(line) for line in completed.stdout.splitlines()]
        self.assertEqual(len(responses), 3)
        self.assertFalse(responses[1]["result"]["isError"])
        self.assertEqual(responses[2]["result"]["structuredContent"]["agents"][0]["name"], "Proxy process agent")
        self.assertEqual(len(self.platform.state()["agents"]), 1)

    def test_wrong_token_is_rejected_without_leaking_it(self):
        bad_token_file = Path(self.temp.name) / "wrong-token"
        secret = "wrong-secret-token"
        bad_token_file.write_text(secret)
        server = self.initialized_server(HTTPPlatform(self.url, bad_token_file))
        response = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "create_agent", "arguments": {"name": "Unauthorized"}}})
        self.assertTrue(response["result"]["isError"])
        self.assertIn("authentication", response["result"]["content"][0]["text"])
        self.assertNotIn(secret, json.dumps(response))
        self.assertEqual(self.platform.state()["agents"], [])

    def test_rejects_nonloopback_ambiguous_urls_and_bad_timeouts(self):
        urls = ("https://127.0.0.1:1234", "http://localhost:1234", "http://127.0.0.1.evil:1234", "http://example.com:1234", "http://127.0.0.1:0", "http://127.0.0.1:65536", "http://127.0.0.1:1234/api", "http://127.0.0.1:1234?x=1", "http://127.0.0.1:1234#fragment", "http://user:pass@127.0.0.1:1234", "http://127.0.0.1:1234\n")
        for url in urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                HTTPPlatform(url, self.token_file)
        for timeout in (True, float("nan"), float("inf"), 0, 31):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                HTTPPlatform(self.url, self.token_file, timeout)
        with self.assertRaises(ValueError):
            HTTPPlatform(self.url, None)

    def test_does_not_follow_http_redirects(self):
        class RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://example.com/credential-exfiltration")
                self.end_headers()

            def log_message(self, *_):
                pass

        redirect = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        threading.Thread(target=redirect.serve_forever, daemon=True).start()
        try:
            client = HTTPPlatform(f"http://127.0.0.1:{redirect.server_port}", self.token_file)
            with self.assertRaisesRegex(RuntimeError, "redirects are refused"):
                client.state()
        finally:
            redirect.shutdown()
            redirect.server_close()

    def test_stalled_http_connection_times_out(self):
        class StalledHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(.3)

            def log_message(self, *_):
                pass

        stalled = ThreadingHTTPServer(("127.0.0.1", 0), StalledHandler)
        stalled.daemon_threads = True
        threading.Thread(target=stalled.serve_forever, daemon=True).start()
        try:
            client = HTTPPlatform(f"http://127.0.0.1:{stalled.server_port}", self.token_file, timeout=.1)
            start = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                client.state()
            self.assertLess(time.monotonic() - start, 1)
        finally:
            stalled.shutdown()
            stalled.server_close()


if __name__ == "__main__":
    unittest.main()
