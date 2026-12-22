"""The five checks, each run against failures staged on purpose."""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

import checks
import common
import ledger
import pytest
from conftest import (
    ANN,
    BOB,
    CAT,
    DAN,
    EVE,
    RIVER,
    ROOT,
    World,
    build_body,
    git,
    pull_body,
    sha,
    shape_body,
)

PATHS = common.Paths.load(ROOT)
A1 = sha("a1")


# --- Scope, on facts alone


def scope(world: World, number: int, files: list[str], changed: int | None = None, issue: int | None = None) -> checks.Verdict:
    world.repo.files[number] = [{"filename": f} for f in files]
    world.repo.pulls[number]["changed_files"] = len(files) if changed is None else changed
    return checks.scope_on_github(world.state, PATHS, world.repo, number)


def claimed(world: World, body: str, number: int = 5, pull: int = 20, claimer: int = DAN, text: str | None = None) -> None:
    world.issue(number, body, CAT)
    assert world.say(number, BOB, "/ready")["ok"]
    assert world.say(number, claimer, "/claim")["ok"]
    world.pull(pull, text or pull_body(issue=number), claimer, [A1])


def test_scope_passes_a_build_change_inside_its_list(world):
    claimed(world, build_body(files=("bin/hello", "src/*.py")))
    verdict = scope(world, 20, ["bin/hello", "src/parse.py"])
    assert verdict.passed, verdict.problems


def test_scope_fails_a_file_outside_the_list(world):
    claimed(world, build_body(files=("bin/hello",)))
    assert scope(world, 20, ["bin/hello", "README.md"]).problems == ["README.md is outside the files that issue #5 lists"]


def test_scope_fails_a_build_change_that_touches_the_spec_the_cases_or_the_manifest(world):
    # The list uses a wildcard that /ready cannot judge, so Scope judges every file.
    claimed(world, build_body(files=("**",)))
    problems = scope(world, 20, ["bin/hello", "SPEC.md", "cases/smoke/version.json", "manifest.json"]).problems
    assert len(problems) == 3 and all("a build issue never changes" in p for p in problems)


def test_scope_fails_a_shape_change_that_touches_code(world):
    claimed(world, shape_body(files=("**",)))
    problems = scope(world, 20, ["SPEC.md", "bin/hello"]).problems
    assert problems == ["bin/hello is not part of the spec, the cases, or the manifest, and a shape issue changes nothing else"]


def test_scope_fails_any_issue_that_touches_ci_harness_or_dependency_files(world):
    claimed(world, build_body(files=("**",)))
    problems = scope(world, 20, [".github/workflows/checks.yml", "harness/run.py", "tools/checks.py", "go.mod", "Makefile"]).problems
    assert len(problems) == 5 and all("only an upkeep pull request" in p for p in problems)


def test_scope_fails_a_renamed_file_whose_old_name_is_outside_the_list(world):
    claimed(world, build_body(files=("src/*",)))
    world.repo.files[20] = [{"filename": "src/new.py", "previous_filename": "tools/checks.py"}]
    world.repo.pulls[20]["changed_files"] = 1
    problems = checks.scope_on_github(world.state, PATHS, world.repo, 20).problems
    assert problems == ["tools/checks.py is outside the files that issue #5 lists"]


def test_scope_fails_when_the_issue_is_not_claimed_by_the_author(world):
    world.issue(5, build_body(), CAT)
    world.say(5, BOB, "/ready")
    world.pull(20, pull_body(issue=5), DAN, [A1])
    assert "names no issue its owner has claimed" in scope(world, 20, ["bin/hello"]).problems[0]
    world.say(5, EVE, "/claim")
    assert "names no issue its owner has claimed" in scope(world, 20, ["bin/hello"]).problems[0]


