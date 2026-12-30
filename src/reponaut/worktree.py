"""Disposable Git worktree helper for applying candidate patches without touching HEAD."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .security import safe_resolve


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    git = shutil.which("git")
    if not git:
        raise ValueError("git executable is required for worktree isolation")
    proc = subprocess.run(
        [git, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip()[:240]}")
    return proc


@contextmanager
def isolated_worktree(repo_root: Path, base_ref: str = "HEAD") -> Iterator[Path]:
    """Create a detached disposable worktree outside the repo and always clean it up.

    Never executes target code or modifies the user's original working tree.
    """
    resolved_root = repo_root.resolve(strict=True)
    if not (resolved_root / ".git").exists():
        raise ValueError("Worktree isolation requires a Git repository")
    # Reject flag-like refs to prevent argument injection.
    if not base_ref or base_ref.startswith("-") or "\x00" in base_ref:
        raise ValueError("Invalid base Git reference")
    temp_dir = Path(tempfile.mkdtemp(prefix="reponaut-wt-")).resolve()
    worktree_path = temp_dir / "tree"
    added = False
    try:
        _run_git(resolved_root, "worktree", "add", "--detach", str(worktree_path), base_ref)
        added = True
        yield worktree_path
    finally:
        if added:
            try:
                _run_git(resolved_root, "worktree", "remove", "--force", str(worktree_path))
            except (ValueError, subprocess.TimeoutExpired):
                pass
        shutil.rmtree(temp_dir, ignore_errors=True)
        try:
            _run_git(resolved_root, "worktree", "prune")
        except (ValueError, subprocess.TimeoutExpired):
            pass


def apply_changes(worktree: Path, changes: dict[str, bytes]) -> list[str]:
    """Write validated candidate file changes into an isolated worktree."""
    written: list[str] = []
    for relative, data in sorted(changes.items()):
        target = safe_resolve(worktree, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written.append(relative)
    return written


def worktree_diff(worktree: Path) -> str:
    """Return the unified diff inside an isolated worktree including new files."""
    _run_git(worktree, "add", "-N", ".")
    return _run_git(worktree, "diff", "--no-color").stdout
