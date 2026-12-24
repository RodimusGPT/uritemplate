#!/usr/bin/env python3
"""Say what every open issue and pull request waits for, and on whom.

Usage:
  python3 tools/waits.py --repo OWNER/NAME [--json] [--ledger FILE]

It reads the ledger and GitHub, and changes nothing. For each open issue and
each open pull request it names who has to act next:

  the steward   a visit that records commands, an approval, a ruling, a merge
  an owner      a builder who has to build or fix, or the writer of an issue
  confirmers    a /ready or a /confirm from an owner who may give one
  anyone        an issue that is free to claim
  GitHub        checks that have not finished

--json prints the same facts as data. tools/visit.py reads them, and so does
the script that gives the agents their turns in a closed test.

Run it in a clone of the system's own repository, where `origin` is that
repository. It reads the ledger from ledger/ledger.jsonl, or from the ledger
branch as last fetched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands
import common
import gh
import gitio
import ledger

STEWARD, GITHUB, ANYONE, CONFIRMERS, AUTHOR, NOBODY = "steward", "github", "anyone", "confirmers", "author", "nobody"
# The checks that read the ledger. One of these can fail only because it ran too early.
LEDGER_CHECKS = ("Scope", "Issue tests", "No regressions")
RUNNING = ("queued", "in_progress", "waiting", "requested", "pending")
UNKNOWN = "unknown"  # GitHub's answer while it still works out whether a branch can merge
LOOKS, PAUSE = 3, 2.0  # how often such a pull request is read again, and the seconds between


def wait(state: str, who: str, why: str) -> dict:
    return {"state": state, "who": who, "why": why}


def owner_named(state: ledger.State, account_id: int, login: str) -> str:
    """The owner an account belongs to, as the ledger knows it, or the login with an @."""
    for record in state.owners.values():
        if not record.get("test") and any(a["id"] == account_id for a in record["accounts"]):
            return record["name"]
    return f"@{login}"


def unrecorded(state: ledger.State, repo: object) -> dict[int, list[dict]]:
    """The commands posted since the ledger was last filled, by issue or pull request, oldest first."""
    found: dict[int, list[dict]] = {}
    for raw in repo.comments():  # type: ignore[attr-defined]
        command = commands.parse(raw.get("body"))
        if command is None or f"comment:{raw['id']}" in state.seen:
            continue
        number = int(raw["issue_url"].rstrip("/").rsplit("/", 1)[1])
        by = command.actor or owner_named(state, raw["user"]["id"], raw["user"]["login"])
        found.setdefault(number, []).append({"name": command.name, "argument": command.argument, "by": by})
    return found


def merged_unrecorded(state: ledger.State, repo: object) -> dict[int, int]:
    """The issues whose pull request has merged on GitHub since the ledger was last filled, each with that pull request."""
    found: dict[int, int] = {}
    for pull in repo.closed_pulls():  # type: ignore[attr-defined]
        if not pull.get("merged_at") or f"merge:{pull['number']}" in state.seen:
            continue
        text = common.parse_pull_text(pull.get("body"))
        if text.kind == common.ISSUE_KIND and text.number:
            found[text.number] = pull["number"]
    return found


def refusals(state: ledger.State) -> dict[tuple[int, str], dict]:
    """The latest refused command of each kind on each number, unless one of that kind was accepted since."""
    found: dict[tuple[int, str], dict] = {}
    for line in state.lines:
        if line.get("on") is None:
            continue
        key = (line["on"], line["event"])
        if line.get("ok", True):
            found.pop(key, None)
        else:
            found[key] = {"by": line.get("owner") or f"@{line.get('login')}", "why": line.get("why", "")}
    return found


def sources_of(state: ledger.State, described: ledger.Described) -> list[str]:
    """The ledger lines a pull request's checks read: its issue's ready mark and claim, or the merge it reverts."""
    if described.issue is not None:
        latest: dict[str, str] = {}
        for line in state.lines:
            if line.get("ok", True) and line.get("issue") == described.issue.number and line["event"] in ("ready", "claim") and line.get("src"):
                latest[line["event"]] = line["src"]
        return list(latest.values())
    if described.reverts:
        return [f"merge:{described.reverts}"]
    return []


def recorded_by_git(ledger_path: str) -> object:
    """A function that says when a line reached the ledger branch: the time of the commit that added it."""
    path = pathlib.Path(ledger_path)
    if path.exists():
        cwd, ref, name = str(path.parent), "HEAD", path.name
    else:
        cwd, name = ".", "ledger.jsonl"
        ref = next((r for r in ledger.LEDGER_REFS if gitio.rev_parse(r)), None)

    def recorded(source: str) -> str | None:
        if ref is None:
            return None
        try:
            done = gitio.run(["log", "--format=%cI", "--reverse", "-S", f'"src": "{source}"', ref, "--", name], cwd)
        except (gitio.GitError, OSError):
            return None
        times = done.stdout.split()
        return times[0] if times else None

    return recorded


def before(one: str | None, other: str | None) -> bool:
    if not one or not other:
        return False
    try:
        return ledger.parse_time(one) < ledger.parse_time(other)
    except ValueError:
        return False


# --- one issue --------------------------------------------------------------------


def issue_entry(state: ledger.State, ctx: ledger.Context, live: dict, posted: dict, refused: dict, pull_for: dict, merged_now: dict) -> dict:
    number = live["number"]
    spec = common.parse_issue(live.get("body"), ctx.paths)
    record = state.issues.get(number)
    author = (record.author if record else None) or {}
    writer = spec.test_owner or author.get("owner") or owner_named(state, live["user"]["id"], live["user"]["login"])
    text = f"{live.get('title') or ''}\n{live.get('body') or ''}"
    entry = {
        "number": number,
        "title": " ".join(str(live.get("title") or "").split()),
        "kind": spec.kind,
        "writer": writer,
        "pull": pull_for.get(number),
        "text": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],  # it changes when the issue is edited
    }
    said = posted.get(number, [])
    readies = [c["by"] for c in said if c["name"] == "ready"]
    claims = [c["by"] for c in said if c["name"] == "claim"]
    if record and record.merged_pr:
        return entry | wait("merged-open", STEWARD, f"it was merged in #{record.merged_pr}: close the issue") | {"merged_in": record.merged_pr}
    if number in merged_now:
        # Until a visit records the merge, the ledger still shows a claim with no open pull request.
        return entry | wait("merge-posted", STEWARD, f"pull request #{merged_now[number]} for it has merged, and the merge is not recorded")
    if spec.kind is None:
        return entry | wait("other", NOBODY, "it is not a build issue or a shape issue")
    if spec.problems:
        return entry | wait("incomplete", writer, "the issue is not complete: " + "; ".join(spec.problems))
    if record is None or record.spec is None or record.spec != spec.record():
        if readies:
            return entry | wait("ready-posted", STEWARD, f"a /ready from {readies[-1]} is posted and not recorded")
        changed = record is not None and record.spec is not None
        why = "it changed after it was marked ready, and needs a fresh /ready" if changed else f"it needs a /ready from a confirmer other than {writer}"
        found = entry | wait("needs-ready", CONFIRMERS, why)
        if (number, "ready") in refused:
            found["refused"] = refused[(number, "ready")]
            found["why"] += f". The last /ready, from {found['refused']['by']}, was refused: {found['refused']['why']}"
        return found
    if record.claim:
        owner = record.claim["owner"]
        entry["claimed_by"] = owner
        if entry["pull"]:
            return entry | wait("in-review", NOBODY, f"{owner} opened pull request #{entry['pull']} for it")
        return entry | wait("claimed", owner, f"{owner} holds the claim and has opened no pull request")
    waiting = [d for d in record.spec["depends"] if not (state.issues.get(d) and state.issues[d].merged_pr)]
    if waiting:
        return entry | wait("waits-for", NOBODY, f"it depends on {', '.join(f'#{d}' for d in waiting)}, which has not merged")
    if claims:
        return entry | wait("claim-posted", STEWARD, f"a /claim from {claims[0]} is posted and not recorded") | {"posted_claims": claims}
    found = entry | wait("free", ANYONE, "it is free to claim")
    if (number, "claim") in refused:
        found["refused"] = refused[(number, "claim")]
        found["why"] += f". The last /claim, from {found['refused']['by']}, was refused: {found['refused']['why']}"
    return found


# --- one pull request ---------------------------------------------------------------


def settled(repo: object, number: int) -> dict:
    """One pull request, read again while GitHub has not said whether its branch can merge.

    GitHub works that out in the background, after the first request that asks.
    Until then it answers "unknown", for a branch that conflicts as for one that is clean.
    """
    pull = repo.pull(number)  # type: ignore[attr-defined]
    again = getattr(repo, "pull_again", None)
    for _ in range(LOOKS):
        if again is None or pull.get("state") != "open" or pull.get("mergeable_state") != UNKNOWN:
            break
        time.sleep(PAUSE)
        pull = again(number)
    return pull


def pull_entry(state: ledger.State, ctx: ledger.Context, pull: dict, posted: dict, recorded: object, repo_name: str) -> dict:
    repo = ctx.repo
    number, head = pull["number"], pull["head"]["sha"]
    text = common.parse_pull_text(pull.get("body"))
    names = repo.pull_commit_names(number) if hasattr(repo, "pull_commit_names") else []
    known = {record["name"].lower() for record in state.owners.values()}
    # The newest commit can be a merge of main that the steward made with Update branch. An owner's own commit says more.
    committer = next((name for name in reversed(names) if name.lower() in known), names[-1] if names else None)
    entry: dict = {
        "number": number,
        "title": " ".join(str(pull.get("title") or "").split()),
        "head": head,
        "account": pull["user"]["login"],
        "committer": committer,
        "issue": text.number if text.kind == common.ISSUE_KIND else None,
        "kind": None,
        "builder": None,
    }
    said = posted.get(number, [])
    try:
        described = ledger.describe(state, pull)
    except ledger.Refused as refusal:
        late = [c for c in posted.get(entry["issue"] or 0, []) if c["name"] in ("ready", "claim")]
        if late:
            return entry | wait("waits-record", STEWARD, f"a /{late[-1]['name']} from {late[-1]['by']} on #{entry['issue']} is posted and not recorded")
        return entry | wait("refused", AUTHOR, str(refusal))

    writer = None
    if described.issue is not None:
        author = described.issue.author or {}
        writer = author.get("owner") or (f"@{author['login']}" if author.get("login") else None)
    counted = ledger.counted_runs(repo.check_runs(head), repo.workflow_runs(head))  # type: ignore[attr-defined]
    checks = {name: (counted[name]["result"] if name in counted else None) for name in ledger.FIVE_CHECKS}
    problems = ledger.merge_problems(state, ctx, pull, described, {n: run["result"] for n, run in counted.items()})
    confirmed = ledger.confirmers_of(state, ctx, pull, described)
    needed = ledger.CONFIRMATIONS[described.kind]
    late_confirms: list[str] = []
    for said_one in said:
        named = (said_one["argument"].split() or [""])[0].lower()
        fits = len(named) >= 7 and head.startswith(named)
        if said_one["name"] == "confirm" and fits and said_one["by"].lower() not in confirmed and said_one["by"] not in late_confirms:
            late_confirms.append(said_one["by"])
    entry.update(
        kind=described.kind,
        builder=described.owner,
        writer=writer,
        issue=described.issue.number if described.issue else None,
        reverts=described.reverts,
        checks=checks,
        problems=problems,
        needed=needed,
        confirmed=confirmed,
        posted_confirms=late_confirms,
        cannot_confirm=[described.owner] + ([writer] if described.kind == "build" and writer else []),
    )

    builder = described.owner
    if pull.get("mergeable_state") == "dirty":
        return entry | wait("conflicts", builder, "the branch conflicts with main: merge main into it, and push")
    if pull.get("draft"):
        return entry | wait("draft", builder, "the pull request is a draft: mark it ready for review")
    if "action_required" in checks.values():
        runs = sorted({run["run"] for run in counted.values() if run["result"] == "action_required" and run["run"]})
        return entry | wait("needs-approval", STEWARD, "GitHub holds its checks until someone with write access approves the run") | {"runs": runs}
    going = [name for name, value in checks.items() if value in RUNNING]
    if going and all(checks[name] == "queued" for name in going):
        # GitHub runs only so many jobs at once for an account, over all of its repositories.
        since = min(counted[name]["at"] or "" for name in going)
        return entry | wait("checks-running", GITHUB, f"in GitHub's queue since {since[11:16]} UTC: {', '.join(going)}")
    if going:
        return entry | wait("checks-running", GITHUB, "its checks are running")
    unstarted = [name for name in checks if counted.get(name, {}).get("unstarted")]
    if unstarted:
        # Nobody else is told, and GitHub does not run such a run again: STEWARD.md says what mends it.
        runs = sorted({counted[name]["run"] for name in unstarted if counted[name]["run"]})
        ends = ", ".join(sorted({counted[name]["result"] for name in unstarted}))
        why = f"GitHub could not start {', '.join(unstarted)} ({ends}): mend the cause, and the next push or edit starts it"
        return entry | wait("checks-unstarted", STEWARD, why) | {"runs": runs}
    missing = [name for name, value in checks.items() if value is None]
    if missing:
        return entry | wait("checks-missing", GITHUB, f"GitHub has not started: {', '.join(missing)}")
    failed = [name for name, value in checks.items() if value != "success"]
    if failed:
        times = [t for t in (recorded(source) for source in sources_of(state, described)) if t]  # type: ignore[operator]
        newest = max(times, key=ledger.parse_time) if times else None
        early = [name for name in failed if name in LEDGER_CHECKS and before(counted[name]["at"], newest)]
        if early:
            runs = sorted({counted[name]["run"] for name in early if counted[name]["run"]})
            why = f"{', '.join(early)} ran before the ledger had what they read: run the failed jobs again"
            return entry | wait("checks-early", STEWARD, why) | {"runs": runs, "failed": failed}
        return entry | wait("checks-failed", builder, f"these checks failed on {head[:7]}: {', '.join(failed)}") | {"failed": failed}

    record = state.pull(number)
    upheld = [o for o in record.objections if o["state"] == "upheld" and o["head"] and ctx.holds(o["head"], head)]
    if upheld:
        return entry | wait("sent-back", builder, f"an objection from {upheld[-1]['owner']} was upheld: {upheld[-1]['reason']}")
    waiting = [o for o in record.objections if o["state"] == "open"]
    if waiting:
        if any(c["name"] in ("uphold", "dismiss") for c in said):
            return entry | wait("waits-record", STEWARD, "a ruling is posted and not recorded")
        return entry | wait("objection-open", STEWARD, f"an objection from {waiting[0]['owner']} waits for a ruling: {waiting[0]['reason']}")
    objectors = [c["by"] for c in said if c["name"] == "object"]
    if objectors:
        return entry | wait("waits-record", STEWARD, f"an /object from {objectors[0]} is posted and not recorded")
    if len(confirmed) < needed:
        if len(confirmed) + len(late_confirms) >= needed:
            return entry | wait("waits-record", STEWARD, f"a /confirm from {', '.join(late_confirms)} is posted and not recorded")
        why = f"{head[:7]} has {len(confirmed)} of {needed} confirmation(s)"
        return entry | wait("needs-confirmation", CONFIRMERS, why) | {"missing": needed - len(confirmed) - len(late_confirms)}
    unsigned = [p for p in problems if "has no sign-off from" in p]
    if unsigned:
        return entry | wait("needs-signoff", ledger.answerable(state, described), unsigned[0])
    if problems:
        return entry | wait("blocked", STEWARD, problems[0])
    if pull.get("mergeable_state") == "behind":
        return entry | wait("behind", STEWARD, "the branch is behind main: update it, and the checks run again")
    if pull.get("mergeable_state") == UNKNOWN:
        return entry | wait("merge-unknown", GITHUB, "GitHub has not said yet whether the branch can merge: look again in a minute")
    why = f"it can merge at {head[:7]}"
    if pull.get("mergeable_state") == "blocked":
        why += ". GitHub shows it as blocked, so a branch rule may still refuse the merge"
    command = f"gh pr merge {number} --repo {repo_name} --merge --match-head-commit {head}"
    return entry | wait("can-merge", STEWARD, why) | {"merge": command}


# --- everything that is open ------------------------------------------------------------


def collect(state: ledger.State, ctx: ledger.Context, repo_name: str, recorded: object = None) -> dict:
    """What every open issue and pull request waits for. `recorded` says when a ledger line was published."""
    recorded = recorded or (lambda source: None)
    repo = ctx.repo
    posted = unrecorded(state, repo)
    live = repo.open_issues()  # type: ignore[attr-defined]
    found = [settled(repo, item["number"]) for item in live if "pull_request" in item]
    # The two lists can disagree for a moment after a merge. The pull request's own answer decides.
    pulls = [pull_entry(state, ctx, pull, posted, recorded, repo_name) for pull in found if pull.get("state") == "open"]
    pull_for = {p["issue"]: p["number"] for p in pulls if p.get("issue")}
    refused = refusals(state)
    merged_now = merged_unrecorded(state, repo)
    issues = [issue_entry(state, ctx, item, posted, refused, pull_for, merged_now) for item in live if "pull_request" not in item]
    proper = {key: record["name"] for key, record in state.owners.items()}
    confirmers = {member for member in state.team if not state.same(member, state.operator)}
    confirmers |= {proper.get(name, name) for name in state.merged_owners if not state.same(name, state.operator)}
    posted_claims = ledger.posted_claims(state, repo)
    return {
        "system": state.system,
        "repo": repo_name,
        "closed_test": state.closed_test,
        "steward": state.steward,
        "deputy": state.deputy,
        "team": list(state.team),
        "confirmers": sorted(confirmers, key=str.lower),
        "claims": {issue.claim["owner"]: issue.number for issue in state.issues.values() if issue.claim},
        "posted_claims": {str(number): names for number, names in sorted(posted_claims.items())},
        "released": list(state.released),
        "merged": sorted(issue.number for issue in state.issues.values() if issue.merged_pr),
        "issues": issues,
        "pulls": pulls,
    }


def render(data: dict) -> str:
    """The same facts as a page for the steward."""
    groups: dict[str, list[str]] = {"steward": [], "owners": [], "github": [], "nobody": []}
    for kind, items in (("issue", data["issues"]), ("pull request", data["pulls"])):
        for item in items:
            who = item["who"]
            group = who if who in (STEWARD, GITHUB, NOBODY) else "owners"
            lead = "" if group != "owners" else {ANYONE: "anyone: ", CONFIRMERS: "a confirmer: ", AUTHOR: "its author: "}.get(who, f"{who}: ")
            groups[group].append(f"  #{item['number']:<4} {kind:<13} {lead}{item['why']}")
            if item.get("merge"):
                groups[group].append(f"        {item['merge']}")
    out = [f"# What waits in {data['system'] or 'this system'}", ""]
    titles = (("steward", "On the steward:"), ("owners", "On the owners:"), ("github", "On GitHub:"), ("nobody", "On nobody now:"))
    for key, title in titles:
        if groups[key]:
            out += [title, *groups[key], ""]
    if not any(groups.values()):
        out += ["No issue and no pull request is open.", ""]
    return "\n".join(out)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Say what every open issue and pull request waits for, and on whom.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--ledger", default=ledger.DEFAULT_LEDGER)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv[1:])
    state = ledger._view(args.ledger)
    ctx = ledger._context(None, args.repo)
    try:
        open_pulls = [f"pull/{item['number']}/head" for item in ctx.repo.open_issues() if "pull_request" in item]  # type: ignore[attr-defined]
        # A confirmation of an earlier commit counts only if git can see both commits.
        gitio.run(["fetch", "--quiet", "origin", "main", *open_pulls], ok=(0, 1, 128))
        data = collect(state, ctx, args.repo, recorded_by_git(args.ledger))
    except gh.GitHubError as exc:
        print(exc, file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(data, indent=1) + "\n" if args.json else render(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
