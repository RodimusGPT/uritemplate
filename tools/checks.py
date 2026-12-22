#!/usr/bin/env python3
"""Run the five checks.

Usage:
  python3 tools/checks.py all            --issue N | --upkeep | --reverts N
  python3 tools/checks.py scope          --issue N | --upkeep | --reverts N
  python3 tools/checks.py scope          --event FILE --repo OWNER/NAME
  python3 tools/checks.py build
  python3 tools/checks.py issue-tests    --issue N | --upkeep | --reverts N | --event FILE
  python3 tools/checks.py no-regressions --issue N | --upkeep | --reverts N | --event FILE
  python3 tools/checks.py size-format
  python3 tools/checks.py record

Options: --base REV      the commit of main to compare with
         --ledger FILE   the ledger file, instead of the ledger branch

The five checks are Scope, Build, Issue tests, No regressions, and Size and
format. CONTRIBUTING.md says what each one fails on. `all` runs the five on
your own machine for the issue you name, as far as they can run without
GitHub. `record` runs on main after a merge and prints which cases pass.

On your machine, --issue, --upkeep, and --reverts say what the change is.
On GitHub, --event names the file that describes the pull request.
A check exits 0 when it passes and 1 when it fails.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands
import common
import gh
import gitio
import ledger

NAMES = {
    "scope": "Scope",
    "build": "Build",
    "issue-tests": "Issue tests",
    "no-regressions": "No regressions",
    "size-format": "Size and format",
}


@dataclass
class Verdict:
    name: str
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems

    def text(self) -> str:
        out = [f"## {self.name}: {'passed' if self.passed else 'FAILED'}", ""]
        out += [f"- FAILS: {p}" for p in self.problems]
        out += [f"- {n}" for n in self.notes]
        return "\n".join(out).rstrip() + "\n"


class CannotRun(Exception):
    """A check could not be run at all. It counts as a failure."""


# --- what the change is -----------------------------------------------------------


@dataclass
class Change:
    """The kind of a change and what its issue asks for."""

    kind: str  # build, shape, upkeep, or revert
    issue: int | None = None
    spec: dict | None = None
    reverts: int | None = None


def change_from_pull(state: ledger.State, pull: dict) -> Change:
    described = ledger.describe(state, pull)
    if described.issue:
        return Change(described.kind, described.issue.number, described.issue.spec)
    return Change(described.kind, reverts=described.reverts)


def change_from_flags(state: ledger.State, issue: int | None, upkeep: bool, reverts: int | None) -> Change:
    """On your own machine nobody has opened a pull request yet, so you say what the change is."""
    if sum(bool(x) for x in (issue, upkeep, reverts)) != 1:
        raise CannotRun("say what the change is: --issue N, --upkeep, or --reverts N")
    if issue:
        record = state.issues.get(issue)
        if record is None or record.spec is None:
            raise CannotRun(f"issue #{issue} is not marked ready in the ledger")
        return Change(record.spec["kind"], issue, record.spec)
    if upkeep:
        return Change("upkeep")
    undone = state.pulls.get(reverts or 0)
    if undone is None or undone.merge is None:
        raise CannotRun(f"#{reverts} is not a merged pull request in the ledger")
    return Change("revert", reverts=reverts)


# --- Scope ------------------------------------------------------------------------


def check_scope(
    state: ledger.State,
    paths: common.Paths,
    pull: dict | None,
    change: Change | None,
    files: list[str],
    live_issue: dict | None = None,
    undone_files: list[str] | None = None,
) -> Verdict:
    """Fail when the change names no claimed issue or touches a file outside its list.

    `pull` is the pull request as GitHub describes it. On your own machine it
    is None and `change` says what the change is.
    """
    verdict = Verdict(NAMES["scope"])
    if pull is not None:
        text = common.parse_pull_text(pull.get("body"))
        verdict.problems.extend(text.problems)
        if text.kind is None:
            return verdict
        try:
            change = change_from_pull(state, pull)
        except ledger.Refused as refusal:
            verdict.problems.append(str(refusal))
            return verdict
    assert change is not None

    if not files:
        verdict.problems.append("the change touches no file")
    if change.spec is not None:
        if live_issue is not None and common.parse_issue(live_issue.get("body"), paths).record() != change.spec:
            verdict.problems.append(f"issue #{change.issue} changed after it was marked ready, and needs a fresh /ready")
        wanted = common.BUILD if change.kind == common.BUILD_ISSUE else common.SHAPE
        for path in files:
            actual = paths.classify(path)
            if not any(common.matches(pattern, path) for pattern in change.spec["files"]):
                verdict.problems.append(f"{path} is outside the files that issue #{change.issue} lists")
            elif actual != wanted:
                verdict.problems.append(common.file_class_problem(change.kind, path, actual))
        verdict.notes.append(f"issue #{change.issue} ({change.kind}) lists: {', '.join(change.spec['files'])}")
    elif change.kind == "revert" and undone_files is not None:
        for path in files:
            if path not in undone_files:
                verdict.problems.append(f"{path} was not changed by #{change.reverts}, so a revert of it cannot change it")
    verdict.notes.append(f"{len(files)} file(s) changed")
    return verdict


def claim_note(state: ledger.State, repo: gh.Repo, pull: dict, issue: int) -> str | None:
    """What became of the author's own /claim, for a pull request the ledger shows no claim for.

    An agent claims and builds in one go, so its pull request is often open
    before the steward has recorded the claim. The note says so, or gives
    the reason the claim was refused.
    """
    record = state.issues.get(issue)
    author = pull["user"]
    if record is None or record.spec is None or (record.claim and author["id"] in record.claim["accounts"]):
        return None
    mine = [
        raw
        for raw in repo.issue_comments(issue)
        if raw["user"]["id"] == author["id"] and (commands.parse(raw.get("body")) or commands.Command("")).name == "claim"
    ]
    if not mine:
        return f"no /claim from {author['login']} is on issue #{issue}. Comment /claim there, and this check runs again once it is recorded"
    source = f"comment:{mine[-1]['id']}"
    line = next((line for line in reversed(state.lines) if line.get("src") == source), None)
    if line is None:
        return (
            f"the /claim from {author['login']} on issue #{issue} is not recorded yet. The steward records claims about once a day "
            "and runs this check again then. Nothing is needed from you"
        )
    if not line.get("ok", True):
        return f"the /claim from {author['login']} on issue #{issue} was refused: {line['why']}"
    return None


def scope_on_github(state: ledger.State, paths: common.Paths, repo: gh.Repo, number: int) -> Verdict:
    """Scope as GitHub runs it: every fact comes from GitHub or the ledger, none from the change."""
    pull = repo.pull(number)
    entries = repo.pull_files(number)
    files: list[str] = []
    for entry in entries:
        files.append(entry["filename"])
        if entry.get("previous_filename"):
            files.append(entry["previous_filename"])
    text = common.parse_pull_text(pull.get("body"))
    live_issue = undone_files = None
    if text.kind == common.ISSUE_KIND and text.number:
        live_issue = repo.issue(text.number)
    elif text.kind == common.REVERT_KIND and text.number:
        undone_files = []
        for entry in repo.pull_files(text.number):
            undone_files += [entry["filename"], entry.get("previous_filename") or entry["filename"]]
    verdict = check_scope(state, paths, pull, None, sorted(set(files)), live_issue, undone_files)
    if text.kind == common.ISSUE_KIND and text.number and not verdict.passed:
        note = claim_note(state, repo, pull, text.number)
        if note:
            verdict.notes.insert(0, note)
    if len(entries) != pull.get("changed_files"):
        verdict.problems.append(f"GitHub listed {len(entries)} of the {pull.get('changed_files')} changed files, so the rest cannot be checked")
    return verdict


# --- running the cases --------------------------------------------------------------


@dataclass
class Tree:
    """One checkout: its manifest, its clauses, and the results of its cases."""

    root: pathlib.Path
    manifest: common.Manifest
    spec_text: str
    results: dict[str, str]

    @property
    def clauses(self) -> dict[str, str]:
        return common.clauses(self.spec_text)


def build(root: pathlib.Path) -> tuple[bool, str]:
    done = subprocess.run(["make", "build"], cwd=root, capture_output=True, text=True, check=False)
    return done.returncode == 0, (done.stdout + done.stderr)[-2000:]


def run_tree(root: pathlib.Path, label: str) -> Tree:
    """Build one checkout and run every case in it with its own harness."""
    built, output = build(root)
    if not built:
        raise CannotRun(f"{label} does not build:\n{output}")
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch) / "results.json"
        done = subprocess.run(
            [sys.executable, str(root / "harness" / "run.py"), "--root", str(root), "--out", str(out)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0 or not out.exists():
            raise CannotRun(f"the harness did not finish on {label}:\n{(done.stdout + done.stderr)[-2000:]}")
        try:
            results = common.load_results(out)
        except ValueError as exc:
            raise CannotRun(f"the harness wrote no usable results on {label}: {exc}") from exc
    try:
        manifest = common.Manifest.from_text((root / "manifest.json").read_text(encoding="utf-8"))
        spec_text = (root / "SPEC.md").read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise CannotRun(f"the manifest or the spec cannot be read on {label}: {exc}") from exc
    return Tree(root, manifest, spec_text, results)


def suite_problem(root: pathlib.Path, manifest: common.Manifest) -> str | None:
    """Why the suite the manifest pins is not the suite the repository pins, or None."""
    if not manifest.suite:
        return None
    path, revision = manifest.suite.get("path"), manifest.suite.get("revision")
    if not isinstance(path, str) or not isinstance(revision, str) or not path or not revision:
        return "the manifest's suite must give a path and a revision"
    listed = gitio.run(["ls-tree", "HEAD", "--", path], str(root), ok=(0, 128)).stdout.split()
    pinned = listed[2] if len(listed) >= 3 and listed[0] == "160000" else None
    if pinned != revision:
        return f"the manifest pins the suite at {revision[:12]}, and the repository pins it at {(pinned or 'nothing')[:12]}"
    return None


class Worktrees:
    """Checkouts of other commits, removed again at the end."""

    def __init__(self) -> None:
        self._scratch = tempfile.TemporaryDirectory()
        self._made: list[str] = []

    def at(self, rev: str, name: str) -> pathlib.Path:
        path = str(pathlib.Path(self._scratch.name) / name)
        try:
            gitio.add_worktree(path, rev)
        except gitio.GitError as exc:
            raise CannotRun(f"the commit {rev} cannot be checked out: {exc}") from exc
        self._made.append(path)
        return pathlib.Path(path)

    def close(self) -> None:
        for path in self._made:
            gitio.remove_worktree(path)
        self._scratch.cleanup()


# --- Issue tests --------------------------------------------------------------------


def check_issue_tests(change: Change, base: Tree, here: Tree) -> Verdict:
    """Fail when a named case still fails, or when the spec and the manifest do not fit."""
    verdict = Verdict(NAMES["issue-tests"])
    manifest, results = here.manifest, here.results

    for clause in common.duplicate_clauses(here.spec_text):
        verdict.problems.append(f"the spec has the clause {clause} twice")
    pin = suite_problem(here.root, manifest)
    if pin:
        verdict.problems.append(pin)
    verdict.problems.extend(manifest.problems(here.clauses))
    for case_id in sorted(results):
        if case_id not in manifest.cases and case_id not in manifest.excluded:
            verdict.problems.append(f"the case {case_id} is not in the manifest")

    if change.kind == common.BUILD_ISSUE:
        named = (change.spec or {}).get("cases", [])
        if not named:
            verdict.problems.append(f"issue #{change.issue} names no case to turn green")
        for case_id in named:
            if case_id not in manifest.cases:
                verdict.problems.append(f"issue #{change.issue} names the case {case_id}, which the manifest does not list")
            elif results.get(case_id) != common.PASS:
                verdict.problems.append(f"the case {case_id} still fails")
            else:
                verdict.notes.append(f"the case {case_id} passes")
    elif change.kind == common.SHAPE_ISSUE:
        new_clauses = sorted(set(here.clauses) - set(base.clauses), key=common.clause_key)
        new_cases = sorted(set(manifest.cases) - set(base.manifest.cases))
        for clause in new_clauses:
            if clause not in manifest.cases.values():
                verdict.problems.append(f"the new clause {clause} has no case")
        failing = [c for c in new_cases if results.get(c) == common.FAIL]
        passing = [c for c in new_cases if results.get(c) == common.PASS]
        verdict.notes.append(f"new clauses: {', '.join(new_clauses) or 'none'}")
        verdict.notes.append(f"new cases that fail on main, as a new case should: {', '.join(failing) or 'none'}")
        if passing:
            verdict.notes.append(f"QUESTION THESE: new cases that already pass on main: {', '.join(passing)}")
        for case_id in sorted(set(manifest.excluded) - set(base.manifest.excluded)):
            verdict.notes.append(f"now excluded: {case_id}: {manifest.excluded[case_id]}")
    else:
        verdict.notes.append(f"{'an upkeep change' if change.kind == 'upkeep' else 'a revert'} names no issue; the spec and the manifest fit")
    return verdict


# --- No regressions -----------------------------------------------------------------


def check_regressions(base: Tree, here: Tree, may_fail_again: set[str] | None = None) -> Verdict:
    """Fail when a case that passes on main fails here, or a required case gave no result.

    `may_fail_again` is given for a revert: the cases that did not pass before
    the pull request it undoes was merged.
    """
    verdict = Verdict(NAMES["no-regressions"])
    manifest, results = here.manifest, here.results

    for case_id in sorted(base.manifest.cases):
        if case_id in manifest.cases:
            continue
        if manifest.excluded.get(case_id, "").strip():
            verdict.notes.append(f"{case_id} is now excluded: {manifest.excluded[case_id]}")
        else:
            verdict.problems.append(f"the case {case_id} left the manifest without a reason")

    for case_id in sorted(manifest.cases):
        status = results.get(case_id)
        if status is None:
            verdict.problems.append(f"the case {case_id} is missing from the run")
        elif status not in (common.PASS, common.FAIL):
            verdict.problems.append(f"the case {case_id} gave no result: the run reported {status!r}")

    for case_id in sorted(base.results):
        if base.results[case_id] != common.PASS or case_id not in manifest.cases:
            continue
        if results.get(case_id) == common.FAIL:
            if may_fail_again is not None and case_id in may_fail_again:
                verdict.notes.append(f"{case_id} fails again and becomes pending, as it was before the reverted change")
            else:
                verdict.problems.append(f"the case {case_id} passes on main and fails here")

    passing = sum(1 for c in manifest.cases if results.get(c) == common.PASS)
    done, waiting = common.satisfied(manifest, results)
    verdict.notes.append(f"cases passing: {passing} of {len(manifest.cases)}; pending: {len(manifest.cases) - passing}")
    verdict.notes.append(f"clauses satisfied: {len(done)} of {len(done) + len(waiting)}")
    return verdict


# --- Size and format ----------------------------------------------------------------


def check_size(rows: list[tuple[int | None, int | None, str]], paths: common.Paths, lint_ok: bool, lint_output: str) -> Verdict:
    """Fail when more than 400 lines change, or the formatter or the linter complains."""
    verdict = Verdict(NAMES["size-format"])
    total = 0
    for added, deleted, path in rows:
        if not paths.counted(path):
            verdict.notes.append(f"{path} is not counted")
        elif added is None or deleted is None:
            verdict.problems.append(f"{path} is a binary file, so its size cannot be counted")
        else:
            total += added + deleted
    if total > common.MAX_LINES:
        verdict.problems.append(f"{total} lines change, and the limit is {common.MAX_LINES}")
    else:
        verdict.notes.append(f"{total} of {common.MAX_LINES} lines change")
    if not lint_ok:
        verdict.problems.append("the formatter or the linter complains:\n" + lint_output.strip()[-1500:])
    return verdict


# --- the main branch ----------------------------------------------------------------


def record_text(tree: Tree) -> str:
    passing = sorted(c for c in tree.manifest.cases if tree.results.get(c) == common.PASS)
    pending = sorted(c for c in tree.manifest.cases if tree.results.get(c) != common.PASS)
    done, waiting = common.satisfied(tree.manifest, tree.results)
    out = ["## Main", ""]
    out.append(f"- clauses satisfied: {len(done)} of {len(done) + len(waiting)}")
    out.append(f"- cases passing: {len(passing)} of {len(tree.manifest.cases)}")
    out.append(f"- clauses still waiting: {', '.join(waiting) or 'none'}")
    out.append(f"- cases pending: {', '.join(pending) or 'none'}")
    return "\n".join(out) + "\n"


# --- command line -------------------------------------------------------------------


def first_ref(*candidates: str) -> str | None:
    for candidate in candidates:
        if gitio.rev_parse(candidate):
            return candidate
    return None


def load_state(ledger_file: str | None) -> ledger.State:
    state = ledger.State()
    if ledger_file:
        try:
            state.read(pathlib.Path(ledger_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CannotRun(f"the ledger cannot be read: {exc}") from exc
        return state
    ref = first_ref("upstream/ledger", "origin/ledger", "ledger")
    text = gitio.show(ref, "ledger.jsonl") if ref else None
    if text is None:
        raise CannotRun("the ledger branch is not here: fetch it, or pass --ledger FILE")
    try:
        state.read(text)
    except ValueError as exc:
        raise CannotRun(f"the ledger cannot be read: {exc}") from exc
    return state


def base_rev(args: argparse.Namespace) -> str:
    if args.base:
        return args.base
    main = first_ref("upstream/main", "origin/main", "main")
    if main is None:
        raise CannotRun("the main branch is not here: fetch it, or pass --base REV")
    return gitio.run(["merge-base", main, "HEAD"]).stdout.strip()


def pull_from_event(path: str) -> dict:
    try:
        event = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return event["pull_request"]
    except (OSError, ValueError, KeyError) as exc:
        raise CannotRun(f"{path} does not describe a pull request") from exc


def the_change(args: argparse.Namespace, state: ledger.State) -> Change:
    if args.event:
        try:
            return change_from_pull(state, pull_from_event(args.event))
        except ledger.Refused as refusal:
            raise CannotRun(f"{refusal}. The Scope check says the same.") from refusal
    return change_from_flags(state, args.issue, args.upkeep, args.reverts)


def run_scope(args: argparse.Namespace) -> Verdict:
    state = load_state(args.ledger)
    if args.event:
        if not args.repo:
            raise CannotRun("scope needs --repo OWNER/NAME with --event")
        paths = common.Paths.load(".")
        try:
            return scope_on_github(state, paths, gh.Repo(args.repo), pull_from_event(args.event)["number"])
        except gh.GitHubError as exc:
            raise CannotRun(str(exc)) from exc
    change = change_from_flags(state, args.issue, args.upkeep, args.reverts)
    base = base_rev(args)
    paths = common.Paths.from_text(gitio.show(base, "tools/paths.json") or "{}")
    verdict = check_scope(state, paths, None, change, gitio.changed_files(base, "HEAD"))
    verdict.notes.append("on your machine Scope checks the files only; GitHub also checks the claim and the text of the pull request")
    return verdict


def run_build(args: argparse.Namespace) -> Verdict:
    verdict = Verdict(NAMES["build"])
    built, output = build(pathlib.Path("."))
    if built:
        verdict.notes.append("the project builds from this checkout")
    else:
        verdict.problems.append("the project does not build from this checkout:\n" + output.strip())
    return verdict


def run_issue_tests(args: argparse.Namespace) -> Verdict:
    state = load_state(args.ledger)
    change = the_change(args, state)
    trees = Worktrees()
    try:
        base = run_tree(trees.at(base_rev(args), "base"), "main")
        here = run_tree(pathlib.Path.cwd(), "this change")
        return check_issue_tests(change, base, here)
    finally:
        trees.close()


def run_regressions(args: argparse.Namespace) -> Verdict:
    state = load_state(args.ledger)
    change = the_change(args, state)
    trees = Worktrees()
    try:
        base = run_tree(trees.at(base_rev(args), "base"), "main")
        here = run_tree(pathlib.Path.cwd(), "this change")
        may_fail_again = None
        if change.kind == "revert":
            merged = (state.pulls[change.reverts].merge or {}).get("merge_commit")  # type: ignore[index]
            if not merged:
                raise CannotRun(f"the ledger does not say where #{change.reverts} was merged")
            before = run_tree(trees.at(f"{merged}^1", "before"), f"main before #{change.reverts}")
            may_fail_again = {c for c in here.manifest.cases if before.results.get(c) != common.PASS}
        return check_regressions(base, here, may_fail_again)
    finally:
        trees.close()


def run_size(args: argparse.Namespace) -> Verdict:
    base = base_rev(args)
    paths = common.Paths.from_text(gitio.show(base, "tools/paths.json") or "{}")
    lint = subprocess.run(["make", "lint"], capture_output=True, text=True, check=False)
    return check_size(gitio.numstat(base, "HEAD"), paths, lint.returncode == 0, lint.stdout + lint.stderr)


RUNNERS = {
    "scope": run_scope,
    "build": run_build,
    "issue-tests": run_issue_tests,
    "no-regressions": run_regressions,
    "size-format": run_size,
}


def report(text: str) -> None:
    sys.stdout.write(text + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def run_one(name: str, args: argparse.Namespace) -> bool:
    try:
        verdict = RUNNERS[name](args)
    except (CannotRun, gitio.GitError) as exc:
        verdict = Verdict(NAMES[name], [f"the check could not run: {exc}"])
    report(verdict.text())
    return verdict.passed


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run the five checks.")
    parser.add_argument("check", choices=[*RUNNERS, "all", "record"])
    parser.add_argument("--issue", type=int)
    parser.add_argument("--upkeep", action="store_true")
    parser.add_argument("--reverts", type=int)
    parser.add_argument("--event")
    parser.add_argument("--repo")
    parser.add_argument("--base")
    parser.add_argument("--ledger")
    args = parser.parse_args(argv[1:])

    if args.check == "record":
        try:
            report(record_text(run_tree(pathlib.Path.cwd(), "main")))
        except CannotRun as exc:
            report(f"## Main: FAILED\n\n- {exc}\n")
            return 1
        return 0

    names = list(RUNNERS) if args.check == "all" else [args.check]
    results = [run_one(name, args) for name in names]
    if args.check == "all":
        failed = [NAMES[n] for n, ok in zip(names, results) if not ok]
        print(f"{len(names) - len(failed)} of {len(names)} checks passed." + (f" Failed: {', '.join(failed)}." if failed else ""))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