def test_scope_says_what_became_of_the_authors_claim(world):
    world.issue(5, build_body(), CAT)
    world.say(5, BOB, "/ready")
    world.pull(20, pull_body(issue=5), RIVER, [A1], login="river")
    verdict = scope(world, 20, ["bin/hello"])
    assert not verdict.passed and verdict.notes[0].startswith("no /claim from river is on issue #5. Comment /claim there")

    # The agent claimed and built in one go: the claim is posted, and the steward has not recorded it yet.
    claim = world.post(5, RIVER, "/claim", login="river")
    verdict = scope(world, 20, ["bin/hello"])
    assert verdict.problems == ["the pull request names no issue its owner has claimed: #5 is not claimed by its author"]
    assert verdict.notes[0] == (
        "the /claim from river on issue #5 is not recorded yet. The steward records claims about once a day "
        "and runs this check again then. Nothing is needed from you"
    )
    assert "- FAILS: the pull request names no issue" in verdict.text() and "- the /claim from river" in verdict.text()

    # Recorded and refused: the note carries the reason.
    comment = ledger.Comment(claim["id"], "/claim", claim["created_at"], RIVER, "river", 5)
    assert not ledger.record_comment(world.state, world.ctx, comment)[-1]["ok"]
    assert scope(world, 20, ["bin/hello"]).notes[0] == "the /claim from river on issue #5 was refused: the account is not on the roster"

    # Recorded and accepted: the check passes, and there is nothing to explain.
    world.enrol("river", RIVER, agreed="2026-12-22")
    assert world.say(5, RIVER, "/claim", login="river")["ok"]
    verdict = scope(world, 20, ["bin/hello"])
    assert verdict.passed and not any("/claim" in note for note in verdict.notes)


def test_scope_explains_nothing_about_a_claim_when_something_else_fails(world):
    claimed(world, build_body(files=("bin/hello",)))
    verdict = scope(world, 20, ["README.md"])
    assert verdict.problems == ["README.md is outside the files that issue #5 lists"]
    assert not any("/claim" in note for note in verdict.notes)


def test_scope_fails_when_the_issue_is_not_ready_or_not_named(world):
    world.issue(5, build_body(), CAT)
    world.pull(20, pull_body(issue=5), DAN, [A1])
    assert scope(world, 20, ["bin/hello"]).problems == ["issue #5 is not marked ready in the ledger"]
    world.pull(21, pull_body(), DAN, [A1])
    assert "names no issue" in scope(world, 21, ["bin/hello"]).problems[0]


def test_scope_fails_when_the_issue_changed_after_ready(world):
    claimed(world, build_body(files=("bin/hello",)))
    world.issue(5, build_body(files=("bin/hello", "README.md")), CAT)
    problems = scope(world, 20, ["bin/hello", "README.md"]).problems
    assert "issue #5 changed after it was marked ready, and needs a fresh /ready" in problems
    assert "README.md is outside the files that issue #5 lists" in problems


def test_scope_fails_a_text_without_agent_or_model(world):
    claimed(world, build_body(), text=pull_body(issue=5, agent="", model=""))
    assert scope(world, 20, ["bin/hello"]).problems == ["the Agent line is empty", "the Model line is empty"]


def test_scope_fails_when_github_lists_fewer_files_than_changed(world):
    claimed(world, build_body())
    assert "GitHub listed 1 of the 3500 changed files" in scope(world, 20, ["bin/hello"], changed=3500).problems[0]


def test_scope_fails_a_change_with_no_files(world):
    claimed(world, build_body())
    assert scope(world, 20, []).problems == ["the change touches no file"]


def test_scope_lets_upkeep_touch_any_file_but_only_from_the_steward_or_deputy(world):
    world.pull(30, pull_body(upkeep="add the Go toolchain"), ANN, [A1])
    assert scope(world, 30, [".github/workflows/checks.yml", "go.mod", "bin/hello", "manifest.json"]).passed
    world.pull(31, pull_body(upkeep="add the Go toolchain"), DAN, [A1])
    assert scope(world, 31, ["go.mod"]).problems == ["an upkeep pull request comes from the steward or the deputy"]


def test_scope_keeps_a_revert_to_the_files_of_what_it_undoes(world):
    claimed(world, build_body(files=("bin/hello", "src/*")))
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    world.repo.files[20] = [{"filename": "bin/hello"}, {"filename": "src/a.py"}]
    world.merge(20, by=ANN)
    world.pull(40, pull_body(reverts=20), BOB, [A1])
    assert scope(world, 40, ["bin/hello", "src/a.py"]).passed
    assert scope(world, 40, ["bin/hello", "tools/checks.py"]).problems == [
        "tools/checks.py was not changed by #20, so a revert of it cannot change it"
    ]
    world.pull(41, pull_body(reverts=20), DAN, [A1])
    assert scope(world, 41, ["bin/hello"]).problems == ["a revert comes from the steward or the deputy"]


