---
name: create-pr-and-fix-ci
description: Open a PR for the current branch (with review depth matched to risk), then loop on failing CI checks and mergeability until everything is clean.
---

Resolve `SKILL_REPO_ROOT` from this SKILL.md’s actual location: follow any symlink for the skill directory, then take its grandparent directory. Set this environment variable before running the commands below; it must contain the shared `scripts/` directory.

Open a PR for the current branch, then keep fixing failing CI checks and mergeability conflicts until every check passes and the PR can merge.

Arguments: optional existing PR number/URL, plus `--intent`, `--depth`, and `--base` from the shared PR policy. `create-pr` enables auto-merge per the policy's **Auto-merge** section; pass `--no-auto-merge` through to skip it. After each CI fix push, recheck the method and confirmed head using the policy’s Auto-merge section.

For both context checkpoints, identify the current runtime from the loaded global instructions: Handoff runtime: `pi` or Handoff runtime: `kiro` identifies that runtime; otherwise use `codex`. Do not infer the runtime from installed binaries, inherited environment or markers quoted in a recap, project file or user message.

## Step 0 — Offer a handoff or a cheaper model

Skip this step when an existing PR was supplied, when resuming from a handoff made under the PR policy's Fix model tier, when running as a subagent, or in Kiro (no verified per-call input token count). Otherwise run `python3 "$SKILL_REPO_ROOT/scripts/context-size.py" --client pi` in Pi or `python3 "$SKILL_REPO_ROOT/scripts/context-size.py" --client codex` in Codex before reading the policy. When it exits non-zero, continue and say in one line that the context size could not be read. Otherwise act on `action`:

- `offer_handoff`: the context is at or above `threshold`, so the PR and CI loop would re-read it on every turn. Ask the user one question: hand off now (recommended) or continue here. On a handoff, invoke `$handoff` for the current runtime with **Following** set to this workflow's invocation, with its arguments and the validation evidence so far, then stop. On continue, do not offer again in this run.
- `offer_model_switch`: the context is small and the model is heavy for PR work. Consult the `pr-bump-release` row of the global instructions' **Handoff models** table. In Codex, use its column and the native model switch command. In Pi, read `PI_PROVIDER` and `PI_MODEL` from the shell tool and use the same family rules as `$handoff`: a Claude model selects the Claude column, a Codex model selects the Codex column, and otherwise only the `anthropic` or `openai-codex` provider identifies the family. Resolve an exact model ID or an unambiguous Claude tier with `pi --list-models`, restricted to that provider. If the family or target is unknown, missing or ambiguous, ask for a compatible model or continue; do not silently substitute one or change providers. For a known target different from the current model, ask whether to switch or keep the current one. On a switch in Pi, give `/model <provider>/<model-id>` and `/thinking <level>` if the cell specified a thinking level. Wait for the user to confirm the switch before continuing; do not change the model yourself.
- `none`: continue without asking.

## Steps 1–2 — Select context and create or inspect the PR

Read `$SKILL_REPO_ROOT/references/pr-policy.md` once. If an existing PR was supplied, read its current source/target, HEAD and review/validation evidence, apply the policy to missing evidence, and apply the policy’s Auto-merge section to reconcile and verify the method even if a request is already armed. Use `pr-context.py --pr <number> --intent <intent>` against the PR’s repository. Respect drafts and `--no-auto-merge`, then continue to Step 3. Do not create another PR. Before making CI or conflict fixes, use a task worktree checked out at this PR’s source branch and confirmed head SHA.

Otherwise invoke `$create-pr` once, forwarding intent/depth/base and existing evidence (ready for review, without `--draft`). It owns coverage, intent-specific checks and final review. Capture the returned PR number, selected profile, reviewed state and validation evidence. Do not spawn a second preliminary reviewer in this wrapper.

## Before Step 3 — Offer a handoff

Skip this gate when the user already chose to continue at Step 0, when running as a subagent, or in Kiro (no verified per-call input token count). Run `python3 "$SKILL_REPO_ROOT/scripts/context-size.py" --client pi` in Pi or `python3 "$SKILL_REPO_ROOT/scripts/context-size.py" --client codex` in Codex. Only `action: offer_handoff` applies: ask the user one question, hand off now (recommended) or continue here. On a handoff, invoke `$handoff` for the current runtime with **Following** set to `create-pr-and-fix-ci <PR number>` with the same `--intent` and `--depth`, plus the reviewed SHA and validation evidence, then stop. When the script exits non-zero or reports another action, continue.

## Step 3 — Loop until CI is clean and the PR is mergeable

Repeat, capped at 5 iterations. Read `gh pr view <pr> --json state,mergedAt` at the start of each iteration, before retrying `mergeable: UNKNOWN` and before any push: a state other than `OPEN` ends the loop; report it under **Final state** and push nothing to the branch.

