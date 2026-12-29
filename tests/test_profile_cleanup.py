import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('profile_cleanup', ROOT / 'scripts/profile_cleanup.py')
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


class ProfileCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.base = self.root / 'state'
        self.releases = self.base / 'releases'
        self.homes = {'kiro': self.root / 'kiro', 'pi': self.root / 'pi'}
        patcher = patch.object(cleanup.Path, 'home', return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pair(self, public, private):
        sources = {}
        for owner, digit in (('public', public), ('private', private)):
            source = self.releases / 'sources' / owner / (digit * 40)
            if not source.exists():
                (source / 'skills/demo').mkdir(parents=True)
                (source / '.agent-config-release.json').write_text(json.dumps({'tag': 'v1.0.0', 'commit': source.name}))
            sources[owner] = source
        pair = self.base / 'runtime-pairs' / f'{sources["public"].name}-{sources["private"].name}'
        if not pair.exists():
            pair.mkdir(parents=True)
            for owner, source in sources.items():
                (pair / owner).symlink_to(source, target_is_directory=True)
        return sources

    def run_cleanup(self, sources, confirm=False, homes=None):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            cleanup.run(self.releases, homes or self.homes, sources, confirm=confirm)
        return output.getvalue()

    def kept(self):
        return sorted(f'{path.parent.name}/{path.name[0]}' + (path.name[41] if len(path.name) > 40 else '')
                      for parent in ('releases/sources/public', 'releases/sources/private', 'runtime-pairs')
                      for path in (self.base / parent).iterdir())

    def enabled(self):
        """An older installation A, then B registered and confirmed by the caller."""
        self.pair('a', 'e')
        sources = self.pair('b', 'e')
        self.run_cleanup(sources)
        return sources

    def test_nothing_is_deleted_before_a_separate_confirmation(self):
        self.pair('a', 'e')
        sources = self.pair('b', 'e')
        everything = self.kept()
        self.assertIn('Cleanup disabled', self.run_cleanup(sources, confirm=True))
        self.assertFalse(cleanup.read_state(self.base)['confirmed'])
        self.assertEqual(self.run_cleanup(sources), '')
        self.assertEqual(self.kept(), everything)

    def test_only_the_active_pair_is_kept_across_activations(self):
        self.run_cleanup(self.enabled(), confirm=True)
        self.assertEqual(self.kept(), ['private/e', 'public/b', 'runtime-pairs/be'])
        self.run_cleanup(self.pair('c', 'f'))
        self.assertEqual(self.kept(), ['private/f', 'public/c', 'runtime-pairs/cf'])

    def test_changed_omitted_or_shared_homes_are_refused(self):
        sources = self.enabled()
        for homes in ({'kiro': self.homes['kiro']}, self.homes | {'pi': self.root / 'other'}):
            with self.assertRaisesRegex(ValueError, 'differ from registered homes'):
                self.run_cleanup(sources, confirm=True, homes=homes)
        (self.base / cleanup.STATE).unlink()
        for homes in ({'kiro': self.root / 'kiro', 'pi': self.root / 'kiro'}, self.homes | {'pi': self.releases / 'pi'}):
            with self.assertRaisesRegex(ValueError, 'must be separate'):
                self.run_cleanup(sources, homes=homes)

    def test_a_corrupt_state_disables_deletion(self):
        sources = self.enabled()
        everything = self.kept()
        (self.base / cleanup.STATE).write_text('{"version": 1}')
        with self.assertRaisesRegex(ValueError, 'Invalid cleanup state'):
            self.run_cleanup(sources, confirm=True)
        self.assertEqual(self.kept(), everything)

    def test_one_unexpected_candidate_keeps_every_copy(self):
        sources = self.enabled()
        old_private = self.pair('a', 'd')['private']
        everything = self.kept()
        manifest = old_private / '.agent-config-release.json'
        original = manifest.read_text()

        def refused(message):
            with self.assertRaisesRegex(ValueError, message):
                self.run_cleanup(sources, confirm=True)

        manifest.write_text(json.dumps({'tag': 'v1.0.0', 'commit': 'f' * 40}))
        refused('mismatched release manifest')
        manifest.unlink()
        refused('without a release manifest')
        manifest.write_text(original)
        stray = old_private.parent / 'notes'
        stray.mkdir()
        refused('unexpected entry')
        stray.rmdir()
        link = old_private.parent / ('9' * 40)
        link.symlink_to(sources['private'], target_is_directory=True)
        refused('not a plain directory')
        link.unlink()
        extra = self.base / 'runtime-pairs' / f'{"a" * 40}-{"d" * 40}' / 'extra'
        extra.write_text('')
        refused('modified runtime pair')
        extra.unlink()
        self.assertEqual(self.kept(), everything)

    def test_a_skill_link_into_a_superseded_release_blocks_cleanup(self):
        sources = self.enabled()
        everything = self.kept()
        link = self.root / '.codex/skills/demo'
        link.parent.mkdir(parents=True)
        link.symlink_to(self.releases / 'sources/public' / ('a' * 40) / 'skills/demo')
        with self.assertRaisesRegex(ValueError, 'still points to a superseded release'):
            self.run_cleanup(sources, confirm=True)
        self.assertEqual(self.kept(), everything)
        link.unlink()
        self.run_cleanup(sources)
        self.assertEqual(self.kept(), ['private/e', 'public/b', 'runtime-pairs/be'])

    def test_an_interrupted_removal_is_finished_and_unknown_quarantines_are_left(self):
        sources = self.enabled()
        unknown = self.releases / 'sources/public/.prune-unknown'
        unknown.mkdir()
        for target, name in ((cleanup.shutil, 'rmtree'), (cleanup.os, 'rename')):
            with self.subTest(name):
                self.pair('a', 'e')
                with patch.object(target, name, side_effect=OSError('interrupted')), self.assertRaises(OSError):
                    self.run_cleanup(sources, confirm=True)
                self.run_cleanup(sources)
                self.assertEqual(self.kept(), ['private/e', 'public/.', 'public/b', 'runtime-pairs/be'])
                self.assertEqual(cleanup.read_state(self.base)['quarantine'], [])
        self.assertTrue(unknown.is_dir())

    def test_a_hook_that_runs_a_superseded_release_blocks_cleanup(self):
        sources = self.enabled()
        everything = self.kept()
        hooks = self.root / '.codex/hooks.json'
        hooks.parent.mkdir(parents=True)
        script = self.releases / 'sources/public' / ('a' * 40) / 'scripts/graphify-fresh.sh'
        hooks.write_text(json.dumps({'command': str(script)}))
        with self.assertRaisesRegex(ValueError, 'still runs a superseded release'):
            self.run_cleanup(sources, confirm=True)
        self.assertEqual(self.kept(), everything)
        hooks.write_text(json.dumps({'command': str(sources['public'] / 'scripts/graphify-fresh.sh')}))
        self.run_cleanup(sources)
        self.assertEqual(self.kept(), ['private/e', 'public/b', 'runtime-pairs/be'])

    def interrupted_removal(self, sources):
        """Stop while removing the superseded public snapshot, once its pair is gone."""
        rmtree = cleanup.shutil.rmtree

        def stop_on_public(path):
            if path.parent.name == 'public':
                raise OSError('interrupted')
            rmtree(path)

        with patch.object(cleanup.shutil, 'rmtree', stop_on_public), self.assertRaises(OSError):
            self.run_cleanup(sources, confirm=True)

    def test_a_copy_downloaded_again_survives_its_old_quarantine(self):
        sources = self.enabled()
        self.interrupted_removal(sources)
        again = self.pair('a', 'e')
        self.run_cleanup(again)
        self.assertEqual(self.kept(), ['private/e', 'public/a', 'runtime-pairs/ae'])
        self.assertEqual(cleanup.read_state(self.base)['quarantine'], [])

    def test_an_active_copy_that_is_only_in_quarantine_is_not_reinstated(self):
        sources = self.enabled()
        previous = self.pair('a', 'e')
        self.interrupted_removal(sources)
        with self.assertRaisesRegex(ValueError, 'only in quarantine'):
            self.run_cleanup(previous)
        self.assertEqual(len(cleanup.read_state(self.base)['quarantine']), 1)

    def test_a_substituted_quarantine_is_refused(self):
        sources = self.enabled()
        with patch.object(cleanup.shutil, 'rmtree', side_effect=OSError('interrupted')), self.assertRaises(OSError):
            self.run_cleanup(sources, confirm=True)
        entry = cleanup.read_state(self.base)['quarantine'][0]
        quarantine = cleanup.location(self.releases, entry['kind'], entry['key']).parent / entry['name']
        os.rename(quarantine, self.root / 'moved')
        quarantine.mkdir()
        with self.assertRaisesRegex(ValueError, 'substituted quarantine'):
            self.run_cleanup(sources)
        self.assertTrue(quarantine.is_dir())


if __name__ == '__main__':
    unittest.main()