# --- Issue tests and No regressions, on results alone


def tree(cases: dict[str, str], results: dict[str, str], clauses=("C1", "C2"), excluded=None) -> checks.Tree:
    spec = "# Spec\n\n" + "".join(f"### {c}: text\n\nIt does.\n\n" for c in clauses)
    return checks.Tree(ROOT, common.Manifest(dict(cases), dict(excluded or {})), spec, dict(results))


BASE = tree({"a/one": "C1", "a/two": "C1", "b/one": "C2"}, {"a/one": "pass", "a/two": "pass", "b/one": "fail"})
BUILD = checks.Change("build", 5, {"cases": ["b/one"], "files": ["bin/hello"]})
SHAPE = checks.Change("shape", 4, {"cases": [], "files": ["SPEC.md"]})


def test_issue_tests_passes_when_every_named_case_passes():
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass", "b/one": "pass"})
    assert checks.check_issue_tests(BUILD, BASE, here).passed


def test_issue_tests_fails_while_a_named_case_still_fails():
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass", "b/one": "fail"})
    assert checks.check_issue_tests(BUILD, BASE, here).problems == ["the case b/one still fails"]


def test_issue_tests_fails_a_named_case_that_is_missing_or_unknown():
    missing = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass"})
    assert checks.check_issue_tests(BUILD, BASE, missing).problems == ["the case b/one still fails"]
    unknown = checks.Change("build", 5, {"cases": ["b/typo"], "files": []})
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass", "b/one": "pass"})
    assert checks.check_issue_tests(unknown, BASE, here).problems == ["issue #5 names the case b/typo, which the manifest does not list"]
    none = checks.Change("build", 5, {"cases": [], "files": []})
    assert checks.check_issue_tests(none, BASE, here).problems == ["issue #5 names no case to turn green"]


def test_issue_tests_fails_a_new_clause_without_a_case():
    here = tree(BASE.manifest.cases, BASE.results, clauses=("C1", "C2", "C3"))
    assert checks.check_issue_tests(SHAPE, BASE, here).problems == ["the new clause C3 has no case"]


def test_issue_tests_fails_a_new_case_that_names_no_clause():
    here = tree({**BASE.manifest.cases, "c/one": "C9", "c/two": ""}, {**BASE.results, "c/one": "fail", "c/two": "fail"})
    assert checks.check_issue_tests(SHAPE, BASE, here).problems == [
        "the case c/one names the clause C9, which the spec does not have",
        "the case c/two names no clause",
    ]


def test_issue_tests_fails_a_new_case_that_is_not_in_the_manifest():
    here = tree(BASE.manifest.cases, {**BASE.results, "c/extra": "fail"})
    assert checks.check_issue_tests(SHAPE, BASE, here).problems == ["the case c/extra is not in the manifest"]
    listed = tree(BASE.manifest.cases, {**BASE.results, "c/extra": "fail"}, excluded={"c/extra": "needs a network"})
    assert checks.check_issue_tests(SHAPE, BASE, listed).passed


def test_issue_tests_says_which_new_cases_fail_and_which_already_pass():
    here = tree(
        {**BASE.manifest.cases, "c/one": "C3", "c/two": "C3"},
        {**BASE.results, "c/one": "fail", "c/two": "pass"},
        clauses=("C1", "C2", "C3"),
    )
    verdict = checks.check_issue_tests(SHAPE, BASE, here)
    assert verdict.passed
    assert "new clauses: C3" in verdict.notes
    assert "new cases that fail on main, as a new case should: c/one" in verdict.notes
    assert "QUESTION THESE: new cases that already pass on main: c/two" in verdict.notes


def test_issue_tests_fails_a_clause_that_appears_twice():
    here = tree(BASE.manifest.cases, BASE.results, clauses=("C1", "C2", "C1"))
    assert checks.check_issue_tests(SHAPE, BASE, here).problems == ["the spec has the clause C1 twice"]