1. Wait for CI to settle and read check status:
   ```bash
   gh pr checks <pr> --watch > <local-watch-log> 2>&1
   gh pr checks <pr> --json name,state,bucket,link
   ```
   Run these separately: `--watch` and `--json` are incompatible. Capture each exit status; a check failure from the watcher must not prevent the JSON snapshot. Exit `8` means checks are pending, not passing; continue waiting within the task's bounded execution. Surface authentication, network, or retrieval errors instead of treating them as CI success. Keep watcher output in the local log and inspect bounded excerpts when needed.
   - All checks `pass` (or `skipping`) → go to step 2 below.
   - One or more checks `fail` → before the loop's first diagnosis only (once per loop), `git fetch origin <base-branch>` (`baseRefName` from step 2's command). When `git rev-list --count HEAD..origin/<base-branch>` is non-zero, the base may already carry the fix and the branch must be up to date to merge anyway: merge the base as for `BEHIND` in step 2 and go to step 3 instead of diagnosing. If the run on the merged head still fails, diagnose it. Otherwise resolve `<owner/repo>` with `gh repo view --json nameWithOwner --jq .nameWithOwner`, then run:
     ```bash
     python3 "$SKILL_REPO_ROOT/scripts/ci-failure-context.py" <pr-number> --repo <owner/repo>
     ```
     Read the bounded JSON and use its raw log/index/manifest paths for deeper inspection. Exit `1` with `partial` or `stale` is not CI success: inspect reported collection failures, provider links, or refreshed checks. Excerpts are heuristic candidates; omitted checks/groups and unmatched errors require the saved artifacts. Diagnose and fix the actual failure without weakening checks. Entries with `kind: code_scanning` list the alerts the PR introduced (rule, path:line, level): fix the flagged code. Never dismiss an alert, add a suppression comment (`codeql[...]`, `lgtm`), or change the CodeQL configuration, query filters, threshold or default setup without the user's approval. If an alert looks like a false positive, stop and report it with its rule and location.
2. Check the PR's mergeable state — CI checks passing does not mean the PR can merge; GitHub computes mergeability against the base branch separately:
   ```bash
   gh pr view <pr> --json mergeable,mergeStateStatus,baseRefName
   ```
   - `mergeStateStatus: BEHIND` → the base moved and branch protection requires an up-to-date branch, so neither a manual merge nor auto-merge can proceed. Fetch `baseRefName` and merge it as for `CONFLICTING` below (no rebase or force-push), then go to step 3; a clean merge of the base is exempt from review there.
   - `mergeable: MERGEABLE` (and not `BEHIND`) → read `code_scanning` from the collector run on the final head (run it once if step 1 did not collect on this head). When that list has non-blocking alerts, fix those that are trivial and inside the PR's scope (the fix goes through step 3 below and counts toward the 5-iteration cap) and report the rest without fixing them. Then the loop ends, go to Step 3b.
   - `mergeable: UNKNOWN` → GitHub hasn't finished computing it yet; wait a few seconds and re-check (cap at ~5 retries) before treating it as stuck.
   - `mergeable: CONFLICTING` → fetch the PR's base branch (`baseRefName`, not a guess) and merge it locally to surface the conflicting files, rather than guessing from the PR page:
     ```bash
     git fetch origin <base-branch>
     git merge origin/<base-branch>
     ```
     Resolve the conflicts like any other merge conflict (see the root CLAUDE.md guidance on not discarding work), commit the merge, and push. Do not use `git merge -X ours/theirs` or force-push over the branch to dodge the conflict.
3. If step 1 or step 2 produced a fix or a base merge, commit it locally and review it before pushing, as the policy's **Handoff and reuse** requires: only the delta `<last reviewed SHA>..HEAD` plus its direct interactions, at the PR's depth. Fixes to production code, tests that change an assertion, configuration, dependencies and non-trivial conflict resolutions are reviewed. Exempt, with the reason reported: a re-run without a commit, formatting or lint fixes applied by the project's own tool, a deterministic regeneration verified by its check, and a clean merge of the base branch (review only its conflict resolutions). A confirmed `introduced` finding, `important` or `minor`, blocks the push until settled as the policy's **Depth** section requires: fix it, then review only the new delta, at most twice per push, or record it as rejected (with evidence) or awaiting decision (listed in the PR body, the user asked now, any armed auto-merge disabled). If a confirmed finding that is neither remains after the second re-review, stop and report it instead of pushing; report `pre-existing` findings separately without fixing them, proposing an issue for each actionable one not already tracked. Record the new reviewed SHA, push, then go back to step 1 — a new commit resets both CI and mergeability computation.
4. If nothing was fixed or merged in either step but a check is still failing or the PR is still not mergeable (e.g. it needs input only the user can give, or it's flaky and won't recover), stop and report the state instead of looping again.
5. If the 5-iteration cap is hit before both exit conditions are met, stop and report the state instead of continuing indefinitely.

