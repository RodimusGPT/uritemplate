"""What waits, and on whom: the view that the visit and the agents' turns are planned from."""
from __future__ import annotations

import json

import gh
import ledger
import pytest
import waits
from conftest import (
    ANN,
    BOB,
    CAT,
    CLOSED_ROSTER,
    DAN,
    OPAL,
    OPAL_BOT,
    build_body,
    pull_body,
    sha,
    shape_body,
)
from test_flow import LATER, START, Desk
from test_ledger import job, one_round, workflow_run

A1, A2 = sha("a1"), sha("a2")
EARLY, LATE = "2026-12-22T09:30:00Z", "2026-12-22T11:00:00Z"  # one_round runs at 10:00


def view(world, recorded=None) -> dict:
    return waits.collect(world.state, world.ctx, "o/r", recorded)


def issue(world, number: int) -> dict:
    return next(i for i in view(world)["issues"] if i["number"] == number)


def pull(world, number: int, recorded=None) -> dict:
    return next(p for p in view(world, recorded)["pulls"] if p["number"] == number)


def green(world, commit: str, **conclusions: str) -> None:
    world.repo.runs[commit], world.repo.workflows[commit] = one_round(1, **conclusions)


def agree(closed) -> None:
    """The operator's standing agreement, as the ledger learns it: from the roster, when the operator next speaks."""
    (closed.roster_dir / "opal.yml").write_text(CLOSED_ROSTER["opal"] + "agreed: 2026-12-21\n")
    closed.ctx.roster = closed.roster = ledger._roster(str(closed.roster_dir))
    closed.issue(99, "a note", OPAL, state="closed")
    closed.say(99, OPAL, "/lapse nothing is claimed")


def claimed(closed, kind: str = "build") -> None:
    """Issue 5 from charlie, marked ready by bravo, claimed by delta, with pull request 20."""
    closed.issue(5, (build_body if kind == "build" else shape_body)(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])


# --- issues