def test_no_regressions_passes_when_nothing_got_worse():
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass", "b/one": "pass"})
    verdict = checks.check_regressions(BASE, here)
    assert verdict.passed
    assert verdict.notes == ["cases passing: 3 of 3; pending: 0", "clauses satisfied: 2 of 2"]


def test_no_regressions_lets_a_pending_case_keep_failing():
    verdict = checks.check_regressions(BASE, tree(BASE.manifest.cases, BASE.results))
    assert verdict.passed
    assert verdict.notes == ["cases passing: 2 of 3; pending: 1", "clauses satisfied: 1 of 2"]


def test_no_regressions_fails_a_case_that_passes_on_main_and_fails_here():
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "fail", "b/one": "pass"})
    assert checks.check_regressions(BASE, here).problems == ["the case a/two passes on main and fails here"]


@pytest.mark.parametrize("status", ["skip", "error", "", "passed"])
def test_no_regressions_fails_a_case_that_gave_no_result(status):
    # Rehearsal 3: a skipped test blocks the merge.
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": status, "b/one": "fail"})
    assert checks.check_regressions(BASE, here).problems == [f"the case a/two gave no result: the run reported {status!r}"]


def test_no_regressions_fails_a_case_that_is_missing_from_the_run():
    # Rehearsal 3: a missing test blocks the merge, even a pending one.
    here = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass"})
    assert checks.check_regressions(BASE, here).problems == ["the case b/one is missing from the run"]


def test_no_regressions_fails_a_run_that_found_no_cases_at_all():
    here = tree(BASE.manifest.cases, {})
    assert len(checks.check_regressions(BASE, here).problems) == 3


def test_no_regressions_fails_a_case_that_left_the_manifest_without_a_reason():
    here = tree({"a/one": "C1", "b/one": "C2"}, {"a/one": "pass", "a/two": "pass", "b/one": "fail"})
    assert checks.check_regressions(BASE, here).problems == ["the case a/two left the manifest without a reason"]
    blank = tree({"a/one": "C1", "b/one": "C2"}, BASE.results, excluded={"a/two": "  "})
    assert checks.check_regressions(BASE, blank).problems == ["the case a/two left the manifest without a reason"]


def test_no_regressions_accepts_a_case_excluded_with_a_reason():
    here = tree({"a/one": "C1", "b/one": "C2"}, {"a/one": "pass", "b/one": "fail"}, excluded={"a/two": "the suite withdrew it"})
    verdict = checks.check_regressions(BASE, here)
    assert verdict.passed and "a/two is now excluded: the suite withdrew it" in verdict.notes


def test_no_regressions_lets_a_revert_fail_only_what_failed_before():
    main_now = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass", "b/one": "pass"})
    reverted = tree(BASE.manifest.cases, {"a/one": "pass", "a/two": "pass", "b/one": "fail"})
    assert checks.check_regressions(main_now, reverted).problems == ["the case b/one passes on main and fails here"]
    verdict = checks.check_regressions(main_now, reverted, may_fail_again={"b/one"})
    assert verdict.passed and "b/one fails again and becomes pending, as it was before the reverted change" in verdict.notes
    too_much = tree(BASE.manifest.cases, {"a/one": "fail", "a/two": "pass", "b/one": "fail"})
    assert checks.check_regressions(main_now, too_much, may_fail_again={"b/one"}).problems == ["the case a/one passes on main and fails here"]


# --- Size and format, on line counts alone


def test_size_counts_added_and_deleted_lines():
    assert checks.check_size([(200, 200, "src/a.py")], PATHS, True, "").passed
    verdict = checks.check_size([(200, 200, "src/a.py"), (1, 0, "src/b.py")], PATHS, True, "")
    assert verdict.problems == ["401 lines change, and the limit is 400"]


def test_size_leaves_lock_files_out_and_refuses_binary_files():
    verdict = checks.check_size([(9000, 0, "web/package-lock.json"), (10, 0, "web/package.json")], PATHS, True, "")
    assert verdict.passed and "web/package-lock.json is not counted" in verdict.notes
    binary = checks.check_size([(None, None, "logo.png")], PATHS, True, "")
    assert binary.problems == ["logo.png is a binary file, so its size cannot be counted"]


