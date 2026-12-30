import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('pi_extension', ROOT / 'scripts/sync-pi-extension.py')
pi_extension = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_extension)

# Runs the extension against a fake Pi API: replays the listed events and prints what each handler returned.
HARNESS = '''
import { pathToFileURL } from "node:url";
const [extension, scenario] = process.argv.slice(2);
const steps = JSON.parse(scenario);
const handlers = {};
const pi = { on: (name, handler) => { (handlers[name] ??= []).push(handler); } };
(await import(pathToFileURL(extension).href)).default(pi);
const emit = async (name, event, ctx) => {
  let result;
  for (const handler of handlers[name] ?? []) result = (await handler(event, ctx)) ?? result;
  return result;
};
const out = [];
for (const step of steps) {
  if (step.now !== undefined) Date.now = () => step.now;
  const ctx = { cwd: step.cwd, sessionManager: { getBranch: () => step.branch ?? [] } };
  if (step.event === "before_agent_start") {
    const sections = step.sections ?? {};
    await emit("before_agent_start", { systemPromptOptions: { sections } }, ctx);
    out.push(sections);
  } else if (step.event === "tool") {
    const base = { toolName: step.tool, toolCallId: "c", input: step.input };
    await emit("tool_call", base, ctx);
    const content = [{ type: "text", text: "output" }];
    out.push(await emit("tool_result", { ...base, content, structuredContent: { k: 1 }, isError: !!step.isError }, ctx) ?? null);
  } else if (step.event === "tool_call") {
    out.push(await emit("tool_call", { toolName: step.tool, toolCallId: "c", input: step.input }, ctx) ?? null);
  } else {
    await emit(step.event, {}, ctx);
    out.push(null);
  }
}
// Lets the detached refresh scripts started by tool_call write their input.
await new Promise((resolve) => setTimeout(resolve, 300));
console.log(JSON.stringify(out));
'''


def node_command():
    """Return the node command that runs TypeScript, or None when node cannot strip types."""
    node = shutil.which('node')
    if not node:
        return None
    version = subprocess.run([node, '--version'], capture_output=True, text=True).stdout.strip().lstrip('v')
    major, minor = (int(part) for part in version.split('.')[:2])
    if (major, minor) >= (23, 6):
        return [node]
    if (major, minor) >= (22, 6):
        return [node, '--experimental-strip-types', '--no-warnings']
    return None


