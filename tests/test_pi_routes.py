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


BOOST = {
    'boostRoutes': {'anthropic': {
        'max': {'implement': ['anthropic/claude-sonnet-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']},
        'medium': {'implement': ['anthropic/claude-haiku-5-5:high', 'openai-codex/gpt-6.2-sol:medium']},
    }},
    'activeBoost': {'provider': 'anthropic', 'mode': 'max', 'until': '2027-01-03T16:00:00-08:00'},
}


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

    def test_boost_keys_leave_the_normal_routes_unchanged(self):
        root = self.source('a', json.dumps({**VALID, **BOOST}))
        self.assertEqual(pi_routes.load([root]), pi_routes.load([self.source('b', json.dumps(VALID))]))

    def test_active_boost_is_parsed_with_its_end_in_epoch_milliseconds(self):
        boost = pi_routes.load_boost([self.source('a', json.dumps({**VALID, **BOOST}))])
        self.assertEqual((boost['provider'], boost['mode'], boost['until']), ('anthropic', 'max', 1799020800000))
        self.assertEqual(boost['routes']['implement'][0],
                         {'provider': 'anthropic', 'id': 'claude-sonnet-5-6', 'effort': 'medium'})

    def test_active_mode_selects_its_own_routes(self):
        data = {**VALID, **BOOST, 'activeBoost': {**BOOST['activeBoost'], 'mode': 'medium'}}
        boost = pi_routes.load_boost([self.source('a', json.dumps(data))])
        self.assertEqual(boost['mode'], 'medium')
        self.assertEqual(boost['routes']['implement'][0],
                         {'provider': 'anthropic', 'id': 'claude-haiku-5-5', 'effort': 'high'})

    def test_no_active_boost_means_none(self):
        profiles_only = {**VALID, 'boostRoutes': BOOST['boostRoutes']}
        self.assertIsNone(pi_routes.load_boost([self.base / 'empty']))
        self.assertIsNone(pi_routes.load_boost([self.source('a', json.dumps(VALID))]))
        self.assertIsNone(pi_routes.load_boost([self.source('b', json.dumps(profiles_only))]))

    def test_expired_boost_stays_valid(self):
        data = {**VALID, **BOOST, 'activeBoost': {**BOOST['activeBoost'], 'until': '2000-01-01T00:00:00+00:00'}}
        self.assertEqual(pi_routes.load_boost([self.source('a', json.dumps(data))])['until'], 946684800000)

    def test_local_boost_replaces_the_released_one(self):
        root = self.source('a', json.dumps({**VALID, **BOOST}))
        local = {'boost': {'provider': 'anthropic', 'mode': 'medium', 'until': '2000-01-01T00:00:00+00:00'}}
        self.assertEqual(pi_routes.load_boost([root], local)['mode'], 'medium')
        self.assertIsNone(pi_routes.load_boost([root], {'boost': None}))

    def test_local_route_wins_over_the_active_boost(self):
        root = self.source('a', json.dumps({**VALID, **BOOST}))
        cells = ['anthropic/claude-opus-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']
        local = {'routes': {'implement': cells}}
        self.assertEqual(pi_routes.load([root], local)['implement'][0]['id'], 'claude-opus-5-6')
        # implement is the only boosted phase, so nothing is left to boost.
        self.assertIsNone(pi_routes.load_boost([root], local))

    def test_invalid_local_settings_fail_fast(self):
        root = self.source('a', json.dumps({**VALID, **BOOST}))
        cells = ['anthropic/claude-opus-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']
        for message, local in (
                ('not a routed phase', {'routes': {'diag': cells}}),
                ('another provider', {'routes': {'implement': [cells[0], cells[0]]}}),
                ('no boostRoutes profile', {'boost': {'provider': 'openai-codex', 'mode': 'max', 'until': '2027-01-01T00:00:00+00:00'}})):
            with self.subTest(message), self.assertRaisesRegex(ValueError, f'local settings.*{message}.*local-settings.py'):
                pi_routes.load([root], local)
        with self.assertRaisesRegex(ValueError, 'no source provides'):
            pi_routes.load([self.base / 'empty'], {'boost': None})

    def test_invalid_boosts_fail_fast(self):
        cell = BOOST['boostRoutes']['anthropic']['max']['implement']
        profiles = lambda value: {**VALID, 'boostRoutes': value}
        active = lambda **value: {**VALID, **BOOST, 'activeBoost': value}
        end = '2027-01-01T00:00:00+00:00'
        current = lambda **value: active(**{'provider': 'anthropic', 'mode': 'max', 'until': end, **value})
        bad = {
            'unknown boost provider': (profiles({'mistral': {'max': {'implement': cell}}}), 'unknown provider'),
            'former format': (profiles({'anthropic': {'implement': cell}}), "unknown mode 'implement'"),
            'unknown mode': (profiles({'anthropic': {'turbo': {'implement': cell}}}), "unknown mode 'turbo'"),
            'no modes': (profiles({'anthropic': {}}), 'must map modes'),
            'empty profile': (profiles({'anthropic': {'max': {}}}), 'must map phases'),
            'empty profiles': (profiles({}), 'boostRoutes'),
            'unrouted phase': (profiles({'anthropic': {'max': {'diag': cell}}}), 'not routed'),
            'preferred on another provider': (profiles({'openai-codex': {'max': {'implement': cell}}}), 'must prefer'),
            'missing profile': (current(provider='openai-codex'), 'no boostRoutes'),
            'mode the provider omits': ({**profiles({'anthropic': {'max': {'implement': cell}}}),
                                         'activeBoost': {'provider': 'anthropic', 'mode': 'medium', 'until': end}},
                                        "in mode 'medium'"),
            'non-string mode': (current(mode=1), 'no boostRoutes'),
            'active without mode': (active(provider='anthropic', until=end), 'activeBoost'),
            'active without profiles': ({**VALID, 'activeBoost': BOOST['activeBoost']}, 'no boostRoutes'),
            'no offset': (current(until='2027-01-03T16:00:00'), 'offset'),
            'unreadable date': (current(until='soon'), 'offset'),
            'non-string date': (current(until=1), 'offset'),
            'extra key': (current(note='x'), 'activeBoost'),
        }
        for name, (data, message) in bad.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                pi_routes.load([self.source(name.replace(' ', '-'), json.dumps(data))])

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

    def test_released_opus_and_astra_cells_above_medium_are_rejected(self):
        high = ['anthropic/claude-opus-5-6:high', 'openai-codex/gpt-6.2-sol:medium']
        astra = ['openai-codex/gpt-6.3-astra:xhigh', 'anthropic/claude-haiku-5-5:high']
        cases = {
            'route': {'routes': {'plan': high}},
            'inactive boost': {'routes': VALID['routes'],
                               'boostRoutes': {'openai-codex': {'max': {'plan': astra}}}},
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, 'must not exceed effort medium'):
                pi_routes.load([self.source(name.replace(' ', '-'), json.dumps(data))])

    def test_a_local_route_may_raise_the_effort(self):
        root = self.source('private', json.dumps(VALID))
        local = {'routes': {'plan': ['anthropic/claude-opus-5-6:high', 'openai-codex/gpt-6.2-sol:medium']}}
        self.assertEqual(pi_routes.load([root], local)['plan'][0]['effort'], 'high')

    def test_invalid_json_is_reported_with_its_path(self):
        with self.assertRaisesRegex(ValueError, 'invalid JSON'):
            pi_routes.load([self.source('broken', '{')])


if __name__ == '__main__':
    unittest.main()
