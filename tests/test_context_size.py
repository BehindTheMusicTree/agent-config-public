import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('context_size', ROOT / 'scripts/context-size.py')
ctx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctx)


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows))


def assistant(model, inp, read, write_, **extra):
    return {'type': 'assistant', **extra, 'message': {'model': model, 'usage': {
        'input_tokens': inp, 'cache_read_input_tokens': read, 'cache_creation_input_tokens': write_}}}


class ContextSizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='context size ')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)

    def test_settings_are_valid(self):
        threshold, heavy = ctx.load_settings()
        self.assertEqual(threshold, 71000)
        self.assertIn('opus', heavy)
        self.assertIn('gpt-6.2-astra', heavy)

    def test_claude_uses_last_main_chain_usage(self):
        write(self.home / '.claude/projects/-a-b/sid.jsonl', [
            assistant('claude-opus-5-5', 2, 1000, 500),
            assistant('claude-haiku-5-5', 9, 9, 9, isSidechain=True),
            assistant('<synthetic>', 0, 0, 0),
            {'type': 'user'},
            assistant('claude-opus-5-5', 4, 70000, 1200),
        ])
        tokens, model = ctx.measure('claude', {'CLAUDE_CODE_SESSION_ID': 'sid'}, self.home)
        self.assertEqual((tokens, model), (71204, 'claude-opus-5-5'))

    def test_codex_uses_last_token_count_and_turn_model(self):
        count = lambda n: {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'last_token_usage': {'input_tokens': n}}}}
        write(self.home / '.codex/sessions/2026/12/04/rollout-x-tid.jsonl', [
            {'type': 'turn_context', 'payload': {'model': 'gpt-6.1-terra'}}, count(10),
            {'type': 'turn_context', 'payload': {'model': 'gpt-6.2-astra'}}, count(33000),
            {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': None}},
        ])
        self.assertEqual(ctx.measure('codex', {'CODEX_THREAD_ID': 'tid'}, self.home), (33000, 'gpt-6.2-astra'))

    def test_missing_session_fails(self):
        with self.assertRaises(ValueError):
            ctx.measure('claude', {}, self.home)
        with self.assertRaises(ValueError):
            ctx.measure('claude', {'CLAUDE_CODE_SESSION_ID': 'nope'}, self.home)
        with self.assertRaises(ValueError):
            ctx.measure('codex', {'CODEX_THREAD_ID': 'nope'}, self.home)

    def test_decision(self):
        heavy = ['opus', 'gpt-6.2-astra']
        self.assertEqual(ctx.decide(71000, 'claude-sonnet-5-5', 71000, heavy), 'offer_handoff')
        self.assertEqual(ctx.decide(90000, 'claude-opus-5-5', 71000, heavy), 'offer_handoff')
        self.assertEqual(ctx.decide(30000, 'claude-opus-5-5', 71000, heavy), 'offer_model_switch')
        self.assertEqual(ctx.decide(30000, 'gpt-6.2-astra', 71000, heavy), 'offer_model_switch')
        self.assertEqual(ctx.decide(30000, 'claude-sonnet-5-5', 71000, heavy), 'none')

    def test_invalid_settings_are_rejected(self):
        for body in ('{"handoffOfferContextTokens": true, "heavyModels": ["opus"]}',
                     '{"handoffOfferContextTokens": 0, "heavyModels": ["opus"]}',
                     '{"handoffOfferContextTokens": 1, "heavyModels": []}',
                     '{"handoffOfferContextTokens": 1}', '{not json'):
            with self.subTest(body=body):
                (self.home / 'references').mkdir(exist_ok=True)
                (self.home / 'references/handoff-offer.json').write_text(body)
                with self.assertRaises(ValueError):
                    ctx.load_settings(self.home)
        with self.assertRaises(ValueError):
            ctx.load_settings(self.home / 'missing')

    def test_newest_transcript_wins_and_bad_lines_are_skipped(self):
        old = self.home / '.claude/projects/-a/sid.jsonl'
        new = self.home / '.claude/projects/-b/sid.jsonl'
        write(old, [assistant('claude-opus-5-5', 1, 1, 1)])
        write(new, [assistant('claude-sonnet-5-5', 5, 0, None)])
        new.write_text('not json\n' + new.read_text())
        os.utime(old, (1, 1))
        self.assertEqual(ctx.measure('claude', {'CLAUDE_CODE_SESSION_ID': 'sid'}, self.home), (5, 'claude-sonnet-5-5'))

    def test_transcript_without_usage_reports_no_tokens(self):
        write(self.home / '.claude/projects/-a/sid.jsonl', [{'type': 'user'}])
        write(self.home / '.codex/sessions/2026/12/04/rollout-x-tid.jsonl', [{'type': 'turn_context', 'payload': {'model': 'm'}}])
        self.assertEqual(ctx.measure('claude', {'CLAUDE_CODE_SESSION_ID': 'sid'}, self.home), (None, None))
        self.assertEqual(ctx.measure('codex', {'CODEX_THREAD_ID': 'tid'}, self.home), (None, 'm'))


if __name__ == '__main__':
    unittest.main()