def test_a_new_issue_waits_for_a_ready_mark_from_someone_other_than_its_writer(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    found = issue(closed, 5)
    assert (found["state"], found["who"]) == ("needs-ready", "confirmers")
    assert found["writer"] == "charlie" and found["kind"] == "build"
    assert "a confirmer other than charlie" in found["why"]


def test_an_issue_that_is_not_complete_waits_on_its_writer(closed):
    closed.issue(5, build_body(owner="charlie", points=9), OPAL_BOT)
    found = issue(closed, 5)
    assert (found["state"], found["who"]) == ("incomplete", "charlie")
    assert "it must carry 1 to 3 points" in found["why"]


def test_an_issue_made_without_a_form_waits_on_nobody(closed):
    closed.issue(5, "The README has a typo.", OPAL_BOT)
    assert (issue(closed, 5)["state"], issue(closed, 5)["who"]) == ("other", "nobody")


def test_a_command_that_is_posted_and_not_recorded_waits_on_the_steward(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.post(5, OPAL_BOT, "[bravo] /ready")
    found = issue(closed, 5)
    assert (found["state"], found["who"]) == ("ready-posted", "steward") and "from bravo" in found["why"]


def test_a_refused_ready_mark_is_shown_until_one_is_accepted(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    assert not closed.say(5, OPAL_BOT, "[charlie] /ready")["ok"]
    found = issue(closed, 5)
    assert found["state"] == "needs-ready"
    assert found["refused"] == {"by": "charlie", "why": "an issue is marked ready by a confirmer other than its author"}
    assert closed.say(5, OPAL_BOT, "[bravo] /ready")["ok"]
    assert "refused" not in issue(closed, 5)


def test_a_ready_issue_is_free_then_claimed(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    assert (issue(closed, 5)["state"], issue(closed, 5)["who"]) == ("free", "anyone")
    closed.post(5, OPAL_BOT, "[delta] /claim")
    closed.post(5, OPAL_BOT, "[echo] /claim")
    found = issue(closed, 5)
    assert (found["state"], found["who"], found["posted_claims"]) == ("claim-posted", "steward", ["delta", "echo"])
    assert view(closed)["posted_claims"] == {"5": ["delta", "echo"]}
    closed.repo.comment_list.clear()
    closed.say(5, OPAL_BOT, "[delta] /claim")
    found = issue(closed, 5)
    assert (found["state"], found["who"], found["claimed_by"]) == ("claimed", "delta", "delta")
    assert view(closed)["claims"] == {"delta": 5}


def test_an_issue_waits_for_the_issue_it_depends_on(closed):
    closed.issue(4, shape_body(owner="alpha"), OPAL_BOT)
    closed.issue(5, build_body(owner="charlie", depends="#4"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    found = issue(closed, 5)
    assert (found["state"], found["who"]) == ("waits-for", "nobody") and "#4" in found["why"]


def test_an_issue_that_changed_after_its_ready_mark_needs_a_fresh_one(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    before = issue(closed, 5)["text"]
    assert len(before) == 12 and issue(closed, 5)["text"] == before
    closed.repo.issues[5]["body"] = build_body(owner="charlie", points=3)
    found = issue(closed, 5)
    assert found["state"] == "needs-ready" and "changed after it was marked ready" in found["why"]
    assert found["text"] != before  # an edit shows, so a reader can tell the text it read from the text that is there


def test_a_merged_issue_that_is_still_open_waits_to_be_closed(closed):
    agree(closed)
    claimed(closed)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.merge(20, OPAL)
    found = issue(closed, 5)
    assert (found["state"], found["who"], found["merged_in"]) == ("merged-open", "steward", 20)


def test_an_issue_whose_pull_request_merged_since_the_last_visit_waits_for_the_visit(closed):
    agree(closed)
    claimed(closed)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.close_merged(20, OPAL)
    found = issue(closed, 5)
    # Without this, the ledger's claim with no open pull request would send the builder to build it again.
    assert (found["state"], found["who"]) == ("merge-posted", "steward")
    assert "pull request #20 for it has merged" in found["why"]
    assert view(closed)["pulls"] == []
    closed.merge(20, OPAL)
    assert issue(closed, 5)["state"] == "merged-open"


# --- pull requests


def test_a_pull_request_opened_before_its_claim_is_recorded_waits_for_a_visit(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.post(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("waits-record", "steward")
    assert "a /claim from delta on #5 is posted and not recorded" in found["why"]
    assert issue(closed, 5)["pull"] == 20


def test_a_pull_request_that_names_nothing_it_may_build_waits_on_its_author(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("refused", "author") and "not marked ready" in found["why"]


def test_the_committer_is_the_newest_commit_by_an_owner_the_ledger_knows(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    assert pull(closed, 20)["committer"] is None  # this stand-in for GitHub names no commit authors
    closed.repo.pull_commit_names = lambda number: ["delta", "Delta", "Opal Example"]  # the last one is an Update branch
    assert pull(closed, 20)["committer"] == "Delta"
    closed.repo.pull_commit_names = lambda number: ["someone", "someone else"]
    assert pull(closed, 20)["committer"] == "someone else"


def test_checks_that_have_not_finished_wait_on_github(closed):
    claimed(closed)
    assert pull(closed, 20)["state"] == "checks-missing" and "Scope" in pull(closed, 20)["why"]
    closed.repo.workflows[A1] = [workflow_run(1, "scope", status="in_progress", conclusion=None), workflow_run(2, "checks", status="queued", conclusion=None)]
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("checks-running", "github")
    assert found["checks"]["Scope"] == "in_progress" and found["checks"]["Build"] == "queued"
    assert found["why"] == "its checks are running"


def test_checks_that_no_machine_has_taken_yet_stand_in_a_queue(closed):
    claimed(closed)
    green(closed, A1)
    late = [workflow_run(1, "scope"), workflow_run(2, "checks", status="queued", conclusion=None, at="2026-12-22T20:25:15Z")]
    closed.repo.workflows[A1] = late
    for place, run in enumerate(closed.repo.runs[A1]):
        if place > 2:  # Scope, Build, and Issue tests have finished
            run.update(status="queued", conclusion=None, started_at=f"2026-12-22T20:49:5{place}Z")
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("checks-running", "github")
    assert found["why"] == "in GitHub's queue since 20:49 UTC: No regressions, Size and format"


def test_a_run_that_waits_for_approval_waits_on_the_steward(closed):
    claimed(closed)
    closed.repo.runs[A1] = [job(100, "Scope", 1)]
    closed.repo.workflows[A1] = [workflow_run(1, "scope"), workflow_run(2, "checks", conclusion="action_required")]
    found = pull(closed, 20)
    assert (found["state"], found["who"], found["runs"]) == ("needs-approval", "steward", [2])


def test_a_check_that_github_could_not_start_waits_on_the_steward(closed):
    claimed(closed)
    green(closed, A1)
    closed.repo.runs[A1] = [run for run in closed.repo.runs[A1] if run["name"] != "Scope"]
    closed.repo.workflows[A1] = [workflow_run(1, "scope", conclusion="startup_failure"), workflow_run(2, "checks")]
    found = pull(closed, 20)
    assert (found["state"], found["who"], found["runs"]) == ("checks-unstarted", "steward", [1])
    assert found["why"] == "GitHub could not start Scope (startup_failure): mend the cause, and the next push or edit starts it"
    assert found["checks"]["Scope"] == "startup_failure" and found["checks"]["Build"] == "success"
    assert "  #20   pull request  GitHub could not start Scope" in waits.render(view(closed))
    # While the other run is held, the approval comes first: a visit can give it at once.
    closed.repo.workflows[A1] = [workflow_run(1, "scope", conclusion="startup_failure"), workflow_run(2, "checks", conclusion="action_required")]
    closed.repo.runs[A1] = []
    assert pull(closed, 20)["state"] == "needs-approval"
    # A new event on the pull request starts a new run, and that one counts.
    closed.repo.runs[A1], closed.repo.workflows[A1] = one_round(3)
    closed.repo.workflows[A1] += [workflow_run(1, "scope", conclusion="startup_failure", at="2026-12-22T09:00:00Z")]
    found = pull(closed, 20)
    assert found["checks"]["Scope"] == "success" and found["state"] == "needs-confirmation"


def test_a_failed_check_waits_on_the_builder(closed):
    claimed(closed)
    green(closed, A1, Build="failure")
    found = pull(closed, 20)
    assert (found["state"], found["who"], found["failed"]) == ("checks-failed", "delta", ["Build"])
    assert found["builder"] == "delta" and found["writer"] == "charlie" and found["kind"] == "build"


def test_a_check_that_ran_before_the_ledger_had_the_claim_is_run_again(closed):
    claimed(closed)
    green(closed, A1, **{"Scope": "failure", "Issue tests": "failure", "Build": "failure"})
    asked: list[str] = []

    def recorded(source: str) -> str:
        asked.append(source)
        return LATE

    found = pull(closed, 20, recorded)
    assert (found["state"], found["who"]) == ("checks-early", "steward")
    assert found["runs"] == [1, 2] and found["failed"] == ["Scope", "Build", "Issue tests"]
    assert "Scope, Issue tests ran before the ledger had what they read" in found["why"]
    assert len(asked) == 2 and all(source.startswith("comment:") for source in asked)  # the ready mark and the claim
    # Recorded before the checks ran: the failure is the builder's.
    assert pull(closed, 20, lambda source: EARLY)["state"] == "checks-failed"
    # Build never reads the ledger, so it is never run again for that reason.
    green(closed, A1, Build="failure")
    assert pull(closed, 20, lambda source: LATE)["state"] == "checks-failed"


def test_a_build_change_needs_one_confirmation_from_neither_builder_nor_writer(closed):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    found = pull(closed, 20)
    assert (found["state"], found["who"], found["missing"]) == ("needs-confirmation", "confirmers", 1)
    assert found["cannot_confirm"] == ["delta", "charlie"] and found["needed"] == 1 and found["confirmed"] == []
    closed.post(20, OPAL_BOT, f"[alpha] /confirm {A1[:8]}")
    found = pull(closed, 20)
    assert (found["state"], found["who"], found["posted_confirms"]) == ("waits-record", "steward", ["alpha"])
    closed.repo.comment_list.clear()
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1[:8]}")
    found = pull(closed, 20)
    assert (found["state"], found["who"], found["confirmed"]) == ("can-merge", "steward", ["alpha"])
    assert found["merge"] == f"gh pr merge 20 --repo o/r --merge --match-head-commit {A1}"


def test_a_shape_change_needs_two_confirmations_and_counts_the_posted_ones(closed):
    agree(closed)
    claimed(closed, "shape")
    green(closed, A1)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.post(20, OPAL_BOT, f"[delta] /confirm {A1}")  # its builder, but that is for the ledger to refuse
    closed.post(20, OPAL_BOT, f"[bravo] /confirm {sha('ff')}")  # another commit
    found = pull(closed, 20)
    assert found["cannot_confirm"] == ["delta"] and found["confirmed"] == ["alpha"] and found["posted_confirms"] == ["delta"]
    assert found["state"] == "waits-record"


def test_a_push_after_the_confirmation_asks_for_a_new_one(closed):
    agree(closed)
    claimed(closed)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.push(20, A2)
    green(closed, A2)
    found = pull(closed, 20)
    assert (found["state"], found["missing"], found["confirmed"]) == ("needs-confirmation", 1, [])
    assert A2[:7] in found["why"]


def test_objections_wait_on_the_steward_and_an_upheld_one_on_the_builder(closed):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    closed.post(20, OPAL_BOT, "[alpha] /object it prints nothing")
    assert (pull(closed, 20)["state"], pull(closed, 20)["who"]) == ("waits-record", "steward")
    closed.repo.comment_list.clear()
    closed.say(20, OPAL_BOT, "[alpha] /object it prints nothing")
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("objection-open", "steward") and "it prints nothing" in found["why"]
    closed.post(20, OPAL, "/uphold the case passes by accident")
    assert pull(closed, 20)["state"] == "waits-record" and "a ruling is posted" in pull(closed, 20)["why"]
    closed.repo.comment_list.clear()
    closed.say(20, OPAL, "/uphold the case passes by accident")
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("sent-back", "delta") and "from alpha was upheld" in found["why"]
    closed.push(20, A2)
    green(closed, A2)
    assert pull(closed, 20)["state"] == "needs-confirmation"


def test_a_branch_that_conflicts_or_is_behind(closed):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.repo.pulls[20]["mergeable_state"] = "behind"
    assert (pull(closed, 20)["state"], pull(closed, 20)["who"]) == ("behind", "steward")
    closed.repo.pulls[20]["mergeable_state"] = "dirty"
    assert (pull(closed, 20)["state"], pull(closed, 20)["who"]) == ("conflicts", "delta")


def test_a_draft_goes_back_to_its_builder(closed):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.repo.pulls[20]["draft"] = True
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("draft", "delta") and "mark it ready for review" in found["why"]


def test_nothing_is_said_about_merging_while_github_has_not_worked_it_out(closed, monkeypatch):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.repo.pulls[20]["mergeable_state"] = "unknown"
    found = pull(closed, 20)
    assert (found["state"], found["who"]) == ("merge-unknown", "github") and "merge" not in found
    closed.repo.pulls[20]["mergeable_state"] = "blocked"
    found = pull(closed, 20)
    assert found["state"] == "can-merge" and "GitHub shows it as blocked" in found["why"]
    closed.repo.pulls[20]["mergeable_state"] = "clean"
    assert pull(closed, 20)["why"] == f"it can merge at {A1[:7]}"


def test_a_pull_request_is_read_again_until_github_says_whether_it_can_merge(closed, monkeypatch):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    answers = ["unknown", "unknown", "behind"]
    naps: list[float] = []

    def pull_again(number: int) -> dict:
        closed.repo.pulls[number]["mergeable_state"] = answers.pop(0)
        return closed.repo.pulls[number]

    closed.repo.pulls[20]["mergeable_state"] = answers.pop(0)
    closed.repo.pull_again = pull_again
    monkeypatch.setattr(waits.time, "sleep", naps.append)
    assert pull(closed, 20)["state"] == "behind"
    assert naps == [waits.PAUSE, waits.PAUSE] and answers == []
    # It gives up after a few looks, and says so instead of guessing.
    answers[:] = ["unknown"] * 5
    naps.clear()
    closed.repo.pulls[20]["mergeable_state"] = "unknown"
    assert pull(closed, 20)["state"] == "merge-unknown" and len(naps) == waits.LOOKS


def test_the_reader_asks_github_again_for_a_pull_request_it_has_read(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(gh, "api", lambda path: calls.append(path) or {"asked": len(calls)})
    repo = gh.Repo("o/r")
    assert repo.pull(3) == {"asked": 1} and repo.pull(3) == {"asked": 1}  # read once, then remembered
    assert repo.pull_again(3) == {"asked": 2} and repo.pull(3) == {"asked": 2}
    assert calls == ["repos/o/r/pulls/3", "repos/o/r/pulls/3"]


def test_a_pull_request_that_just_closed_is_left_out(closed):
    claimed(closed)
    closed.repo.pulls[20]["state"] = "closed"  # the list of open issues still names it for a moment
    data = view(closed)
    assert data["pulls"] == [] and issue(closed, 5)["state"] == "claimed"


def test_without_a_standing_agreement_the_change_waits_for_a_sign_off(world):
    world.issue(5, build_body(), CAT)
    world.say(5, BOB, "/ready")
    world.say(5, DAN, "/claim")
    world.pull(20, pull_body(issue=5), DAN, [A1])
    green(world, A1)
    world.say(20, ANN, f"/confirm {A1}")
    found = pull(world, 20)
    assert (found["state"], found["who"]) == ("needs-signoff", "dan")
    assert found["writer"] == "cat" and found["builder"] == "dan"
    world.say(20, DAN, f"/signoff {A1}")
    assert pull(world, 20)["state"] == "can-merge"


def test_the_view_names_the_team_the_confirmers_and_the_claims(closed):
    agree(closed)
    data = view(closed)
    assert data["team"] == ["alpha", "bravo", "charlie", "delta"] and data["confirmers"] == ["alpha", "bravo", "charlie", "delta"]
    assert data["closed_test"] is True and data["steward"] == "opal" and data["system"] == "example"
    # echo is the spare. It confirms once a change of its own has merged.
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[echo] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    assert view(closed)["merged"] == []
    closed.merge(20, OPAL)
    assert view(closed)["confirmers"] == ["alpha", "bravo", "charlie", "delta", "echo"]
    assert view(closed)["merged"] == [5]  # the issues whose change has merged, so a reader can tell that main moved


def test_the_page_groups_what_waits_by_who_has_to_act(closed):
    agree(closed)
    claimed(closed)
    green(closed, A1)
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.issue(6, build_body(owner="alpha"), OPAL_BOT)
    closed.issue(7, build_body(owner="alpha", depends="#6"), OPAL_BOT)
    closed.say(7, OPAL_BOT, "[bravo] /ready")
    text = waits.render(view(closed))
    assert text.startswith("# What waits in example\n\nOn the steward:\n")
    steward, owners = text.split("On the owners:\n")
    assert "#20   pull request  it can merge at" in steward
    assert f"gh pr merge 20 --repo o/r --merge --match-head-commit {A1}" in steward
    owners, nobody = owners.split("On nobody now:\n")
    assert "#6    issue         a confirmer: it needs a /ready from a confirmer other than alpha" in owners
    assert "#5    issue         delta opened pull request #20 for it" in nobody and "#7    issue         it depends on #6" in nobody
    closed.repo.issues.clear()
    assert "No issue and no pull request is open." in waits.render(view(closed))


# --- from the command line


@pytest.fixture
def desk(tmp_path) -> Desk:
    return Desk(tmp_path)


def test_waits_from_the_command_line(desk):
    hub = desk.hub
    assert desk.ledger(*START, "--roster", str(desk.roster)).returncode == 0
    hub.issue(1, shape_body(owner="charlie"), OPAL_BOT)
    hub.say(1, OPAL_BOT, "[alpha] /ready")
    desk.sync()
    hub.say(1, OPAL_BOT, "[bravo] /claim", at=LATER)
    done = desk.run("waits", "--repo", "o/r", "--json")
    assert done.returncode == 0, done.stderr
    data = json.loads(done.stdout)
    assert [(i["number"], i["state"], i["who"]) for i in data["issues"]] == [(1, "claim-posted", "steward")]
    assert data["pulls"] == [] and data["team"] == ["alpha", "bravo", "charlie", "delta"]
    page = desk.run("waits", "--repo", "o/r")
    assert page.returncode == 0 and "a /claim from bravo is posted and not recorded" in page.stdout
