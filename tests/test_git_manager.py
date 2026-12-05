import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from git_reader import GitError
from orchestration.git_manager import GitManager


class GitManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agentgraph-git-manager-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q")
        self.git(self.repo, "config", "user.name", "Tester")
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        self.commit(self.repo, "base", "file.txt", "base\n")
        self.head = self.git(self.repo, "rev-parse", "HEAD")
        self.branch = self.git(self.repo, "branch", "--show-current")
        self.manager = GitManager(self.repo, root / "state")

    def git(self, repo, *args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.PIPE).strip()

    def commit(self, repo, message, name, content):
        (Path(repo) / name).write_text(content)
        self.git(repo, "add", name)
        self.git(repo, "commit", "-qm", message)
        return self.git(repo, "rev-parse", "HEAD")

    def test_isolated_create_restore_integrate_without_touching_user_checkout(self):
        record = self.manager.create("agent_1")
        path = Path(record["path"])
        self.assertNotEqual(record["branch"], self.branch)
        sha = self.commit(path, "agent change", "feature.txt", "feature\n")
        (self.repo / "file.txt").write_text("user dirty change\n")
        restored = GitManager(self.repo, self.manager.state_dir)
        self.assertEqual(restored.create("agent_1")["branch"], record["branch"])
        self.assertEqual(restored.list()[0]["head_sha"], sha)
        merged = restored.integrate("agent_1")
        self.assertIn("agentgraph-integration", merged["branch"])
        self.assertEqual((Path(merged["path"]) / "feature.txt").read_text(), "feature\n")
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), self.head)
        self.assertEqual(self.git(self.repo, "branch", "--show-current"), self.branch)
        self.assertEqual((self.repo / "file.txt").read_text(), "user dirty change\n")

    def test_rejects_path_and_ref_injection(self):
        for identity in ("../escape", "-option", "a/b", "integration", "x\nboom", ""):
            if identity == "-option":  # legal ID, safe branch/path, not passed as an option
                continue
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.manager.create(identity)
        for base in ("--upload-pack=bad", "main", "HEAD~1", "refs/heads/main"):
            with self.subTest(base=base), self.assertRaises(ValueError):
                self.manager.create("safe", base)
        with self.assertRaises(LookupError):
            self.manager.integrate("unknown")

    def test_dirty_worktree_cannot_be_integrated_or_removed(self):
        record = self.manager.create("worker")
        (Path(record["path"]) / "file.txt").write_text("uncommitted\n")
        with self.assertRaises(ValueError):
            self.manager.integrate("worker")
        with self.assertRaises(ValueError):
            self.manager.remove("worker")
        self.assertTrue(Path(record["path"]).exists())

    def test_clean_remove_retains_recoverable_branch(self):
        record = self.manager.create("worker")
        self.manager.remove("worker")
        self.assertEqual(self.manager.list(), [])
        self.assertFalse(Path(record["path"]).exists())
        self.assertEqual(self.git(self.repo, "rev-parse", record["branch"]), self.head)

    def test_changed_branch_identity_is_rejected(self):
        record = self.manager.create("worker")
        self.git(Path(record["path"]), "switch", "-qc", "unmanaged")
        with self.assertRaises(ValueError):
            self.manager.remove("worker")
        self.assertFalse(self.manager.list()[0]["available"])

    def test_conflict_aborts_and_preserves_integration_head(self):
        first = self.manager.create("first")
        second = self.manager.create("second")
        self.commit(first["path"], "first", "file.txt", "first\n")
        first_merge = self.manager.integrate("first")
        self.commit(second["path"], "second", "file.txt", "second\n")
        with self.assertRaisesRegex(GitError, "aborted safely"):
            self.manager.integrate("second")
        target = Path(first_merge["path"])
        self.assertEqual(self.git(target, "rev-parse", "HEAD"), first_merge["head_sha"])
        self.assertEqual(self.git(target, "status", "--porcelain"), "")
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), self.head)

    def test_checkout_does_not_execute_repository_filters_or_hooks(self):
        marker = Path(self.temp.name) / "executed"
        hookdir = Path(self.temp.name) / "hooks"
        hookdir.mkdir()
        hook = hookdir / "post-checkout"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        hook.chmod(0o755)
        self.git(self.repo, "config", "core.hooksPath", str(hookdir))
        (self.repo / ".gitattributes").write_text("file.txt filter=evil\n")
        self.git(self.repo, "add", ".gitattributes")
        self.git(self.repo, "commit", "-qm", "attributes")
        self.git(self.repo, "config", "filter.evil.smudge", f"touch '{marker}'")
        self.git(self.repo, "config", "filter.evil.process", f"touch '{marker}'")
        self.git(self.repo, "config", "filter.evil.required", "true")
        record = self.manager.create("worker")
        self.assertTrue(Path(record["path"]).exists())
        self.assertFalse(marker.exists())

    def test_concurrent_managers_share_ownership_lock(self):
        other = GitManager(self.repo, self.manager.state_dir)
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(self.manager.create, "worker")
            second = executor.submit(other.create, "worker")
            self.assertEqual(first.result()["branch"], second.result()["branch"])
        self.assertEqual(len(self.manager.list()), 1)

    def test_external_merge_driver_is_not_executed(self):
        marker = Path(self.temp.name) / "merge-driver-executed"
        self.commit(self.repo, "merge attributes", ".gitattributes", "file.txt merge=evil\n")
        self.git(self.repo, "config", "merge.evil.driver", f"touch '{marker}'")
        first = self.manager.create("first")
        second = self.manager.create("second")
        self.commit(first["path"], "first", "file.txt", "first\n")
        self.commit(second["path"], "second", "file.txt", "second\n")
        self.manager.integrate("first")
        with self.assertRaises(GitError):
            self.manager.integrate("second")
        self.assertFalse(marker.exists())

    def test_symlinked_worktree_root_is_rejected(self):
        target = Path(self.temp.name) / "unmanaged"
        target.mkdir()
        self.manager.root.rmdir()
        self.manager.root.symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.manager.create("worker")

    def test_inherited_signature_verification_cannot_launch_gpg(self):
        # Signature verification may launch a user-configured gpg.program.
        # It is deliberately disabled in this no-external-execution boundary.
        self.git(self.repo, "config", "merge.verifySignatures", "true")
        record = self.manager.create("worker")
        self.commit(record["path"], "unsigned agent commit", "feature.txt", "feature\n")
        integrated = self.manager.integrate("worker")
        self.assertEqual((Path(integrated["path"]) / "feature.txt").read_text(), "feature\n")


if __name__ == "__main__":
    unittest.main()
