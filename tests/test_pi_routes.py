import json
import tempfile
import unittest
from pathlib import Path
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('pi_routes', ROOT / 'scripts' / 'pi_routes.py')
pi_routes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pi_routes)

VALID = {'routes': {
    'plan': ['openai-codex/gpt-6.3-astra:medium', 'anthropic/claude-opus-5-6:medium'],
    'implement': ['anthropic/claude-haiku-5-5:high', 'openai-codex/gpt-6.2-sol:medium'],
    'pr-bump-release': ['anthropic/claude-haiku-5-5:medium', 'openai-codex/gpt-6.1-terra:medium'],
}}


class PiRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def source(self, name, text):
        root = self.base / name
        (root / 'settings').mkdir(parents=True)
        (root / pi_routes.ROUTES_PATH).write_text(text, encoding='utf-8')
        return root

    def test_absent_file_means_no_routes(self):
        self.assertIsNone(pi_routes.load([self.base / 'empty']))

    def test_valid_routes_are_parsed_in_preferred_then_fallback_order(self):
        routes = pi_routes.load([self.source('a', json.dumps(VALID))])
        self.assertEqual(routes['implement'][0], {'provider': 'anthropic', 'id': 'claude-haiku-5-5', 'effort': 'high'})
        self.assertEqual(routes['implement'][1]['provider'], 'openai-codex')
        self.assertEqual(routes['pr-bump-release'][1], {'provider': 'openai-codex', 'id': 'gpt-6.1-terra', 'effort': 'medium'})

    def test_two_sources_cannot_both_ship_routes(self):
        first = self.source('a', json.dumps(VALID))
        second = self.source('b', json.dumps(VALID))
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            pi_routes.load([first, second])

    def test_invalid_files_fail_fast(self):
        bad = {
            'unknown phase': {'routes': {'ship': VALID['routes']['plan']}},
            'one cell': {'routes': {'plan': [VALID['routes']['plan'][0]]}},
            'same provider fallback': {'routes': {'plan': [
                'openai-codex/gpt-6.3-astra:medium', 'openai-codex/gpt-6.2-sol:medium']}},
            'codex effort max rejected': {'routes': {'plan': [
                'openai-codex/gpt-6.3-astra:max', 'anthropic/claude-opus-5-6:medium']}},
            'unknown provider': {'routes': {'plan': ['mistral/m1:low', 'anthropic/claude-opus-5-6:low']}},
            'extra key': {'routes': VALID['routes'], 'note': 'x'},
        }
        for name, data in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                pi_routes.load([self.source(name.replace(' ', '-'), json.dumps(data))])

    def test_invalid_json_is_reported_with_its_path(self):
        with self.assertRaisesRegex(ValueError, 'invalid JSON'):
            pi_routes.load([self.source('broken', '{')])


if __name__ == '__main__':
    unittest.main()
