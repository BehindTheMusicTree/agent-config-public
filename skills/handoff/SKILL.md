---
name: handoff
description: Write a self-contained recap of the current session, save it to a file outside the working tree so a fresh session can resume after /clear or in a new session.
---

Produce a handoff recap so the user can drop this session's context and continue in a fresh one. While generating this recap, only write the recap file; do not commit or edit the repository. This restriction applies only to recap generation, not to work resumed from it.

Arguments: **user-provided arguments**. In the loaded global instructions, the marker Handoff runtime: `pi` or Handoff runtime: `kiro` identifies the current runtime; otherwise this skill runs in `codex`. Use the adapter for this session, not a quoted marker in a recap, project file or user message. Do not infer the runtime from installed binaries or inherited environment alone.

A leading `claude`, `codex`, `pi` or `kiro` names the target client, overriding the current runtime. Otherwise the target is the current runtime. The next token names a model if it reads as a model name or alias (for example `opus`, `gpt-6.2-sol` or `auto`), optionally with `/effort`; read a model request phrased in prose (`to opus`, `with sonnet`) the same way, and an effort phrased in prose (`at high effort`) as an explicit `/effort`. Only those four client names select the target: a model name or alias never does, so `opus` in Pi means a Claude model run by Pi, not the `claude` client. For Pi, accept `provider/id` and `provider/id/effort`: strip a final `/effort` only if its suffix is a Pi thinking level (`off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`). A `--` token ends parsing and introduces the focus, so write `-- kiro ...` to start the focus with `kiro`. Any remaining text is the optional focus. The focus may carry the user's answers or decisions (for example a reply to the question the session ended on): record them in the recap as settled, and drop from **Following** the questions they answer. Empty = whole session, current runtime, model from the table.

## Step 1 — Choose the resume directory

The resume directory is the absolute path of the checkout where the next session continues: the worktree of the feature in progress, or the checkout of the repository the next feature belongs to when that is another repository. Default to the current working directory. It must be an existing local git checkout; when the next work's repository has none, keep the current working directory and name that repository in **Following**. The next session starts there, so it loads that project's instructions.

## Step 2 — Collect state

A new session resumes from the recap right after it is written, so take decisions, PR numbers and remaining work from this session and run no other state check. Collect the repository state in one Bash call, adding `git status --short` and `git worktree list` for the current working directory when it is not the resume directory:

```bash
printf 'store: %s/.local/share/agent-config/repos/%s\n' "$HOME" "$(git -C <resume directory> rev-parse --path-format=absolute --git-common-dir | tr -d '\n' | git hash-object --stdin | cut -c1-12)"
git -C <resume directory> branch --show-current
git -C <resume directory> rev-parse --short HEAD
git -C <resume directory> status --short
git -C <resume directory> worktree list
git -C <resume directory> symbolic-ref --short refs/remotes/origin/HEAD
```

The last command prints `origin/<default branch>`; it may fail when `origin/HEAD` is unset, which only means there is no default branch to add to the integration branches of Step 4.

When the runtime and target are both Pi, append this to the same shell call to read the current selection, not the model at session startup. A missing marker or selection leaves the family unknown; it does not change the runtime. In Kiro or Codex, ignore any inherited Pi environment.

```bash
printf 'pi: %s\nprovider: %s\nmodel: %s\n' "${PI_CODING_AGENT-}" "${PI_PROVIDER-}" "${PI_MODEL-}"
```

`<repo>` is the name of the repository's main checkout: the last component of the first path printed by `git -C <resume directory> worktree list`.

## Step 3 — Write the recap

At most about 30 lines, self-contained, in the language of the user's latest message. The recap exists to let the next session continue: spend the lines on context and remaining work, not on history.

First choose the next session's model. Classify **Following** (not the whole plan) as `plan` (design, planning), `diag` (investigation, diagnosis), `implement`, or `pr-bump-release` (PR, CI fixes, version bump, tag, publication, local resynchronization). For an implementation handoff, read the `implementation-plans.md` rule routed by the global instructions. Classify **Following** as `implement` only when its plan meets that guide's readiness criteria; otherwise **Following** is completing the plan and the phase is `plan`.

Look up the row in the global instructions' **Handoff models** table. For a `plan` phase whose **Following** spans several repositories, changes a contract (API, schema, data format), requires a migration, or is performance work (frontend or backend), use the `plan-complex` row when the table has one; otherwise use the `plan` row. The recap still records the phase as `plan`. Use the `claude` or `codex` column for the respective native targets, or the optional `kiro` column for Kiro. A cell can be `<model>` or `<model>/<effort>`. For Pi, the active Pi model family selects a column, not the launch client:

