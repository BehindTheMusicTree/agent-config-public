import importlib.util
import json
from decimal import Decimal
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('compact_limit', ROOT / 'scripts/sync-compact-limit.py')
compact = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compact)


POLICY = {
    'targetTokens': 145000,
    'codexWindowMode': 'model-default',
    'piContextWindows': {'openai-codex/gpt-6.2-sol': 500000, 'openai-codex/gpt-6.1-terra': 500000,
                         'anthropic/claude-opus-5-5': 1000000},
    'alignPiWindows': ['openai-codex/gpt-6.2-sol', 'openai-codex/gpt-6.1-terra'],
}


class CompactLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='compact limit ')
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.claude = base / 'claude'
        self.codex = base / 'codex'
        self.pi = base / 'pi'
        self.kiro = base / 'kiro'
        for home in (self.claude, self.codex, self.pi, self.kiro):
            home.mkdir()
        self.engine = base / 'engine'
        (self.engine / 'settings').mkdir(parents=True)
        (self.engine / 'settings/compact.json').write_text('{"claudeCompactReserveTokens": 25000}')
        (self.engine / 'references').mkdir()
        self.write_offer(120000)
        self.private = base / 'private'
        (self.private / 'settings').mkdir(parents=True)
        self.write_policy(POLICY)

    def write_offer(self, tokens):
        (self.engine / 'references/handoff-offer.json').write_text(json.dumps({'handoffKiroContextTokens': tokens}))

    def write_policy(self, data):
        (self.private / 'settings/compaction-policy.json').write_text(json.dumps(data))

    def policy(self):
        return compact.load_policy([self.engine, self.private])

    def codex_text(self, text, window=None):
        (self.codex / 'config.toml').write_text(text)
        [(_, _, after)] = compact.prepare_codex(self.policy(), self.codex)
        return after['text']

    def test_policy_is_absent_without_a_provider(self):
        self.assertIsNone(compact.load_policy([self.engine]))

    def test_policy_derives_claude_window_from_the_reserve(self):
        self.assertEqual(self.policy()['claude_window'], 170000)

    def test_rejects_invalid_duplicate_or_incoherent_policies(self):
        bad = [
            {**POLICY, 'targetTokens': True},
            {**POLICY, 'targetTokens': 0},
            {**POLICY, 'codexWindowMode': 'fixed'},
            {**POLICY, 'extra': 1},
            {**POLICY, 'piContextWindows': {'openai-codex/gpt-6.2-sol': 145000}, 'alignPiWindows': []},
            {**POLICY, 'piContextWindows': {'openai-codex/gpt-6.2-sol': True}, 'alignPiWindows': []},
            {**POLICY, 'piContextWindows': {'nomodel': 500000}, 'alignPiWindows': []},
            {**POLICY, 'alignPiWindows': ['openai-codex/unknown']},
            {**POLICY, 'alignPiWindows': ['openai-codex/gpt-6.2-sol'] * 2},
            {**POLICY, 'kiroContextWindow': 145000},
            {**POLICY, 'kiroContextWindow': True},
            {**POLICY, 'kiroContextWindow': '1000000'},
        ]
        for data in bad:
            self.write_policy(data)
            with self.assertRaises(ValueError, msg=data):
                self.policy()
        (self.private / 'settings/compaction-policy.json').write_text('{')
        with self.assertRaises(ValueError):
            self.policy()
        self.write_policy(POLICY)
        (self.engine / 'settings/compaction-policy.json').write_text(json.dumps(POLICY))
        with self.assertRaises(ValueError):
            self.policy()

    def write_handoff(self, text):
        (self.private / 'instructions').mkdir(exist_ok=True)
        (self.private / 'instructions/global.md').write_text(text)

    def test_policy_must_cover_pi_models_named_by_handoff_and_review_tables(self):
        self.write_policy({**POLICY, 'piContextWindows': {**POLICY['piContextWindows'], 'anthropic/claude-sonnet-5-5': 1000000}})
        self.write_handoff('## Handoff models\n\n'
                           '| phase | claude | codex | kiro |\n| --- | --- | --- | --- |\n'
                           '| plan | opus/medium | gpt-6.2-sol/medium | claude-opus-5.5 |\n'
                           '| plan-complex | opus/medium | gpt-6.2-astra/medium | claude-opus-5.5 |\n'
                           '| implement | haiku/xhigh | gpt-6.2-sol/medium | auto |\n'
                           '| pr-bump-release | haiku/medium | gpt-6.1-terra/medium | auto |\n')
        (self.private / 'settings/review-models.json').write_text(json.dumps({
            'maxEffort': 'medium', 'models': {
                'anthropic': {'standard': 'claude-sonnet-5-5/medium', 'deep': 'claude-opus-5-5/medium'},
                'openai-codex': {'standard': 'gpt-6.2-sol/medium', 'deep': 'gpt-6.2-astra/medium'}}}))
        with self.assertRaises(ValueError) as caught:
            self.policy()
        self.assertEqual(str(caught.exception), f'{self.private / compact.POLICY_PATH}: piContextWindows misses models used in Pi: '
                         'anthropic/claude-haiku-* (Handoff models implement, pr-bump-release), '
                         'openai-codex/gpt-6.2-astra (Handoff models plan-complex; review-models openai-codex.deep)')
        self.write_policy({**POLICY, 'piContextWindows': {
            **POLICY['piContextWindows'], 'anthropic/claude-sonnet-5-5': 1000000,
            'anthropic/claude-haiku-5-5': 1000000, 'openai-codex/gpt-6.2-astra': 272000}})
        self.assertEqual(self.policy()['pi_windows']['openai-codex/gpt-6.2-astra'], 272000)

    def test_policy_coverage_rejects_malformed_handoff_tables(self):
        cases = {
            '## Handoff models\n\nno table here\n': 'needs a table with phase, claude and codex columns',
            '## Handoff models\n\n| phase | claude | kiro |\n| --- | --- | --- |\n| plan | opus/medium | x |\n':
                'needs a table with phase, claude and codex columns',
            '## Handoff models\n\n| phase | claude | codex |\n| plan | opus/medium | gpt-6.2-sol/medium |\n': 'needs a separator row',
            '## Handoff models\n\n| phase | claude | codex |\n| --- | --- | --- |\n| plan | gpt-6.2-sol/medium | gpt-6.2-sol/medium |\n':
                'is not a Claude tier',
            '## Handoff models\n\n| phase | claude | codex |\n| --- | --- | --- |\n| plan | opus/medium |\n': 'has 2 cells, expected 3',
        }
        for text, fragment in cases.items():
            self.write_handoff(text)
            with self.assertRaisesRegex(ValueError, fragment):
                self.policy()

    def test_handoff_claude_model_id_requires_that_exact_model(self):
        self.write_handoff('## Handoff models\n\n| phase | claude | codex |\n| --- | --- | --- |\n'
                           '| implement | claude-haiku-5-5/xhigh | auto |\n')
        with self.assertRaisesRegex(ValueError, r'anthropic/claude-haiku-5-5 \(Handoff models implement\)'):
            self.policy()

    def test_policy_requires_one_reserve_provider(self):
        with self.assertRaises(ValueError):
            compact.load_policy([self.private])

    def test_claude_without_env_gets_the_window_and_keeps_other_keys(self):
        (self.claude / 'settings.json').write_text('{"model": "opus"}')
        [(path, _, after)] = compact.compose_claude(self.policy(), self.claude)
        self.assertEqual(json.loads(after['text']), {'model': 'opus', 'env': {compact.CLAUDE_KEY: '170000'}})

    def test_claude_is_corrected_then_stable_and_missing_file_is_created(self):
        policy = self.policy()
        [(_, _, after)] = compact.compose_claude(policy, self.claude)
        self.assertEqual(after['mode'], 0o600)
        (self.claude / 'settings.json').write_text(json.dumps({'env': {compact.CLAUDE_KEY: 99999, 'X': '1'}}))
        [(_, _, after)] = compact.compose_claude(policy, self.claude)
        self.assertEqual(json.loads(after['text'])['env'], {compact.CLAUDE_KEY: '170000', 'X': '1'})
        (self.claude / 'settings.json').write_text(after['text'])
        self.assertEqual(compact.compose_claude(policy, self.claude), [])

    def test_claude_composes_on_a_pending_settings_change(self):
        path = self.claude / 'settings.json'
        path.write_text('{"a": 1}')
        before = {'text': path.read_text(), 'mode': 0o600}
        pending = (path, before, {'text': '{"a": 1, "permissions": {"allow": ["x"]}}', 'mode': 0o600})
        [(_, got_before, after)] = compact.compose_claude(self.policy(), self.claude, [pending])
        self.assertEqual(got_before, before)
        self.assertEqual(json.loads(after['text']), {'a': 1, 'permissions': {'allow': ['x']},
                                                     'env': {compact.CLAUDE_KEY: '170000'}})

    def test_claude_refuses_disabled_compaction_symlink_and_bad_containers(self):
        path = self.claude / 'settings.json'
        for text in ('{"env": {"DISABLE_COMPACT": "1"}}', '{"env": []}', '[]', '{'):
            path.write_text(text)
            with self.assertRaises(ValueError, msg=text):
                compact.compose_claude(self.policy(), self.claude)
        path.unlink()
        target = self.claude.parent / 'elsewhere.json'
        target.write_text('{}')
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            compact.compose_claude(self.policy(), self.claude)

    def test_codex_replaces_top_level_key_and_preserves_the_rest(self):
        original = 'model = "gpt"\nmodel_auto_compact_token_limit = 150000 # mine\n\n[tui]\nmodel_auto_compact_token_limit = 1\n'
        self.assertEqual(self.codex_text(original), original.replace('150000 # mine', '145000 # mine'))

    def test_codex_removes_only_the_top_level_window(self):
        original = ('model = "gpt"\nmodel_context_window = 872000\nmodel_auto_compact_token_limit = 1\n'
                    '[profiles.x]\nmodel_context_window = 123\n')
        self.assertEqual(self.codex_text(original),
                         'model = "gpt"\nmodel_auto_compact_token_limit = 145000\n[profiles.x]\nmodel_context_window = 123\n')

    def test_codex_inserts_key_before_first_table(self):
        self.assertTrue(self.codex_text('[tui]\nx = 1\n').startswith('model_auto_compact_token_limit = 145000\n[tui]'))

    def test_codex_up_to_date_has_no_change(self):
        (self.codex / 'config.toml').write_text('model_auto_compact_token_limit = 145000\n')
        self.assertEqual(compact.prepare_codex(self.policy(), self.codex), [])

    def test_codex_rejects_duplicate_key_and_refuses_symlink(self):
        (self.codex / 'config.toml').write_text('model_auto_compact_token_limit = 1\nmodel_auto_compact_token_limit = 2\n')
        with self.assertRaises(ValueError):
            compact.prepare_codex(self.policy(), self.codex)
        (self.codex / 'config.toml').unlink()
        target = self.codex.parent / 'elsewhere.toml'
        target.write_text('')
        (self.codex / 'config.toml').symlink_to(target)
        with self.assertRaises(ValueError):
            compact.prepare_codex(self.policy(), self.codex)

    def test_codex_ignores_key_text_inside_strings_and_arrays(self):
        original = ('a = [\n  [1, 2],\n]\nmodel_auto_compact_token_limit = 5\n'
                    'b = """\nmodel_auto_compact_token_limit = 7\n"""\n[tui]\nx = 1\n')
        self.assertEqual(self.codex_text(original), original.replace('= 5\n', '= 145000\n'))

    def test_codex_handles_indented_and_quoted_keys(self):
        for original in ('  model_auto_compact_token_limit = 5\n', '"model_auto_compact_token_limit" = 5\n'):
            self.assertIn('model_auto_compact_token_limit = 145000', self.codex_text(original))

    def test_codex_refuses_ambiguous_syntax(self):
        with self.assertRaises(Exception):
            self.codex_text('model_auto_compact_token_limit = 5 ; junk\n')
        with self.assertRaises(ValueError):
            self.codex_text('model_context_window = [\n  1,\n]\n')

    def test_codex_requires_tomllib(self):
        from unittest.mock import patch
        with patch.dict('sys.modules', {'tomllib': None}), self.assertRaises(ValueError):
            compact.prepare_codex(self.policy(), self.codex)

    def test_pi_sets_reserves_and_aligns_only_listed_windows(self):
        (self.pi / 'settings.json').write_text(json.dumps({
            'theme': 'dark',
            'compaction': {'enabled': False, 'keepRecentTokens': 7, 'modelOverrides': {
                'openai-codex/gpt-6.2-sol': {'reserveTokens': 1, 'note': 'x'}, 'other/m': {'reserveTokens': 9}}}}))
        (self.pi / 'models.json').write_text(json.dumps({'providers': {
            'openai-codex': {'baseUrl': 'u', 'modelOverrides': {'gpt-6.2-sol': {'contextWindow': 872000, 'name': 'n'}}},
            'mine': {'models': []}}}))
        changes = {path.name: json.loads(after['text']) for path, _, after in compact.prepare_pi(self.policy(), self.pi)}
        compaction = changes['settings.json']['compaction']
        self.assertEqual(changes['settings.json']['theme'], 'dark')
        self.assertTrue(compaction['enabled'])
        self.assertEqual(compaction['keepRecentTokens'], 7)
        self.assertEqual(compaction['modelOverrides'], {
            'openai-codex/gpt-6.2-sol': {'reserveTokens': 355000, 'note': 'x'},
            'openai-codex/gpt-6.1-terra': {'reserveTokens': 355000},
            'anthropic/claude-opus-5-5': {'reserveTokens': 855000},
            'other/m': {'reserveTokens': 9}})
        self.assertEqual(changes['models.json']['providers'], {
            'openai-codex': {'baseUrl': 'u', 'modelOverrides': {
                'gpt-6.2-sol': {'contextWindow': 500000, 'name': 'n'}, 'gpt-6.1-terra': {'contextWindow': 500000}}},
            'mine': {'models': []}})

    def test_pi_packages_share_one_settings_write_with_compaction(self):
        (self.pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine']}))
        (self.pi / 'settings.json').chmod(0o640)
        (self.pi / 'models.json').write_text(json.dumps({'providers': {'openai-codex': {'modelOverrides': {
            'gpt-6.2-sol': {'contextWindow': 500000}, 'gpt-6.1-terra': {'contextWindow': 500000}}}}}))
        changes = compact.prepare_pi(self.policy(), self.pi, ['npm:@example/quota'])
        self.assertEqual([path.name for path, _, _ in changes], ['settings.json'])
        path, _, after = changes[0]
        self.assertEqual(after['mode'], 0o640)
        data = json.loads(after['text'])
        self.assertEqual(data['packages'], ['npm:mine', 'npm:@example/quota'])
        self.assertEqual(data['compaction']['modelOverrides']['openai-codex/gpt-6.2-sol'], {'reserveTokens': 355000})
        path.write_text(after['text'])
        self.assertEqual(compact.prepare_pi(self.policy(), self.pi, ['npm:@example/quota']), [])

    def test_pi_is_idempotent_and_refuses_bad_files(self):
        policy = self.policy()
        for path, _, after in compact.prepare_pi(policy, self.pi):
            path.write_text(after['text'])
        self.assertEqual(compact.prepare_pi(policy, self.pi), [])
        (self.pi / 'models.json').write_text('{"providers": []}')
        with self.assertRaises(ValueError):
            compact.prepare_pi(policy, self.pi)
        (self.pi / 'models.json').write_text('{')
        with self.assertRaises(ValueError):
            compact.prepare_pi(policy, self.pi)

    def test_pi_without_aligned_models_leaves_models_json_alone(self):
        self.write_policy({**POLICY, 'alignPiWindows': []})
        self.assertEqual([path.name for path, _, _ in compact.prepare_pi(self.policy(), self.pi)], ['settings.json'])

    def test_kiro_is_untouched_without_a_kiro_window(self):
        (self.kiro / 'settings').mkdir()
        (self.kiro / 'settings/cli.json').write_text('{"compaction.autoCompactionThreshold": 80}')
        self.assertIsNone(self.policy()['kiro_threshold'])
        self.assertEqual(compact.prepare_kiro(self.policy(), self.kiro), [])

    def test_kiro_sets_threshold_and_keeps_sibling_keys(self):
        self.write_policy({**POLICY, 'kiroContextWindow': 1000000})
        (self.kiro / 'settings').mkdir()
        (self.kiro / 'settings/cli.json').write_text(json.dumps({
            'chat.defaultModel': 'claude-opus-5.5', 'compaction.autoCompactionThreshold': 80,
            'chat.disableAutoCompaction': True}))
        self.assertEqual(self.policy()['kiro_threshold'], Decimal('12.00'))
        [(path, _, after)] = compact.prepare_kiro(self.policy(), self.kiro)
        self.assertEqual(path, self.kiro / 'settings/cli.json')
        self.assertEqual(json.loads(after['text']), {
            'chat.defaultModel': 'claude-opus-5.5', 'compaction.autoCompactionThreshold': 12,
            'chat.disableAutoCompaction': False})

    def test_kiro_is_idempotent_creates_missing_file_and_refuses_bad_files(self):
        self.write_policy({**POLICY, 'kiroContextWindow': 1000000})
        policy = self.policy()
        [(path, before, after)] = compact.prepare_kiro(policy, self.kiro)
        self.assertIsNone(before)
        self.assertEqual(after['mode'], 0o600)
        path.parent.mkdir()
        path.write_text(after['text'])
        self.assertEqual(compact.prepare_kiro(policy, self.kiro), [])
        path.write_text('{')
        with self.assertRaises(ValueError):
            compact.prepare_kiro(policy, self.kiro)
        path.write_text('[]')
        with self.assertRaises(ValueError):
            compact.prepare_kiro(policy, self.kiro)
        path.unlink()
        path.symlink_to(self.kiro / 'elsewhere.json')
        with self.assertRaises(ValueError):
            compact.prepare_kiro(policy, self.kiro)

    def test_kiro_threshold_rounds_to_two_decimals_and_whole_numbers_stay_integers(self):
        self.write_policy({**POLICY, 'kiroContextWindow': 986000})
        self.assertEqual(self.policy()['kiro_threshold'], Decimal('12.17'))
        self.write_offer(100000)
        self.write_policy({**POLICY, 'targetTokens': 100000, 'kiroContextWindow': 400000,
                           'piContextWindows': {'a/b': 500000}, 'alignPiWindows': []})
        [(_, _, after)] = compact.prepare_kiro(self.policy(), self.kiro)
        self.assertEqual(after['text'].count('"compaction.autoCompactionThreshold": 25,'), 1)

    def test_kiro_threshold_outside_the_open_range_is_rejected(self):
        for tokens, window in ((120000, 10 ** 11), (145001, 145001)):
            self.write_offer(tokens)
            self.write_policy({**POLICY, 'kiroContextWindow': window})
            with self.assertRaisesRegex(ValueError, 'outside'):
                self.policy()

    def test_kiro_threshold_needs_one_valid_offer_source(self):
        self.write_policy({**POLICY, 'kiroContextWindow': 1000000})
        (self.engine / 'references/handoff-offer.json').unlink()
        with self.assertRaisesRegex(ValueError, 'Exactly one source must provide references/handoff-offer.json'):
            self.policy()
        self.write_offer(0)
        with self.assertRaisesRegex(ValueError, 'handoffKiroContextTokens'):
            self.policy()

    def test_main_check_and_apply_manage_kiro(self):
        self.write_policy({**POLICY, 'kiroContextWindow': 1000000})
        command = [sys.executable, str(ROOT / 'scripts/sync-compact-limit.py'), '--source', str(self.engine),
                   '--source', str(self.private), '--claude-home', str(self.claude), '--codex-home', str(self.codex),
                   '--kiro-home', str(self.kiro)]
        check = subprocess.run(command + ['--check'], capture_output=True, text=True)
        self.assertEqual(check.returncode, 1)
        self.assertIn('settings/cli.json', check.stdout)
        self.assertIn('compaction.autoCompactionThreshold 12 (% of 1000000, handoff at 120000)', check.stdout)
        subprocess.run(command + ['--apply'], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads((self.kiro / 'settings/cli.json').read_text()), {
            'compaction.autoCompactionThreshold': 12, 'chat.disableAutoCompaction': False})
        self.assertEqual(subprocess.run(command + ['--check'], capture_output=True, text=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
