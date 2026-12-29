import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('review_models', ROOT / 'scripts/review_models.py')
review_models = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review_models)
installer_spec = importlib.util.spec_from_file_location('installer', ROOT / 'scripts/install-instructions.py')
installer = importlib.util.module_from_spec(installer_spec)
installer_spec.loader.exec_module(installer)

MATRIX = {
    'maxEffort': 'medium',
    'models': {
        'anthropic': {'standard': 'claude-sonnet-5-6/medium', 'deep': 'claude-opus-5-6/medium'},
        'openai-codex': {'standard': 'gpt-6.2-sol/medium', 'deep': 'gpt-6.3-astra/medium'},
    },
}


class ReviewModelsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def source(self, name, matrix=None):
        root = self.base / name
        (root / 'instructions').mkdir(parents=True)
        (root / 'instructions/global.md').write_text('Private working agreements')
        (root / 'instructions/rules').mkdir()
        (root / 'instructions/rules/internal.md').write_text('Private rule')
        (root / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working on internal code'},
        }))
        if matrix is not None:
            (root / 'settings').mkdir()
            (root / review_models.MATRIX_PATH).write_text(json.dumps(matrix))
        return root

    def variant(self, **models):
        data = json.loads(json.dumps(MATRIX))
        for provider, cells in models.items():
            data['models'][provider] = cells
        return data

    def test_absent_matrix_renders_nothing(self):
        self.assertIsNone(review_models.load([self.source('private')]))
        self.assertNotIn('## Review models', installer.render_sources({'public': ROOT}, 'pi')['AGENTS.md'])

    def test_matrix_is_rendered_into_every_client(self):
        sources = {'public': ROOT, 'private': self.source('private', MATRIX)}
        for agent, entry in (('pi', 'AGENTS.md'), ('kiro', 'steering/AGENTS.md')):
            with self.subTest(agent=agent):
                text = installer.render_sources(sources, agent)[entry]
                self.assertIn('| anthropic | claude-sonnet-5-6/medium | claude-opus-5-6/medium |', text)
                self.assertIn('| openai-codex | gpt-6.2-sol/medium | gpt-6.3-astra/medium |', text)
                self.assertIn('Kiro model IDs for the anthropic row: standard `claude-sonnet-5.6`, '
                              'deep `claude-opus-5.6`.', text)
                self.assertIn('above `medium`', text)
                self.assertNotIn('Claude Code', text)

    def test_local_cell_replaces_the_released_one_and_is_named(self):
        root = self.source('private', MATRIX)
        local = {'reviewModels': {'anthropic': {'standard': 'claude-opus-5-6/low'}}}
        self.assertEqual(review_models.load([root], local)['models']['anthropic']['standard'], ('claude-opus-5-6', 'low'))
        text = installer.render_sources({'public': ROOT, 'private': root}, 'pi', local)['AGENTS.md']
        self.assertIn('| anthropic | claude-opus-5-6/low | claude-opus-5-6/medium |', text)
        self.assertIn('Set locally on this machine, not in the repository: `anthropic.standard`.', text)

    def test_invalid_local_cells_are_rejected(self):
        root = self.source('private', MATRIX)
        for message, cells in (('exceeds maxEffort', {'anthropic': {'deep': 'claude-opus-5-6/high'}}),
                               ('no \'nvidia\' row', {'nvidia': {'deep': 'a/medium'}}),
                               ('unknown review depth', {'anthropic': {'light': 'claude-opus-5-6/low'}})):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                review_models.load([root], {'reviewModels': cells})
        with self.assertRaisesRegex(ValueError, 'no source provides'):
            review_models.load([self.source('empty')], {'reviewModels': {'anthropic': {'deep': 'claude-opus-5-6/low'}}})

    def test_kiro_model_rejects_a_non_claude_model(self):
        with self.assertRaisesRegex(ValueError, 'gpt-6'):
            review_models.kiro_model('gpt-6')

    def test_kiro_model_ids_use_catalog_dots(self):
        self.assertEqual(review_models.kiro_model('claude-sonnet-5-6'), 'claude-sonnet-5.6')
        self.assertEqual(review_models.kiro_model('claude-opus-4-8'), 'claude-opus-4.8')
        self.assertEqual(review_models.kiro_model('claude-haiku-5'), 'claude-haiku-5')

    def test_a_higher_matrix_cap_does_not_allow_opus_above_medium(self):
        data = self.variant(anthropic={'standard': 'claude-sonnet-5-6/high', 'deep': 'claude-opus-5-6/high'})
        data['maxEffort'] = 'high'
        with self.assertRaisesRegex(ValueError, 'must not exceed effort medium'):
            review_models.load([self.source('private', data)])
        data['models']['anthropic']['deep'] = 'claude-opus-5-6/medium'
        matrix = review_models.load([self.source('sonnet', data)])
        self.assertEqual(matrix['models']['anthropic']['standard'], ('claude-sonnet-5-6', 'high'))

    def test_effort_above_cap_fails_rendering(self):
        bad = self.variant(**{'openai-codex': {'standard': 'gpt-6.2-sol/medium', 'deep': 'gpt-6.3-astra/high'}})
        sources = {'public': ROOT, 'private': self.source('private', bad)}
        with self.assertRaisesRegex(ValueError, 'exceeds maxEffort medium'):
            installer.render_sources(sources, 'pi')

    def test_invalid_matrices_are_rejected(self):
        cases = {
            'missing depth': self.variant(anthropic={'standard': 'claude-sonnet-5-6/medium'}),
            'unknown provider': self.variant(kiro={'standard': 'a/low', 'deep': 'b/low'}),
            'unknown effort': self.variant(anthropic={'standard': 'claude-sonnet-5-6/huge', 'deep': 'claude-opus-5-6/low'}),
            'codex effort unknown to Codex': self.variant(**{'openai-codex': {'standard': 'gpt-6.2-sol/off', 'deep': 'gpt-6.3-astra/low'}}),
            'missing effort': self.variant(anthropic={'standard': 'claude-sonnet-5-6', 'deep': 'claude-opus-5-6/low'}),
            'non-claude anthropic model': self.variant(anthropic={'standard': 'sonnet/low', 'deep': 'claude-opus-5-6/low'}),
            'unknown cap': dict(MATRIX, maxEffort='extreme'),
            'extra key': dict(MATRIX, extra=True),
        }
        for name, matrix in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                review_models.load([self.source(name.replace(' ', '-'), matrix)])

    def test_only_one_source_may_provide_the_matrix(self):
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            review_models.load([self.source('a', MATRIX), self.source('b', MATRIX)])


if __name__ == '__main__':
    unittest.main()
