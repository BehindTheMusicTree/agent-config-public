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
        stub.write_text(f'#!/bin/sh\ntmp="{self.root}/tmp.$$"\n{{ echo "$@"; cat; }} >"$tmp"\nmv "$tmp" "{self.root}/refresh.$$"\n')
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

    def nudge(self, result):
        self.assertIsNotNone(result)
        self.assertEqual(result['content'][0], {'type': 'text', 'text': 'output'})
        self.assertEqual(result['structuredContent'], {'k': 1})
        return result['content'][1]['text']

    def test_system_section_only_in_a_repository_with_a_graph(self):
        with_graph, without_graph, stale = self.run_steps(
            {'event': 'before_agent_start', 'cwd': str(self.repo / 'src')},
            {'event': 'before_agent_start', 'cwd': str(self.plain)},
            {'event': 'before_agent_start', 'cwd': str(self.plain), 'sections': {'graphify': 'old', 'other': 'x'}})
        self.assertIn(f'The repository at {self.repo} has a graphify knowledge graph', with_graph['graphify'])
        self.assertIn("graphify query '<specific question>' --budget 800", with_graph['graphify'])
        self.assertEqual(without_graph, {})
        self.assertEqual(stale, {'other': 'x'})

    def test_first_search_in_a_graph_repository_is_nudged_once(self):
        first, second = self.run_steps(self.search(f'cd "{self.repo}" && rg foo src'), self.search(f"cd '{self.repo}'; rg bar"))
        text = self.nudge(first)
        self.assertIn(f'[agent-config graphify] Note from the agent-config Pi extension, not from the command output: {self.repo} has a graphify knowledge graph', text)
        self.assertIn('rg/Read for function bodies', text)
        self.assertIsNone(second)

    def test_session_that_already_ran_graphify_is_not_nudged(self):
        results = self.run_steps(self.search(f'cd "{self.repo}" && graphify query "x"'), self.search('rg foo', cwd=self.repo))
        self.assertEqual(results, [None, None])
        # A quote directly before graphify does not count as using it.
        self.nudge(self.run_steps(self.search('rg "graphify query" src', cwd=self.repo))[0])

    def test_non_search_errors_and_repositories_without_graph_are_not_nudged(self):
        results = self.run_steps(
            self.search('ls src', cwd=self.repo),
            self.search('git log --oneline', cwd=self.repo),
            self.search('rg foo', cwd=self.repo, isError=True),
            self.search('rg foo', cwd=self.plain),
            {'event': 'tool', 'tool': 'read', 'cwd': str(self.repo), 'input': {'path': 'src/a.py'}},
            {'event': 'tool', 'tool': 'grep', 'cwd': str(self.root), 'input': {'pattern': 'x', 'path': 'repo/src'}})
        self.assertEqual(results[:5], [None] * 5)
        self.assertIn(str(self.repo), self.nudge(results[5]))

    def test_piped_grep_and_find_tool_count_as_searches(self):
        piped, = self.run_steps(self.search('git log | grep fix', cwd=self.repo))
        self.nudge(piped)
        found, = self.run_steps({'event': 'tool', 'tool': 'find', 'cwd': str(self.repo), 'input': {'pattern': '*.py'}})
        self.nudge(found)

    def test_resumed_session_state_is_rebuilt_from_its_branch(self):
        nudged = [{'type': 'message', 'message': {'role': 'toolResult', 'content': [
            {'type': 'text', 'text': 'out\n[agent-config graphify] earlier'}]}}]
        used = [{'type': 'message', 'message': {'role': 'assistant', 'content': [
            {'type': 'toolCall', 'name': 'bash', 'arguments': {'command': 'graphify explain x'}}]}}]
        for branch in (nudged, used):
            results = self.run_steps({'event': 'session_start', 'cwd': str(self.repo), 'branch': branch},
                                     self.search('rg foo', cwd=self.repo))
            self.assertEqual(results, [None, None])
        _, fresh = self.run_steps({'event': 'session_start', 'cwd': str(self.repo), 'branch': []},
                                  self.search('rg foo', cwd=self.repo))
        self.nudge(fresh)

    def test_tool_calls_are_forwarded_to_the_refresh_script(self):
        self.run_steps({'event': 'tool', 'tool': 'read', 'cwd': '/work', 'input': {'path': 'a/b.py'}},
                       {'event': 'tool', 'tool': 'bash', 'cwd': '/work', 'input': {'command': 'ls'}},
                       {'event': 'tool', 'tool': 'write', 'cwd': '/work', 'input': {'path': 'x'}})
        # The refresh scripts are detached, so their output is polled rather than read once.
        for _ in range(100):
            if len(list(self.root.glob('refresh.*'))) == 2:
                break
            time.sleep(0.05)
        received = sorted(path.read_text().split('\n', 1) for path in self.root.glob('refresh.*'))
        self.assertEqual(received, sorted([
            ['--client pi', json.dumps({'cwd': '/work', 'tool_name': 'Read', 'tool_input': {'file_path': 'a/b.py'}}, separators=(',', ':'))],
            ['--client pi', json.dumps({'cwd': '/work', 'tool_name': 'Bash', 'tool_input': {}}, separators=(',', ':'))],
        ]))

    def test_missing_notice_fails_fast(self):
        (self.source / pi_extension.NOTICE).unlink()
        with self.assertRaisesRegex(ValueError, 'Missing graphify notice'):
            pi_extension.prepare(self.root / 'pi', self.source)


if __name__ == '__main__':
    unittest.main()
