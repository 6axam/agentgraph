import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import select
import unittest
from unittest.mock import Mock

from orchestration.mcp_server import MCPServer, serve
from orchestration.service import Platform


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.platform = Mock()
        self.platform.state.return_value = {"simulation": True, "agents": []}
        self.server = MCPServer(self.platform)

    def request(self, method, params=None):
        return self.server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    def initialize(self):
        result = self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
        self.assertEqual(result["result"]["protocolVersion"], "2025-11-25")
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_handshake_enforced_and_tools_discoverable(self):
        self.assertEqual(self.request("tools/list")["error"]["code"], -32002)
        self.initialize()
        tools = self.request("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertTrue({"state", "create_agent", "create_task", "delegate", "control", "git_integrate"} <= names)
        self.assertFalse({"sampling", "shell", "llm_call"} & names)
        result = self.request("tools/call", {"name": "state"})["result"]
        self.assertFalse(result["isError"])
        self.assertTrue(result["structuredContent"]["simulation"])

    def test_bad_tool_arguments_never_dispatch(self):
        self.initialize()
        for args in ({}, {"kind": "tasks", "id": "id", "action": "launch-shell"}, {"kind": "tasks", "id": "id", "action": "start", "unknown": 1}):
            with self.subTest(args=args):
                self.assertEqual(self.request("tools/call", {"name": "control", "arguments": args})["error"]["code"], -32602)
        self.platform.control.assert_not_called()

    def test_dispatch_and_operation_error(self):
        self.initialize()
        self.platform.create_task.return_value = {"id": "task", "simulation": True}
        data = {"agent_id": "a", "session_id": "s", "title": "Simulate"}
        result = self.request("tools/call", {"name": "create_task", "arguments": data})["result"]
        self.assertEqual(result["structuredContent"]["id"], "task")
        self.platform.create_task.assert_called_once_with(data)
        self.platform.git.integrate.side_effect = ValueError("Dirty worktree")
        result = self.request("tools/call", {"name": "git_integrate", "arguments": {"agent_id": "a"}})["result"]
        self.assertTrue(result["isError"])
        self.assertIn("Dirty", result["content"][0]["text"])

    def test_invalid_frames_do_not_crash_stream(self):
        input_stream = io.StringIO('broken\n[]\n{"jsonrpc":"2.0","id":1,"method":"ping"}\n{"jsonrpc":"2.0","method":"ignored"}\n')
        output_stream = io.StringIO()
        serve(self.platform, input_stream, output_stream)
        frames = [json.loads(line) for line in output_stream.getvalue().splitlines()]
        self.assertEqual(len(frames), 3)
        self.assertEqual(frames[0]["error"]["code"], -32700)
        self.assertEqual(frames[1]["error"]["code"], -32600)
        self.assertEqual(frames[2]["result"], {})

    def test_actual_platform_git_and_dag_tools(self):
        with tempfile.TemporaryDirectory(prefix="agentgraph-mcp-integration-") as folder:
            repo = Path(folder) / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "base"], check=True)
            state_dir = Path(folder) / "state"
            with Platform(repo, state_dir, start_scheduler=False) as platform:
                self.server = MCPServer(platform)
                self.initialize()

                def call(name, args=None):
                    result = self.request("tools/call", {"name": name, "arguments": args or {}})["result"]
                    self.assertFalse(result["isError"], result)
                    return result["structuredContent"]

                agent = call("create_agent", {"name": "MCP Engineer"})
                session = call("create_session", {"name": "MCP Session"})
                first = call("create_task", {"agent_id": agent["id"], "session_id": session["id"], "title": "first"})
                second = call("create_task", {"agent_id": agent["id"], "session_id": session["id"], "title": "second", "depends_on": [first["id"]]})
                updated = call("update_task", {"task_id": second["id"], "data": {"title": "updated"}})
                self.assertEqual(updated["title"], "updated")
                cycle = self.request("tools/call", {"name": "update_task", "arguments": {"task_id": first["id"], "data": {"depends_on": [second["id"]]}}})["result"]
                self.assertTrue(cycle["isError"])
                call("git_create", {"agent_id": agent["id"]})
                worktrees = call("git_list")["result"]
                self.assertEqual(worktrees[0]["agent_id"], agent["id"])
                call("git_integrate", {"agent_id": agent["id"]})
                audit = platform.events()
                self.assertTrue(any(event["type"] == "git.integrated" for event in audit))
            with Platform(repo, state_dir, start_scheduler=False) as recovered:
                self.assertEqual(len(recovered.state()["tasks"]), 2)
                self.assertEqual(len(recovered.git.list()), 2)

    def test_stdio_subprocess_mock_execution_and_persistent_restart(self):
        with tempfile.TemporaryDirectory(prefix="agentgraph-mcp-process-") as folder:
            repo = Path(folder) / "repo"
            repo.mkdir()
            state_dir = Path(folder) / "state"
            command = [sys.executable, "-m", "orchestration.mcp_server", "--repo", str(repo), "--state-dir", str(state_dir)]
            root = Path(__file__).resolve().parents[1]
            with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                def request(method, params=None, notification=False):
                    frame = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                    if not notification:
                        frame["id"] = 1
                    process.stdin.write(json.dumps(frame) + "\n")
                    process.stdin.flush()
                    if notification:
                        return None
                    ready, _, _ = select.select([process.stdout], [], [], 5)
                    self.assertTrue(ready, "MCP subprocess response timed out")
                    result = json.loads(process.stdout.readline())
                    self.assertNotIn("error", result)
                    return result["result"]

                def call(name, args=None):
                    result = request("tools/call", {"name": name, "arguments": args or {}})
                    self.assertFalse(result["isError"], result)
                    return result["structuredContent"]

                request("initialize", {"protocolVersion": "2025-11-25", "clientInfo": {"name": "integration", "version": "1"}, "capabilities": {}})
                request("notifications/initialized", notification=True)
                agent = call("create_agent", {"name": "Process Engineer"})
                session = call("create_session", {"name": "Process Session", "max_parallel": 1})
                task = call("create_task", {"agent_id": agent["id"], "session_id": session["id"], "title": "Synthetic run", "mock": {"duration_ms": 10}})
                call("control", {"kind": "sessions", "id": session["id"], "action": "start"})
                deadline = time.monotonic() + 5
                while True:
                    state = call("state")
                    if state["tasks"][0]["status"] == "completed":
                        break
                    if time.monotonic() >= deadline:
                        self.fail("MCP mock task did not finish")
                    time.sleep(.05)
                self.assertGreater(state["metrics"]["input_tokens"], 0)
                self.assertTrue(state["metrics"]["simulation"])
                process.stdin.close()
                self.assertEqual(process.wait(timeout=10), 0, process.stderr.read())
            with Platform(repo, state_dir, start_scheduler=False) as recovered:
                state = recovered.state()
                self.assertEqual(state["tasks"][0]["id"], task["id"])
                self.assertEqual(state["tasks"][0]["status"], "completed")
                self.assertGreater(state["metrics"]["cost_usd"], 0)


if __name__ == "__main__":
    unittest.main()
