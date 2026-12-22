"""What the tests share: a roster, a stand-in for GitHub, and a small world to act in."""
from __future__ import annotations

import datetime as dt
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
STARTER = pathlib.Path(__file__).resolve().parent / "starter"  # the files a system starts with, and then changes
sys.path.insert(0, str(ROOT / "tools"))

import common
import ledger
import roster as roster_mod

# account IDs
ANN, ANN_BOT, BOB, CAT, DAN, EVE, OPAL, OPAL_BOT, STRANGER = 11, 12, 21, 31, 41, 51, 91, 92, 77
RIVER, MALLORY = 61, 62  # two accounts that are not on the roster when a test starts

OPEN_ROSTER = {
    "ann": "name: ann\naccounts:\n  - {login: ann, id: 11, kind: personal}\n  - {login: ann-bot, id: 12, kind: machine}\n",
    "bob": "name: bob\naccounts:\n  - {login: bob, id: 21, kind: personal}\n",
    "cat": "name: cat\naccounts:\n  - {login: cat, id: 31, kind: personal}\n",
    "dan": "name: dan\naccounts:\n  - {login: dan, id: 41, kind: personal}\n",
    "eve": "name: eve\naccounts:\n  - {login: eve, id: 51, kind: personal}\n",
    "opal": "name: opal\noperator: true\naccounts:\n  - {login: opal, id: 91, kind: personal}\n",
}
TEST_OWNER = "name: {name}\ntest: true\naccounts:\n  - {{login: opal-bot, id: 92, kind: machine}}\n"
CLOSED_ROSTER = {
    "opal": "name: opal\noperator: true\naccounts:\n  - {login: opal, id: 91, kind: personal}\n  - {login: opal-bot, id: 92, kind: machine}\n",
    **{name: TEST_OWNER.format(name=name) for name in ("alpha", "bravo", "charlie", "delta", "echo")},
}

SPEC_ON_MAIN = "# Specification\n\n## Clauses\n\n### C1: The version\n\nIt prints the version.\n\n### C2: Unknown arguments\n\nIt refuses them.\n"
MANIFEST_ON_MAIN = '{"suite": null, "cases": {"smoke/version": "C1", "usage/unknown": "C2"}, "excluded": {}}'


def lay_out(root: pathlib.Path, *names: str) -> None:
    """Copy these parts of this repository into `root`, around the project that every system starts with.

    A system's own spec, cases, program, and commands move on, so no test leans on them.
    """
    for name in names:
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        else:
            shutil.copy(ROOT / name, root / name)
    shutil.copytree(STARTER, root, dirs_exist_ok=True)


def write_roster(directory: pathlib.Path, entries: dict[str, str]) -> pathlib.Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in entries.items():
        (directory / f"{name}.yml").write_text(text, encoding="utf-8")
    return directory


def build_body(clause="C2", cases=("usage/unknown",), files=("bin/hello",), depends="", points=2, owner="") -> str:
    return (
        f"### Clause\n\n{clause}\n\n"
        "### Cases it must turn green\n\n" + "\n".join(cases) + "\n\n"
        "### Files it may change\n\n" + "\n".join(files) + "\n\n"
        f"### Depends on\n\n{depends or '_No response_'}\n\n"
        f"### Points\n\n{points}\n\n"
        "### Notes\n\n_No response_\n\n"
        f"### Test owner\n\n{owner or '_No response_'}\n"
    )


def shape_body(adds="Clause C2 and its cases.", files=("SPEC.md", "manifest.json", "cases/usage/*"), depends="", points=1, owner="") -> str:
    return (
        f"### What it adds\n\n{adds}\n\n"
        "### Files it may change\n\n" + "\n".join(files) + "\n\n"
        f"### Depends on\n\n{depends or '_No response_'}\n\n"
        f"### Points\n\n{points}\n\n"
        "### Notes\n\n_No response_\n\n"
        f"### Test owner\n\n{owner or '_No response_'}\n"
    )


def pull_body(issue=None, upkeep="", reverts=None, agent="some-agent", model="some-model") -> str:
    return (
        f"Issue: #{issue or ''}\nUpkeep: {upkeep}\nReverts: #{reverts or ''}\n"
        f"Agent: {agent}\nModel: {model}\n\n## What changed\n\nThings.\n"
    )


class FakeRepo:
    """Answers what gh.Repo answers, from what the test put in."""

    def __init__(self) -> None:
        self.issues: dict[int, dict] = {}
        self.pulls: dict[int, dict] = {}
        self.commits: dict[int, list[str]] = {}
        self.files: dict[int, list[dict]] = {}
        self.runs: dict[str, list[dict]] = {}
        self.workflows: dict[str, list[dict]] = {}
        self.comment_list: list[dict] = []

    def issue(self, number: int) -> dict:
        return self.issues[number]

    def pull(self, number: int) -> dict:
        return self.pulls[number]

    def pull_commits(self, number: int) -> list[str]:
        return self.commits[number]

    def pull_files(self, number: int) -> list[dict]:
        return self.files.get(number, [])

    def check_runs(self, sha: str) -> list[dict]:
        return self.runs.get(sha, [])

    def workflow_runs(self, sha: str) -> list[dict]:
        return self.workflows.get(sha, [])

    def comments(self) -> list[dict]:
        return list(self.comment_list)

    def issue_comments(self, number: int) -> list[dict]:
        return [c for c in self.comment_list if c["issue_url"].endswith(f"/issues/{number}")]

    def closed_pulls(self) -> list[dict]:
        return [p for p in self.pulls.values() if p["state"] == "closed"]

    def open_issues(self) -> list[dict]:
        return [i for _, i in sorted(self.issues.items()) if i["state"] == "open"]


