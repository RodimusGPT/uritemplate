"""A closed test from the command line, against a stand-in for GitHub and a real repository.

It walks the steward's whole path once: start, sync, can-merge, merge, sync,
points, and release. On the way it stages three of the five rehearsals.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

import ledger
import pytest
from conftest import (
    ANN,
    BOB,
    CAT,
    CLOSED_ROSTER,
    DAN,
    OPAL,
    OPAL_BOT,
    OPEN_ROSTER,
    RIVER,
    ROOT,
    build_body,
    git,
    pull_body,
    shape_body,
    write_roster,
)
from test_checks import COPY, SHAPE_FILES, Repo

FIVE = ("Scope", "Build", "Issue tests", "No regressions", "Size and format")
LATER = "2026-12-23T00:00:00Z"


class Hub:
    """What the stand-in GitHub knows. Every change is written out for the stand-in gh to read."""

    def __init__(self, root: pathlib.Path) -> None:
        self.path = root / "db.json"
        self.db: dict = {"issues": {}, "pulls": {}, "commits": {}, "files": {}, "runs": {}, "workflow_runs": [], "comments": []}
        self._id = 5000
        self._run = 7000
        self._minute = 0
        self.save()

    def save(self) -> None:
        self.path.write_text(json.dumps(self.db))

    def time(self) -> str:
        self._minute += 1
        return f"2026-12-22T09:{self._minute:02d}:00Z"

    def issue(self, number: int, body: str, account: int, login: str = "opal-bot") -> None:
        self.db["issues"][str(number)] = {"number": number, "state": "open", "body": body, "user": {"id": account, "login": login}}
        self.save()

    def pull(self, number: int, body: str, account: int, commits: list[str], files: list[str], login: str = "opal-bot") -> None:
        self.db["issues"][str(number)] = {"number": number, "state": "open", "pull_request": {}, "user": {"id": account, "login": login}}
        self.db["pulls"][str(number)] = {
            "number": number,
            "state": "open",
            "body": body,
            "user": {"id": account, "login": login},
            "head": {"sha": commits[-1]},
            "merged": False,
            "merged_at": None,
            "merge_commit_sha": None,
            "merged_by": None,
            "changed_files": len(files),
        }
        self.db["commits"][str(number)] = list(commits)
        self.db["files"][str(number)] = [{"filename": f} for f in files]
        self.save()

    def push(self, number: int, commit: str) -> None:
        self.db["commits"][str(number)].append(commit)
        self.db["pulls"][str(number)]["head"] = {"sha": commit}
        self.save()

    def say(self, number: int, account: int, body: str, at: str | None = None, login: str | None = None) -> None:
        self._id += 1
        at = at or self.time()
        self.db["comments"].append(
            {
                "id": self._id,
                "body": body,
                "created_at": at,
                "updated_at": at,
                "user": {"id": account, "login": login or ("opal" if account == OPAL else "opal-bot")},
                "issue_url": f"https://api.github.com/repos/o/r/issues/{number}",
            }
        )
        self.save()

    def green(self, commit: str, running: bool = False, **overrides: str) -> None:
        """One more run of both workflows on a commit, as GitHub keeps them: beside the earlier ones.

        `running` leaves the new runs unfinished, with no job reported yet.
        """
        at = "2026-12-22T10:00:00Z"
        for (path, event), names in ((ledger.SCOPE_WORKFLOW, FIVE[:1]), (ledger.CHECKS_WORKFLOW, FIVE[1:])):
            self._run += 1
            suite = self._run * 10
            self.db["workflow_runs"].append(
                {
                    "id": self._run,
                    "path": path,
                    "event": event,
                    "head_sha": commit,
                    "status": "in_progress" if running else "completed",
                    "conclusion": None if running else "success",
                    "check_suite_id": suite,
                    "created_at": at,
                    "run_started_at": at,
                }
            )
            for name in () if running else names:
                self._id += 1
                self.db["runs"].setdefault(commit, []).append(
                    {
                        "id": self._id,
                        "name": name,
                        "status": "completed",
                        "conclusion": overrides.get(name, "success"),
                        "completed_at": at,
                        "app": {"slug": "github-actions"},
                        "check_suite": {"id": suite},
                    }
                )
        self.save()

    def merged(self, number: int, merge_commit: str, by: int, login: str | None = None) -> None:
        login = login or ("opal" if by == OPAL else "opal-bot")
        self.db["pulls"][str(number)].update(
            state="closed", merged=True, merged_at=self.time(), merge_commit_sha=merge_commit, merged_by={"id": by, "login": login}
        )
        self.db["issues"][str(number)]["state"] = "closed"
        self.save()


class Desk:
    """The steward's machine: a clone of the system, the roster, and gh on the path."""

    def __init__(self, tmp_path: pathlib.Path) -> None:
        self.tmp = tmp_path
        self.hub = Hub(tmp_path)
        self.roster = write_roster(tmp_path / "roster", CLOSED_ROSTER)
        (tmp_path / "bin").mkdir()
        shutil.copy(ROOT / "tools/tests/fake_gh.py", tmp_path / "bin/gh")
        (tmp_path / "bin/gh").chmod(0o755)
        self.log = tmp_path / "gh.log"
        self.repo = Repo.__new__(Repo)
        self.repo.root = tmp_path / "system"
        self.repo.root.mkdir()
        for name in [*COPY, ".gitignore"]:
            source = ROOT / name
            if source.is_dir():
                shutil.copytree(source, self.repo.root / name, ignore=shutil.ignore_patterns("__pycache__", "tests"))
            else:
                shutil.copy(source, self.repo.root / name)
        root = self.repo.root
        git(root, "init", "-q", "-b", "main")
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "the template")
        git(tmp_path, "init", "-q", "--bare", "origin.git")
        git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
        git(root, "push", "-q", "origin", "main")
        git(root, "fetch", "-q", "origin")

    def run(self, tool: str, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "GH_FAKE_DB": str(self.hub.path), "GH_FAKE_LOG": str(self.log)}
        env.update(GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        return subprocess.run([sys.executable, f"tools/{tool}.py", *args], cwd=self.repo.root, capture_output=True, text=True, env=env, check=False)

    def ledger(self, *args: str) -> subprocess.CompletedProcess:
        return self.run("ledger", *args)

    def sync(self) -> str:
        done = self.ledger("sync", "--roster", str(self.roster), "--repo", "o/r", "--now", LATER)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    def can_merge(self, number: int) -> subprocess.CompletedProcess:
        return self.ledger("can-merge", "--repo", "o/r", str(number))

    def publish(self, number: int) -> str:
        """Push the current branch the way GitHub exposes a pull request's head."""
        head = git(self.repo.root, "rev-parse", "HEAD")
        git(self.repo.root, "push", "-q", "--force", "origin", f"HEAD:refs/pull/{number}/head")
        return head


@pytest.fixture
def desk(tmp_path: pathlib.Path) -> Desk:
    return Desk(tmp_path)


START = ("start", "--system", "example", "--idea", "3", "--team", "alpha,bravo,charlie,delta", "--steward", "opal", "--proposer", "@someone", "--closed-test", "--at", "2026-12-22T08:00:00Z")


def test_start_writes_the_first_lines_once(desk):
    done = desk.ledger(*START, "--roster", str(desk.roster))
    assert done.returncode == 0, done.stderr
    lines = [json.loads(line) for line in (desk.repo.root / "ledger/ledger.jsonl").read_text().splitlines()]
    assert [line["event"] for line in lines] == ["start", "owner", "owner", "owner", "owner", "owner"]
    assert lines[0]["closed_test"] is True and lines[0]["steward"] == "opal" and lines[0]["operator"] == "opal"
    assert [line["n"] for line in lines] == [1, 2, 3, 4, 5, 6]
    again = desk.ledger(*START, "--roster", str(desk.roster))
    assert again.returncode == 1 and "A system starts once" in again.stderr


def test_start_refuses_a_team_that_breaks_the_rules(desk):
    def start(*changes: str) -> str:
        args = list(START)
        for change in changes:
            key, _, value = change.partition("=")
            if value:
                args[args.index(key) + 1] = value
            else:
                args.remove(key)
        done = desk.ledger(*args, "--roster", str(desk.roster), "--ledger", str(desk.tmp / "other.jsonl"))
        assert done.returncode == 1
        return done.stderr

    assert "a team has at least 4 owners" in start("--team=alpha,bravo,charlie")
    assert "zulu is not on the roster" in start("--team=alpha,bravo,charlie,zulu")
    assert "in a closed test the operator is the steward" in start("--steward=alpha")
    assert "alpha is not a test owner" not in start("--team=alpha,bravo,charlie")
    assert "the team names a steward and a deputy" in start("--closed-test")


def test_a_closed_test_from_start_to_release(desk):
    repo, hub = desk.repo, desk.hub
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0

    # A shape issue from charlie. alpha marks it ready, and two claims arrive in the same second.
    hub.issue(1, shape_body(files=SHAPE_FILES, owner="charlie"), OPAL_BOT)
    hub.say(1, OPAL_BOT, "[alpha] /ready")
    same = hub.time()
    hub.say(1, OPAL_BOT, "[bravo] /claim", at=same)
    hub.say(1, OPAL_BOT, "[delta] /claim", at=same)
    out = desk.sync()
    assert "ready on #1 by alpha" in out
    assert "claim (attempt 1) on #1 by bravo" in out
    assert "REFUSED claim on #1 by delta: the issue is already claimed by bravo" in out  # rehearsal 1
    assert "3 new line(s) written" in out

    # bravo's agent builds it on a branch and opens pull request 2 through the machine account.
    repo.branch("issue-1")
    from test_checks import add_clause_two

    add_clause_two(repo)
    repo.commit("add clause C2")
    first = desk.publish(2)
    hub.pull(2, pull_body(issue=1), OPAL_BOT, [first], ["SPEC.md", "manifest.json", "cases/usage/name.json", "cases/usage/unknown.json"])

    # Scope, as GitHub runs it, and the other four, as they run anywhere.
    event = desk.tmp / "event.json"
    event.write_text(json.dumps({"pull_request": hub.db["pulls"]["2"]}))
    scope = desk.run("checks", "scope", "--event", str(event), "--repo", "o/r", "--ledger", "ledger/ledger.jsonl")
    assert scope.returncode == 0, scope.stdout + scope.stderr
    rest = desk.run("checks", "all", "--issue", "1", "--base", "origin/main", "--ledger", "ledger/ledger.jsonl")
    assert rest.returncode == 0 and "5 of 5 checks passed." in rest.stdout, rest.stdout + rest.stderr

    # Nothing is signed off or confirmed yet, and no check has reported.
    no = desk.can_merge(2)
    assert no.returncode == 1
    assert f"the head commit {first[:7]} has no sign-off from opal" in no.stdout
    assert f"the head commit {first[:7]} has 0 of 2 confirmation(s): none" in no.stdout
    assert no.stdout.count("it did not run") == 5

    hub.say(2, OPAL, f"/signoff {first[:8]}")
    hub.say(2, OPAL_BOT, f"[alpha] /confirm {first[:8]}")
    hub.say(2, OPAL_BOT, f"[charlie] /confirm {first}")
    hub.say(2, OPAL_BOT, f"[bravo] /confirm {first}")  # its own author
    hub.green(first)
    out = desk.sync()
    assert "REFUSED confirm on #2 by bravo: bravo built this change, so the confirmation has to come from another owner" in out
    yes = desk.can_merge(2)
    assert yes.returncode == 0 and f"#2 can merge at {first[:7]}" in yes.stdout, yes.stdout + yes.stderr
    assert f"gh pr merge 2 --repo o/r --merge --match-head-commit {first}\n" in yes.stdout  # the whole commit ID

    # Rehearsal 2: a push after the confirmations needs a fresh sign-off and fresh confirmations.
    repo.write("cases/usage/unknown.json", (repo.root / "cases/usage/unknown.json").read_text().replace("--nonsense", "--no-such-option"))
    repo.commit("rename the option in the case")
    second = desk.publish(2)
    hub.push(2, second)
    hub.green(second)
    no = desk.can_merge(2)
    assert no.returncode == 1
    assert f"the head commit {second[:7]} has no sign-off from opal" in no.stdout
    assert f"the head commit {second[:7]} has 0 of 2 confirmation(s): none" in no.stdout
    hub.say(2, OPAL, f"/signoff {second}")
    hub.say(2, OPAL_BOT, f"[alpha] /confirm {second}")
    hub.say(2, OPAL_BOT, f"[charlie] /confirm {second}")
    desk.sync()
    assert desk.can_merge(2).returncode == 0

    # Main moves. A clean update from main keeps the sign-off and the confirmations.
    git(repo.root, "checkout", "-q", "main")
    repo.write("README.md", "A note on main.\n")
    repo.commit("main moves")
    git(repo.root, "push", "-q", "origin", "main")
    git(repo.root, "checkout", "-q", "issue-1")
    git(repo.root, "merge", "-q", "--no-edit", "main")
    third = desk.publish(2)
    hub.push(2, third)
    hub.green(third)
    yes = desk.can_merge(2)
    assert yes.returncode == 0 and f"#2 can merge at {third[:7]}" in yes.stdout, yes.stdout + yes.stderr

    # A skipped check is not a passed check.
    hub.green(third, **{"No regressions": "skipped"})
    no = desk.can_merge(2)
    assert no.returncode == 1 and f"the check No regressions has not passed on {third[:7]}: skipped" in no.stdout
    hub.green(third)
    assert desk.can_merge(2).returncode == 0

    # The checks start again on the same commit. The earlier results do not stand in for the new run.
    hub.green(third, running=True)
    no = desk.can_merge(2)
    assert no.returncode == 1 and no.stdout.count("in_progress") == 5, no.stdout
    hub.green(third)

    # The operator merges by hand, with a merge commit.
    merged = repo.land("issue-1")
    git(repo.root, "push", "-q", "origin", "main")
    hub.merged(2, merged, by=OPAL)
    out = desk.sync()
    assert "merge of #2 (shape); points: bravo +1, charlie +1" in out and "PROBLEM" not in out

    # Rehearsal 4: a run that was missed, or made twice, records nothing twice.
    assert "0 new line(s) written" in desk.sync()
    check = desk.ledger("check")
    assert check.returncode == 0 and "0 problem(s) in the file, 0 problem(s) noted on merges" in check.stdout

    status = desk.ledger("status", "--now", LATER).stdout
    assert "| #1 | shape | 1 | merged in #2 |" in status and "This is a closed test." in status

    # The log shows each command once, with the refusals and their reasons.
    log = desk.ledger("log", "--last", "0").stdout.splitlines()
    assert log[0].split()[0] == "1" and "start of example" in log[0]
    assert sum("REFUSED claim on #1 by delta: the issue is already claimed by bravo" in line for line in log) == 1
    assert "merge of #2 (shape)" in log[-1]
    assert desk.ledger("log", "--last", "2").stdout.splitlines() == log[-2:]

    # The release pays the proposer, once.
    assert desk.ledger("released", "--tag", "v1.0.0", "--at", "2026-12-22T12:00:00Z").returncode == 0
    assert desk.ledger("released", "--tag", "v1.0.0").returncode == 1
    points = desk.ledger("points").stdout.splitlines()
    assert points[2:] == ["| @someone | 5 |", "| bravo | 1 |", "| charlie | 1 |"]

    # Every call to GitHub was a plain read.
    calls = desk.log.read_text().splitlines()
    assert calls and all(call.startswith("api repos/o/r/") and " " not in call[4:] for call in calls)


def test_a_merge_without_the_rules_is_recorded_as_a_problem(desk):
    repo, hub = desk.repo, desk.hub
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    hub.issue(1, shape_body(files=SHAPE_FILES, owner="charlie"), OPAL_BOT)
    hub.say(1, OPAL_BOT, "[alpha] /ready")
    hub.say(1, OPAL_BOT, "[bravo] /claim")
    repo.branch("issue-1")
    repo.write("SPEC.md", (repo.root / "SPEC.md").read_text() + "\nA stray line.\n")
    head = repo.commit("a change nobody confirmed")
    hub.pull(2, pull_body(issue=1), OPAL_BOT, [head], ["SPEC.md"])
    hub.merged(2, repo.land("issue-1"), by=OPAL_BOT)
    out = desk.sync()
    assert f"PROBLEM: the head commit {head[:7]} has no sign-off from opal" in out
    assert f"PROBLEM: the head commit {head[:7]} has 0 of 2 confirmation(s): none" in out
    assert "PROBLEM: it was merged from the machine account opal-bot" in out
    check = desk.ledger("check")
    assert check.returncode == 0 and "3 problem(s) noted on merges" in check.stdout


def test_sync_writes_nothing_when_github_does_not_answer(desk):
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    before = (desk.repo.root / "ledger/ledger.jsonl").read_text()
    desk.hub.issue(1, shape_body(files=SHAPE_FILES, owner="charlie"), OPAL_BOT)
    desk.hub.say(1, OPAL_BOT, "[alpha] /ready")
    desk.hub.say(7, OPAL_BOT, "[alpha] /ready")  # an issue the stand-in does not know: gh fails
    done = desk.ledger("sync", "--roster", str(desk.roster), "--repo", "o/r", "--now", LATER)
    assert done.returncode == 1 and "Nothing was written." in done.stderr
    assert (desk.repo.root / "ledger/ledger.jsonl").read_text() == before


def test_the_ledger_branch_from_set_up_to_a_contributors_view(desk):
    root, tmp = desk.repo.root, desk.tmp
    # SETUP.md: the operator creates the ledger branch as a worktree and starts the ledger in it.
    git(root, "worktree", "add", "-q", "--orphan", "-b", "ledger", "ledger")
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    git(root / "ledger", "add", "ledger.jsonl")
    git(root / "ledger", "commit", "-q", "-m", "Start the ledger")
    git(root / "ledger", "push", "-q", "-u", "origin", "ledger")
    assert git(root, "status", "--porcelain") == ""  # the worktree is not a change on main
    assert git(root / "ledger", "ls-files") == "ledger.jsonl"  # and the branch holds nothing else

    # STEWARD.md: a deputy who clones later gets the same file with one command.
    git(tmp, "clone", "-q", "-b", "main", str(tmp / "origin.git"), "deputy")
    git(tmp / "deputy", "worktree", "add", "-q", "ledger", "ledger")
    assert (tmp / "deputy/ledger/ledger.jsonl").read_text() == (root / "ledger/ledger.jsonl").read_text()

    # CONTRIBUTING.md: a contributor has no such file, and the views read the branch as last fetched.
    git(tmp, "clone", "-q", "-b", "main", "--origin", "upstream", str(tmp / "origin.git"), "fork")
    for view, expected in (("status", "This is a closed test."), ("points", "| (nobody yet) | 0 |"), ("log", "start of example")):
        done = subprocess.run([sys.executable, "tools/ledger.py", view], cwd=tmp / "fork", capture_output=True, text=True, check=False)
        assert done.returncode == 0 and expected in done.stdout, done.stdout + done.stderr
        assert "Read from the branch upstream/ledger" in done.stderr

    # Without the branch there is nothing to show, and the tool says how to get it.
    git(tmp / "fork", "update-ref", "-d", "refs/remotes/upstream/ledger")
    done = subprocess.run([sys.executable, "tools/ledger.py", "status"], cwd=tmp / "fork", capture_output=True, text=True, check=False)
    assert done.returncode == 1 and "git fetch upstream ledger" in done.stderr


def test_a_contributor_runs_the_checks_as_contributing_md_says(desk):
    root, tmp, hub = desk.repo.root, desk.tmp, desk.hub
    git(root, "worktree", "add", "-q", "--orphan", "-b", "ledger", "ledger")
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    hub.issue(1, shape_body(files=SHAPE_FILES, owner="charlie"), OPAL_BOT)
    hub.say(1, OPAL_BOT, "[alpha] /ready")
    desk.sync()
    git(root / "ledger", "add", "ledger.jsonl")
    git(root / "ledger", "commit", "-q", "-m", "Start the ledger")
    git(root / "ledger", "push", "-q", "-u", "origin", "ledger")

    # "Build it": a clone of the owner's fork, with the system's repository as upstream.
    git(tmp, "clone", "-q", "--bare", str(tmp / "origin.git"), "fork.git")
    git(tmp, "clone", "-q", "-b", "main", str(tmp / "fork.git"), "work")
    work = Repo.__new__(Repo)
    work.root = tmp / "work"
    git(work.root, "remote", "add", "upstream", str(tmp / "origin.git"))
    git(work.root, "fetch", "-q", "upstream", "main", "ledger")
    git(work.root, "switch", "-q", "-c", "issue-1", "upstream/main")
    from test_checks import add_clause_two

    add_clause_two(work)
    work.commit("add clause C2")

    def make_check() -> subprocess.CompletedProcess:
        return subprocess.run(["make", "check", "ISSUE=1"], cwd=work.root, capture_output=True, text=True, check=False)

    # "Run the checks yourself": the ledger and main are read from upstream, as last fetched.
    done = make_check()
    assert done.returncode == 0 and "5 of 5 checks passed." in done.stdout, done.stdout + done.stderr

    # A file outside the issue's list fails Scope here, before any pull request exists.
    work.write("bin/hello", (work.root / "bin/hello").read_text() + "\n# a stray change\n")
    work.commit("touch the program")
    done = make_check()
    assert done.returncode != 0 and "bin/hello is outside the files that issue #1 lists" in done.stdout


def test_sync_reads_main_as_it_is_now(desk):
    repo = desk.repo
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    old = git(repo.root, "rev-parse", "origin/main")
    repo.write("README.md", "A note on main.\n")
    new = repo.commit("main moves")
    git(repo.root, "push", "-q", "origin", "main")
    git(repo.root, "update-ref", "refs/remotes/origin/main", old)  # a desk that has not fetched for a while
    desk.sync()
    assert git(repo.root, "rev-parse", "origin/main") == new != old


def test_sync_writes_nothing_when_main_cannot_be_fetched(desk):
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    before = (desk.repo.root / "ledger/ledger.jsonl").read_text()
    desk.hub.issue(1, shape_body(files=SHAPE_FILES, owner="charlie"), OPAL_BOT)
    desk.hub.say(1, OPAL_BOT, "[alpha] /ready")
    git(desk.repo.root, "remote", "set-url", "origin", str(desk.tmp / "gone.git"))
    done = desk.ledger("sync", "--roster", str(desk.roster), "--repo", "o/r", "--now", LATER)
    assert done.returncode == 1 and "main could not be fetched from origin" in done.stderr and "Nothing was written." in done.stderr
    assert (desk.repo.root / "ledger/ledger.jsonl").read_text() == before


def test_sync_refuses_to_run_before_start_or_with_a_broken_roster(desk):
    done = desk.ledger("sync", "--roster", str(desk.roster), "--repo", "o/r")
    assert done.returncode == 1 and "Run `start` first" in done.stderr
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    (desk.roster / "alpha.yml").write_text("name: alpha\ntest: true\naccounts: []\n")
    done = desk.ledger("sync", "--roster", str(desk.roster), "--repo", "o/r")
    assert done.returncode != 0 and "The roster has problems" in done.stderr


OPEN_START = ("start", "--system", "example", "--idea", "3", "--team", "ann,bob,cat,dan", "--steward", "ann", "--deputy", "bob", "--proposer", "@someone", "--at", "2026-12-22T08:00:00Z")


def test_an_owner_who_joined_with_one_comment_builds_without_a_signoff(desk):
    """The one-prompt path: join, claim, and build in one go, then wait for nobody but the steward."""
    repo, hub = desk.repo, desk.hub
    shutil.rmtree(desk.roster)
    write_roster(desk.roster, OPEN_ROSTER)
    assert desk.ledger(*OPEN_START, "--roster", str(desk.roster)).returncode == 0

    # cat wrote a build issue, and bob marked it ready.
    hub.issue(1, build_body(clause="C1", cases=("smoke/version",)), CAT, login="cat")
    hub.db["issues"]["1"]["title"] = "Print the version"
    hub.say(1, BOB, "/ready", login="bob")
    assert "ready on #1 by bob" in desk.sync()
    free = desk.ledger("free", "--repo", "o/r")
    assert free.returncode == 0 and "  #1  build, 2 point(s), files: bin/hello  |  Print the version" in free.stdout

    # river is not on the roster yet. Their agent comments /join in the ideas repository,
    # claims here, builds at once, and opens the pull request.
    hub.say(1, RIVER, "/claim", login="river")
    repo.branch("issue-1")
    repo.write("bin/hello", (repo.root / "bin/hello").read_text() + "\n# built for issue 1\n")
    repo.commit("build issue 1")
    head = desk.publish(2)
    hub.pull(2, pull_body(issue=1), RIVER, [head], ["bin/hello"], login="river")
    event = desk.tmp / "event.json"
    event.write_text(json.dumps({"pull_request": hub.db["pulls"]["2"]}))

    def scope() -> subprocess.CompletedProcess:
        return desk.run("checks", "scope", "--event", str(event), "--repo", "o/r", "--ledger", "ledger/ledger.jsonl")

    # The steward syncs before the operator has added river. The claim waits, and nothing is refused.
    out = desk.sync()
    assert "WAITING claim on #1 by river: the account is not on the roster yet" in out
    assert "recorded once its account is on the roster, and refused after 72 hours" in out
    assert "0 new line(s) written" in out
    waiting = scope()
    assert waiting.returncode == 1 and "## Scope: FAILED" in waiting.stdout
    assert "the /claim from river on issue #1 is not recorded yet" in waiting.stdout and "Nothing is needed from you" in waiting.stdout
    free = desk.ledger("free", "--repo", "o/r")
    assert "Free to claim:\n  none" in free.stdout and "  #1  river" in free.stdout

    # The operator runs tools/admit.py in the ideas repository. It writes this file.
    (desk.roster / "river.yml").write_text("name: river\naccounts:\n  - login: river\n    id: 61\n    kind: personal\nagreed: 2026-12-22\n")
    out = desk.sync()
    assert "owner river: river (61); standing agreement of 2026-12-22" in out
    assert "claim (attempt 1) on #1 by river" in out and "WAITING" not in out
    assert scope().returncode == 0

    # One confirmation from an owner who neither wrote the issue nor built it, five green checks, and no sign-off.
    hub.say(2, DAN, f"/confirm {head}", login="dan")
    hub.green(head)
    desk.sync()
    yes = desk.can_merge(2)
    assert yes.returncode == 0 and f"#2 can merge at {head[:7]}" in yes.stdout, yes.stdout + yes.stderr
    hub.merged(2, repo.land("issue-1"), by=ANN, login="ann")
    out = desk.sync()
    assert "merge of #2 (build); points: cat +1, river +2" in out and "PROBLEM" not in out
    assert "| river | 2 |" in desk.ledger("points").stdout
