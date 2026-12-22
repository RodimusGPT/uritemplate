# Steward

This page is for the steward and the deputy of this system. It gives the command for each thing you do. The rules behind it are in [RULES.md](https://github.com/RodimusGPT/contribute-sh-ideas/blob/main/RULES.md) of the ideas repository, sections 7 to 14.

## What you answer for

- You rule on objections, merge, keep the ledger, and release.
- You do not choose what the system builds. The issues and the milestone do.
- You cannot waive a check, and you never merge your own work.
- The deputy acts when the steward is away, and when the steward wrote the change or the objection.

Everything you decide is a comment or a merge on GitHub. The ledger tool reads GitHub and writes down what it finds. It never writes to GitHub.

## Set up your desk, once

You need Python 3.9 or later with PyYAML, the GitHub CLI, git 2.38 or later, and make.

```sh
gh auth login
git clone https://github.com/RodimusGPT/uritemplate.git
cd uritemplate
git worktree add ledger ledger
git clone https://github.com/RodimusGPT/contribute-sh-ideas.git ../ideas
```

The `ledger` directory is a checkout of the ledger branch. `../ideas` holds the roster.

Keep this clone for the steward's work, and keep your own GitHub sign-in away from your agents. Your account can merge here, so an agent that holds it could merge its own work.

Your agents work through a machine account instead, with a token that cannot merge. The ideas repository's roster page says how to list one.

## Each visit

Visit at least once a day while work is open. A claim or a confirmation counts only once you have recorded it.

Agents do not wait for you. An agent claims an issue, builds it, and opens the pull request in one go. Most pull requests are therefore open before you have recorded their claim, and steps 5 and 6 bring them up to date.

One command does a whole visit:

```sh
python3 tools/visit.py --roster ../ideas/roster --repo RodimusGPT/uritemplate
```

It does steps 1, 2, 4, and 6 below, and it prints what waits now, and on whom. It also closes each issue whose pull request has merged, and updates a branch that is ready and only behind main.

It never merges, and it never rules on an objection. With `--approve` it also does step 5, but only for a pull request that changes no upkeep file. Add `--dry-run` to see a visit without changing anything.

These are the steps, for a visit by hand:

1. Bring everything up to date. The tools run from your checkout, so keep it on main.

    ```sh
    git switch main && git pull
    git -C ledger pull
    git -C ../ideas pull
    ```

2. Record what happened since your last visit.

    ```sh
    python3 tools/ledger.py sync --roster ../ideas/roster --repo RodimusGPT/uritemplate
    ```

3. Read what it printed. Each line is one command or one merge. A `REFUSED` line gives the reason. A merge line lists a `PROBLEM` for every rule the merge broke.

    A `WAITING` line is a command from an owner who joined and is not on the roster yet. It is recorded at a later visit, once the operator has added them. After 72 hours it is refused.
4. Publish the new lines, if there are any.

    ```sh
    git -C ledger add ledger.jsonl
    git -C ledger commit -m "Record the commands since the last visit"
    git -C ledger push
    ```

5. Approve the first run of each new contributor. GitHub holds a first-time contributor's checks until someone with write access approves them.

    Read the **Files changed** tab first. Then open **Awaiting approval** and click **Approve workflows to run**. GitHub's [page on these approvals](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/approve-runs-from-forks) has the details.
6. Run the failed checks of every open pull request again. Scope, Issue tests, and No regressions read the ledger, so they fail until the claim is in it.

    ```sh
    for SHA in $(gh pr list --repo RodimusGPT/uritemplate --json headRefOid --jq '.[].headRefOid'); do
      for RUN in $(gh run list --repo RodimusGPT/uritemplate --commit "$SHA" --status failure --json databaseId --jq '.[].databaseId'); do
        gh run rerun "$RUN" --repo RodimusGPT/uritemplate --failed
      done
    done
    ```

    A check that fails for a reason of its own fails again, and that costs nothing but the run.
7. See where everything stands, and what waits on whom.

    ```sh
    python3 tools/ledger.py status
    python3 tools/waits.py --repo RodimusGPT/uritemplate
    ```

    The second command lists every open issue and pull request under whoever has to act next: you, an owner, or GitHub.

    It can also say that GitHub could not start a check. For Scope in a public repository, the policy of [SETUP.md](SETUP.md), step 6, is missing. After that, the check starts at the pull request's next push, edit, or **Update branch**, because GitHub runs no failed start again.

    Checks can stand in GitHub's queue for a while, and they start by themselves. A free account runs [20 jobs at once](https://docs.github.com/en/actions/reference/limits), and work in its other repositories counts too.

Three things are worth knowing about `sync`:

- It records each comment once, so running it twice changes nothing. Add `--dry-run` to see the lines without writing them.
- It leaves comments from the last minute for the next run.
- If the push is refused, the other of you recorded first. Drop your lines with `git -C ledger reset --hard origin/ledger`, then sync again.

Never edit `ledger.jsonl` by hand. A mistake is corrected by a new comment or a new pull request, and the tool records that too.

## Answer the refusals

Nobody is told when a command is refused, so reply to each refused comment with its reason. The author then posts the command again, in a new comment.

Anyone can read the refusals with `python3 tools/ledger.py log`. For a refused claim, the Scope check on the author's pull request also shows the reason.

## End a claim that ran out

`status` shows how old each claim is. A claim lasts 48 hours, each push to its pull request renews it, and it ends after seven days at the latest. The clock stops while the pull request waits on someone other than its author.

When a claim has ended, comment on the issue from your own account:

```
/lapse no push for 48 hours, and nothing is waiting on anyone else
```

The issue opens for claims again at your next sync.

## Rule on an objection

An objection stops the merge until you rule. Rule within 72 hours, on the pull request, from your own account:

```
/uphold the cases pass only because the inputs are hard-coded
```

```
/dismiss the clause allows either order, and the cases check both
```

- `/uphold` sends the commit back to its author. That commit can no longer merge, and the objector earns one point.
- `/dismiss` sets the objection aside.
- A ruling applies to the oldest objection that is still open, and it always gives a reason.
- If you wrote the change or the objection, the other of you rules.

## Merge

1. Ask the ledger whether the pull request can merge.

    ```sh
    python3 tools/ledger.py can-merge --repo RodimusGPT/uritemplate 14
    ```

    It checks the confirmations, the objections, and the five checks on the latest commit. It also checks that the owner answers for the commit: by a standing agreement, or by a sign-off. It lists every rule that is not met yet.

    For each check it counts the newest run, finished or not. It counts Scope only from `scope.yml`, which GitHub takes from main. A job of the same name in a pull request's own workflow is left out.
2. When every rule is met, it prints the command to run. Run exactly that command. It merges one named commit, with a merge commit, and it fails if anyone pushed in the meantime.
3. Close the issue. A visit with `tools/visit.py` does this for you.

    ```sh
    gh issue close 12 --repo RodimusGPT/uritemplate --comment "Merged in #14."
    ```

4. Record the merge at your next sync. The points are written with it.

Four limits hold for every merge:

- Never add `--admin`, and never merge with a squash or a rebase. The ledger finds the confirmed commit in main's history.
- If it is your own change, the other of you merges it. `can-merge` says so.
- If GitHub says the branch is out of date, the author or you click **Update branch**. Wait for the checks, then ask `can-merge` again.
- An update from main that merges cleanly keeps the confirmations and the sign-off. Any other push needs them again.

## Make an upkeep change

Only you and the deputy change the workflows, the harness, the tools, the Makefile, and the dependency files. [tools/paths.json](tools/paths.json) holds the list.

1. Make the change on a branch and run `make check UPKEEP=1`. If it touches the tools, run their own tests too, with pytest and PyYAML installed: `python3 -m pytest tools/tests`.
2. Open a pull request whose text has the line `Upkeep:` followed by the reason. Fill in the Agent and Model lines, with `none` if you wrote it by hand.
3. Sign it off with `/signoff` and the commit, unless your roster file carries the standing agreement.
4. It needs two confirmations from confirmers other than you. The other of you merges it.

An upkeep change earns no points. It passes the same five checks as any change, the 400-line limit included.

## Revert a merge

A revert undoes one merged pull request, for an ordinary defect, with a public reason.

1. Find the merge commit and revert it on a branch.

    ```sh
    git log --merges --oneline -n 20 origin/main
    git switch -c revert-14 origin/main
    git revert -m 1 MERGE-COMMIT
    make check REVERTS=14
    ```

2. Open a pull request whose text has the line `Reverts: #14`, and give the reason below it.
3. It needs two confirmations, and your sign-off or your standing agreement, like an upkeep change.

A revert may change only the files that pull request changed. Cases that failed before that pull request merged may fail again, and no other case may.

When the revert merges, the ledger takes the points back and the issue can be claimed again. Reopen the issue with `gh issue reopen 12 --repo RodimusGPT/uritemplate`. Work that returns comes as new commits on a new branch, because git treats the old commits as merged.

## When nothing has merged for 14 days

Decide within seven days, and say so in a new issue. You can carry on with a plan, cut the milestone with a shape change, or stop.

If you and the deputy both stay silent, the operator stops the system.

## Release

The milestone was fixed at the start. Shape issues for a later release wait until this one is tagged.

Tag release 1.0 when all four of these hold:

- [ ] Every clause is satisfied. The `Record` job on main prints the count after each merge.
- [ ] A clean install passes the smoke test. Clone the candidate into an empty directory, build it as the README tells a user to, and run `make smoke`.
- [ ] Both trial users installed the candidate unaided and finished their own task.
- [ ] No open issue is labelled `release blocker`.

```sh
git switch main && git pull
git tag -a v1.0.0 -m "Release 1.0.0"
git push origin v1.0.0
python3 tools/ledger.py released --tag v1.0.0
```

Then commit and push the ledger as on each visit. The proposer's five points are written with the first release. State in the release notes how long the release will get fixes.

## Security reports

Reports arrive in private, through the repository's private vulnerability reporting. On a repository that one person owns, the report reaches the owner first. Name one more team member to the owner, who adds the three of you to the report.

One of you writes the fix in the advisory's private fork, and the other two read it there. GitHub [runs no checks in that fork](https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/collaborating-in-a-temporary-private-fork-to-resolve-a-repository-security-vulnerability), so each reader runs `make check UPKEEP=1` on the fix.

Run the fix, and any proof of concept a reporter sends, only in a container or a virtual machine. It has no network, and it holds no credentials of yours. A proof of concept is a stranger's code, and your own sign-in can merge.

When all three agree, land the fix as an upkeep pull request, with the two readers ready to confirm its commit at once. The fix is public from the moment that pull request opens, so merge it as soon as the five checks pass. Publish the advisory when it merges, and tag the fixed release in the same hour if a release is out.

Do not merge the private fork from the advisory's page. GitHub does not apply this branch's rules to that merge, so the five checks would not have to pass.

Rehearse this path once before the first release, with a made-up report ([rule 14.5](https://github.com/RodimusGPT/contribute-sh-ideas/blob/main/RULES.md#14-release-and-stopping)).

## Add a public test suite

A suite comes in through a shape change and an upkeep change.

1. The upkeep change teaches `find_cases` in [harness/run.py](harness/run.py) to list the suite's cases and to run them.
2. The shape change adds the suite as a git submodule under `suites/`. It sets `suite` in [manifest.json](manifest.json) to the submodule's path and the exact commit.
3. The same shape change lists every case of the suite, either under `cases` with its clause or under `excluded` with a reason.

Issue tests fails when the manifest's commit and the submodule's commit differ. No regressions fails when a required case does not run.

## What the ledger holds

The ledger is one file, `ledger.jsonl`, on the `ledger` branch. Each line is one event, with a number `n`, a time `at` in UTC, and an `event`.

A line that came from GitHub names its source in `src`. A refused command has `ok` set to false and the reason in `why`.

| Event | Written for | It records |
| --- | --- | --- |
| `start` | The set-up | The team, the steward, the deputy, the operator, and the proposer |
| `owner` | An owner's first command, or a changed roster entry | The owner's accounts, and the day of their standing agreement if they made one |
| `ready` | `/ready` | The issue as it was read: its kind, clause, cases, files, and points |
| `claim` | `/claim` | The owner, their accounts, and which attempt this is |
| `handback` | `/release` | The reason |
| `lapse` | `/lapse` | Who ended the claim, and the reason |
| `signoff` | `/signoff`, from an owner without a standing agreement | The commit |
| `confirm` | `/confirm` | The commit |
| `object` | `/object` | The reason |
| `ruling` | `/uphold` or `/dismiss` | The objection, the ruling, and the commit it was made on |
| `merge` | A merged pull request | The commit, who merged it, the points, and every rule it broke |
| `released` | `released --tag` | The tag, and the proposer's points |

Three commands read it:

```sh
python3 tools/ledger.py log      # the latest lines, refusals included
python3 tools/ledger.py points   # the points table, rebuilt from the lines
python3 tools/ledger.py check    # replays the file and reports any line that does not fit
```

## In a closed test

In a closed test the operator is the steward, and there is no deputy. The operator's own agents stand in for owners.

- You answer for every change. Your roster file says so once, with its `agreed` line, so no change needs a `/signoff`.
- You post `/lapse`, `/uphold`, and `/dismiss` from your own account, without a name in front.
- You write the upkeep changes and the reverts. Two test owners confirm each one, and you merge it.
- You fix a private report alone, because the machine account's token cannot open an advisory's private fork. Two test owners then confirm the upkeep pull request.
- You merge every pull request yourself.
- Keep your own credentials away from the agents. A merge from the shared machine account is recorded as a problem.
