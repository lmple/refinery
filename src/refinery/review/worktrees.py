"""The run's worktree and branch, created by factoryd at start (runner D1).

A run on change ``<change>`` in root ``<root>`` lives in
``<root parent>/<root name>.worktrees/<change>`` on ``change/<change>``. Every
git call goes through the supervisor (``Repo``); any failure refuses the start.
"""

from pathlib import Path

from refinery.review.repo import Repo
from refinery.run.record import worktrees_dir

TOOL_JAR = Path("tools") / "tla2tools.jar"


class WorktreeError(Exception):
    """The run's worktree cannot be created or reused; nothing was started."""


def branch_name(change: str) -> str:
    """The run's branch."""
    return f"change/{change}"


def worktree_path(root: Path, change: str) -> Path:
    """Where the run's worktree lives."""
    return worktrees_dir(root) / change


async def ensure_worktree(root_repo: Repo, root: Path, change: str) -> Path:
    """Reuse, add, or create the branch and add the worktree; its path.

    WorktreeError if the path is something else or the branch is checked out
    elsewhere; GitError if a git call fails.
    """
    path = worktree_path(root, change)
    branch = branch_name(change)
    worktrees = await root_repo.worktrees()
    for listed, listed_branch in worktrees:
        if listed_branch != branch:
            continue
        if _same(listed, path):
            return path  # a new run after a cancel continues the branch's work
        raise WorktreeError(
            f"{branch} is checked out in {listed}: check out another branch there "
            "so factoryd can give the run its own worktree"
        )
    if path.exists() or path.is_symlink():
        raise WorktreeError(
            f"{path} exists and is not a worktree on {branch}: move it away"
        )
    if await root_repo.has_branch(branch):
        await root_repo.add_worktree(path, branch)
    else:
        default = await root_repo.default_branch()
        await root_repo.add_worktree(path, branch, new_from=default)
    return path


def link_tools(root: Path, worktree: Path) -> None:
    """Symlink the root's TLA+ jar into the worktree, if it has none."""
    jar = root / TOOL_JAR
    target = worktree / TOOL_JAR
    if not jar.is_file() or target.exists() or target.is_symlink():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # Absolute, so the link survives the worktree being moved with `git
    # worktree move`; the jar is gitignored, so the worktree stays clean.
    target.symlink_to(jar.absolute())


def _same(a: Path, b: Path) -> bool:
    return a.resolve() == b.resolve()
