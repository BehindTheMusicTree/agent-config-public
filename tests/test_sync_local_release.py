import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sync_release', ROOT / 'scripts/sync-local-release.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class LocalReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='local release ')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        environment = patch.dict(os.environ, {
            'HOME': str(self.base / 'home'),
            'XDG_CONFIG_HOME': str(self.base / 'xdg'),
            'GIT_CONFIG_GLOBAL': str(self.base / 'gitconfig'),
            'GIT_CONFIG_NOSYSTEM': '1',
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        for directory in ('instructions', 'adapters', 'references'):
            shutil.copytree(ROOT / directory, self.repo / directory)
        (self.repo / 'settings').mkdir()
        (self.repo / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/graphify-fresh.sh', self.repo / 'scripts/graphify-fresh.sh')
        shutil.copy(ROOT / 'scripts/graphify-notice.txt', self.repo / 'scripts/graphify-notice.txt')
        shutil.copy(ROOT / 'scripts/kiro-handoff-hook.py', self.repo / 'scripts/kiro-handoff-hook.py')
        (self.repo / 'version.json').write_text(json.dumps({'version': '1.0.0'}))
        (self.repo / 'skills/example').mkdir(parents=True)
        (self.repo / 'skills/example/SKILL.md').write_text('# example\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'release')
        self.git('tag', 'v1.0.0')
        self.kiro = self.base / 'kiro'
        self.pi = self.base / 'pi'
        self.releases = self.base / 'releases'
        # The real graphify CLI is not required by these tests; fake-CLI tests set their own command.
        external = patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': 'missing-graphify-for-tests'})
        external.start()
        self.addCleanup(external.stop)

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True)

    def homes(self, **overrides):
        return {'kiro': self.kiro, 'pi': self.pi, **overrides}

    def execute(self, **overrides):
        return sync.synchronize(self.repo, 'v1.0.0', self.releases, homes=self.homes(**overrides))

    def commit_tag(self, message):
        self.git('add', '.')
        self.git('commit', '-qm', message)
        self.git('tag', '-f', 'v1.0.0')

    def second_home_fails(self):
        """Fail the second skill target: the first home is applied, the instructions never are."""
        real_apply = sync.skills.apply
        seen = []

        def apply(target, wanted, links):
            seen.append(target)
            if len(seen) == 2:
                raise RuntimeError('second home failed')
            real_apply(target, wanted, links)

        return patch.object(sync.skills, 'apply', side_effect=apply)

    def fake_graphify(self, status=0, version='0.9.129'):
        script = self.base / 'fake-graphify'
        script.write_text(
            '#!/bin/sh\n'
            f'[ "$1" = "--version" ] && {{ echo "graphify {version}"; exit 0; }}\n'
            f'[ {status} -eq 0 ] || {{ echo boom >&2; exit {status}; }}\n'
            'case "$3" in\n'
            '  kiro) dir=.kiro/skills/graphify ;;\n'
            '  pi) dir=.pi/agent/skills/graphify ;;\n'
            'esac\n'
            'mkdir -p "$HOME/$dir/references"\n'
            'printf "# graphify %s\\n" "$3" > "$HOME/$dir/SKILL.md"\n'
            'printf "ref %s\\n" "$3" > "$HOME/$dir/references/ref.md"\n')
        script.chmod(0o755)
        return script

    def test_installs_and_repeats_from_tag(self):
        source = self.execute()
        self.assertEqual((self.kiro / 'skills/example').resolve(), source / 'skills/example')
        self.assertEqual((self.pi / 'skills/example').resolve(), source / 'skills/example')
        self.assertIn(str(source), (self.pi / 'AGENTS.md').read_text())
        self.assertIn(str(source), (self.kiro / 'steering/AGENTS.md').read_text())
        # Snapshot immutability: running the installer, twice, must leave no generated files behind.
        self.assertEqual(list(source.rglob('*.pyc')), [])
        self.assertEqual(self.execute(), source)
        self.assertEqual(list(source.rglob('*.pyc')), [])

    def test_kiro_is_synchronized_checked_and_rolled_back(self):
        source = self.execute(pi=None)
        self.assertEqual((self.kiro / 'skills/example').resolve(), source / 'skills/example')
        self.assertIn(str(source), (self.kiro / 'steering/AGENTS.md').read_text())
        self.assertTrue((self.kiro / '.agent-config-instructions.json').is_file())
        hooks = json.loads((self.kiro / 'hooks/agent-config-handoff.json').read_text())
        self.assertIn(str(source / 'scripts/kiro-handoff-hook.py'), hooks['hooks'][0]['action']['command'])
        self.assertEqual(sync.kiro_drift({'default': source}, self.kiro), [])
        (self.kiro / 'steering/AGENTS.md').write_text('local edit')
        with self.assertRaisesRegex(ValueError, 'Locally modified'):
            sync.plan_sources({'public': self.repo}, homes=self.homes(pi=None))

    def test_failed_install_restores_kiro_skills_and_steering(self):
        with self.second_home_fails(), self.assertRaisesRegex(RuntimeError, 'second home failed'):
            self.execute()
        self.assertFalse((self.kiro / 'skills/example').exists())
        self.assertFalse((self.kiro / 'skills' / sync.skills.STATE).exists())
        self.assertFalse((self.kiro / 'steering/AGENTS.md').exists())
        self.assertFalse((self.pi / 'skills/example').exists())

    def test_kiro_drift_is_reported_and_shared_skill_directory_rejected(self):
        source = self.execute(pi=None)
        self.assertEqual(sync.kiro_drift({'default': source}, self.kiro), [])
        self.assertNotEqual(sync.kiro_drift({'default': source}, self.base / 'kiro-empty'), [])
        (self.kiro / 'hooks/agent-config-handoff.json').unlink()
        self.assertIn(self.kiro / 'hooks/agent-config-handoff.json', sync.kiro_drift({'default': source}, self.kiro))
        self.execute(pi=None)
        (self.kiro / 'skills/example').unlink()
        with self.assertRaisesRegex(ValueError, 'Managed link was modified or removed'):
            sync.kiro_drift({'default': source}, self.kiro)
        shared = self.base / 'shared'
        with self.assertRaisesRegex(ValueError, 'must be distinct'):
            self.execute(kiro=shared, pi=shared)

    def test_pi_is_synchronized_alongside_kiro_and_drift_is_reported(self):
        source = self.execute()
        self.assertEqual((self.pi / 'skills/example').resolve(), source / 'skills/example')
        entry = (self.pi / 'AGENTS.md').read_text()
        self.assertIn('## Pi integration', entry)
        self.assertIn(str(source), entry)
        self.assertFalse((self.pi / 'steering').exists())
        extension = self.pi / 'extensions' / sync.pi_extension.NAME
        self.assertEqual(extension.read_text().split('\n', 1)[0], sync.pi_extension.MARKER)
        self.assertIn(json.dumps(str(source / 'scripts/graphify-fresh.sh')), extension.read_text())
        self.assertIn("graphify query '<specific question>' --budget 800", extension.read_text())
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        extension.unlink()
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [extension])
        self.execute()
        self.assertNotEqual(sync.pi_drift({'public': source}, self.base / 'pi-empty'), [])
        (self.pi / 'AGENTS.md').write_text('local edit')
        with self.assertRaisesRegex(ValueError, 'Locally modified'):
            sync.pi_drift({'public': source}, self.pi)

    def test_external_skill_is_installed_for_each_agent_and_repeats(self):
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify())}):
            self.execute()
            self.assertEqual((self.kiro / 'skills/graphify/SKILL.md').read_text(), '# graphify kiro\n')
            self.assertEqual((self.pi / 'skills/graphify/references/ref.md').read_text(), 'ref pi\n')
            self.assertEqual(sync.external_skills.prepare(self.homes()), [])
            manifest = json.loads((self.kiro / 'skills/.agent-config-external.json').read_text())
            self.assertIn('SKILL.md', manifest['skills']['graphify']['files'])
            (self.kiro / 'skills/graphify/SKILL.md').write_text('local edit')
            with self.assertRaises(ValueError):
                sync.external_skills.prepare(self.homes())

    def test_kiro_graphify_steering_is_managed_with_the_skill(self):
        steering = self.kiro / 'steering/graphify.md'
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify())}):
            self.execute(pi=None)
            self.assertEqual(steering.read_text(), sync.external_skills.KIRO_STEERING_TEXT)
            self.assertIn('inclusion: always', steering.read_text())
            self.assertEqual(sync.external_skills.prepare({'kiro': self.kiro}), [])
            manifest = json.loads((self.kiro / 'skills/.agent-config-external.json').read_text())
            self.assertEqual(len(manifest['skills']['graphify']['kiro_steering_sha256']), 64)
            steering.unlink()
            self.assertEqual([path for path, _, _ in sync.external_skills.prepare({'kiro': self.kiro})], [steering])
            self.execute(pi=None)
            steering.write_text('local edit')
            with self.assertRaisesRegex(ValueError, 'Locally modified or unmanaged Kiro steering'):
                sync.external_skills.prepare({'kiro': self.kiro})

    def test_kiro_steering_text_change_is_rewritten_when_recorded_digest_matches(self):
        steering = self.kiro / 'steering/graphify.md'
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify())}):
            self.execute(pi=None)
            previous = sync.external_skills.digest(steering.read_text())
            steering.write_text('older managed text\n')
            manifest_path = self.kiro / 'skills/.agent-config-external.json'
            manifest = json.loads(manifest_path.read_text())
            manifest['skills']['graphify']['kiro_steering_sha256'] = sync.external_skills.digest('older managed text\n')
            manifest_path.write_text(json.dumps(manifest))
            self.assertNotEqual(previous, sync.external_skills.digest('older managed text\n'))
            self.assertIn(steering, [path for path, _, _ in sync.external_skills.prepare({'kiro': self.kiro})])
            self.execute(pi=None)
            self.assertEqual(steering.read_text(), sync.external_skills.KIRO_STEERING_TEXT)

    def test_missing_cli_writes_no_kiro_steering(self):
        sync.external_skills.prepare({'kiro': self.kiro}, warn=lambda message: None)
        self.assertFalse((self.kiro / 'steering/graphify.md').exists())

    def test_external_skill_failure_blocks_the_sync(self):
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify(7))}):
            with self.assertRaisesRegex(ValueError, 'install exited 7'):
                self.execute()
        self.assertFalse((self.kiro / 'skills/graphify').exists())

    def test_missing_external_cli_warns_and_skips(self):
        messages = []
        changes = sync.external_skills.prepare({'kiro': self.kiro}, warn=messages.append)
        self.assertEqual(changes, [])
        self.assertIn('skill=graphify agent=kiro', messages[0])

    def test_unpinned_cli_produces_no_skill_and_is_reported(self):
        messages = []
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify(version='0.9.100'))}):
            self.assertEqual(sync.external_skills.prepare({'kiro': self.kiro}, warn=messages.append), [])
            self.assertEqual(sync.external_skills.cli_gaps({'kiro': self.kiro}), [
                'graphify skill not synchronized for kiro: graphify CLI reports 0.9.100, pinned 0.9.129'])
        self.assertIn('pinned 0.9.129; skipped', messages[0])
        self.assertFalse((self.kiro / 'skills/graphify').exists())

    def test_missing_cli_is_reported_for_each_agent_with_a_home(self):
        self.assertEqual(sync.external_skills.cli_gaps({'kiro': self.kiro, 'pi': None}), [
            'graphify skill not synchronized for kiro: graphify CLI not found'])
        self.assertEqual(sync.external_skills.cli_gaps({'kiro': None, 'pi': None}), [])

    def test_install_cli_installs_the_pin_and_checks_it(self):
        fake = self.fake_graphify()
        calls = []
        real_run = subprocess.run

        def run(args, **kwargs):
            calls.append(args)
            if args[1:3] == ['tool', 'install']:
                return subprocess.CompletedProcess(args, 0, '', '')
            if args[1:3] == ['tool', 'dir']:
                return subprocess.CompletedProcess(args, 0, f'{self.base}\n', '')
            return real_run(args, **kwargs)

        def which(name):
            return '/usr/bin/uv' if name == 'uv' else str(fake)

        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': 'graphify'}), \
                patch.dict(os.environ, {'PATH': '/usr/bin:/bin'}), \
                patch.object(sync.external_skills.shutil, 'which', side_effect=which), \
                patch.object(sync.external_skills.subprocess, 'run', side_effect=run):
            sync.external_skills.install_cli()
            self.assertTrue(os.environ['PATH'].startswith(f'{self.base}{os.pathsep}'))
        self.assertEqual(calls[0], ['/usr/bin/uv', 'tool', 'install', '--force', 'graphifyy==0.9.129'])

    def test_install_cli_needs_uv(self):
        with patch.object(sync.external_skills.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(ValueError, 'uv is required to install graphifyy==0.9.129'):
                sync.external_skills.install_cli()

    def test_generator_disables_graphify_auto_refresh_and_home_redirects(self):
        with patch.dict(os.environ, {'PI_CODING_AGENT_DIR': '/real/pi'}):
            environment = sync.external_skills.cli_environment({'HOME': '/scratch'})
        self.assertEqual(environment['GRAPHIFY_NO_AUTO_REFRESH'], '1')
        self.assertEqual(environment['HOME'], '/scratch')
        self.assertNotIn('PI_CODING_AGENT_DIR', environment)

    def test_pi_required_packages_without_compaction(self):
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.commit_tag('pi packages')
        self.pi.mkdir()
        (self.pi / 'settings.json').write_text(json.dumps({'theme': 'dark', 'packages': ['npm:mine']}))
        source = self.execute(kiro=None)
        self.assertEqual(json.loads((self.pi / 'settings.json').read_text()),
                         {'theme': 'dark', 'packages': ['npm:mine', 'npm:@example/quota']})
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        (self.pi / 'settings.json').write_text(json.dumps({'theme': 'dark', 'packages': ['npm:mine']}))
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [self.pi / 'settings.json'])

    def test_local_settings_are_part_of_the_installed_state(self):
        (self.repo / 'settings/review-models.json').write_text(json.dumps({'maxEffort': 'medium', 'models': {
            'anthropic': {'standard': 'claude-sonnet-5-6/medium', 'deep': 'claude-opus-5-6/medium'}}}))
        self.commit_tag('matrix')
        source = self.execute()
        (source / 'settings/pi-routes.json').write_text(json.dumps({
            'routes': {'implement': ['anthropic/claude-haiku-5-5:high', 'openai-codex/gpt-6.2-sol:medium']},
            'boostRoutes': {'anthropic': {'max': {
                'implement': ['anthropic/claude-sonnet-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']}}}}))
        local = {'version': 1, 'boost': {'provider': 'anthropic', 'mode': 'max', 'until': '2999-01-01T00:00:00+00:00'}}
        sources = {'default': source}
        sync.synchronize_sources(sources, homes=self.homes(), local=local)
        self.assertEqual(sync.pi_drift(sources, self.pi, local=local), [])
        self.assertEqual(sync.kiro_drift(sources, self.kiro, local=local), [])
        self.assertNotEqual(sync.pi_drift(sources, self.pi), [])
        self.assertEqual(sync.kiro_drift(sources, self.kiro), [])
        sync.synchronize_sources(sources, homes=self.homes())
        self.assertEqual(sync.pi_drift(sources, self.pi), [])

    def test_failed_pi_install_restores_skills_and_instructions(self):
        with patch.object(sync.instructions, 'apply', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                self.execute()
        self.assertFalse((self.pi / 'skills/example').is_symlink())
        self.assertFalse((self.pi / 'skills' / sync.skills.STATE).exists())
        self.assertFalse((self.pi / 'AGENTS.md').exists())
        self.assertFalse((self.kiro / 'skills/example').is_symlink())

    def test_homes_are_validated_before_any_write(self):
        with self.assertRaisesRegex(ValueError, 'Unknown agent home: claude'):
            self.execute(claude=self.base / 'claude')
        with self.assertRaisesRegex(ValueError, 'Select at least one agent home'):
            self.execute(kiro=None, pi=None)
        with self.assertRaisesRegex(ValueError, 'must be distinct'):
            self.execute(kiro=self.base / 'shared', pi=self.base / 'shared/')
        self.assertFalse(self.kiro.exists())
        self.assertFalse(self.pi.exists())

    def test_pi_sync_signals_open_sessions_only_when_pi_files_change(self):
        token = self.pi / sync.pi_extension.RELOAD_TOKEN
        self.execute(kiro=None)
        first = token.read_text()
        self.execute(kiro=None)
        self.assertEqual(token.read_text(), first)
        (self.pi / 'extensions' / sync.pi_extension.NAME).unlink()
        self.execute(kiro=None)
        self.assertNotEqual(token.read_text(), first)

    def test_failed_pi_sync_does_not_signal_open_sessions(self):
        with patch.object(sync.instructions, 'apply', side_effect=RuntimeError('instructions failed')):
            with self.assertRaisesRegex(RuntimeError, 'instructions failed'):
                self.execute(kiro=None)
        self.assertFalse((self.pi / sync.pi_extension.RELOAD_TOKEN).exists())

    def test_unmanaged_pi_extension_is_never_overwritten(self):
        extension = self.pi / 'extensions' / sync.pi_extension.NAME
        extension.parent.mkdir(parents=True)
        extension.write_text('// mine\n')
        with self.assertRaisesRegex(ValueError, 'not managed by agent-config'):
            sync.pi_extension.prepare(self.pi, self.repo, [self.repo])
        self.assertEqual(extension.read_text(), '// mine\n')

    def test_handoff_extension_is_installed_checked_and_rolled_back(self):
        source = self.execute(kiro=None)
        handoff = self.pi / 'extensions' / sync.pi_extension.HANDOFF_NAME
        self.assertEqual(handoff.read_text().split('\n', 1)[0], sync.pi_extension.HANDOFF_MARKER)
        self.assertIn('const THRESHOLD = 77000;', handoff.read_text())
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        handoff.unlink()
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [handoff])
        self.execute(kiro=None)
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        failed = self.base / 'failed-pi'
        with patch.object(sync.instructions, 'apply', side_effect=RuntimeError('instructions failed')):
            with self.assertRaises(RuntimeError):
                self.execute(kiro=None, pi=failed)
        self.assertFalse((failed / 'extensions' / sync.pi_extension.HANDOFF_NAME).exists())
        self.assertFalse((failed / 'extensions' / sync.pi_extension.NAME).exists())

    def test_retired_managed_files_are_reported_then_removed(self):
        source = self.execute()
        extension = self.pi / 'extensions/agent-config-old.ts'
        extension.write_text('// Managed by agent-config: old thing. Do not edit.\nexport {}\n')
        hook = self.kiro / 'hooks/agent-config-old.json'
        hook.write_text(json.dumps({'hooks': [{'description': 'Managed by agent-config: old thing. Do not edit.'}]}))
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [extension])
        self.assertEqual(sync.kiro_drift({'default': source}, self.kiro), [hook])
        token = (self.pi / sync.pi_extension.RELOAD_TOKEN).read_text()
        self.execute()
        self.assertFalse(extension.exists())
        self.assertFalse(hook.exists())
        self.assertNotEqual((self.pi / sync.pi_extension.RELOAD_TOKEN).read_text(), token)
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        self.assertEqual(sync.kiro_drift({'default': source}, self.kiro), [])

    def test_a_failed_synchronization_restores_removed_files(self):
        self.execute()
        extension = self.pi / 'extensions/agent-config-old.ts'
        extension.write_text('// Managed by agent-config: old thing. Do not edit.\n')
        extension.chmod(0o640)
        write = sync.instructions.write_snapshot
        removed = []

        def fail_after_removal(path, value):
            if path == extension and value is None:
                removed.append(path)
                write(path, value)
            elif removed and path != extension:
                removed.clear()
                raise OSError('disk full')
            else:
                write(path, value)

        (self.kiro / 'hooks/agent-config-handoff.json').unlink()
        with patch.object(sync.instructions, 'write_snapshot', side_effect=fail_after_removal):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.execute()
        self.assertEqual(extension.read_text(), '// Managed by agent-config: old thing. Do not edit.\n')
        self.assertEqual(extension.stat().st_mode & 0o777, 0o640)

    def test_files_agent_config_did_not_install_are_left_in_place(self):
        source = self.execute()
        directory = self.pi / 'extensions'
        marked = '// Managed by agent-config: old thing. Do not edit.\n'
        (directory / 'agent-config-mine.ts').write_text('// mine\n')
        (directory / 'mine.ts').write_text(marked)
        (directory / 'agent-config-binary.ts').write_bytes(b'\xff\xfe')
        (self.base / 'elsewhere.ts').write_text(marked)
        (directory / 'agent-config-link.ts').symlink_to(self.base / 'elsewhere.ts')
        hooks = self.kiro / 'hooks'
        (hooks / 'agent-config-broken.json').write_text('{')
        (hooks / 'mine.json').write_text(json.dumps({'hooks': [{'description': 'Managed by agent-config: x. Do not edit.'}]}))
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        self.assertEqual(sync.kiro_drift({'default': source}, self.kiro), [])
        self.execute()
        for name in ('agent-config-mine.ts', 'mine.ts', 'agent-config-binary.ts', 'agent-config-link.ts'):
            self.assertTrue(os.path.lexists(directory / name), name)
        self.assertTrue((hooks / 'agent-config-broken.json').exists())

    def test_every_shipped_file_matches_the_retirement_pattern(self):
        self.execute()
        for path in (self.pi / 'extensions').iterdir():
            self.assertRegex(path.name, r'^agent-config-[a-z0-9-]+\.ts$')
            self.assertRegex(path.read_text().split('\n', 1)[0], sync.pi_extension.RETIRED_MARKER)
        self.assertRegex(sync.kiro_hooks.NAME, r'^agent-config-[a-z0-9-]+\.json$')
        self.assertRegex(sync.kiro_hooks.MARKER, sync.kiro_hooks.RETIRED_MARKER)

    def test_unmanaged_handoff_extension_is_never_overwritten(self):
        handoff = self.pi / 'extensions' / sync.pi_extension.HANDOFF_NAME
        handoff.parent.mkdir(parents=True)
        handoff.write_text('// mine\n')
        with self.assertRaisesRegex(ValueError, 'not managed by agent-config'):
            sync.pi_extension.prepare(self.pi, self.repo, [self.repo])
        self.assertEqual(handoff.read_text(), '// mine\n')

    def test_instruction_outputs_are_limited_to_their_agent(self):
        outputs = sync.instructions.render_sources({'public': self.repo}, 'pi')
        with self.assertRaisesRegex(ValueError, 'Unexpected kiro output'):
            sync.instructions.prepare(self.kiro, outputs, agent='kiro')

    def test_installs_global_ignore_and_reports_drift(self):
        sync.synchronize_sources({'public': self.repo}, homes=self.homes())
        ignore = self.base / 'xdg/git/ignore'
        self.assertEqual(ignore.read_text(), '.agent-tmp/\n')
        self.assertEqual(sync.plan_sources({'public': self.repo}, homes=self.homes())[1], [])
        ignore.write_text('personal-rule\n')
        changes = sync.plan_sources({'public': self.repo}, homes=self.homes())[1]
        self.assertEqual([change[0] for change in changes], [ignore])
        sync.synchronize_sources({'public': self.repo}, homes=self.homes())
        self.assertEqual(ignore.read_text(), 'personal-rule\n.agent-tmp/\n')

    def test_skill_failure_leaves_the_global_ignore_untouched(self):
        ignore = self.base / 'xdg/git/ignore'
        ignore.parent.mkdir(parents=True)
        ignore.write_text('personal-rule\n')
        with self.second_home_fails(), self.assertRaises(RuntimeError):
            self.execute()
        self.assertEqual(ignore.read_text(), 'personal-rule\n')

    POLICY = {'targetTokens': 145000,
              'piContextWindows': {'openai-codex/gpt-6.2-sol': 500000}, 'alignPiWindows': ['openai-codex/gpt-6.2-sol']}

    def add_policy(self, root):
        (root / 'settings').mkdir(exist_ok=True)
        (root / 'skills/ops').mkdir(parents=True, exist_ok=True)
        if root != self.repo:
            (root / 'skills/ops/SKILL.md').write_text('# ops\n')
            (root / 'instructions').mkdir(exist_ok=True)
            (root / 'instructions/global.md').write_text('Private instructions')
            (root / 'instructions/rules').mkdir(exist_ok=True)
            (root / 'instructions/rules/internal.md').write_text('Private rule')
            (root / 'instructions/scopes.json').write_text(json.dumps({
                'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working internally'}}))
        (root / 'settings/compaction-policy.json').write_text(json.dumps(self.POLICY))

    def test_without_a_policy_compaction_settings_are_left_alone(self):
        self.kiro.mkdir(parents=True)
        (self.kiro / 'settings').mkdir()
        (self.kiro / 'settings/cli.json').write_text('{"chat.disableAutoCompaction": true}')
        source = self.execute()
        self.assertEqual((self.kiro / 'settings/cli.json').read_text(), '{"chat.disableAutoCompaction": true}')
        self.assertEqual(sync.kiro_compaction_paths([source], self.kiro), [])
        self.assertEqual(sync.pi_settings_paths([source], self.pi), [])

    def test_applies_the_policy_for_pi_and_rolls_back(self):
        self.add_policy(self.repo)
        self.commit_tag('policy')
        with self.second_home_fails(), self.assertRaises(RuntimeError):
            self.execute()
        self.assertFalse((self.pi / 'settings.json').exists())
        self.assertFalse((self.pi / 'models.json').exists())

        source = self.execute()
        self.assertEqual(json.loads((self.pi / 'settings.json').read_text())['compaction']['modelOverrides'],
                         {'openai-codex/gpt-6.2-sol': {'reserveTokens': 355000}})
        self.assertEqual(json.loads((self.pi / 'models.json').read_text())['providers']['openai-codex']['modelOverrides'],
                         {'gpt-6.2-sol': {'contextWindow': 500000}})
        self.assertEqual(sync.pi_settings_paths([source], self.pi), [])
        (self.pi / 'settings.json').write_text('{}')
        self.assertEqual([path.name for path in sync.pi_settings_paths([source], self.pi)], ['settings.json'])
        self.execute()
        self.assertEqual(sync.pi_settings_paths([source], self.pi), [])

    def test_kiro_threshold_is_applied_checked_and_rolled_back(self):
        (self.repo / 'settings').mkdir(exist_ok=True)
        (self.repo / 'settings/compaction-policy.json').write_text(json.dumps({**self.POLICY, 'kiroContextWindow': 1000000}))
        self.commit_tag('policy')
        with patch.object(sync.instructions, 'apply', side_effect=RuntimeError('instructions failed')):
            with self.assertRaises(RuntimeError):
                self.execute(pi=None)
        self.assertFalse((self.kiro / 'settings/cli.json').exists())
        source = self.execute(pi=None)
        self.assertEqual(json.loads((self.kiro / 'settings/cli.json').read_text()), {
            'compaction.autoCompactionThreshold': 12, 'chat.disableAutoCompaction': False})
        self.assertEqual(sync.kiro_compaction_paths([source], self.kiro), [])
        self.assertEqual(sync.kiro_drift({'default': source}, self.kiro), [])
        (self.kiro / 'settings/cli.json').write_text('{}')
        self.assertIn(self.kiro / 'settings/cli.json', sync.kiro_drift({'default': source}, self.kiro))

    def test_multisource_rejects_two_policy_providers(self):
        private = self.base / 'private'
        private.mkdir()
        self.add_policy(private)
        self.add_policy(self.repo)
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            sync.plan_sources({'public': self.repo, 'private': private}, homes=self.homes())

    def test_hooks_come_from_exactly_one_source(self):
        private = self.base / 'private'
        (private / 'scripts').mkdir(parents=True)
        (private / 'scripts/graphify-fresh.sh').write_text('#!/bin/sh\n')
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            sync.hook_roots({'public': self.repo, 'private': private})
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            sync.hook_roots({'private': self.base / 'empty'})

    def test_failed_install_restores_both_agent_files_and_links(self):
        self.pi.mkdir()
        self.kiro.mkdir()
        (self.pi / 'AGENTS.md').write_text('original Pi')
        (self.kiro / 'steering').mkdir()
        (self.kiro / 'steering/AGENTS.md').write_text('original Kiro')
        with self.second_home_fails(), self.assertRaisesRegex(RuntimeError, 'second home failed'):
            self.execute()
        self.assertEqual((self.pi / 'AGENTS.md').read_text(), 'original Pi')
        self.assertEqual((self.kiro / 'steering/AGENTS.md').read_text(), 'original Kiro')
        self.assertFalse((self.kiro / 'skills/example').is_symlink())
        self.assertFalse((self.kiro / 'skills' / sync.skills.STATE).exists())

    def test_instruction_failure_restores_skills(self):
        with patch.object(sync.instructions, 'apply', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                self.execute()
        self.assertFalse((self.kiro / 'skills/example').is_symlink())
        self.assertFalse((self.pi / 'skills/example').is_symlink())
        self.assertFalse((self.kiro / 'skills' / sync.skills.STATE).exists())

    def test_multisource_preflight_checks_all_skills_and_instructions(self):
        private = self.base / 'private'
        (private / 'skills/ops').mkdir(parents=True)
        (private / 'skills/ops/SKILL.md').write_text('# private\n')
        (private / 'instructions/rules').mkdir(parents=True)
        (private / 'instructions/global.md').write_text('Private instructions')
        (private / 'instructions/rules/internal.md').write_text('Private rule')
        (private / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working internally'},
        }))
        targets, changes = sync.plan_sources({'public': self.repo, 'private': private}, homes=self.homes())
        self.assertEqual([sorted(desired) for _, desired, _ in targets], [['example', 'ops'], ['example', 'ops']])
        self.assertEqual([len(links) for _, _, links in targets], [2, 2])
        self.assertTrue(any('Private instructions' in after['text'] for _, _, after in changes if after))
        self.assertFalse(self.kiro.exists())
        self.assertFalse(self.pi.exists())

    def test_multisource_failure_rolls_back_both_homes(self):
        private = self.base / 'private'
        (private / 'skills/ops').mkdir(parents=True)
        (private / 'skills/ops/SKILL.md').write_text('# private\n')
        (private / 'instructions/rules').mkdir(parents=True)
        (private / 'instructions/global.md').write_text('Private instructions')
        (private / 'instructions/rules/internal.md').write_text('Private rule')
        (private / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working internally'},
        }))
        with self.second_home_fails(), self.assertRaisesRegex(RuntimeError, 'second home failed'):
            sync.synchronize_sources({'public': self.repo, 'private': private}, homes=self.homes())
        self.assertFalse((self.kiro / 'skills/ops').exists())
        self.assertFalse((self.pi / 'skills/ops').exists())
        self.assertFalse((self.pi / 'AGENTS.md').exists())
        self.assertFalse((self.kiro / 'steering/AGENTS.md').exists())

    def private_source(self):
        private = self.base / 'private'
        (private / 'skills/ops').mkdir(parents=True)
        (private / 'skills/ops/SKILL.md').write_text('# private\n')
        (private / 'settings').mkdir()
        (private / 'instructions/rules').mkdir(parents=True)
        (private / 'instructions/global.md').write_text('Private instructions')
        (private / 'instructions/rules/internal.md').write_text('Private rule')
        (private / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working internally'}}))
        return private

    def test_profile_migrates_paths_and_reloads_after_publishing_the_pair(self):
        remote = sync.load('runtime_profile_fixture', 'prepare-remote-release.py')
        public = self.releases / 'sources/public' / ('a' * 40)
        private = self.releases / 'sources/private' / ('b' * 40)
        next_private = private.with_name('c' * 40)
        shutil.copytree(self.repo, public, ignore=shutil.ignore_patterns('.git'))
        shutil.copytree(self.private_source(), private)
        shutil.copytree(private, next_private)
        (next_private / 'skills/ops/SKILL.md').write_text('# new private skill\n')
        first = {'public': public, 'private': private}
        second = {'public': public, 'private': next_private}
        roots = remote.runtime_roots(self.base)
        managed_skill = self.pi / 'skills/ops'
        drift = self.pi / 'extensions' / sync.pi_extension.NAME
        hook = self.kiro / 'hooks' / sync.kiro_hooks.NAME
        token = self.pi / sync.pi_extension.RELOAD_TOKEN

        # An earlier launcher can install the new snapshot without passing runtime roots.
        sync.synchronize_sources(first, homes=self.homes())
        self.assertEqual(os.readlink(managed_skill), str(private / 'skills/ops'))
        with patch.object(remote, 'prepare_profile', return_value=first) as prepare, \
                patch.object(remote, 'load_snapshot_sync', return_value=sync):
            with patch.object(remote, 'publish_runtime', side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(RuntimeError, 'runtime links could not be published.*interrupted'):
                    remote.synchronize_profile({}, self.releases, self.homes())
            self.assertTrue(managed_skill.is_symlink())
            self.assertFalse(managed_skill.exists())
            self.assertFalse(token.exists())
            with self.assertRaisesRegex(ValueError, 'Runtime links do not match'):
                remote.apply_local_settings(self.releases, self.homes(), lambda _: {'version': 1})
            self.assertFalse(remote.settings_path(self.releases).exists())

            real_notice = sync.pi_extension.publish_reload
            observed = []

            def notify(home):
                observed.append(managed_skill.resolve())
                real_notice(home)

            with patch.object(sync.pi_extension, 'publish_reload', side_effect=notify):
                self.assertEqual(remote.synchronize_profile({}, self.releases, self.homes()), first)
                self.assertEqual(observed, [private / 'skills/ops'])
                self.assertEqual(os.readlink(managed_skill), str(roots['private'] / 'skills/ops'))
                self.assertIn(str(roots['public'] / sync.pi_extension.SCRIPT), drift.read_text())
                self.assertIn(str(roots['public'] / sync.kiro_hooks.SCRIPT), hook.read_text())
                agents = (self.pi / 'AGENTS.md').read_text()
                self.assertIn(f"read `{roots['private'] / 'instructions/rules/internal.md'}`", agents)
                self.assertIn(f'Generated by agent-config from {private}', agents)
                def loaded_pair_is_active(entry):
                    return all(f'Generated by agent-config from {os.readlink(root)};' in entry for root in roots.values())

                loaded = [(home / name).read_text() for home, name in ((self.pi, 'AGENTS.md'), (self.kiro, 'steering/AGENTS.md'))]
                for entry in loaded:
                    self.assertTrue(loaded_pair_is_active(entry))
                    self.assertIn(f"readlink {shlex.quote(str(roots['public']))} {shlex.quote(str(roots['private']))}", entry)
                self.assertEqual(remote.check_profile({}, self.releases, self.homes(), require_cli=False), first)
                self.assertEqual(sync.kiro_drift(first, self.kiro, runtime_roots=roots), [])
                remote.apply_local_settings(self.releases, self.homes(), lambda _: {'version': 1})
                self.assertEqual(os.readlink(managed_skill), str(roots['private'] / 'skills/ops'))
                self.assertEqual(observed, [private / 'skills/ops'])

                prepare.return_value = second
                self.assertEqual(remote.synchronize_profile({}, self.releases, self.homes()), second)
                self.assertEqual(observed, [private / 'skills/ops', next_private / 'skills/ops'])
                self.assertEqual((managed_skill / 'SKILL.md').read_text(), '# new private skill\n')
                self.assertEqual(remote.synchronize_profile({}, self.releases, self.homes()), second)
                self.assertEqual(len(observed), 2)
                self.assertTrue(private.is_dir())
                for entry in loaded:
                    self.assertFalse(loaded_pair_is_active(entry))
                prepare.return_value = first
                remote.synchronize_profile({}, self.releases, self.homes())
                for entry in loaded:
                    self.assertTrue(loaded_pair_is_active(entry))

    def test_pi_packages_union_across_sources_and_drift_is_checked(self):
        private = self.private_source()
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota', 'npm:@example/other']}))
        (private / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota', 'npm:@hk/bars']}))
        self.pi.mkdir()
        (self.pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine']}))
        sources = {'public': self.repo, 'private': private}
        sync.synchronize_sources(sources, homes=self.homes(kiro=None))
        self.assertEqual(json.loads((self.pi / 'settings.json').read_text())['packages'], [
            'npm:mine', 'npm:@example/quota', 'npm:@example/other', 'npm:@hk/bars'])
        self.assertEqual(sync.pi_drift(sources, self.pi), [])
        sync.synchronize_sources(sources, homes=self.homes(kiro=None))
        self.assertEqual(sync.pi_drift(sources, self.pi), [])
        (self.pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine', 'npm:@example/other', 'npm:@hk/bars']}))
        self.assertEqual(sync.pi_drift(sources, self.pi), [self.pi / 'settings.json'])

    def test_pi_packages_failed_install_restores_the_settings(self):
        private = self.private_source()
        (private / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@hk/bars']}))
        self.pi.mkdir()
        (self.pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine']}))
        with patch.object(sync.instructions, 'apply', side_effect=RuntimeError('instructions failed')):
            with self.assertRaisesRegex(RuntimeError, 'instructions failed'):
                sync.synchronize_sources({'public': self.repo, 'private': private}, homes=self.homes(kiro=None))
        self.assertEqual(json.loads((self.pi / 'settings.json').read_text()), {'packages': ['npm:mine']})
        self.assertFalse((self.pi / 'AGENTS.md').exists())

    def test_pi_required_packages_keep_pins_filters_and_create_new_homes(self):
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.commit_tag('pi packages')
        source = self.execute(kiro=None)
        self.assertEqual(json.loads((self.pi / 'settings.json').read_text()), {'packages': ['npm:@example/quota']})
        for packages in (['npm:@example/quota@1.2.3'],
                         [{'source': 'npm:@example/quota', 'extensions': ['extensions/*.ts']}]):
            (self.pi / 'settings.json').write_text(json.dumps({'packages': packages}))
            self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
            self.execute(kiro=None)
            self.assertEqual(json.loads((self.pi / 'settings.json').read_text()), {'packages': packages})

    def test_pi_thinking_levels_are_installed_and_drift_is_checked(self):
        (self.repo / 'settings/pi-thinking-levels.json').write_text(json.dumps({'models': {'a/x': 'medium'}}))
        self.commit_tag('pi thinking levels')
        source = self.execute(kiro=None)
        path = self.pi / 'settings.json'
        self.assertEqual(json.loads(path.read_text())['modelThinkingLevels'], {'a/x': 'medium'})
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        path.write_text('{}')
        self.assertIn(path, sync.pi_drift({'public': source}, self.pi))

    def test_pi_enabled_models_are_installed_and_drift_is_checked(self):
        (self.repo / 'settings/pi-enabled-models.json').write_text(json.dumps({'models': ['a/x']}))
        self.commit_tag('pi enabled models')
        source = self.execute(kiro=None)
        path = self.pi / 'settings.json'
        self.assertEqual(json.loads(path.read_text())['enabledModels'], ['a/x'])
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        path.write_text('{}')
        self.assertIn(path, sync.pi_drift({'public': source}, self.pi))

    def test_pi_retry_is_installed_and_drift_is_checked(self):
        retry = {'maxRetries': 23, 'baseDelayMs': 2000, 'maxAgentDelayMs': 30000}
        (self.repo / 'settings/pi-retry.json').write_text(json.dumps(retry))
        self.commit_tag('pi retry')
        source = self.execute(kiro=None)
        path = self.pi / 'settings.json'
        self.assertEqual(json.loads(path.read_text())['retry'], retry)
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        path.write_text('{}')
        self.assertIn(path, sync.pi_drift({'public': source}, self.pi))

    def test_pi_required_packages_without_a_target_or_fragment_touch_nothing(self):
        self.pi.mkdir()
        (self.pi / 'settings.json').write_text('{"packages": 3}')
        source = self.execute(kiro=None)
        self.assertEqual((self.pi / 'settings.json').read_text(), '{"packages": 3}')
        self.assertEqual(sync.pi_drift({'public': source}, self.pi), [])
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.commit_tag('pi packages')
        self.execute(pi=None)
        self.assertFalse((self.base / 'unused-pi').exists())

    def test_pi_required_packages_reject_malformed_fragments_and_settings_before_writes(self):
        for content in ({'required': ['npm:pkg@1.0.0']}, {'required': ['git:github.com/x']},
                        {'required': ['npm:x'], 'extra': []}, {'required': ['npm:x', 'npm:x']},
                        {'required': 'npm:x'}):
            (self.repo / 'settings/pi-packages.json').write_text(json.dumps(content))
            with self.assertRaisesRegex(ValueError, 'pi-packages.json'):
                sync.pi_packages.load_required([self.repo])
        (self.repo / 'settings/pi-packages.json').write_text('{')
        with self.assertRaisesRegex(ValueError, 'invalid JSON'):
            sync.pi_packages.load_required([self.repo])
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.commit_tag('pi packages')
        self.pi.mkdir()
        for settings in ('{"packages": "npm:mine"}', '{"packages": [3]}'):
            (self.pi / 'settings.json').write_text(settings)
            with self.assertRaisesRegex(ValueError, 'packages'):
                self.execute(kiro=None)
            self.assertEqual((self.pi / 'settings.json').read_text(), settings)
        self.assertFalse((self.pi / 'skills').exists())

    def test_pi_reload_refusal_is_reported_as_installed_but_not_notified(self):
        self.pi.mkdir()
        (self.pi / sync.pi_extension.RELOAD_TOKEN).mkdir()
        with self.assertRaisesRegex(RuntimeError, 'installed, but open sessions were not notified'):
            sync.publish_pi_reload(self.pi, ['extensions/agent-config-reload.ts'])

    def test_success_message_does_not_ask_for_a_manual_pi_reload(self):
        output = io.StringIO()
        with patch.object(sync, 'synchronize', return_value=self.repo), \
                patch('sys.argv', ['sync-local-release.py', 'v1.0.0']), contextlib.redirect_stdout(output):
            self.assertEqual(sync.main(), 0)
        self.assertIn('restart Kiro', output.getvalue())
        self.assertNotIn('/reload', output.getvalue())


if __name__ == '__main__':
    unittest.main()
