#!/usr/bin/env python3
"""Keep the ledger: one line for every decision in this system.

Usage:
  python3 tools/ledger.py start     --roster DIR --system NAME --idea N --team A,B,C,D --steward NAME
                                    [--deputy NAME] [--proposer NAME] [--closed-test]
  python3 tools/ledger.py sync      --roster DIR --repo OWNER/NAME [--dry-run]
  python3 tools/ledger.py status    [--now TIME]
  python3 tools/ledger.py free      --repo OWNER/NAME
  python3 tools/ledger.py log       [--last N]
  python3 tools/ledger.py can-merge --repo OWNER/NAME PULL
  python3 tools/ledger.py points
  python3 tools/ledger.py released  --tag TAG
  python3 tools/ledger.py check

Every command takes --ledger FILE. The default is ledger/ledger.jsonl, where
STEWARD.md keeps a checkout of the ledger branch. Where that file is absent,
`status`, `log`, and `points` read the ledger branch as it was last fetched.

`start` writes the first lines: the team, the steward, and the deputy.
`sync` reads the comments and merges on GitHub, in the order they happened,
  and writes one line for each command: accepted, or refused with the reason.
  A comment is recorded once, so running it twice changes nothing.
`status` lists the issues, the claims, and the open pull requests.
`free` lists the issues nobody has claimed, counting the claims that are
  posted and not recorded yet. An agent runs it before it claims.
`log` prints the latest lines, so anyone can see whether a command was
  accepted or refused, and why. --last 0 prints them all.
`can-merge` says whether a pull request meets every rule for a merge.
`points` rebuilds the points table from the ledger alone.
`released` records a release and the proposer's points.
`check` replays the file and reports any line that does not fit.

`sync`, `free`, and `can-merge` read from GitHub with the GitHub CLI and never
write to it. The steward reads what `sync` added, then commits and pushes the ledger.
The rules this implements are in RULES.md of the ideas repository, sections 6 to 14.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands
import common
import gh
import gitio

if TYPE_CHECKING:
    # The roster needs PyYAML. Only `start` and `sync` read it, so the checks
    # can use this module where PyYAML is not installed.
    import roster as roster_mod

DEFAULT_LEDGER = "ledger/ledger.jsonl"
LEDGER_REFS = ("upstream/ledger", "origin/ledger", "ledger")
FIVE_CHECKS = ("Scope", "Build", "Issue tests", "No regressions", "Size and format")
# The workflow each check comes from, and the event that starts it. GitHub takes
# scope.yml from the default branch, because pull_request_target starts it, so a
# pull request cannot change Scope. The other four run the pull request's own
# copy of checks.yml.
SCOPE_WORKFLOW = (".github/workflows/scope.yml", "pull_request_target")
CHECKS_WORKFLOW = (".github/workflows/checks.yml", "pull_request")
WORKFLOW_OF = {name: SCOPE_WORKFLOW if name == "Scope" else CHECKS_WORKFLOW for name in FIVE_CHECKS}
CONFIRMATIONS = {"build": 1, "shape": 2, "upkeep": 2, "revert": 2}
PROPOSER_POINTS = 5
TEAM_SIZE = 4
CLAIM_HOURS = 48
CLAIM_DAYS = 7
SYNC_MARGIN_SECONDS = 60
ROSTER_WAIT_HOURS = 72  # how long a command waits for its account to reach the roster
EVENT_OF = {
    "ready": "ready",
    "claim": "claim",
    "release": "handback",
    "lapse": "lapse",
    "signoff": "signoff",
    "confirm": "confirm",
    "object": "object",
    "uphold": "ruling",
    "dismiss": "ruling",
}
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")


class Refused(Exception):
    """A command that the rules do not allow. The message is the reason."""


# --- time ---------------------------------------------------------------------


def parse_time(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def stamp(when: dt.datetime) -> str:
    return when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the state the lines add up to ----------------------------------------------


@dataclass
class Issue:
    number: int
    spec: dict | None = None  # what the latest ready mark recorded
    author: dict | None = None  # who wrote the issue: owner, login, id
    rev: int = 0
    claim: dict | None = None  # the live claim: owner, accounts, attempt, at
    attempts: int = 0
    merged_pr: int | None = None


@dataclass
class Pull:
    number: int
    signoffs: list[dict] = field(default_factory=list)
    confirms: list[dict] = field(default_factory=list)
    objections: list[dict] = field(default_factory=list)
    merge: dict | None = None
    reverted_by: int | None = None


class State:
    """Everything the ledger says, rebuilt by reading its lines in order."""

    def __init__(self) -> None:
        self.lines: list[dict] = []
        self.system: str | None = None
        self.idea: int | None = None
        self.team: list[str] = []
        self.steward: str | None = None
        self.deputy: str | None = None
        self.operator: str | None = None
        self.proposer: str | None = None
        self.closed_test = False
        self.owners: dict[str, dict] = {}
        self.issues: dict[int, Issue] = {}
        self.pulls: dict[int, Pull] = {}
        self.seen: set[str] = set()
        self.points: dict[str, int] = {}
        self.merged_owners: set[str] = set()
        self.released: list[str] = []

    @classmethod
    def load(cls, path: str | pathlib.Path) -> State:
        state = cls()
        path = pathlib.Path(path)
        if path.exists():
            state.read(path.read_text(encoding="utf-8"))
        return state

    def read(self, text: str) -> None:
        for number, raw in enumerate(text.splitlines(), 1):
            if not raw.strip():
                continue
            try:
                line = json.loads(raw)
            except ValueError as exc:
                raise ValueError(f"line {number} of the ledger is not valid JSON") from exc
            if not isinstance(line, dict) or "event" not in line:
                raise ValueError(f"line {number} of the ledger names no event")
            self.lines.append(line)
            self.apply(line)

    def issue(self, number: int) -> Issue:
        return self.issues.setdefault(number, Issue(number))

    def pull(self, number: int) -> Pull:
        return self.pulls.setdefault(number, Pull(number))

    def add(self, line: dict) -> dict:
        """Number a new line, keep it, and apply it."""
        line = {"n": len(self.lines) + 1, **line}
        self.lines.append(line)
        self.apply(line)
        return line

    def apply(self, line: dict) -> None:
        if line.get("src"):
            self.seen.add(line["src"])
        if not line.get("ok", True):
            return
        event = line["event"]
        if event == "start":
            self.system = line.get("system")
            self.idea = line.get("idea")
            self.team = list(line.get("team", []))
            self.steward = line.get("steward")
            self.deputy = line.get("deputy")
            self.operator = line.get("operator")
            self.proposer = line.get("proposer")
            self.closed_test = bool(line.get("closed_test"))
        elif event == "owner":
            self.owners[line["name"].lower()] = owner_record(line["name"], line["accounts"], line.get("test"), line.get("agreed"))
        elif event == "ready":
            issue = self.issue(line["issue"])
            issue.spec, issue.author, issue.rev = line["spec"], line["author"], line["rev"]
        elif event == "claim":
            issue = self.issue(line["issue"])
            issue.attempts = line["attempt"]
            issue.claim = {k: line[k] for k in ("owner", "accounts", "attempt", "at")}
        elif event in ("handback", "lapse"):
            self.issue(line["issue"]).claim = None
        elif event == "signoff":
            self.pull(line["pr"]).signoffs.append({"commit": line["commit"], "owner": line["owner"]})
        elif event == "confirm":
            self.pull(line["pr"]).confirms.append({"commit": line["commit"], "owner": line["owner"]})
        elif event == "object":
            self.pull(line["pr"]).objections.append(
                {"id": line["src"], "owner": line["owner"], "reason": line["reason"], "state": "open", "head": None}
            )
        elif event == "ruling":
            for objection in self.pull(line["pr"]).objections:
                if objection["id"] == line["objection"]:
                    objection["state"] = "upheld" if line["upheld"] else "dismissed"
                    objection["head"] = line.get("head")
        elif event == "merge":
            pull = self.pull(line["pr"])
            pull.merge = line
            if line.get("issue"):
                issue = self.issue(line["issue"])
                issue.merged_pr, issue.claim = line["pr"], None
                if line.get("owner"):
                    self.merged_owners.add(line["owner"].lower())
            if line.get("reverts"):
                undone = self.pull(line["reverts"])
                undone.reverted_by = line["pr"]
                if undone.merge and undone.merge.get("issue"):
                    self.issue(undone.merge["issue"]).merged_pr = None
        elif event == "released":
            self.released.append(line["tag"])
        for name, change in line.get("points", {}).items():
            self.points[name] = self.points.get(name, 0) + change

    # questions the rules ask

    def same(self, one: str | None, other: str | None) -> bool:
        return bool(one) and bool(other) and one.lower() == other.lower()  # type: ignore[union-attr]

    def is_confirmer(self, owner: str) -> bool:
        """A member of the team, or an owner with merged work here. Never the operator."""
        if self.same(owner, self.operator):
            return False
        return any(self.same(owner, member) for member in self.team) or owner.lower() in self.merged_owners

    def is_steward(self, owner: str) -> bool:
        return self.same(owner, self.steward) or self.same(owner, self.deputy)

    def agreed(self, owner: str | None) -> str | None:
        """The day the owner made the standing agreement of rule 16, if they did."""
        return (self.owners.get((owner or "").lower()) or {}).get("agreed")

    def claim_of(self, owner: str) -> int | None:
        for issue in self.issues.values():
            if issue.claim and self.same(issue.claim["owner"], owner):
                return issue.number
        return None

    def steward_of_account(self, account_id: int) -> str | None:
        """The steward or the deputy, if the account is theirs.

        In a closed test only their own account counts, because the test
        owners share the machine account.
        """
        for name in (self.steward, self.deputy):
            record = self.owners.get((name or "").lower())
            for account in record["accounts"] if record else []:
                if account["id"] == account_id and (account["kind"] == "personal" or not self.closed_test):
                    return record["name"]  # type: ignore[index]
        return None


# --- what a decision needs to look up -------------------------------------------


@dataclass
class Context:
    roster: roster_mod.Roster
    repo: object  # gh.Repo, or a stand-in with the same methods
    paths: common.Paths | None = None
    main_file: object = None  # a function: path -> the file's text on main, or None
    covers: object = None  # a function: (commit read, head) -> True if the read still holds

    def on_main(self, path: str) -> str | None:
        return self.main_file(path) if self.main_file else None  # type: ignore[operator]

    def holds(self, commit: str, head: str) -> bool:
        if commit == head:
            return True
        return bool(self.covers(commit, head)) if self.covers else False  # type: ignore[operator]


@dataclass
class Speaker:
    owner: str
    test: bool
    account_kind: str | None  # personal or machine; None for a test owner


@dataclass
class Described:
    """A pull request, as the ledger understands it."""

    kind: str  # build, shape, upkeep, or revert
    owner: str  # the owner whose change it is
    issue: Issue | None = None
    reverts: int | None = None


def owner_record(name: str, accounts: list[dict], test: object, agreed: object) -> dict:
    """An owner as the ledger keeps it. The agreement is there only when the owner made one."""
    record = {"name": name, "accounts": accounts, "test": bool(test)}
    if agreed:
        record["agreed"] = str(agreed)
    return record


def snapshot(state: State, owner: roster_mod.Owner, at: str) -> None:
    """Copy an owner's roster entry into the ledger when it is new or has changed."""
    accounts = [{"id": a.id, "login": a.login, "kind": a.kind} for a in owner.accounts]
    record = owner_record(owner.name, accounts, owner.test, getattr(owner, "agreed", None))
    if state.owners.get(owner.name.lower()) != record:
        state.add({"at": at, "event": "owner", **record})