def test_format_failure_fails_the_check():
    verdict = checks.check_size([(1, 0, "src/a.py")], PATHS, False, "src/a.py:3: spaces or tabs at the end of the line\n")
    assert len(verdict.problems) == 1 and "src/a.py:3" in verdict.problems[0]


# --- the whole thing, in a real repository


COPY = ["bin", "cases", "harness", "tools", "Makefile", "SPEC.md", "manifest.json"]


class Repo:
    """A system made from the template, with a ledger beside it."""

    def __init__(self, root: pathlib.Path, world: World) -> None:
        self.root = root / "system"
        self.root.mkdir()
        self.world = world
        self.ledger = root / "ledger.jsonl"
        for name in COPY:
            source = ROOT / name
            if source.is_dir():
                shutil.copytree(source, self.root / name, ignore=shutil.ignore_patterns("__pycache__", "tests"))
            else:
                shutil.copy(source, self.root / name)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "the template")

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self, message: str) -> str:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", message)
        return git(self.root, "rev-parse", "HEAD")

    def branch(self, name: str) -> None:
        git(self.root, "checkout", "-q", "-b", name, "main")

    def land(self, name: str) -> str:
        """Merge a branch into main with a merge commit, as the steward does."""
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "--no-edit", name)
        return git(self.root, "rev-parse", "HEAD")

    def run(self, *args: str) -> subprocess.CompletedProcess:
        self.ledger.write_text("".join(json.dumps(line) + "\n" for line in self.world.state.lines))
        return subprocess.run(
            [sys.executable, "tools/checks.py", *args, "--base", "main", "--ledger", str(self.ledger)],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture
def repo(tmp_path: pathlib.Path, world: World) -> Repo:
    return Repo(tmp_path, world)


CASE = '{\n  "args": ["--nonsense"],\n  "stdin": "",\n  "stdout": "",\n  "exit": 2\n}\n'
SHAPE_FILES = ("SPEC.md", "manifest.json", "cases/usage/*")


def add_clause_two(repo: Repo) -> None:
    """A shape change: clause C2 with one case that the starter already passes and one it fails."""
    repo.write("SPEC.md", (repo.root / "SPEC.md").read_text() + "\n### C2: Unknown arguments\n\nIt refuses them and greets nobody.\n")
    repo.write("cases/usage/unknown.json", CASE)
    repo.write("cases/usage/name.json", '{\n  "args": ["--name", "Ada"],\n  "stdin": "",\n  "stdout": "hello Ada\\n",\n  "exit": 0\n}\n')
    repo.write(
        "manifest.json",
        '{\n  "suite": null,\n  "cases": {\n    "smoke/version": "C1",\n    "usage/name": "C2",\n    "usage/unknown": "C2"\n  },\n  "excluded": {}\n}\n',
    )


def ready_shape(repo: Repo, number: int = 4) -> None:
    world = repo.world
    world.issue(number, shape_body(files=SHAPE_FILES), CAT)
    assert world.say(number, BOB, "/ready")["ok"]
    assert world.say(number, DAN, "/claim")["ok"]


def test_a_shape_change_passes_all_five_and_says_what_is_new(repo):
    ready_shape(repo)
    repo.branch("issue-4")
    add_clause_two(repo)
    repo.commit("add clause C2")
    done = repo.run("all", "--issue", "4")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "5 of 5 checks passed." in done.stdout
    assert "new cases that fail on main, as a new case should: usage/name" in done.stdout
    assert "QUESTION THESE: new cases that already pass on main: usage/unknown" in done.stdout
    assert "cases passing: 2 of 3; pending: 1" in done.stdout


def shaped(repo: Repo) -> None:
    """Main with clause C2 merged, and a build issue for it that eve has claimed."""
    ready_shape(repo)
    repo.branch("issue-4")
    add_clause_two(repo)
    repo.commit("add clause C2")
    repo.land("issue-4")
    world = repo.world
    world.on_main["manifest.json"] = (repo.root / "manifest.json").read_text()
    world.on_main["SPEC.md"] = (repo.root / "SPEC.md").read_text()
    world.pull(21, pull_body(issue=4), DAN, [A1])
    world.say(21, DAN, f"/signoff {A1}")
    world.say(21, ANN, f"/confirm {A1}")
    world.say(21, CAT, f"/confirm {A1}")
    world.merge(21, by=ANN)
    world.issue(5, build_body(cases=("usage/name",), files=("bin/hello",), depends="#4"), CAT)
    assert world.say(5, BOB, "/ready")["ok"]
    assert world.say(5, EVE, "/claim")["ok"]


GREETING = '''    if len(argv) == 3 and argv[1] == "--name":
        print(f"hello {argv[2]}")
        return 0
'''


def build_it(repo: Repo, extra: str = "") -> None:
    source = (repo.root / "bin/hello").read_text()
    marker = '    print(f"usage: {NAME} --version", file=sys.stderr)\n'
    assert marker in source
    repo.write("bin/hello", source.replace(marker, GREETING + extra + marker))
    (repo.root / "bin/hello").chmod(0o755)


def test_a_build_change_passes_all_five(repo):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo)
    repo.commit("greet by name")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "the case usage/name passes" in done.stdout
    assert "cases passing: 3 of 3; pending: 0" in done.stdout
    assert "clauses satisfied: 2 of 2" in done.stdout


