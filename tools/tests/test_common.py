"""File classes, the text of pull requests and issues, the manifest, and the spec."""
from __future__ import annotations

import common
import pytest
from conftest import ROOT, STARTER, build_body, pull_body, shape_body

PATHS = common.Paths.load(ROOT)


# --- file classes


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("SPEC.md", "SPEC.md", True),
        ("SPEC.md", "docs/SPEC.md", False),
        ("cases/**", "cases/smoke/version.json", True),
        ("cases/**", "cases", False),
        ("cases/*", "cases/a.json", True),
        ("cases/*", "cases/a/b.json", False),
        ("**/package.json", "package.json", True),
        ("**/package.json", "web/app/package.json", True),
        ("**/package.json", "web/package.json.bak", False),
        ("src/*.py", "src/a.py", True),
        ("src/*.py", "src/a/b.py", False),
        ("src/?.py", "src/a.py", True),
        ("src/a.py", "src/aXpy", False),
        ("src/**/x.py", "src/x.py", True),
        ("src/**/x.py", "src/a/b/x.py", True),
    ],
)
def test_patterns(pattern, path, expected):
    assert common.matches(pattern, path) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("SPEC.md", "shape"),
        ("manifest.json", "shape"),
        ("cases/smoke/version.json", "shape"),
        ("suites/uritemplate-test", "shape"),
        (".gitmodules", "shape"),
        (".github/workflows/checks.yml", "upkeep"),
        ("harness/run.py", "upkeep"),
        ("tools/checks.py", "upkeep"),
        ("tools/paths.json", "upkeep"),
        ("Makefile", "upkeep"),
        ("web/package.json", "upkeep"),
        ("go.sum", "upkeep"),
        ("LICENSE", "upkeep"),
        ("bin/hello", "build"),
        ("src/main.go", "build"),
        ("README.md", "build"),
    ],
)
def test_classes(path, expected):
    assert PATHS.classify(path) == expected


def test_every_file_of_the_template_has_the_class_its_rules_need():
    # The checks, the harness, and the workflows must never be open to an issue.
    for path in ("tools/ledger.py", "tools/common.py", ".github/workflows/scope.yml", "harness/config.json", "CONTRIBUTING.md"):
        assert PATHS.classify(path) == "upkeep", path


def test_lock_files_and_the_licence_text_are_not_counted():
    assert not PATHS.counted("web/package-lock.json")
    assert PATHS.counted("web/package.json")
    assert PATHS.counted("bin/hello")
    assert not PATHS.counted("LICENSE")
    assert PATHS.classify("LICENSE") == "upkeep"
    assert PATHS.counted("docs/LICENSE")


@pytest.mark.parametrize("pattern", ["/abs", "./rel", "a/../b", "a\\b", " a", ""])
def test_bad_patterns(pattern):
    assert common.pattern_problem(pattern)


# --- the text of a pull request


def test_pull_text_for_an_issue():
    text = common.parse_pull_text(pull_body(issue=12))
    assert (text.kind, text.number, text.agent, text.model, text.problems) == ("issue", 12, "some-agent", "some-model", [])


def test_pull_text_for_upkeep_and_revert():
    upkeep = common.parse_pull_text(pull_body(upkeep="add the Go toolchain"))
    assert (upkeep.kind, upkeep.reason, upkeep.number) == ("upkeep", "add the Go toolchain", None)
    revert = common.parse_pull_text(pull_body(reverts=7))
    assert (revert.kind, revert.number) == ("revert", 7)


def test_pull_text_must_name_exactly_one_kind():
    none = common.parse_pull_text(pull_body())
    assert none.kind is None and "names no issue" in none.problems[0]
    two = common.parse_pull_text(pull_body(issue=3, reverts=4))
    assert two.kind is None and "more than one" in two.problems[0]


def test_pull_text_needs_agent_and_model():
    text = common.parse_pull_text(pull_body(issue=3, agent="", model=""))
    assert text.kind == "issue"
    assert text.problems == ["the Agent line is empty", "the Model line is empty"]


def test_pull_text_ignores_comments_and_tolerates_layout():
    body = "<!-- Issue: #99 -->\n  issue :  12  \nAGENT: a\nModel: m\n"
    text = common.parse_pull_text(body)
    assert (text.kind, text.number, text.problems) == ("issue", 12, [])


def test_pull_text_rejects_a_line_that_is_not_a_number():
    text = common.parse_pull_text("Issue: the one about parsing\nAgent: a\nModel: m\n")
    assert text.kind is None and "one number" in text.problems[0]


def test_pull_text_rejects_two_different_issue_lines():
    text = common.parse_pull_text("Issue: #1\nIssue: #2\nAgent: a\nModel: m\n")
    assert any("two different" in p for p in text.problems)


def test_empty_pull_text():
    assert common.parse_pull_text(None).kind is None


# --- the text of an issue


def test_build_issue():
    spec = common.parse_issue(build_body(depends="#4, #7", points=3), PATHS)
    assert spec.problems == []
    assert spec.record() == {
        "kind": "build",
        "clause": "C2",
        "cases": ["usage/unknown"],
        "files": ["bin/hello"],
        "depends": [4, 7],
        "points": 3,
    }


