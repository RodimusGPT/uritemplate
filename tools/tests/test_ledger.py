"""The rules of sections 6 to 14, as the ledger applies them."""
from __future__ import annotations

import datetime as dt
import json

import ledger
import pytest
from conftest import (
    ANN,
    ANN_BOT,
    BOB,
    CAT,
    CLOSED_ROSTER,
    DAN,
    EVE,
    MALLORY,
    OPAL,
    OPAL_BOT,
    RIVER,
    STRANGER,
    World,
    build_body,
    pull_body,
    sha,
    shape_body,
)

A1, A2, A3 = sha("a1"), sha("a2"), sha("a3")


def ready_build(world: World, number: int = 5, author: int = CAT, by: int = BOB, **fields) -> dict:
    world.issue(number, build_body(**fields), author)
    return world.say(number, by, "/ready")


def claimed_build(world: World, number: int = 5, pull: int = 20, claimer: int = DAN, commits=(A1,)) -> None:
    """Issue written by cat, marked ready by bob, claimed by dan, with a pull request from dan."""
    assert ready_build(world, number)["ok"]
    assert world.say(number, claimer, "/claim")["ok"]
    world.pull(pull, pull_body(issue=number), claimer, list(commits))


# --- /ready


def test_ready_from_a_confirmer_other_than_the_author(world):
    line = ready_build(world)
    assert line["ok"] and line["event"] == "ready" and line["owner"] == "bob"
    assert line["spec"]["cases"] == ["usage/unknown"] and line["rev"] == 1
    assert line["author"] == {"owner": "cat", "login": "someone", "id": CAT}
    assert world.state.issues[5].spec == line["spec"]


def test_ready_is_refused_from_the_author(world):
    line = ready_build(world, author=BOB, by=BOB)
    assert not line["ok"] and "other than its author" in line["why"]
    assert world.state.issues[5].spec is None


def test_ready_is_refused_from_the_authors_machine_account(world):
    line = ready_build(world, author=ANN, by=ANN_BOT)
    assert not line["ok"] and "other than its author" in line["why"]


def test_ready_is_refused_from_an_owner_who_is_not_a_confirmer(world):
    line = ready_build(world, by=EVE)
    assert not line["ok"] and "only a confirmer" in line["why"]


def test_ready_is_refused_from_the_operator_and_from_strangers(world):
    assert "only a confirmer" in ready_build(world, by=OPAL)["why"]
    assert "not on the roster" in ready_build(world, number=6, by=STRANGER)["why"]


def test_ready_is_refused_for_an_incomplete_issue(world):
    line = ready_build(world, cases=())
    assert not line["ok"] and "names no cases" in line["why"]


def test_ready_is_refused_when_a_build_issue_lists_the_spec(world):
    line = ready_build(world, files=("bin/hello", "SPEC.md"))
    assert not line["ok"] and "a build issue never changes" in line["why"]


def test_ready_is_refused_for_a_case_or_clause_main_does_not_have(world):
    assert "usage/typo, which the manifest on main does not list" in ready_build(world, cases=("usage/typo",))["why"]
    assert "C9, which the spec on main does not have" in ready_build(world, number=6, clause="C9")["why"]


def test_ready_accepts_cases_that_a_dependency_will_bring(world):
    world.issue(4, shape_body(), ANN)
    assert world.say(4, BOB, "/ready")["ok"]
    line = ready_build(world, cases=("later/case",), clause="C3", depends="#4")
    assert line["ok"]


def test_ready_is_refused_on_a_pull_request_and_on_a_closed_issue(world):
    world.pull(20, pull_body(issue=5), DAN, [A1])
    assert "belongs on an issue" in world.say(20, BOB, "/ready")["why"]
    world.issue(6, build_body(), CAT, state="closed")
    assert "closed" in world.say(6, BOB, "/ready")["why"]


def test_a_fresh_ready_raises_the_revision(world):
    ready_build(world)
    world.issue(5, build_body(cases=("usage/unknown", "smoke/version")), CAT)
    line = world.say(5, BOB, "/ready")
    assert line["ok"] and line["rev"] == 2 and world.state.issues[5].spec["cases"] == ["usage/unknown", "smoke/version"]


def test_an_unregistered_author_can_write_an_issue(world):
    line = ready_build(world, author=STRANGER)
    assert line["ok"] and line["author"]["owner"] is None


# --- /claim


def test_claim(world):
    ready_build(world)
    line = world.say(5, DAN, "/claim")
    assert line["ok"] and line["owner"] == "dan" and line["accounts"] == [DAN] and line["attempt"] == 1
    assert world.state.claim_of("dan") == 5


def test_two_claims_at_the_same_moment_have_one_winner(world):
    # Rehearsal 1. Both comments carry the same second; the earlier comment wins.
    ready_build(world)
    same = world.now()
    first = world.say(5, DAN, "/claim", at=same)
    second = world.say(5, EVE, "/claim", at=same)
    assert first["ok"] and not second["ok"]
    assert second["why"] == "the issue is already claimed by dan"
    assert world.state.issues[5].claim["owner"] == "dan"


def test_claim_through_a_machine_account_counts_for_its_owner(world):
    ready_build(world)
    line = world.say(5, ANN_BOT, "/claim")
    assert line["ok"] and line["owner"] == "ann" and line["accounts"] == [ANN, ANN_BOT]


def test_claim_is_refused_until_the_issue_is_ready(world):
    world.issue(5, build_body(), CAT)
    assert "not marked ready" in world.say(5, DAN, "/claim")["why"]


def test_claim_is_refused_until_dependencies_merge(world):
    world.issue(4, shape_body(), ANN)
    world.say(4, BOB, "/ready")
    ready_build(world, depends="#4")
    line = world.say(5, DAN, "/claim")
    assert not line["ok"] and line["why"] == "it depends on #4, which has not merged"


