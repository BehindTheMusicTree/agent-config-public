---
name: create-pr
description: Produce a PR description for the current branch, push it, and open the PR — including a changelog entry if needed and a proposed merge title.
---

Resolve `SKILL_REPO_ROOT` from this SKILL.md’s actual location: if the skill directory is a symlink, read that link once (`readlink`) and follow no further symlink; then take the grandparent directory of the result. Set this environment variable before running the commands below; it must contain the shared `scripts/` directory.

Write a PR description for the current branch, push, and open the PR. Optional `--draft`: **user-provided arguments** — if present, add `--draft` in Step 10. `--no-auto-merge` skips Step 11.

## PR intent and review depth

Read `$SKILL_REPO_ROOT/references/pr-policy.md` once. It owns the intent/depth criteria and reviewer contract shared with CI and release. Accept `--intent`, `--depth`, `--base`, and `--draft`; apply project conventions and resolve the actual source/target. When opening or updating a back-merge PR, prepare the dedicated integration branch as specified there before collecting context. Carry existing evidence through nested calls; a request for light review cannot override identified risk.

## Step 1 — Base branch and commits

Fetch origin before collecting context, including `origin/develop` explicitly for a back-merge. Use that remote-tracking branch as the back-merge base.

```bash
python3 "$SKILL_REPO_ROOT/scripts/pr-context.py" --github [--base <ref>] [--intent <intent>] [--depth <depth>]
```

If the context reports `already_integrated` for a back-merge, stop without opening a PR. Use the JSON’s `flow`, `branch_prefix`, `pr_template`, `merge_method`, `release_please`, `base_ref`, pinned SHAs, commit subjects, changed files, and separate worktree state. The script reuses the branch detector and reads `origin/<trunk>` without fetching; pass `--base <ref>` for an explicit base. Resolve the PR target branch from that base. Commits remain the source of truth. Counts marked `omitted` require targeted Git reads before conclusions about the complete change. `--validation-log <path>` references existing evidence without certifying test success.

If the user asked only for a PR description, after collecting context go directly to Steps 6 and 8. Do not edit the changelog, rename the branch, or prepare a PR.

## Step 2 — Branch prefix (Gitflow only)

Act only when the JSON’s `branch_prefix` is `invalid`; `valid` and `n/a` need nothing. Valid prefixes: `feature/`, `release/`, `hotfix/`, plus any prefix this repo already uses consistently (check `git branch -a --format='%(refname:short)'`, e.g. `fix/`) — if the current one is such a prefix, skip the rename.

Otherwise propose a name (`feature/` for new work, `hotfix/` only if cut from `main`), keeping the rest of the name. Confirm before renaming:
- Local: `git branch -m <old> <new>`.
- If `origin/<old>` exists, renaming the remote drops any PR/review thread on it — get a separate explicit confirmation, then:
  ```bash
  git push -u origin <new>
  git push origin --delete <old>
  ```

## Step 3 — Changelog

Skip for `back-merge`, and when the JSON’s `release_please` is not `none`: the changelog is generated from the PR title. Otherwise, if a changelog exists (`CHANGELOG.md`, `HISTORY.md`, …) and doesn't cover this branch, add an entry in the file’s existing format without asking, under `[Unreleased]`: one plain-language line describing the effect for users/devs, not a commit message. Reuse an existing category heading under `[Unreleased]` and create one only if that category is missing, following the file’s existing order and format. Do not edit headings or entries in released versions.

## Step 4 — AGENTS.md

If `AGENTS.md` exists and this PR adds or contradicts a convention, dependency, or workflow a future session needs to know, propose a minimal bullet edit and wait for approval. Otherwise skip silently.

## Step 5 — Intent checks and validation

Select and announce intent/depth with evidence from the hunks, using the shared policy. Perform its intent-specific checks and coverage analysis in the principal session; delegate a bounded specialist task only when a concrete risk requires it. For intent `change`, fill every test and documentation gap identified by the policy's `change` checks before opening a ready PR (other intents follow their own policy sections), run new tests, and reuse prior checks only under the policy's evidence rules. A separate test agent is not the default.

Refresh affected validation after a base merge.

## Step 6 — Body