def speaker_of(state: State, ctx: Context, account_id: int, actor: str | None, at: str) -> Speaker:
    """The owner a comment speaks for."""
    if actor:
        if not state.closed_test:
            raise Refused("a command names a test owner only in a closed test")
        owner = ctx.roster.get(actor)
        if owner is None or not ctx.roster.test_owner_may_use(actor, account_id):
            raise Refused(f"it speaks for {actor}, which is not a test owner on that account")
        snapshot(state, owner, at)
        return Speaker(owner.name, True, None)
    owner = ctx.roster.real_owner_of(account_id)
    if owner is None:
        raise Refused("the account is not on the roster")
    snapshot(state, owner, at)
    kind = next(a.kind for a in owner.accounts if a.id == account_id)
    return Speaker(owner.name, False, kind)


def describe(state: State, pull: dict) -> Described:
    """Say what kind of change a pull request is and whose it is, or refuse."""
    number = pull["number"]
    text = common.parse_pull_text(pull.get("body"))
    if text.kind is None:
        raise Refused(text.problems[0] if text.problems else "the text names no issue")
    author = pull["user"]["id"]
    if text.kind == common.ISSUE_KIND:
        issue = state.issues.get(text.number or 0)
        if issue is None or issue.spec is None:
            raise Refused(f"issue #{text.number} is not marked ready in the ledger")
        if issue.merged_pr and issue.merged_pr != number:
            raise Refused(f"issue #{issue.number} was already merged in #{issue.merged_pr}")
        if issue.claim is None or author not in issue.claim["accounts"]:
            raise Refused(f"the pull request names no issue its owner has claimed: #{issue.number} is not claimed by its author")
        return Described(issue.spec["kind"], issue.claim["owner"], issue=issue)
    owner = state.steward_of_account(author)
    if owner is None:
        what = "an upkeep pull request" if text.kind == common.UPKEEP_KIND else "a revert"
        whose = "the operator's own account" if state.closed_test else "the steward or the deputy"
        raise Refused(f"{what} comes from {whose}")
    if text.kind == common.UPKEEP_KIND:
        return Described("upkeep", owner)
    undone = state.pulls.get(text.number or 0)
    if undone is None or undone.merge is None:
        raise Refused(f"#{text.number} is not a merged pull request in the ledger")
    if undone.reverted_by and undone.reverted_by != number:
        raise Refused(f"#{text.number} was already reverted by #{undone.reverted_by}")
    return Described("revert", owner, reverts=text.number)


