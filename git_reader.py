"""Bounded, cached read-only access to Git history.

Commit statistics are relative to the first parent (or the empty tree for a
root commit). Binary files count toward files but not insertion/deletion totals.
"""

from __future__ import annotations

import hashlib
import os
import re
import selectors
import subprocess
import tempfile
import threading
import time
from pathlib import Path


_SHA = re.compile(r"^[0-9a-fA-F]{4,64}$")
_HEADER = re.compile(rb"\x1e([0-9a-f]{40}|[0-9a-f]{64})\Z")
_PROCESS_LIMIT = threading.BoundedSemaphore(4)


def git_environment(isolated=False):
    env = ({"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C.UTF-8"} if isolated else os.environ.copy())
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_PAGER="")
    return env


class GitError(RuntimeError):
    """A Git operation failed or exceeded its time limit."""


def run_git(repo: Path, *args: str, allow_failure: bool = False, isolated: bool = False,
            timeout: float = 15, max_bytes: int = 16 * 1024 * 1024, input_data: bytes | None = None) -> bytes:
    """Run Git without a shell, bounding both elapsed time and captured output."""
    try:
        with _PROCESS_LIMIT:
            with tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as input_file:
                if input_data is not None:
                    input_file.write(input_data)
                    input_file.seek(0)
                proc = subprocess.Popen(["git", "-C", str(repo), *args],
                    stdin=input_file if input_data is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=errors, env=git_environment(isolated))
                deadline = time.monotonic() + timeout
                output = bytearray()
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(proc.stdout, selectors.EVENT_READ)
                        while True:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0 or not selector.select(remaining):
                                raise GitError("Git command timed out")
                            chunk = os.read(proc.stdout.fileno(), min(65536, max_bytes + 1 - len(output)))
                            if not chunk:
                                break
                            output.extend(chunk)
                            if len(output) > max_bytes:
                                raise GitError("Git command output exceeded the safety limit")
                    returncode = proc.wait(timeout=max(.1, deadline - time.monotonic()))
                    errors.seek(0)
                    error = errors.read(4096).decode("utf-8", "replace").strip()
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    proc.stdout.close()
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"Git command failed: {exc}") from exc
    if returncode and not allow_failure:
        raise GitError(error or "Git command failed")
    return bytes(output) if returncode == 0 else b""


def shallow_parents(repo, commits):
    if not commits:
        return {}
    data = run_git(repo, "cat-file", "--batch", input_data=("\n".join(commits) + "\n").encode())
    cursor, result = 0, {}
    for requested in commits:
        end = data.find(b"\n", cursor)
        if end < 0:
            raise GitError("Incomplete Git object response")
        header = data[cursor:end].split()
        if len(header) != 3 or header[1] != b"commit" or not header[2].isdigit():
            raise GitError("Invalid Git commit object response")
        size = int(header[2]); start = end + 1; stop = start + size
        if stop >= len(data):
            raise GitError("Incomplete Git commit object")
        object_header = data[start:stop].split(b"\n\n", 1)[0]
        result[requested] = [line[7:].decode("ascii") for line in object_header.splitlines() if line.startswith(b"parent ")]
        cursor = stop + 1
    return result


def parse_log(data: bytes) -> list[dict]:
    """Parse NUL-separated Git output; --no-renames makes numstat unambiguous."""
    tokens = data.split(b"\0")
    commits = []
    current = None
    i = 0
    while i < len(tokens):
        token = tokens[i]
        header = _HEADER.fullmatch(token)
        if header:
            if i + 4 >= len(tokens):
                raise GitError("Incomplete Git history record")
            sha = header.group(1).decode("ascii")
            parents, author, date, subject = (
                field.decode("utf-8", "replace") for field in tokens[i + 1 : i + 5]
            )
            current = {
                "sha": sha,
                "short": sha[:8],
                "parents": parents.split(),
                "author": author,
                "date": date,
                "subject": subject,
                "is_merge": len(parents.split()) > 1,
                "uncommitted": False,
                "stats": {"files": 0, "insertions": 0, "deletions": 0, "binary_files": 0,
                          "relative_to": "first_parent" if parents else "empty_tree"},
            }
            commits.append(current)
            i += 5
            continue
        if current and b"\t" in token:
            fields = token.lstrip(b"\n").split(b"\t", 2)
            if len(fields) == 3 and (fields[0].isdigit() or fields[0] == b"-") and (fields[1].isdigit() or fields[1] == b"-"):
                stats = current["stats"]
                stats["files"] += 1
                if fields[0] == b"-" or fields[1] == b"-":
                    stats["binary_files"] += 1
                else:
                    stats["insertions"] += int(fields[0])
                    stats["deletions"] += int(fields[1])
        i += 1
    return commits


