import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills/create-pr-and-fix-ci/SKILL.md'
COMMAND = ROOT / 'commands/create-pr-and-fix-ci.md'


def checkpoints(path):
    runtime, _, rest = path.read_text().partition('## Step 0')
    first, _, rest = rest.partition('## Steps 1–2')
    _, _, rest = rest.partition('## Before Step 3')
    second, _, _ = rest.partition('## Step 3')
    return runtime, first, second


class PrContextCheckpointTests(unittest.TestCase):
    def test_shared_adapter_selects_the_native_collector_at_both_checkpoints(self):
        runtime, first, second = checkpoints(SKILL)
        self.assertIn('loaded global instructions', runtime)
        for client in ('pi', 'kiro'):
            self.assertIn(f'Handoff runtime: `{client}`', runtime)
        self.assertIn('inherited environment', runtime)
        self.assertIn('--client pi` in Pi', first)
        # In Pi the handoff extension owns the context thresholds, so the second checkpoint skips it.
        self.assertIn('in Pi (the agent-config handoff extension offers the handoff)', second)
        self.assertNotIn('--client pi', second)
        for checkpoint in (first, second):
            with self.subTest(checkpoint=checkpoint.splitlines()[0]):
                self.assertIn('--client codex`', checkpoint)
                self.assertIn('in Kiro (no verified per-call input token count)', checkpoint)
                self.assertNotIn('--client kiro', checkpoint)
                self.assertIn('running as a subagent', checkpoint)
                self.assertIn('invoke `$handoff` for the current runtime', checkpoint)
        self.assertIn('Skip this step when an existing PR was supplied', first)
        self.assertIn("resuming from a handoff made under the PR policy's Fix model tier", first)
        self.assertIn('On continue, do not offer again in this run', first)
        self.assertIn('the user already chose to continue at Step 0', second)
        self.assertIn('Only `action: offer_handoff` applies', second)
        self.assertNotIn('offer_model_switch', second)

    def test_pi_switches_with_the_phase_model_tool_and_codex_asks(self):
        _, first, _ = checkpoints(SKILL)
        handoff, switch = (line for line in first.splitlines()
                           if line.startswith(('- `offer_handoff`', '- `offer_model_switch`')))
        self.assertIn('in Pi, act as on `offer_model_switch`', handoff)
        for text in ('pr-bump-release', 'call the `agent_config_use_phase_model` tool with phase `pr-bump-release` '
                     'without asking', 'continue on the current model', 'ask whether to switch',
                     'wait for the user to confirm it', 'when the user named no model or effort for this run',
                     'takes precedence over the phase default'):
            with self.subTest(text=text):
                self.assertIn(text, switch)
        self.assertNotIn('pi --list-models', first)

    def test_claude_stays_on_its_own_collector(self):
        _, first, second = checkpoints(COMMAND)
        for checkpoint in (first, second):
            self.assertIn('--client claude', checkpoint)
            self.assertNotIn('--client pi', checkpoint)
        self.assertIn("resuming from a handoff made under the PR policy's Fix model tier", first)


class FixModelTierTests(unittest.TestCase):
    def test_policy_escalates_non_trivial_fixes_off_the_pr_tier(self):
        policy = (ROOT / 'references/pr-policy.md').read_text()
        _, _, reuse = policy.partition('## Handoff and reuse')
        rule = next(p for p in reuse.split('\n\n') if p.startswith('Fix model tier'))
        for text in ('**Handoff models**', 'non-trivial fix',
                     'CI failure', '`implement` phase', 'create-pr-and-fix-ci <PR number>',
                     "wait for the user's confirmation", 'disable any armed auto-merge',
                     'does not apply', 'resolves to a different model or effort', 'runs on the `pr-bump-release` cell', 'same model, compared with its exact model ID or tier, and the same effort', 'skips this question unless it still runs on the `pr-bump-release` cell',
                     'both cells name the same model at the same effort', 'continue on the current model',
                     'starts its count from', 'before any PR exists', 'do not ask again', 'transfers the `fixed` outcome',
                     'cannot ask pushes nothing more', 'skips the `create-pr-and-fix-ci` Step 0 offer', 'not `review` or `release`'):
            with self.subTest(text=text):
                self.assertIn(text, rule)

    def test_auto_merge_points_to_the_fix_model_tier(self):
        policy = (ROOT / 'references/pr-policy.md').read_text()
        _, _, auto = policy.partition('## Auto-merge')
        self.assertIn('Fix model tier', auto.partition('\n\n- ')[0])