def failing(done: subprocess.CompletedProcess) -> list[str]:
    return [line.split(":")[0][3:] for line in done.stdout.splitlines() if line.startswith("## ") and "FAILED" in line]


def test_scope_fails_a_build_change_that_edits_a_case_to_make_it_pass(repo):
    shaped(repo)
    repo.branch("issue-5")
    repo.write("cases/usage/name.json", '{\n  "args": ["--name", "Ada"],\n  "stdin": "",\n  "stdout": "",\n  "exit": 2\n}\n')
    repo.commit("change the test instead of the code")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 1 and failing(done) == ["Scope"]
    assert "cases/usage/name.json is outside the files that issue #5 lists" in done.stdout


def test_build_fails_code_that_does_not_build(repo):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo, extra="    def (:\n")
    repo.commit("break the build")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 1 and failing(done) == ["Build", "Issue tests", "No regressions"]
    assert "the project does not build from this checkout" in done.stdout
    # The other two refuse to run cases on code that does not build.
    assert done.stdout.count("the check could not run: this change does not build") == 2


def test_issue_tests_fails_work_that_leaves_the_named_case_failing(repo):
    shaped(repo)
    repo.branch("issue-5")
    repo.write("README.md", "Nothing built yet.\n")
    repo.world.issue(5, build_body(cases=("usage/name",), files=("bin/hello", "README.md"), depends="#4"), CAT)
    repo.world.say(5, EVE, "/release start again")
    repo.world.say(5, BOB, "/ready")
    repo.world.say(5, EVE, "/claim")
    repo.commit("only a note")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 1 and failing(done) == ["Issue tests"]
    assert "the case usage/name still fails" in done.stdout


def test_no_regressions_fails_work_that_breaks_a_passing_case(repo):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo)
    source = (repo.root / "bin/hello").read_text()
    repo.write("bin/hello", source.replace('VERSION = "0.0.0"', 'VERSION = "9.9.9"'))
    repo.commit("greet by name, and break the version")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 1 and failing(done) == ["No regressions"]
    assert "the case smoke/version passes on main and fails here" in done.stdout


def test_no_regressions_fails_an_upkeep_change_whose_harness_finds_no_cases(repo):
    # Rehearsal 3. A harness that stops finding tests cannot report a clean pass.
    shaped(repo)
    repo.branch("upkeep")
    config = (repo.root / "harness/config.json").read_text()
    repo.write("harness/config.json", config.replace('"cases"', '"nowhere"'))
    repo.commit("point the harness at an empty directory")
    done = repo.run("all", "--upkeep")
    assert done.returncode == 1 and failing(done) == ["No regressions"]
    for case in ("smoke/version", "usage/name", "usage/unknown"):
        assert f"the case {case} is missing from the run" in done.stdout


