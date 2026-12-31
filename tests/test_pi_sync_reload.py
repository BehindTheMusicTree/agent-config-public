import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('pi_extension', ROOT / 'scripts/sync-pi-extension.py')
pi_extension = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_extension)

# Runs the rendered extension against a fake Pi API. Each step drives one session; the harness prints the counts of
# messages sent, reloads and notices after every step, so a test can assert what happened when.
HARNESS = '''
import { pathToFileURL } from "node:url";
import { writeFileSync } from "node:fs";
const [extension, scenario] = process.argv.slice(2);
const steps = JSON.parse(scenario);
const handlers = {};
let command;
const sent = [];
const notices = [];
const reloads = [];
const pi = {
  on: (name, handler) => { (handlers[name] ??= []).push(handler); },
  registerCommand: (name, options) => { command = options.handler; },
  sendUserMessage: (text, options) => { sent.push([text, options]); },
};
const url = pathToFileURL(extension).href;
let factory = (await import(url)).default;
const replaceSession = () => {
  for (const name of Object.keys(handlers)) delete handlers[name];
  factory(pi);
};
replaceSession();
const state = { mode: "tui", idle: true, pending: false, fail: false, swallow: false };
const ctx = () => ({
  mode: state.mode,
  isIdle: () => state.idle,
  hasPendingMessages: () => state.pending,
  ui: { notify: (message, level) => notices.push([message, level]) },
  // A reload that happens shuts the session down. `swallow` simulates a refusal: a response started while the reload
  // launched, so Pi reports it itself ("Wait for the current response") and resolves without shutting down.
  reload: async () => {
    reloads.push("reload");
    if (state.fail) throw new Error("boom");
    if (!state.swallow) await emit("session_shutdown", {});
  },
});
const emit = async (name, event) => { for (const handler of handlers[name] ?? []) await handler(event, ctx()); };
const out = [];
for (const step of steps) {
  if (step.op === "set") Object.assign(state, step.state);
  else if (step.op === "write") writeFileSync(step.file, step.token);
  else if (step.op === "start") await emit("session_start", {});
  // Pi reuses the factory for a handoff in the same directory, but reimports the module on reload.
  else if (step.op === "replace") replaceSession();
  else if (step.op === "reimport") { factory = (await import(`${url}?reload`)).default; replaceSession(); }
  else if (step.op === "settle") await emit("agent_settled", {});
  else if (step.op === "shutdown") await emit("session_shutdown", {});
  else if (step.op === "prompt_start") await emit("ui_prompt_start", { reason: "ui_prompt", kind: "input" });
  else if (step.op === "prompt_end") await emit("ui_prompt_end", {});
  else if (step.op === "wait") await new Promise((resolve) => setTimeout(resolve, step.ms));
  else if (step.op === "run") {
    // Pi dispatches a sent extension command as a command, with the command context.
    for (const [text] of sent.splice(0)) if (text === "/agent-config-sync-reload") await command("", ctx());
  }
  out.push({ sent: sent.length, reloads: reloads.length, notices: notices.length });
}
console.log(JSON.stringify({ steps: out, sent, reloads, notices }));
'''


def node_command():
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


