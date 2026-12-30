import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BUILTIN = ['Summary', 'Issues', 'Changes', 'Test plan', 'Screenshots', 'Risk', 'How to revert',
           'Deployment notes', 'Post-deploy verification']
FULL_BODY = ''.join(f'## {title}\n\nContent for {title}.\n\n' for title in BUILTIN)

# A stand-in for gh: it logs its arguments and answers the calls open-pr.py makes.
FAKE_GH = '''#!{python}
import json
import os
import subprocess
import sys

args = sys.argv[1:]
with open(os.environ['FAKE_GH_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps(args) + '\\n')
if args[:2] == ['pr', 'create']:
    mode = os.environ.get('FAKE_GH_CREATE', '')
    if mode == 'fail':
        print('GraphQL: something failed', file=sys.stderr)
        sys.exit(1)
    if mode == 'nourl':
        print('Creating pull request')
        sys.exit(0)
    print('Creating pull request for feature/x into main')
    print('https://github.com/BehindTheMusicTree/agent-config-public/pull/7')
elif args[:2] == ['pr', 'view']:
    if os.environ.get('FAKE_GH_VIEW') == 'fail':
        print('could not resolve pull request', file=sys.stderr)
        sys.exit(1)
    head = os.environ.get('FAKE_GH_HEAD') or subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True,
                                                             text=True, check=True).stdout.strip()
    print(json.dumps({{'number': 7, 'url': 'https://github.com/BehindTheMusicTree/agent-config-public/pull/7',
                      'headRefOid': head, 'baseRefName': 'main', 'isDraft': False}}))
elif args[:1] == ['api']:
    template = os.environ.get('FAKE_GH_TEMPLATE')
    if template is not None and args[-1].endswith('/contents/.github/pull_request_template.md'):
        print(template)
    else:
        print('gh: Not Found (HTTP 404)', file=sys.stderr)
        sys.exit(1)
else:
    print('unexpected call', args, file=sys.stderr)
    sys.exit(2)
'''


class OpenPRTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='open pr ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        remote = self.root / 'remote' / 'BehindTheMusicTree' / 'agent-config-public.git'
        remote.parent.mkdir(parents=True)
        self.git_in(self.root, 'init', '--bare', '-b', 'main', str(remote))
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-b', 'main')
        self.git('remote', 'add', 'origin', str(remote))
        self.commit('base')
        self.git('push', '-u', 'origin', 'main')
        self.git('checkout', '-b', 'feature/x')
        self.commit('change')
        self.git('push', '-u', 'origin', 'feature/x')
        self.body_path = Path(self.git('rev-parse', '--path-format=absolute', '--git-path', 'pr-description.md'))
        self.write_body(FULL_BODY)

        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        gh = bin_dir / 'gh'
        gh.write_text(FAKE_GH.replace('{python}', sys.executable).replace('{{', '{').replace('}}', '}'))
        gh.chmod(0o755)
        self.log = self.root / 'gh.log'
        self.env = {**os.environ, 'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', 'FAKE_GH_LOG': str(self.log)}
        for name in ('FAKE_GH_CREATE', 'FAKE_GH_VIEW', 'FAKE_GH_HEAD', 'FAKE_GH_TEMPLATE'):
            self.env.pop(name, None)

    def git_in(self, cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def git(self, *args):
        return self.git_in(self.repo, *args)

    def commit(self, message):
        (self.repo / f'{message}.txt').write_text(message)
        self.git('add', '.')
        self.git('-c', 'user.name=test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false',
                 'commit', '-m', message)

    def write_body(self, text):
        self.body_path.write_text(text, encoding='utf-8')

    def run_script(self, *extra, env=None, base='main'):
        command = [sys.executable, str(ROOT / 'scripts' / 'open-pr.py'), '--title', 'feat(pi): x', *extra]
        if '--help' not in extra:
            command += ['--base', base]
        return subprocess.run(command, cwd=self.repo, env=env or self.env, capture_output=True, text=True, timeout=120)

    def gh_calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]

    def create_calls(self):
        return [call for call in self.gh_calls() if call[:2] == ['pr', 'create']]

    def test_opens_the_pull_request_with_the_checked_body(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        creates = self.create_calls()
        self.assertEqual(len(creates), 1)
        create = creates[0]
        self.assertEqual(create[create.index('--body-file') + 1], str(self.body_path))
        self.assertEqual(create[create.index('--base') + 1], 'main')
        self.assertEqual(create[create.index('--head') + 1], 'feature/x')
        self.assertNotIn('--draft', create)
        self.assertEqual(json.loads(result.stdout)['number'], 7)

    def test_draft_is_passed_through(self):
        result = self.run_script('--draft')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--draft', self.create_calls()[0])

    def test_missing_section_is_refused_before_gh_runs(self):
        self.write_body(FULL_BODY.replace('## Screenshots\n\nContent for Screenshots.\n\n', ''))
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing section: ## Screenshots', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_empty_section_counts_as_missing(self):
        self.write_body(FULL_BODY.replace('## Issues\n\nContent for Issues.', '## Issues\n\n<!-- link the issue -->'))
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('empty section: ## Issues', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_headings_inside_comments_are_not_sections(self):
        body = FULL_BODY.replace('## Screenshots\n\nContent for Screenshots.\n\n',
                                 '<!--\n## Screenshots\n-->\n')
        self.write_body(body)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing section: ## Screenshots', result.stderr)

    def test_unmatched_backtick_does_not_open_code_across_a_comment_block(self):
        body = FULL_BODY.replace('## Screenshots\n\nContent for Screenshots.',
                                 'An unmatched `\n<!-- note with `\n## Screenshots\nHidden.\n-->')
        self.write_body(body)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing section: ## Screenshots', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_removing_a_comment_does_not_create_a_heading(self):
        self.write_body(FULL_BODY.replace('## Screenshots', '<!-- note -->## Screenshots'))
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing section: ## Screenshots', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_commented_template_headings_are_not_required(self):
        template = '## Summary\n\n<!-- optional section\n## Optional\n-->\n'
        self.write_body('## Summary\n\nDone.\n')
        result = self.run_script(env={**self.env, 'FAKE_GH_TEMPLATE': template})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_literal_comment_openers_in_code_do_not_hide_headings(self):
        for code in ('`<!--`', '`example\nliteral <!--`', '```html\n<!--\n```', '\n    <!--'):
            with self.subTest(code=code):
                self.write_body(FULL_BODY.replace('Content for Summary.', code)
                                .replace('Content for Risk.', '<!-- risk guidance -->\nContent for Risk.'))
                result = self.run_script()
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_headings_inside_code_blocks_are_not_sections(self):
        body = FULL_BODY.replace('## Screenshots\n\nContent for Screenshots.\n\n',
                                 '```markdown\n## Screenshots\n```\n\n')
        self.write_body(body)
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing section: ## Screenshots', result.stderr)

    def test_every_missing_section_is_listed_in_one_run(self):
        self.write_body(FULL_BODY.replace('## Issues\n\nContent for Issues.\n\n', '')
                        .replace('## Screenshots\n\nContent for Screenshots.\n\n', ''))
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing section: ## Issues', result.stderr)
        self.assertIn('missing section: ## Screenshots', result.stderr)
        self.assertLess(result.stderr.index('## Issues'), result.stderr.index('## Screenshots'))

    def test_missing_body_names_its_path(self):
        self.body_path.unlink()
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.body_path), result.stderr)
        self.assertIn('is missing', result.stderr)

    def test_empty_body_is_refused(self):
        self.write_body('  \n')
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('is empty', result.stderr)

    def test_unpushed_commits_are_refused(self):
        self.commit('local only')
        remote_head = self.git('rev-parse', 'origin/feature/x')
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'Push feature/x first: origin has {remote_head}', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_branch_missing_on_origin_is_refused(self):
        self.git('checkout', '-b', 'feature/y')
        self.commit('new branch')
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('Push feature/y first: origin has no such branch', result.stderr)

    def test_the_base_branch_itself_is_refused(self):
        result = self.run_script(base='feature/x')
        self.assertEqual(result.returncode, 1)
        self.assertIn('is the base feature/x', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_organization_template_sections_are_required(self):
        template = '## Summary\n\n<!-- what -->\n## Tests\n\n<!-- how -->\n'
        self.write_body('## Summary\n\nDone.\n')
        env = {**self.env, 'FAKE_GH_TEMPLATE': template}
        result = self.run_script(env=env)
        self.assertEqual(result.returncode, 1)
        self.assertIn('does not follow the PR template BehindTheMusicTree/.github:.github/pull_request_template.md',
                      result.stderr)
        self.assertIn('missing section: ## Tests', result.stderr)
        self.assertNotIn('## Summary', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_gh_failure_on_create_is_reported(self):
        result = self.run_script(env={**self.env, 'FAKE_GH_CREATE': 'fail'})
        self.assertEqual(result.returncode, 1)
        self.assertIn('gh pr create failed: GraphQL: something failed', result.stderr)
        self.assertFalse(any(call[:2] == ['pr', 'view'] for call in self.gh_calls()))

    def test_missing_url_after_create_is_reported(self):
        result = self.run_script(env={**self.env, 'FAKE_GH_CREATE': 'nourl'})
        self.assertEqual(result.returncode, 1)
        self.assertIn('printed no pull request URL', result.stderr)
        self.assertIn('gh pr list --head feature/x', result.stderr)

    def test_timeout_and_invalid_read_back_guidance(self):
        spec = importlib.util.spec_from_file_location('open_pr', ROOT / 'scripts' / 'open-pr.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        args = module.parse(['--base', 'main', '--title', 'feat(pi): x'])
        url = 'https://github.com/BehindTheMusicTree/agent-config-public/pull/7'
        created = subprocess.CompletedProcess('create', 0, stdout=url)
        cases = [([subprocess.TimeoutExpired('create', 300)], 'gh pr list --head feature/x', 'before retrying'),
                 ([created, subprocess.TimeoutExpired('view', 60)], url, 'do not run gh pr create again'),
                 ([created, subprocess.CompletedProcess('view', 0, stdout='not JSON')], url,
                  'do not run gh pr create again')]
        for responses, location, guidance in cases:
            with (self.subTest(responses=responses),
                  patch.object(module, 'git_output', side_effect=[str(self.repo), 'feature/x', str(self.body_path)]),
                  patch.object(module, 'load_pr_context'),
                  patch.object(module, 'template_for', return_value=('built-in', BUILTIN)),
                  patch.object(module, 'pushed_head', return_value='head'),
                  patch.object(module.subprocess, 'run', side_effect=responses) as run):
                with self.assertRaises(module.OpenPRError) as error:
                    module.open_pull_request(args)
                self.assertIn(location, str(error.exception))
                self.assertIn(guidance, str(error.exception))
                self.assertEqual(run.call_count, len(responses))

    def test_failed_read_back_keeps_the_url_and_stops(self):
        result = self.run_script(env={**self.env, 'FAKE_GH_VIEW': 'fail'})
        self.assertEqual(result.returncode, 1)
        url = 'https://github.com/BehindTheMusicTree/agent-config-public/pull/7'
        self.assertIn(url, result.stderr)
        self.assertIn('do not run gh pr create again', result.stderr)
        self.assertEqual(len(self.create_calls()), 1)

    def test_head_mismatch_after_create_is_reported(self):
        other = '0' * 40
        result = self.run_script(env={**self.env, 'FAKE_GH_HEAD': other})
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'has head {other}, HEAD is ', result.stderr)

    def test_dry_run_is_refused(self):
        result = self.run_script('--dry-run')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--dry-run is refused', result.stderr)
        self.assertEqual(self.create_calls(), [])

    def test_help_is_allowed_and_calls_nothing(self):
        result = self.run_script('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--base', result.stdout)
        self.assertEqual(self.gh_calls(), [])


if __name__ == '__main__':
    unittest.main()
