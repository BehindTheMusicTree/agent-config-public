import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('installer', ROOT / 'scripts/install-instructions.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstructionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agent config tests ')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / 'claude home'
        self.home.mkdir()

    def install(self, outputs):
        installer.apply(installer.prepare(self.home, outputs))

    def test_scopes_are_preserved_and_adapters_are_separate(self):
        claude = installer.render(ROOT, 'claude')
        codex = installer.render(ROOT, 'codex')['AGENTS.md']
        common = (ROOT / 'instructions/global.md').read_text().strip()
        self.assertIn(common, claude['CLAUDE.md'])
        self.assertIn(common, codex)
        self.assertIn('/graphify', claude['CLAUDE.md'])
        # Generated paths embed the checkout location, which may itself contain "graphify".
        self.assertNotIn('/graphify', codex.replace(str(ROOT), ''))
        for name, rule in installer.load_scopes(ROOT).items():
            source = ROOT / rule['source']
            self.assertIn(str(source), codex)
            if 'paths' in rule:
                rendered = claude[f'rules/agent-config-{name}.md']
                meta = yaml.safe_load(rendered.split('---', 2)[1])
                self.assertEqual(meta['paths'], rule['paths'])
                self.assertIn(source.read_text().strip(), rendered)
                self.assertNotIn(source.read_text().strip(), claude['CLAUDE.md'])
                self.assertNotIn(source.read_text().strip(), codex)
                for pattern in rule['paths']:
                    self.assertIn(pattern, codex)
            else:
                self.assertIn(rule['when'], claude['CLAUDE.md'])
                self.assertIn(str(source), claude['CLAUDE.md'])

    def test_kiro_rules_are_native_steering_files(self):
        kiro = installer.render(ROOT, 'kiro')
        common = (ROOT / 'instructions/global.md').read_text().strip()
        self.assertIn(common, kiro['steering/AGENTS.md'])
        self.assertIn('## Kiro integration', kiro['steering/AGENTS.md'])
        self.assertIn('Handoff runtime: `kiro`', kiro['steering/AGENTS.md'])
        for name, rule in installer.load_scopes(ROOT).items():
            body = (ROOT / rule['source']).read_text().strip()
            rendered = kiro[f'steering/agent-config-{name}.md']
            meta = yaml.safe_load(rendered.split('---', 2)[1])
            self.assertIn(body, rendered)
            self.assertNotIn(body, kiro['steering/AGENTS.md'])
            if 'paths' in rule:
                self.assertEqual(meta, {'inclusion': 'fileMatch', 'fileMatchPattern': rule['paths']})
            else:
                self.assertEqual(meta, {'inclusion': 'auto', 'name': f'agent-config-{name}', 'description': rule['when']})

    def test_pi_routes_rules_and_installs_only_agents_md(self):
        pi = installer.render(ROOT, 'pi')
        self.assertEqual(list(pi), ['AGENTS.md'])
        self.assertIn('## Pi integration', pi['AGENTS.md'])
        self.assertIn('Handoff runtime: `pi`', pi['AGENTS.md'])
        for name, rule in installer.load_scopes(ROOT).items():
            source = ROOT / rule['source']
            self.assertIn(str(source), pi['AGENTS.md'])
            self.assertNotIn(source.read_text().strip(), pi['AGENTS.md'])
        home = self.base / 'pi home'
        home.mkdir()
        (home / 'AGENTS.md').write_text('Personal original')
        installer.apply(installer.prepare(home, pi, agent='pi'))
        self.assertEqual(installer.prepare(home, pi, agent='pi'), [])
        installer.apply(installer.prepare(home, {}, restore=True, agent='pi'))
        self.assertEqual((home / 'AGENTS.md').read_text(), 'Personal original')

    def test_kiro_installs_and_restores_under_steering(self):
        home = self.base / 'kiro home'
        (home / 'steering').mkdir(parents=True)
        (home / 'steering/AGENTS.md').write_text('Personal original')
        outputs = installer.render_sources({'public': ROOT}, 'kiro')
        installer.apply(installer.prepare(home, outputs))
        self.assertEqual(installer.prepare(home, outputs), [])
        self.assertIn('steering/agent-config-public-python.md', outputs)
        self.assertTrue((home / 'steering/agent-config-public-python.md').is_file())
        installer.apply(installer.prepare(home, {}, restore=True))
        self.assertEqual((home / 'steering/AGENTS.md').read_text(), 'Personal original')
        self.assertFalse((home / 'steering/agent-config-public-python.md').exists())

    def test_planning_guide_is_routed_once_without_inlining(self):
        guide = ROOT / 'instructions/rules/implementation-plans.md'
        sources = {'public': ROOT, 'private': self.private_source()}
        for agent, entry in [('claude', 'CLAUDE.md'), ('codex', 'AGENTS.md')]:
            for content in [installer.render(ROOT, agent)[entry], installer.render_sources(sources, agent)[entry]]:
                with self.subTest(agent=agent):
                    routes = [line for line in content.splitlines() if str(guide) in line]
                    self.assertEqual(len(routes), 1)
                    self.assertIn('in chat or in a file', routes[0])
                    self.assertIn('during handoff', routes[0])
                    self.assertNotIn(guide.read_text().splitlines()[0], content)

    def test_explicit_model_request_takes_precedence_over_phase_defaults(self):
        pi = (ROOT / 'adapters/pi.md').read_text()
        plans = (ROOT / 'instructions/rules/implementation-plans.md').read_text()
        for text, expected in (
                (pi, 'An explicit model request from the user takes precedence over the phase defaults'),
                (pi, 'the work in a child `pi` process'),
                (plans, 'An explicit model request from the user takes precedence over the `implement` default'),
                (plans, 'do not hand the implementation to a child process')):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)

    def test_pi_quota_routes_select_phases_and_preview_the_implement_model(self):
        pi = (ROOT / 'adapters/pi.md').read_text()
        plans = (ROOT / 'instructions/rules/implementation-plans.md').read_text()
        for text, expected in (
                (pi, 'Before drafting a plan, select `plan`'),
                (pi, '`pi --agent-config-phase <phase>`'),
                (plans, 'for phase `implement` with `preview: true`'),
                (plans, 'agreeing to the default is not an explicit model request')):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)

    def test_composed_sources_install_and_restore_original(self):
        private = self.base / 'private'
        (private / 'instructions/rules').mkdir(parents=True)
        (private / 'instructions/global.md').write_text('Private working agreements')
        (private / 'instructions/rules/internal.md').write_text('Private rule')
        (private / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'paths': ['**/*.py']},
        }))
        original = self.home / 'CLAUDE.md'
        original.write_text('Personal original')
        sources = {'public': ROOT, 'private': private}
        claude = installer.render_sources(sources, 'claude')
        codex = installer.render_sources(sources, 'codex')
        self.assertIn('Private working agreements', claude['CLAUDE.md'])
        self.assertIn('Private rule', claude['rules/agent-config-private-internal.md'])
        self.assertIn(str(private / 'instructions/rules/internal.md'), codex['AGENTS.md'])
        self.install(claude)
        self.assertEqual(installer.prepare(self.home, claude), [])
        installer.apply(installer.prepare(self.home, {}, restore=True))
        self.assertEqual(original.read_text(), 'Personal original')

    def private_source(self, global_text='Private working agreements', policies=None):
        private = self.base / 'private'
        (private / 'instructions/rules').mkdir(parents=True)
        (private / 'instructions/global.md').write_text(global_text)
        (private / 'instructions/rules/internal.md').write_text('Private rule')
        (private / 'instructions/scopes.json').write_text(json.dumps({
            'internal': {'source': 'instructions/rules/internal.md', 'when': 'Working on internal code'},
        }))
        for name, text in (policies or {}).items():
            (private / 'instructions/workflows').mkdir(exist_ok=True)
            (private / f'instructions/workflows/{name}.md').write_text(text)
        return private

    def test_composed_sources_share_one_title_and_routing_section(self):
        sources = {'public': ROOT, 'private': self.private_source()}
        for agent in ('claude', 'codex'):
            entry = installer.render_sources(sources, agent)['CLAUDE.md' if agent == 'claude' else 'AGENTS.md']
            self.assertEqual(entry.count('# Shared working agreements'), 1)
            self.assertEqual(entry.count('## Shared rules to read when applicable'), 1)
            self.assertIn('Working on internal code', entry)
            self.assertLess(entry.index('Private working agreements'), entry.index('## Shared rules'))

    def test_only_first_source_may_define_title(self):
        sources = {'public': ROOT, 'private': self.private_source('# Private agreements\n\nText')}
        with self.assertRaisesRegex(ValueError, 'Only the first source'):
            installer.render_sources(sources, 'claude')

    def test_workflow_policy_sources_are_rejected(self):
        sources = {'public': ROOT, 'private': self.private_source(policies={'create-pr': 'Merge with --admin.'})}
        for agent in ('claude', 'codex'):
            with self.assertRaisesRegex(ValueError, 'Workflow policies are no longer supported'):
                installer.render_sources(sources, agent)

    def test_single_source_with_workflow_policies_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Workflow policies are no longer supported'):
            installer.render(self.private_source(policies={'create-pr': 'Text'}), 'claude')

    def legacy_policy_install(self):
        relative = 'agent-config/workflow-policies/create-pr.md'
        (self.home / relative).parent.mkdir(parents=True)
        (self.home / relative).write_text('Merge with --admin.')
        (self.home / installer.STATE).write_text(json.dumps({'version': 1, 'files': {
            relative: {'installed_sha256': installer.digest('Merge with --admin.'), 'original': None},
        }}))
        return relative

    def test_reinstall_removes_legacy_workflow_policy(self):
        relative = self.legacy_policy_install()
        outputs = installer.render(ROOT, 'claude')
        self.install(outputs)
        self.assertFalse((self.home / relative).exists())
        self.assertNotIn(relative, json.loads((self.home / installer.STATE).read_text())['files'])
        self.assertEqual(installer.prepare(self.home, outputs), [])

    def test_restore_removes_legacy_workflow_policy(self):
        relative = self.legacy_policy_install()
        installer.apply(installer.prepare(self.home, {}, restore=True))
        self.assertFalse((self.home / relative).exists())
        self.assertFalse((self.home / installer.STATE).exists())

    def test_legacy_workflow_policy_cannot_be_installed(self):
        with self.assertRaisesRegex(ValueError, 'Unexpected managed path'):
            installer.prepare(self.home, {'agent-config/workflow-policies/create-pr.md': 'Text'})

    def test_no_workflow_reads_policies(self):
        for file in [*(ROOT / 'workflows').glob('*.json'), *(ROOT / 'commands').glob('*.md'), *(ROOT / 'skills').glob('*/SKILL.md')]:
            self.assertNotIn('workflow-policies', file.read_text(), file)

    def test_first_install_backup_reinstall_update_and_restore(self):
        original = '# Personal instructions\n'
        path = self.home / 'CLAUDE.md'
        path.write_text(original)
        path.chmod(0o640)
        unrelated = self.home / 'rules/private.md'
        unrelated.parent.mkdir()
        unrelated.write_text('Unrelated user rule')
        outputs = installer.render(ROOT, 'claude')
        self.install(outputs)
        self.assertEqual(installer.prepare(self.home, outputs), [])
        outputs['CLAUDE.md'] += '\nNew shared instruction\n'
        self.install(outputs)
        installer.apply(installer.prepare(self.home, {}, restore=True))
        self.assertEqual(path.read_text(), original)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(unrelated.read_text(), 'Unrelated user rule')
        self.assertFalse((self.home / 'rules/agent-config-python.md').exists())
        self.assertFalse((self.home / installer.STATE).exists())

    def test_local_edits_block_install_and_restore(self):
        outputs = installer.render(ROOT, 'claude')
        self.install(outputs)
        path = self.home / 'CLAUDE.md'
        path.write_text(path.read_text() + '\nManual preference\n')
        for restore in (False, True):
            with self.assertRaisesRegex(ValueError, 'Locally modified'):
                installer.prepare(self.home, outputs, restore=restore)
        self.assertIn('Manual preference', path.read_text())

    def test_removed_scope_restores_original_rule(self):
        relative = 'rules/agent-config-python.md'
        path = self.home / relative
        path.parent.mkdir()
        path.write_text('Previous rule')
        outputs = installer.render(ROOT, 'claude')
        self.install(outputs)
        del outputs[relative]
        self.install(outputs)
        self.assertEqual(path.read_text(), 'Previous rule')

    def test_refuses_existing_symlink(self):
        target = self.base / 'elsewhere.md'
        target.write_text('Keep me')
        (self.home / 'CLAUDE.md').symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            installer.prepare(self.home, installer.render(ROOT, 'claude'))
        self.assertEqual(target.read_text(), 'Keep me')

    def test_refuses_external_rule_directory(self):
        external = self.base / 'external rules'
        external.mkdir()
        (self.home / 'rules').symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'external'):
            installer.prepare(self.home, installer.render(ROOT, 'claude'))

    def test_write_failure_rolls_back(self):
        (self.home / 'CLAUDE.md').write_text('Original')
        changes = installer.prepare(self.home, installer.render(ROOT, 'claude'))
        real_write = installer.write_snapshot
        counter = 0

        def fail_second(path, value):
            nonlocal counter
            counter += 1
            if counter == 2:
                raise PermissionError('Simulated restriction')
            real_write(path, value)

        with patch.object(installer, 'write_snapshot', side_effect=fail_second):
            with self.assertRaises(PermissionError):
                installer.apply(changes)
        self.assertEqual((self.home / 'CLAUDE.md').read_text(), 'Original')
        self.assertFalse((self.home / installer.STATE).exists())

    def test_detects_changes_after_preflight(self):
        outputs = installer.render(ROOT, 'claude')
        changes = installer.prepare(self.home, outputs)
        (self.home / 'CLAUDE.md').write_text('Concurrent edit')
        with self.assertRaisesRegex(ValueError, 'changed since preflight'):
            installer.apply(changes)
        self.assertEqual((self.home / 'CLAUDE.md').read_text(), 'Concurrent edit')

    def test_deterministic_render_from_checkout_with_spaces(self):
        root = self.base / 'checkout with spaces'
        for directory in ('instructions', 'adapters'):
            shutil.copytree(ROOT / directory, root / directory)
        first = installer.render(root, 'codex')
        self.assertEqual(first, installer.render(root, 'codex'))
        self.assertIn(str(root / 'instructions/rules/python.md'), first['AGENTS.md'])

    def test_invalid_scope_fails_instead_of_becoming_global(self):
        root = self.base / 'checkout'
        shutil.copytree(ROOT / 'instructions', root / 'instructions')
        path = root / 'instructions/scopes.json'
        scopes = json.loads(path.read_text())
        scopes['python']['paths'] = []
        path.write_text(json.dumps(scopes))
        with self.assertRaisesRegex(ValueError, 'nonempty'):
            installer.load_scopes(root)

    def cli(self, *args):
        return subprocess.run([
            sys.executable, str(ROOT / 'scripts/install-instructions.py'),
            '--claude-home', str(self.home), '--codex-home', str(self.base / 'codex home'),
            *args,
        ], text=True, capture_output=True, env={
            **os.environ,
            'HOME': str(self.base),
            'XDG_CONFIG_HOME': str(self.base / 'xdg'),
            'GIT_CONFIG_GLOBAL': str(self.base / 'gitconfig'),
            'GIT_CONFIG_NOSYSTEM': '1',
        })

    def test_cli_dry_run_apply_check_restore(self):
        self.assertEqual(self.cli().returncode, 0)
        self.assertFalse((self.home / 'CLAUDE.md').exists())
        self.assertEqual(self.cli('--check').returncode, 1)
        self.assertEqual(self.cli('--apply').returncode, 0)
        self.assertEqual(self.cli('--check').returncode, 0)
        self.assertEqual(self.cli('--restore').returncode, 0)
        self.assertFalse((self.base / 'codex home/AGENTS.md').exists())

    def test_codex_override_blocks_entire_install(self):
        codex = self.base / 'codex home'
        codex.mkdir()
        (codex / 'AGENTS.override.md').write_text('Existing override')
        result = self.cli('--apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('masks AGENTS.md', result.stderr)
        self.assertFalse((self.home / 'CLAUDE.md').exists())


if __name__ == '__main__':
    unittest.main()
