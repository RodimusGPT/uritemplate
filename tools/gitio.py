"""Read from the local git repository.

Only add_worktree and remove_worktree change anything, and they touch only
the directory they are given.
"""
from __future__ import annotations

import subprocess


class GitError(RuntimeError):
    """A git command failed."""


def run(args: list[str], cwd: str = ".", ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode not in ok:
        raise GitError(f"git {' '.join(args)} failed: {done.stderr.strip()[:300]}")
    return done


def show(ref: str, path: str, cwd: str = ".") -> str | None:
    """The text of a file at a commit, or None if it is not there."""
    done = run(["show", f"{ref}:{path}"], cwd, ok=(0, 128))
    return done.stdout if done.returncode == 0 else None


def rev_parse(rev: str, cwd: str = ".") -> str | None:
    done = run(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cwd, ok=(0, 1, 128))
    return done.stdout.strip() if done.returncode == 0 else None


def is_ancestor(older: str, newer: str, cwd: str = ".") -> bool:
    return run(["merge-base", "--is-ancestor", older, newer], cwd, ok=(0, 1, 128)).returncode == 0


def parents(rev: str, cwd: str = ".") -> list[str]:
    return run(["rev-list", "--parents", "-n", "1", rev], cwd).stdout.split()[1:]


def tree(rev: str, cwd: str = ".") -> str:
    return run(["rev-parse", f"{rev}^{{tree}}"], cwd).stdout.strip()


def merge_tree(ours: str, theirs: str, cwd: str = ".") -> str | None:
    """The tree a merge of two commits gives when it has no conflict, else None."""
    done = run(["merge-tree", "--write-tree", ours, theirs], cwd, ok=(0, 1))
    if done.returncode != 0:
        return None
    return done.stdout.split()[0]


def is_clean_update(read: str, head: str, main: str, cwd: str = ".") -> bool:
    """True if `head` is `read` plus nothing but clean updates from main.

    An update is a merge commit whose first parent is the commit before it,
    whose second parent is on main, and whose content is exactly what git
    produces when it merges the two without a conflict. A rebase, an edited
    merge, or any commit by the author makes this False.
    """
    current = rev_parse(head, cwd)
    wanted = rev_parse(read, cwd)
    if current is None or wanted is None:
        return False
    for _ in range(1000):
        if current == wanted:
            return True
        both = parents(current, cwd)
        if len(both) != 2:
            return False
        first, second = both
        if not is_ancestor(second, main, cwd):
            return False
        if merge_tree(first, second, cwd) != tree(current, cwd):
            return False
        current = first
    return False


def changed_files(base: str, head: str, cwd: str = ".") -> list[str]:
    """Every path that differs between two commits. A rename lists both paths."""
    out = run(["diff", "--name-only", "--no-renames", "-z", base, head], cwd).stdout
    return [p for p in out.split("\0") if p]


def numstat(base: str, head: str, cwd: str = ".") -> list[tuple[int | None, int | None, str]]:
    """Lines added and deleted for every path. Both counts are None for a binary file."""
    out = run(["diff", "--numstat", "--no-renames", "-z", base, head], cwd).stdout
    rows = []
    for entry in out.split("\0"):
        if not entry:
            continue
        added, deleted, path = entry.split("\t", 2)
        if added == "-" or deleted == "-":
            rows.append((None, None, path))
        else:
            rows.append((int(added), int(deleted), path))
    return rows


def add_worktree(path: str, rev: str, cwd: str = ".") -> None:
    run(["worktree", "add", "--detach", "--force", path, rev], cwd)
    if show(rev, ".gitmodules", cwd) is not None:
        run(["submodule", "update", "--init", "--recursive"], path)


def remove_worktree(path: str, cwd: str = ".") -> None:
    run(["worktree", "remove", "--force", path], cwd, ok=(0, 128))