def test_no_regressions_fails_a_shape_change_that_drops_a_case_quietly(repo):
    shaped(repo)
    repo.world.issue(6, shape_body(adds="Tidy the manifest.", files=("manifest.json", "cases/usage/*")), CAT)
    repo.world.say(6, BOB, "/ready")
    repo.world.say(6, DAN, "/claim")
    repo.branch("issue-6")
    manifest = (repo.root / "manifest.json").read_text()
    repo.write("manifest.json", manifest.replace('    "usage/name": "C2",\n', ""))
    (repo.root / "cases/usage/name.json").unlink()
    repo.commit("drop the hard case")
    done = repo.run("all", "--issue", "6")
    assert done.returncode == 1 and failing(done) == ["No regressions"]
    assert "the case usage/name left the manifest without a reason" in done.stdout


def test_issue_tests_fails_a_shape_change_with_a_case_outside_the_manifest(repo):
    shaped(repo)
    repo.world.issue(6, shape_body(adds="One more case.", files=("cases/usage/*",)), CAT)
    repo.world.say(6, BOB, "/ready")
    repo.world.say(6, DAN, "/claim")
    repo.branch("issue-6")
    repo.write("cases/usage/extra.json", CASE)
    repo.commit("a case nobody listed")
    done = repo.run("all", "--issue", "6")
    assert done.returncode == 1 and failing(done) == ["Issue tests"]
    assert "the case usage/extra is not in the manifest" in done.stdout


def test_no_regressions_fails_a_damaged_case_file(repo):
    shaped(repo)
    repo.world.issue(6, shape_body(adds="Reword a case.", files=("cases/usage/*",)), CAT)
    repo.world.say(6, BOB, "/ready")
    repo.world.say(6, DAN, "/claim")
    repo.branch("issue-6")
    repo.write("cases/usage/unknown.json", "{ not json\n")
    repo.commit("damage a case")
    done = repo.run("all", "--issue", "6")
    assert done.returncode == 1 and failing(done) == ["No regressions"]
    assert "the case usage/unknown gave no result: the run reported 'error'" in done.stdout


def test_size_and_format_fails_a_change_over_the_limit(repo):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo, extra="".join(f"    # line {n}\n" for n in range(400)))
    repo.commit("greet by name, at length")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 1 and failing(done) == ["Size and format"]
    assert "403 lines change, and the limit is 400" in done.stdout


def test_size_and_format_fails_untidy_layout(repo):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo, extra="    # a comment with spaces after it   \n")
    repo.commit("greet by name, untidily")
    done = repo.run("all", "--issue", "5")
    assert done.returncode == 1 and failing(done) == ["Size and format"]
    assert "spaces or tabs at the end of the line" in done.stdout


def test_a_revert_passes_and_the_case_becomes_pending_again(repo):
    # Rehearsal 5: a rollback restores the previous version.
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo)
    head = repo.commit("greet by name")
    merged = repo.land("issue-5")
    world = repo.world
    world.pull(22, pull_body(issue=5), 51, [head])
    world.say(22, EVE, f"/signoff {head}")
    world.say(22, ANN, f"/confirm {head}")
    world.close_merged(22, by=ANN)
    world.repo.pulls[22]["merge_commit_sha"] = merged
    ledger.record_merge(world.state, world.ctx, world.repo.pulls[22])

    repo.branch("revert-22")
    git(repo.root, "revert", "--no-edit", "-m", "1", merged)
    as_plain_change = repo.run("no-regressions", "--upkeep")
    assert as_plain_change.returncode == 1
    assert "the case usage/name passes on main and fails here" in as_plain_change.stdout

    done = repo.run("all", "--reverts", "22")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "usage/name fails again and becomes pending, as it was before the reverted change" in done.stdout
    assert (repo.root / "bin/hello").read_text() == (ROOT / "bin/hello").read_text()


