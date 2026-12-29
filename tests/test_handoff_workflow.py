import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = ('skills/handoff/SKILL.md',)


def pi_section(text):
    return text[text.index('For `pi`, skip the guard below'):text.index('For the other targets')]


def guard_section(text):
    return text[text.index('For the other targets'):text.index('## Step 5')]


class HandoffWorkflowTests(unittest.TestCase):
    """Resumed sessions overflowed their context by printing whole plans and
    sources, so the recap must hand them line-range pointers and a reading rule."""

    def test_generated_adapters_are_current(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/render-workflows.py'), '--root', str(ROOT)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_recap_carries_reading_rule(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('**Reading rule**', 'grep -n', 'line range', 'already written'):
                    self.assertIn(phrase, text)

    def test_cross_repo_references_are_qualified(self):
        # A bare #736 written for another repository resolved against the resume checkout.
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('`owner/repo#<n>`', '`-R owner/repo`'):
                    self.assertIn(phrase, text)

    def test_pi_structural_lookup_in_following(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                start = text.index('- **Following**:')
                following = text[start:text.index('- **Remaining**:', start)]
                self.assertIn('target is `pi` and the next step in planning, diagnosis or review '
                              'has an unresolved structural question', following)
                self.assertIn('after the resume and state checks, the reading rule and any owed question '
                              'or approval, but before broad searches', following)
                self.assertRegex(following, r"`graphify query '[^']+\?' --budget \d+`")

    def test_pi_graphless_and_non_structural_handoffs_keep_targeted_search(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                start = text.index('- **Following**:')
                following = text[start:text.index('- **Remaining**:', start)]
                self.assertIn('Require an installed graphify and `graphify-out/graph.json`', following)
                self.assertIn('if availability is unknown, make the step conditional at resume', following)
                self.assertIn('already answered, carry forward the useful result or pointer', following)
                self.assertIn('Omit the command for runtime or status checks, known line locations, '
                              'or a checkout without the graph or tool', following)
                self.assertIn('Use targeted search and reads if the graph is unavailable or inconclusive', following)

    def test_implementation_phase_uses_planning_guide(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertIn('For a planning or implementation handoff, read', text)
                self.assertIn('a light plan in **Following** is enough for light work', text)
                self.assertIn('implementation-plans.md', text)
                self.assertIn('otherwise **Following** is completing the plan', text)

    def test_complex_plan_row_and_haiku_tier(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('use the `plan-complex` row when the table has one; otherwise use the `plan` row',
                               'complex by the guide\'s levels',
                               'resolve `opus`/`sonnet`/`haiku`'):
                    self.assertIn(phrase, text)
                self.assertNotIn('changes a contract (API, schema, data format)', text)

    def test_all_targets_share_model_selection_and_launch_contract(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('A leading `pi` or `kiro` names the target client', 'the active Pi model family',
                               '`openai-codex`', '`anthropic`', 'optional `kiro` column',
                               "&& pi --provider <provider> --model <model>", 'resume from the attached recap',
                               '&& kiro-cli chat <model flags>', '`--thinking <effort>`',
                               'and no model was supplied, first call the `agent_config_use_phase_model`',
                               'end with `--agent-config-phase <phase>`'):
                    self.assertIn(phrase, text)

    def test_explicit_model_drops_table_effort(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertIn('An explicit model replaces the whole table cell', text)
                self.assertIn("take the effort from the selected column's cells whose model is that model", text)
                self.assertIn('treating a tier alias and the IDs it resolves to as the same model', text)
                self.assertIn('give no effort or different ones, select no effort', text)
                self.assertNotIn('An explicit model replaces the table model. An explicit effort', text)
                self.assertIn('For an Opus or Astra model (alias or ID), select `medium` whenever no effort is selected', text)

    def test_model_name_never_selects_target_client(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertIn('a model name or alias never does', text)
                self.assertIn('(`to opus`, `with sonnet`)', text)
                self.assertIn('(`at high effort`)', text)
                self.assertIn('record them in the recap as settled', text)

    def test_shared_skill_identifies_native_pi_and_kiro_sessions(self):
        skill = (ROOT / ADAPTERS[0]).read_text()
        pi_probe, = (line for line in skill.splitlines() if line.startswith("printf 'pi:"))
        for env, expected in (
            ({}, 'pi: \nprovider: \nmodel: \n'),
            ({'PI_CODING_AGENT': 'true', 'PI_PROVIDER': 'openai-codex', 'PI_MODEL': 'gpt-6.2-sol'},
             'pi: true\nprovider: openai-codex\nmodel: gpt-6.2-sol\n'),
        ):
            with self.subTest(env=env):
                result = subprocess.run(['/bin/bash', '-uc', pi_probe], env=env,
                                        capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout, expected)
        for client in ('pi', 'kiro'):
            with self.subTest(client=client):
                adapter = (ROOT / 'adapters' / f'{client}.md').read_text()
                marker = f'Handoff runtime: `{client}`'
                self.assertIn(marker, adapter)
                self.assertIn(marker, skill)
                self.assertNotIn(f'has no {client.capitalize()} target', adapter)

    def test_pointers_name_ranges(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertIn('named by section or line range', text)
                self.assertNotIn('only the plan files and docs', text)

    def test_recap_lives_in_the_store_outside_git(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('Inside the store directory printed in Step 2', "mkdir -p '<store directory>'",
                               'store: %s/.local/share/agent-config/repos/%s', 'git hash-object --stdin'):
                    self.assertIn(phrase, text)
                self.assertNotIn('Inside the common git directory', text)

    def test_recap_is_keyed_by_task(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('.task-<task>.md', 'written:', '__RECAP_PATH__', "as `'@__RECAP_PATH__'`"):
                    self.assertIn(phrase, text)
                # The Pi writer takes the task as --task and checks the header itself; the other targets
                # keep `task: <task>` in the header, which their guard matches with head -n 1.
                self.assertIn("--task '<task>'", pi_section(text))
                self.assertIn('write-pi-handoff.py', pi_section(text))
                self.assertNotIn('head -n 1', pi_section(text))
                self.assertIn("grep -qE 'task: <task>[[:space:]]*$'", guard_section(text))
                self.assertNotIn('@@RECAP_PATH@@', text)
                self.assertNotIn('overwriting any previous recap for that name', text)


    def test_launch_quoting_forbids_double_quotes(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('take those quotes and no others', 'Never add double quotes to the launch command',
                               "`'@/path/recap.md'` is correct"):
                    self.assertIn(phrase, text)
                self.assertNotIn('"${l//__RECAP_PATH__/"', text)
                self.assertIn('r=${l//__RECAP_PATH__/"$f"}', text)
                pi = pi_section(text)
                self.assertIn('The writer quotes the launch line it prints', pi)
                self.assertIn("with each `'` in it written `'\\''`", pi)


if __name__ == '__main__':
    unittest.main()
