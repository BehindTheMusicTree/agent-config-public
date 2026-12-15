import importlib.util
import io
import json
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hooks = load('kiro_hooks', 'sync-kiro-hooks.py')
handoff = load('kiro_handoff_hook', 'kiro-handoff-hook.py')


class SyncKiroHooksTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='kiro hooks ')
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / 'kiro'
        self.home.mkdir()
        self.path = self.home / 'hooks' / hooks.NAME

    def test_renders_precompact_and_stop_hooks_running_the_source_script(self):
        [(path, before, after)] = hooks.prepare(self.home)
        self.assertEqual((path, before, after['mode']), (self.path, None, 0o644))
        data = json.loads(after['text'])
        self.assertEqual(data['version'], 'v1')
        command = shlex.quote(str(ROOT / hooks.SCRIPT))
        self.assertEqual([(h['trigger'], h.get('matcher'), h['action']) for h in data['hooks']], [
            ('PreCompact', '^auto$', {'type': 'command', 'command': f'{command} precompact'}),
            ('Stop', None, {'type': 'command', 'command': f'{command} stop'}),
        ])
        self.assertTrue(all(h['description'] == hooks.MARKER for h in data['hooks']))

    def test_is_idempotent_updates_managed_files_and_refuses_foreign_ones(self):
        [(_, _, after)] = hooks.prepare(self.home)
        self.path.parent.mkdir()
        self.path.write_text(after['text'])
        self.assertEqual(hooks.prepare(self.home), [])
        stale = json.loads(after['text'])
        stale['hooks'][0]['timeout'] = 99
        self.path.write_text(json.dumps(stale))
        self.assertEqual(len(hooks.prepare(self.home)), 1)
        for foreign in ('{', '{"version": "v1", "hooks": []}',
                        '{"version": "v1", "hooks": [{"name": "mine", "trigger": "Stop"}]}'):
            self.path.write_text(foreign)
            with self.assertRaisesRegex(ValueError, 'not managed'):
                hooks.prepare(self.home)
        self.path.unlink()
        self.path.symlink_to(self.home / 'elsewhere.json')
        with self.assertRaisesRegex(ValueError, 'symlinked'):
            hooks.prepare(self.home)

    def test_main_check_and_apply(self):
        command = [sys.executable, str(ROOT / 'scripts/sync-kiro-hooks.py'), '--kiro-home', str(self.home)]
        self.assertEqual(subprocess.run(command + ['--check'], capture_output=True, text=True).returncode, 1)
        subprocess.run(command + ['--apply'], capture_output=True, text=True, check=True)
        self.assertTrue(hooks.is_managed(self.path.read_text()))
        self.assertEqual(subprocess.run(command + ['--check'], capture_output=True, text=True).returncode, 0)


class KiroHandoffHookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='kiro handoff ')
        self.addCleanup(tmp.cleanup)
        patcher = patch.object(handoff, 'STATE', Path(tmp.name) / 'state')
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_hook(self, event, payload):
        stream = io.StringIO(payload if isinstance(payload, str) else json.dumps(payload))
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdout', out), patch('sys.stderr', err):
            code = handoff.main(['kiro-handoff-hook.py', event], stream)
        return code, out.getvalue(), err.getvalue()

    def test_auto_compaction_stays_cancelled_until_the_handoff_then_runs(self):
        event = {'session_id': 'sess_1', 'hook_event_name': 'PreCompact', 'reason': 'auto'}
        cancel = handoff.CANCEL + '\n'
        self.assertEqual(self.run_hook('stop', {'session_id': 'sess_1'}), (0, '', ''))
        for _ in range(handoff.MAX_CANCELS):
            self.assertEqual(self.run_hook('precompact', event), (2, '', cancel))
        self.assertEqual(self.run_hook('precompact', event), (0, '', ''))
        code, out, err = self.run_hook('stop', {'session_id': 'sess_1'})
        self.assertEqual((code, json.loads(out), err), (0, {'decision': 'block', 'reason': handoff.REASON}, ''))
        self.assertEqual(self.run_hook('stop', {'session_id': 'sess_1'}), (0, '', ''))
        self.assertEqual(self.run_hook('precompact', event), (0, '', ''))
        self.assertEqual(self.run_hook('precompact', {**event, 'session_id': 'sess_2'}), (2, '', cancel))

    def test_a_pending_marker_from_the_previous_version_counts_as_one_cancel(self):
        handoff.STATE.mkdir()
        (handoff.STATE / 'sess_1.pending').touch()
        event = {'session_id': 'sess_1'}
        self.assertEqual(self.run_hook('precompact', event)[0], 2)
        self.assertEqual(self.run_hook('precompact', event)[0], 2)
        self.assertEqual(self.run_hook('precompact', event)[0], 0)

    def test_an_unreadable_marker_stops_cancelling(self):
        handoff.STATE.mkdir()
        for content in ('garbage', '²'):
            (handoff.STATE / 'sess_1.pending').write_text(content)
            self.assertEqual(self.run_hook('precompact', {'session_id': 'sess_1'}), (0, '', ''))

    def test_invalid_input_and_internal_errors_never_block(self):
        for payload in ('not json', '[]', {'session_id': '../escape'}, {'session_id': 3}, {}):
            self.assertEqual(self.run_hook('precompact', payload), (0, '', ''))
            self.assertEqual(self.run_hook('stop', payload), (0, '', ''))
        with patch.object(handoff, 'precompact', side_effect=RuntimeError('boom')):
            self.assertEqual(self.run_hook('precompact', {'session_id': 'sess_1'})[:2], (0, ''))

    def test_stale_markers_are_pruned(self):
        handoff.STATE.mkdir()
        old = handoff.STATE / 'sess_old.done'
        old.touch()
        with patch.object(handoff.time, 'time', return_value=old.stat().st_mtime + handoff.MAX_AGE + 1):
            self.assertEqual(self.run_hook('precompact', {'session_id': 'sess_new'}), (2, '', handoff.CANCEL + '\n'))
        self.assertFalse(old.exists())


if __name__ == '__main__':
    unittest.main()