def test_an_owner_holds_one_claim_at_a_time(world):
    ready_build(world, number=5)
    ready_build(world, number=6)
    assert world.say(5, ANN, "/claim")["ok"]
    line = world.say(6, ANN_BOT, "/claim")
    assert not line["ok"] and line["why"] == "ann already holds a claim, on #5"


def test_claim_is_refused_when_the_issue_changed_after_ready(world):
    ready_build(world)
    world.issue(5, build_body(files=("bin/hello", "bin/extra")), CAT)
    assert "needs a fresh /ready" in world.say(5, DAN, "/claim")["why"]


def test_claim_is_refused_from_an_account_that_is_not_on_the_roster(world):
    ready_build(world)
    assert "not on the roster" in world.say(5, STRANGER, "/claim")["why"]


def test_a_registered_owner_outside_the_team_can_claim(world):
    ready_build(world)
    assert world.say(5, EVE, "/claim")["ok"]
    assert world.state.owners["eve"]["accounts"][0]["id"] == EVE


# --- /release and /lapse


def test_release_returns_the_issue_and_the_next_claim_is_attempt_two(world):
    ready_build(world)
    world.say(5, DAN, "/claim")
    assert "holds no claim" in world.say(5, EVE, "/release it is mine now")["why"]
    line = world.say(5, DAN, "/release the tests need a parser first")
    assert line["ok"] and line["event"] == "handback" and line["reason"] == "the tests need a parser first"
    assert world.state.issues[5].claim is None
    again = world.say(5, EVE, "/claim")
    assert again["ok"] and again["attempt"] == 2


def test_lapse_is_for_the_steward_or_deputy_from_their_own_account(world):
    ready_build(world)
    world.say(5, DAN, "/claim")
    assert "only the steward or the deputy" in world.say(5, CAT, "/lapse")["why"]
    assert "from their own account" in world.say(5, ANN_BOT, "/lapse")["why"]
    line = world.say(5, BOB, "/lapse no push for 48 hours")
    assert line["ok"] and line["owner"] == "dan" and line["by"] == "bob"
    assert world.state.issues[5].claim is None
    assert "has no claim" in world.say(5, ANN, "/lapse")["why"]


# --- /signoff


def test_signoff_from_the_owner_who_built_it(world):
    claimed_build(world)
    line = world.say(20, DAN, f"/signoff {A1[:7]}")
    assert line["ok"] and line["commit"] == A1 and line["owner"] == "dan"


def test_signoff_is_refused_from_anyone_else(world):
    claimed_build(world)
    line = world.say(20, BOB, f"/signoff {A1}")
    assert not line["ok"] and "comes from dan" in line["why"]


def test_signoff_is_refused_from_a_machine_account(world):
    claimed_build(world, claimer=ANN_BOT)
    line = world.say(20, ANN_BOT, f"/signoff {A1}")
    assert not line["ok"] and "never from a machine account" in line["why"]
    assert world.say(20, ANN, f"/signoff {A1}")["ok"]


def test_signoff_must_name_a_commit_of_the_pull_request(world):
    claimed_build(world)
    assert "names no commit" in world.say(20, DAN, "/signoff")["why"]
    assert "names no commit" in world.say(20, DAN, "/signoff abc")["why"]
    assert "is not a commit of this pull request" in world.say(20, DAN, f"/signoff {sha('ff')}")["why"]


def test_commands_on_a_pull_request_that_names_no_claimed_issue_are_refused(world):
    ready_build(world)
    world.pull(20, pull_body(issue=5), DAN, [A1])  # dan never claimed #5
    assert "names no issue its owner has claimed" in world.say(20, DAN, f"/signoff {A1}")["why"]
    assert "names no issue its owner has claimed" in world.say(20, ANN, f"/confirm {A1}")["why"]


# --- /confirm


def test_confirm_from_an_independent_confirmer(world):
    claimed_build(world)
    line = world.say(20, ANN, f"/confirm {A1[:10]}")
    assert line["ok"] and line["commit"] == A1 and line["owner"] == "ann"


def test_confirm_is_refused_from_the_builder_and_from_the_issue_writer(world):
    claimed_build(world)  # cat wrote the issue, dan built it
    assert "dan built this change" in world.say(20, DAN, f"/confirm {A1}")["why"]
    assert "cat wrote the issue" in world.say(20, CAT, f"/confirm {A1}")["why"]


def test_confirm_is_refused_from_non_confirmers_and_twice(world):
    claimed_build(world)
    assert "only a confirmer" in world.say(20, EVE, f"/confirm {A1}")["why"]
    assert "only a confirmer" in world.say(20, OPAL, f"/confirm {A1}")["why"]
    assert world.say(20, ANN, f"/confirm {A1}")["ok"]
    assert "already confirmed" in world.say(20, ANN_BOT, f"/confirm {A1}")["why"]


def test_the_issue_writer_may_confirm_a_shape_change_but_its_author_may_not(world):
    world.issue(4, shape_body(), CAT)
    world.say(4, BOB, "/ready")
    world.say(4, DAN, "/claim")
    world.pull(21, pull_body(issue=4), DAN, [A1])
    assert world.say(21, CAT, f"/confirm {A1}")["ok"]
    assert "dan built this change" in world.say(21, DAN, f"/confirm {A1}")["why"]


# --- when a pull request can merge


def problems(world: World, number: int = 20, checks=None) -> list[str]:
    pull = world.repo.pulls[number]
    return ledger.merge_problems(world.state, world.ctx, pull, ledger.describe(world.state, pull), checks)


def test_a_build_change_needs_a_signoff_and_one_confirmation(world):
    claimed_build(world)
    assert problems(world) == [
        f"the head commit {A1[:7]} has no sign-off from dan",
        f"the head commit {A1[:7]} has 0 of 1 confirmation(s): none",
    ]
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    assert problems(world) == []