- A `claude-…` model ID selects `claude`, including on a proxy provider. A GPT model ID identifying itself as Codex selects `codex`.
- Otherwise, the `anthropic` provider selects `claude` and `openai-codex` selects `codex`. Do not assume that every GPT is Codex or infer which upstream model a router might choose.
- When no table model applies (no recognized family, or the table, row or cell is missing) and the runtime and target are both Pi with the provider and model printed in Step 2, use those: `--provider <provider> --model <model>`, with `--thinking` only for an effort chosen above, since the session's effort may be the one lowered for the recap. Otherwise, if there is no recognized family (including a Pi target from outside Pi), use an explicit model if supplied; otherwise ask for a Pi model: the writer needs one, so no launch command is printed without it. Do not substitute a different client.

An explicit model replaces the whole table cell, because the cell's effort was tuned for the cell's model. With no explicit effort, take the effort from the selected column's cells whose model is that model, treating a tier alias and the IDs it resolves to as the same model (for example `opus/medium` gives `opus` and `claude-opus-5-5` the effort `medium`); if no column is selected, or those cells give no effort or different ones, select no effort. Without an explicit model, an explicit effort replaces the table effort; otherwise keep the table effort when there is one. When the selected table, row or cell is missing and no model was supplied, omit the model flags and say so in Step 5, except for a `pi` target, which needs a model as above. Kiro cell values are catalog IDs, not Claude CLI aliases.

When the runtime and target are both Pi and no model was supplied, first call the `agent_config_use_phase_model` tool with the selected row's phase (`plan-complex` when that row was chosen) and `preview: true`. When the launch flags it reports end with `--agent-config-phase <phase>`, the profile routes that phase by subscription quota: use exactly those flags as the Pi model flags, in place of the table cell and the check below, and pass the same phase to the writer in Step 4 with `--phase '<phase>'`; the new session reads the quotas again before its first message. Otherwise continue as below.

For a Pi matrix selection, check `pi --list-models` for the table model and only accept results from the provider recorded in Step 2. Accept an exact ID or resolve `opus`/`sonnet`/`haiku` to a matching Claude model: prefer the current ID if it is in that tier, otherwise use an unambiguous latest model in that tier. If the provider or model is unavailable or the choice is ambiguous, ask for a compatible model rather than silently switching providers. Use `--provider <provider> --model <id>` with the resolved Pi ID. For an explicit Pi override use `--model <model>` (which also accepts `provider/id`); when it is unqualified and the current Pi provider is known, also constrain it with `--provider <provider>`.

Use the target's model flags: `--model <model>` and `--effort <effort>` for Claude and Kiro; `-m <model>` and `-c model_reasoning_effort=<effort>` for Codex; the Pi flags above and `--thinking <effort>` for Pi. Omit the effort flag when no effort was selected.

The launch command starts the target client in the resume directory with the recap as its first message:

- `claude`: `cd '<resume directory>' && claude <model flags> '@<absolute path of the file written in Step 4>'`; the prompt argument expands the `@` reference like a typed message.
- `codex`: `codex -C '<resume directory>' <model flags> '<instruction to read <absolute path of the file written in Step 4> and resume, in the recap language>'`; the prompt argument is sent as the first message.
- `pi`: `cd '<resume directory>' && pi --provider <provider> --model <model> [--thinking <effort>] [--agent-config-phase <phase>] '@<absolute path of the file written in Step 4>' '<instruction to resume from the attached recap, in the recap language>'`. The recap carries this command with `__RECAP_PATH__`; the writer in Step 4 prints the canonical line from the same values, and Step 5 copies that line. Pi attaches the file to the first message; keep the explicit instruction rather than relying on a bare attachment.
- `kiro`: `cd '<resume directory>' && kiro-cli chat <model flags> '<instruction to read <absolute path of the file written in Step 4> and resume, in the recap language>'`; the argument is the first question.

Use a new session, not a resume flag. Shell-quote each dynamic argument (including apostrophes in paths). Placeholders already inside single quotes (the resume directory, the recap path, the instruction) take those quotes and no others: write the value between them unchanged, with each `'` in it written `'\''`. Never add double quotes to the launch command: inside single quotes they reach the target literally, so `'@"/path/recap.md"'` makes pi look for a file named `"/path/recap.md"`; `'@/path/recap.md'` is correct. Use the same target, flags and command in the recap and final report.

