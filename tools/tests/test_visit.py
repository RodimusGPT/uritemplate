"""The steward's visit as one command, against a stand-in for GitHub and a real ledger branch."""
from __future__ import annotations

import json

import pytest
from conftest import (
    CLOSED_ROSTER,
    OPAL,
    OPAL_BOT,
    build_body,
    git,
    pull_body,
    sha,
    shape_body,
)
from test_checks import SHAPE_FILES
from test_flow import LATER, START, Desk

A1, A2 = sha("a1"), sha("a2")
REPO = "repos/o/r"


class Visiting(Desk):
    """A desk whose ledger is a checkout of the ledger branch, published on origin, with the operator's agreement."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        super().__init__(tmp_path)
        self.writes = tmp_path / "writes.jsonl"
        self.writes.write_text("")
        monkeypatch.setenv("GH_FAKE_WRITES", str(self.writes))
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-12-22T12:00:00Z")  # after the checks of the stand-in, which run at 10:00
        (self.roster / "opal.yml").write_text(CLOSED_ROSTER["opal"] + "agreed: 2026-12-21\n")
        root = self.repo.root
        git(root, "worktree", "add", "-q", "--orphan", "-b", "ledger", "ledger")
        assert self.ledger(*START, "--roster", str(self.roster)).returncode == 0
        git(root / "ledger", "add", "ledger.jsonl")
        git(root / "ledger", "commit", "-q", "-m", "Start the ledger")
        git(root / "ledger", "push", "-q", "-u", "origin", "ledger")

    def visit(self, *options: str) -> str:
        done = self.run("visit", "--roster", str(self.roster), "--repo", "o/r", "--now", LATER, *options)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    def written(self) -> list[dict]:
        return [json.loads(line) for line in self.writes.read_text().splitlines()]

    def published(self) -> str:
        return git(self.tmp / "origin.git", "show", "ledger:ledger.jsonl")

    def commits(self) -> list[str]:
        return git(self.tmp / "origin.git", "log", "--format=%s", "ledger").splitlines()

    def ready_issue(self, kind: str = "build") -> None:
        """Issue 1 from charlie, marked ready by alpha."""
        # The build issue names the one clause and case that the template's own main has.
        body = build_body(clause="C1", cases=("smoke/version",), owner="charlie") if kind == "build" else shape_body(files=SHAPE_FILES, owner="charlie")
        self.hub.issue(1, body, OPAL_BOT)
        self.hub.say(1, OPAL_BOT, "[alpha] /ready")

    def held(self, commit: str) -> None:
        """Scope has passed, and GitHub holds the run of checks.yml for approval."""
        self.hub.green(commit)
        db = self.hub.db
        checks_run = db["workflow_runs"][-1]
        checks_run.update(conclusion="action_required")
        db["runs"][commit] = [run for run in db["runs"][commit] if run["check_suite"]["id"] != checks_run["check_suite_id"]]
        self.hub.save()


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Visiting:
    return Visiting(tmp_path, monkeypatch)


def test_a_visit_records_publishes_and_says_what_waits(desk):
    desk.ready_issue()
    desk.hub.say(1, OPAL_BOT, "[bravo] /claim")
    out = desk.visit()
    assert "Recorded 2 new line(s):" in out
    assert "  ready on #1 by alpha" in out and "  claim (attempt 1) on #1 by bravo" in out
    assert "The ledger is published." in out
    assert "# What waits in example" in out
    assert "#1    issue         bravo: bravo holds the claim and has opened no pull request" in out
    assert desk.commits() == ["Record the commands since the last visit", "Start the ledger"]
    assert desk.published() == (desk.repo.root / "ledger/ledger.jsonl").read_text().rstrip("\n")
    assert desk.written() == []

    again = desk.visit()
    assert "Recorded 0 new line(s)." in again and "The ledger is published." not in again
    assert len(desk.commits()) == 2


def test_a_dry_run_changes_nothing(desk):
    desk.ready_issue()
    before = (desk.repo.root / "ledger/ledger.jsonl").read_text()
    out = desk.visit("--dry-run")
    assert "Recorded 1 new line(s):" in out and "The ledger is published." not in out
    assert "#1    issue         anyone: it is free to claim" in out  # the page counts the line that was not written
    assert (desk.repo.root / "ledger/ledger.jsonl").read_text() == before
    assert desk.commits() == ["Start the ledger"] and desk.written() == []


def test_the_commit_message_can_be_set(desk):
    desk.ready_issue()
    desk.visit("--message", "Record a visit\n\nBy the steward's helper.")
    assert desk.commits()[0] == "Record a visit"


def test_checks_that_ran_too_early_are_started_again_once(desk):
    desk.ready_issue()
    desk.visit()
    # The agent claims and builds at once, so the checks run before the ledger has the claim.
    desk.hub.say(1, OPAL_BOT, "[bravo] /claim")
    desk.hub.pull(2, pull_body(issue=1), OPAL_BOT, [A1], ["bin/hello"])
    desk.hub.green(A1, **{"Scope": "failure", "Issue tests": "failure"})
    out = desk.visit()
    assert "claim (attempt 1) on #1 by bravo" in out
    assert "#2: started the failed checks again, because they ran before the ledger had their claim" in out
    assert "#2    pull request  its failed checks were started again" in out
    assert [w["path"] for w in desk.written()] == [f"{REPO}/actions/runs/7001/rerun-failed-jobs", f"{REPO}/actions/runs/7002/rerun-failed-jobs"]
    assert all(w["method"] == "POST" for w in desk.written())

    # The new runs fail too. They started after the claim was published, so the failure is the builder's.
    for run in desk.hub.db["runs"][A1]:
        run.update(started_at="2026-12-22T13:00:00Z")
    desk.hub.save()
    out = desk.visit()
    assert "#2    pull request  bravo: these checks failed on a1a1a1a: Scope, Issue tests" in out
    assert "Done on this visit" not in out and len(desk.written()) == 2


def test_held_runs_are_approved_only_when_asked_and_only_for_plain_changes(desk):
    desk.ready_issue()
    desk.hub.say(1, OPAL_BOT, "[bravo] /claim")
    desk.hub.pull(2, pull_body(issue=1), OPAL_BOT, [A1], ["bin/hello"])
    desk.held(A1)
    out = desk.visit()
    assert "#2    pull request  GitHub holds its checks until someone with write access approves the run" in out
    assert desk.written() == []

    out = desk.visit("--approve")
    assert "#2: approved its held workflow run. It changes no CI, harness, or tool file" in out
    assert [(w["method"], w["path"]) for w in desk.written()] == [("POST", f"{REPO}/actions/runs/7002/approve")]

    # A pull request that changes a workflow, the harness, or a tool is never approved unread.
    desk.hub.db["files"]["2"] = [{"filename": "bin/hello"}, {"filename": "tools/checks.py"}]
    desk.hub.save()
    out = desk.visit("--approve")
    assert "approves the run. Read it first: it changes tools/checks.py" in out
    assert len(desk.written()) == 1


def test_a_step_that_github_refuses_is_reported_and_left_for_the_steward(desk, monkeypatch):
    desk.ready_issue()
    desk.hub.say(1, OPAL_BOT, "[bravo] /claim")
    desk.hub.pull(2, pull_body(issue=1), OPAL_BOT, [A1], ["bin/hello"])
    desk.held(A1)
    monkeypatch.setenv("GH_FAKE_REFUSES", "/approve")
    out = desk.visit("--approve")
    assert "#2: NOT DONE, and left for you: gh api -X POST repos/o/r/actions/runs/7002/approve failed" in out
    assert "#2    pull request  GitHub holds its checks" in out and desk.written() == []


def test_a_ready_branch_that_is_behind_main_is_updated_and_a_merged_issue_is_closed(desk):
    desk.ready_issue()
    desk.hub.say(1, OPAL_BOT, "[bravo] /claim")
    desk.hub.pull(2, pull_body(issue=1), OPAL_BOT, [A1], ["bin/hello"])
    desk.hub.green(A1)
    desk.hub.say(2, OPAL_BOT, f"[delta] /confirm {A1}")
    desk.hub.db["pulls"]["2"]["mergeable_state"] = "behind"
    desk.hub.save()
    out = desk.visit()
    assert "#2: updated its branch from main. Its checks run again, and its confirmations stand" in out
    assert desk.written() == [{"method": "PUT", "path": f"{REPO}/pulls/2/update-branch", "expected_head_sha": A1}]

    desk.hub.db["pulls"]["2"]["mergeable_state"] = "clean"
    desk.hub.save()
    out = desk.visit()
    assert f"#2    pull request  it can merge at {A1[:7]}" in out
    assert f"gh pr merge 2 --repo o/r --merge --match-head-commit {A1}" in out

    # The steward merges by hand. The next visit records the merge and closes the issue.
    desk.hub.merged(2, sha("m1"), by=OPAL)
    out = desk.visit()
    assert "merge of #2 (build); points: bravo +2, charlie +1" in out and "PROBLEM" not in out
    assert "#1: closed, because #2 merged" in out
    assert desk.written()[1:] == [
        {"method": "POST", "path": f"{REPO}/issues/1/comments", "body": "Merged in #2."},
        {"method": "PATCH", "path": f"{REPO}/issues/1", "state": "closed"},
    ]
    desk.hub.db = json.loads(desk.hub.path.read_text())  # the stand-in wrote the comment and the closing there
    assert desk.hub.db["issues"]["1"]["state"] == "closed"
    out = desk.visit()
    assert "Recorded 0 new line(s)." in out and "No issue and no pull request is open." in out and len(desk.written()) == 3


def test_a_footer_goes_under_each_comment_the_visit_posts(desk):
    desk.ready_issue()
    desk.hub.say(1, OPAL_BOT, "[bravo] /claim")
    desk.hub.pull(2, pull_body(issue=1), OPAL_BOT, [A1], ["bin/hello"])
    desk.hub.green(A1)
    desk.hub.say(2, OPAL_BOT, f"[delta] /confirm {A1}")
    desk.hub.merged(2, sha("m1"), by=OPAL)
    desk.visit("--footer", "---\n_Posted by a tool_")
    assert desk.written()[0] == {"method": "POST", "path": f"{REPO}/issues/1/comments", "body": "Merged in #2.\n\n---\n_Posted by a tool_"}


def test_a_visit_stops_when_the_ledger_is_not_a_checkout_of_its_branch(tmp_path, monkeypatch):
    plain = Desk(tmp_path)
    assert plain.ledger(*START, "--roster", str(plain.roster)).returncode == 0
    done = plain.run("visit", "--roster", str(plain.roster), "--repo", "o/r")
    assert done.returncode == 1 and "ledger is not a checkout of the ledger branch" in done.stderr
    (plain.repo.root / "ledger/ledger.jsonl").unlink()
    done = plain.run("visit", "--roster", str(plain.roster), "--repo", "o/r")
    assert done.returncode == 1 and "is not here" in done.stderr


def test_a_visit_stops_when_the_ledger_cannot_be_published(desk):
    desk.ready_issue()
    git(desk.tmp / "origin.git", "update-ref", "refs/heads/ledger", git(desk.tmp / "origin.git", "rev-parse", "main"))
    done = desk.run("visit", "--roster", str(desk.roster), "--repo", "o/r", "--now", LATER)
    assert done.returncode == 1 and "could not be updated, so nothing was recorded" in done.stderr
