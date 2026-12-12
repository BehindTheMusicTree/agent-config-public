## Kiro integration
- Respect the applicable project AGENTS.md and `.kiro/steering` instructions. Scoped shared rules are installed as global steering files with the `agent-config-` prefix and load by themselves when their file patterns or description match. Their content is generated from the shared sources; edit those sources to change a rule.
- Invoke installed skills (`/<skill>` or by description match) when relevant to the user's task. Do not assume a Claude-only or Codex-only tool, command or integration is installed in Kiro.
- The shared skills are written for Codex: a reference to `$<skill>` means the Kiro skill `/<skill>`; load it by name. When a skill asks for a fresh reviewer or an independent session, use a Kiro subagent if one is available, otherwise apply the skill's stated fallback.
- Handoff runtime: `kiro`. The shared `handoff` skill defaults to Kiro here.
- A managed hook cancels the first automatic compaction of a session and then asks you to apply `handoff`: apply it right away, then end the turn with its report.
- When `graphify-out/graph.json` exists and the graphify skill is installed, use it for questions about the codebase before broad searches or file reads. If the skill is not installed, do not assume it.
