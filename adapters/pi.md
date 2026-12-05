## Pi integration
- Respect the applicable project AGENTS.md and CLAUDE.md instructions. Pi has no scoped rules: the shared rules are listed below with the condition that applies. Read a rule file when its condition is met.
- Invoke installed skills (`/skill:<skill>` or by description match) when relevant to the user's task. Do not assume a Claude-only or Codex-only tool, command or integration is installed in Pi.
- The shared skills are written for Codex: a reference to `$<skill>` means the Pi skill `/skill:<skill>`; load it by name. Pi has no subagents: when a skill asks for a fresh reviewer or an independent session, apply the skill's stated fallback.
- Pi has no hooks and no permission prompts, so nothing outside these instructions enforces a hook or permission rule that a skill mentions. Follow it yourself.
- `handoff` has no Pi target: its default target client is not Pi. Name `claude` or `codex` as the target explicitly; when the user names neither, stop and ask which client the next session uses.
- When `graphify-out/graph.json` exists and the graphify skill is installed, use it for questions about the codebase before broad searches or file reads. If the skill is not installed, do not assume it.