Use the template named by the JSON’s `pr_template` (`source`: `local` → read the path; `org` → `gh api -H "Accept: application/vnd.github.raw+json" repos/<owner>/.github/contents/<path>`, the part after the colon, because the script passes the body unchanged and GitHub’s automatic templates never apply). For `none`, use the built-in one:
```
## Summary
## Issues
## Changes
## Test plan
## Screenshots
## Risk
## How to revert
## Deployment notes
## Post-deploy verification
```
Test plan: commands run and results. Screenshots: UI changes only, before/after. Risk: intent and depth with the reason, breaking changes, and review findings left awaiting a decision or `pre-existing` with their proposed issues (or none). How to revert: revert of the merge, flag, down migration or deployment rollback. Deployment notes: what must happen before or during deployment, derived from the diff and what it depends on or affects: migrations and backfills, configuration and environment, deployment order across repositories or services, target branch under Gitflow. Write each note as an actionable instruction (what, where, when, and who acts), or `N/A` with its reason. Before writing them, read the delivery rule the global instructions route the repository's releases and deployments to, if one applies. When it names a coordination record that covers this repository (such as an open coordinated release), reference that record; in a public repository, put private operational detail in the record, not in the PR. Update the record as the rule specifies only when opening or updating a PR, after the final review settles the notes. For intent `release`, aggregate the Deployment notes read from the merged body of every PR in the release range, each with its PR reference, or its commit SHA with notes derived from the diff for a commit without a PR, deduplicated and in deployment order, or `N/A` when none applies. The final review checks the notes against the diff (Step 9a). Post-deploy verification: what to observe after release or deployment, when, and the issue that tracks it.

Link the issues the branch works on, found in the task, branch name, commits and session, in the Issues section (Summary when the template has none). Use `Closes #N` (`Closes owner/repo#N` across repositories) only when merging fully meets the issue's closure criterion. Use `Refs #N` for a tracking parent, partial work, or a criterion that needs a release, deployment, publication or later run; name that check under the post-deploy section (a `Post-deploy:` item of Deployment notes when the template has none). Before choosing the keyword, read the shared issue rule the global instructions route the repository's GitHub issues to, if one applies: its scope covers the issues a PR links. When that rule routes such checks to a shared checks issue and sets the work issue's closure at merge, use `Closes #N`, add the checks to that issue as the rule specifies right after opening the PR and before arming auto-merge, read the issue back and put its reference under the post-deploy section (or the `Post-deploy:` item); a post-deploy section that names the issue without that reference is incomplete, and such a check is never reported as remaining work. Otherwise propose a follow-up issue for the check, created only with approval. A closing keyword acts only on a PR targeting the default branch: for another target, such as a Gitflow hotfix to `main`, report that the issue must be closed by hand after merge.

Before the PR body is final, read the plan files under `<store>/agent-plans/<repo>-<branch>/` (`<store>` as defined in the global instructions), if any; the worktree reaper deletes them with the branch after merge. List every planned step the merge does not complete (operator actions, runs, verification, later PRs, issue updates or closures). A step tied to this deployment also goes into the Deployment notes or a `Post-deploy:` item. Every listed step is carried to an open issue after the PR is opened (Step 10). A step recorded only in the plan, the session or a merged PR body counts as lost, unless the user waived it. A consumer bump is the exception when this skill runs inside `create-pr-and-fix-ci`: a step that bumps, in another repository, a library this PR releases, when the context reports `release_please: auto_merge` and the title type is releasable (an expected release in the output). Do not carry it to an issue; put it in the Deployment notes as a `Post-release:` item naming the package and the consumer repositories, and report it under **Consumer bumps** in the output. `create-pr-and-fix-ci` opens those bump PRs once the release is published (its Step 3b). When this skill runs on its own, or no release is expected, a consumer bump is an ordinary plan step.

Fill every section; mark N/A sections as such rather than deleting the heading.

## Step 7 — Title

Conventional Commits, ≤72 chars: `<type>(<scope>): <description>`, type ∈ `feat fix refactor chore docs test perf ci build style`, chosen by the dominant change. When `release_please` is not `none`, the title also sets the version: apply the policy's **Release-please repositories** section.

## Step 8 — Save the body