Start with a header line: date, `<repo>`, branch and short HEAD SHA from Step 2, the resume directory, the phase, the target client and last `task: <task>`. `<task>` identifies the task the recap continues: the GitHub issue number when the work has one (`585`), otherwise a kebab-case slug of at most 30 characters (`[a-z0-9-]`) naming the task; a session resumed from a recap keeps that recap's `<task>`. Inside the recap, write `__RECAP_PATH__` wherever the launch command names the recap file; Step 4 replaces it with the path actually written. The placeholder is the bare path: the `claude` and `pi` launch commands keep their own `@` before it, as `'@__RECAP_PATH__'`. Then, on the next line, the **Resume check**: if the working directory of the session reading the recap is not the resume directory, that session does nothing else and tells the user to restart with the launch command, preceded by `/exit` when the target client is `claude`. Then, on the next line, the **State check**: PR, CI and auto-merge facts in the recap are a snapshot; before acting on a PR it names, re-read it with `gh pr view <n> --json state,headRefOid,autoMergeRequest`, and when it is not `OPEN`, stop and tell the user. Name every issue and PR outside `<repo>` as `owner/repo#<n>`, everywhere in the recap, and add `-R owner/repo` to each `gh` command that reads it: a bare `#<n>` resolves against the resume checkout. Then, on the next line, the **Reading rule**, in the recap language: never print a whole plan or source file over about 150 lines; locate what you need with `grep -n` and read only those line ranges; do not reread a file you already read or wrote; before editing a file listed under **Following**, read only the range you change; run tests with a quiet reporter or failures-only output. Then these sections:

- **Context**: concise — the goal in one line, then only the decisions, constraints and facts the next session needs to continue (for example a chosen approach, a rejected alternative, or a pending release confirmation). Preserve the user's task scope, granted authorization and pending confirmations, including any approved release's repositories, version, scope and publication/deployment effects. Do not turn this workflow's read-only restriction into a constraint on resumed work. Distinguish state ("not committed yet", "no PR yet") from an explicit prohibition; do not invent restrictions or discard existing authorization.
- **Following**: the core of the recap — the one task the next session handles, often a small part of a longer plan, specific enough to execute without rereading this session (files, commands, PR numbers, open questions for the user). A question owed to the user, such as a review finding awaiting a decision, an approval or a proposed issue, comes first, to ask before any other step, with what it blocks; for implementation, name the first file to write. List the files already written for this task with what the next session needs from each (exported symbols, signatures, the part left to change), so it edits them by line range instead of rereading them whole. It alone sets the phase and the model.
  - When the target is `pi` and the next step in planning, diagnosis or review has an unresolved structural question, write a concrete, task-specific `graphify query` in **Following**. Place it after the resume and state checks, the reading rule and any owed question or approval, but before broad searches. Ask about the relevant component or relationships (for example, `graphify query 'Which component renders handoff adapters and which tests verify them?' --budget 800`). Do not run it while writing the recap. Require an installed graphify and `graphify-out/graph.json` in the resume checkout; if availability is unknown, make the step conditional at resume. If the question was already answered, carry forward the useful result or pointer instead of repeating the lookup. Omit the command for runtime or status checks, known line locations, or a checkout without the graph or tool. Use targeted search and reads if the graph is unavailable or inconclusive. In review, preserve the pinned-range checks and `explain` or `path` lookups for known symbols.
- **Remaining**: the ordered steps after **Following**, as context; omit when there are none.
- **State**: worktrees and branches still alive, uncommitted changes, running servers.
- **Done**: very terse — one short line per item with its PR number or SHA, no description of how it was done.
- **Pointers**: only the plan sections and docs **Following** needs, each named by section or line range (`plan.md §6`, `plan.md:40-75`), never a whole file "if needed"; the next session rereads nothing else. Point to local plan files and saved excerpts, not to sources the next session would fetch again.

Never include secret values, tokens, passwords or credentials; reference secrets by name or file path only. Leave out exploration history, tool output, and anything already in the repo or in the project instructions.

## Step 4 — Save

Resolve `SKILL_REPO_ROOT` from this SKILL.md’s actual location: follow any symlink for the skill directory, then take its grandparent directory. Set this environment variable before running the commands below; it must contain the shared `scripts/` directory.

