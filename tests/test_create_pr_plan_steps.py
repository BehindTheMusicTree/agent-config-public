import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CREATE_PR_ADAPTERS = ('skills/create-pr/SKILL.md', 'commands/create-pr.md')
FIX_CI_ADAPTERS = ('skills/create-pr-and-fix-ci/SKILL.md', 'commands/create-pr-and-fix-ci.md')


def section(text, start, end=None):
    _, _, rest = text.partition(start)
    if end is None:
        return rest
    body, _, _ = rest.partition(end)
    return body


class PlanStepsCarriedPastMergeTests(unittest.TestCase):
    def test_body_step_reads_the_plan_and_lists_the_steps_the_merge_leaves_undone(self):
        for adapter in CREATE_PR_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                body = section(text, '## Step 6 — Body', '## Step 7 — Title')
                self.assertIn('agent-plans/<repo>-<branch>/', body)
                self.assertIn('<store>/agent-plans/', body)
                self.assertIn('the merge does not complete', body)
                self.assertIn('carried to an open issue after the PR is opened (Step 10)', body)
                self.assertIn('counts as lost, unless the user waived it', body)

    def test_push_step_carries_listed_steps_to_an_open_issue_after_the_pr_exists(self):
        for adapter in CREATE_PR_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                push = section(text, '## Step 10 — Push and open', '## Step 11 — Auto-merge')
                self.assertIn('carry each listed plan step', push)
                self.assertIn('the shared checks issue when the issue rule names one', push)
                self.assertIn('a comment on an open issue the PR references with `Refs`', push)
                self.assertIn('propose a follow-up issue, created only with approval', push)
                self.assertIn('gh pr edit --body-file', push)

    def test_created_follow_up_gets_the_type_the_issue_rule_prescribes_and_is_read_back(self):
        for adapter in CREATE_PR_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                push = section(text, '## Step 10 — Push and open', '## Step 11 — Auto-merge')
                self.assertIn('gh issue create --type', push)
                self.assertIn('the type the issue rule prescribes', push)
                self.assertIn('Read it back and confirm its type', push)

    def test_auto_merge_waits_for_carried_plan_steps_and_output_reports_them(self):
        for adapter in CREATE_PR_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                auto_merge = section(text, '## Step 11 — Auto-merge', '## Output format')
                self.assertIn('a plan step is not yet carried to an open issue', auto_merge)
                output = section(text, '## Output format')
                self.assertIn('plan steps carried past merge (with the issue or comment link)', output)

    def test_fix_ci_does_not_treat_carried_plan_steps_as_lost_work(self):
        for adapter in FIX_CI_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                self.assertIn('once `create-pr` has carried their remaining steps to an open issue', text)
                self.assertIn('remaining plan steps that `create-pr` carried to an open issue', text)

    def test_auto_merge_policy_skips_while_a_plan_step_is_uncarried(self):
        policy = (ROOT / 'references/pr-policy.md').read_text()
        self.assertIn('or a plan step that `create-pr` has neither carried to an open issue nor had the user waive', policy)
        self.assertIn('a consumer bump of the released library is exempt, `create-pr-and-fix-ci` Step 3b opens it', policy)
        self.assertIn('report auto-merge as skipped with that reason and disable', policy)

    def test_global_instructions_and_readme_describe_the_handoff_of_plan_steps(self):
        self.assertIn('before merge, `create-pr` carries the steps the merge does not complete to an open issue',
                      (ROOT / 'instructions/global.md').read_text())
        self.assertIn('`create-pr` copies the steps the merge leaves undone to an open issue',
                      (ROOT / 'README.md').read_text())


class ConsumerBumpAfterReleaseTests(unittest.TestCase):
    def test_create_pr_exempts_consumer_bumps_from_the_issue_carry(self):
        for adapter in CREATE_PR_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                body = section(text, '## Step 6 — Body', '## Step 7 — Title')
                self.assertIn('A consumer bump is the exception when this skill runs inside `create-pr-and-fix-ci`', body)
                self.assertIn('the title type is releasable', body)
                self.assertIn('When this skill runs on its own, or no release is expected, a consumer bump is an ordinary plan step', body)
                self.assertIn('`release_please: auto_merge`', body)
                self.assertIn('`Post-release:` item', body)
                push = section(text, '## Step 10 — Push and open', '## Step 11 — Auto-merge')
                self.assertIn('carry each listed plan step other than a consumer bump', push)
                auto_merge = section(text, '## Step 11 — Auto-merge', '## Output format')
                self.assertIn('a consumer bump does not block it', auto_merge)

    def test_fix_ci_opens_consumer_bumps_after_the_release_is_published(self):
        for adapter in FIX_CI_ADAPTERS:
            with self.subTest(adapter=adapter):
                text = (ROOT / adapter).read_text()
                step = section(text, '## Step 3b — Consumer bumps', '## Task artifacts')
                self.assertIn('auto-merge is not armed', step)
                self.assertIn('the bump is an ordinary plan step again', step)
                self.assertIn('git merge-base --is-ancestor <merge-sha> <tag>', step)
                loop = section(text, '## Step 3 — Loop until CI is clean and the PR is mergeable', '## Step 3b — Consumer bumps')
                self.assertIn('Then the loop ends, go to Step 3b.', loop)
                self.assertIn("--label 'autorelease: pending'", step)
                self.assertIn("Read the published version from the package's registry", step)
                self.assertIn('--intent dependency-bump', step)
                self.assertIn('then carry it to an open issue or have the user waive it', step)
                self.assertIn('List each consumer bump with its PR URL and state', text)


if __name__ == '__main__':
    unittest.main()
