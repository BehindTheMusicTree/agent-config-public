# agent-config engine

Public engine that generates agent instructions, skills and workflow adapters from shared sources.

- Sources live in `instructions/`, `skills/`, `workflows/` and `settings/`; generated adapters are never edited by hand.
- `evaluations/` archives evaluation results. It is not packaged and must hold no hidden acceptance tests or agent session transcripts.
- Do not add client-specific instruction files; `AGENTS.md` is the only instruction source.
- Validate locally with `scripts/lint.sh static` and the individual tests covering the change (`.venv/bin/python -m unittest discover -s tests -k <pattern>`; check that the run count is not 0); CI runs the full suite (`scripts/lint.sh unittest`). `new-worktree` installs `requirements-dev.txt` into `.venv`.
- Release Please generates versioned `CHANGELOG.md` entries from PR titles, whose type sets the version bump (`fix` patch, `feat` minor, `!` major). CI auto-merges the release PR, so merging a `feat`, `fix` or breaking-change PR starts a release.