def _ref_label(ref: str) -> str:
    if ref.startswith("refs/tags/"):
        return "tag:" + ref[len("refs/tags/"):]
    for prefix in ("refs/heads/", "refs/remotes/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


class GitReader:
    def __init__(self, repo: Path, limit: int = 200):
        self.repo = Path(repo).resolve()
        self.limit = limit
        self._lock = threading.RLock()
        self._revision = None
        self._snapshot = None
        self._shallow_path = None
        self._last_watch = 0.0
        self.rebuilds = 0

    def _refs(self):
        raw = run_git(self.repo, "for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)%00%(*objectname)")
        refs = []
        for line in raw.splitlines():
            parts = line.decode("utf-8", "replace").split("\0")
            if len(parts) == 4 and not parts[2]:
                refs.append((parts[0], parts[1], parts[3] or parts[1]))
        head = run_git(self.repo, "rev-parse", "--verify", "-q", "HEAD^{commit}", allow_failure=True).decode("ascii").strip()
        head_ref = run_git(self.repo, "symbolic-ref", "-q", "HEAD", allow_failure=True).decode("utf-8", "replace").strip()
        if self._shallow_path is None:
            path = Path(run_git(self.repo, "rev-parse", "--git-path", "shallow").decode("utf-8", "replace").strip())
            self._shallow_path = path if path.is_absolute() else self.repo / path
        try:
            shallow = tuple(self._shallow_path.read_text(encoding="ascii").splitlines())
        except FileNotFoundError:
            shallow = ()
        return refs, head, head_ref, shallow

    def snapshot(self):
        with self._lock:
            refs, head, head_ref, shallow = self._refs()
            revision = hashlib.sha256(repr((refs, head, head_ref, shallow, self.limit)).encode()).hexdigest()
            if revision == self._revision:
                return self._snapshot
            commits = []
            if head or refs:
                args = ["log", "--all", "--date-order", f"-n{self.limit}",
                        "--format=%x1e%H%x00%P%x00%an%x00%aI%x00%s%x00",
                        "--numstat", "-z", "--diff-merges=first-parent", "--root", "--no-renames", "--no-ext-diff", "--no-textconv"]
                if head:
                    args.append("HEAD")
                commits = parse_log(run_git(self.repo, *args))
            boundaries = [commit["sha"] for commit in commits if commit["sha"] in shallow]
            actual_parents = shallow_parents(self.repo, boundaries)
            for commit in commits:
                if commit["sha"] in actual_parents:
                    commit["parents"] = actual_parents[commit["sha"]]
                    commit["is_merge"] = len(commit["parents"]) > 1
                    commit["shallow_boundary"] = True
                    commit["stats"] = {"files": None, "insertions": None, "deletions": None,
                                       "binary_files": None, "relative_to": "unavailable_shallow_parent"}
            labels = {}
            for name, _object_id, sha in refs:
                kind = ("local" if name.startswith("refs/heads/") else "remote" if name.startswith("refs/remotes/")
                        else "tag" if name.startswith("refs/tags/") else "other")
                labels.setdefault(sha, []).append({"name": _ref_label(name), "kind": kind})
            present = {commit["sha"] for commit in commits}
            for commit in commits:
                commit["refs"] = sorted(labels.get(commit["sha"], []), key=lambda ref: (ref["kind"], ref["name"]))
                commit["branches"] = sorted(ref["name"] for ref in commit["refs"])
                commit["mainline_branches"] = commit["branches"][:]
                commit["missing_parents"] = [p for p in commit["parents"] if p not in present]
                commit["head"] = commit["sha"] == head
            self._snapshot = {
                "repo": self.repo.name, "repo_id": hashlib.sha256(str(self.repo).encode()).hexdigest()[:16],
                "commits": commits, "revision": revision,
                "head": head or None, "head_ref": _ref_label(head_ref) if head_ref else None,
                "history_limit": self.limit, "shallow": bool(shallow),
            }
            self._revision = revision
            self.rebuilds += 1
            return self._snapshot

    def watch_revision(self):
        """Share a bounded ref check among all event-stream clients."""
        with self._lock:
            now = time.monotonic()
            if self._snapshot is not None and now - self._last_watch < 1:
                return self._revision
            self._last_watch = now
            return self.snapshot()["revision"]

    def resolve(self, value: str) -> str:
        if not _SHA.fullmatch(value):
            raise ValueError("Expected a hexadecimal commit SHA")
        result = run_git(self.repo, "rev-parse", "--verify", "-q", f"{value}^{{commit}}", allow_failure=True)
        if not result:
            raise LookupError("Commit not found or ambiguous")
        return result.decode("ascii").strip()

    def details(self, value: str):
        sha = self.resolve(value)
        snapshot = self.snapshot()
        commit = next((c for c in snapshot["commits"] if c["sha"] == sha), None)
        if commit is None:
            raw = run_git(self.repo, "log", "-1", "--format=%x1e%H%x00%P%x00%an%x00%aI%x00%s%x00",
                          "--numstat", "-z", "--diff-merges=first-parent", "--root", "--no-renames", "--no-ext-diff", "--no-textconv", sha)
            records = parse_log(raw)
            if not records:
                raise LookupError("Commit not found")
            commit = records[0]
            commit.update(branches=[], mainline_branches=[], missing_parents=[])
        return sha, commit

    def diff_page(self, sha: str, offset: int = 0, limit: int = 65536):
        """Read at most 4 MiB plus one page; stop Git once enough bytes exist."""
        max_offset = 4 * 1024 * 1024
        if not 0 <= offset <= max_offset or not 1 <= limit <= 131072:
            raise ValueError("Invalid diff offset or limit")
        command = ["git", "-C", str(self.repo), "show", "--format=commit %H%nParents: %P%nAuthor: %an%nDate: %aI%n%n    %s%n", "--no-color",
                   "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-merges=first-parent", sha, "--"]
        # A few extra bytes let a page end on a UTF-8 codepoint boundary.
        wanted = offset + limit + 4
        data = bytearray()
        deadline = time.monotonic() + 15
        with _PROCESS_LIMIT:
            try:
                proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=git_environment())
            except OSError as exc:
                raise GitError(f"Git diff failed: {exc}") from exc
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while len(data) < wanted:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise GitError("Git diff timed out")
                        if not selector.select(remaining):
                            raise GitError("Git diff timed out")
                        chunk = os.read(proc.stdout.fileno(), min(65536, wanted - len(data)))
                        if not chunk:
                            break
                        data.extend(chunk)
                has_more = len(data) > offset + limit
                if has_more:
                    proc.kill()
                returncode = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
                if returncode and not has_more:
                    raise GitError("Git diff failed")
            except subprocess.TimeoutExpired as exc:
                raise GitError("Git diff timed out") from exc
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
        page = bytes(data[offset:offset + limit])
        try:
            page.decode("utf-8")
        except UnicodeDecodeError as exc:
            if exc.reason == "unexpected end of data" and exc.end == len(page):
                if exc.start > 0:
                    page = page[:exc.start]
                else:
                    for length in range(limit + 1, min(limit + 4, len(data) - offset) + 1):
                        candidate = bytes(data[offset:offset + length])
                        try:
                            candidate.decode("utf-8")
                            page = candidate
                            break
                        except UnicodeDecodeError:
                            continue
        end = offset + len(page)
        has_more = len(data) > end
        return {
            "diff": page.decode("utf-8", "replace"),
            "diff_offset": offset,
            "diff_next_offset": end if has_more and end <= max_offset else None,
            "diff_truncated": has_more,
        }

    def working_tree(self):
        """Return Git's current working-tree status, never synthetic commits."""
        raw = run_git(self.repo, "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "-z", "--untracked-files=normal")
        tokens = raw.split(b"\0")
        result = []
        index = 0
        while index < len(tokens):
            entry = tokens[index]
            index += 1
            if len(entry) < 4:
                continue
            code = entry[:2].decode("ascii", "replace")
            path = entry[3:].decode("utf-8", "replace")
            if "R" in code or "C" in code:
                index += 1  # porcelain -z supplies the previous name separately
            status = ("untracked" if code == "??" else "conflict" if "U" in code or code in ("AA", "DD")
                      else "deleted" if "D" in code else "renamed" if "R" in code else "added" if "A" in code else "modified")
            identity = hashlib.sha256(path.encode("utf-8")).hexdigest()[:20]
            result.append({"id": f"worktree-{identity}", "type": "working_tree", "file": path,
                           "status": status, "git_status": code})
        return result[:500], len(result) > 500

    def changed_files(self, sha):
        raw = run_git(self.repo, "show", "--format=", "--name-status", "-z", "--no-renames",
                      "--no-ext-diff", "--no-textconv", "--diff-merges=first-parent", "--root", sha, "--")
        tokens = raw.split(b"\0")
        result = []
        for index in range(0, len(tokens) - 1, 2):
            status = tokens[index].lstrip(b"\n").decode("ascii", "replace")
            name = tokens[index + 1].decode("utf-8", "replace")
            if status and name:
                result.append({"status": status, "path": name})
        return result[:500], len(result) > 500