def test_shape_issue():
    spec = common.parse_issue(shape_body(), PATHS)
    assert spec.problems == []
    assert spec.kind == "shape" and spec.files == ["SPEC.md", "manifest.json", "cases/usage/*"]


def test_issue_lists_may_use_marks():
    body = build_body(cases=("- `usage/unknown`", "* usage/empty", "1. usage/help"), files=("- `bin/hello`",))
    spec = common.parse_issue(body, PATHS)
    assert spec.cases == ["usage/unknown", "usage/empty", "usage/help"]
    assert spec.files == ["bin/hello"]


def test_issue_that_was_not_made_with_a_form():
    assert "not made with" in common.parse_issue("Please build the thing.", PATHS).problems[0]
    assert "not made with" in common.parse_issue(None, PATHS).problems[0]


def test_build_issue_cannot_list_the_spec_the_cases_or_the_manifest():
    for path in ("SPEC.md", "manifest.json", "cases/smoke/version.json"):
        problems = common.parse_issue(build_body(files=("bin/hello", path)), PATHS).problems
        assert any("a build issue never changes" in p for p in problems), path


def test_shape_issue_lists_nothing_else():
    problems = common.parse_issue(shape_body(files=("SPEC.md", "bin/hello")), PATHS).problems
    assert any("a shape issue changes nothing else" in p for p in problems)


def test_no_issue_can_list_ci_harness_or_dependency_files():
    for body in (build_body(files=("tools/checks.py",)), shape_body(files=(".github/workflows/checks.yml",))):
        assert any("only an upkeep pull request" in p for p in common.parse_issue(body, PATHS).problems)


def test_incomplete_issues():
    assert any("names no cases" in p for p in common.parse_issue(build_body(cases=()), PATHS).problems)
    assert any("lists no files" in p for p in common.parse_issue(build_body(files=()), PATHS).problems)
    assert any("1 to 3 points" in p for p in common.parse_issue(build_body(points=5), PATHS).problems)
    assert any("one clause" in p for p in common.parse_issue(build_body(clause="the parser"), PATHS).problems)
    assert any("does not say what it adds" in p for p in common.parse_issue(shape_body(adds="_No response_"), PATHS).problems)


def test_a_change_to_the_notes_does_not_change_the_record():
    before = common.parse_issue(build_body(), PATHS).record()
    after = common.parse_issue(build_body().replace("_No response_\n\n### Test owner", "A hint.\n\n### Test owner"), PATHS).record()
    assert before == after


def test_a_change_to_the_cases_or_files_changes_the_record():
    before = common.parse_issue(build_body(), PATHS).record()
    assert common.parse_issue(build_body(cases=("usage/unknown", "usage/more")), PATHS).record() != before
    assert common.parse_issue(build_body(files=("bin/hello", "bin/other")), PATHS).record() != before


def test_test_owner_is_read():
    assert common.parse_issue(build_body(owner="alpha"), PATHS).test_owner == "alpha"
    assert common.parse_issue(build_body(owner="[alpha]"), PATHS).test_owner == "alpha"
    assert any("one name" in p for p in common.parse_issue(build_body(owner="alpha and bravo"), PATHS).problems)


# --- the manifest and the spec


def test_manifest_reads_and_checks():
    manifest = common.Manifest.from_text('{"suite": null, "cases": {"a/b": "C1", "a/c": "C9", "a/d": "none"}, "excluded": {"a/e": "", "a/b": "why"}}')
    problems = manifest.problems({"C1": "x"})
    assert "the case a/c names the clause C9, which the spec does not have" in problems
    assert "the case a/d names no clause" in problems
    assert "the excluded case a/e gives no reason" in problems
    assert "the case a/b is both required and excluded" in problems


def test_manifest_refuses_a_key_that_appears_twice():
    with pytest.raises(common.Malformed, match="appears twice"):
        common.Manifest.from_text('{"cases": {"a": "C1", "a": "C2"}, "excluded": {}}')


def test_manifest_refuses_unknown_keys_and_wrong_types():
    with pytest.raises(common.Malformed, match="unknown keys"):
        common.Manifest.from_text('{"cases": {}, "excluded": {}, "extra": 1}')
    with pytest.raises(common.Malformed):
        common.Manifest.from_text('{"cases": ["a"], "excluded": {}}')


def manifest_and_clauses(root):
    return common.Manifest.from_text((root / "manifest.json").read_text()), common.clauses((root / "SPEC.md").read_text())


def test_this_repositorys_manifest_fits_its_spec():
    manifest, clauses = manifest_and_clauses(ROOT)
    assert manifest.problems(clauses) == []


def test_the_starter_has_one_clause_and_one_case():
    manifest, clauses = manifest_and_clauses(STARTER)
    assert clauses == {"C1": "The version"}
    assert manifest.cases == {"smoke/version": "C1"}


