# agent-config

Reusable agent workflows for Claude Code and Codex. The public source works independently; a private extension can add its own skills and instructions.

Released under the [MIT license](LICENSE).

## Development

Use Python 3.10 or later. Create a virtual environment, install `requirements-dev.txt`, then run `scripts/lint.sh`. ShellCheck is required for shell lint. To exercise real Claude installation in temporary homes, set `AGENT_CONFIG_RUN_CLAUDE_E2E=1` when running the relevant tests.

## Install public skills

Run `scripts/install-codex-skills.sh` from a persistent checkout to install Codex skills. Preview shared global instructions using `python3 scripts/install-instructions.py`; install them using `--apply`. Keep this checkout available. Generated instructions must be changed through their maintained sources.

Instruction installation and release synchronization also append `.agent-tmp/` to the global Git excludes file, preserving existing rules and permissions. They use the global `core.excludesFile` when configured, otherwise `$XDG_CONFIG_HOME/git/ignore` (default `~/.config/git/ignore`), without changing Git configuration. Repository or worktree configuration can override the global excludes file. Worktree setup adds a repository-local exclusion when needed; verify each scratch path before creating it, since repository rules can override individual paths. If worktree setup reports `.agent-tmp-not-ignored`, resolve the conflicting rule before retrying. If it reports `cleanup=manual`, inspect the reported worktree and branch before removing them and retrying. Preview and `--check` include this file, and release synchronization rolls it back if installation fails. Empty or relative configured paths, symlinks and non-file targets fail explicitly. `--restore` restores agent entrypoints and leaves the global ignore rules in place.

Kiro CLI is opt-in. Install the skills with `python3 scripts/sync-codex-skills.py --source . --destination ~/.kiro/skills --apply`, which links each skill into Kiro's global skills directory. Preview the instructions with `python3 scripts/install-instructions.py --agent kiro`, then add `--apply`. This writes `~/.kiro/steering/AGENTS.md` and one `agent-config-<name>.md` steering file per shared rule: rules with `paths` use `inclusion: fileMatch` and rules with `when` use `inclusion: auto`. The state file is `~/.kiro/.agent-config-instructions.json`, and `--agent kiro --restore` restores the originals. `--agent all` still means Claude and Codex. Release synchronization handles Kiro only when asked: pass `--kiro-home ~/.kiro` to `prepare-remote-release.py --sync-local` or `--check` (or to `sync-local-release.py`), and to `manage-auto-sync.py install` so the scheduled job keeps it. Kiro skills and steering are then installed, checked and rolled back with Codex; a conflict in the Kiro home stops the whole synchronization, so resolve it or drop `--kiro-home`. The Kiro and Codex skill directories must be distinct. A release snapshot older than Kiro support is installed without Kiro, and the scheduler refuses `--kiro-home` until the active release supports it. The shared skills are the Codex variants; `adapters/kiro.md` maps `$<skill>` to `/<skill>`, and `handoff` defaults to the current client. Custom Kiro agents do not load steering or skills on their own; list `file://~/.kiro/steering/**/*.md` and `skill://~/.kiro/skills/*/SKILL.md` in their `resources`.

Pi (1.8.0 and later) is opt-in the same way. Install the skills with `python3 scripts/sync-codex-skills.py --source . --destination ~/.pi/agent/skills --apply`, and preview the instructions with `python3 scripts/install-instructions.py --agent pi`, then add `--apply`. This writes `~/.pi/agent/AGENTS.md` (or `$PI_CODING_AGENT_DIR/AGENTS.md`). Pi has no scoped rules, so each shared rule is listed there with its condition and read on demand, as for Codex. Pass `--pi-home ~/.pi/agent` to `prepare-remote-release.py --sync-local` or `--check`, `sync-local-release.py` and `manage-auto-sync.py install` to keep Pi synchronized, checked and rolled back with the other targets. The Pi, Kiro and Codex skill directories must be distinct, and `~/.agents/skills` should not hold the same skills, because Pi scans it too and warns about duplicate names. `adapters/pi.md` maps `$<skill>` to `/skill:<skill>`, runs the fresh reviewer as a separate `pi -p` process (no edit or write tool, read-only by prompt) on the session's provider, with the model and thinking level of the **Review models** table (see [Review models](#review-models)) (Pi has no subagents), and `handoff` defaults to the current client. With `--pi-home`, synchronization also installs `<pi_home>/extensions/agent-config-graphify-fresh.ts` (see [Graphify freshness hook](#graphify-freshness-hook)); run `/reload` in Pi afterwards.

