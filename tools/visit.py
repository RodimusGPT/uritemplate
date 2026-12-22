#!/usr/bin/env python3
"""One visit by the steward: record what was posted, publish the ledger, and say what waits.

Usage:
  python3 tools/visit.py --roster DIR --repo OWNER/NAME [--approve] [--dry-run] [--message TEXT] [--footer TEXT]

Run it in your clone of the system's repository, with the ledger branch
checked out in ledger/, as STEWARD.md describes. In order, it:

  1. fetches main, and pulls the ledger and the roster's repository;
  2. records every new command and merge in the ledger, as `ledger.py sync` does;
  3. commits the new lines and pushes the ledger branch;
  4. runs again the failed checks that ran before the ledger had their claim;
  5. updates a branch that is ready to merge and only behind main;
  6. closes each issue whose pull request has merged;
  7. prints what waits now, and on whom, as `waits.py` does.

--approve also approves the workflow runs that GitHub holds for a new
contributor. It approves them only for a pull request that changes no CI,
harness, or tool file. Any other one is left for you to read first.

It never merges and never rules on an objection: those stay with you.
--dry-run does steps 1, 2, and 7, and changes nothing. --message sets the text
of the ledger's commit. --footer puts a text under each comment the visit
posts, for a steward who has to mark what a tool wrote in their name.

It writes to GitHub only through `gh api`, with the account the GitHub CLI is
signed in to.
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import common
import gh
import gitio
import ledger
import waits

COMMIT_MESSAGE = "Record the commands since the last visit"


class Stopped(Exception):
    """The visit cannot go on. The message says why."""


def write(method: str, path: str, **fields: str) -> None:
    """One write to GitHub. Every write this tool makes goes through here."""
    command = ["gh", "api", "-X", method, path]
    for key, value in fields.items():
        command += ["-f", f"{key}={value}"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise gh.GitHubError(f"the GitHub CLI (gh) could not be started: {exc}") from exc
    if done.returncode != 0:
        raise gh.GitHubError(f"gh api -X {method} {path} failed: {(done.stderr or done.stdout).strip()[:300]}")


def update_checkouts(ledger_dir: str, roster_dir: str) -> list[str]:
    """Bring main, the ledger, and the roster up to date. Returns what could not be updated and does not matter."""
    notes: list[str] = []
    top = gitio.run(["rev-parse", "--show-toplevel"], ledger_dir, ok=(0, 128))
    if top.returncode != 0 or pathlib.Path(top.stdout.strip()).resolve() != pathlib.Path(ledger_dir).resolve():
        raise Stopped(f"{ledger_dir} is not a checkout of the ledger branch. STEWARD.md says how to make one.")
    try:
        gitio.run(["fetch", "--quiet", "origin", "main"])
    except gitio.GitError as exc:
        raise Stopped(f"{exc}\nmain could not be fetched from origin.") from exc
    branch = gitio.run(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    if branch == "main":
        if gitio.run(["merge", "--quiet", "--ff-only", "origin/main"], ok=(0, 1, 128)).returncode != 0:
            notes.append("Your main could not be moved up to origin/main. The tools ran as they are here.")
    else:
        notes.append(f"You are on the branch {branch}, not on main. The tools ran as they are here.")
    try:
        gitio.run(["pull", "--quiet", "--ff-only"], ledger_dir)
    except gitio.GitError as exc:
        raise Stopped(f"{exc}\nThe ledger in {ledger_dir} could not be updated, so nothing was recorded.") from exc
    top = gitio.run(["rev-parse", "--show-toplevel"], roster_dir, ok=(0, 128))
    if top.returncode == 0 and gitio.run(["pull", "--quiet", "--ff-only"], top.stdout.strip(), ok=(0, 1, 128)).returncode != 0:
        notes.append("The roster's repository could not be pulled. The roster was read as it is here.")
    return notes


def publish(ledger_dir: str, name: str, message: str) -> None:
    gitio.run(["add", name], ledger_dir)
    gitio.run(["commit", "--quiet", "-m", message], ledger_dir)
    try:
        gitio.run(["push", "--quiet"], ledger_dir)
    except gitio.GitError as exc:
        raise Stopped(f"{exc}\nThe new lines are committed in {ledger_dir} and not published. Push that branch, then visit again.") from exc


def changes_upkeep(ctx: ledger.Context, number: int) -> list[str]:
    """The CI, harness, and tool files a pull request changes."""
    if ctx.paths is None:
        return ["(tools/paths.json could not be read)"]
    names = [f["filename"] for f in ctx.repo.pull_files(number)]  # type: ignore[attr-defined]
    return [name for name in names if ctx.paths.classify(name) == common.UPKEEP]


def act_on_pull(pull: dict, ctx: ledger.Context, repo_name: str, approve: bool) -> str | None:
    """Do what one pull request needs, if it needs no judgement. Returns a sentence, and updates `pull` to match."""
    number = pull["number"]
    if pull["state"] == "checks-early":
        for run in pull["runs"]:
            write("POST", f"repos/{repo_name}/actions/runs/{run}/rerun-failed-jobs")
        pull.update(waits.wait("checks-running", waits.GITHUB, "its failed checks were started again"))
        return f"#{number}: started the failed checks again, because they ran before the ledger had their claim"
    if pull["state"] == "behind":
        write("PUT", f"repos/{repo_name}/pulls/{number}/update-branch", expected_head_sha=pull["head"])
        pull.update(waits.wait("checks-running", waits.GITHUB, "its branch was updated from main, and its checks run again"))
        return f"#{number}: updated its branch from main. Its checks run again, and its confirmations stand"
    if pull["state"] == "needs-approval" and approve:
        upkeep = changes_upkeep(ctx, number)
        if upkeep:
            pull["why"] += f". Read it first: it changes {', '.join(upkeep)}"
            return None
        for run in pull["runs"]:
            write("POST", f"repos/{repo_name}/actions/runs/{run}/approve")
        pull.update(waits.wait("checks-running", waits.GITHUB, "its workflow run was approved, and its checks run"))
        return f"#{number}: approved its held workflow run. It changes no CI, harness, or tool file"
    return None


def act(data: dict, ctx: ledger.Context, repo_name: str, approve: bool, footer: str = "") -> list[str]:
    """Do the steps that need no judgement. Returns one sentence for each, and updates `data` to match.

    A step that GitHub refuses is reported and left for the steward. The others still happen.
    """
    done: list[str] = []
    for pull in data["pulls"]:
        try:
            sentence = act_on_pull(pull, ctx, repo_name, approve)
        except gh.GitHubError as exc:
            sentence = f"#{pull['number']}: NOT DONE, and left for you: {exc}"
        if sentence:
            done.append(sentence)
    for issue in list(data["issues"]):
        if issue["state"] != "merged-open":
            continue
        number, merged_in = issue["number"], issue["merged_in"]
        try:
            write("POST", f"repos/{repo_name}/issues/{number}/comments", body=f"Merged in #{merged_in}." + (f"\n\n{footer}" if footer else ""))
            write("PATCH", f"repos/{repo_name}/issues/{number}", state="closed")
        except gh.GitHubError as exc:
            done.append(f"#{number}: NOT CLOSED, and left for you: {exc}")
            continue
        done.append(f"#{number}: closed, because #{merged_in} merged")
        data["issues"].remove(issue)
    return done


def visit(args: argparse.Namespace) -> int:
    path = pathlib.Path(args.ledger)
    if not path.exists():
        raise Stopped(f"{path} is not here. STEWARD.md says how to check the ledger branch out.")
    for note in update_checkouts(str(path.parent), args.roster):
        print(note)
    state = ledger.State.load(path)
    if state.system is None:
        raise Stopped(f"{path} has no start line. A system starts with `ledger.py start`.")
    ctx = ledger._context(ledger._roster(args.roster), args.repo)
    now = ledger.parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    waiting: list[ledger.Comment] = []
    added = ledger.sync(state, ctx, now, waiting)

    print(f"Recorded {len(added)} new line(s)" + (":" if added else "."))
    for line in added:
        print(f"  {ledger.describe_line(line)}")
    for comment in waiting:
        print(f"  WAITING on #{comment.number} by {comment.login}: the account is not on the roster yet")
    if added and not args.dry_run:
        ledger._write(path, added)
        publish(str(path.parent), path.name, args.message)
        print("The ledger is published.")

    open_pulls = [f"pull/{item['number']}/head" for item in ctx.repo.open_issues() if "pull_request" in item]  # type: ignore[attr-defined]
    gitio.run(["fetch", "--quiet", "origin", "main", *open_pulls], ok=(0, 1, 128))
    data = waits.collect(state, ctx, args.repo, waits.recorded_by_git(args.ledger))
    if not args.dry_run:
        done = act(data, ctx, args.repo, args.approve, args.footer)
        if done:
            print("\nDone on this visit:")
            for sentence in done:
                print(f"  {sentence}")
    print()
    sys.stdout.write(waits.render(data))
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="One visit by the steward: record, publish, and say what waits.")
    parser.add_argument("--roster", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--ledger", default=ledger.DEFAULT_LEDGER)
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--message", default=COMMIT_MESSAGE)
    parser.add_argument("--footer", default="")
    parser.add_argument("--now")
    args = parser.parse_args(argv[1:])
    try:
        return visit(args)
    except (Stopped, gh.GitHubError, gitio.GitError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
