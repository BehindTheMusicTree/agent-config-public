---
name: clean-repos
description: Scan every repo under ~/git/ for branches already merged into trunk (or develop under Gitflow) and worktrees pointing at them, and delete the ones proven safe right away.
---

Resolve `SKILL_REPO_ROOT` from this SKILL.md’s actual location: follow any symlink for the skill directory, then take its grandparent directory. Set this environment variable before running the commands below; it must contain the shared `scripts/` directory.

Delete local/remote branches already merged into trunk, and worktrees on those branches, across every repo under `~/git/`. All discovery and deletion goes through one `scripts/clean-repos.sh apply` call. Don't scan first or ask for confirmation: invoking this skill authorizes it, and `apply` deletes only what it proves safe and keeps everything else.

Optional scope: **user-provided arguments** — e.g. "only <repo>", "exclude <repo>", "exclude branch <name>", "local only", "remote only". Map these to script flags: `--only-repo <name>`, `--exclude-repo <name>`, `--exclude <branch|absolute worktree path>` (all repeatable; a path also protects that worktree's branch and is the only way to exclude a detached HEAD; a handoff recap's absolute path protects that recap), `--local-only`, `--remote-only`, `--stale-empty-days <n>` ("stale after N days"), `--handoff-days <n>` ("keep trunk recaps N days"), `--keep-handoffs` ("keep handoff recaps"), `--remove-equivalent` ("also remove worktrees whose content is already on trunk"), `--remove-caller-worktree` ("also remove this worktree"; afterwards run commands from a surviving directory). Pass the last two only when the user asks for them. Don't filter client-side. For "dry run" or "preview", run `scan` instead of `apply` with the same flags (without `--remove-equivalent`) and report its candidates.

Allow enough time: runs across many repos exceed the default timeout.

## Run

One shell call, so the output is read once: the branch cleanup, then the machine-wide docker cleanup. It prints the log directory first, so a timeout still leaves its path. The output goes through a file because the Bash tool's captured output has been seen to come back empty on long runs.

```bash
d="$(mktemp -d "${TMPDIR:-/tmp}/agent-clean-repos.XXXXXX")"; printf '%s\n' "$d"; "$SKILL_REPO_ROOT/scripts/clean-repos.sh" apply "$HOME/git" [flags] > "$d/apply.txt" 2>&1; echo "exit:$?" >> "$d/apply.txt"; "$SKILL_REPO_ROOT/scripts/docker-cleanup.sh" > "$d/docker.txt" 2>&1; echo "exit:$?" >> "$d/docker.txt"
```

Read `apply.txt` and `docker.txt` in the printed directory, then delete that directory; on failure retain it for diagnosis and report its path and reason.

`apply` fetches, re-checks each candidate and removes worktrees before their branch. It prints `deleted-*` / `removed-worktree` lines for what it removed, `skip-*` and `keep-worktree` lines with a `reason=`, and a final `summary:` line. Removing a worktree also deletes its ignored files (`.env`, `node_modules`, `.agent-tmp`). Trunk, the remote default branch and long-lived branches (`staging`, `production`, `prod`, `gh-pages`, `release/*`, `hotfix/*`, `support/*`) are never deleted. Relay skips and keeps, don't override them:
- `killed-processes=<path> [pid:comm …]` — leftover processes killed before removing that worktree; list them.
- `new-empty` — branch never committed to; worktree, branch and remote branch kept.
- `uncommitted-changes` — tracked/untracked counts and untracked names in brackets; worktree, branch and remote branch kept. That diff is the only copy of the work; never discard it without the user's explicit say-so.
- `squash-merged-verify-manually` — the user can `git branch -D` it after checking the PR landed.
- `unmerged-worktree` — not proven merged. `ahead=`, `pushed=`, `pr=`, `content-on-trunk=` and `likely-superseded-by=` are context for the user's decision, never a deletion signal.
- `equivalent-not-enabled` — content already on trunk; rerunning with `--remove-equivalent` removes it.

Worktree reapers (started by `new-worktree` and `refresh-worktree`, one per worktree, which remove it once merged and unused):
- `reaper-stale=<path> reason=gave-up:<r>|runner-dead marker=<dir>` — that worktree has no working reaper; relay it with the reason. The user decides: fix the cause and run `worktree-reaper.sh ensure <path>` again, or remove it.
- `deleted-reaper-marker=<dir>` — marker of a worktree already gone, removed.

`docker.txt` holds the machine-wide docker cleanup: `pruned-containers=` / `pruned-images=` / `pruned-networks=` (stopped containers, dangling images, unused networks), `docker-unstick=` when docker did not answer at first, `docker=skipped reason=<r>`. `orphan-compose-project=<p> dir=<dir>` is a compose project whose directory is gone; it is never downed here because its volumes would go with it. List them with the command the user can run: `docker compose -p <p> down -v`.

## Output format

1. **Deleted** — per repo: local branches, remote branches, worktrees (with killed processes), handoff recaps
2. **Skipped** — with reason
3. **Kept (unmerged)** — per repo: unmerged worktrees with their `ahead/pushed/pr` state and any `likely-superseded-by` hint; the user decides each one
4. **Reapers** — stale reapers and removed markers, or nothing
5. **Docker** — pruned summaries, orphan compose projects with their `down` command, or the skip reason
6. **Totals** — the `summary:` line, plus errored repos with a brief reason