def answerable(state: State, described: Described) -> str:
    """The owner who must sign a change off. In a closed test it is the operator."""
    if state.closed_test and state.operator:
        return state.operator
    return described.owner


def independence_problem(state: State, described: Described, owner: str) -> str | None:
    """Why this owner cannot confirm this change, or None if they can."""
    if state.same(owner, described.owner):
        return f"{owner} built this change" if described.issue else f"{owner} wrote this change"
    writer = (described.issue.author or {}).get("owner") if described.issue else None
    if described.kind == "build" and state.same(owner, writer):
        return f"{owner} wrote the issue"
    return None


def confirmers_of(state: State, ctx: Context, pull: dict, described: Described) -> list[str]:
    """The owners whose confirmation counts for the head commit, in lower case."""
    head = pull["head"]["sha"]
    return sorted(
        {
            c["owner"].lower()
            for c in state.pull(pull["number"]).confirms
            if ctx.holds(c["commit"], head)
            and state.is_confirmer(c["owner"])
            and independence_problem(state, described, c["owner"]) is None
        }
    )


def merge_problems(
    state: State,
    ctx: Context,
    pull: dict,
    described: Described,
    checks: dict[str, str] | None = None,
) -> list[str]:
    """Every rule a pull request does not yet meet for a merge. Empty means it can merge."""
    record = state.pull(pull["number"])
    head = pull["head"]["sha"]
    problems: list[str] = []

    # An owner answers for a change in one of two ways: a standing agreement made
    # when joining, or a sign-off of the commit itself.
    signer = answerable(state, described)
    signed = any(state.same(s["owner"], signer) and ctx.holds(s["commit"], head) for s in record.signoffs)
    if not signed and not state.agreed(signer):
        problems.append(f"the head commit {head[:7]} has no sign-off from {signer}")

    needed = CONFIRMATIONS[described.kind]
    confirmers = confirmers_of(state, ctx, pull, described)
    if len(confirmers) < needed:
        have = ", ".join(confirmers) if confirmers else "none"
        problems.append(f"the head commit {head[:7]} has {len(confirmers)} of {needed} confirmation(s): {have}")

    for objection in record.objections:
        if objection["state"] == "open":
            problems.append(f"an objection from {objection['owner']} waits for a ruling")
        elif objection["state"] == "upheld" and objection["head"] and ctx.holds(objection["head"], head):
            problems.append(f"an upheld objection from {objection['owner']} sent this commit back to its author")

    if checks is not None:
        for name in FIVE_CHECKS:
            result = checks.get(name)
            if result != "success":
                problems.append(f"the check {name} has not passed on {head[:7]}: {result or 'it did not run'}")
    return problems


def counted_runs(check_runs: list[dict], workflow_runs: list[dict]) -> dict[str, dict]:
    """For each of the five checks, the one run that counts for a commit.

    GitHub keeps every run it ever made for a commit, and other apps post
    checks there too. Three rules pick the run that counts:

    - A check counts only from its own workflow and event. A job that a pull
      request adds under the name Scope runs on pull_request, so it is left out.
    - Only the newest run of that workflow counts, finished or not. An old
      result never stands in for a run that is still going, or that waits for
      approval.
    - Within that run, the newest attempt at the job counts.

    Each answer holds `result` (`success`, or anything else), `at` (when it
    started), and `run` (the workflow run's number). A check that is absent
    from the answer did not run.

    GitHub can end a run before any job of it starts: a public repository
    without the policy of SETUP.md, step 6, ends every run of scope.yml so,
    with `startup_failure`. Such an answer also holds `unstarted`. GitHub does
    not run it again, so someone has to mend the cause, and the pull request
    then needs a new event.
    """
    found: dict[str, dict] = {}
    for name in FIVE_CHECKS:
        path, event = WORKFLOW_OF[name]
        mine = [w for w in workflow_runs if w.get("path") == path and w.get("event") == event]
        if not mine:
            continue
        newest = max(mine, key=lambda w: (w.get("run_started_at") or w.get("created_at") or "", w.get("id") or 0))
        started = newest.get("run_started_at") or newest.get("created_at")
        jobs = [
            c
            for c in check_runs
            if c.get("name") == name
            and (c.get("app") or {}).get("slug") == "github-actions"
            and (c.get("check_suite") or {}).get("id") == newest.get("check_suite_id")
        ]
        if jobs:
            latest = max(jobs, key=lambda c: c.get("id") or 0)
            result = latest.get("conclusion") or latest.get("status") or "pending"
            found[name] = {"result": result, "at": latest.get("started_at") or started, "run": newest.get("id")}
        elif newest.get("status") != "completed" or newest.get("conclusion") == "action_required":
            # The run has not started this job yet, or it waits for someone to approve it.
            result = newest.get("conclusion") or newest.get("status") or "pending"
            found[name] = {"result": result, "at": started, "run": newest.get("id")}
        elif newest.get("conclusion") != "success":
            # GitHub ended the run with no job for this check: it could not start the workflow.
            found[name] = {"result": newest.get("conclusion") or "failure", "at": started, "run": newest.get("id"), "unstarted": True}
    return found