def test_a_revert_cannot_break_what_passed_before(repo):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo)
    head = repo.commit("greet by name")
    merged = repo.land("issue-5")
    world = repo.world
    world.pull(22, pull_body(issue=5), 51, [head])
    world.close_merged(22, by=ANN)
    world.repo.pulls[22]["merge_commit_sha"] = merged
    ledger.record_merge(world.state, world.ctx, world.repo.pulls[22])

    repo.branch("revert-22")
    git(repo.root, "revert", "--no-edit", "-m", "1", merged)
    source = (repo.root / "bin/hello").read_text()
    repo.write("bin/hello", source.replace('VERSION = "0.0.0"', 'VERSION = "9.9.9"'))
    repo.commit("and one more thing")
    done = repo.run("no-regressions", "--reverts", "22")
    assert done.returncode == 1
    assert "the case smoke/version passes on main and fails here" in done.stdout


def test_record_prints_the_two_numbers_for_main(repo):
    shaped(repo)
    done = subprocess.run([sys.executable, "tools/checks.py", "record"], cwd=repo.root, capture_output=True, text=True, check=False)
    assert done.returncode == 0
    assert "- clauses satisfied: 1 of 2" in done.stdout
    assert "- cases passing: 2 of 3" in done.stdout
    assert "- cases pending: usage/name" in done.stdout


def test_the_checks_say_so_when_they_cannot_tell_what_the_change_is(repo):
    done = repo.run("issue-tests")
    assert done.returncode == 1 and "say what the change is" in done.stdout
    done = repo.run("issue-tests", "--issue", "99")
    assert done.returncode == 1 and "issue #99 is not marked ready in the ledger" in done.stdout


def test_the_checks_read_a_pull_request_from_the_event_file(repo, tmp_path):
    shaped(repo)
    repo.branch("issue-5")
    build_it(repo)
    repo.commit("greet by name")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 22, "body": pull_body(issue=5), "user": {"id": 51, "login": "eve"}, "head": {"sha": A1}}}))
    done = repo.run("issue-tests", "--event", str(event))
    assert done.returncode == 0, done.stdout + done.stderr
    stranger = tmp_path / "stranger.json"
    stranger.write_text(json.dumps({"pull_request": {"number": 23, "body": pull_body(issue=5), "user": {"id": 77, "login": "x"}, "head": {"sha": A1}}}))
    done = repo.run("no-regressions", "--event", str(stranger))
    assert done.returncode == 1 and "names no issue its owner has claimed" in done.stdout


def test_the_suite_pin_in_the_manifest_must_match_the_repository(repo):
    world = repo.world
    world.issue(6, shape_body(adds="Pin the suite.", files=("manifest.json", "suites/**", ".gitmodules")), CAT)
    world.say(6, BOB, "/ready")
    world.say(6, DAN, "/claim")
    repo.branch("issue-6")
    pinned, other = "1" * 40, "2" * 40
    git(repo.root, "update-index", "--add", "--cacheinfo", f"160000,{pinned},suites/example")
    manifest = (repo.root / "manifest.json").read_text()
    repo.write("manifest.json", manifest.replace('"suite": null', f'"suite": {{"path": "suites/example", "revision": "{other}"}}'))
    git(repo.root, "add", "manifest.json")
    git(repo.root, "commit", "-q", "-m", "pin the suite, wrongly")
    done = repo.run("issue-tests", "--issue", "6")
    assert done.returncode == 1
    assert "the manifest pins the suite at 222222222222, and the repository pins it at 111111111111" in done.stdout
    repo.write("manifest.json", manifest.replace('"suite": null', f'"suite": {{"path": "suites/example", "revision": "{pinned}"}}'))
    git(repo.root, "add", "manifest.json")
    git(repo.root, "commit", "-q", "-m", "pin the suite")
    done = repo.run("issue-tests", "--issue", "6")
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_checks_need_nothing_but_python_itself():
    # GitHub's runners may not have PyYAML. Only the steward's `start` and `sync` read the roster.
    code = "import sys; sys.modules['yaml'] = None; sys.path.insert(0, 'tools'); import checks, ledger; print('ok')"
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=False)
    assert done.stdout.strip() == "ok", done.stderr
    code = "import sys; sys.modules['yaml'] = None; sys.argv = ['x', '--only', 'smoke/']; import runpy; runpy.run_path('harness/run.py', run_name='__main__')"
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=False)
    assert '"smoke/version": "pass"' in done.stdout, done.stderr
