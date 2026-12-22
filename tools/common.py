"""Reading code shared by the checks and the ledger.

It reads five things: the file classes (tools/paths.json), the text of a pull
request, the text of an issue, the manifest with the spec, and a result file.
Nothing here talks to GitHub or changes a file.
"""
from __future__ import annotations

import json
import pathlib
import re
from dataclasses import dataclass, field

MAX_LINES = 400


class Malformed(ValueError):
    """A file does not have the layout it should have."""


MAX_POINTS = 3
CLAUSE_RE = re.compile(r"^C\d+(?:\.\d+)*$")
NO_RESPONSE = "_No response_"

# --- file classes -------------------------------------------------------------

SHAPE, UPKEEP, BUILD = "shape", "upkeep", "build"


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Turn a path pattern into a regular expression.

    `*` matches within one directory, `**` matches across directories, and
    `?` matches one character. A pattern always describes the whole path.
    """
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(r".*")
            i += 2
        elif pattern[i] == "*":
            out.append(r"[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append(r"[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches(pattern: str, path: str) -> bool:
    return bool(glob_to_regex(pattern).match(path))


def has_wildcard(pattern: str) -> bool:
    return "*" in pattern or "?" in pattern


def pattern_problem(pattern: str) -> str | None:
    """Why a file pattern in an issue cannot be used, or None if it can."""
    if not pattern or pattern != pattern.strip():
        return "it is empty or has spaces around it"
    if pattern.startswith(("/", "./")):
        return "it must be a path from the top of the repository, without a leading / or ./"
    if ".." in pattern.split("/"):
        return "it must not contain .."
    if "\\" in pattern:
        return "it must use / between directories"
    return None


@dataclass
class Paths:
    """The three lists in tools/paths.json."""

    shape: list[str]
    upkeep: list[str]
    uncounted: list[str]

    @classmethod
    def from_text(cls, text: str) -> Paths:
        data = json.loads(text)
        lists = []
        for key in ("shape", "upkeep", "uncounted"):
            value = data.get(key, [])
            if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
                raise Malformed(f"tools/paths.json: {key} must be a list of patterns")
            lists.append(value)
        return cls(*lists)

    @classmethod
    def load(cls, root: str | pathlib.Path = ".") -> Paths:
        return cls.from_text((pathlib.Path(root) / "tools" / "paths.json").read_text(encoding="utf-8"))

    def classify(self, path: str) -> str:
        """The class of a file: upkeep, shape, or build. Upkeep wins when both match."""
        if any(matches(p, path) for p in self.upkeep):
            return UPKEEP
        if any(matches(p, path) for p in self.shape):
            return SHAPE
        return BUILD

    def counted(self, path: str) -> bool:
        return not any(matches(p, path) for p in self.uncounted)


# --- the text of a pull request -----------------------------------------------

ISSUE_KIND, UPKEEP_KIND, REVERT_KIND = "issue", "upkeep", "revert"
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FIELD_RE = re.compile(r"^[ \t]*(Issue|Upkeep|Reverts|Agent|Model)[ \t]*:[ \t]*(.*?)[ \t]*$", re.IGNORECASE | re.MULTILINE)
_NUMBER_RE = re.compile(r"^#?(\d+)$")


@dataclass
class PullText:
    """What a pull request says about itself in its first lines."""

    kind: str | None = None  # issue, upkeep, or revert
    number: int | None = None  # the issue it builds, or the pull request it reverts
    reason: str = ""  # the reason an upkeep change gives
    agent: str = ""
    model: str = ""
    problems: list[str] = field(default_factory=list)


def parse_pull_text(body: str | None) -> PullText:
    """Read the Issue, Upkeep, Reverts, Agent, and Model lines of a pull request."""
    text = _COMMENT_RE.sub("", body or "")
    values: dict[str, str] = {}
    result = PullText()
    for match in _FIELD_RE.finditer(text):
        key = match.group(1).lower()
        value = match.group(2).strip()
        if key in values and values[key] and value and values[key] != value:
            result.problems.append(f"the text has two different {match.group(1).capitalize()} lines")
        values[key] = values.get(key) or value

    def number_of(key: str, label: str) -> int | None:
        raw = values.get(key, "")
        if raw in ("", "#"):
            return None
        found = _NUMBER_RE.match(raw)
        if not found:
            result.problems.append(f"the {label} line must hold one number, such as #12")
            return None
        return int(found.group(1))

    issue = number_of("issue", "Issue")
    reverts = number_of("reverts", "Reverts")
    upkeep = values.get("upkeep", "")
    filled = [k for k, v in ((ISSUE_KIND, issue), (UPKEEP_KIND, upkeep), (REVERT_KIND, reverts)) if v]
    if not filled and not result.problems:
        result.problems.append("the text names no issue: it needs an Issue, an Upkeep, or a Reverts line")
    elif len(filled) > 1:
        result.problems.append("the text fills in more than one of Issue, Upkeep, and Reverts")
    elif filled:
        result.kind = filled[0]
        result.number = issue if result.kind == ISSUE_KIND else reverts if result.kind == REVERT_KIND else None
        result.reason = upkeep if result.kind == UPKEEP_KIND else ""

    result.agent = values.get("agent", "")
    result.model = values.get("model", "")
    if not result.agent:
        result.problems.append("the Agent line is empty")
    if not result.model:
        result.problems.append("the Model line is empty")
    return result


# --- the text of an issue -----------------------------------------------------

BUILD_ISSUE, SHAPE_ISSUE = "build", "shape"
_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


@dataclass
class IssueSpec:
    """What an issue asks for, as the checks use it."""

    kind: str | None = None  # build or shape
    clause: str = ""
    cases: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    depends: list[int] = field(default_factory=list)
    points: int = 0
    adds: str = ""
    test_owner: str = ""
    problems: list[str] = field(default_factory=list)

    def record(self) -> dict:
        """The part the ledger keeps. A change to it needs a fresh /ready."""
        return {
            "kind": self.kind,
            "clause": self.clause,
            "cases": list(self.cases),
            "files": list(self.files),
            "depends": list(self.depends),
            "points": self.points,
        }


def _sections(body: str) -> dict[str, str]:
    """Split an issue made with a form into its answers, by question."""
    found: dict[str, str] = {}
    marks = list(_HEADING_RE.finditer(body))
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        answer = body[mark.end():end].strip()
        if answer == NO_RESPONSE:
            answer = ""
        found.setdefault(mark.group(1).strip().lower(), answer)
    return found


def _lines(answer: str) -> list[str]:
    """One entry per line, without list marks, code marks, or empty lines."""
    entries = []
    for line in answer.splitlines():
        line = line.strip()
        if line.startswith("```"):
            continue
        line = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line).strip().strip("`").strip()
        if line and line not in entries:
            entries.append(line)
    return entries


def parse_issue(body: str | None, paths: Paths | None = None) -> IssueSpec:
    """Read a build issue or a shape issue. Problems are listed, never raised."""
    answers = _sections((body or "").replace("\r\n", "\n"))
    spec = IssueSpec()
    is_build = "clause" in answers or "cases it must turn green" in answers
    is_shape = "what it adds" in answers
    if is_build == is_shape:
        spec.problems.append("the issue was not made with the build form or the shape form")
        return spec
    spec.kind = BUILD_ISSUE if is_build else SHAPE_ISSUE

    spec.files = _lines(answers.get("files it may change", ""))
    if not spec.files:
        spec.problems.append("it lists no files it may change")
    for pattern in spec.files:
        problem = pattern_problem(pattern)
        if problem:
            spec.problems.append(f"the file pattern {pattern!r} cannot be used: {problem}")

    spec.depends = sorted({int(n) for n in re.findall(r"#?(\d+)", answers.get("depends on", ""))})

    found = re.search(r"\d+", answers.get("points", ""))
    spec.points = int(found.group()) if found else 0
    if not 1 <= spec.points <= MAX_POINTS:
        spec.problems.append(f"it must carry 1 to {MAX_POINTS} points")

    owner = answers.get("test owner", "").strip().strip("[]`")
    if owner and not _OWNER_RE.match(owner):
        spec.problems.append("the test owner must be one name, as it is written in the roster")
    else:
        spec.test_owner = owner

    if spec.kind == BUILD_ISSUE:
        spec.clause = answers.get("clause", "").strip().strip("`")
        if not CLAUSE_RE.match(spec.clause):
            spec.problems.append("it must name one clause, such as C3")
        spec.cases = _lines(answers.get("cases it must turn green", ""))
        if not spec.cases:
            spec.problems.append("it names no cases it must turn green")
    else:
        spec.adds = answers.get("what it adds", "").strip()
        if not spec.adds:
            spec.problems.append("it does not say what it adds")

    if paths is not None:
        wanted = BUILD if spec.kind == BUILD_ISSUE else SHAPE
        for pattern in spec.files:
            if has_wildcard(pattern) or pattern_problem(pattern):
                continue
            actual = paths.classify(pattern)
            if actual != wanted:
                spec.problems.append(file_class_problem(spec.kind, pattern, actual))
    return spec


def file_class_problem(kind: str | None, path: str, actual: str) -> str:
    """The sentence that says why an issue of this kind cannot change this file."""
    if actual == UPKEEP:
        return f"{path} is a CI, harness, or dependency file, which only an upkeep pull request may change"
    if kind == BUILD_ISSUE:
        return f"{path} belongs to the spec, the cases, or the manifest, which a build issue never changes"
    return f"{path} is not part of the spec, the cases, or the manifest, and a shape issue changes nothing else"


# --- the manifest and the spec ------------------------------------------------


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    seen: dict = {}
    for key, value in pairs:
        if key in seen:
            raise Malformed(f"the key {key!r} appears twice")
        seen[key] = value
    return seen


@dataclass
class Manifest:
    """The reviewed list of required cases."""

    cases: dict[str, str]  # case ID -> the clause it proves
    excluded: dict[str, str]  # case ID -> why it is left out
    suite: dict | None = None

    @classmethod
    def from_text(cls, text: str) -> Manifest:
        data = json.loads(text, object_pairs_hook=_no_duplicates)
        if not isinstance(data, dict):
            raise Malformed("the manifest must be a mapping")
        unknown = set(data) - {"suite", "cases", "excluded"}
        if unknown:
            raise Malformed(f"the manifest has unknown keys: {', '.join(sorted(unknown))}")
        cases = data.get("cases", {})
        excluded = data.get("excluded", {})
        for name, mapping in (("cases", cases), ("excluded", excluded)):
            if not isinstance(mapping, dict) or not all(isinstance(v, str) for v in mapping.values()):
                raise Malformed(f"the manifest's {name} must map each case ID to a text")
        suite = data.get("suite")
        if suite is not None and not isinstance(suite, dict):
            raise Malformed("the manifest's suite must be null or a mapping")
        return cls(dict(cases), dict(excluded), suite)

    def problems(self, clauses: dict[str, str]) -> list[str]:
        """What is wrong with the manifest on its own and against the spec."""
        found = []
        for case_id, clause in sorted(self.cases.items()):
            if not CLAUSE_RE.match(clause):
                found.append(f"the case {case_id} names no clause")
            elif clause not in clauses:
                found.append(f"the case {case_id} names the clause {clause}, which the spec does not have")
        for case_id, reason in sorted(self.excluded.items()):
            if not reason.strip():
                found.append(f"the excluded case {case_id} gives no reason")
            if case_id in self.cases:
                found.append(f"the case {case_id} is both required and excluded")
        return found


_CLAUSE_HEADING_RE = re.compile(r"^#{2,6}[ \t]+(C\d+(?:\.\d+)*)\b[ \t]*[:.]?[ \t]*(.*?)[ \t]*$", re.MULTILINE)
_FENCE_RE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.DOTALL | re.MULTILINE)


def clauses(spec_text: str) -> dict[str, str]:
    """The clauses of a spec, by ID. A clause is a heading that starts with its ID."""
    found: dict[str, str] = {}
    for match in _CLAUSE_HEADING_RE.finditer(_FENCE_RE.sub("", spec_text)):
        found.setdefault(match.group(1), match.group(2))
    return found


def duplicate_clauses(spec_text: str) -> list[str]:
    seen: set[str] = set()
    twice = []
    for match in _CLAUSE_HEADING_RE.finditer(_FENCE_RE.sub("", spec_text)):
        if match.group(1) in seen and match.group(1) not in twice:
            twice.append(match.group(1))
        seen.add(match.group(1))
    return twice


# --- results ------------------------------------------------------------------

PASS, FAIL = "pass", "fail"


def load_results(path: str | pathlib.Path) -> dict[str, str]:
    """The status of every case a run reported."""
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, dict):
        raise Malformed("the result file has no cases")
    return {str(k): str(v) for k, v in cases.items()}


def satisfied(manifest: Manifest, results: dict[str, str]) -> tuple[list[str], list[str]]:
    """The clauses whose cases all pass, and the clauses that still wait."""
    by_clause: dict[str, list[str]] = {}
    for case_id, clause in manifest.cases.items():
        by_clause.setdefault(clause, []).append(case_id)
    done, waiting = [], []
    for clause in sorted(by_clause, key=clause_key):
        if all(results.get(c) == PASS for c in by_clause[clause]):
            done.append(clause)
        else:
            waiting.append(clause)
    return done, waiting


def clause_key(clause: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", clause))
