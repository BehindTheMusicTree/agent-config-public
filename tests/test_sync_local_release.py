import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cli_traps import retired_client_traps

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
        for directory in ('instructions', 'adapters', 'settings', 'references'):
            shutil.copytree(ROOT / directory, self.repo / directory)
        (self.repo / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/graphify-fresh.sh', self.repo / 'scripts/graphify-fresh.sh')
        shutil.copy(ROOT / 'scripts/graphify-notice.txt', self.repo / 'scripts/graphify-notice.txt')
        shutil.copy(ROOT / 'scripts/kiro-handoff-hook.py', self.repo / 'scripts/kiro-handoff-hook.py')
        (self.repo / '.claude-plugin').mkdir()
        (self.repo / '.claude-plugin/plugin.json').write_text(json.dumps({'version': '1.0.0'}))
        (self.repo / 'skills/example').mkdir(parents=True)
        (self.repo / 'skills/example/SKILL.md').write_text('# example\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'release')
        self.git('tag', 'v1.0.0')
        self.claude = self.base / 'claude'
        self.codex = self.base / 'codex'
        self.releases = self.base / 'releases'
        plugin = patch.object(sync.plugins, 'install')
        self.plugin = plugin.start()
        self.addCleanup(plugin.stop)
        # The real graphify CLI is not required by these tests; fake-CLI tests set their own command.
        external = patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': 'missing-graphify-for-tests'})
        external.start()
        self.addCleanup(external.stop)

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True)

    def execute(self):
        return sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex)

    def test_installs_and_repeats_from_tag(self):
        calls = self.enterContext(retired_client_traps())
        source = self.execute()
        self.assertEqual((self.codex / 'skills/example').resolve(), source / 'skills/example')
        self.assertIn(str(source), (self.codex / 'AGENTS.md').read_text())
        self.assertTrue((self.claude / 'CLAUDE.md').is_file())
        # Snapshot immutability: running the installer, twice, must leave no generated files behind.
        self.assertEqual(list(source.rglob('*.pyc')), [])
        self.assertEqual(self.execute(), source)
        self.assertEqual(list(source.rglob('*.pyc')), [])
        self.assertEqual(calls(), [])

    def test_kiro_is_synchronized_checked_and_rolled_back(self):
        kiro = self.base / 'kiro'
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
        self.assertEqual((kiro / 'skills/example').resolve(), source / 'skills/example')
        self.assertIn(str(source), (kiro / 'steering/AGENTS.md').read_text())
        self.assertTrue((kiro / '.agent-config-instructions.json').is_file())
        hooks = json.loads((kiro / 'hooks/agent-config-handoff.json').read_text())
        self.assertIn(str(source / 'scripts/kiro-handoff-hook.py'), hooks['hooks'][0]['action']['command'])
        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources'):
            sync.synchronize_sources({'public': self.repo}, self.claude, self.codex, self.base / 'marketplaces',
                                     kiro_home=self.base / 'kiro-multi')
        self.assertTrue((self.base / 'kiro-multi/skills/example').is_symlink())
        self.assertEqual(sync.plan_sources({'public': self.repo}, self.claude, self.codex,
                                           kiro_home=self.base / 'kiro-multi')[2], [])
        (self.base / 'kiro-multi/steering/AGENTS.md').write_text('local edit')
        with self.assertRaises(ValueError):
            sync.plan_sources({'public': self.repo}, self.claude, self.codex, kiro_home=self.base / 'kiro-multi')

    def test_failed_install_restores_kiro_skills_and_steering(self):
        kiro = self.base / 'kiro'
        self.plugin.side_effect = RuntimeError('plugin failed')
        with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
        self.assertFalse((kiro / 'skills/example').exists())
        self.assertFalse((kiro / 'steering/AGENTS.md').exists())
        self.assertFalse((self.codex / 'skills/example').exists())

    def test_kiro_drift_is_reported_and_shared_skill_directory_rejected(self):
        kiro = self.base / 'kiro'
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
        self.assertEqual(sync.kiro_drift_source(source, kiro), [])
        self.assertNotEqual(sync.kiro_drift_source(source, self.base / 'kiro-empty'), [])
        (kiro / 'hooks/agent-config-handoff.json').unlink()
        self.assertEqual(sync.kiro_drift_source(source, kiro), [kiro / 'hooks/agent-config-handoff.json'])
        sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
        (kiro / 'skills/example').unlink()
        with self.assertRaisesRegex(ValueError, 'Managed link was modified or removed'):
            sync.kiro_drift_source(source, kiro)
        self.assertNotEqual(sync.kiro_drift({'public': self.repo}, self.base / 'kiro-empty'), [])
        with self.assertRaisesRegex(ValueError, 'must be distinct'):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=self.codex)

    def test_pi_is_synchronized_alongside_kiro_and_drift_is_reported(self):
        kiro, pi = self.base / 'kiro', self.base / 'pi'
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro, pi_home=pi)
        self.assertEqual((pi / 'skills/example').resolve(), source / 'skills/example')
        self.assertEqual((kiro / 'skills/example').resolve(), source / 'skills/example')
        entry = (pi / 'AGENTS.md').read_text()
        self.assertIn('## Pi integration', entry)
        self.assertIn(str(source), entry)
        self.assertFalse((pi / 'steering').exists())
        extension = pi / 'extensions' / sync.pi_extension.NAME
        self.assertEqual(extension.read_text().split('\n', 1)[0], sync.pi_extension.MARKER)
        self.assertIn(json.dumps(str(source / 'scripts/graphify-fresh.sh')), extension.read_text())
        self.assertIn("graphify query '<specific question>' --budget 800", extension.read_text())
        self.assertEqual(sync.pi_drift_source(source, pi), [])
        extension.unlink()
        self.assertEqual(sync.pi_drift_source(source, pi), [extension])
        sync.instructions.apply(sync.pi_extension.prepare(pi, source))
        self.assertNotEqual(sync.pi_drift_source(source, self.base / 'pi-empty'), [])
        self.assertNotEqual(sync.pi_drift({'public': self.repo}, self.base / 'pi-empty'), [])
        (pi / 'AGENTS.md').write_text('local edit')
        with self.assertRaises(ValueError):
            sync.pi_drift_source(source, pi)

    def fake_graphify(self, status=0, version='0.9.129'):
        script = self.base / 'fake-graphify'
        script.write_text(
            '#!/bin/sh\n'
            f'[ "$1" = "--version" ] && {{ echo "graphify {version}"; exit 0; }}\n'
            f'[ {status} -eq 0 ] || {{ echo boom >&2; exit {status}; }}\n'
            'case "$3" in\n'
            '  claude) dir=.claude/skills/graphify ;;\n'
            '  codex) dir=.codex/skills/graphify ;;\n'
            '  kiro) dir=.kiro/skills/graphify ;;\n'
            '  pi) dir=.pi/agent/skills/graphify ;;\n'
            'esac\n'
            'mkdir -p "$HOME/$dir/references"\n'
            'printf "# graphify %s\\n" "$3" > "$HOME/$dir/SKILL.md"\n'
            'printf "ref %s\\n" "$3" > "$HOME/$dir/references/ref.md"\n')
        script.chmod(0o755)
        return script

    def test_external_skill_is_installed_for_each_agent_and_repeats(self):
        kiro, pi = self.base / 'kiro', self.base / 'pi'
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify())}):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro, pi_home=pi)
            self.assertEqual((kiro / 'skills/graphify/SKILL.md').read_text(), '# graphify kiro\n')
            self.assertEqual((pi / 'skills/graphify/references/ref.md').read_text(), 'ref pi\n')
            self.assertEqual((self.codex / 'skills/graphify/SKILL.md').read_text(), '# graphify codex\n')
            self.assertEqual(sync.external_paths(kiro, 'kiro'), [])
            manifest = json.loads((kiro / 'skills/.agent-config-external.json').read_text())
            self.assertIn('SKILL.md', manifest['skills']['graphify']['files'])
            (kiro / 'skills/graphify/SKILL.md').write_text('local edit')
            with self.assertRaises(ValueError):
                sync.external_changes(self.claude, self.codex, kiro, pi)

    def test_kiro_graphify_steering_is_managed_with_the_skill(self):
        kiro = self.base / 'kiro'
        steering = kiro / 'steering/graphify.md'
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify())}):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
            self.assertEqual(steering.read_text(), sync.external_skills.KIRO_STEERING_TEXT)
            self.assertIn('inclusion: always', steering.read_text())
            self.assertEqual(sync.external_paths(kiro, 'kiro'), [])
            manifest = json.loads((kiro / 'skills/.agent-config-external.json').read_text())
            self.assertEqual(len(manifest['skills']['graphify']['kiro_steering_sha256']), 64)
            self.assertFalse((self.claude / 'steering').exists())
            steering.unlink()
            self.assertEqual(sync.external_paths(kiro, 'kiro'), [steering])
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
            steering.write_text('local edit')
            with self.assertRaisesRegex(ValueError, 'Locally modified or unmanaged Kiro steering'):
                sync.external_changes(self.claude, self.codex, kiro, None)

    def test_kiro_steering_text_change_is_rewritten_when_recorded_digest_matches(self):
        kiro = self.base / 'kiro'
        steering = kiro / 'steering/graphify.md'
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify())}):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
            previous = sync.external_skills.digest(steering.read_text())
            steering.write_text('older managed text\n')
            manifest_path = kiro / 'skills/.agent-config-external.json'
            manifest = json.loads(manifest_path.read_text())
            manifest['skills']['graphify']['kiro_steering_sha256'] = sync.external_skills.digest('older managed text\n')
            manifest_path.write_text(json.dumps(manifest))
            self.assertNotEqual(previous, sync.external_skills.digest('older managed text\n'))
            self.assertIn(steering, sync.external_paths(kiro, 'kiro'))
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
            self.assertEqual(steering.read_text(), sync.external_skills.KIRO_STEERING_TEXT)

    def test_missing_cli_writes_no_kiro_steering(self):
        kiro = self.base / 'kiro'
        sync.external_skills.prepare({'kiro': kiro}, warn=lambda message: None)
        self.assertFalse((kiro / 'steering/graphify.md').exists())

    def test_external_skill_failure_blocks_the_sync(self):
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify(7))}):
            with self.assertRaisesRegex(ValueError, 'install exited 7'):
                sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=self.base / 'kiro')
        self.assertFalse((self.base / 'kiro/skills/graphify').exists())

    def test_missing_external_cli_warns_and_skips(self):
        messages = []
        changes = sync.external_skills.prepare({'kiro': self.base / 'kiro'}, warn=messages.append)
        self.assertEqual(changes, [])
        self.assertIn('skill=graphify agent=kiro', messages[0])

    def test_unpinned_cli_produces_no_skill_and_is_reported(self):
        kiro = self.base / 'kiro'
        messages = []
        with patch.dict(sync.external_skills.PROVIDERS['graphify'], {'command': str(self.fake_graphify(version='0.9.100'))}):
            self.assertEqual(sync.external_skills.prepare({'kiro': kiro}, warn=messages.append), [])
            self.assertEqual(sync.external_skills.cli_gaps({'kiro': kiro}), [
                'graphify skill not synchronized for kiro: graphify CLI reports 0.9.100, pinned 0.9.129'])
        self.assertIn('pinned 0.9.129; skipped', messages[0])
        self.assertFalse((kiro / 'skills/graphify').exists())

    def test_missing_cli_is_reported_for_each_agent_with_a_home(self):
        self.assertEqual(sync.external_skills.cli_gaps({'claude': self.claude, 'kiro': None, 'pi': self.base / 'pi'}), [
            'graphify skill not synchronized for claude, pi: graphify CLI not found'])
        self.assertEqual(sync.external_skills.cli_gaps({'kiro': None}), [])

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
        with patch.dict(os.environ, {'CODEX_HOME': '/real/codex'}):
            environment = sync.external_skills.cli_environment({'HOME': '/scratch'})
        self.assertEqual(environment['GRAPHIFY_NO_AUTO_REFRESH'], '1')
        self.assertEqual(environment['HOME'], '/scratch')
        self.assertNotIn('CODEX_HOME', environment)

    def test_pi_required_packages_without_compaction(self):
        pi = self.base / 'pi'
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.git('add', '.')
        self.git('commit', '-qm', 'pi packages')
        self.git('tag', '-f', 'v1.0.0')
        pi.mkdir()
        (pi / 'settings.json').write_text(json.dumps({'theme': 'dark', 'packages': ['npm:mine']}))
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertEqual(json.loads((pi / 'settings.json').read_text()),
                         {'theme': 'dark', 'packages': ['npm:mine', 'npm:@example/quota']})
        self.assertEqual(sync.pi_drift_source(source, pi), [])
        (pi / 'settings.json').write_text(json.dumps({'theme': 'dark', 'packages': ['npm:mine']}))
        self.assertEqual(sync.pi_drift_source(source, pi), [pi / 'settings.json'])

    def test_failed_install_restores_pi_and_distinct_directories_are_enforced(self):
        pi = self.base / 'pi'
        self.plugin.side_effect = RuntimeError('plugin failed')
        with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertFalse((pi / 'skills/example').exists())
        self.assertFalse((pi / 'AGENTS.md').exists())
        self.assertFalse((pi / 'extensions' / sync.pi_extension.NAME).exists())
        with self.assertRaisesRegex(ValueError, 'Kiro and Pi skill directories must be distinct'):
            sync.ensure_distinct_skills(self.codex, self.base / 'shared', self.base / 'shared')
        with self.assertRaisesRegex(ValueError, 'Codex and Pi skill directories must be distinct'):
            sync.ensure_distinct_skills(self.codex, None, self.codex)

    def test_pi_sync_signals_open_sessions_only_when_pi_files_change(self):
        pi = self.base / 'pi'
        token = pi / sync.pi_extension.RELOAD_TOKEN
        sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        first = token.read_text()
        sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertEqual(token.read_text(), first)
        (pi / 'extensions' / sync.pi_extension.NAME).unlink()
        sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertNotEqual(token.read_text(), first)

    def test_failed_pi_sync_does_not_signal_open_sessions(self):
        pi = self.base / 'pi'
        self.plugin.side_effect = RuntimeError('plugin failed')
        with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertFalse((pi / sync.pi_extension.RELOAD_TOKEN).exists())

    def test_unmanaged_pi_extension_is_never_overwritten(self):
        pi = self.base / 'pi'
        extension = pi / 'extensions' / sync.pi_extension.NAME
        extension.parent.mkdir(parents=True)
        extension.write_text('// mine\n')
        with self.assertRaisesRegex(ValueError, 'not managed by agent-config'):
            sync.pi_extension.prepare(pi, self.repo)
        self.assertEqual(extension.read_text(), '// mine\n')

    def test_handoff_extension_is_installed_checked_and_rolled_back(self):
        pi = self.base / 'pi'
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        handoff = pi / 'extensions' / sync.pi_extension.HANDOFF_NAME
        self.assertEqual(handoff.read_text().split('\n', 1)[0], sync.pi_extension.HANDOFF_MARKER)
        self.assertIn('const THRESHOLD = 77000;', handoff.read_text())
        self.assertEqual(sync.pi_drift_source(source, pi), [])
        handoff.unlink()
        self.assertEqual(sync.pi_drift_source(source, pi), [handoff])
        sync.instructions.apply(sync.pi_extension.prepare(pi, source))
        self.assertEqual(sync.pi_drift_source(source, pi), [])
        failed = self.base / 'failed-pi'
        self.plugin.side_effect = RuntimeError('plugin failed')
        with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=failed)
        self.assertFalse((failed / 'extensions' / sync.pi_extension.HANDOFF_NAME).exists())
        self.assertFalse((failed / 'extensions' / sync.pi_extension.NAME).exists())

    def test_unmanaged_handoff_extension_is_never_overwritten(self):
        pi = self.base / 'pi'
        handoff = pi / 'extensions' / sync.pi_extension.HANDOFF_NAME
        handoff.parent.mkdir(parents=True)
        handoff.write_text('// mine\n')
        with self.assertRaisesRegex(ValueError, 'not managed by agent-config'):
            sync.pi_extension.prepare(pi, self.repo)
        self.assertEqual(handoff.read_text(), '// mine\n')

    def test_instruction_outputs_are_limited_to_their_agent(self):
        outputs = sync.instructions.render(self.repo, 'kiro')
        with self.assertRaisesRegex(ValueError, 'Unexpected codex output'):
            sync.instructions.prepare(self.codex, outputs, agent='codex')
        with self.assertRaisesRegex(ValueError, 'Unexpected kiro output'):
            sync.instructions.prepare(self.base / 'kiro', sync.instructions.render(self.repo, 'claude'), agent='kiro')

    def test_installs_global_ignore_and_reports_drift(self):
        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources'):
            sync.synchronize_sources({'public': self.repo}, self.claude, self.codex, self.base / 'marketplaces')
        ignore = self.base / 'xdg/git/ignore'
        self.assertEqual(ignore.read_text(), '.agent-tmp/\n')
        self.assertEqual(sync.plan_sources({'public': self.repo}, self.claude, self.codex)[2], [])
        ignore.write_text('personal-rule\n')
        changes = sync.plan_sources({'public': self.repo}, self.claude, self.codex)[2]
        self.assertEqual([change[0] for change in changes], [ignore])
        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources'):
            sync.synchronize_sources({'public': self.repo}, self.claude, self.codex, self.base / 'marketplaces')
        self.assertEqual(ignore.read_text(), 'personal-rule\n.agent-tmp/\n')

    def test_plugin_failure_restores_global_ignore(self):
        ignore = self.base / 'xdg/git/ignore'
        ignore.parent.mkdir(parents=True)
        ignore.write_text('personal-rule\n')
        self.plugin.side_effect = RuntimeError('installation failed')
        with self.assertRaises(RuntimeError):
            self.execute()
        self.assertEqual(ignore.read_text(), 'personal-rule\n')

    POLICY = {'targetTokens': 145000, 'codexWindowMode': 'model-default',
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
        self.claude.mkdir()
        self.codex.mkdir()
        (self.claude / 'settings.json').write_text('{"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "1"}}')
        (self.codex / 'config.toml').write_text('model_context_window = 872000\n')
        source = self.execute()
        self.assertEqual((self.codex / 'config.toml').read_text(), 'model_context_window = 872000\n')
        self.assertIn('"1"', (self.claude / 'settings.json').read_text())
        self.assertEqual(sync.compaction_changes_source(source, self.claude, self.codex), [])

    def test_applies_the_policy_after_the_plugin_install_and_rolls_back(self):
        pi = self.base / 'pi'
        self.add_policy(self.repo)
        self.git('add', '.')
        self.git('commit', '-qm', 'policy')
        self.git('tag', '-f', 'v1.0.0')
        self.claude.mkdir()
        self.codex.mkdir()
        (self.codex / 'config.toml').write_text('model_context_window = 872000\nmodel = "x"\n')
        settings = self.claude / 'settings.json'
        settings.write_text('{"model": "opus"}')
        self.plugin.side_effect = RuntimeError('installation failed')
        with self.assertRaises(RuntimeError):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertEqual((self.codex / 'config.toml').read_text(), 'model_context_window = 872000\nmodel = "x"\n')
        self.assertFalse((pi / 'settings.json').exists())
        self.assertFalse((pi / 'models.json').exists())

        def install(*_):
            settings.write_text('{"model": "opus", "enabledPlugins": {"x": true}}')

        self.plugin.side_effect = install
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertEqual((self.codex / 'config.toml').read_text(), 'model_auto_compact_token_limit = 145000\nmodel = "x"\n')
        self.assertEqual(json.loads(settings.read_text()), {
            'model': 'opus', 'enabledPlugins': {'x': True}, 'env': {'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '170000'}})
        self.assertEqual(json.loads((pi / 'settings.json').read_text())['compaction']['modelOverrides'],
                         {'openai-codex/gpt-6.2-sol': {'reserveTokens': 355000}})
        self.assertEqual(json.loads((pi / 'models.json').read_text())['providers']['openai-codex']['modelOverrides'],
                         {'gpt-6.2-sol': {'contextWindow': 500000}})
        self.assertEqual(sync.compaction_changes_source(source, self.claude, self.codex), [])
        self.assertEqual(sync.pi_settings_paths([source], pi), [])
        for drift in (lambda: settings.write_text('{}'),
                      lambda: (self.codex / 'config.toml').write_text('model_context_window = 1\n')):
            drift()
            self.assertNotEqual(sync.compaction_changes_source(source, self.claude, self.codex), [])
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
            self.assertEqual(sync.compaction_changes_source(source, self.claude, self.codex), [])
        (pi / 'settings.json').write_text('{}')
        self.assertEqual([path.name for path in sync.pi_settings_paths([source], pi)], ['settings.json'])

    def test_kiro_threshold_is_applied_checked_and_rolled_back(self):
        kiro = self.base / 'kiro'
        (self.repo / 'settings').mkdir(exist_ok=True)
        (self.repo / 'settings/compaction-policy.json').write_text(json.dumps({**self.POLICY, 'kiroContextWindow': 1000000}))
        self.git('add', '.')
        self.git('commit', '-qm', 'policy')
        self.git('tag', '-f', 'v1.0.0')
        self.plugin.side_effect = RuntimeError('installation failed')
        with self.assertRaises(RuntimeError):
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
        self.assertFalse((kiro / 'settings/cli.json').exists())
        self.plugin.side_effect = None
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, kiro_home=kiro)
        self.assertEqual(json.loads((kiro / 'settings/cli.json').read_text()), {
            'compaction.autoCompactionThreshold': 12, 'chat.disableAutoCompaction': False})
        self.assertEqual(sync.kiro_compaction_paths([source], kiro), [])
        self.assertEqual(sync.kiro_drift_source(source, kiro), [])
        (kiro / 'settings/cli.json').write_text('{}')
        self.assertEqual([path.name for path in sync.kiro_drift_source(source, kiro)], ['cli.json'])
        self.assertIn('cli.json', [path.name for path in sync.kiro_drift({'public': source}, kiro)])

    def test_multisource_policy_shares_one_claude_write_with_permissions(self):
        private = self.base / 'private'
        private.mkdir()
        self.add_policy(private)
        (self.repo / 'settings/permissions.json').write_text(json.dumps({'allow': ['Bash(a *)']}))
        self.git('add', '.')
        self.git('commit', '-qm', 'permissions')
        self.claude.mkdir()
        self.codex.mkdir()
        settings = self.claude / 'settings.json'
        settings.write_text('{}')
        sources = {'public': self.repo, 'private': private}

        def install(*_):
            settings.write_text('{"enabledPlugins": {"x": true}}')

        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources', side_effect=install):
            sync.synchronize_sources(sources, self.claude, self.codex, self.base / 'marketplaces')
        self.assertEqual(json.loads(settings.read_text()), {
            'enabledPlugins': {'x': True}, 'permissions': {'allow': ['Bash(a *)']},
            'env': {'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '170000'}})
        self.assertIn('model_auto_compact_token_limit = 145000', (self.codex / 'config.toml').read_text())
        changes = sync.plan_sources(sources, self.claude, self.codex)[2]
        self.assertEqual([path for path, _, _ in changes if path in (settings, self.codex / 'config.toml')], [])

    def test_multisource_rejects_two_policy_providers(self):
        private = self.base / 'private'
        private.mkdir()
        self.add_policy(private)
        self.add_policy(self.repo)
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            sync.plan_sources({'public': self.repo, 'private': private}, self.claude, self.codex)

    def test_merges_managed_claude_permissions_after_the_plugin_install(self):
        self.claude.mkdir()
        settings = self.claude / 'settings.json'
        settings.write_text('{"permissions": {"allow": ["Bash(ls:*)"]}}\n')
        (self.repo / 'settings/permissions.json').write_text(json.dumps({'allow': ['Bash(ssh vps-read:*)']}))
        self.git('add', '.')
        self.git('commit', '-qm', 'permissions')
        before = settings.read_text()

        def run(install):
            with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                    sync.plugins, 'install_sources', side_effect=install):
                sync.synchronize_sources({'public': self.repo}, self.claude, self.codex, self.base / 'marketplaces')

        def failing(*_):
            # The plugin install rewrites settings.json itself, then fails.
            settings.write_text('{"enabledPlugins": {"x": true}}\n')
            raise RuntimeError('installation failed')

        with self.assertRaises(RuntimeError):
            run(failing)
        self.assertEqual(json.loads(settings.read_text()), {'enabledPlugins': {'x': True}})
        settings.write_text(before)
        run(lambda *_: None)
        allow = json.loads(settings.read_text())['permissions']['allow']
        self.assertEqual(sorted(allow), ['Bash(ls:*)', 'Bash(ssh vps-read:*)'])
        self.assertEqual(sync.plan_sources({'public': self.repo}, self.claude, self.codex)[2], [])

    def test_malformed_claude_settings_fail_before_the_plugin_install(self):
        self.claude.mkdir()
        (self.claude / 'settings.json').write_text('{"permissions": []}')
        (self.repo / 'settings/permissions.json').write_text(json.dumps({'allow': ['Bash(a *)']}))
        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources') as install:
            with self.assertRaisesRegex(ValueError, 'must be an object'):
                sync.synchronize_sources({'public': self.repo}, self.claude, self.codex, self.base / 'marketplaces')
        install.assert_not_called()

    def test_registers_graphify_hook_for_codex_and_rolls_it_back(self):
        self.codex.mkdir()
        (self.codex / 'hooks.json').write_text('{"hooks": {"Stop": []}}\n')
        self.plugin.side_effect = RuntimeError('installation failed')
        with self.assertRaises(RuntimeError):
            self.execute()
        self.assertEqual((self.codex / 'hooks.json').read_text(), '{"hooks": {"Stop": []}}\n')
        self.plugin.side_effect = None
        source = self.execute()
        hooks = json.loads((self.codex / 'hooks.json').read_text())
        self.assertEqual(hooks['hooks']['Stop'], [])
        [entry] = hooks['hooks']['PreToolUse']
        self.assertIn(f'{source}/scripts/graphify-fresh.sh', entry['hooks'][0]['command'])
        self.assertTrue(entry['hooks'][0]['command'].endswith(' --client codex'))

    def test_writes_codex_execpolicy_rules_and_rolls_them_back(self):
        (self.repo / 'settings/permissions.json').write_text(json.dumps({'allow': ['Bash(ssh vps-read:*)']}))
        self.git('add', '.')
        self.git('commit', '-qm', 'permissions')
        self.git('tag', '-f', 'v1.0.0')
        self.plugin.side_effect = RuntimeError('installation failed')
        with self.assertRaises(RuntimeError):
            self.execute()
        self.assertFalse((self.codex / 'rules/agent-config.rules').exists())
        self.plugin.side_effect = None
        self.execute()
        self.assertIn('prefix_rule(pattern=["ssh", "vps-read"], decision="allow")',
                      (self.codex / 'rules/agent-config.rules').read_text())

    def test_multisource_requires_exactly_one_hook_provider(self):
        private = self.base / 'private'
        (private / 'scripts').mkdir(parents=True)
        (private / 'scripts/graphify-fresh.sh').write_text('#!/bin/sh\n')
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            sync.hooks_root({'public': self.repo, 'private': private})
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            sync.hooks_root({'private': self.base / 'empty'})

    def test_plugin_failure_restores_both_agent_files_and_links(self):
        self.claude.mkdir()
        self.codex.mkdir()
        (self.claude / 'CLAUDE.md').write_text('original Claude')
        (self.codex / 'AGENTS.md').write_text('original Codex')
        self.plugin.side_effect = RuntimeError('installation failed')
        with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
            self.execute()
        self.assertEqual((self.claude / 'CLAUDE.md').read_text(), 'original Claude')
        self.assertEqual((self.codex / 'AGENTS.md').read_text(), 'original Codex')
        self.assertFalse((self.codex / 'skills/example').is_symlink())
        self.assertFalse((self.codex / 'skills' / sync.skills.STATE).exists())
        self.assertFalse((self.base / 'xdg/git/ignore').exists())

    def test_preflight_override_prevents_link_changes(self):
        self.codex.mkdir()
        (self.codex / 'AGENTS.override.md').write_text('private')
        with self.assertRaisesRegex(ValueError, 'override'):
            self.execute()
        self.assertFalse((self.codex / 'skills/example').exists())
        self.assertFalse((self.claude / 'CLAUDE.md').exists())

    def test_instruction_failure_restores_skills(self):
        with patch.object(sync.instructions, 'apply', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                self.execute()
        self.assertFalse((self.codex / 'skills/example').is_symlink())
        self.assertFalse((self.codex / 'skills' / sync.skills.STATE).exists())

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
        desired, links, changes = sync.plan_sources({'public': self.repo, 'private': private}, self.claude, self.codex)
        self.assertEqual(set(desired), {'example', 'ops'})
        self.assertEqual(len(links), 2)
        self.assertTrue(any('Private instructions' in after['text'] for _, _, after in changes if after))
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.codex.exists())

    def test_multisource_plugin_failure_rolls_back_both_agents(self):
        private = self.base / 'private'
        (private / 'skills/ops').mkdir(parents=True)
        (private / 'skills/ops/SKILL.md').write_text('# private\n')
        (private / 'instructions/rules').mkdir(parents=True)
        (private / 'instructions/global.md').write_text('Private instructions')
        (private / 'instructions/rules/internal.md').write_text('Private rule')
        (private / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working internally'},
        }))
        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources', side_effect=RuntimeError('failed')):
            with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
                sync.synchronize_sources({'public': self.repo, 'private': private}, self.claude, self.codex,
                                         self.base / 'marketplaces')
        self.assertFalse((self.codex / 'skills/ops').exists())
        self.assertFalse((self.codex / 'AGENTS.md').exists())
        self.assertFalse((self.claude / 'CLAUDE.md').exists())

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

    def sync_sources_with_pi(self, sources, pi, install=None):
        with patch.object(sync.plugins, 'prepare_sources', return_value={}), patch.object(
                sync.plugins, 'install_sources', side_effect=install):
            return sync.synchronize_sources(sources, self.claude, self.codex, self.base / 'marketplaces', pi_home=pi)

    def test_pi_packages_union_across_sources_and_drift_is_checked(self):
        private = self.private_source()
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota', 'npm:@example/other']}))
        (private / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota', 'npm:@hk/bars']}))
        pi = self.base / 'pi'
        pi.mkdir()
        (pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine']}))
        sources = {'public': self.repo, 'private': private}
        self.sync_sources_with_pi(sources, pi)
        self.assertEqual(json.loads((pi / 'settings.json').read_text())['packages'], [
            'npm:mine', 'npm:@example/quota', 'npm:@example/other', 'npm:@hk/bars'])
        self.assertEqual(sync.pi_drift(sources, pi), [])
        self.sync_sources_with_pi(sources, pi)
        self.assertEqual(sync.pi_drift(sources, pi), [])
        (pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine', 'npm:@example/other', 'npm:@hk/bars']}))
        self.assertEqual(sync.pi_drift(sources, pi), [pi / 'settings.json'])

    def test_pi_packages_failed_install_restores_the_settings(self):
        private = self.private_source()
        (private / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@hk/bars']}))
        pi = self.base / 'pi'
        pi.mkdir()
        (pi / 'settings.json').write_text(json.dumps({'packages': ['npm:mine']}))
        with self.assertRaisesRegex(RuntimeError, 'local skills and instructions restored'):
            self.sync_sources_with_pi({'public': self.repo, 'private': private}, pi, install=RuntimeError('failed'))
        self.assertEqual(json.loads((pi / 'settings.json').read_text()), {'packages': ['npm:mine']})
        self.assertFalse((pi / 'AGENTS.md').exists())

    def test_pi_required_packages_keep_pins_filters_and_create_new_homes(self):
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.git('add', '.')
        self.git('commit', '-qm', 'pi packages')
        self.git('tag', '-f', 'v1.0.0')
        pi = self.base / 'new-pi'
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertEqual(json.loads((pi / 'settings.json').read_text()), {'packages': ['npm:@example/quota']})
        for packages in (['npm:@example/quota@1.2.3'],
                         [{'source': 'npm:@example/quota', 'extensions': ['extensions/*.ts']}]):
            (pi / 'settings.json').write_text(json.dumps({'packages': packages}))
            self.assertEqual(sync.pi_drift_source(source, pi), [])
            sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
            self.assertEqual(json.loads((pi / 'settings.json').read_text()), {'packages': packages})

    def test_pi_required_packages_without_a_target_or_fragment_touch_nothing(self):
        pi = self.base / 'pi'
        pi.mkdir()
        (pi / 'settings.json').write_text('{"packages": 3}')
        source = sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
        self.assertEqual((pi / 'settings.json').read_text(), '{"packages": 3}')
        self.assertEqual(sync.pi_drift_source(source, pi), [])
        (self.repo / 'settings/pi-packages.json').write_text(json.dumps({'required': ['npm:@example/quota']}))
        self.git('add', '.')
        self.git('commit', '-qm', 'pi packages')
        self.git('tag', '-f', 'v1.0.0')
        sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex)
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
        self.git('add', '.')
        self.git('commit', '-qm', 'pi packages')
        self.git('tag', '-f', 'v1.0.0')
        pi = self.base / 'pi'
        pi.mkdir()
        for settings in ('{"packages": "npm:mine"}', '{"packages": [3]}'):
            (pi / 'settings.json').write_text(settings)
            with self.assertRaisesRegex(ValueError, 'packages'):
                sync.synchronize(self.repo, 'v1.0.0', self.releases, self.claude, self.codex, pi_home=pi)
            self.assertEqual((pi / 'settings.json').read_text(), settings)
        self.plugin.assert_not_called()

    def test_pi_reload_refusal_is_reported_as_installed_but_not_notified(self):
        pi_home = self.base / 'pi'
        pi_home.mkdir()
        (pi_home / sync.pi_extension.RELOAD_TOKEN).mkdir()
        with self.assertRaisesRegex(RuntimeError, 'installed, but open sessions were not notified'):
            sync.publish_pi_reload(pi_home, ['extensions/agent-config-reload.ts'])


if __name__ == '__main__':
    unittest.main()