def test_an_owner_with_a_standing_agreement_needs_no_signoff(world):
    world.enrol("river", RIVER, agreed="2026-12-21")
    assert ready_build(world)["ok"]
    assert world.say(5, RIVER, "/claim", login="river")["ok"]
    owner = [line for line in world.state.lines if line["event"] == "owner" and line["name"] == "river"][-1]
    assert owner["agreed"] == "2026-12-21" and world.state.agreed("River") == "2026-12-21"
    assert ledger.describe_line(owner) == "owner river: river (61); standing agreement of 2026-12-21"
    world.pull(20, pull_body(issue=5), RIVER, [A1], login="river")
    assert problems(world) == [f"the head commit {A1[:7]} has 0 of 1 confirmation(s): none"]
    world.say(20, ANN, f"/confirm {A1}")
    assert problems(world) == []
    # A push still voids the confirmation. The agreement stands.
    world.push(20, A2)
    assert problems(world) == [f"the head commit {A2[:7]} has 0 of 1 confirmation(s): none"]
    world.say(20, ANN, f"/confirm {A2}")
    merged = world.merge(20, by=ANN)
    assert "problems" not in merged and merged["points"] == {"river": 2, "cat": 1}


def test_an_owner_without_the_agreement_still_signs_off_each_change(world):
    claimed_build(world)
    world.say(20, ANN, f"/confirm {A1}")
    assert world.state.agreed("dan") is None
    assert problems(world) == [f"the head commit {A1[:7]} has no sign-off from dan"]


def test_an_agreement_made_later_counts_from_the_owners_next_command(world):
    claimed_build(world)
    world.say(20, ANN, f"/confirm {A1}")
    world.enrol("dan", DAN, agreed="2026-12-22")
    assert problems(world) == [f"the head commit {A1[:7]} has no sign-off from dan"]  # the ledger has not read the roster since
    ready_build(world, number=6)
    assert not world.say(6, DAN, "/claim")["ok"]  # refused: one claim at a time. The roster entry is read all the same.
    assert world.state.agreed("dan") == "2026-12-22"
    assert problems(world) == []