class PiSyncReloadTests(unittest.TestCase):
    def setUp(self):
        self.node = node_command()
        if not self.node:
            self.skipTest('node with TypeScript type stripping (22.6+) is not available')
        temp = tempfile.TemporaryDirectory(prefix='pi sync reload ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.pi_home = self.root / 'pi'
        self.pi_home.mkdir()
        self.token = self.pi_home / pi_extension.RELOAD_TOKEN
        self.harness = self.root / 'harness.mjs'
        self.harness.write_text(HARNESS)

    def extension(self, poll_ms=None):
        """Render the extension; a short poll keeps the timer tests fast without changing the rendered logic."""
        text = pi_extension.render_reload(self.pi_home)
        if poll_ms is not None:
            text = text.replace('const POLL_MS = 5_000;', f'const POLL_MS = {poll_ms};')
        path = self.root / 'extension.ts'
        path.write_text(text)
        return path

    def run_steps(self, *steps, poll_ms=None):
        result = subprocess.run([*self.node, str(self.harness), str(self.extension(poll_ms)), json.dumps(steps)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def write(self, token):
        return {'op': 'write', 'file': str(self.token), 'token': token}

    def test_idle_session_reloads_once_when_the_token_changes(self):
        result = self.run_steps({'op': 'start'}, self.write('a\n'), {'op': 'settle'}, {'op': 'run'},
                                {'op': 'settle'})
        self.assertEqual(result['steps'], [
            {'sent': 0, 'reloads': 0, 'notices': 0},
            {'sent': 0, 'reloads': 0, 'notices': 0},
            {'sent': 1, 'reloads': 0, 'notices': 0},
            {'sent': 0, 'reloads': 1, 'notices': 0},
            {'sent': 0, 'reloads': 1, 'notices': 0},
        ])
        self.assertEqual(result['sent'], [])
        self.assertEqual(result['steps'][2], {'sent': 1, 'reloads': 0, 'notices': 0})

    def test_sent_command_is_an_extension_command_without_a_model_turn(self):
        result = self.run_steps({'op': 'start'}, self.write('a'), {'op': 'settle'})
        self.assertEqual(result['sent'], [['/agent-config-sync-reload', {'expandPromptTemplates': True}]])

    def test_busy_session_waits_for_the_run_to_settle_and_coalesces_tokens(self):
        result = self.run_steps({'op': 'start'}, {'op': 'set', 'state': {'idle': False}}, self.write('a'),
                                {'op': 'settle'}, self.write('b'), {'op': 'settle'},
                                {'op': 'set', 'state': {'idle': True}}, {'op': 'settle'})
        self.assertEqual([step['sent'] for step in result['steps']], [0, 0, 0, 0, 0, 0, 0, 1])

    def test_pending_messages_defer_the_reload(self):
        result = self.run_steps({'op': 'start'}, {'op': 'set', 'state': {'pending': True}}, self.write('a'),
                                {'op': 'settle'}, {'op': 'set', 'state': {'pending': False}}, {'op': 'settle'})
        self.assertEqual([step['sent'] for step in result['steps']], [0, 0, 0, 0, 0, 1])

    def test_open_prompt_defers_the_reload_until_it_ends(self):
        result = self.run_steps({'op': 'start'}, {'op': 'prompt_start'}, self.write('a'), {'op': 'settle'},
                                {'op': 'run'}, {'op': 'wait', 'ms': 100}, {'op': 'prompt_end'}, {'op': 'settle'})
        self.assertEqual([step['sent'] for step in result['steps']], [0, 0, 0, 0, 0, 0, 0, 1])
        self.assertEqual(result['steps'][-2]['reloads'], 0)

    def test_command_that_finds_the_session_busy_defers_without_consuming_the_token(self):
        result = self.run_steps({'op': 'start'}, self.write('a'), {'op': 'settle'},
                                {'op': 'set', 'state': {'idle': False}}, {'op': 'run'},
                                {'op': 'set', 'state': {'idle': True}}, {'op': 'settle'})
        self.assertEqual(result['steps'][2], {'sent': 1, 'reloads': 0, 'notices': 0})
        self.assertEqual(result['steps'][4], {'sent': 0, 'reloads': 0, 'notices': 0})
        self.assertEqual(result['steps'][-1], {'sent': 1, 'reloads': 0, 'notices': 0})

    def test_command_run_after_shutdown_does_not_reload_the_replaced_session(self):
        result = self.run_steps({'op': 'start'}, self.write('a'), {'op': 'settle'}, {'op': 'shutdown'}, {'op': 'run'})
        self.assertEqual(result['steps'][-1], {'sent': 0, 'reloads': 0, 'notices': 0})

    def test_idle_session_is_reloaded_by_the_poll_without_an_event(self):
        result = self.run_steps({'op': 'start'}, self.write('a'), {'op': 'wait', 'ms': 200}, poll_ms=20)
        self.assertEqual(result['steps'][-1]['sent'], 1)

    def test_session_without_a_token_at_start_reloads_when_one_is_written(self):
        result = self.run_steps({'op': 'start'}, {'op': 'settle'}, self.write('first'), {'op': 'settle'})
        self.assertEqual([step['sent'] for step in result['steps']], [0, 0, 0, 1])

    def test_extension_loaded_on_the_current_token_does_not_reload(self):
        self.token.write_text('a')
        result = self.run_steps({'op': 'start'}, {'op': 'settle'}, {'op': 'wait', 'ms': 150}, poll_ms=20)
        self.assertEqual(result['steps'][-1]['sent'], 0)

    def test_session_replaced_after_a_sync_reloads_the_code_loaded_before_it(self):
        self.token.write_text('a')
        result = self.run_steps({'op': 'start'}, self.write('b'), {'op': 'shutdown'}, {'op': 'replace'},
                                {'op': 'start'}, {'op': 'settle'}, {'op': 'run'}, {'op': 'settle'})
        self.assertEqual(result['steps'][-1], {'sent': 0, 'reloads': 1, 'notices': 0})

    def test_reloaded_extension_does_not_reload_again(self):
        self.token.write_text('a')
        result = self.run_steps({'op': 'start'}, self.write('b'), {'op': 'shutdown'}, {'op': 'reimport'},
                                {'op': 'start'}, {'op': 'settle'})
        self.assertEqual(result['steps'][-1]['sent'], 0)

    def test_non_interactive_session_never_reloads(self):
        result = self.run_steps({'op': 'set', 'state': {'mode': 'print'}}, {'op': 'start'}, self.write('a'),
                                {'op': 'settle'}, {'op': 'wait', 'ms': 150}, poll_ms=20)
        self.assertEqual(result['steps'][-1]['sent'], 0)

    def test_failed_reload_is_reported_once_and_not_retried_until_the_token_changes(self):
        result = self.run_steps({'op': 'start'}, self.write('a'), {'op': 'settle'},
                                {'op': 'set', 'state': {'fail': True}}, {'op': 'run'}, {'op': 'settle'},
                                {'op': 'set', 'state': {'fail': False}}, {'op': 'settle'}, self.write('b'),
                                {'op': 'settle'})
        self.assertEqual(result['steps'][4], {'sent': 0, 'reloads': 1, 'notices': 1})
        self.assertEqual(result['steps'][-1]['sent'], 1)
        self.assertEqual(result['steps'][-1]['notices'], 1)
        self.assertIn('Reload after sync failed', result['notices'][0][0])
        self.assertEqual(result['notices'][0][1], 'error')

    def test_reload_refused_when_a_response_starts_is_retried_until_it_happens(self):
        result = self.run_steps({'op': 'start'}, self.write('a'), {'op': 'set', 'state': {'swallow': True}},
                                {'op': 'settle'}, {'op': 'run'}, {'op': 'settle'},
                                {'op': 'set', 'state': {'swallow': False}}, {'op': 'run'}, {'op': 'settle'})
        self.assertEqual(result['steps'][4], {'sent': 0, 'reloads': 1, 'notices': 0})
        self.assertEqual(result['steps'][5], {'sent': 1, 'reloads': 1, 'notices': 0})
        self.assertEqual(result['steps'][-1], {'sent': 0, 'reloads': 2, 'notices': 0})

    def test_shutdown_stops_the_poll(self):
        result = self.run_steps({'op': 'start'}, {'op': 'shutdown'}, self.write('a'), {'op': 'wait', 'ms': 150},
                                poll_ms=20)
        self.assertEqual(result['steps'][-1]['sent'], 0)

    def test_publish_replaces_the_token_each_time_and_refuses_unmanaged_paths(self):
        pi_extension.publish_reload(self.pi_home)
        first = self.token.read_text()
        pi_extension.publish_reload(self.pi_home)
        self.assertNotEqual(self.token.read_text(), first)
        self.assertEqual(sorted(path.name for path in self.pi_home.iterdir()), [pi_extension.RELOAD_TOKEN])
        self.token.unlink()
        self.token.mkdir()
        with self.assertRaisesRegex(ValueError, 'Refusing to replace unmanaged reload token'):
            pi_extension.publish_reload(self.pi_home)

    def test_prepare_ships_the_reload_extension_with_its_marker(self):
        changes = pi_extension.prepare(self.pi_home, ROOT)
        names = {path.name for path, _, _ in changes}
        self.assertIn(pi_extension.RELOAD_NAME, names)
        rendered = next(after['text'] for changed, _, after in changes if changed.name == pi_extension.RELOAD_NAME)
        self.assertTrue(rendered.startswith(pi_extension.RELOAD_MARKER))
        self.assertIn(json.dumps(str(self.token)), rendered)


if __name__ == '__main__':
    unittest.main()
