#!/usr/bin/env python3
"""Run every case and write one result for each.

Usage: python3 harness/run.py [--out FILE] [--only PREFIX] [--root DIR]

A case is a JSON file under cases/. Its ID is its path without the directory
and the ending: cases/smoke/version.json is the case smoke/version. A case
names the arguments and the input, and the output and exit code that count as
a pass:

    {"args": ["--version"], "stdin": "", "stdout": "hello 0.0.0\\n", "exit": 0}

"stderr" is compared only when the case gives it.

The command to run is in harness/config.json. Its first word is a path in the
repository when it has a slash, and otherwise a program that is looked up on
the PATH, such as python3.

The result file maps every case ID to "pass", "fail", or "error":

    {"cases": {"smoke/version": "pass"}, "details": {}}

"error" means the case could not be run, for example because its file is
damaged. The checks treat anything but "pass" and "fail" as no result.

The run exits 0 when it finished, whatever the cases did. A failing case is
not an error: a case whose clause is not built yet is expected to fail.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys


def load_config(root: pathlib.Path) -> dict:
    return json.loads((root / "harness" / "config.json").read_text(encoding="utf-8"))


def find_cases(root: pathlib.Path, cases_dir: str) -> dict[str, pathlib.Path]:
    """Every case file, by case ID. A team that adds a public suite extends this."""
    base = root / cases_dir
    found = {}
    for path in sorted(base.rglob("*.json")):
        case_id = path.relative_to(base).with_suffix("").as_posix()
        found[case_id] = path
    return found


def run_case(root: pathlib.Path, command: list[str], path: pathlib.Path, timeout: float) -> tuple[str, str]:
    """Return the status of one case and, unless it passed, a line that says why."""
    try:
        case = json.loads(path.read_text(encoding="utf-8"))
        args = case.get("args", [])
        stdin = case.get("stdin", "")
        want_out = case["stdout"]
        want_exit = case.get("exit", 0)
        want_err = case.get("stderr")
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise TypeError("args must be a list of strings")
        if not isinstance(stdin, str) or not isinstance(want_out, str) or not isinstance(want_exit, int):
            raise TypeError("stdin and stdout must be strings, and exit a whole number")
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        return "error", f"the case file cannot be read: {exc.__class__.__name__}: {exc}"

    try:
        done = subprocess.run(
            [*command, *args],
            input=stdin.encode("utf-8"),
            capture_output=True,
            cwd=root,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "fail", f"no answer within {timeout:g} seconds"
    except OSError as exc:
        return "fail", f"the program could not be started: {exc.__class__.__name__}"

    out = done.stdout.decode("utf-8", errors="replace")
    err = done.stderr.decode("utf-8", errors="replace")
    if done.returncode != want_exit:
        return "fail", f"exit code {done.returncode}, expected {want_exit}"
    if out != want_out:
        return "fail", "the output differs from the expected output"
    if want_err is not None and err != want_err:
        return "fail", "the error output differs from the expected error output"
    return "pass", ""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run every case and write one result for each.")
    parser.add_argument("--out", help="write the results to this file instead of standard output")
    parser.add_argument("--only", default="", help="run only the cases whose ID starts with this")
    parser.add_argument("--root", default=".", help="the repository to run in")
    args = parser.parse_args(argv[1:])

    root = pathlib.Path(args.root).resolve()
    config = load_config(root)
    first, *rest = config["command"]
    command = [str(root / first) if "/" in first else first, *rest]
    timeout = float(config.get("timeout_seconds", 10))

    cases: dict[str, str] = {}
    details: dict[str, str] = {}
    for case_id, path in find_cases(root, config.get("cases_dir", "cases")).items():
        if not case_id.startswith(args.only):
            continue
        status, why = run_case(root, command, path, timeout)
        cases[case_id] = status
        if why:
            details[case_id] = why

    text = json.dumps({"cases": cases, "details": details}, indent=2, sort_keys=True) + "\n"
    if args.out:
        pathlib.Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)

    passed = sum(1 for s in cases.values() if s == "pass")
    print(f"{passed} of {len(cases)} case(s) pass", file=sys.stderr)
    for case_id in sorted(details):
        print(f"  {cases[case_id]}: {case_id}: {details[case_id]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
