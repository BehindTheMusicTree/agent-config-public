import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = ('skills/handoff/SKILL.md', 'commands/handoff.md')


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

    def test_implementation_phase_uses_planning_guide(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertIn('implementation-plans.md', text)
                self.assertIn('otherwise **Following** is completing the plan', text)

    def test_pointers_name_ranges(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                self.assertIn('named by section or line range', text)
                self.assertNotIn('only the plan files and docs', text)

    def test_recap_is_keyed_by_task(self):
        for path in ADAPTERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text()
                for phrase in ('.task-<task>.md', 'task: <task>', 'head -n 1', 'written:', '@@RECAP_PATH@@'):
                    self.assertIn(phrase, text)
                self.assertNotIn('overwriting any previous recap for that name', text)


if __name__ == '__main__':
    unittest.main()
