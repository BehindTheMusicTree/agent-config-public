## Pi integration
- Respect the applicable project AGENTS.md and CLAUDE.md instructions. Pi has no scoped rules: the shared rules are listed below with the condition that applies. Read a rule file when its condition is met.
- Invoke installed skills (`/skill:<skill>` or by description match) when relevant to the user's task. Do not assume a Claude-only or Codex-only tool, command or integration is installed in Pi.
- The shared skills are written for Codex: a reference to `$<skill>` means the Pi skill `/skill:<skill>`; load it by name. Pi has no subagents: when a skill asks for a fresh reviewer or an independent session, apply the skill's stated fallback.
- Pi has no permission prompts, and its only managed extension refreshes graphify graphs, so nothing outside these instructions enforces a hook or permission rule that a skill mentions. Follow it yourself.
- Handoff runtime: `pi`. The shared `handoff` skill defaults to Pi here, even when the active model is from Codex or Claude.
- When `graphify-out/graph.json` exists and the graphify skill is installed, use it (`graphify query`, or `/skill:graphify` when the user invokes it) for questions about the codebase, then follow relations with `graphify explain '<node>'` or `graphify path '<A>' '<B>'`, before broad searches or file reads. If the skill is not installed, do not assume it.