class PiExtensionAcrossReleasesTests(unittest.TestCase):
    # A session keeps the loaded extension until it reloads; its hook path must survive the release that rendered it.
    def test_the_graphify_hook_path_survives_the_removal_of_the_rendering_release(self):
        directory = tempfile.TemporaryDirectory(prefix='pi releases ')
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        sources = {}
        for name, owner, digit in [('old', 'public', 'a'), ('new', 'public', 'b'), ('private', 'private', 'c')]:
            sources[name] = base / 'releases/sources' / owner / (digit * 40)
            shutil.copytree(ROOT / 'scripts', sources[name] / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        spec = importlib.util.spec_from_file_location('remote_release_for_pi', ROOT / 'scripts/prepare-remote-release.py')
        remote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(remote)
        remote.publish_runtime(base, {'public': sources['old'], 'private': sources['private']})
        # The standalone script run from the active snapshot must agree with the profile install.
        shutil.copytree(ROOT / 'references', sources['old'] / 'references')
        command = [sys.executable, str(sources['old'] / 'scripts/sync-pi-extension.py'),
                   '--pi-home', str(base / 'pi'), '--source', str(sources['old'])]
        subprocess.run(command + ['--apply'], check=True, capture_output=True)
        subprocess.run(command + ['--check'], check=True, capture_output=True)
        self.assertIn(json.dumps(str(remote.runtime_roots(base)['public'] / pi_extension.SCRIPT)),
                      (base / 'pi/extensions' / pi_extension.NAME).read_text())
        rendered = pi_extension.render(remote.runtime_roots(base)['public'])
        [line] = [line for line in rendered.splitlines() if line.startswith('const SCRIPT = ')]
        remote.publish_runtime(base, {'public': sources['new'], 'private': sources['private']})
        shutil.rmtree(sources['old'])
        self.assertTrue(Path(json.loads(line.removeprefix('const SCRIPT = ').rstrip(';'))).is_file())


class PiExtensionTests(unittest.TestCase):
    def setUp(self):
        self.node = node_command()
        if not self.node:
            self.skipTest('node with TypeScript type stripping (22.6+) is not available')
        temp = tempfile.TemporaryDirectory(prefix='pi extension ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / 'repo'
        (self.repo / '.git').mkdir(parents=True)
        (self.repo / 'src').mkdir()
        (self.repo / 'graphify-out').mkdir()
        (self.repo / 'graphify-out/graph.json').write_text('{}')
        self.plain = self.root / 'plain'
        (self.plain / '.git').mkdir(parents=True)
        # The rendered extension spawns this stub instead of the real refresh script, which records its input.
        self.source = self.root / 'source'
        (self.source / 'scripts').mkdir(parents=True)
        shutil.copy(ROOT / pi_extension.NOTICE, self.source / pi_extension.NOTICE)
        stub = self.source / pi_extension.SCRIPT
        # Written under another name and renamed, so a poll never reads a partly written record.
        stub.write_text(f'#!/bin/sh\nif [ "$1" = --check ]; then case "$2" in *stale*) echo graph_status=stale;; *) if [ -f "$2/graphify-out/graph.json" ]; then echo graph_status=ready; else echo graph_status=unavailable; fi;; esac; exit 0; fi\ntmp="{self.root}/tmp.$$"\n{{ echo "$@"; cat; }} >"$tmp"\nmv "$tmp" "{self.root}/refresh.$$"\n')
        stub.chmod(0o755)
        self.extension = self.root / 'extension.ts'
        self.extension.write_text(pi_extension.render(self.source))
        self.harness = self.root / 'harness.mjs'
        self.harness.write_text(HARNESS)

    def run_steps(self, *steps):
        result = subprocess.run([*self.node, str(self.harness), str(self.extension), json.dumps(steps)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def search(self, command, cwd=None, **extra):
        return {'event': 'tool', 'tool': 'bash', 'cwd': str(cwd or self.root), 'input': {'command': command}, **extra}

    def test_system_section_only_in_a_repository_with_a_graph(self):
        with_graph, without_graph, stale = self.run_steps(
            {'event': 'before_agent_start', 'cwd': str(self.repo / 'src')},
            {'event': 'before_agent_start', 'cwd': str(self.plain)},
            {'event': 'before_agent_start', 'cwd': str(self.plain), 'sections': {'graphify': 'old', 'other': 'x'}})
        self.assertIn(f'The repository at {self.repo} has a graphify knowledge graph', with_graph['graphify'])
        self.assertIn("graphify query '<specific question>' --budget 800", with_graph['graphify'])
        self.assertIn('planning, diagnosing or reviewing', with_graph['graphify'])
        self.assertIn('reflects the local checkout', with_graph['graphify'])
        self.assertEqual(without_graph, {})
        self.assertEqual(stale, {'other': 'x'})

    def test_stale_graph_is_not_announced(self):
        stale = self.root / 'stale-repo'
        (stale / '.git').mkdir(parents=True)
        (stale / 'graphify-out').mkdir()
        (stale / 'graphify-out/graph.json').write_text('{}')
        (result,) = self.run_steps({'event': 'before_agent_start', 'cwd': str(stale)})
        self.assertEqual(result, {})

    def test_search_results_are_not_annotated(self):
        results = self.run_steps(
            {'event': 'session_start', 'cwd': str(self.repo)},
            self.search(f'cd "{self.repo}" && rg foo src'),
            self.search('git log | grep fix', cwd=self.repo),
            {'event': 'tool', 'tool': 'grep', 'cwd': str(self.repo), 'input': {'pattern': 'x', 'path': 'src'}},
            {'event': 'tool', 'tool': 'find', 'cwd': str(self.repo), 'input': {'pattern': '*.py'}})
        self.assertEqual(results, [None] * 5)

    def refreshes(self, expected):
        """Wait for the detached refresh scripts to record their input; return the records, sorted."""
        # The scripts are detached, so their output is polled rather than read once.
        for _ in range(100):
            if len(list(self.root.glob('refresh.*'))) >= expected:
                break
            time.sleep(0.05)
        time.sleep(0.3)
        paths = list(self.root.glob('refresh.*'))
        self.assertEqual(len(paths), expected)
        return sorted(path.read_text().split('\n', 1) for path in paths)

    def test_tool_calls_are_forwarded_to_the_refresh_script(self):
        self.run_steps({'event': 'tool', 'tool': 'read', 'cwd': str(self.repo), 'input': {'path': 'src/b.py'}},
                       {'event': 'tool', 'tool': 'bash', 'cwd': str(self.plain), 'input': {'command': 'ls'}},
                       {'event': 'tool', 'tool': 'write', 'cwd': str(self.repo), 'input': {'path': 'src/c.py'}},
                       {'event': 'tool', 'tool': 'edit', 'cwd': str(self.root), 'input': {'path': 'x.txt'}},
                       {'event': 'tool', 'tool': 'edit', 'cwd': str(self.repo), 'input': {}},
                       {'event': 'tool', 'tool': 'bash', 'cwd': str(self.root), 'input': {'command': 'ls'}})
        self.assertEqual(self.refreshes(2), sorted([
            ['--client pi', json.dumps({'cwd': str(self.repo), 'tool_name': 'Read', 'tool_input': {'file_path': 'src/b.py'}}, separators=(',', ':'))],
            ['--client pi', json.dumps({'cwd': str(self.plain), 'tool_name': 'Bash', 'tool_input': {}}, separators=(',', ':'))],
        ]))

    def test_refresh_is_throttled_per_repository_and_reopened_by_edits(self):
        link = self.root / 'link'
        link.symlink_to(self.repo)
        self.run_steps(
            {'event': 'tool', 'tool': 'read', 'cwd': str(self.repo), 'input': {'path': 'src/a.py'}, 'now': 0},
            {'event': 'tool', 'tool': 'grep', 'cwd': str(self.repo), 'input': {'pattern': 'x', 'path': 'src'}, 'now': 1000},
            {'event': 'tool', 'tool': 'bash', 'cwd': str(self.plain), 'input': {'command': 'ls'}, 'now': 1000},
            {'event': 'tool', 'tool': 'edit', 'cwd': str(self.repo), 'input': {}, 'now': 1500},
            {'event': 'tool', 'tool': 'read', 'cwd': str(self.repo), 'input': {'path': 'src/a.py'}, 'now': 1600},
            {'event': 'tool', 'tool': 'edit', 'cwd': str(self.repo), 'input': {'path': 'src/a.py'}, 'now': 2000},
            {'event': 'tool', 'tool': 'read', 'cwd': str(self.repo), 'input': {'path': 'src/a.py'}, 'now': 3000},
            {'event': 'tool', 'tool': 'find', 'cwd': str(self.repo), 'input': {'pattern': '*.py'}, 'now': 20000},
            {'event': 'tool', 'tool': 'ls', 'cwd': str(self.repo), 'input': {}, 'now': 33000},
            {'event': 'tool', 'tool': 'bash', 'cwd': str(link), 'input': {'command': 'ls'}, 'now': 34000})
        records = self.refreshes(4)
        self.assertEqual(sorted(json.loads(record)['tool_name'] for _, record in records),
                         ['Bash', 'Glob', 'Read', 'Read'])

    def test_missing_notice_fails_fast(self):
        (self.source / pi_extension.NOTICE).unlink()
        with self.assertRaisesRegex(ValueError, 'Missing graphify notice'):
            pi_extension.prepare(self.root / 'pi', self.source)


if __name__ == '__main__':
    unittest.main()


BLOCKED_WORKTREE_COMMANDS = [
    # The incident: cleanup chained with a raw add, which the helper never sees.
    'cd repo && git worktree remove ../old && git worktree add -b feature/x ../repo-x origin/develop 2>&1 | tail -1',
    'git worktree add ../x -b feature/x origin/main',
    'git -C "/path with space/repo" worktree add .worktrees/x',
    '/usr/bin/git --no-pager worktree add x',
    'git -c core.x=1 --git-dir=.git worktree -v add x',
    'git status; git worktree add x',
    'git status || git worktree add x',
    'git status\ngit worktree add x',
    'env FOO=1 git worktree add x',
    "bash -c 'git worktree add x'",
    'eval "git worktree add x"',
    '(git worktree add x)',
    'echo $(git worktree add x)',
    'echo "$(git worktree add x)"',
    'echo `git worktree add x`',
    'x=$(git worktree add x)',
    'git worktree add x # note',
    'for b in a b; do git worktree add ../$b $b; done',
    'while read b; do git worktree add ../$b; done',
    'if true; then git worktree add x; fi',
    'if a; then b; else git worktree add x; fi',
    '{ git worktree add x; }',
    '! git worktree add x',
    'f() { git worktree add x; }; f',
    'env -u FOO git worktree add x',
    'env -C /tmp git worktree add x',
    'env --chdir=/tmp git worktree add x',
    'exec -a name git worktree add x',
    'if true; then\
 git worktree add x; fi',
    'true &&\
if git worktree add x; then :; fi',
    'env -P /usr/bin git worktree add x',
    'env -a foo git worktree add x',
    'env -uSHELL git worktree add x',
    'env -uS git worktree add x',
    'env -CSrc git worktree add x',
    "cat <<\\EOF\nfoo\nEOF\ngit worktree add x",
    "cat <<E'O'F\nfoo\nEOF\ngit worktree add x",
    'cat <<"a\\\\b"\nx\na\\b\ngit worktree add y',
    "cat <<\"a'b\"\nx\na'b\ngit worktree add y",
    'echo $(case x in x) git worktree add y;; esac)',
    'function f { git worktree add y; }',
    'git --attr-source x worktree add p',
    'env -iS "git worktree add x"',
    'env -S "sh -c \'git worktree add x\'"',
    "echo $'it\\'s'; git worktree add x",
    # env -S: the words after its string follow the split words (#352).
    "env -S 'git worktree' add x",
    "env -S'git' worktree add x",
    "env --split-string 'git worktree' add x",
    "env --split-string='-i git' worktree add x",
    "env -S 'FOO=1 -u BAR' git worktree add x",
    # Grouped env options whose last letter takes the next word (#353).
    'env -iu FOO git worktree add x',
    'env -0iC /tmp git worktree add x',
    'env - git worktree add x',
    'time -pf %e git worktree add x',
    # A line continuation inside double quotes (#354).
    'bash -c "git worktree \\\nadd x"',
    'eval "git \\\nworktree add x"',
    # ANSI-C and locale-translated heredoc delimiters and words (#355).
    "cat <<$'EOF'\nfoo\nEOF\ngit worktree add x",
    "cat <<$'E\\x4fF'\nfoo\nEOF\ngit worktree add x",
    'cat <<$"EOF"\nfoo\nEOF\ngit worktree add x',
    '$"git" worktree add x',
    "$'\\x67it' worktree add x",
    "$'\\u0067it' worktree add x",
    # Abbreviated GNU long options hide no wrapped command (#360).
    "env --split='git worktree add x'",
    "env --spl 'git worktree' add x",
    'env --un FOO git worktree add x',
    'env --chd /tmp git worktree add x',
    'env --arg foo git worktree add x',
    'time --o f git worktree add x',
    # env -S escapes: \\_ separates words and \\c ends the string (#361).
    "env -S 'git\\_worktree\\_add\\_x'",
    "env -S 'git worktree\\_add x'",
    "env -S 'git\\cignored' worktree add x",
    # A NUL ends an ANSI-C word, so the word is git (#362).
    "$'git\\0x' worktree add x",
    "$'gi\\0x't worktree add x",
    "cat <<$'EOF\\0x'\nfoo\nEOF\ngit worktree add x",
    # An unquoted # that starts a word comments out the rest of env -S; the words after -S still run.
    "env -S '#c' git worktree add x",
    "env -S'# c' git worktree add x",
    "env -S 'FOO=1 #c' git worktree add x",
    # Double quotes decode \\n, and inside single quotes only \\' and \\\\ are escapes.
    "env -S 'sh -c \"true\\ngit worktree add x\"'",
    "env -S 'sh -c \"true\\n#c\\ngit worktree add x\"'",
    "env -S \"FOO='\\\\'' git worktree add x\"",
    "$'\\U00000067it' worktree add x",
    "cat <<$'E\\u004fF'\nfoo\nEOF\ngit worktree add x",
]

ALLOWED_WORKTREE_COMMANDS = [
    'git worktree list --porcelain',
    'git worktree remove ../old',
    'git worktree prune',
    '"$ROOT/scripts/new-worktree-setup.sh" fix/x origin/main',
    "echo 'git worktree add ../x'",
    'echo "git worktree add ../x"',
    'rg "git worktree add" scripts',
    'git status # git worktree add x',
    'gh pr comment 1 --body "$(cat <<\'EOF\'\nUse git worktree add ../x\nEOF\n)"',
    'cat <<EOF\ngit worktree add x\nEOF',
    "cat <<'EOF'\n$(git worktree add x)\nEOF",
    'bash -c \'echo "git worktree add x"\'',
    'echo then git worktree add x',
    'for b in git worktree add; do echo "$b"; done',
    'env -u git worktree add x',
    'env -iu git worktree add x',
    "env -S 'echo' git worktree add x",
    'bash -c "echo \\\\\ngit worktree add x"',
    "cat <<$'EOF'\ngit worktree add x\nEOF",
    'command -v git worktree add x',
    'x=$(cat <<\'EOF\'\n1) git worktree add is blocked\nEOF\n)',
    # Unknown ANSI-C escapes keep their backslash, so the word is not git.
    "$'g\\it' worktree add x",
    # Abbreviated long options followed by a non-git command (#360).
    "env --split='echo git worktree add' x",
    'env --arg=foo echo ok',
    'time --o f echo git worktree add x',
    # A quoted \\_ stays one word, which is not git (#361).
    "env -S '\"git\\_worktree\" add x'",
    # A NUL ends the ANSI-C word, but the following text joins it (#362).
    "$'git\\0x'other worktree add x",
    # A # inside a word is literal, and \\n is a character, not a separator (#361).
    "env -S 'x#y' git worktree add x",
    "env -S 'git\\nworktree add x'",
]


BLOCKED_PR_COMMANDS = [
    'gh pr create',
    'gh pr new --fill',
    'gh pr create --dry-run',
    'gh -R o/r pr create',
    'gh pr -R o/r create',
    'url=$(gh pr create -t x)',
    "bash -c 'gh pr create'",
    'env GH_TOKEN=x gh pr create',
    'git push && gh pr create',
]

ALLOWED_PR_COMMANDS = [
    'gh pr view 1',
    'gh pr edit 1 --body-file x',
    'gh pr list --search create',
    'gh pr create --help',
    'rg "gh pr create" skills',
    'python3 "$ROOT/scripts/open-pr.py" --base main --title x',
]


class CommandGuardTests(unittest.TestCase):
    def setUp(self):
        self.node = node_command()
        if not self.node:
            self.skipTest('node with TypeScript type stripping (22.6+) is not available')
        temp = tempfile.TemporaryDirectory(prefix='worktree guard ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.extension = self.root / 'guard.ts'
        self.extension.write_text(pi_extension.render_command_guard())
        self.harness = self.root / 'harness.mjs'
        self.harness.write_text(HARNESS)

    def verdicts(self, *commands, tool='bash'):
        steps = [{'event': 'tool_call', 'tool': tool, 'input': {'command': c} if isinstance(c, str) else c} for c in commands]
        result = subprocess.run([*self.node, str(self.harness), str(self.extension), json.dumps(steps)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_raw_worktree_add_is_blocked_before_it_runs(self):
        for command, verdict in zip(BLOCKED_WORKTREE_COMMANDS, self.verdicts(*BLOCKED_WORKTREE_COMMANDS)):
            with self.subTest(command=command):
                self.assertTrue(verdict and verdict.get('block'), verdict)
                self.assertIn('new-worktree-setup.sh', verdict['reason'])

    def test_listing_removal_helper_and_quoted_mentions_are_allowed(self):
        for command, verdict in zip(ALLOWED_WORKTREE_COMMANDS, self.verdicts(*ALLOWED_WORKTREE_COMMANDS)):
            with self.subTest(command=command):
                self.assertIsNone(verdict)

    def test_raw_pr_create_is_blocked_and_the_checked_script_is_allowed(self):
        for command, verdict in zip(BLOCKED_PR_COMMANDS, self.verdicts(*BLOCKED_PR_COMMANDS)):
            with self.subTest(command=command):
                self.assertTrue(verdict and verdict.get('block'), verdict)
                self.assertIn('open-pr.py', verdict['reason'])
        for command, verdict in zip(ALLOWED_PR_COMMANDS, self.verdicts(*ALLOWED_PR_COMMANDS)):
            with self.subTest(command=command):
                self.assertIsNone(verdict)

    def test_only_bash_and_string_commands_are_inspected(self):
        results = self.verdicts({'command': 'git worktree add x'}, tool='read')
        self.assertEqual(results, [None])
        self.assertEqual(self.verdicts({'path': 'x'}, {'command': 7}), [None, None])