@pytest.mark.skipif("**This repository is the template.**" not in (ROOT / "README.md").read_text(encoding="utf-8"), reason="a system's own files have moved on")
def test_the_starter_is_what_the_template_holds():
    files = [path.relative_to(STARTER) for path in STARTER.rglob("*") if path.is_file()]
    assert len(files) == 6
    for path in files:
        assert (STARTER / path).read_bytes() == (ROOT / path).read_bytes(), f"{path} changed: copy it to tools/tests/starter/"


def test_clauses_are_headings_and_code_blocks_are_skipped():
    text = "# Spec\n\n### C1: One\n\n```\n### C7: not a clause\n```\n\n#### C2.1 Two\n\n## Notes\n\nC3 is only mentioned.\n"
    assert common.clauses(text) == {"C1": "One", "C2.1": "Two"}
    assert common.duplicate_clauses(text + "\n### C1: Again\n") == ["C1"]


def test_satisfied_needs_every_case_of_a_clause():
    manifest = common.Manifest({"a": "C1", "b": "C1", "c": "C2", "d": "C10"}, {})
    done, waiting = common.satisfied(manifest, {"a": "pass", "b": "fail", "c": "pass", "d": "pass"})
    assert (done, waiting) == (["C2", "C10"], ["C1"])


def test_results_file(tmp_path):
    path = tmp_path / "r.json"
    path.write_text('{"cases": {"a": "pass", "b": "fail"}, "details": {}}')
    assert common.load_results(path) == {"a": "pass", "b": "fail"}
    path.write_text('{"nothing": 1}')
    with pytest.raises(common.Malformed):
        common.load_results(path)


# --- the forms and the template that ship with the repository


def rendered(form_name: str, answers: dict[str, str]) -> str:
    """An issue as GitHub writes it from a form: a heading for each question, then the answer."""
    import yaml

    form = yaml.safe_load((ROOT / ".github/ISSUE_TEMPLATE" / f"{form_name}.yml").read_text())
    body = ""
    for element in form["body"]:
        if element["type"] != "markdown":
            body += f"### {element['attributes']['label']}\n\n{answers.get(element['id']) or '_No response_'}\n\n"
    return body


def test_the_build_form_gives_an_issue_the_tools_can_read():
    body = rendered("build", {"clause": "C3", "cases": "a/one\na/two", "files": "src/a.py", "depends": "#4", "points": "2"})
    spec = common.parse_issue(body, PATHS)
    assert spec.problems == []
    assert spec.record() == {"kind": "build", "clause": "C3", "cases": ["a/one", "a/two"], "files": ["src/a.py"], "depends": [4], "points": 2}


def test_the_shape_form_gives_an_issue_the_tools_can_read():
    body = rendered("shape", {"adds": "Clause C3.", "files": "SPEC.md\nmanifest.json\ncases/a/*", "points": "1", "owner": "alpha"})
    spec = common.parse_issue(body, PATHS)
    assert spec.problems == [] and spec.kind == "shape" and spec.test_owner == "alpha"


def test_a_form_left_empty_is_refused_field_by_field():
    problems = common.parse_issue(rendered("build", {}), PATHS).problems
    assert len(problems) == 4  # no files, no points, no clause, no cases


def test_the_examples_in_the_contributor_guide_are_read_as_it_says():
    """CONTRIBUTING.md shows an issue written without the form, and the five lines of a pull request."""
    guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    issue = guide.split("```\n### Clause", 1)[1].split("```", 1)[0]
    spec = common.parse_issue("### Clause" + issue, PATHS)
    assert spec.problems == []
    assert spec.record() == {
        "kind": "build",
        "clause": "C3",
        "cases": ["expand/simple-string", "expand/reserved"],
        "files": ["src/expand.py"],
        "depends": [4],
        "points": 2,
    }
    shape = "### What it adds\n\nClause C4.\n\n### Files it may change\n\nSPEC.md\n" + issue.split("src/expand.py", 1)[1] + "\n### Test owner\n\ncodex\n"
    spec = common.parse_issue(shape, PATHS)
    assert (spec.kind, spec.problems, spec.test_owner) == ("shape", [], "codex")
    lines = guide.split("```\nIssue: #12", 1)[1].split("```", 1)[0]
    text = common.parse_pull_text("Issue: #12" + lines)
    assert (text.kind, text.number, text.problems) == ("issue", 12, []) and text.agent and text.model


def test_the_pull_request_template_names_nothing_until_it_is_filled_in():
    template = (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text()
    assert common.parse_pull_text(template).kind is None
    filled = template.replace("Issue: #", "Issue: #12").replace("Agent:", "Agent: an-agent").replace("Model:", "Model: a-model")
    text = common.parse_pull_text(filled)
    assert (text.kind, text.number, text.agent, text.model, text.problems) == ("issue", 12, "an-agent", "a-model", [])
    upkeep = common.parse_pull_text(template.replace("Upkeep:", "Upkeep: pin the checkout action").replace("Agent:", "Agent: none").replace("Model:", "Model: none"))
    assert (upkeep.kind, upkeep.problems) == ("upkeep", [])
