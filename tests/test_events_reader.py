import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from events_reader import EventReader


class EventReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agentgraph-events-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.path = self.repo / ".agentgraph" / "events.jsonl"
        self.path.parent.mkdir()
        self.reader = EventReader(self.repo, stale_seconds=60, capacity=3)

    def write(self, value, mode="ab"):
        with self.path.open(mode) as stream:
            stream.write(value if isinstance(value, bytes) else (json.dumps(value) + "\n").encode())
        self.reader.poll(force=True)

    def test_partial_corrupt_duplicate_and_replay(self):
        self.write(b'{"task_id":"a"')
        self.assertEqual(self.reader.snapshot(), [])
        self.write(b',"status":"running"}\nnot-json\n')
        event = self.reader.snapshot()[0]
        self.write(event)
        self.assertEqual(len(self.reader.snapshot()), 1)
        self.assertEqual(self.reader.health()["invalid_events"], 1)
        records, latest = self.reader.replay(0)
        self.assertEqual((len(records), latest), (1, 1))
        self.write({"task_id": "b"})
        self.assertEqual(self.reader.replay(1)[0][0][1]["task_id"], "b")

    def test_unknown_schema_and_oversized_events_are_rejected(self):
        self.write({"schema_version": 99, "task_id": "unknown-schema"})
        self.write(b'{"task_id":"' + b'x' * 70000 + b'"}\n')
        self.assertEqual(self.reader.snapshot(), [])
        self.assertEqual(self.reader.health()["invalid_events"], 2)

    def test_rotation_truncate_rewrite_and_bounded_replay(self):
        self.write({"id": "one"})
        self.path.rename(self.path.with_suffix(".old"))
        self.write({"id": "two"}, "wb")
        self.write({"id": "three"}, "wb")
        self.write({"id": "four"})
        self.assertEqual([e["id"] for e in self.reader.snapshot()], ["two", "three", "four"])
        self.assertIsNone(self.reader.replay(0)[0])

    def test_out_of_order_terminal_status_stale_demo_and_clock_skew(self):
        now = datetime.now(timezone.utc)
        ts = lambda seconds: (now + timedelta(seconds=seconds)).isoformat()
        self.write({"task_id": "a", "status": "completed", "finished_at": ts(-10)})
        self.write({"task_id": "a", "status": "running", "timestamp": ts(-100)})
        self.write({"task_id": "task_demo_one", "status": "running", "timestamp": ts(-120)})
        tasks = {t["task_id"]: t for t in self.reader.tasks(now.timestamp())}
        self.assertEqual(tasks["a"]["status"], "completed")
        self.assertEqual(tasks["task_demo_one"]["status"], "stale")
        self.assertTrue(tasks["task_demo_one"]["demo"])
        self.write({"task_id": "future", "status": "running", "timestamp": ts(1000)})
        tasks = {t["task_id"]: t for t in self.reader.tasks(now.timestamp())}
        self.assertEqual(tasks["future"]["stale_reason"], "clock skew")


if __name__ == "__main__":
    unittest.main()