Write **only the body** (no title, no wrapper headings — it's passed verbatim as `--body-file`) to the per-worktree git directory, never into the working tree:
```bash
git rev-parse --path-format=absolute --git-path pr-description.md
```
This is the single location for every repository, with no per-repository override. Overwrite any existing file there. Report the absolute path after writing and use it as `<path>` for both PR creation and updates. The file is outside the working tree, needs no `.gitignore` entry, and is deleted with a linked worktree. If the user only asked for a PR description, stop after writing and reporting it; do not commit, push or open/update a PR.

## Step 9 — Sync with base

```bash
git fetch origin <base-branch>
git log HEAD..origin/<base-branch> --oneline
```

Non-empty → `git merge origin/<base-branch>` (merge, not rebase — the branch may be shared) and resolve conflicts before continuing.

Refresh the context after tests/docs, edits, or a base merge so the PR text describes what will actually be pushed.

## Step 9a — Review the final state

Invoke the `review` skill (`/skill:review` in Pi, `/review` in Kiro) for the final code and integration state, passing the selected intent/depth, pinned range, applicable evidence and the drafted Deployment notes as a focused question: does each note match the diff, and is any required note missing? This skill's invocation is the user's explicit request for the fresh reviewer `review` uses; do not ask again. Reuse an existing review only when its range and relevant inputs still apply; disclose any unavailable independent-review capability. Settle every `introduced` finding as the policy's **Depth** section requires: fixed before pushing (and the fix reviewed), rejected with its evidence, or awaiting decision only when the fix needs a design decision or exceeds the authorized scope. Severity, the reviewer's impact assessment and an unverified premise do not exempt a finding: check the premise, then fix or reject. Raise a finding awaiting decision with the user as soon as it is known, and keep auto-merge off for it (Step 11). Propose an issue for each actionable `pre-existing` finding not already tracked; create it only with approval. Revisit changed hunks/interactions after post-review edits. Finalize the PR body from the settled state before Step 10: a body drafted while the reviewer ran is revised with the findings awaiting decision, the `pre-existing` findings, the final validation results, Deployment notes corrected by a finding, intent-specific evidence and limitations. Do not duplicate a review just because this skill was called by another workflow. If a confirmed finding exposes a missing or outdated convention, or recurs in this PR, propose the policy's durable fix as in Step 4 and wait for approval.

## Step 10 — Push and open

Push the final reviewed branch for both creation and update, within the authorized scope:
```bash
git push -u origin <branch-name>
```

Then look for an existing open PR with the exact source and target; a merged or closed one does not count. If found, update its title/body with `gh pr edit --body-file` and preserve its draft state unless the user requested a change. Otherwise create it:
```bash
python3 "$SKILL_REPO_ROOT/scripts/open-pr.py" --base <base-branch> --title "<title>" [--draft]
```
The script reads the body from the file of step 8, checks it against the PR template, and runs `gh pr create` only when every section is filled. A refusal names the missing or empty sections: fix the body or push, then run it again; never fall back to `gh pr create`.

Read the PR back and verify its head SHA matches the reviewed/pushed commit before reporting success. Then update the coordination record named in the Deployment notes, if any, as Step 6 requires. Then carry each listed plan step other than a consumer bump to an open issue that stays open after merge: the shared checks issue when the issue rule names one, otherwise a comment on an open issue the PR references with `Refs`. When no such issue exists, propose a follow-up issue, created only with approval, with `gh issue create --type <type>` where `<type>` is the type the issue rule prescribes; the user may instead waive the step. Read it back and confirm its type, then add its link to the Issues section and update the PR body with `gh pr edit --body-file`; a waived step is listed there as waived. Do not create a duplicate or report a review of a different head.

## Step 11 — Auto-merge

Apply the policy's **Auto-merge** section to the actual PR, including an existing PR you updated. Refresh the method with `pr-context.py --pr <number> --intent <intent>`, reconcile any different armed method and verify the GitHub readback. Respect drafts and `--no-auto-merge`. Skip it, with the reason, while a finding awaits the user's decision or a plan step is not yet carried to an open issue or waived by the user; a consumer bump does not block it.

## Output format

Don't print the body.
1. **Title**
2. Branch rename (old → new), if any
3. Changelog line added, if any
4. AGENTS.md change, if any
5. Tests/docs added, if any
6. **PR URL**
7. Auto-merge: enabled (method) or skipped (reason; say if an armed request was disabled)
8. Deployment notes: the settled instructions with any coordination record updated, or `N/A`
9. Issues: closed at merge, referenced, to close by hand, checks added to a shared checks issue (with its link), proposed follow-ups, and remaining plan steps carried past merge (with the issue or comment link), and consumer bumps left to `create-pr-and-fix-ci` Step 3b: package and consumer repositories
10. Expected release: `vX.Y.Z` when `release_please` is `auto_merge` and the title type is releasable, otherwise none
11. Intent/depth, review findings by outcome (fixed, rejected with the reason, awaiting decision with the question to the user, `pre-existing` with the proposed issue), validation evidence reused/run, and remaining limitations
