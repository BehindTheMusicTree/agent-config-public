# Shared working agreements

- Follow the user's task and the project's documented conventions.
- Preserve unrelated changes and explain material risks and validation results.
- Before blaming an external system (stuck sync, outage), check whether the object reached a terminal state: merged, closed, deleted, finished.
- Use the opus and astra models (the `opus` alias or `claude-opus-*`, and `astra` or `gpt-*-astra`) only at effort `medium`, in handoff tables, review matrices, Pi routes and manual model switches. Never pair them with another effort by default; an effort the user explicitly requests for this run takes precedence.

## Task artifacts

- Write plans and design proposals in `<store>/agent-plans/<repo>-<branch>/<topic>.md`, where `store="$HOME/.local/share/agent-config/repos/$(git rev-parse --path-format=absolute --git-common-dir | tr -d '\n' | git hash-object --stdin | cut -c1-12)"` (create directories with `mkdir -p`; the store is outside `.git`, which clients always prompt on) (key: `<repo>` is the last component of the first path of `git worktree list`, `<branch>` the branch name; both with every character outside `A-Za-z0-9._-` replaced by `-`, consecutive dashes squeezed, as for handoffs), never in the worktree or in tracked paths such as `docs/plans/`, unless the user asks to commit them. Plans go away with their branch (`clean-repos`): before merge, `create-pr` carries the steps the merge does not complete to an open issue. A light plan (one repository, an obvious owning component, no open design decision, contract change, migration or performance work; when in doubt, not light) stays in chat, in 3 to 6 lines for the whole reply: cause or goal, files, change, test, with no search report or delivery steps; ask for a missing detail in one of those lines. The closing implementation question is not counted.
- Keep task-generated scratch files (captures, traces, diagnostics, temporary reports and exploratory scripts) in the task's worktree under `.agent-tmp/`. The installer manages a global Git exclusion, but repository rules can override it. Before creating a scratch file, verify its actual path with `git check-ignore -q`; if needed, add `.agent-tmp/` to the repository’s Git `info/exclude` and verify again. Repository rules can override individual paths; if the path is still not ignored, stop and resolve the conflicting rule. Do not commit scratch files.
- Do not leave task artifacts in home directories (except the agent store), shared application data or fixed `/tmp` paths. If a task requires an external location, explain why and record its exact paths, ownership and cleanup action in `.agent-tmp/external-artifacts.md`. Use unique paths for concurrent sessions. Short-lived system temporary files are allowed when removed on success and failure.
- Before removing a worktree, preserve requested deliverables at their intended destination and account for external artifacts. Delete only disposable files owned by this task; report anything retained with its path and reason. Shared runtimes, caches and conversation history follow their tools' lifecycle. Explicit workflow storage contracts (such as plans and handoffs in the agent store `~/.local/share/agent-config/repos/`) remain applicable.

## Worktrees

- Each task works in its own git worktree branched from the integration branch, subagent tasks included; never share a checkout with another session.
- Create it only with the `new-worktree` skill, which runs `scripts/new-worktree-setup.sh <branch-name> [<base-ref>]` and places the checkout under `<main>/.worktrees/<slug>`. Never use a raw `git worktree add`, even with the same arguments, and stop on `status=blocked` instead of working around it.

## Installed configuration

This section covers the client homes (`~/.pi/agent`, `~/.kiro`); skills and prompts that a repository commits follow its own conventions.

- Skills are added, changed and removed only in their shared source, public or private, through a pull request; the installer then installs, updates or removes them. Never create, edit or delete a skill in a client's skills directory, and never edit the instructions, extensions or hooks that the installer wrote.
- agent-config installs no prompt templates: make a reusable command a skill in a source, not a file in a client's prompt directory.
- When you find a skill or prompt that the installer does not manage, report it and ask the user whether to move it into a source or delete it; delete it only with their approval, and do not add installer code for an entry it never installed. The graphify skill is managed; client settings and user-installed packages are not covered by this section.
