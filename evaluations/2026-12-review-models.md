# Review model evaluation, December 2026

## Method

Kiro reviews of merged pull requests in `agent-config-btmt`, where a bug was fixed later. Each run reviewed a merged PR's commit range at standard depth. A run counts as a hit when the review reports the bug that a later fix corrected. Scores are hits out of the cases run per arm, with the credits per run that Kiro reported.

## Results

| Arm | Hits | Credits per run |
| --- | --- | --- |
| Opus medium | 5/10 | 6.9 |
| Sonnet high | 4/9 | 4.4 |
| Haiku xhigh | 3/10 | 3.9 |
| Sonnet medium | 1/10 | 1.8 |

Pass over #78 and #185: Opus found 1 of 2, Sonnet high found 0 of 2. On #78, Opus also found a stale `--plan` documentation reference outside the diff.

## Decision

The standard reviewer uses Sonnet at high effort. The deep reviewer stays on Opus at medium. Kiro runs the reviewer as a separate `kiro-cli` process on the chosen cell, the same way Pi does.

## Not archived

Run transcripts and the individual case list stay out of the repository.
