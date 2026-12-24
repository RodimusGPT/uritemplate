# Set-up

This page is for the operator. It turns this template into the repository of one system. Do it once, when a pick has a team, and keep to the order of the steps.

You need Python 3 with PyYAML, the GitHub CLI, git 2.42 or later, make, and perl. You also need a checkout of the ideas repository beside this one, at `../ideas`.

The steps use two stand-ins. `OWNER` is the account that owns the repositories, and `SYSTEM` is the name of the system's repository.

In a closed test, `tools/round.py` of the ideas repository makes the settings of steps 5 to 8, 10, and 12 for you. It asks at your terminal, once the repository is public.

## Before the first system: make this a template

Put these files in a repository of their own. In its settings, select **Template repository**. GitHub's page on [template repositories](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-template-repository) shows where.

## 1. Create the repository

On the template's page, click **Use this template**, then **Create a new repository**. Choose the owner and the name, leave **Include all branches** off, and click **Create repository from template**.

Make it public. Four things depend on that:

| What | Why it needs a public repository |
| --- | --- |
| The five required checks | On a free plan, GitHub [protects branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) only in public repositories. |
| Pull requests from forks | In a private repository that one person owns, [every collaborator can push](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/permission-levels-for-a-personal-account-repository). Nobody could fork it without also being able to merge. |
| Required fields on the issue forms | GitHub [enforces them](https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-githubs-form-schema) only in public repositories. |
| Private vulnerability reporting | GitHub [offers it](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository) to public repositories. |

## 2. Name it, and choose the licence

Clone the new repository and replace the stand-ins in three files. Put your own values in place of `acme`, `widget`, and `7`.

```sh
git clone https://github.com/OWNER/SYSTEM.git
cd SYSTEM
perl -pi -e 's{OWNER/ideas}{acme/ideas}g; s{OWNER/SYSTEM}{acme/widget}g; s{SYSTEM}{widget}g; s{IDEA-NUMBER}{7}g' README.md CONTRIBUTING.md STEWARD.md
git grep -nE 'OWNER/|SYSTEM|IDEA-NUMBER' -- README.md CONTRIBUTING.md STEWARD.md
```

The last command prints nothing when every stand-in is replaced.

Then open `README.md`. Delete the note at the top, and add one line that says what the system is.

Replace `LICENSE` with the licence the system carries. A closed test can keep the placeholder. Choose the licence before outside owners join, because each owner contributes their changes under the repository's licence.

Commit and push. Nothing protects main yet, so this one push goes straight in.

```sh
git commit -am "Name the system"
git push
```

## 3. Create the labels and the milestone

```sh
gh label create build --repo OWNER/SYSTEM --description "Code that turns the cases of one clause green"
gh label create shape --repo OWNER/SYSTEM --description "New clauses, or new cases for a clause"
gh label create "release blocker" --repo OWNER/SYSTEM --description "Must be closed before the release is tagged"
gh api repos/OWNER/SYSTEM/milestones -f title="1.0" -f description="The first release, as the idea describes it"
```

The issue forms add `build` and `shape` only when those labels exist.

## 4. Start the ledger

The ledger lives on its own branch. Create the branch as a second working directory, write the first lines, and push.

```sh
git worktree add --orphan -b ledger ledger
python3 tools/ledger.py start --roster ../ideas/roster --system SYSTEM --idea 7 \
    --team ann,bob,cat,dan --steward ann --deputy bob --proposer eve
git -C ledger add ledger.jsonl
git -C ledger commit -m "Start the ledger"
git -C ledger push -u origin ledger
```

- `--team` takes the roster names of the backers who recommitted. A team has at least four.
- `--steward` and `--deputy` are the two the team named.
- `--proposer` is the roster name of whoever opened the idea, or `@login` if they are not on the roster.
- For a closed test, name yourself as `--steward`, leave `--deputy` out, and add `--closed-test`.

`start` refuses a team that breaks the rules, and it runs only once. Scope fails on every pull request until this branch exists.

## 5. Allow only merge commits

In **Settings**, under **Pull Requests**, keep **Allow merge commits** selected. Clear **Allow squash merging** and **Allow rebase merging**.

