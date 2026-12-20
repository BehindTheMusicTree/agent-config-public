---
name: update-skill
description: Create or update a shared skill in the source configuration repository.
---

Work in the source checkout specified by the user or the configured owner of the requested skill. Verify that it is a Git checkout before editing. Never edit an installed release snapshot. Inspect the working tree and preserve existing changes.
For a shared workflow, edit its `workflows/<name>.json` source when that directory exists; run `python3 scripts/render-workflows.py --apply` to regenerate the skills, then verify the changes. For a source repository without workflow generation, maintain its skill according to its documented conventions. Name runtime-specific invocations explicitly (`/skill:<name>` in Pi, `/<name>` in Kiro) rather than assuming one runtime. Never edit installed release snapshots or generated files directly.
Use the user's request to determine the workflow and intended behavior. Preserve the conventions of each supported runtime (Pi and Kiro CLI); scripts live under the repository's `scripts/`. For new skills use a lowercase hyphenated name and a YAML frontmatter with `name` and `description`. Update shared conventions and README when relevant.

Run the source repository's documented validation commands and exercise modified scripts as appropriate. Check the shared text for wording that would mislead one supported runtime, and report any intentional runtime-specific difference. Commit, push, publish, or refresh installed skills only when requested or otherwise authorized by the user and the applicable environment.

For global instructions, edit `instructions/global.md`, `instructions/rules/`, and `instructions/scopes.json`; use `adapters/` only for agent-specific loading instructions. `CONVENTIONS.md` is an index into these sources. Never edit generated global files directly. Preview with `python3 scripts/install-instructions.py`; apply authorized changes with `--apply`, and preserve any local edits reported by the installer.
