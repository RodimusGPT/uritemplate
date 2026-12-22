"""The harness: one result for every case, and nothing counted as a pass that is not one."""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

import pytest
from conftest import ROOT

PROGRAM = '''#!/usr/bin/env python3
import sys, time
args = sys.argv[1:]
if args == ["sleep"]:
    time.sleep(5)
if args == ["echo"]:
    sys.stdout.write(sys.stdin.read())
    sys.exit(0)
if args == ["warn"]:
    sys.stderr.write("careful\\n")
    print("done")
    sys.exit(0)
print("ok")
sys.exit(3 if args == ["three"] else 0)
'''


@pytest.fixture
def system(tmp_path: pathlib.Path) -> pathlib.Path:
    (tmp_path / "harness").mkdir()
    (tmp_path / "harness/run.py").write_text((ROOT / "harness/run.py").read_text())
    (tmp_path / "harness/config.json").write_text('{"command": ["bin/tool"], "cases_dir": "cases", "timeout_seconds": 1}')
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/tool").write_text(PROGRAM)
    (tmp_path / "bin/tool").chmod(0o755)
    return tmp_path


def case(system: pathlib.Path, case_id: str, **fields) -> None:
    path = system / "cases" / f"{case_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fields))


def run(system: pathlib.Path, *args: str) -> tuple[dict, subprocess.CompletedProcess]:
    done = subprocess.run([sys.executable, "harness/run.py", *args], cwd=system, capture_output=True, text=True, check=False)
    return (json.loads(done.stdout) if done.stdout else {}), done


def test_the_starter_runs_even_when_its_executable_bit_was_lost(tmp_path):
    """Files uploaded through a browser lose the bit, and the template must still pass its one case."""
    for name in ("harness", "bin", "cases"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "bin/hello").chmod(0o644)
    results, done = run(tmp_path)
    assert done.returncode == 0 and results["cases"] == {"smoke/version": "pass"}, done.stderr


def test_a_case_passes_only_when_output_and_exit_code_both_match(system):
    case(system, "a/right", args=[], stdin="", stdout="ok\n", exit=0)
    case(system, "a/wrong-output", args=[], stdin="", stdout="OK\n", exit=0)
    case(system, "a/wrong-exit", args=["three"], stdin="", stdout="ok\n", exit=0)
    case(system, "a/right-exit", args=["three"], stdin="", stdout="ok\n", exit=3)
    results, done = run(system)
    assert done.returncode == 0
    assert results["cases"] == {"a/right": "pass", "a/wrong-output": "fail", "a/wrong-exit": "fail", "a/right-exit": "pass"}
    assert results["details"] == {
        "a/wrong-output": "the output differs from the expected output",
        "a/wrong-exit": "exit code 3, expected 0",
    }


def test_input_is_passed_and_error_output_is_compared_only_when_given(system):
    case(system, "io/echo", args=["echo"], stdin="line\n", stdout="line\n", exit=0)
    case(system, "io/warn-ignored", args=["warn"], stdin="", stdout="done\n", exit=0)
    case(system, "io/warn-right", args=["warn"], stdin="", stdout="done\n", exit=0, stderr="careful\n")
    case(system, "io/warn-wrong", args=["warn"], stdin="", stdout="done\n", exit=0, stderr="")
    results, _ = run(system)
    assert results["cases"] == {"io/echo": "pass", "io/warn-ignored": "pass", "io/warn-right": "pass", "io/warn-wrong": "fail"}


def test_a_case_that_hangs_fails(system):
    case(system, "slow/one", args=["sleep"], stdin="", stdout="ok\n", exit=0)
    results, _ = run(system)
    assert results["cases"] == {"slow/one": "fail"}
    assert results["details"]["slow/one"] == "no answer within 1 seconds"


def test_a_damaged_case_gives_an_error_never_a_pass(system):
    (system / "cases/bad").mkdir(parents=True)
    (system / "cases/bad/json.json").write_text("{ not json")
    case(system, "bad/no-output", args=[])
    case(system, "bad/args", args="--version", stdout="ok\n")
    case(system, "bad/list", args=[1, 2], stdout="ok\n")
    results, done = run(system)
    assert done.returncode == 0
    assert set(results["cases"].values()) == {"error"} and len(results["cases"]) == 4


def test_a_program_that_is_missing_fails_every_case(system):
    (system / "bin/tool").unlink()
    case(system, "a/one", args=[], stdin="", stdout="ok\n", exit=0)
    results, done = run(system)
    assert done.returncode == 0 and results["cases"] == {"a/one": "fail"}


def test_only_runs_the_cases_under_a_prefix_and_out_writes_a_file(system):
    case(system, "smoke/one", args=[], stdin="", stdout="ok\n", exit=0)
    case(system, "other/one", args=[], stdin="", stdout="ok\n", exit=0)
    results, _ = run(system, "--only", "smoke/")
    assert results["cases"] == {"smoke/one": "pass"}
    _, done = run(system, "--out", "results.json")
    assert done.stdout == "" and json.loads((system / "results.json").read_text())["cases"] == {"other/one": "pass", "smoke/one": "pass"}
    assert "2 of 2 case(s) pass" in done.stderr


def test_the_template_passes_its_own_smoke_test():
    done = subprocess.run([sys.executable, "harness/run.py", "--only", "smoke/"], cwd=ROOT, capture_output=True, text=True, check=False)
    assert json.loads(done.stdout)["cases"] == {"smoke/version": "pass"}
