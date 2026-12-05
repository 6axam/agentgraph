import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestration.runtime import AgentRuntime, MockAdapter
from orchestration.service import Platform


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="agentgraph-control-")
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)
        self.platform = Platform(self.repo, start_scheduler=False)
        self.addCleanup(self.platform.close)
        self.agent = self.platform.create_agent({"name": "SIMULATION Engineer"})
        self.session = self.platform.create_session({"name": "SIMULATION Test", "max_parallel": 2})

    def task(self, **changes):
        return self.platform.create_task({"session_id": self.session["id"], "agent_id": self.agent["id"],
                                          "title": "SIMULATION task", "mock": {"duration_ms": 20}, **changes})

    def run_session(self):
        self.platform.control("sessions", self.session["id"], "start")
        self.platform.tick()

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.platform.tick()
            state = self.platform.state()
            if predicate(state):
                return state
            time.sleep(.01)
        self.fail(f"Timed out; state={self.platform.state()}")

    def finished(self):
        return self.wait(lambda state: all(task["status"] in ("completed", "failed", "cancelled", "blocked", "stopped") for task in state["tasks"]) and not state["metrics"]["running_tasks"])

    def test_mock_runtime_and_explicit_start(self):
        self.assertIsInstance(self.platform.runtime, AgentRuntime)
        self.assertIsInstance(self.platform.runtime, MockAdapter)
        task = self.task()
        self.platform.tick()
        self.assertEqual(self.platform.tasks[task["id"]]["status"], "queued")
        self.run_session()
        state = self.finished()
        self.assertEqual(state["tasks"][0]["status"], "completed")
        self.assertIn("SIMULATION", state["tasks"][0]["result"])
        self.assertGreater(state["metrics"]["input_tokens"], 0)
        self.assertTrue(state["metrics"]["simulation"])
        self.assertGreaterEqual(state["metrics"]["cache_hit_rate"], 0)
        self.assertLessEqual(state["metrics"]["cache_hit_rate"], 1)

    def test_dependency_order_and_cycle_rejection(self):
        first = self.task(title="First")
        second = self.task(title="Second", depends_on=[first["id"]])
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.platform.update_task(first["id"], {"depends_on": [second["id"]]})
        self.run_session()
        self.assertEqual(self.platform.tasks[second["id"]]["status"], "queued")
        state = self.finished()
        events = state["events"]
        finish = next(e["seq"] for e in events if e["type"] == "task.finished" and e["task_id"] == first["id"])
        start = next(e["seq"] for e in events if e["type"] == "task.started" and e["task_id"] == second["id"])
        self.assertLess(finish, start)

    def test_dependency_session_boundary(self):
        task = self.task()
        other = self.platform.create_session({"name": "Other"})
        with self.assertRaisesRegex(ValueError, "same session"):
            self.task(session_id=other["id"], depends_on=[task["id"]])

    def test_failed_dependency_unblocks_on_retry(self):
        first = self.task(mock={"duration_ms": 10, "fail": True})
        second = self.task(depends_on=[first["id"]])
        self.run_session()
        self.wait(lambda state: state["tasks"][1]["status"] == "blocked")
        self.platform.control("tasks", first["id"], "retry")
        self.platform.update_task(first["id"], {"mock": {"duration_ms": 10}})
        state = self.finished()
        self.assertEqual([t["status"] for t in state["tasks"]], ["completed", "completed"])
        self.assertEqual(self.platform.tasks[first["id"]]["attempt"], 2)
        self.assertEqual(self.platform.tasks[second["id"]]["attempt"], 1)

    def test_session_and_agent_parallelism(self):
        self.platform.update_agent(self.agent["id"], {"config": {"resources": {"max_parallel": 2}}})
        for _ in range(4):
            self.task(mock={"duration_ms": 100})
        self.run_session()
        self.assertEqual(self.platform.state()["metrics"]["running_tasks"], 2)
        self.finished()

    def test_default_agent_serializes_across_sessions(self):
        self.task(mock={"duration_ms": 100})
        other = self.platform.create_session({"name": "Other"})
        self.task(session_id=other["id"], mock={"duration_ms": 100})
        self.platform.control("sessions", other["id"], "start")
        self.run_session()
        self.assertEqual(self.platform.state()["metrics"]["running_tasks"], 1)
        self.finished()

    def test_recursive_delegation_and_agent_hierarchy(self):
        root = self.task(mock={"duration_ms": 10, "delegate": [
            {"title": "SIMULATION child", "mock": {"duration_ms": 10, "delegate": [
                {"title": "SIMULATION grandchild", "mock": {"duration_ms": 10}}]}}]})
        self.run_session()
        state = self.wait(lambda state: len(state["tasks"]) == 3 and all(t["status"] == "completed" for t in state["tasks"]))
        self.assertEqual([t["depth"] for t in state["tasks"]], [0, 1, 2])
        self.assertEqual(state["tasks"][1]["parent_id"], root["id"])
        self.assertEqual(state["agents"][1]["parent_id"], self.agent["id"])

    def test_depth_limit_rejects_recursion_with_visible_error(self):
        zero = self.platform.create_session({"name": "No children", "max_depth": 0})
        self.task(session_id=zero["id"], mock={"duration_ms": 10, "delegate": [{"title": "Denied"}]})
        self.platform.control("sessions", zero["id"], "start")
        self.platform.tick()
        state = self.finished()
        self.assertEqual(len(state["tasks"]), 1)
        self.assertEqual(len(state["agents"]), 1)
        self.assertEqual(state["tasks"][0]["status"], "failed")
        self.assertIn("depth limit", state["tasks"][0]["error"])

    def test_automatic_delegation_is_all_or_nothing(self):
        self.task(mock={"duration_ms": 10, "delegate": [{"title": "Valid child"}, {"title": "Bad reference", "agent_id": "missing"}]})
        self.run_session()
        state = self.finished()
        self.assertEqual(len(state["tasks"]), 1)
        self.assertEqual(len(state["agents"]), 1)
        self.assertEqual(state["tasks"][0]["status"], "failed")
        self.assertIn("delegation rejected", state["tasks"][0]["error"])
        self.assertEqual(len([e for kind, e in self.platform.store.load() if kind == "tasks"]), 1)

    def test_sqlite_failure_at_completion_stops_admission(self):
        first = self.task(mock={"duration_ms": 100})
        second = self.task(depends_on=[first["id"]])
        save = self.platform.store.save
        def broken_completion(changes, event_type, data):
            if event_type == "task.finished":
                raise sqlite3.OperationalError("simulated storage failure")
            return save(changes, event_type, data)
        with patch.object(self.platform.store, "save", side_effect=broken_completion):
            self.run_session()
            state = self.wait(lambda state: state["scheduler_error"] is not None)
            self.assertEqual(self.platform.tasks[first["id"]]["status"], "running")
            self.assertEqual(self.platform.tasks[second["id"]]["attempt"], 0)
            with self.assertRaisesRegex(ValueError, "internal error"):
                self.platform.create_agent({"name": "No admissions"})

    def test_stopping_parent_agent_stops_subagents(self):
        root = self.task()
        child = self.platform.delegate(root["id"], {"title": "Subagent child"})
        self.platform.control("agents", self.agent["id"], "stop")
        self.assertEqual(self.platform.agents[child["agent_id"]]["status"], "stopped")
        self.assertTrue(all(t["status"] == "stopped" for t in self.platform.tasks.values()))

    def test_budget_reservations_prevent_parallel_overspend(self):
        self.platform.update_agent(self.agent["id"], {"config": {"resources": {"max_parallel": 2}, "budget": {"max_tokens": 600}}})
        self.task(mock={"duration_ms": 100})
        self.task(mock={"duration_ms": 100})
        self.run_session()
        self.assertEqual(self.platform.state()["metrics"]["running_tasks"], 1)
        state = self.finished()
        self.assertEqual(sum(t["status"] == "failed" for t in state["tasks"]), 1)
        self.assertIn("budget", state["tasks"][1]["error"])

    def test_zero_cost_budget_blocks_without_execution(self):
        session = self.platform.create_session({"name": "No spend", "budget_usd": 0})
        self.task(session_id=session["id"])
        self.platform.control("sessions", session["id"], "start")
        self.platform.tick()
        state = self.finished()
        self.assertEqual(state["tasks"][0]["attempt"], 0)
        self.assertEqual(state["metrics"]["cost_usd"], 0)

    def test_stop_cancel_retry_and_attempt_usage(self):
        task = self.task(mock={"duration_ms": 300})
        self.run_session()
        with self.assertRaisesRegex(ValueError, "Stop"):
            self.platform.update_agent(self.agent["id"], {"name": "Changed while running"})
        self.platform.control("tasks", task["id"], "stop")
        state = self.finished()
        self.assertEqual(state["tasks"][0]["status"], "stopped")
        old_tokens = state["metrics"]["input_tokens"]
        self.platform.control("tasks", task["id"], "retry")
        state = self.finished()
        self.assertEqual(state["tasks"][0]["attempt"], 2)
        self.assertEqual(state["tasks"][0]["status"], "completed")
        self.assertEqual(state["metrics"]["input_tokens"], 2 * old_tokens)
        with self.assertRaisesRegex(ValueError, "retry"):
            self.platform.control("tasks", task["id"], "start")

    def test_cancel_parent_cancels_descendants(self):
        root = self.task(mock={"duration_ms": 100})
        child = self.platform.delegate(root["id"], {"title": "Child", "mock": {"duration_ms": 100}})
        self.platform.control("tasks", root["id"], "cancel")
        self.run_session()
        self.assertTrue(all(t["status"] == "cancelled" for t in self.platform.state()["tasks"]))
        self.assertEqual(self.platform.tasks[child["id"]]["attempt"], 0)

    def test_timeout_and_no_permission_escalation(self):
        for config in ({"runtime": "deepseek"}, {"permissions": {"network": True}},
                       {"permissions": {"shell": True}}, {"budget": {"max_cost_usd": float("nan")}}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.platform.update_agent(self.agent["id"], {"config": config})
        self.platform.update_agent(self.agent["id"], {"config": {"resources": {"timeout_seconds": .1}}})
        self.task(mock={"duration_ms": 500})
        self.run_session()
        self.assertIn("timeout", self.finished()["tasks"][0]["error"])

    def test_catalog_references_and_metadata_are_not_execution(self):
        with self.assertRaisesRegex(ValueError, "reference"):
            self.platform.update_agent(self.agent["id"], {"config": {"skills": ["missing"]}})
        server = self.platform.upsert_catalog({"kind": "mcp_servers", "item": {"id": "external", "command": "never execute", "enabled": True}})
        self.assertFalse(server["enabled"])
        model = self.platform.upsert_catalog({"kind": "models", "item": {"id": "future-model", "runtime": "deepseek"}})
        self.assertEqual(model["runtime"], "mock")

    def test_restart_persistence_and_recovery(self):
        task = self.task()
        self.platform.close()
        # Model abrupt termination after a durable running claim.
        stored = self.platform.tasks[task["id"]]
        stored.update(status="running", reservation={"input_tokens": 15, "output_tokens": 5, "cost_usd": .001})
        self.platform.store.save([("tasks", stored)], "test.crash", {})
        with Platform(self.repo, start_scheduler=False) as restored:
            self.assertEqual(restored.tasks[task["id"]]["status"], "interrupted")
            self.assertEqual(restored.tasks[task["id"]]["usage"]["input_tokens"], 15)
            self.assertEqual(restored.tasks[task["id"]]["reservation"], {})
            restored.tick()
            self.assertEqual(restored.tasks[task["id"]]["attempt"], 0)
            self.assertGreater(restored.store.revision(), self.platform.store.revision() - 1)

    def test_single_owner_and_snapshot_isolation(self):
        with self.assertRaisesRegex(ValueError, "active orchestrator"):
            Platform(self.repo)
        snapshot = self.platform.state()
        snapshot["agents"][0]["config"]["permissions"]["network"] = True
        self.assertFalse(self.platform.agents[self.agent["id"]]["config"]["permissions"]["network"])

    def test_connections_are_closed_and_events_monotonic(self):
        connect = sqlite3.connect
        connections = []
        def track(*args, **kwargs):
            db = connect(*args, **kwargs)
            connections.append(db)
            return db
        with patch("orchestration.store.sqlite3.connect", side_effect=track):
            self.task()
            self.platform.state()
            events = self.platform.events()
            self.assertEqual([e["seq"] for e in events], sorted(set(e["seq"] for e in events)))
        self.assertTrue(connections)
        for db in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