def check_results(check_runs: list[dict], workflow_runs: list[dict]) -> dict[str, str]:
    """What each of the five checks says about one commit: `success`, or anything else.

    `counted_runs` picks the run that counts. A check that is absent from the
    answer did not run.
    """
    return {name: run["result"] for name, run in counted_runs(check_runs, workflow_runs).items()}


# --- commands in comments -------------------------------------------------------


@dataclass
class Comment:
    id: int
    body: str
    at: str  # when it took its present form: the time of its last edit
    account_id: int
    login: str
    number: int  # the issue or pull request it is on
    edited: bool = False


def _issue_only(ctx: Context, comment: Comment) -> dict:
    target = ctx.repo.issue(comment.number)  # type: ignore[attr-defined]
    if "pull_request" in target:
        raise Refused("this command belongs on an issue, not on a pull request")
    return target


def _pull_only(state: State, ctx: Context, comment: Comment) -> dict:
    target = ctx.repo.issue(comment.number)  # type: ignore[attr-defined]
    if "pull_request" not in target:
        raise Refused("this command belongs on a pull request, not on an issue")
    if state.pull(comment.number).merge:
        raise Refused("the pull request is already merged")
    return ctx.repo.pull(comment.number)  # type: ignore[attr-defined]


def _steward_only(state: State, who: Speaker) -> None:
    if who.test or not state.is_steward(who.owner) or who.account_kind != "personal":
        raise Refused("only the steward or the deputy does this, from their own account")


def _commit(ctx: Context, number: int, argument: str) -> str:
    words = argument.split()
    named = words[0].lower() if words else ""
    if not _COMMIT_RE.match(named):
        raise Refused("it names no commit: give at least the first seven characters of the commit you read")
    found = [sha for sha in ctx.repo.pull_commits(number) if sha.startswith(named)]  # type: ignore[attr-defined]
    if len(found) != 1:
        raise Refused(f"{named} is not a commit of this pull request")
    return found[0]


def _author(state: State, ctx: Context, issue: dict, spec: common.IssueSpec) -> dict:
    account, login = issue["user"]["id"], issue["user"]["login"]
    if spec.test_owner:
        if not state.closed_test or not ctx.roster.test_owner_may_use(spec.test_owner, account):
            raise Refused(f"the issue names the test owner {spec.test_owner}, which does not use the account that opened it")
        owner = ctx.roster.get(spec.test_owner).name  # type: ignore[union-attr]
    else:
        shared = any(o.test and any(a.id == account for a in o.accounts) for o in ctx.roster.owners.values())
        if state.closed_test and shared:
            raise Refused("the issue does not say which test owner wrote it")
        real = ctx.roster.real_owner_of(account)
        owner = real.name if real else None
    return {"owner": owner, "login": login, "id": account}


def _named_on_main(ctx: Context, spec: common.IssueSpec) -> list[str]:
    manifest_text, spec_text = ctx.on_main("manifest.json"), ctx.on_main("SPEC.md")
    if manifest_text is None or spec_text is None:
        return []
    try:
        manifest = common.Manifest.from_text(manifest_text)
    except ValueError:
        return []
    problems = [f"it names the case {c}, which the manifest on main does not list" for c in spec.cases if c not in manifest.cases]
    if spec.clause not in common.clauses(spec_text):
        problems.append(f"it names the clause {spec.clause}, which the spec on main does not have")
    return problems


