#!/usr/bin/env python3
"""Check the layout of every text file git tracks.

Usage: python3 tools/format_check.py [FILE ...]

A file fails when it is not UTF-8, has a carriage return, has spaces or tabs
at the end of a line, or does not end with exactly one newline. With no
arguments, every tracked file is checked. This is the template's `make lint`:
it needs nothing installed. The team adds its language's formatter and linter
to `make lint` in its first upkeep change.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys


def problems_in(path: pathlib.Path) -> list[str]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return [f"{path}: cannot be read ({exc.__class__.__name__})"]
    if b"\0" in raw[:8000]:
        return []  # a binary file
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{path}: is not UTF-8"]
    found = []
    if "\r" in text:
        found.append(f"{path}: has carriage returns; use plain newlines")
    for number, line in enumerate(text.split("\n"), 1):
        if line != line.rstrip(" \t"):
            found.append(f"{path}:{number}: spaces or tabs at the end of the line")
    if text and not text.endswith("\n"):
        found.append(f"{path}: does not end with a newline")
    elif text.endswith("\n\n"):
        found.append(f"{path}: ends with more than one newline")
    return found


def tracked() -> list[pathlib.Path]:
    out = subprocess.run(["git", "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
    return [pathlib.Path(p) for p in out.split("\0") if p and pathlib.Path(p).is_file()]


def main(argv: list[str]) -> int:
    paths = [pathlib.Path(a) for a in argv[1:]] or tracked()
    found = [line for path in paths for line in problems_in(path)]
    for line in found:
        print(line)
    print(f"{len(paths)} file(s) checked, {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