Claude can install the plugin using `/plugin install agent-config --marketplace BehindTheMusicTree/agent-config-public`.

## Install a public/private release pair

Create a local JSON profile with `version: 1`, `public` and `private`. Both source entries require `repo` (owner/name) and `id` (the immutable GitHub repository id returned by `gh repo view OWNER/NAME --json id`). The private entry can also specify `version` for rollback; otherwise its latest stable release is selected. The private release must contain `agent-config-dependency.json` with `repo` and an exact public `tag`.

Run `python3 scripts/prepare-remote-release.py --profile /absolute/path/profile.json --sync-local`. Use `--check` to verify both installed snapshots, skills, instructions and cached plugins. Authentication through `gh` and Git is required for private downloads. A missing or changed source aborts installation. Synchronization and `--check` run the installer from the downloaded release snapshot, so the launching checkout can be older than the release it installs.

After the first successful synchronization, macOS users can run `python3 scripts/manage-auto-sync.py install --profile /absolute/path/profile.json`. This replaces the managed legacy scheduler and follows the public updater through `current-profile`. Keep the profile file available. The job preserves the agent homes and authentication configuration from its installation environment.

The updater reconciles all configured sources together. Personal files and local modifications remain protected; missing sources require explicit removal. Claude plugin operations are journaled for retry. If a plugin update fails, Codex links and generated instructions are restored; Claude may already contain newly installed plugins. Retry the same pinned private version to finish that migration before selecting another pair.

Keep the previous release snapshots and configuration for recovery. Roll back a pair by pinning the preceding private version in the profile and synchronizing again. Global instruction originals can be restored through `scripts/install-instructions.py --restore`. A rollback to a release older than the Codex permission synchronization leaves `~/.codex/rules/agent-config.rules` in place and unchecked: delete it by hand.

## Managed Claude permissions

A source may ship `settings/permissions.json` (`allow`, `ask`, `deny`, `retire` lists of rules). Multi-source synchronization (after the plugin install, so a failure leaves the settings untouched) merges the fragments of all sources into `permissions` in `~/.claude/settings.json`, keeping unmanaged rules (a rule the user already held stays theirs), removing rules it previously managed once a fragment drops them (tracked in a state file next to the settings) and rules listed in `retire`. Symlinked files and malformed settings stop the synchronization. Preview with `python3 scripts/sync-claude-permissions.py`, write with `--apply`. The same fragments feed Codex: `scripts/sync-codex-permissions.py` regenerates `~/.codex/rules/agent-config.rules` (never `default.rules`, which Codex writes itself) with `allow`→`allow`, `ask`→`prompt`, `deny`→`forbidden`. Only `Bash(<command prefix> *)` (or `:*`) rules translate; rules for other tools are skipped, any other Bash rule fails the synchronization and `scripts/validate.py`, `retire` applies to Claude only and `~` is not expanded (Codex matches tokens literally, so keep both the `~/` and absolute forms). An existing file without the generated header or a symlink stops the synchronization. In Codex a matching `allow` also runs the command outside the sandbox, so it grants more than the Claude rule. Preview with `python3 scripts/sync-codex-permissions.py`, write with `--apply`. Pi and Kiro have no permission system to target.

## Compaction policy

