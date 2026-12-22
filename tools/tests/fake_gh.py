#!/usr/bin/env python3
"""A stand-in for the GitHub CLI. It answers `gh api PATH` from one JSON file.

GH_FAKE_DB names the file. GH_FAKE_LOG, if set, gets one line for every call.
Anything but a plain GET fails, so a test notices a tool that tries to write.

A test of the steward's visit sets GH_FAKE_WRITES to a file. The stand-in then
takes `gh api -X METHOD PATH -f key=value`, adds one JSON line to that file,
and closes an issue or adds a comment in the JSON file. A path that contains
the text of GH_FAKE_REFUSES fails, as a write GitHub does not allow.
"""
import json
import os
import re
import sys
from urllib.parse import parse_qs, urlsplit


def write(method, path, rest):
    fields = dict(pair.split("=", 1) for flag, pair in zip(rest[::2], rest[1::2]) if flag == "-f")
    refuses = os.environ.get("GH_FAKE_REFUSES")
    if refuses and refuses in path:
        print("fake gh: HTTP 403: Resource not accessible", file=sys.stderr)
        return 1
    with open(os.environ["GH_FAKE_WRITES"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"method": method, "path": path, **fields}) + "\n")
    with open(os.environ["GH_FAKE_DB"], encoding="utf-8") as handle:
        db = json.load(handle)
    if found := re.fullmatch(r"repos/[^/]+/[^/]+/issues/(\d+)/comments", path):
        at = "2026-12-22T23:00:00Z"
        db["comments"].append(
            {
                "id": 900000 + len(db["comments"]),
                "body": fields["body"],
                "created_at": at,
                "updated_at": at,
                "user": {"id": 91, "login": "opal"},
                "issue_url": f"https://api.github.com/repos/o/r/issues/{found.group(1)}",
            }
        )
    elif found := re.fullmatch(r"repos/[^/]+/[^/]+/issues/(\d+)", path):
        db["issues"][found.group(1)].update(fields)
    with open(os.environ["GH_FAKE_DB"], "w", encoding="utf-8") as handle:
        json.dump(db, handle)
    print("{}")
    return 0


def main(argv):
    log = os.environ.get("GH_FAKE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(" ".join(argv[1:]) + "\n")
    if len(argv) > 3 and argv[1:3] == ["api", "-X"] and os.environ.get("GH_FAKE_WRITES"):
        return write(argv[3], argv[4], argv[5:])
    if len(argv) != 3 or argv[1] != "api":
        print("fake gh: only `gh api PATH` is allowed", file=sys.stderr)
        return 1
    with open(os.environ["GH_FAKE_DB"], encoding="utf-8") as handle:
        db = json.load(handle)
    url = urlsplit(argv[2])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    found = re.fullmatch(r"repos/[^/]+/[^/]+/(.*)", url.path)
    if not found:
        print("fake gh: HTTP 404", file=sys.stderr)
        return 1
    route = found.group(1)

    def page(items):
        size, number = int(query.get("per_page", 30)), int(query.get("page", 1))
        return items[(number - 1) * size : number * size]

    try:
        if route == "issues/comments":
            answer = page(db["comments"])
        elif route == "issues":
            answer = page([i for i in db["issues"].values() if query.get("state", "open") in (i["state"], "all")])
        elif route == "pulls":
            answer = page([p for p in db["pulls"].values() if query.get("state") in (p["state"], "all")])
        elif m := re.fullmatch(r"issues/(\d+)/comments", route):
            answer = page([c for c in db["comments"] if c["issue_url"].endswith("/issues/" + m.group(1))])
        elif m := re.fullmatch(r"issues/(\d+)", route):
            answer = db["issues"][m.group(1)]
        elif m := re.fullmatch(r"pulls/(\d+)", route):
            answer = db["pulls"][m.group(1)]
        elif m := re.fullmatch(r"pulls/(\d+)/commits", route):
            answer = page([{"sha": sha} for sha in db["commits"][m.group(1)]])
        elif m := re.fullmatch(r"pulls/(\d+)/files", route):
            answer = page(db["files"].get(m.group(1), []))
        elif m := re.fullmatch(r"commits/([0-9a-f]+)/check-runs", route):
            runs = db["runs"].get(m.group(1), [])
            answer = {"total_count": len(runs), "check_runs": page(runs)}
        elif route == "actions/runs":
            runs = [r for r in db.get("workflow_runs", []) if query.get("head_sha") in (None, r["head_sha"])]
            answer = {"total_count": len(runs), "workflow_runs": page(runs)}
        else:
            raise KeyError(route)
    except KeyError:
        print("fake gh: HTTP 404", file=sys.stderr)
        return 1
    json.dump(answer, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