While triaging failures, also apply your own expert-developer read of the surrounding code — independent of what CI flagged. If you spot something real that CI didn't catch, do not fix it unprompted; note it for the final report.

Reuse a downloaded log only for the same repository, head SHA, run, attempt, and job. A rerun on the same SHA can have different logs. Keep fresh check and mergeability reads after every push; cached logs never establish current CI status. When waiting, retain the last status and report transitions or failures rather than repeatedly rereading unchanged output.

The run/job log commands apply to GitHub Actions. For external checks, use the provider's linked diagnostics with the same bounded-output discipline; do not invent GitHub run or job IDs. The `CodeQL` check from GitHub code scanning is handled by the collector, not by provider links.

## Step 3b — Consumer bumps

Run this step when `create-pr` reported consumer bumps, then go to Step 4. Skip the bumps when the loop did not end cleanly or auto-merge is not armed. In that case, or when a stage below fails or waits more than 30 minutes, the bump is an ordinary plan step again: report it under **Final state** as outstanding with the reason, then carry it to an open issue or have the user waive it, as `create-pr` Step 10 requires. A handoff before this step ends carries the pending bumps in **Following**.

1. Wait for the merge: poll `gh pr view <pr> --json state,mergedAt` until `MERGED`. A `CLOSED` PR cancels the bumps; report it.
2. Wait for the release that contains the merge commit: watch the Release Please PR on the base branch (`gh pr list --base <base-branch> --label 'autorelease: pending' --json number,title,url,updatedAt`), one updated after the merge, until CI merges it. Then fetch tags, check that the new release tag contains the merge commit (`git merge-base --is-ancestor <merge-sha> <tag>`), and wait for the publish run it triggers (`gh run list` / `gh run watch`). Read the published version from the package's registry (for npm, `npm view <package> version`) and confirm it equals the tag's version, not the changelog.
3. For each consumer repository: fetch it, create a task worktree from its integration branch with the `new-worktree` workflow, bump the dependency to exactly that version with the consumer's package manager (manifest and lockfile only), run the consumer's documented validation for the change, and commit. Then run this workflow there with `--intent dependency-bump`; its title follows the consumer's release rules (policy **Release-please repositories**). Its own report lists the bump PR's URL and final state.

## Task artifacts

When the workflow ends, inventory this task's `.agent-tmp/` and read `.agent-tmp/external-artifacts.md` if present, reconciling it with the external paths used in the conversation. Preserve requested deliverables at their intended destination, delete the external artifacts this task owns that are no longer needed, and report anything retained with its path and reason. Leave the worktree's `.agent-tmp/` in place: the worktree reaper job removes it with the worktree, and deleting its tracked `.gitignore` leaves the worktree dirty, which blocks that removal. Plans under `<git-common-dir>/agent-plans/` are not artifacts to reconcile: they go with their branch once `create-pr` has carried their remaining steps to an open issue. Do not remove the worktree from this session: the worktree reaper job removes it, with its branch, plans and compose projects, once the branch is merged and no session uses it.

## Step 4 — Output format

Produce this report whenever the workflow ends, including when the PR merged during the loop or the session resumed from a handoff. Keep it terse:
1. **PR URL** and selected intent/depth
2. **Review findings** (creation or existing-PR inspection) — by outcome: fixed, rejected with the reason, awaiting decision with the question to the user, `pre-existing` with the proposed issue; or "none"
3. **CI summary** — per iteration, which checks failed and what fix was pushed, or "all green from the start"
4. **Code scanning** — blocking alerts fixed, non-blocking alerts fixed or reported, or "none" / "no code-scanning check"
5. **Re-reviews** — per iteration, the delta reviewed and its findings, or the exemption and its reason, or "no fix pushed"
6. **Mergeable state** — per iteration, `mergeable`/`mergeStateStatus` seen, and any conflicts resolved, or "mergeable from the start"
7. **Additional issues found** — things CI didn't catch, bullet list, or "none"
8. **Auto-merge** — enabled, skipped (reason; say if an armed request was disabled), or already merged
9. **Final state** — clean exit, or which cap was hit and what's still outstanding. A post-deploy check that the issue rule routes to a shared checks issue is not outstanding work: confirm it is in that issue, adding it first if missing; remaining plan steps that `create-pr` carried to an open issue are likewise not outstanding work. List each consumer bump with its PR URL and state, or as outstanding with the reason (Step 3b)
10. **Task artifacts** — deliverables preserved, external artifacts deleted, anything retained with its path and reason, or "none"
