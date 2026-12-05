"""Explicit, local Git writes confined to AgentGraph-owned worktrees.

Worktrees isolate files, not processes. This module never launches an agent,
invokes a shell, pushes, or checks out a branch in the user's working tree.
"""

from __future__ import annotations

from contextlib import contextmanager, closing
import fcntl
import hashlib
import re
import sqlite3
import threading
from pathlib import Path
from uuid import uuid4

from git_reader import GitError, run_git


_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_SHA = re.compile(r"^[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?$")


class GitManager:
    """Serialize owned Git operations across threads and local processes."""

    def __init__(self, repo, state_dir):
        self.repo = Path(repo).resolve()
        self.state_dir = Path(state_dir).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root = self.state_dir / "worktrees"
        if self.root.is_symlink():
            raise ValueError("Managed worktree root must not be a symlink")
        self.root.mkdir(exist_ok=True, mode=0o700)
        self.database = self.state_dir / "git-manager.sqlite3"
        self.lock = threading.RLock()
        self.namespace = hashlib.sha256(str(self.state_dir).encode()).hexdigest()[:10]
        with self._database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS worktrees (agent_id TEXT PRIMARY KEY, branch TEXT NOT NULL UNIQUE, base_sha TEXT NOT NULL, integration INTEGER NOT NULL DEFAULT 0)")

    @contextmanager
    def _database(self):
        # sqlite3.Connection.__exit__ commits but DOES NOT close the connection.
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    @contextmanager
    def _locked(self):
        with self.lock, (self.state_dir / "git-manager.lock").open("a") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)

    @staticmethod
    def _id(value):
        if not isinstance(value, str) or not _ID.fullmatch(value) or value == "integration":
            raise ValueError("Agent ID must contain 1–80 ASCII letters, digits, _ or -")
        return value

    def _path(self, key):
        path = self.root / key
        if self.root.is_symlink() or path.is_symlink() or path.resolve().parent != self.root.resolve():
            raise ValueError("Unmanaged worktree path")
        return path

    def _git(self, repo, *args, allow_failure=False):
        options = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                   "-c", "submodule.recurse=false", "-c", "protocol.allow=never",
                   "-c", "commit.gpgSign=false", "-c", "merge.gpgSign=false",
                   "-c", "merge.verifySignatures=false", "-c", "core.attributesFile=/dev/null",
                   "-c", "user.name=AgentGraph Integration", "-c", "user.email=agentgraph@localhost"]
        # Local repository config may name executable filters/merge drivers.
        # Disable them for checkout/merge as well as global/system config.
        names = run_git(self.repo, "config", "--name-only", "--get-regexp",
                        r"^(filter\..*\.(clean|smudge|process|required)|merge\..*\.driver)$",
                        isolated=True, allow_failure=True).decode().splitlines()
        for name in names:
            options.extend(["-c", name + ("=false" if name.endswith((".required", ".driver")) else "=")])
        return run_git(repo, *options, *args, isolated=True, allow_failure=allow_failure)

    def _record(self, key):
        with self._database() as db:
            row = db.execute("SELECT * FROM worktrees WHERE agent_id=?", (key,)).fetchone()
        if row is None:
            raise LookupError("No managed worktree for this agent")
        record = dict(row)
        record["path"] = str(self._path(key))
        return record

    def _verify(self, record):
        path = Path(record["path"])
        top = self._git(path, "rev-parse", "--show-toplevel").decode().strip()
        branch = self._git(path, "symbolic-ref", "--quiet", "--short", "HEAD").decode().strip()
        common = self._git(path, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()
        expected = self._git(self.repo, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()
        if Path(top).resolve() != path.resolve() or branch != record["branch"] or Path(common).resolve() != Path(expected).resolve():
            raise ValueError("Managed worktree identity changed; refusing Git operation")

    def _create(self, key, base_sha, integration=False):
        branch = (f"codex/agentgraph-integration-{self.namespace}" if integration else
                  f"codex/agentgraph-{self.namespace}/{key}-{uuid4().hex[:8]}")
        path = self._path(key)
        if path.exists():
            raise ValueError("Managed worktree path already exists")
        # Journal intent BEFORE the Git write. A crash leaves a recoverable row;
        # it never loses ownership and later deletes an unrelated directory.
        with self._database() as db:
            db.execute("INSERT INTO worktrees VALUES (?, ?, ?, ?)", (key, branch, base_sha, int(integration)))
        try:
            self._git(self.repo, "worktree", "add", "-b", branch, str(path), base_sha)
        except Exception:
            # Keep journal if Git created anything; user can inspect/recover.
            if not path.exists():
                ref = self._git(self.repo, "rev-parse", "--verify", "refs/heads/" + branch, allow_failure=True)
                if not ref:
                    with self._database() as db:
                        db.execute("DELETE FROM worktrees WHERE agent_id=?", (key,))
            raise
        return self._record(key)

    def create(self, agent_id, base="HEAD"):
        agent_id = self._id(agent_id)
        if not isinstance(base, str) or (base != "HEAD" and not _SHA.fullmatch(base)):
            raise ValueError("Base must be HEAD or a full commit SHA")
        with self._locked():
            with self._database() as db:
                existing = db.execute("SELECT 1 FROM worktrees WHERE agent_id=?", (agent_id,)).fetchone()
            if existing:
                record = self._record(agent_id)
                self._verify(record)
                return record
            base_sha = self._git(self.repo, "rev-parse", "--verify", base + "^{commit}").decode().strip()
            return self._create(agent_id, base_sha)

    def list(self):
        with self._locked(), self._database() as db:
            keys = [row[0] for row in db.execute("SELECT agent_id FROM worktrees ORDER BY agent_id")]
            records = []
            for key in keys:
                record = self._record(key)
                try:
                    self._verify(record)
                    record["available"] = True
                    record["dirty"] = bool(self._git(Path(record["path"]), "status", "--porcelain", "--untracked-files=all"))
                    record["head_sha"] = self._git(Path(record["path"]), "rev-parse", "HEAD").decode().strip()
                except (GitError, ValueError):
                    record.update(available=False, dirty=None, head_sha=None)
                records.append(record)
            return records

    def integrate(self, agent_id):
        """Merge a clean agent branch into an isolated integration branch only."""
        agent_id = self._id(agent_id)
        with self._locked():
            source = self._record(agent_id)
            self._verify(source)
            if self._git(Path(source["path"]), "status", "--porcelain", "--untracked-files=all"):
                raise ValueError("Commit or discard agent worktree changes before integration")
            with self._database() as db:
                found = db.execute("SELECT 1 FROM worktrees WHERE agent_id='integration'").fetchone()
            target = self._record("integration") if found else self._create("integration", source["base_sha"], True)
            self._verify(target)
            path = Path(target["path"])
            if self._git(path, "status", "--porcelain", "--untracked-files=all"):
                raise ValueError("Integration worktree is dirty; resolve it before retrying")
            old_head = self._git(path, "rev-parse", "HEAD").decode().strip()
            try:
                self._git(path, "merge", "--no-ff", "--no-edit", source["branch"])
            except GitError as exc:
                self._git(path, "merge", "--abort", allow_failure=True)
                head = self._git(path, "rev-parse", "HEAD").decode().strip()
                clean = not self._git(path, "status", "--porcelain", "--untracked-files=all")
                raise GitError("Integration failed; " + ("merge aborted safely" if head == old_head and clean else
                               "inspect integration worktree before retrying")) from exc
            return {**target, "head_sha": self._git(path, "rev-parse", "HEAD").decode().strip(), "integrated_agent_id": agent_id}

    def remove(self, agent_id):
        """Remove a clean owned checkout; retain branch/commits for recovery."""
        agent_id = self._id(agent_id)
        with self._locked():
            record = self._record(agent_id)
            self._verify(record)
            if self._git(Path(record["path"]), "status", "--porcelain", "--untracked-files=all"):
                raise ValueError("Refusing to remove a dirty worktree")
            self._git(self.repo, "worktree", "remove", record["path"])
            with self._database() as db:
                db.execute("DELETE FROM worktrees WHERE agent_id=?", (agent_id,))
            return {"removed": agent_id, "retained_branch": record["branch"]}
