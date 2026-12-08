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
        for checkpoint in (first, second):
            with self.subTest(checkpoint=checkpoint.splitlines()[0]):
                self.assertIn('--client pi` in Pi', checkpoint)
                self.assertIn('--client codex` in Codex', checkpoint)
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

    def test_pi_switch_uses_the_current_provider_and_needs_confirmation(self):
        _, first, _ = checkpoints(SKILL)
        for text in ('pr-bump-release', 'pi --list-models', 'restricted to that provider',
                     '`/model <provider>/<model-id>`', '`/thinking <level>`',
                     'Wait for the user to confirm the switch'):
            with self.subTest(text=text):
                self.assertIn(text, first)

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