One source (in practice the private repository) may ship `settings/compaction-policy.json`: `targetTokens` (the context size at which every agent should summarize), `piContextWindows` (reference window per exact Pi model ID `provider/modelId`, each larger than the target), `alignPiWindows` (the IDs whose declared Pi window is also imposed, each listed in `piContextWindows`) and `codexWindowMode: "model-default"`, plus the optional `kiroContextWindow` (Kiro's reference window, larger than the target). Duplicate providers, invalid JSON, booleans used as integers and windows not above the target stop the synchronization with the file and key named. Without the file (public engine alone) no compaction setting is touched.

Every Pi model named by the global **Handoff models** table (`claude` and `codex` columns) or by the review model matrix must have a `piContextWindows` entry, or the synchronization stops naming it: Pi would otherwise compact that model at its default reserve. A Claude tier (`opus`, `sonnet`, `haiku`) is covered by any `piContextWindows` ID of that tier.

Synchronization writes, in one snapshot per file, covered by preflight, `--check` and rollback:

- Codex, `~/.codex/config.toml`: top-level `model_auto_compact_token_limit = targetTokens`, and removes the top-level `model_context_window` so each model uses its own default window. Profile tables and launch-time overrides are untouched. Requires Python 3.11+; an edit is accepted only when the parsed file equals the original plus that change, otherwise it stops and asks for a manual edit.
- Claude Code, `~/.claude/settings.json`: `env.CLAUDE_CODE_AUTO_COMPACT_WINDOW = targetTokens + claudeCompactReserveTokens` (a string). The reserve in `settings/compact.json` is empirical: re-measure it after a Claude Code upgrade (`/context`, "Autocompact buffer"). The value is composed with the managed permissions and written after the plugin install, so plugin edits are kept. The window variable, `DISABLE_COMPACT` and the 1M variants are never managed; a local `DISABLE_COMPACT` or `DISABLE_AUTO_COMPACT` stops the synchronization because the setting could not take effect.
- Pi (only with `--pi-home`): `<pi_home>/settings.json` gets `compaction.enabled: true` and `compaction.modelOverrides[id].reserveTokens = window - targetTokens` for every ID of `piContextWindows` (Pi compacts when `contextTokens > contextWindow - reserveTokens`). `<pi_home>/models.json` gets `providers[provider].modelOverrides[modelId].contextWindow` for the `alignPiWindows` IDs only. Sibling keys, other providers and other models are preserved; models removed from the policy keep their last values.
- Kiro (only with `--kiro-home`, and only when the policy has `kiroContextWindow`): `<kiro_home>/settings/cli.json` gets `compaction.autoCompactionThreshold = 100 * targetTokens / kiroContextWindow` (percentage rounded to two decimals, the precision Kiro accepts) and `chat.disableAutoCompaction: false`. Kiro has no token limit, only a percentage, so the result is exact for models whose window equals `kiroContextWindow` and approximate for others, `auto` included, whose window is not documented. The percentage is assumed to apply to the model's `context_window_tokens` (`kiro-cli chat --list-models -f json`); the documentation does not say. It applies to V3 sessions only, and a workspace `.kiro/settings/cli.json` overrides it. After the first apply, check that `/settings` → Compaction shows the value, not a clamped bound. Sibling keys are preserved. A source that adds `kiroContextWindow` needs an engine release that knows the key (earlier releases reject unknown keys), so pin the engine first.

Claude and Codex summarize near the target, not at the same token. Project-level Pi overrides and launch-time environment variables can still take precedence. Preview with `python3 scripts/sync-compact-limit.py [--source DIR ...] [--pi-home DIR] [--kiro-home DIR]`, write with `--apply`.

## Maintenir les workflows

Les fichiers `workflows/<name>.json` contiennent les blocs partagés et les variantes propres à Claude ou Codex. Modifier ces sources, puis exécuter `python3 scripts/render-workflows.py --apply`. Les fichiers sous `commands/` et `skills/` sont les sorties distribuées. `python3 scripts/render-workflows.py` vérifie leur concordance sans les modifier et fait partie de `scripts/lint.sh`. Le manifeste `.workflow-generated.json` protège les sorties modifiées localement ; vérifier et résoudre un conflit avant de régénérer. Les descriptions, modèles et chemins spécifiques au client restent dans les blocs de variante.

Les sources composées ne peuvent plus fournir de politiques de workflow (`instructions/workflows/`) : leurs règles vivent dans `workflows/*.json` ou `references/`, et l'installation comme `scripts/validate.py` échouent si ce dossier existe. Une réinstallation supprime les politiques installées par une version antérieure. Seule la première source composée peut définir le titre de `global.md` ; les règles à portée de toutes les sources sont regroupées dans une seule section de routage.

Pour un projet adoptant la convention `AGENTS.md` / import `CLAUDE.md` et les liens de skills relatifs, `python3 scripts/check-project-agents.py /path/to/project` vérifie cette structure sans écriture, y compris chaque paire `AGENTS.md` / `CLAUDE.md` imbriquée (un `CLAUDE.md` réduit à `@AGENTS.md` à côté de chaque `AGENTS.md`) et l'absence de fichiers d'instructions propres à un client (`.github/copilot-instructions.md`, `.github/instructions/`, `.cursorrules`, `.cursor/rules/`, `.windsurfrules`, `.windsurf/rules/`, `.clinerules`, `GEMINI.md`). Ce contrôle est volontairement limité aux projets qui choisissent cette convention ; il ne vérifie pas le contenu métier ni le chargement effectif des agents.

Pour les règles à portée, `.agents/scopes.json` associe chaque nom à un objet `source` (chemin relatif) et `paths` (liste de globs). `AGENTS.md` référence chaque source et ses globs ; `.claude/rules/<name>.md` contient le frontmatter `paths:` suivi du texte exact de la source. Générer les adaptateurs avec `python3 scripts/render-project-rules.py /path/to/project --apply` ; sans `--apply`, la commande vérifie le résultat. `--apply` réécrit les adaptateurs modifiés ; `scripts/check-project-agents.py` (conformité) rejette tout adaptateur qui diffère de sa source. Un adaptateur sans scope (orphelin) fait échouer la commande dans les deux modes et n'est jamais supprimé : le retirer ou ajouter son scope. Le routage dans `AGENTS.md` reste à maintenir dans le projet.

## Standalone review

Use `$review` in Codex or `/agent-config:review` in Claude to review a branch, commit range, or existing PR without changing it. `create-pr` invokes the same workflow on its final state. Independence requires a fresh reviewer session when available.

## Task artifacts

Plans and design proposals live outside the worktree, in `<git-common-dir>/agent-plans/<repo>-<branch>/<topic>.md` (the same key as handoffs), unless the user asks to commit them. Nothing about plans is committed or ignored in the repository, and no setting or ledger is involved; `create-pr` copies the steps the merge leaves undone to an open issue before the branch and its plans go away. The exception is a consumer bump of a library the PR releases: it opens no issue, and `create-pr-and-fix-ci` waits for the release, then opens the bump PRs. `clean-repos` deletes the directory when its branch is gone, like a handoff recap (`--exclude` and `--keep-handoffs` protect it); `clean-repos.sh apply --remove-equivalent` also removes clean, idle worktrees (branch or detached HEAD, no open PR) whose content is already on trunk. `scripts/migrate-plans.sh [--apply] <root>` moves plans left in `.agent-plans/` of existing worktrees to the central location (dry run by default). Each org repo still tracks `.agent-tmp/.gitignore` with exactly:

```gitignore
*
!.gitignore
```

Task scratch files belong in the worktree's ignored `.agent-tmp/` directory. External exceptions are recorded in `.agent-tmp/external-artifacts.md` with exact paths, ownership and cleanup actions. When `create-pr-and-fix-ci` ends, the agent inventories these files, preserves requested deliverables and accounts for external leftovers; this is an agent check, not an automatic filesystem scan. Shared tool installations, caches, conversation history and explicit workflow storage contracts keep their own lifecycle.

## Worktree reaper

A session cannot remove the worktree it runs from: the agent, its MCP servers and hooks keep their working directory there. A periodic macOS launchd job removes finished agent worktrees instead. Install it once from an installed release, and remove it with `uninstall`; without it nothing is removed automatically:

```bash
python3 ~/.local/share/agent-config/current-profile/scripts/manage-worktree-reaper.py install
python3 ~/.local/share/agent-config/current-profile/scripts/manage-worktree-reaper.py uninstall
```

The job follows releases through the `current-profile` link and runs `scripts/worktree-sweep.sh` every 15 minutes (`--interval`, in seconds, at least 300) and at load, over the repositories directly under `~/git` (`--git-root`). It needs Bash 4 or newer first on `PATH`, plus `git`, `gh` and `lsof`. Only linked worktrees under a repository's `.claude/worktrees` or `.codex/worktrees` are candidates. They go to one `clean-repos.sh apply --only-path … --min-idle-minutes` call, which removes a worktree, its local and remote branch, its plans and handoff recaps only when its usual checks pass (merged, clean, no agent session, no process churn) and the worktree has been idle for 60 minutes (`--min-idle-minutes`). The compose projects of each removed worktree are then downed (`scripts/worktree-compose.sh down`). Actions, skips, failures and the merged worktrees kept in place (`keep-worktree` with its reason: agent session, activity within `--min-idle-minutes`, process churn, caller worktree) are logged to `~/.local/share/agent-config/worktree-reaper.log`. The first sweep stops the per-worktree runners of earlier releases and deletes their `agent-worktree-reaper/` markers. `clean-repos` handles the other worktrees and runs the machine-wide docker cleanup (`scripts/docker-cleanup.sh`: prunes, `docker-unstick`, compose projects whose directory is gone).

## Session handoff

The `create-pr-and-fix-ci` checkpoints can offer a handoff at 71,000 measured input tokens (including cached input) in Claude Code, Codex and Pi. Below that threshold, the first checkpoint can instead offer a cheaper model. Pi uses its active session file, so an ephemeral session runs the workflow without a measurement. Kiro CLI skips these automatic offers because its session transcript does not provide a verified per-call input token count; manual handoff still works.

Use `$handoff` in Codex, `/agent-config:handoff` in Claude, `/skill:handoff` in Pi, or `/handoff` in Kiro, with optional arguments `[claude|codex|pi|kiro] [model[/effort]] [focus]` to write a recap of at most about 30 lines: a header (date, repository, branch, HEAD, resume directory, phase, target client, `task: <task>`), a resume check line (a session whose working directory is not the resume directory stops and gives the restart command), concise context, the following task (the one the next session handles), the remaining steps, state, a terse done list, and pointers. The recap is meant to be resumed right away, so repository state comes from a single read-only git call, nothing else is re-checked, and the next session is not asked to re-verify. Secret values are never included. The resume directory is the checkout where the work continues: the feature in progress, or the repository of the next feature. The recap is saved in that checkout's common git directory (never in `git status`, survives worktree removal) as `agent-handoff-<repo>-<branch>.md`, one file per branch so parallel worktrees do not overwrite each other. On an integration branch (`main`, `master`, `develop`, the origin default) or a detached HEAD, where several sessions can share the checkout, and whenever that file already holds another task's recap, it is `agent-handoff-<repo>-<branch>.task-<task>.md` instead, `<task>` being the issue number or a short slug, so a recap is never overwritten by another task's; `clean-repos` and the worktree reaper remove it once its branch is gone, and a trunk or detached-HEAD recap after 7 days (`--handoff-days`, `--keep-handoffs`). Only the file path and the restart command are printed (the command alone in a fenced block, so it copies in one selection), so the recap is not generated twice. In Claude, `/clear` and reference it with `@<path>` when the resume directory is the session's launch directory (read from the Claude process, since a shell `cd` does not move it); otherwise `/exit` and run `cd '<resume directory>' && claude <model flags> '@<path>'`, which starts Claude there with the recap as its first prompt, since `/clear` restarts in the launch directory and keeps its project instructions. In Codex, run `codex -C '<resume directory>' <model flags> '<instruction to read the file>'`, which starts Codex there with that instruction as its first message. When no file can be written (outside a git repository or after a failed write), the recap is printed instead.

The target defaults to the active client, even though Pi and Kiro install the same skill as Codex. Name a client first to switch; a model name alone (`opus`, even phrased as `to opus`) keeps the target client. Use `--` before a focus that starts with a client or model name. Pi starts via `pi @<recap>` with an explicit instruction to resume from the attachment; Kiro starts via `kiro-cli chat` with an instruction to read the recap. Both start fresh sessions.

The phase (`plan`, `diag`, `implement`, `pr-bump-release`) describes what the next session should do. The engine ships no model table: the **Handoff models** table in an extension's global instructions supplies the `claude`, `codex`, and optional `kiro` columns with `model[/effort]` cells. An optional `plan-complex` row replaces the `plan` row for plans spanning several repositories, changing a contract, requiring a migration, or targeting performance. Pi uses the Claude or Codex column based on its currently selected model, but still starts Pi with that provider, `--model`, and `--thinking` as applicable. If Pi cannot infer a model family, specify a Pi model (optionally `provider/id`) or choose to start without model flags. If the selected model is unavailable on the active provider, choose a compatible model. Kiro uses its own catalog IDs with `--model` and optional `--effort`.

An explicit model replaces the whole table cell, including its effort. Without an explicit effort, it takes the effort the same column gives that model elsewhere (`opus/medium` makes `opus` run at `medium`), or none when the column gives no effort or conflicting ones. Without a matching table cell or an explicit model, the launch command omits model flags and the report says so. With model flags, Claude always restarts with `/exit` and the full command, because `/clear` keeps the current model.

## Review models

An extension can ship `settings/review-models.json` (one source at most) to choose the fresh reviewer's model and effort by provider and review depth. The reviewer always keeps the calling session's provider, so authentication and quota stay valid:

```json
{
  "maxEffort": "medium",
  "models": {
    "anthropic": {"standard": "claude-sonnet-5-5/medium", "deep": "claude-opus-5-5/medium"},
    "openai-codex": {"standard": "gpt-6.2-sol/medium", "deep": "gpt-6.2-astra/medium"}
  }
}
```

Providers are `anthropic` and `openai-codex`; each must define `standard` and `deep` (`light` has no reviewer, and delta re-reviews use the PR's depth). Efforts use Pi's levels (`off` to `max`), restricted to Codex's reasoning efforts (`minimal` to `xhigh`) on the `openai-codex` row, and no cell may exceed `maxEffort`. Anthropic models must be `claude-<haiku|sonnet|opus>-<version>` IDs, from which Claude Code derives the Agent alias; Claude Code cannot set a subagent's effort. Rendering the instructions validates the file and fails on any violation, then adds a **Review models** table to every client's global instructions. Pi passes the cell to its separate reviewer process, Codex uses it when its reviewer accepts a model and effort, and Kiro or a provider without a row keeps the client default, which the review report discloses. Without the file, Claude uses Sonnet and the others the session model.

## Release ownership

The release workflow detects a repository's `.github/release-policy.json` before running mutating tools. Adopted repositories delegate tag creation to CI; project tools prepare version, mirrors and changelog in a PR, then the agent verifies the exact merged SHA and required publications. Repositories without the contract keep their documented legacy publication owner. See [release ownership and recovery](references/release-contract.md). Editing these procedures does not itself authorize a release, plugin version bump or local reinstall.

The public plugin itself uses `.github/release-policy.json`: `.claude-plugin/plugin.json`
is canonical, and `CHANGELOG.md` supplies versioned notes. Prepare both in a PR to `main`.
The shared workflow pinned in `release-tag.yml` owns tags after approved version bumps;
ordinary pushes and initial activation never create a tag. Provision the release App
variable/secret and immutable tag protections through `github-config` before the first bump.
The `release-tag.yml` workflow validates the repository, then the shared workflow validates
the version and commit ancestry, creates the tag and publishes its GitHub Release. Rerun the
failed workflow to resume publication while preserving any existing release and tag. Plugin
publication and local installation follow their own procedures.

The same workflow uses Release Please to prepare the version and changelog from conventional
PR titles. Release Please maintains the versioned changelog; the required title check and
repository settings are managed by `github-config`.

## Graphify freshness hook

The Claude plugin ships a `PreToolUse` hook (`hooks/hooks.json`, matcher `Bash|Grep|Read|Glob`) that runs `scripts/graphify-fresh.sh`. It only acts when `graphify` is on `PATH` and the repository ignores `graphify-out/` in a versioned `.gitignore` (`git check-ignore graphify-out/graph.json`); every other repository is untouched. A repository that opts in without a graph gets its first one built in the background, with a one-time notice to use `rg`/`Read` meanwhile. It never blocks a tool call.

- The hook targets the repository of the path in `Read` (`file_path`), `Grep` and `Glob` (`path`; relative paths resolve against `cwd`); `Bash` and path-less calls use `cwd`. A path outside any git repository is ignored, with no fallback to `cwd`. Shell commands are not parsed. The notice names the repository.\n- A linked worktree without `graphify-out/` is seeded from the main checkout when it has a graph (graph, manifest, cache, report; not dated backups or `graph.html`). The copy runs in the background under the refresh lock, before `graphify update`, and the session gets the \"building\" notice meanwhile.
- The freshness key is `HEAD` plus a hash of the uncommitted diff and untracked files. When it differs from `graphify-out/.fresh-key`, the hook starts one detached `graphify update .` (code-only, no backup dirs, guarded by `graphify-out/.refresh.lock`, stale after 10 minutes) and logs to `graphify-out/refresh.log`.
- Each session (`session_id`, recorded in `graphify-out/.notified-session`) gets one notice once a graph exists: use `graphify query --budget`, `explain path::symbol` or `path` for structure questions, and `rg`/`Read` for function bodies and call sites, since the static graph misses calls resolved at runtime. A session that starts during the first build is told again when the graph is ready. Edits and background refreshes add no further context.
- The hook never calls `graphify hook-guard`. Its per-call `MANDATORY` nudge was ignored after the first few calls and contradicted the refresh notice whenever an edit changed the key.

This replaces per-repository `graphify hook-guard` entries in `.claude/settings.json`; remove any that remain, or the per-call nudge comes back. The hook reaches installed sessions with the next plugin release.

### Codex

Codex has no plugin hooks, so release synchronization (`scripts/sync-local-release.py`, `--sync-local`; checked by `--check`) registers the same script in `~/.codex/hooks.json` as one managed `PreToolUse` entry (matcher `Bash`, timeout 5 s) that runs `graphify-fresh.sh --client codex` from the active release snapshot. Other hooks in the file are preserved, the managed entry is found again by its script name and replaced on the next release, and an invalid or symlinked file stops synchronization. Preview or write it alone with `python3 scripts/sync-codex-hooks.py` / `--apply`.

- With `--client codex` the hook only seeds worktrees and refreshes the graph in the background, in silence: it injects nothing and never calls `graphify hook-guard`, because Codex Desktop rejects `additionalContext` on `PreToolUse`. The Codex adapter and the graphify skill steer the agent instead.
- Codex asks you to trust a new or changed hook: review it once in `/hooks` after the first synchronization and after each release that changes its path.
- The graphify skill is a machine install, not part of this repository: run `graphify install` (Claude) and `graphify install --platform codex` (Codex) once, and again after `uv tool upgrade graphifyy`. Do not run `graphify codex install`, which writes into every `AGENTS.md`. For Pi, run `graphify install --platform pi` too; it always writes to `~/.pi/agent/skills/graphify` and ignores `PI_CODING_AGENT_DIR`.

### Pi

Pi has no plugin hooks, but its extensions see every tool call. Synchronization with `--pi-home` writes one managed extension, `<pi_home>/extensions/agent-config-graphify-fresh.ts`, that forwards `bash`, `read`, `grep`, `find` and `ls` calls to `graphify-fresh.sh --client pi` from the active release snapshot (`read`'s `path` becomes `file_path`; `grep`, `find` and `ls` keep `path`; `bash` uses the working directory). Preview or write it alone with `python3 scripts/sync-pi-extension.py` / `--apply`.

- With `--client pi` the hook behaves as with Codex: it seeds worktrees and refreshes the graph in the background, in silence. The extension never waits for the script and never blocks a tool call; the Pi adapter and the graphify skill steer the agent.
- Only the file named above is managed, and only while its first line is the `Managed by agent-config` marker; any other file there makes synchronization stop instead of overwriting it. Drift is reported by `--check`.