The ledger and the checks look for each confirmed commit in main's history. Only a merge commit keeps it there.

## 6. Set the Actions settings

In **Settings**, **Actions**, **General**:

- Under **Approval for running fork pull request workflows from contributors**, keep **Require approval for first-time contributors**. The stricter **Require approval for all external contributors** is fine too.
- Under **Workflow permissions**, choose the read-only option.
- Leave **Allow GitHub Actions to create and approve pull requests** cleared.

Then let the Scope check start. Since December 2026, GitHub [blocks](https://docs.github.com/actions/reference/security/securely-using-pull_request_target#default-policy-for-pull_request_target) workflows that start on `pull_request_target` in a public repository. The Scope check is one, so that a pull request cannot change it.

In **Settings**, **Actions**, **Policies**, add a policy and make it active. Target the workflow path `.github/workflows/scope.yml`. Under **Restrict events**, allow `pull_request_target` and nothing else.

That workflow never checks out and never runs a pull request's code, which is what makes the event safe there. GitHub's page on [controlling workflow execution](https://docs.github.com/actions/how-tos/administer/control-workflow-execution) shows the policy pages.

Make this policy before the first pull request opens. Where one opened earlier, its run of `scope.yml` failed at startup, and GitHub does not run that run again. Scope then starts at that pull request's next push or edit, or when its branch is updated from main.

## 7. Protect main

In **Settings**, **Branches**, click **Add classic branch protection rule**. Set **Branch name pattern** to `main`, and select:

- **Require a pull request before merging**, with **Require approvals** cleared. Confirmations are comments, and the ledger counts them.
- **Require status checks to pass before merging**, and under it **Require branches to be up to date before merging**.
- **Do not allow bypassing the above settings**. Without it, the rule does not bind you.

Leave **Allow force pushes** and **Allow deletions** cleared, and click **Create**.

The five checks cannot be picked yet. GitHub offers a check only after it [has completed successfully](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/collaborating-on-repositories-with-code-quality-features/troubleshooting-required-status-checks) in the repository during the past seven days. Step 12 comes back to this.

## 8. Protect the ledger

Add a second classic rule with the pattern `ledger`. Select only **Do not allow bypassing the above settings**, so that the rule binds you as well.

A protected branch refuses force pushes and deletions, so a recorded line stays recorded.

## 9. Give the steward and the deputy access

In **Settings**, **Collaborators**, click **Add people** for the steward, and again for the deputy. Each has to accept the invitation.

Add nobody else, and never an account that an agent uses. On a repository that one person owns, every collaborator can push to the ledger and merge pull requests.

In a closed test, add nobody. The machine account works from its own fork.

## 10. Turn on private vulnerability reporting

In **Settings**, **Advanced Security**, click **Enable** beside **Private vulnerability reporting**.

Reports reach you, as the owner. Add the steward and the deputy to each report as soon as it arrives.

## 11. Check the set-up, and announce it

```sh
make build && make cases && make lint
python3 tools/ledger.py status
python3 tools/ledger.py check
```

The template builds, its one case passes, and the status names the team as the pick did.

Then try a direct push. GitHub must refuse it.

```sh
git commit --allow-empty -m "This push must be refused"
git push
git reset --hard origin/main
```

If the push goes through, the rule of step 7 is not in force. Fix it before anyone opens a pull request.

Last, link the repository under "Current system" in the ideas repository's README, and send the steward and the deputy to [STEWARD.md](STEWARD.md).

## 12. After the first pull request passes: require the five checks

When the first pull request shows five green checks, edit the rule for `main`. In the search field under **Require status checks to pass before merging**, pick each of these:

- `Scope`
- `Build`
- `Issue tests`
- `No regressions`
- `Size and format`

Do this before anything merges. Until it is done, only the steward's `can-merge` step stands between a failing change and main.

## What you keep doing

- Keep the two rules as steps 7, 8, and 12 set them. Only you can change them, and no rule lets you relax one.
- Approve nothing and merge nothing here. The steward does that.
- When the system is released or stopped, follow "When a system ends" in the ideas repository's `OPERATOR.md`.
