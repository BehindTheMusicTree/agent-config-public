---
name: new-worktree-and-serve
description: Create a git worktree and branch for a new task, then start the repo's dev servers in it if it has a dev-up.sh script.
---

Resolve `SKILL_REPO_ROOT` from this SKILL.md’s actual location: if the skill directory is a symlink, read that link once (`readlink`) and follow no further symlink; then take the grandparent directory of the result. Set this environment variable before running the commands below; it must contain the shared `scripts/` directory.

Same as `new-worktree`, plus starting dev servers in the new worktree — for when you know you'll want the servers running right away, not just the worktree set up.

The branch name is: **user-provided arguments**

If no branch name was given, infer a concise name from the task using a prefix authorized by the repository’s documented or established branch conventions. If the task or an authorized prefix cannot be inferred, ask the user for a branch name before proceeding. Optionally the user may also specify a base ref (e.g. "off develop") — if so, pass it as a second argument below; otherwise let the script auto-detect the trunk.

## Step 1 — Run the setup script

```bash
"$SKILL_REPO_ROOT/scripts/new-worktree-setup.sh" <branch-name> [<base-ref>]
```

Same script and behavior as `new-worktree`'s Step 1 — see that command for the full description. Allow enough time for the command to finish (the dependency install can exceed the 120s default). If `install_status=fail`, show the tail of `install_log` in the output. If `status=blocked`, stop and report the reason rather than trying to work around it manually.

## Step 2 — Check for extra documented setup steps

Same as `new-worktree`'s Step 2: when the script prints `setup_docs=<files>` (not `none`), read the setup section of those root instruction files and follow any additional commands it lists. Run these from inside the new worktree.

## Step 3 — Start dev servers, if the repo has a launcher

The setup script prints `dev_up_script=<path>` (relative to the worktree root) when it finds one, or `dev_up_script=none` otherwise — by convention, a repo-specific `scripts/dev-up.sh`, not something this shared script can generate generically since the startup sequence (Docker, migrations, build order, which processes to launch) is different in every repo.

- If `dev_up_script=none`: say so and stop here — there's nothing repo-specific to launch. Suggest the user check the repo's `AGENTS.md` for its own manual dev-server instructions if they need one.
- Otherwise, run it from inside the new worktree:
  ```bash
  cd "<worktree-path>" && ./<dev_up_script>
  ```
  Pass through any flags the user mentioned (e.g. a specific port). Trust its own `key=value`/`status=` output the same way as the setup script — don't re-verify with manual `curl`/`lsof` calls unless it reports an error.

## Step 4 — Output format

Keep this terse, built from both scripts' `key=value` output:
1. Worktree path and branch name, base ref
2. Count of env files copied, port variables reassigned, cross-file references rewritten. Relay any `stale_ref=` lines (dead localhost port differing from `.env.example`) as a warning
3. Whether dependencies were installed (with which package manager)
4. Dev server result: URLs if `status=ok`, or the blocked/error reason and log tail if not (including `status=needs-decision` — relay the shared-API choice to the user rather than guessing `--own-api`/`--shared-api`)