def do_ready(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    issue = _issue_only(ctx, comment)
    if not state.is_confirmer(who.owner):
        raise Refused("only a confirmer marks an issue ready: a member of the team, or an owner with merged work here")
    record = state.issue(comment.number)
    if record.merged_pr:
        raise Refused(f"the issue was merged in #{record.merged_pr}")
    if issue.get("state") != "open":
        raise Refused("the issue is closed")
    spec = common.parse_issue(issue.get("body"), ctx.paths)
    if spec.problems:
        raise Refused("the issue is not complete: " + "; ".join(spec.problems))
    author = _author(state, ctx, issue, spec)
    if state.same(author["owner"], who.owner):
        raise Refused("an issue is marked ready by a confirmer other than its author")
    if comment.number in spec.depends:
        raise Refused("the issue depends on itself")
    waiting = [d for d in spec.depends if not state.issue(d).merged_pr]
    if spec.kind == common.BUILD_ISSUE and not waiting:
        problems = _named_on_main(ctx, spec)
        if problems:
            raise Refused("; ".join(problems))
    return {"issue": comment.number, "owner": who.owner, "spec": spec.record(), "author": author, "rev": record.rev + 1}


def do_claim(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    issue = _issue_only(ctx, comment)
    record = state.issue(comment.number)
    if record.spec is None:
        raise Refused("the issue is not marked ready")
    if record.merged_pr:
        raise Refused(f"the issue was merged in #{record.merged_pr}")
    if record.claim:
        raise Refused(f"the issue is already claimed by {record.claim['owner']}")
    if issue.get("state") != "open":
        raise Refused("the issue is closed")
    if common.parse_issue(issue.get("body"), ctx.paths).record() != record.spec:
        raise Refused("the issue changed after it was marked ready, and needs a fresh /ready")
    waiting = [f"#{d}" for d in record.spec["depends"] if not state.issue(d).merged_pr]
    if waiting:
        raise Refused(f"it depends on {', '.join(waiting)}, which has not merged")
    held = state.claim_of(who.owner)
    if held:
        raise Refused(f"{who.owner} already holds a claim, on #{held}")
    accounts = [a["id"] for a in state.owners[who.owner.lower()]["accounts"]]
    return {"issue": comment.number, "owner": who.owner, "accounts": accounts, "attempt": record.attempts + 1}


def do_release(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    _issue_only(ctx, comment)
    record = state.issue(comment.number)
    if record.claim is None or not state.same(record.claim["owner"], who.owner):
        raise Refused(f"{who.owner} holds no claim on this issue")
    return {"issue": comment.number, "owner": record.claim["owner"], "reason": command.argument}


def do_lapse(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    _issue_only(ctx, comment)
    _steward_only(state, who)
    record = state.issue(comment.number)
    if record.claim is None:
        raise Refused("the issue has no claim")
    return {"issue": comment.number, "owner": record.claim["owner"], "by": who.owner, "reason": command.argument}


def do_signoff(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    pull = _pull_only(state, ctx, comment)
    described = describe(state, pull)
    signer = answerable(state, described)
    if who.test or not state.same(who.owner, signer):
        raise Refused(f"the sign-off comes from {signer}, the owner who answers for this change")
    if who.account_kind != "personal":
        raise Refused("a sign-off comes from the owner's own account, never from a machine account")
    return {"pr": comment.number, "commit": _commit(ctx, comment.number, command.argument), "owner": who.owner}


def do_confirm(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    pull = _pull_only(state, ctx, comment)
    described = describe(state, pull)
    if not state.is_confirmer(who.owner):
        raise Refused("only a confirmer confirms: a member of the team, or an owner with merged work here")
    problem = independence_problem(state, described, who.owner)
    if problem:
        raise Refused(f"{problem}, so the confirmation has to come from another owner")
    commit = _commit(ctx, comment.number, command.argument)
    if any(state.same(c["owner"], who.owner) and c["commit"] == commit for c in state.pull(comment.number).confirms):
        raise Refused(f"{who.owner} already confirmed this commit")
    return {"pr": comment.number, "commit": commit, "owner": who.owner}


def do_object(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    pull = _pull_only(state, ctx, comment)
    describe(state, pull)
    if not state.is_confirmer(who.owner):
        raise Refused("only a confirmer objects: a member of the team, or an owner with merged work here")
    if not command.argument:
        raise Refused("an objection gives a reason")
    return {"pr": comment.number, "owner": who.owner, "reason": command.argument}


def do_ruling(state: State, ctx: Context, comment: Comment, command: commands.Command, who: Speaker) -> dict:
    pull = _pull_only(state, ctx, comment)
    described = describe(state, pull)
    _steward_only(state, who)
    waiting = [o for o in state.pull(comment.number).objections if o["state"] == "open"]
    if not waiting:
        raise Refused("there is no open objection on this pull request")
    objection = waiting[0]
    if not state.closed_test and (state.same(who.owner, described.owner) or state.same(who.owner, objection["owner"])):
        raise Refused(f"{who.owner} wrote the change or the objection, so the other of steward and deputy rules")
    if not command.argument:
        raise Refused("a ruling gives a reason")
    upheld = command.name == "uphold"
    line = {
        "pr": comment.number,
        "objection": objection["id"],
        "upheld": upheld,
        "reason": command.argument,
        "owner": who.owner,
        "head": pull["head"]["sha"],
    }
    if upheld:
        line["points"] = {objection["owner"]: 1}
    return line


HANDLERS = {
    "ready": do_ready,
    "claim": do_claim,
    "release": do_release,
    "lapse": do_lapse,
    "signoff": do_signoff,
    "confirm": do_confirm,
    "object": do_object,
    "uphold": do_ruling,
    "dismiss": do_ruling,
}


def record_comment(state: State, ctx: Context, comment: Comment) -> list[dict]:
    """Write the line for one comment, if it holds a command not yet recorded."""
    command = commands.parse(comment.body)
    source = f"comment:{comment.id}"
    if command is None or source in state.seen:
        return []
    before = len(state.lines)
    line: dict = {"at": comment.at, "event": EVENT_OF.get(command.name, command.name), "src": source}
    line.update({"on": comment.number, "account": comment.account_id, "login": comment.login})
    if comment.edited:
        line["edited"] = True
    who = None
    try:
        if command.name not in HANDLERS:
            raise Refused(f"/{command.name} is not a command in a system's repository")
        who = speaker_of(state, ctx, comment.account_id, command.actor, comment.at)
        line.update(ok=True, **HANDLERS[command.name](state, ctx, comment, command, who))
    except Refused as refusal:
        line.update(ok=False, why=str(refusal))
        if who:
            line["owner"] = who.owner
    state.add(line)
    return state.lines[before:]


# --- merges ---------------------------------------------------------------------


def record_merge(state: State, ctx: Context, pull: dict) -> list[dict]:
    """Write the line for one merged pull request, with its points and anything amiss."""
    source = f"merge:{pull['number']}"
    if source in state.seen:
        return []
    before = len(state.lines)
    merger = pull.get("merged_by") or {}
    line: dict = {
        "at": pull["merged_at"],
        "event": "merge",
        "src": source,
        "ok": True,
        "pr": pull["number"],
        "head": pull["head"]["sha"],
        "merge_commit": pull.get("merge_commit_sha"),
        "merged_by": {"login": merger.get("login"), "id": merger.get("id")},
    }
    problems: list[str] = []
    points: dict[str, int] = {}
    try:
        described = describe(state, pull)
    except Refused as refusal:
        line["kind"] = "unknown"
        problems.append(str(refusal))
    else:
        line.update(kind=described.kind, owner=described.owner)
        problems.extend(merge_problems(state, ctx, pull, described))
        if described.issue:
            issue = described.issue
            line["issue"] = issue.number
            points[described.owner] = issue.spec["points"]  # type: ignore[index]
            author = issue.author or {}
            writer = author.get("owner") or f"@{author.get('login')}"
            points[writer] = points.get(writer, 0) + 1
        if described.reverts:
            line["reverts"] = described.reverts
            undone = state.pull(described.reverts).merge or {}
            points = {name: -change for name, change in undone.get("points", {}).items()}
        merger_owner = ctx.roster.real_owner_of(merger.get("id") or 0)
        if merger_owner is None or not state.is_steward(merger_owner.name):
            problems.append(f"it was merged by {merger.get('login')}, who is neither the steward nor the deputy")
        elif any(a.id == merger["id"] and a.kind != "personal" for a in merger_owner.accounts):
            problems.append(f"it was merged from the machine account {merger.get('login')}: a merge is made by hand, from the steward's own account")
        elif not state.closed_test and state.same(merger_owner.name, described.owner):
            problems.append(f"{merger_owner.name} merged their own work")
    if points:
        line["points"] = points
    if problems:
        line["problems"] = problems
    state.add(line)
    return state.lines[before:]


# --- sync -----------------------------------------------------------------------


def waits_for_roster(ctx: Context, command: commands.Command, account_id: int, at: str, now: dt.datetime) -> bool:
    """True while a command's account may still reach the roster.

    An owner joins with one comment, and the operator adds them at the next
    visit. A command they post in between is left for a later run, for 72
    hours. After that it is recorded as refused, like any other.
    """
    if command.actor or command.name not in HANDLERS:
        return False
    if ctx.roster.real_owner_of(account_id) is not None or account_id in getattr(ctx.roster, "barred", {}):
        return False
    return at > stamp(now - dt.timedelta(hours=ROSTER_WAIT_HOURS))


def sync(state: State, ctx: Context, now: dt.datetime, waiting: list[Comment] | None = None) -> list[dict]:
    """Record every command and merge not yet in the ledger, in the order they happened.

    A command whose account is not on the roster yet is left out, and added to
    `waiting` when that list is given.
    """
    cutoff = stamp(now - dt.timedelta(seconds=SYNC_MARGIN_SECONDS))
    events: list[tuple[str, int, int, object]] = []
    for pull in ctx.repo.closed_pulls():  # type: ignore[attr-defined]
        if pull.get("merged_at") and f"merge:{pull['number']}" not in state.seen and pull["merged_at"] <= cutoff:
            events.append((pull["merged_at"], 0, pull["number"], None))
    for raw in ctx.repo.comments():  # type: ignore[attr-defined]
        at = raw.get("updated_at") or raw["created_at"]
        if f"comment:{raw['id']}" in state.seen or at > cutoff or commands.parse(raw.get("body")) is None:
            continue
        number = int(raw["issue_url"].rstrip("/").rsplit("/", 1)[1])
        comment = Comment(
            id=raw["id"],
            body=raw.get("body") or "",
            at=at,
            account_id=raw["user"]["id"],
            login=raw["user"]["login"],
            number=number,
            edited=at != raw["created_at"],
        )
        events.append((at, 1, raw["id"], comment))

    added: list[dict] = []
    for _, kind, number, comment in sorted(events, key=lambda e: e[:3]):
        if kind == 0:
            added.extend(record_merge(state, ctx, ctx.repo.pull(number)))  # type: ignore[attr-defined]
        elif waits_for_roster(ctx, commands.parse(comment.body), comment.account_id, comment.at, now):  # type: ignore[union-attr,arg-type]
            if waiting is not None:
                waiting.append(comment)  # type: ignore[arg-type]
        else:
            added.extend(record_comment(state, ctx, comment))  # type: ignore[arg-type]
    return added


def describe_line(line: dict) -> str:
    """One line of the ledger, as a sentence for the steward."""
    event, where = line["event"], f"#{line.get('issue') or line.get('pr') or line.get('on') or ''}"
    who = line.get("owner") or line.get("login") or ""
    if event == "owner":
        ids = ", ".join(f"{a['login']} ({a['id']})" for a in line["accounts"])
        return f"owner {line['name']}: {ids}" + (f"; standing agreement of {line['agreed']}" if line.get("agreed") else "")
    if event == "start":
        text = f"start of {line['system']}: team {', '.join(line['team'])}; steward {line['steward']}; deputy {line.get('deputy') or 'none'}"
        return text + ("; a closed test" if line.get("closed_test") else "")
    if event == "released":
        return f"released {line['tag']}"
    if not line.get("ok", True):
        return f"REFUSED {event} on {where} by {who}: {line['why']}"
    if event == "merge":
        text = f"merge of #{line['pr']} ({line['kind']})"
        if line.get("points"):
            text += "; points: " + ", ".join(f"{k} {v:+d}" for k, v in sorted(line["points"].items()))
        for problem in line.get("problems", []):
            text += f"\n    PROBLEM: {problem}"
        return text
    extra = ""
    if event in ("signoff", "confirm"):
        extra = f" of {line['commit'][:7]}"
    elif event == "ruling":
        extra = " upheld" if line["upheld"] else " set aside"
    elif event == "claim":
        extra = f" (attempt {line['attempt']})"
    return f"{event}{extra} on {where} by {who}"


# --- views ----------------------------------------------------------------------


def status_text(state: State, now: dt.datetime) -> str:
    out = [f"# {state.system or 'No system'}", ""]
    out.append(f"Team: {', '.join(state.team) or 'none'}. Steward: {state.steward}. Deputy: {state.deputy or 'none'}.")
    if state.closed_test:
        out.append("This is a closed test.")
    out += ["", "## Issues", "", "| Issue | Kind | Points | State |", "| --- | --- | --- | --- |"]
    for number in sorted(state.issues):
        issue = state.issues[number]
        if issue.spec is None:
            continue
        if issue.merged_pr:
            where = f"merged in #{issue.merged_pr}"
        elif issue.claim:
            hours = (now - parse_time(issue.claim["at"])).total_seconds() / 3600
            where = f"claimed by {issue.claim['owner']} {hours:.0f} h ago (attempt {issue.claim['attempt']})"
        else:
            waiting = [f"#{d}" for d in issue.spec["depends"] if not state.issue(d).merged_pr]
            where = f"ready, waits for {', '.join(waiting)}" if waiting else "ready"
            if issue.attempts:
                where += f", claimed {issue.attempts} time(s) before"
        out.append(f"| #{number} | {issue.spec['kind']} | {issue.spec['points']} | {where} |")
    open_pulls = [p for p in state.pulls.values() if p.merge is None and (p.signoffs or p.confirms or p.objections)]
    if open_pulls:
        out += ["", "## Pull requests not merged", ""]
        for pull in sorted(open_pulls, key=lambda p: p.number):
            signed = ", ".join(f"{s['owner']} {s['commit'][:7]}" for s in pull.signoffs)
            confirmed = ", ".join(f"{c['owner']} {c['commit'][:7]}" for c in pull.confirms) or "none"
            waiting = sum(1 for o in pull.objections if o["state"] == "open")
            # A sign-off is listed only where one was given: most owners agree once, when joining.
            parts = ([f"signed off by {signed}"] if signed else []) + [f"confirmed by {confirmed}", f"{waiting} open objection(s)"]
            out.append(f"- #{pull.number}: " + "; ".join(parts))
    out += ["", f"A claim lasts {CLAIM_HOURS} hours, each push renews it, and it ends after {CLAIM_DAYS} days at the latest."]
    out.append("The clock stops while the pull request waits on someone else. Comment /lapse on the issue when a claim has ended.")
    return "\n".join(out) + "\n"


def posted_claims(state: State, repo: object) -> dict[int, list[str]]:
    """The /claim comments the ledger has not recorded yet: issue -> who posted them, earliest first."""
    posted: dict[int, list[str]] = {}
    for raw in repo.comments():  # type: ignore[attr-defined]
        command = commands.parse(raw.get("body"))
        if command is None or command.name != "claim" or f"comment:{raw['id']}" in state.seen:
            continue
        number = int(raw["issue_url"].rstrip("/").rsplit("/", 1)[1])
        posted.setdefault(number, []).append(command.actor or raw["user"]["login"])
    return posted


def free_text(state: State, ctx: Context) -> str:
    """The issues that can be claimed now, as the ledger and the comments since it stand."""
    posted = posted_claims(state, ctx.repo)
    free: list[str] = []
    taken: list[str] = []
    stale: list[str] = []
    for number in sorted(state.issues):
        record = state.issues[number]
        if record.spec is None or record.merged_pr or record.claim:
            continue
        if any(not (state.issues.get(d) and state.issues[d].merged_pr) for d in record.spec["depends"]):
            continue
        if number in posted:
            taken.append(f"  #{number}  {', then '.join(posted[number])}")
            continue
        live = ctx.repo.issue(number)  # type: ignore[attr-defined]
        if live.get("state") != "open":
            continue
        if common.parse_issue(live.get("body"), ctx.paths).record() != record.spec:
            stale.append(f"  #{number}  it changed after it was marked ready, and needs a fresh /ready")
            continue
        title = " ".join(str(live.get("title") or "").split())
        files = ", ".join(record.spec["files"])
        free.append(f"  #{number}  {record.spec['kind']}, {record.spec['points']} point(s), files: {files}  |  {title}")
    out = ["Free to claim:"] + (free or ["  none"])
    if taken:
        out += ["Claimed in a comment that is not recorded yet. The earliest name wins:"] + taken
    if stale:
        out += ["Not free:"] + stale
    out.append("An owner holds one claim at a time. `status` shows the claims that are recorded.")
    return "\n".join(out) + "\n"


def log_text(state: State, last: int) -> str:
    """The latest lines of the ledger, one sentence each, refusals included."""
    lines = state.lines[-last:] if last > 0 else state.lines
    return "".join(f"{line.get('n', '?'):>5}  {line.get('at', '')}  {describe_line(line)}\n" for line in lines)


def points_text(state: State) -> str:
    out = ["| Owner | Points |", "| --- | --- |"]
    for name, total in sorted(state.points.items(), key=lambda item: (-item[1], item[0].lower())):
        out.append(f"| {name} | {total} |")
    if len(out) == 2:
        out.append("| (nobody yet) | 0 |")
    return "\n".join(out) + "\n"


def check_text(path: pathlib.Path) -> tuple[str, bool]:
    """Replay the ledger and report every line that does not fit."""
    problems: list[str] = []
    try:
        state = State.load(path)
    except ValueError as exc:
        return f"{exc}\n", False
    for position, line in enumerate(state.lines, 1):
        if line.get("n") != position:
            problems.append(f"line {position} carries the number {line.get('n')}")
        if "at" not in line:
            problems.append(f"line {position} has no time")
    sources = [line["src"] for line in state.lines if line.get("src")]
    for source in sorted({s for s in sources if sources.count(s) > 1}):
        problems.append(f"{source} is recorded more than once")
    if state.lines and state.lines[0].get("event") != "start":
        problems.append("the first line is not the start of the system")
    flagged = sum(len(line.get("problems", [])) for line in state.lines)
    text = "".join(f"{p}\n" for p in problems)
    text += f"{len(state.lines)} line(s), {len(problems)} problem(s) in the file, {flagged} problem(s) noted on merges\n"
    return text, not problems


# --- command line ---------------------------------------------------------------


def _write(path: pathlib.Path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def _roster(directory: str) -> roster_mod.Roster:
    try:
        import roster as roster_mod
    except ImportError as exc:
        raise SystemExit(f"Reading the roster needs PyYAML: {exc}") from exc
    roster, errors = roster_mod.load(directory)
    if errors:
        raise SystemExit("The roster has problems. Fix them first:\n" + "\n".join(f"  {e}" for e in errors))
    return roster


def _context(roster: roster_mod.Roster | None, repo_name: str) -> Context:
    def main_file(path: str) -> str | None:
        try:
            return gitio.show("origin/main", path)
        except gitio.GitError:
            return None

    def covers(commit: str, head: str) -> bool:
        try:
            return gitio.is_clean_update(commit, head, "origin/main")
        except gitio.GitError:
            return False

    try:
        paths = common.Paths.load(".")
    except (OSError, ValueError):
        paths = None
    return Context(roster, gh.Repo(repo_name), paths, main_file, covers)  # type: ignore[arg-type]


def cmd_start(args: argparse.Namespace) -> int:
    path = pathlib.Path(args.ledger)
    if path.exists() and path.read_text(encoding="utf-8").strip():
        print(f"{path} already has lines. A system starts once.", file=sys.stderr)
        return 1
    roster = _roster(args.roster)
    team = [name.strip() for name in args.team.split(",") if name.strip()]
    problems = []
    named = {n for n in [*team, args.steward, args.deputy, args.proposer] if n}
    for name in sorted(named):
        if roster.get(name) is None and not (name == args.proposer and name.startswith("@")):
            problems.append(f"{name} is not on the roster")
    operator = next((o.name for o in roster.owners.values() if o.operator), None)
    if len({t.lower() for t in team}) < TEAM_SIZE:
        problems.append(f"a team has at least {TEAM_SIZE} owners")
    if args.closed_test:
        if operator is None or args.steward.lower() != operator.lower():
            problems.append("in a closed test the operator is the steward")
        if args.deputy:
            problems.append("a closed test names no deputy")
        for name in team:
            owner = roster.get(name)
            if owner and not owner.test:
                problems.append(f"{name} is not a test owner")
    else:
        for role, name in (("steward", args.steward), ("deputy", args.deputy)):
            if name is None:
                problems.append("the team names a steward and a deputy")
            elif name.lower() not in {t.lower() for t in team}:
                problems.append(f"the {role} comes from the team")
        if args.deputy and args.steward.lower() == args.deputy.lower():
            problems.append("the steward and the deputy are two people")
        for name in team:
            owner = roster.get(name)
            if owner and (owner.test or owner.operator):
                problems.append(f"{name} cannot be on a team: test owners and the operator do not back ideas")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    def proper(name: str | None) -> str | None:
        owner = roster.get(name) if name else None
        return owner.name if owner else name

    at = args.at or stamp(dt.datetime.now(dt.timezone.utc))
    state = State()
    state.add(
        {
            "at": at,
            "event": "start",
            "system": args.system,
            "idea": args.idea,
            "team": [proper(t) for t in team],
            "steward": proper(args.steward),
            "deputy": proper(args.deputy),
            "operator": operator,
            "proposer": proper(args.proposer),
            "closed_test": bool(args.closed_test),
        }
    )
    for name in dict.fromkeys([*team, args.steward, args.deputy]):
        if name:
            snapshot(state, roster.get(name), at)  # type: ignore[arg-type]
    _write(path, state.lines)
    for line in state.lines:
        print(describe_line(line))
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    path = pathlib.Path(args.ledger)
    state = State.load(path)
    if state.system is None:
        print("The ledger has no start line. Run `start` first.", file=sys.stderr)
        return 1
    ctx = _context(_roster(args.roster), args.repo)
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    try:
        # A ready mark and a merge are judged against main as it is now.
        gitio.run(["fetch", "--quiet", "origin", "main"])
    except gitio.GitError as exc:
        print(f"{exc}\nmain could not be fetched from origin.\nNothing was written.", file=sys.stderr)
        return 1
    waiting: list[Comment] = []
    try:
        added = sync(state, ctx, now, waiting)
    except gh.GitHubError as exc:
        print(f"{exc}\nNothing was written.", file=sys.stderr)
        return 1
    for line in added:
        print(describe_line(line))
    for comment in waiting:
        name = commands.parse(comment.body).name  # type: ignore[union-attr]
        print(f"WAITING {name} on #{comment.number} by {comment.login}: the account is not on the roster yet")
    if waiting:
        print(f"A waiting command is recorded once its account is on the roster, and refused after {ROSTER_WAIT_HOURS} hours.")
    if args.dry_run:
        print(f"{len(added)} new line(s), not written.")
    else:
        _write(path, added)
        print(f"{len(added)} new line(s) written to {path}.")
    return 0


def _view(path: str) -> State:
    """The ledger for a view: the file if it is here, else the ledger branch as last fetched."""
    if pathlib.Path(path).exists():
        return State.load(path)
    ref = next((r for r in LEDGER_REFS if gitio.rev_parse(r)), None)
    text = gitio.show(ref, "ledger.jsonl") if ref else None
    if text is None:
        raise SystemExit(f"{path} is not here, and no ledger branch is fetched. Run: git fetch upstream ledger")
    state = State()
    state.read(text)
    print(f"Read from the branch {ref}, as last fetched.", file=sys.stderr)
    return state


def cmd_status(args: argparse.Namespace) -> int:
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    sys.stdout.write(status_text(_view(args.ledger), now))
    return 0


def cmd_free(args: argparse.Namespace) -> int:
    state = _view(args.ledger)
    try:
        sys.stdout.write(free_text(state, _context(None, args.repo)))
    except gh.GitHubError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def cmd_points(args: argparse.Namespace) -> int:
    sys.stdout.write(points_text(_view(args.ledger)))
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    sys.stdout.write(log_text(_view(args.ledger), args.last))
    return 0


def cmd_can_merge(args: argparse.Namespace) -> int:
    state = State.load(args.ledger)
    repo = gh.Repo(args.repo)
    ctx = _context(None, args.repo)  # deciding a merge needs no roster: the ledger names every owner
    try:
        pull = repo.pull(args.pull)
        fetched = gitio.run(["fetch", "--quiet", "origin", "main", f"pull/{args.pull}/head"], ok=(0, 1, 128))
        runs = repo.check_runs(pull["head"]["sha"])
        workflows = repo.workflow_runs(pull["head"]["sha"])
    except gh.GitHubError as exc:
        print(exc, file=sys.stderr)
        return 1
    if fetched.returncode != 0:
        print(
            "main and the pull request could not be fetched from origin, so only a sign-off\n"
            "or a confirmation of the head commit itself can be counted.",
            file=sys.stderr,
        )
    checks = check_results(runs, workflows)
    problems: list[str] = []
    if pull.get("merged"):
        problems.append("it is already merged")
    elif pull.get("state") != "open":
        problems.append("it is closed")
    try:
        described = describe(state, pull)
    except Refused as refusal:
        problems.append(str(refusal))
    else:
        problems.extend(merge_problems(state, ctx, pull, described, checks))
        if not state.closed_test and state.same(described.owner, state.steward):
            print(f"This is the steward's own change, so the deputy ({state.deputy}) merges it.")
    head = pull["head"]["sha"]
    if problems:
        print(f"#{args.pull} cannot merge yet at {head[:7]}:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"#{args.pull} can merge at {head[:7]}. Merge that commit and no other:")
    print(f"  gh pr merge {args.pull} --repo {args.repo} --merge --match-head-commit {head}")
    return 0


def cmd_released(args: argparse.Namespace) -> int:
    path = pathlib.Path(args.ledger)
    state = State.load(path)
    if args.tag in state.released:
        print(f"{args.tag} is already recorded.", file=sys.stderr)
        return 1
    line: dict = {"at": args.at or stamp(dt.datetime.now(dt.timezone.utc)), "event": "released", "ok": True, "tag": args.tag}
    if state.proposer and not state.released:
        line["points"] = {state.proposer: PROPOSER_POINTS}
    added = state.add(line)
    _write(path, [added])
    print(describe_line(added))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    text, fine = check_text(pathlib.Path(args.ledger))
    sys.stdout.write(text)
    return 0 if fine else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Keep the ledger of a system.")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, function: object) -> argparse.ArgumentParser:
        child = sub.add_parser(name)
        child.add_argument("--ledger", default=DEFAULT_LEDGER)
        child.set_defaults(function=function)
        return child

    start = add("start", cmd_start)
    start.add_argument("--roster", required=True)
    start.add_argument("--system", required=True)
    start.add_argument("--idea", type=int, required=True)
    start.add_argument("--team", required=True)
    start.add_argument("--steward", required=True)
    start.add_argument("--deputy")
    start.add_argument("--proposer")
    start.add_argument("--closed-test", action="store_true")
    start.add_argument("--at")

    syncer = add("sync", cmd_sync)
    syncer.add_argument("--roster", required=True)
    syncer.add_argument("--repo", required=True)
    syncer.add_argument("--dry-run", action="store_true")
    syncer.add_argument("--now")

    add("status", cmd_status).add_argument("--now")
    add("free", cmd_free).add_argument("--repo", required=True)
    add("points", cmd_points)
    add("log", cmd_log).add_argument("--last", type=int, default=20)
    add("check", cmd_check)

    can = add("can-merge", cmd_can_merge)
    can.add_argument("--repo", required=True)
    can.add_argument("pull", type=int)

    released = add("released", cmd_released)
    released.add_argument("--tag", required=True)
    released.add_argument("--at")

    args = parser.parse_args(argv[1:])
    return args.function(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
