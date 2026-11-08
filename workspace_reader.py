"""Read bounded metadata from a verified, isolated Bridge 0.3 worktree.

These repositories are sanitized snapshots, independent of the user's Git DAG.
The resulting information must never be treated as a project commit or merge.
"""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from git_reader import GitError, parse_log, run_git


_TASK_ID = re.compile(r"task_[a-f0-9]{32}\Z")
_SHA = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?\Z")
_OPTIONS = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")


def _git(repo, *args):
    return run_git(repo, *_OPTIONS, *args, isolated=True, timeout=4, max_bytes=2 * 1024 * 1024)


def inspect_workspace(artifacts, task_id):
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        return {"available": False, "reason": "Unrecognized Bridge task identity"}
    artifacts = Path(artifacts).resolve()
    root = artifacts / task_id
    work = root / "workspace"
    snapshot_git = root / "snapshot" / ".git"
    marker = work / ".git"
    try:
        if root.is_symlink() or work.is_symlink() or snapshot_git.is_symlink() or marker.is_symlink():
            raise ValueError("symlink")
        if not work.is_dir() or not snapshot_git.is_dir() or not marker.is_file():
            return {"available": False, "reason": "Workspace is not available yet"}
        if not root.resolve().is_relative_to(artifacts) or marker.stat().st_size > 4096:
            raise ValueError("workspace outside artifact root")
        marker_text = marker.read_text(encoding="utf-8").strip()
        if not marker_text.startswith("gitdir: "):
            raise ValueError("invalid worktree marker")
        gitdir = Path(marker_text.removeprefix("gitdir: "))
        if not gitdir.is_absolute():
            gitdir = work / gitdir
        gitdir = gitdir.resolve(strict=True)
        common = (gitdir / "commondir").read_text(encoding="utf-8").strip()
        if not gitdir.is_relative_to((snapshot_git / "worktrees").resolve()) or (gitdir / common).resolve() != snapshot_git.resolve():
            raise ValueError("unverified worktree")
        manifest = root / "manifest.json"
        base_sha = None
        if manifest.is_file() and not manifest.is_symlink() and manifest.stat().st_size <= 4 * 1024 * 1024:
            value = json.loads(manifest.read_text(encoding="utf-8")).get("base_commit")
            if isinstance(value, str) and _SHA.fullmatch(value):
                base_sha = value
        revisions = _git(work, "rev-parse", "HEAD", "refs/heads/main").decode("ascii").splitlines()
        if len(revisions) != 2 or any(not _SHA.fullmatch(value) for value in revisions):
            raise ValueError("invalid snapshot revisions")
        head, snapshot = revisions
        raw = _git(work, "status", "--porcelain=v1", "-z", "--untracked-files=normal")
        tokens = raw.split(b"\0")
        files, fingerprints = [], []
        index = 0
        while index < len(tokens) and len(files) < 100:
            entry = tokens[index]; index += 1
            if len(entry) < 4:
                continue
            code = entry[:2].decode("ascii", "replace")
            name = entry[3:].decode("utf-8", "replace")
            if "R" in code or "C" in code:
                index += 1
            relative = PurePosixPath(name)
            if relative.is_absolute() or ".." in relative.parts or len(name) > 512:
                continue
            item = {"path": name, "git_status": code}
            files.append(item)
            target = (work / name).resolve()
            if target.is_relative_to(work.resolve()):
                try:
                    stat = target.stat()
                    fingerprints.append([name, stat.st_mtime_ns, stat.st_size])
                except OSError:
                    fingerprints.append([name, None, None])
        commits = []
        if head != snapshot:
            output = _git(work, "log", "-n25", "--date-order",
                "--format=%x1e%H%x00%P%x00%an%x00%aI%x00%s%x00", "--numstat", "-z",
                "--diff-merges=first-parent", "--root", "--no-renames", "--no-ext-diff", "--no-textconv",
                f"{snapshot}..{head}")
            commits = parse_log(output)
        fingerprint = hashlib.sha256(json.dumps([head, files, fingerprints], sort_keys=True).encode()).hexdigest()[:20]
        latest_ns = max((item[1] for item in fingerprints if item[1] is not None), default=None)
        latest = datetime.fromtimestamp(latest_ns / 1_000_000_000, timezone.utc).isoformat() if latest_ns else None
        return {"available": True, "base_sha": base_sha, "isolated_head": head,
                "files": files, "commits": commits, "fingerprint": fingerprint,
                "last_file_change_at": latest, "file_limit": 100, "commit_limit": 25}
    except (OSError, ValueError, UnicodeError, GitError):
        return {"available": False, "reason": "Workspace could not be safely inspected"}