def sha(seed: str) -> str:
    """A made-up commit ID that is easy to read in a failing test."""
    return (seed * 40)[:40]


class World:
    """A system with a ledger, a roster, and a stand-in for GitHub."""

    def __init__(self, tmp_path: pathlib.Path, closed: bool = False) -> None:
        self.closed = closed
        self.roster_dir = write_roster(tmp_path / "roster", CLOSED_ROSTER if closed else OPEN_ROSTER)
        self.roster, errors = roster_mod.load(self.roster_dir)
        assert not errors, errors
        self.repo = FakeRepo()
        self.on_main = {"manifest.json": MANIFEST_ON_MAIN, "SPEC.md": SPEC_ON_MAIN}
        self.clean_updates: set[tuple[str, str]] = set()
        self.ctx = ledger.Context(
            self.roster,
            self.repo,
            common.Paths.load(ROOT),
            self.on_main.get,
            lambda commit, head: (commit, head) in self.clean_updates,
        )
        self.state = ledger.State()
        self._minute = 0
        self._id = 1000
        self.start()

    def now(self) -> str:
        self._minute += 1
        return ledger.stamp(dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=self._minute))

    def start(self) -> None:
        team = ["alpha", "bravo", "charlie", "delta"] if self.closed else ["ann", "bob", "cat", "dan"]
        at = self.now()
        self.state.add(
            {
                "at": at,
                "event": "start",
                "system": "example",
                "idea": 3,
                "team": team,
                "steward": "opal" if self.closed else "ann",
                "deputy": None if self.closed else "bob",
                "operator": "opal",
                "proposer": "@someone",
                "closed_test": self.closed,
            }
        )
        for name in [*team, "opal"] if self.closed else team:
            ledger.snapshot(self.state, self.roster.get(name), at)

    def enrol(self, name: str, account: int, agreed: str | None = None, barred: bool = False) -> None:
        """Write a roster file, as the operator does for an owner who joined, and read the roster again."""
        text = f"name: {name}\naccounts:\n  - {{login: {name}, id: {account}, kind: personal}}\n"
        text += (f"agreed: {agreed}\n" if agreed else "") + ("barred: true\n" if barred else "")
        (self.roster_dir / f"{name}.yml").write_text(text, encoding="utf-8")
        self.roster, errors = roster_mod.load(self.roster_dir)
        assert not errors, errors
        self.ctx.roster = self.roster

    # things that exist on GitHub

    def issue(self, number: int, body: str, account: int, login: str = "someone", state: str = "open") -> None:
        self.repo.issues[number] = {"number": number, "state": state, "body": body, "user": {"id": account, "login": login}}

    def pull(self, number: int, body: str, account: int, commits: list[str], login: str = "someone") -> None:
        self.repo.issues[number] = {"number": number, "state": "open", "pull_request": {}, "user": {"id": account, "login": login}}
        self.repo.pulls[number] = {
            "number": number,
            "state": "open",
            "body": body,
            "user": {"id": account, "login": login},
            "head": {"sha": commits[-1]},
            "merged": False,
            "merged_at": None,
            "merge_commit_sha": None,
            "merged_by": None,
            "changed_files": 1,
        }
        self.repo.commits[number] = list(commits)

    def push(self, number: int, commit: str) -> None:
        self.repo.commits[number].append(commit)
        self.repo.pulls[number]["head"] = {"sha": commit}

    # things that happen

    def say(self, number: int, account: int, body: str, at: str | None = None, login: str = "someone") -> dict:
        """Post a comment and record it at once. Returns the line it produced."""
        raw = self.post(number, account, body, at, login=login)
        comment = ledger.Comment(raw["id"], body, raw["created_at"], account, login, number)
        lines = ledger.record_comment(self.state, self.ctx, comment)
        assert lines, f"{body!r} held no command"
        return lines[-1]

    def post(self, number: int, account: int, body: str, at: str | None = None, edited_at: str | None = None, login: str = "someone") -> dict:
        """Post a comment without recording it, for the tests of sync."""
        self._id += 1
        created = at or self.now()
        raw = {
            "id": self._id,
            "body": body,
            "created_at": created,
            "updated_at": edited_at or created,
            "user": {"id": account, "login": login},
            "issue_url": f"https://api.github.com/repos/o/r/issues/{number}",
        }
        self.repo.comment_list.append(raw)
        return raw

    def close_merged(self, number: int, by: int, at: str | None = None, login: str = "someone") -> None:
        pull = self.repo.pulls[number]
        pull.update(state="closed", merged=True, merged_at=at or self.now(), merge_commit_sha=sha("m"), merged_by={"id": by, "login": login})

    def merge(self, number: int, by: int, at: str | None = None) -> dict:
        """Merge a pull request and record the merge at once."""
        self.close_merged(number, by, at)
        return ledger.record_merge(self.state, self.ctx, self.repo.pulls[number])[-1]


@pytest.fixture
def world(tmp_path: pathlib.Path) -> World:
    return World(tmp_path)


@pytest.fixture
def closed(tmp_path: pathlib.Path) -> World:
    return World(tmp_path, closed=True)


def git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"
    return done.stdout.strip()
