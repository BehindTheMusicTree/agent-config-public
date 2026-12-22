import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills/create-pr-and-fix-ci/SKILL.md'


def checkpoints(path):
    runtime, _, rest = path.read_text().partition('## Step 0')
    first, _, rest = rest.partition('## Steps 1–2')
    _, _, rest = rest.partition('## Before Step 3')
    second, _, _ = rest.partition('## Step 3')
    return runtime, first, second


class PrContextCheckpointTests(unittest.TestCase):
    def test_runtime_comes_from_the_loaded_global_instructions(self):
        runtime, _, _ = checkpoints(SKILL)
        self.assertIn('loaded global instructions', runtime)
        for marker in ('Handoff runtime: `pi`', 'Handoff runtime: `kiro`'):
            with self.subTest(marker=marker):
                self.assertIn(marker, runtime)
        self.assertIn('inherited environment', runtime)

    def test_step_zero_runs_the_pi_context_check_and_skips_kiro(self):
        _, first, _ = checkpoints(SKILL)
        self.assertIn('--client pi` before reading the policy', first)
        self.assertIn('in Kiro (no verified per-call input token count)', first)
        self.assertIn('running as a subagent', first)
        self.assertIn('On continue, do not offer again in this run', first)
        self.assertIn('in Pi, the agent-config handoff extension offers the handoff itself', first)
        self.assertIn('`/skill:handoff` in Pi', first)

    def test_second_checkpoint_defers_to_the_pi_extension(self):
        _, _, second = checkpoints(SKILL)
        self.assertIn('Pi offers the handoff through its extension', second)
        self.assertIn('Kiro has no verified per-call input token count', second)
        self.assertNotIn('--client', second)


class PhaseModelTests(unittest.TestCase):
    def test_pr_skills_switch_to_the_pr_phase_whatever_the_current_model(self):
        policy = (ROOT / 'references/pr-policy.md').read_text()
        _, _, rest = policy.partition('## Phase model')
        rule = rest.partition('\n## ')[0]
        for text in ('`create-pr`, `create-pr-and-fix-ci` and `release`', 'whatever the current model',
                     'phase `pr-bump-release` without asking', 'it takes precedence over the phase default',
                     '`review` never switches', 'continue on the current model'):
            with self.subTest(text=text):
                self.assertIn(text, rule)
        for skill in ('create-pr', 'create-pr-and-fix-ci', 'release'):
            with self.subTest(skill=skill):
                self.assertIn('references/pr-policy.md', (ROOT / f'skills/{skill}/SKILL.md').read_text())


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


if __name__ == '__main__':
    unittest.main()