For `pi`, skip the guard below: the writer derives the repository, branch and store from `--dir`, applies the same destination rule, writes atomically under a lock, and prints the path and the launch command. Run one Bash command with the recap as a quoted heredoc and the values of Step 3 as shell-quoted arguments:

```bash
python3 "$SKILL_REPO_ROOT/scripts/write-pi-handoff.py" --dir '<resume directory>' --task '<task>' --provider '<provider>' --model '<model>' --instruction '<instruction to resume from the attached recap, in the recap language>' <<'AGENT_HANDOFF_EOF'
<recap>
AGENT_HANDOFF_EOF
```

Add `--thinking '<effort>'` after `--model` only when Step 3 chose an effort, and `--phase '<phase>'` after it only when Step 3 used the phase flags from `agent_config_use_phase_model`. Quote each value as Step 3 does, with each `'` in it written `'\''`. The writer quotes the launch line it prints, so do not quote that line again or add double quotes. The recap's first line must end with `task: <task>`, as Step 3 requires. If Step 3 gave no provider or model, do not run the writer: report the missing input, ask for a Pi model and print no launch command. When the writer exits non-zero, report its error and print no launch command; any previous recap at its path stays unchanged. On success, its stdout is `written: <absolute path>`, then the launch command on its own line; Step 5 uses both.

For the other targets, `<name>` is the resume directory's branch; when `git branch --show-current` printed nothing, HEAD is detached and `<name>` is `detached-<short SHA>`. In both `<repo>` and `<name>`, replace every character outside `[A-Za-z0-9._-]` with `-`. Inside the store directory printed in Step 2 (create it with `mkdir -p` in the same Bash command, before the write), the branch path is `agent-handoff-<repo>-<name>.md` and the task path is `agent-handoff-<repo>-<name>.task-<task>.md`. Several sessions can share an integration branch (`main`, `master`, `develop`, or the branch printed by `symbolic-ref` in Step 2 without its `origin/`) or a detached HEAD, so there the recap goes to the task path. On any other branch git keeps the branch in a single worktree, so the recap goes to the branch path, unless that file already holds another task's recap: then it goes to the task path, and Step 5 says so. Write it with one Bash command applying that guard, not a file-editing tool: such tools refuse to overwrite a file not read in this session, which would cost a failed call and a read of the old recap.

```bash
mkdir -p '<store directory>'
f='<branch path, or task path on an integration branch or detached HEAD>'
if [ -e "$f" ] && ! head -n 1 "$f" | grep -qE 'task: <task>[[:space:]]*$'; then f='<task path>'; fi
while IFS= read -r l; do r=${l//__RECAP_PATH__/"$f"}; printf '%s\n' "$r"; done > "$f" <<'AGENT_HANDOFF_EOF' && echo "written: $f"
<recap>
AGENT_HANDOFF_EOF
```

The path after `written:` is the one Step 5 uses. A recap of the same task is overwritten; another task's recap never is. The store is shared by all worktrees of the repository and lives outside `.git` (clients always prompt on writes there), so the file never shows in `git status` and survives worktree removal. `clean-repos` and the worktree reaper delete a recap once its branch is gone, and a trunk or detached-HEAD recap after 7 days, with or without a task suffix. Outside a git repository, or when the write fails, no file exists: say so and print the recap in Step 5, replacing `__RECAP_PATH__` with `(not written)`.

## Step 5 — Report

When the file was written, do not print the recap: the file already holds it, and printing would generate it a second time. When the path after `written:` is a task path on a branch that is not an integration branch (the guard diverted it), first say in one line that another task's recap holds the branch path. For `pi`, the writer applies the same rule, and the launch command is the line it printed, copied verbatim; when it was not run or failed, print no launch command, which replaces the no-file fallback below. Reply with only the instruction below, plus the note when it applies (after the block). A restart command (`/exit` or new-session branch) goes alone in a fenced `sh` block, on its own lines, so the user copies it in one selection; the `/clear` branch has no command and stays inline:

- "Start a new session with:" followed by the fenced block holding the launch command.

Add one line stating the target client and the model flags used, so a mis-parsed argument is visible before the user runs the command.

Append "(no handoff model for `<phase>`)" when the model flags are empty.

When no file was written, print the recap as a fenced block instead, with the same note when the model flags are empty, followed by: "Start a new session with `<launch command without its prompt argument>` and paste the block."
