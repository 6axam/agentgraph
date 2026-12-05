"""Short-lived, explicitly closed SQLite transactions and durable event IDs."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class Store:
    SCHEMA_VERSION = 1

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, self.SCHEMA_VERSION):
                raise ValueError(f"Unsupported orchestration schema {version}")
            db.execute("CREATE TABLE IF NOT EXISTS entities (kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(kind,id))")
            db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL)")
            db.execute(f"PRAGMA user_version={self.SCHEMA_VERSION}")
        self.path.chmod(0o600)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def load(self):
        with self.transaction() as db:
            return [(kind, json.loads(data)) for kind, data in db.execute("SELECT kind,data FROM entities ORDER BY rowid")]

    def save(self, changes, event_type, data):
        """Entity changes and their audit event commit together."""
        now = timestamp()
        payload = {"simulation": True, **data}
        with self.transaction() as db:
            for kind, entity in changes:
                db.execute("INSERT INTO entities(kind,id,data) VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
                           (kind, entity["id"], json.dumps(entity, allow_nan=False)))
            cursor = db.execute("INSERT INTO events(timestamp,type,data) VALUES(?,?,?)", (now, event_type, json.dumps(payload, allow_nan=False)))
            return cursor.lastrowid

    def events(self, after=0, limit=500):
        with self.transaction() as db:
            rows = db.execute("SELECT seq,timestamp,type,data FROM events WHERE seq>? ORDER BY seq LIMIT ?", (after, limit)).fetchall()
        return [{"seq": seq, "timestamp": time, "type": kind, **json.loads(data)} for seq, time, kind, data in rows]

    def latest_events(self, limit=200):
        with self.transaction() as db:
            rows = db.execute("SELECT seq,timestamp,type,data FROM events ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        return [{"seq": seq, "timestamp": time, "type": kind, **json.loads(data)} for seq, time, kind, data in reversed(rows)]

    def revision(self):
        with self.transaction() as db:
            return db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
