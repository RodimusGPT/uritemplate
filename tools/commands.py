"""Read a command from a comment.

A command is the first line of a comment and starts with a slash, such as
`/recommit`. In a closed test the line starts with the test owner it speaks
for, in square brackets: `[codex] /back`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

LINE_RE = re.compile(r"^(?:\[(?P<actor>[A-Za-z0-9-]{1,39})\]\s+)?/(?P<name>[a-z]+)(?:\s+(?P<arg>.*))?$")


@dataclass(frozen=True)
class Command:
    name: str
    argument: str = ""
    actor: str | None = None  # the test owner named in square brackets, if any


def parse(body: str | None) -> Command | None:
    """Return the command on the first line of a comment, or None."""
    if not body:
        return None
    first = body.lstrip().splitlines()[0].strip() if body.strip() else ""
    match = LINE_RE.match(first)
    if not match:
        return None
    return Command(match["name"], (match["arg"] or "").strip(), match["actor"])
