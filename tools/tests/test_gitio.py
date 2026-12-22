"""An update from main keeps a confirmation only when it is exactly a clean merge."""
from __future__ import annotations

import pathlib

import gitio
import pytest
from conftest import git


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """main has one commit; the branch `work` adds one commit, which a confirmer read."""
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("one\ntwo\nthree\n")
    (tmp_path / "b.txt").write_text("b\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "start")
    git(tmp_path, "checkout", "-q", "-b", "work")
    (tmp_path / "a.txt").write_text("one\nTWO\nthree\n")
    git(tmp_path, "commit", "-q", "-am", "the change that was read")
    git(tmp_path, "tag", "read")
    return tmp_path


def move_main(repo: pathlib.Path, file: str, text: str) -> None:
    git(repo, "checkout", "-q", "main")
    (repo / file).write_text(text)
    git(repo, "commit", "-q", "-am", f"main changes {file}")
    git(repo, "checkout", "-q", "work")


def clean(repo: pathlib.Path, head: str = "work") -> bool:
    return gitio.is_clean_update("read", head, "main", str(repo))


def test_the_commit_itself_holds(repo):
    assert clean(repo)


def test_a_clean_update_from_main_holds(repo):
    move_main(repo, "b.txt", "b changed\n")
    git(repo, "merge", "-q", "--no-edit", "main")
    assert clean(repo)


def test_two_clean_updates_hold(repo):
    move_main(repo, "b.txt", "b changed\n")
    git(repo, "merge", "-q", "--no-edit", "main")
    move_main(repo, "b.txt", "b changed again\n")
    git(repo, "merge", "-q", "--no-edit", "main")
    assert clean(repo)


def test_a_commit_by_the_author_does_not_hold(repo):
    (repo / "a.txt").write_text("one\nTWO\nTHREE\n")
    git(repo, "commit", "-q", "-am", "one more thing")
    assert not clean(repo)


def test_a_commit_after_a_clean_update_does_not_hold(repo):
    move_main(repo, "b.txt", "b changed\n")
    git(repo, "merge", "-q", "--no-edit", "main")
    (repo / "a.txt").write_text("one\nTWO\nTHREE\n")
    git(repo, "commit", "-q", "-am", "one more thing")
    assert not clean(repo)


def test_a_merge_with_a_conflict_solved_by_hand_does_not_hold(repo):
    move_main(repo, "a.txt", "one\n2\nthree\n")
    done = gitio.run(["merge", "--no-edit", "main"], str(repo), ok=(0, 1))
    assert done.returncode == 1
    (repo / "a.txt").write_text("one\nTWO and 2\nthree\n")
    git(repo, "commit", "-q", "-am", "merge main, solved by hand")
    assert not clean(repo)


def test_a_merge_with_something_slipped_in_does_not_hold(repo):
    move_main(repo, "b.txt", "b changed\n")
    git(repo, "merge", "-q", "--no-edit", "main")
    (repo / "a.txt").write_text("one\nTWO\nthree\nfour\n")
    git(repo, "commit", "-q", "-a", "--amend", "--no-edit")
    assert len(gitio.parents("work", str(repo))) == 2
    assert not clean(repo)


def test_a_rebase_does_not_hold(repo):
    move_main(repo, "b.txt", "b changed\n")
    git(repo, "rebase", "-q", "main")
    assert not clean(repo)


def test_a_merge_of_something_that_is_not_on_main_does_not_hold(repo):
    git(repo, "checkout", "-q", "-b", "other", "main")
    (repo / "b.txt").write_text("from another branch\n")
    git(repo, "commit", "-q", "-am", "not on main")
    git(repo, "checkout", "-q", "work")
    git(repo, "merge", "-q", "--no-edit", "other")
    assert not clean(repo)


def test_an_unknown_commit_does_not_hold(repo):
    assert not gitio.is_clean_update("0" * 40, "work", "main", str(repo))
    assert not gitio.is_clean_update("read", "0" * 40, "main", str(repo))


def test_changed_files_and_line_counts(repo):
    (repo / "c.bin").write_bytes(b"\0\1\2")
    git(repo, "mv", "b.txt", "moved.txt")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "more")
    assert gitio.changed_files("main", "work", str(repo)) == ["a.txt", "b.txt", "c.bin", "moved.txt"]
    rows = {path: (added, deleted) for added, deleted, path in gitio.numstat("main", "work", str(repo))}
    assert rows == {"a.txt": (1, 1), "b.txt": (0, 1), "c.bin": (None, None), "moved.txt": (1, 0)}


def test_show_reads_a_file_at_a_commit(repo):
    assert gitio.show("main", "a.txt", str(repo)) == "one\ntwo\nthree\n"
    assert gitio.show("main", "missing.txt", str(repo)) is None