def test_closed_test_the_operators_agreement_stands_in_for_each_signoff(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    assert problems(closed) == [f"the head commit {A1[:7]} has no sign-off from opal"]
    (closed.roster_dir / "opal.yml").write_text(CLOSED_ROSTER["opal"] + "agreed: 2026-12-21\n")
    closed.ctx.roster = closed.roster = ledger._roster(str(closed.roster_dir))
    assert not closed.say(20, OPAL, "/dismiss nothing is open")["ok"]  # any command of the operator's reads the entry again
    assert problems(closed) == []


def test_a_shape_change_needs_two_confirmations(world):
    world.issue(4, shape_body(), CAT)
    world.say(4, BOB, "/ready")
    world.say(4, DAN, "/claim")
    world.pull(21, pull_body(issue=4), DAN, [A1])
    world.say(21, DAN, f"/signoff {A1}")
    world.say(21, ANN, f"/confirm {A1}")
    assert problems(world, 21) == [f"the head commit {A1[:7]} has 1 of 2 confirmation(s): ann"]
    world.say(21, CAT, f"/confirm {A1}")
    assert problems(world, 21) == []


def test_a_push_after_a_confirmation_requires_a_fresh_confirmation(world):
    # Rehearsal 2.
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    assert problems(world) == []
    world.push(20, A2)
    assert problems(world) == [
        f"the head commit {A2[:7]} has no sign-off from dan",
        f"the head commit {A2[:7]} has 0 of 1 confirmation(s): none",
    ]
    world.say(20, DAN, f"/signoff {A2}")
    world.say(20, ANN, f"/confirm {A2}")
    assert problems(world) == []


def test_a_clean_update_from_main_keeps_the_signoff_and_the_confirmation(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    world.push(20, A2)
    world.clean_updates.add((A1, A2))
    assert problems(world) == []


def test_two_confirmations_from_one_owner_count_once(world):
    world.issue(4, shape_body(), CAT)
    world.say(4, BOB, "/ready")
    world.say(4, DAN, "/claim")
    world.pull(21, pull_body(issue=4), DAN, [A1, A2])
    world.say(21, DAN, f"/signoff {A2}")
    world.say(21, ANN, f"/confirm {A1}")
    world.say(21, ANN_BOT, f"/confirm {A2}")
    assert problems(world, 21) == [f"the head commit {A2[:7]} has 1 of 2 confirmation(s): ann"]


def test_every_check_must_have_passed_and_a_skipped_check_does_not_count(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    green = dict.fromkeys(ledger.FIVE_CHECKS, "success")
    assert problems(world, checks=green) == []
    assert problems(world, checks={**green, "Issue tests": "skipped"}) == [
        f"the check Issue tests has not passed on {A1[:7]}: skipped"
    ]
    missing = {k: v for k, v in green.items() if k != "Scope"}
    assert problems(world, checks=missing) == [f"the check Scope has not passed on {A1[:7]}: it did not run"]


# --- which run of a check counts


def workflow_run(run: int, of: str, status: str = "completed", conclusion: str | None = "success", at: str = "2026-12-22T10:00:00Z") -> dict:
    """One run of scope.yml or checks.yml on a commit. Its check suite is ten times its number."""
    path, event = ledger.SCOPE_WORKFLOW if of == "scope" else ledger.CHECKS_WORKFLOW
    return {"id": run, "path": path, "event": event, "status": status, "conclusion": conclusion, "check_suite_id": run * 10, "created_at": at, "run_started_at": at}


def job(ident: int, name: str, run: int, conclusion: str | None = "success", status: str = "completed", app: str = "github-actions") -> dict:
    return {"id": ident, "name": name, "status": status, "conclusion": conclusion, "app": {"slug": app}, "check_suite": {"id": run * 10}}


def one_round(first: int, **conclusions: str) -> tuple[list[dict], list[dict]]:
    """A finished run of both workflows: scope.yml as run `first`, checks.yml as the run after it."""
    jobs = [job(first * 100, "Scope", first, conclusions.get("Scope", "success"))]
    jobs += [job(first * 100 + place, name, first + 1, conclusions.get(name, "success")) for place, name in enumerate(ledger.FIVE_CHECKS[1:], 1)]
    return jobs, [workflow_run(first, "scope"), workflow_run(first + 1, "checks")]


GREEN = dict.fromkeys(ledger.FIVE_CHECKS, "success")


def test_the_newest_run_of_each_workflow_decides():
    jobs1, runs1 = one_round(1)
    jobs2, runs2 = one_round(3, **{"Scope": "failure", "Issue tests": "failure"})
    jobs3, runs3 = one_round(5)
    assert ledger.check_results(jobs1, runs1) == GREEN
    # GitHub lists the newest first. The order of the lists does not matter.
    assert ledger.check_results(jobs2 + jobs1, runs2 + runs1) == {**GREEN, "Scope": "failure", "Issue tests": "failure"}
    assert ledger.check_results(jobs1 + jobs2, runs1 + runs2) == {**GREEN, "Scope": "failure", "Issue tests": "failure"}
    assert ledger.check_results(jobs3 + jobs2 + jobs1, runs3 + runs2 + runs1) == GREEN


def test_a_run_that_started_later_is_newer_whatever_its_number():
    jobs1, _ = one_round(1, Build="failure")
    jobs2, _ = one_round(3)
    early = [workflow_run(3, "scope", at="2026-12-22T10:00:00Z"), workflow_run(4, "checks", at="2026-12-22T10:00:00Z")]
    rerun = [workflow_run(1, "scope", at="2026-12-22T11:00:00Z"), workflow_run(2, "checks", at="2026-12-22T11:00:00Z")]
    assert ledger.check_results(jobs1 + jobs2, early + rerun)["Build"] == "failure"


def test_an_old_result_does_not_stand_in_for_an_unfinished_run():
    jobs, runs = one_round(1)
    runs += [workflow_run(3, "scope", "queued", None), workflow_run(4, "checks", "in_progress", None)]
    jobs += [job(401, "Build", 4), job(402, "Issue tests", 4, None, "in_progress")]
    assert ledger.check_results(jobs, runs) == {
        "Scope": "queued",
        "Build": "success",
        "Issue tests": "in_progress",
        "No regressions": "in_progress",
        "Size and format": "in_progress",
    }


def test_a_run_that_waits_for_approval_has_not_passed():
    jobs, runs = one_round(1)
    runs += [workflow_run(3, "scope", "completed", "action_required"), workflow_run(4, "checks", "completed", "action_required")]
    assert ledger.check_results(jobs, runs) == dict.fromkeys(ledger.FIVE_CHECKS, "action_required")


def test_a_run_that_github_could_not_start_is_told_apart_from_a_check_that_did_not_run():
    jobs, runs = one_round(1)
    blocked = [*runs, workflow_run(3, "scope", "completed", "startup_failure")]  # a public repository without the policy for scope.yml
    counted = ledger.counted_runs(jobs, blocked)
    assert counted["Scope"] == {"result": "startup_failure", "at": "2026-12-22T10:00:00Z", "run": 3, "unstarted": True}
    assert "unstarted" not in counted["Build"] and ledger.check_results(jobs, blocked) == {**GREEN, "Scope": "startup_failure"}
    # The old green result does not stand in for it, and a run that waits for approval is not one that could not start.
    held = [*runs, workflow_run(3, "scope", "completed", "action_required")]
    assert "unstarted" not in ledger.counted_runs(jobs, held)["Scope"]
    # A run that ended well without the job leaves the check out, as before: it did not run.
    assert "Scope" not in ledger.check_results(jobs, [*runs, workflow_run(3, "scope")])


def test_a_job_named_scope_in_the_pull_requests_own_workflow_does_not_count():
    jobs, runs = one_round(1, Scope="failure")
    forged = job(999, "Scope", 2)  # a job the pull request added to its copy of checks.yml, finished last
    assert ledger.check_results([*jobs, forged], runs)["Scope"] == "failure"
    # Without a run of scope.yml, Scope did not run at all.
    only_checks = [run for run in runs if run["event"] == "pull_request"]
    assert "Scope" not in ledger.check_results([*jobs, forged], only_checks)
    # A workflow of another name does not count either, whatever its jobs are called.
    other = {**workflow_run(7, "scope"), "path": ".github/workflows/extra.yml"}
    assert ledger.check_results([*jobs, job(998, "Scope", 7)], [*runs, other])["Scope"] == "failure"


def test_a_check_from_another_app_does_not_count():
    jobs, runs = one_round(1, Build="failure")
    jobs.append(job(999, "Build", 2, app="another-app"))
    assert ledger.check_results(jobs, runs)["Build"] == "failure"


def test_a_job_that_ran_again_replaces_its_earlier_attempt():
    jobs, runs = one_round(1, **{"Issue tests": "failure"})
    assert ledger.check_results(jobs, runs)["Issue tests"] == "failure"
    jobs.append(job(900, "Issue tests", 2))
    assert ledger.check_results(jobs, runs) == GREEN


def test_a_finished_run_without_the_job_did_not_run_the_check(world):
    jobs, runs = one_round(1)
    jobs2, runs2 = one_round(3)
    jobs2 = [j for j in jobs2 if j["name"] != "Build"]  # the pull request took the job out of its checks.yml
    results = ledger.check_results(jobs + jobs2, runs + runs2)
    assert "Build" not in results
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    assert problems(world, checks=results) == [f"the check Build has not passed on {A1[:7]}: it did not run"]


# --- objections


def test_an_open_objection_blocks_and_a_ruling_settles_it(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    assert "gives a reason" in world.say(20, CAT, "/object")["why"]
    assert world.say(20, CAT, "/object the case is special-cased in the code")["ok"]
    assert problems(world) == ["an objection from cat waits for a ruling"]
    assert "only the steward or the deputy" in world.say(20, DAN, "/dismiss no")["why"]
    assert "gives a reason" in world.say(20, ANN, "/dismiss")["why"]
    line = world.say(20, ANN, "/dismiss the code handles the general case; see line 40")
    assert line["ok"] and line["event"] == "ruling" and line["upheld"] is False and "points" not in line
    assert problems(world) == []
    assert "no open objection" in world.say(20, ANN, "/dismiss again")["why"]


def test_an_upheld_objection_earns_a_point_and_sends_the_commit_back(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, BOB, f"/confirm {A1}")
    world.say(20, CAT, "/object it special-cases the test input")
    line = world.say(20, ANN, "/uphold it does; see the literal on line 12")
    assert line["ok"] and line["upheld"] is True and line["points"] == {"cat": 1} and line["head"] == A1
    assert world.state.points == {"cat": 1}
    assert problems(world) == ["an upheld objection from cat sent this commit back to its author"]
    world.push(20, A2)
    world.say(20, DAN, f"/signoff {A2}")
    world.say(20, BOB, f"/confirm {A2}")
    assert problems(world) == []


def test_the_steward_does_not_rule_on_their_own_change(world):
    claimed_build(world, claimer=ANN)  # ann is the steward and built this
    world.say(20, CAT, "/object a reason")  # cat wrote the issue but may still object
    line = world.say(20, ANN, "/dismiss it is fine")
    assert not line["ok"] and "the other of steward and deputy rules" in line["why"]
    assert world.say(20, BOB, "/dismiss it is fine, because the case covers it")["ok"]


# --- merges and points


def test_a_merge_pays_the_builder_and_the_issue_writer(world):
    claimed_build(world, claimer=EVE)
    world.say(20, EVE, f"/signoff {A1}")
    world.say(20, BOB, f"/confirm {A1}")
    line = world.merge(20, by=ANN)
    assert line["event"] == "merge" and line["kind"] == "build" and line["issue"] == 5
    assert line["points"] == {"eve": 2, "cat": 1} and "problems" not in line
    assert world.state.points == {"eve": 2, "cat": 1}
    assert world.state.issues[5].merged_pr == 20 and world.state.issues[5].claim is None
    assert world.state.is_confirmer("eve")  # she has merged work here now


def test_an_owner_who_builds_their_own_issue_gets_both(world):
    world.issue(5, build_body(points=3), DAN)
    world.say(5, BOB, "/ready")
    world.say(5, DAN, "/claim")
    world.pull(20, pull_body(issue=5), DAN, [A1])
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, CAT, f"/confirm {A1}")
    assert world.merge(20, by=ANN)["points"] == {"dan": 4}


def test_an_unregistered_issue_writer_is_credited_by_login(world):
    world.issue(5, build_body(), STRANGER, login="passerby")
    world.say(5, BOB, "/ready")
    world.say(5, DAN, "/claim")
    world.pull(20, pull_body(issue=5), DAN, [A1])
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, CAT, f"/confirm {A1}")
    assert world.merge(20, by=ANN)["points"] == {"dan": 2, "@passerby": 1}


def test_a_merge_that_broke_the_rules_is_recorded_with_what_was_amiss(world):
    claimed_build(world)
    line = world.merge(20, by=CAT)
    assert line["problems"] == [
        f"the head commit {A1[:7]} has no sign-off from dan",
        f"the head commit {A1[:7]} has 0 of 1 confirmation(s): none",
        "it was merged by someone, who is neither the steward nor the deputy",
    ]


def test_neither_steward_nor_deputy_merges_their_own_work(world):
    claimed_build(world, claimer=ANN)
    world.say(20, ANN, f"/signoff {A1}")
    world.say(20, BOB, f"/confirm {A1}")
    assert world.merge(20, by=ANN)["problems"] == ["ann merged their own work"]


def test_a_merge_from_a_machine_account_is_not_a_merge_by_hand(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, BOB, f"/confirm {A1}")
    assert world.merge(20, by=ANN_BOT)["problems"] == [
        "it was merged from the machine account someone: a merge is made by hand, from the steward's own account"
    ]


def test_closed_test_a_merge_from_the_shared_machine_account_is_noted(closed):
    """The agents share the machine account, so this would be an agent merging."""
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    closed.say(20, OPAL, f"/signoff {A1}")
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    assert "machine account" in closed.merge(20, by=OPAL_BOT)["problems"][0]


def test_commands_after_a_merge_are_refused(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    world.merge(20, by=ANN)
    assert "already merged" in world.say(20, BOB, f"/confirm {A1}")["why"]
    assert "was merged in #20" in world.say(5, EVE, "/claim")["why"]


def test_upkeep_comes_from_the_steward_or_deputy_and_needs_two_confirmations(world):
    world.pull(30, pull_body(upkeep="add the Go toolchain"), CAT, [A1])
    assert "comes from the steward or the deputy" in world.say(30, DAN, f"/confirm {A1}")["why"]
    world.pull(31, pull_body(upkeep="add the Go toolchain"), ANN_BOT, [A1])
    assert "ann wrote this change" in world.say(31, ANN, f"/confirm {A1}")["why"]
    world.say(31, ANN, f"/signoff {A1}")
    world.say(31, CAT, f"/confirm {A1}")
    assert problems(world, 31) == [f"the head commit {A1[:7]} has 1 of 2 confirmation(s): cat"]
    world.say(31, DAN, f"/confirm {A1}")
    assert problems(world, 31) == []
    line = world.merge(31, by=BOB)
    assert line["kind"] == "upkeep" and "points" not in line and "problems" not in line


def test_a_revert_takes_the_points_back_and_reopens_the_issue(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    world.merge(20, by=ANN)
    assert world.state.points == {"dan": 2, "cat": 1}

    world.pull(40, pull_body(reverts=20), BOB, [A2])
    world.say(40, BOB, f"/signoff {A2}")
    world.say(40, CAT, f"/confirm {A2}")
    world.say(40, DAN, f"/confirm {A2}")
    line = world.merge(40, by=ANN)
    assert line["kind"] == "revert" and line["reverts"] == 20 and line["points"] == {"dan": -2, "cat": -1}
    assert world.state.points == {"dan": 0, "cat": 0}
    assert world.state.issues[5].merged_pr is None and world.state.pulls[20].reverted_by == 40
    assert world.say(5, EVE, "/claim")["ok"]  # the issue is open for claims again


def test_a_revert_must_name_a_merged_pull_request(world):
    world.pull(40, pull_body(reverts=99), ANN, [A1])
    assert "#99 is not a merged pull request in the ledger" in world.say(40, CAT, f"/confirm {A1}")["why"]


# --- sync


def sync(world: World, minutes_later: int = 10) -> list[dict]:
    now = ledger.parse_time(world.now()) + dt.timedelta(minutes=minutes_later)
    return ledger.sync(world.state, world.ctx, now)


def test_sync_records_commands_in_the_order_they_happened_and_only_once(world):
    world.issue(5, build_body(), CAT)
    world.post(5, DAN, "/claim")  # too early: not ready yet
    world.post(5, BOB, "/ready")
    world.post(5, EVE, "Looks good to me.")
    world.post(5, EVE, "/claim")
    world.post(5, DAN, "/claim")
    added = sync(world)
    commands = [(line["event"], line.get("owner"), line["ok"]) for line in added if line["event"] != "owner"]
    assert commands == [("claim", "dan", False), ("ready", "bob", True), ("claim", "eve", True), ("claim", "dan", False)]
    assert world.state.issues[5].claim["owner"] == "eve"
    # Rehearsal 4: a second run, or a run after a missed one, records nothing twice.
    assert sync(world) == []
    assert len({line["src"] for line in world.state.lines if line.get("src")}) == 4


def test_sync_leaves_the_last_minute_for_the_next_run(world):
    world.issue(5, build_body(), CAT)
    world.post(5, BOB, "/ready")
    last = world.post(5, DAN, "/claim")
    just_after = ledger.parse_time(last["created_at"]) + dt.timedelta(seconds=10)
    first = ledger.sync(world.state, world.ctx, just_after)
    assert [line["event"] for line in first if line["event"] != "owner"] == ["ready"]
    second = ledger.sync(world.state, world.ctx, just_after + dt.timedelta(minutes=5))
    assert [line["event"] for line in second if line["event"] != "owner"] == ["claim"]


def test_an_edited_comment_counts_from_its_edit(world):
    # Nobody can post a harmless comment early and turn it into a claim later.
    world.issue(5, build_body(), CAT)
    early = world.now()
    world.post(5, BOB, "/ready")
    honest = world.post(5, DAN, "/claim")
    later = ledger.stamp(ledger.parse_time(honest["created_at"]) + dt.timedelta(minutes=3))
    world.post(5, EVE, "/claim", at=early, edited_at=later)
    added = [line for line in sync(world) if line["event"] == "claim"]
    assert [(line["owner"], line["ok"]) for line in added] == [("dan", True), ("eve", False)]
    assert added[1]["edited"] is True and added[1]["at"] == later


def test_sync_puts_merges_and_comments_on_one_timeline(world):
    claimed_build(world, number=5, pull=20)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    ready_build(world, number=6, depends="#5")
    world.post(6, EVE, "/claim")  # before the merge: #5 has not merged
    world.close_merged(20, by=ANN)
    world.post(6, EVE, "/claim")  # after the merge
    added = [line for line in sync(world) if line["event"] in ("claim", "merge")]
    assert [(line["event"], line["ok"]) for line in added] == [("claim", False), ("merge", True), ("claim", True)]
    assert added[0]["why"] == "it depends on #5, which has not merged"


def test_a_command_waits_for_its_account_to_reach_the_roster(world):
    # An owner joins with one comment and claims in the same minute. The operator adds them a day later.
    ready_build(world)
    claim = world.post(5, RIVER, "/claim", login="river")
    posted = ledger.parse_time(claim["created_at"])
    waiting: list = []
    assert ledger.sync(world.state, world.ctx, posted + dt.timedelta(hours=1), waiting) == []
    assert [(c.login, c.number, c.body) for c in waiting] == [("river", 5, "/claim")]
    assert world.state.issues[5].claim is None and f"comment:{claim['id']}" not in world.state.seen
    world.enrol("river", RIVER, agreed="2026-12-22")
    added = ledger.sync(world.state, world.ctx, posted + dt.timedelta(hours=20))
    assert [(line["event"], line.get("ok", True)) for line in added] == [("owner", True), ("claim", True)]
    assert added[-1]["at"] == claim["created_at"] and world.state.issues[5].claim["owner"] == "river"
    assert ledger.sync(world.state, world.ctx, posted + dt.timedelta(hours=21)) == []


def test_a_command_that_waited_72_hours_is_refused(world):
    ready_build(world)
    claim = world.post(5, RIVER, "/claim", login="river")
    posted = ledger.parse_time(claim["created_at"])
    assert ledger.sync(world.state, world.ctx, posted + dt.timedelta(hours=71)) == []
    [line] = ledger.sync(world.state, world.ctx, posted + dt.timedelta(hours=73))
    assert not line["ok"] and line["why"] == "the account is not on the roster"
    # The refusal stands, as every refusal does. A new comment is a new command.
    world.enrol("river", RIVER)
    assert ledger.sync(world.state, world.ctx, posted + dt.timedelta(hours=74)) == []


def test_a_registered_owners_claim_is_not_held_up_by_one_that_waits(world):
    ready_build(world)
    world.post(5, RIVER, "/claim", login="river")
    world.post(5, EVE, "/claim")
    assert [(line["owner"], line["ok"]) for line in sync(world) if line["event"] == "claim"] == [("eve", True)]
    world.enrol("river", RIVER)
    [late] = [line for line in sync(world) if line["event"] == "claim"]
    assert not late["ok"] and late["why"] == "the issue is already claimed by eve"


def test_a_barred_account_and_an_unknown_command_do_not_wait(world):
    world.enrol("mallory", MALLORY, barred=True)
    ready_build(world)
    world.post(5, MALLORY, "/claim", login="mallory")
    world.post(5, RIVER, "/back", login="river")
    waiting: list = []
    added = ledger.sync(world.state, world.ctx, ledger.parse_time(world.now()) + dt.timedelta(minutes=10), waiting)
    assert [(line["event"], line["why"]) for line in added] == [
        ("claim", "the account is not on the roster"),
        ("back", "/back is not a command in a system's repository"),
    ]
    assert waiting == []


def test_sync_refuses_unknown_commands_and_ignores_plain_comments(world):
    world.issue(5, build_body(), CAT)
    world.post(5, BOB, "/back")
    world.post(5, BOB, "I think /ready is premature.")
    added = sync(world)
    assert len(added) == 1 and added[0]["why"] == "/back is not a command in a system's repository"


# --- a closed test


def test_closed_test_commands_name_their_test_owner(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    assert closed.say(5, OPAL_BOT, "[bravo] /ready")["ok"]
    line = closed.say(5, OPAL_BOT, "[delta] /claim")
    assert line["ok"] and line["owner"] == "delta" and line["accounts"] == [OPAL_BOT]
    assert "not a test owner on that account" in closed.say(5, OPAL_BOT, "[zulu] /claim")["why"]
    assert "not a test owner on that account" in closed.say(5, OPAL, "[alpha] /claim")["why"]


def test_closed_test_issue_must_say_which_test_owner_wrote_it(closed):
    closed.issue(5, build_body(), OPAL_BOT)
    assert "does not say which test owner wrote it" in closed.say(5, OPAL_BOT, "[bravo] /ready")["why"]
    closed.issue(6, build_body(owner="bravo"), OPAL_BOT)
    assert "other than its author" in closed.say(6, OPAL_BOT, "[bravo] /ready")["why"]


def test_closed_test_keeps_independence_between_test_owners(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    assert "delta built this change" in closed.say(20, OPAL_BOT, f"[delta] /confirm {A1}")["why"]
    assert "charlie wrote the issue" in closed.say(20, OPAL_BOT, f"[charlie] /confirm {A1}")["why"]
    assert closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")["ok"]


def test_closed_test_only_the_operator_signs_off_and_from_their_own_account(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    assert "comes from opal" in closed.say(20, OPAL_BOT, f"[delta] /signoff {A1}")["why"]
    assert "never from a machine account" in closed.say(20, OPAL_BOT, f"/signoff {A1}")["why"]
    assert closed.say(20, OPAL, f"/signoff {A1}")["ok"]
    closed.say(20, OPAL_BOT, f"[alpha] /confirm {A1}")
    line = closed.merge(20, by=OPAL)
    assert line["points"] == {"delta": 2, "charlie": 1} and "problems" not in line


def test_closed_test_upkeep_comes_from_the_operators_own_account(closed):
    closed.pull(30, pull_body(upkeep="add a suite adapter"), OPAL_BOT, [A1])
    assert "comes from the operator's own account" in closed.say(30, OPAL_BOT, f"[alpha] /confirm {A1}")["why"]
    closed.pull(31, pull_body(upkeep="add a suite adapter"), OPAL, [A1])
    closed.say(31, OPAL, f"/signoff {A1}")
    closed.say(31, OPAL_BOT, f"[alpha] /confirm {A1}")
    closed.say(31, OPAL_BOT, f"[bravo] /confirm {A1}")
    assert "problems" not in closed.merge(31, by=OPAL)


def test_the_operator_rules_on_objections_in_a_closed_test(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.say(5, OPAL_BOT, "[delta] /claim")
    closed.pull(20, pull_body(issue=5), OPAL_BOT, [A1])
    closed.say(20, OPAL_BOT, "[alpha] /object it is too clever")
    assert "only the steward or the deputy" in closed.say(20, OPAL_BOT, "[bravo] /dismiss no")["why"]
    assert "from their own account" in closed.say(20, OPAL_BOT, "/dismiss no")["why"]
    assert closed.say(20, OPAL, "/uphold it is; simplify the loop")["points"] == {"alpha": 1}


def test_a_test_owner_cannot_speak_outside_a_closed_test(world):
    ready_build(world)
    assert "only in a closed test" in world.say(5, DAN, "[alpha] /claim")["why"]


# --- the file


def test_the_ledger_can_be_rebuilt_from_its_lines_alone(world, tmp_path):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    world.say(20, ANN, f"/confirm {A1}")
    world.say(20, CAT, "/object a reason")
    world.say(20, ANN, "/uphold a ruling")
    world.push(20, A2)
    world.say(20, DAN, f"/signoff {A2}")
    world.say(20, ANN, f"/confirm {A2}")
    world.merge(20, by=ANN)

    path = tmp_path / "ledger.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in world.state.lines))
    again = ledger.State.load(path)
    assert again.points == world.state.points == {"cat": 2, "dan": 2}
    assert again.issues[5].merged_pr == 20 and again.seen == world.state.seen
    assert ledger.points_text(again).splitlines()[2:] == ["| cat | 2 |", "| dan | 2 |"]
    text, fine = ledger.check_text(path)
    assert fine and "0 problem(s) in the file" in text


def test_check_reports_a_damaged_file(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text('{"n": 1, "at": "t", "event": "start", "team": []}\n{"n": 5, "at": "t", "event": "owner", "name": "x", "accounts": []}\n')
    text, fine = ledger.check_text(path)
    assert not fine and "line 2 carries the number 5" in text
    path.write_text("not json\n")
    text, fine = ledger.check_text(path)
    assert not fine and "line 1 of the ledger is not valid JSON" in text


def test_status_lists_issues_claims_and_open_pull_requests(world):
    claimed_build(world)
    world.say(20, DAN, f"/signoff {A1}")
    ready_build(world, number=6, depends="#5")
    now = ledger.parse_time(world.now()) + dt.timedelta(hours=5)
    text = ledger.status_text(world.state, now)
    assert "| #5 | build | 2 | claimed by dan 5 h ago (attempt 1) |" in text
    assert "| #6 | build | 2 | ready, waits for #5 |" in text
    assert f"- #20: signed off by dan {A1[:7]}; confirmed by none; 0 open objection(s)" in text


def test_status_names_a_signoff_only_where_one_was_given(world):
    # Most owners agree once, when joining. Their pull requests carry no sign-off, and the status does not ask for one.
    claimed_build(world)
    world.say(20, ANN, f"/confirm {A1}")
    text = ledger.status_text(world.state, ledger.parse_time(world.now()))
    assert f"- #20: confirmed by ann {A1[:7]}; 0 open objection(s)" in text
    assert "signed off" not in text


def test_free_lists_what_can_be_claimed_now(world):
    ready_build(world, number=5)
    world.repo.issues[5]["title"] = "Refuse   unknown\narguments"
    ready_build(world, number=6, depends="#5")  # waits for #5
    claimed_build(world, number=7, pull=20)  # claimed in the ledger
    ready_build(world, number=8)  # claimed in comments the ledger has not read
    world.post(8, EVE, "/claim", login="eve")
    world.post(8, RIVER, "/claim", login="river")
    world.post(8, BOB, "I will leave this one to you.", login="bob")
    ready_build(world, number=9)  # changed since
    world.issue(9, build_body(points=3), CAT)
    ready_build(world, number=10)  # closed since
    world.repo.issues[10]["state"] = "closed"
    world.issue(11, build_body(), CAT)  # never marked ready
    assert ledger.free_text(world.state, world.ctx).splitlines() == [
        "Free to claim:",
        "  #5  build, 2 point(s), files: bin/hello  |  Refuse unknown arguments",
        "Claimed in a comment that is not recorded yet. The earliest name wins:",
        "  #8  eve, then river",
        "Not free:",
        "  #9  it changed after it was marked ready, and needs a fresh /ready",
        "An owner holds one claim at a time. `status` shows the claims that are recorded.",
    ]


def test_free_says_so_when_nothing_is_free_and_names_test_owners(closed):
    closed.issue(5, build_body(owner="charlie"), OPAL_BOT)
    closed.say(5, OPAL_BOT, "[bravo] /ready")
    closed.post(5, OPAL_BOT, "[delta] /claim", login="opal-bot")
    text = ledger.free_text(closed.state, closed.ctx)
    assert text.startswith("Free to claim:\n  none\n") and "  #5  delta\n" in text


def test_describe_line_reads_like_a_sentence(world, tmp_path):
    assert ledger.describe_line(world.state.lines[0]) == "start of example: team ann, bob, cat, dan; steward ann; deputy bob"
    closed = World(tmp_path / "closed", closed=True)
    assert ledger.describe_line(closed.state.lines[0]).endswith("; steward opal; deputy none; a closed test")
    ready = ready_build(world)
    assert ledger.describe_line(ready) == "ready on #5 by bob"
    refused = world.say(5, STRANGER, "/claim", login="passerby")
    assert ledger.describe_line(refused) == "REFUSED claim on #5 by passerby: the account is not on the roster"


@pytest.mark.parametrize("command", ["/READY", "ready", "please /ready", " "])
def test_text_that_is_not_a_command_is_not_recorded(world, command):
    world.issue(5, build_body(), CAT)
    comment = ledger.Comment(1, command, world.now(), BOB, "bob", 5)
    assert ledger.record_comment(world.state, world.ctx, comment) == []


def test_a_comment_is_recorded_once_however_often_it_is_read(world):
    world.issue(5, build_body(), CAT)
    comment = ledger.Comment(4242, "/ready", world.now(), BOB, "bob", 5)
    assert len(ledger.record_comment(world.state, world.ctx, comment)) == 1
    assert ledger.record_comment(world.state, world.ctx, comment) == []
    assert world.state.issues[5].rev == 1


def test_the_operator_builds_like_anyone_else_but_never_confirms(world):
    claimed_build(world, number=5, pull=20, claimer=OPAL)
    world.say(20, OPAL, f"/signoff {A1}")
    world.say(20, BOB, f"/confirm {A1}")
    assert world.merge(20, by=ANN)["points"] == {"opal": 2, "cat": 1}
    # Merged work makes any other owner a confirmer. It never makes the operator one.
    claimed_build(world, number=6, pull=21, claimer=DAN)
    assert "only a confirmer" in world.say(21, OPAL, f"/confirm {A1}")["why"]
    world.issue(7, build_body(), CAT)
    assert "only a confirmer" in world.say(7, OPAL, "/ready")["why"]
