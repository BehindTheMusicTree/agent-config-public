import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('pi_extension', ROOT / 'scripts/sync-pi-extension.py')
pi_extension = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_extension)

TYPE = 'agent-config-handoff'
COMMAND = 'agent-config-handoff'
MODEL = 'anthropic/claude-haiku-5-5'
INSTRUCTION = "Reprends depuis le récap d'hier."
OFFER_SETTINGS = '{"handoffOfferContextTokens": 71000, "heavyModels": ["opus"]}'

# Stand-in for the Pi package: the SessionManager parts the extension uses, with Pi's header and entry shapes.
FAKE_PACKAGE = '{"name": "@earendil-works/pi-coding-agent", "type": "module", "exports": "./index.mjs"}\n'
FAKE_INDEX = r'''import { randomUUID } from "node:crypto";
import { join } from "node:path";

export class SessionManager {
  constructor(cwd, dir, options) {
    this.cwd = cwd;
    this.dir = dir;
    this.id = randomUUID();
    this.parentSession = options?.parentSession;
    this.entries = [];
  }
  static create(cwd, sessionDir, options) {
    return new SessionManager(cwd, sessionDir ?? join(process.env.FAKE_PI_HOME, "sessions", cwd.replace(/[/\\:]/g, "-")), options);
  }
  getCwd() { return this.cwd; }
  getSessionDir() { return this.dir; }
  getSessionFile() { return join(this.dir, `${this.id}.jsonl`); }
  getHeader() {
    return { type: "session", version: 3, id: this.id, timestamp: "2026-01-01T00:00:00.000Z", cwd: this.cwd, parentSession: this.parentSession };
  }
  getEntries() { return this.entries; }
  appendCustomEntry(customType, data) {
    const id = randomUUID().slice(0, 8);
    this.entries.push({ type: "custom", id, parentId: this.entries.at(-1)?.id ?? null, timestamp: "2026-01-01T00:00:00.000Z", customType, data });
    return id;
  }
}
'''

# Runs the extension against a fake Pi API. Each step is an event, a command, or a parseLaunch call; the output is
# the list of Pi calls and UI messages each step made.
HARNESS = r'''
import { pathToFileURL } from "node:url";
import { SessionManager } from "@earendil-works/pi-coding-agent";

const [extension, scenario] = process.argv.slice(2);
const steps = JSON.parse(scenario);
const handlers = {};
const commands = {};
const log = [];
const state = { thinking: "off", setModelOk: true };
const pi = {
  on: (name, handler) => { (handlers[name] ??= []).push(handler); },
  registerCommand: (name, spec) => { commands[name] = spec; },
  appendEntry: (customType, data) => { log.push(["appendEntry", customType, data]); },
  sendUserMessage: (text, options) => { log.push(["sendUserMessage", text, options ?? null]); },
  getThinkingLevel: () => state.thinking,
  setThinkingLevel: (level) => { state.thinking = level; log.push(["setThinkingLevel", level]); },
  setModel: async (model) => { log.push(["setModel", `${model.provider}/${model.id}`]); return state.setModelOk; },
};
const extensionModule = await import(pathToFileURL(extension).href);
extensionModule.default(pi);

function context(step) {
  const branch = step.branch ?? [];
  const models = step.models ?? [MODEL_DEFAULT];
  return {
    cwd: step.cwd,
    hasUI: step.hasUI ?? true,
    model: { provider: "anthropic", id: "claude-opus-5-5" },
    getContextUsage: () => (step.tokens === undefined ? undefined : { tokens: step.tokens, contextWindow: 200000, percent: null }),
    sessionManager: {
      getBranch: () => branch,
      getLeafId: () => branch.at(-1)?.id ?? null,
      getSessionFile: () => step.sessionFile,
      getSessionDir: () => step.sessionDir ?? SessionManager.create(step.cwd).getSessionDir(),
      getCwd: () => step.cwd,
    },
    modelRegistry: {
      find: (provider, id) => (models.includes(`${provider}/${id}`) ? { provider, id } : undefined),
    },
    ui: {
      confirm: async (title, message) => { log.push(["confirm", title, message]); return step.confirm ?? true; },
      notify: (message, level) => { log.push(["notify", message, level ?? "info"]); },
    },
    switchSession: async (path, options) => {
      log.push(["switchSession", path]);
      if (step.switchCancelled) return { cancelled: true };
      await options.withSession({
        sendUserMessage: async (text, opts) => { log.push(["nextSendUserMessage", text, opts ?? null]); },
      });
      return { cancelled: false };
    },
  };
}
const MODEL_DEFAULT = "anthropic/claude-haiku-5-5";

const out = [];
for (const step of steps) {
  log.length = 0;
  if (step.thinking !== undefined) state.thinking = step.thinking;
  state.setModelOk = step.setModelOk ?? true;
  if (step.call === "parseLaunch") {
    out.push(extensionModule.parseLaunch(step.text));
    continue;
  }
  const ctx = context(step);
  if (step.command !== undefined) {
    await commands[step.command].handler(step.args ?? "", ctx);
  } else {
    for (const handler of handlers[step.event] ?? []) await handler(step.payload ?? {}, ctx);
  }
  out.push([...log]);
}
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


def shq(text):
    return "'" + text.replace("'", "'\\''") + "'"


def user_entry(n):
    return {'id': f'u{n}', 'type': 'message', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'hi'}]}}


def written_entry(n, path):
    return {'id': f't{n}', 'type': 'message', 'message': {'role': 'toolResult', 'content': [
        {'type': 'text', 'text': f'written: {path}\n'}]}}


def custom_entry(n, state, **data):
    return {'id': f'c{n}', 'type': 'custom', 'customType': TYPE, 'data': {'state': state, **data}}


class PiHandoffExtensionTests(unittest.TestCase):
    def setUp(self):
        self.node = node_command()
        if not self.node:
            self.skipTest('node with TypeScript type stripping (22.6+) is not available')
        temp = tempfile.TemporaryDirectory(prefix='pi handoff ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / 'repo'
        (self.repo / '.git').mkdir(parents=True)
        self.other = self.root / 'other'
        (self.other / '.git').mkdir(parents=True)
        self.session = self.repo / 'session.jsonl'
        self.recap = self.root / 'recap.md'
        self.pi_home = self.root / 'pi-home'
        package = self.root / 'node_modules/@earendil-works/pi-coding-agent'
        package.mkdir(parents=True)
        (package / 'package.json').write_text(FAKE_PACKAGE)
        (package / 'index.mjs').write_text(FAKE_INDEX)
        source = self.root / 'source'
        (source / 'references').mkdir(parents=True)
        (source / 'references/handoff-offer.json').write_text(OFFER_SETTINGS)
        self.extension = self.root / 'extension.ts'
        self.extension.write_text(pi_extension.render_handoff(source))
        self.harness = self.root / 'harness.mjs'
        self.harness.write_text(HARNESS)

    def run_steps(self, *steps):
        env = {**os.environ, 'FAKE_PI_HOME': str(self.pi_home)}
        result = subprocess.run([*self.node, str(self.harness), str(self.extension), json.dumps(steps)],
                                capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def session_step(self, **extra):
        return {'cwd': str(self.repo), 'sessionFile': str(self.session), **extra}

    def settled(self, branch, **extra):
        return self.session_step(event='agent_settled', payload={'aborted': False}, branch=branch, **extra)

    def launch_recap(self, directory, flags='--provider anthropic --model claude-haiku-5-5 --thinking xhigh'):
        line = f"cd {shq(str(directory))} && pi {flags} {shq('@' + str(self.recap))} {shq(INSTRUCTION)}"
        return f"# Handoff\n\n{line}\n\nBody.\n"

    def handoff(self, recap, branch=None, thinking='xhigh', switch_extra=None):
        """Runs the command, the settled turn that wrote the recap, and the switch; returns the three outputs."""
        self.recap.write_text(recap)
        before = branch or [user_entry(1)]
        written = before + [written_entry(9, self.recap)]
        return self.run_steps(
            self.session_step(command=COMMAND, args='', branch=before, thinking=thinking, tokens=80000),
            self.settled(written),
            self.session_step(command=COMMAND, args='switch', branch=written, **(switch_extra or {})))

    def test_offer_only_at_the_threshold_when_idle(self):
        at_threshold, below, unknown = self.run_steps(
            self.settled([user_entry(1)], tokens=71000),
            self.settled([user_entry(1)], tokens=70999),
            self.settled([user_entry(1)], tokens=None))
        self.assertEqual(at_threshold, [['sendUserMessage', f'/{COMMAND} offer', {'expandPromptTemplates': True}]])
        self.assertEqual(below, [])
        self.assertEqual(unknown, [])

    def test_nothing_is_offered_without_ui_after_an_abort_or_in_an_ephemeral_session(self):
        results = self.run_steps(
            self.session_step(event='agent_settled', payload={'aborted': False}, tokens=80000, hasUI=False,
                              branch=[user_entry(1)]),
            self.session_step(event='agent_settled', payload={'aborted': True}, tokens=80000, branch=[user_entry(1)]),
            self.session_step(event='agent_settled', payload={'aborted': False}, tokens=80000,
                              sessionFile=None, branch=[user_entry(1)]))
        self.assertEqual(results, [[], [], []])

    def test_declined_offer_is_recorded_and_not_repeated(self):
        first, again = self.run_steps(
            self.session_step(command=COMMAND, args='offer', tokens=80000, confirm=False, branch=[user_entry(1)]),
            self.settled([user_entry(1)], tokens=90000))
        self.assertEqual(first[0][0], 'confirm')
        self.assertEqual(first[1:], [['appendEntry', TYPE, {'state': 'declined', 'tokens': 80000}]])
        self.assertEqual(again, [])
        declined = [user_entry(1), custom_entry(2, 'declined', tokens=80000)]
        resumed = self.run_steps(
            self.session_step(event='session_start', payload={'reason': 'resume'}, branch=declined),
            self.settled(declined, tokens=90000))
        self.assertEqual(resumed, [[], []])

    def test_accepted_offer_lowers_a_heavy_effort_for_the_recap(self):
        out, = self.run_steps(self.session_step(command=COMMAND, args='offer', tokens=80000, thinking='xhigh',
                                                branch=[user_entry(1)]))
        self.assertEqual(out[0][0], 'confirm')
        self.assertEqual(out[1:], [
            ['appendEntry', TYPE, {'state': 'requested', 'tokens': 80000}],
            ['setThinkingLevel', 'medium'],
            ['sendUserMessage', '/skill:handoff pi', {'expandPromptTemplates': True}],
        ])

    def test_switch_to_another_directory_opens_the_session_there(self):
        start, settled, switch = self.handoff(self.launch_recap(self.other))
        self.assertEqual(start[-1], ['sendUserMessage', '/skill:handoff pi', {'expandPromptTemplates': True}])
        self.assertEqual(settled, [['sendUserMessage', f'/{COMMAND} switch', {'expandPromptTemplates': True}]])
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertEqual(switch, [
            ['appendEntry', TYPE, {'state': 'switched', 'target': target, 'dir': str(self.other)}],
            ['switchSession', target],
            ['nextSendUserMessage', f'{INSTRUCTION}\n\n{self.recap.read_text()}', None],
        ])
        lines = [json.loads(line) for line in Path(target).read_text().splitlines()]
        self.assertEqual(lines[0]['cwd'], str(self.other))
        self.assertEqual(lines[0]['parentSession'], str(self.session))
        self.assertEqual(lines[1]['customType'], TYPE)
        self.assertEqual(lines[1]['data'], {'state': 'target', 'provider': 'anthropic', 'model': 'claude-haiku-5-5',
                                            'thinking': 'xhigh', 'recap': str(self.recap)})
        self.assertEqual(Path(target).parent.parent, self.pi_home / 'sessions')

    def test_switch_to_the_same_directory_uses_the_default_session_directory(self):
        _, _, switch = self.handoff(self.launch_recap(self.repo))
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        header = json.loads(Path(target).read_text().splitlines()[0])
        self.assertEqual(header['cwd'], str(self.repo))
        self.assertEqual(Path(target).parent.parent, self.pi_home / 'sessions')

    def test_custom_session_directory_is_kept(self):
        custom = self.root / 'custom-sessions'
        _, _, switch = self.handoff(self.launch_recap(self.other), switch_extra={'sessionDir': str(custom)})
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertEqual(Path(target).parent, custom)

    def test_failed_switch_keeps_the_session_and_gives_the_resume_line(self):
        cases = {
            'missing-dir': self.launch_recap(self.root / 'gone'),
            'not-pi': f"cd '{self.other}' && claude --model m '@{self.recap}' 'go'",
            'unknown-model': self.launch_recap(self.other, flags='--provider anthropic --model no-such'),
        }
        for reason, recap in cases.items():
            with self.subTest(reason=reason):
                _, _, switch = self.handoff(recap)
                self.assertNotIn('switchSession', [call[0] for call in switch])
                self.assertIn(['setThinkingLevel', 'xhigh'], switch)
                fallback = [call[2] for call in switch if call[0] == 'appendEntry' and call[2].get('state') == 'fallback']
                self.assertEqual([entry['reason'] for entry in fallback], [reason])
                notes = [call for call in switch if call[0] == 'notify']
                self.assertEqual(len(notes), 1)
                self.assertIn(f'Handoff not switched ({reason})', notes[0][1])
                self.assertEqual(notes[0][2], 'warning')

    def test_cancelled_switch_removes_the_session_file_it_wrote(self):
        _, _, switch = self.handoff(self.launch_recap(self.other), switch_extra={'switchCancelled': True})
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertFalse(Path(target).exists())
        self.assertIn(['setThinkingLevel', 'xhigh'], switch)
        fallback = [call[2] for call in switch if call[0] == 'appendEntry' and call[2].get('state') == 'fallback']
        self.assertEqual([entry['reason'] for entry in fallback], ['cancelled'])

    def test_recap_without_a_written_file_restores_the_effort_and_stays(self):
        start, settled = self.run_steps(
            self.session_step(command=COMMAND, args='', branch=[user_entry(1)], thinking='xhigh', tokens=80000),
            self.settled([user_entry(1)]))
        self.assertEqual(settled, [
            ['setThinkingLevel', 'xhigh'],
            ['notify', 'Handoff wrote no recap file; staying in this session', 'warning'],
        ])

    def test_switch_that_never_runs_is_dropped_on_the_next_settle(self):
        before = [user_entry(1)]
        written = before + [written_entry(9, self.recap)]
        self.recap.write_text(self.launch_recap(self.other))
        start, settled, dropped, restarted = self.run_steps(
            self.session_step(command=COMMAND, args='', branch=before, thinking='xhigh', tokens=80000),
            self.settled(written),
            self.settled(written),
            self.session_step(command=COMMAND, args='', branch=written, thinking='xhigh', tokens=80000))
        self.assertEqual(dropped, [
            ['setThinkingLevel', 'xhigh'],
            ['notify', 'Handoff switch did not run; the recap is kept for a manual resume', 'warning'],
        ])
        self.assertIn(['sendUserMessage', '/skill:handoff pi', {'expandPromptTemplates': True}], restarted)

    def test_recap_without_an_effort_keeps_the_sessions_own_effort(self):
        recap = self.launch_recap(self.other, flags='--provider anthropic --model claude-haiku-5-5')
        start, settled, switch = self.handoff(recap, thinking='high')
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        lines = [json.loads(line) for line in Path(target).read_text().splitlines()]
        self.assertEqual(lines[1]['data']['thinking'], 'high')

    def test_resumed_target_session_applies_its_model_once(self):
        target = custom_entry(1, 'target', provider='anthropic', model='claude-haiku-5-5', thinking='xhigh',
                              recap=str(self.recap))
        start = self.session_step(event='session_start', payload={'reason': 'resume', 'previousSessionFile': 'x'})
        applied, again, unavailable = self.run_steps(
            {**start, 'branch': [user_entry(1), target]},
            {**start, 'branch': [user_entry(1), target, custom_entry(2, 'started', applied=True)]},
            {**start, 'branch': [user_entry(1), target], 'setModelOk': False})
        self.assertEqual(applied, [
            ['setModel', MODEL],
            ['setThinkingLevel', 'xhigh'],
            ['appendEntry', TYPE, {'state': 'started', 'applied': True}],
        ])
        self.assertEqual(again, [])
        self.assertEqual(unavailable, [
            ['setModel', MODEL],
            ['notify', "Handoff: anthropic/claude-haiku-5-5 is unavailable; keeping this session's model", 'error'],
            ['appendEntry', TYPE, {'state': 'started', 'applied': False}],
        ])

    def test_parse_launch_reads_the_handoff_skill_line(self):
        plan_example = ("cd '/Users/u/git/y' && pi --provider anthropic --model claude-haiku-5-5 --thinking xhigh "
                        "'@/Users/u/git/y/.git/agent-handoff-y-feat.md' 'Reprends depuis le récap d'\\''hier.'")
        results = self.run_steps(
            {'call': 'parseLaunch', 'text': plan_example},
            {'call': 'parseLaunch', 'text': "`cd '/x y' && pi --model openai-codex/gpt-6.2-sol '@/r.md' 'go'`"},
            {'call': 'parseLaunch', 'text': f"cd '/x' && claude --model m '@/r.md' 'go'"},
            {'call': 'parseLaunch', 'text': "cd '/x' && pi --model m --thinking turbo '@/r.md' 'go'"},
            {'call': 'parseLaunch', 'text': "cd '/x' && pi --model m '/r/recap.md' 'go'"},
            {'call': 'parseLaunch', 'text': "cd '/x' && pi --model m 'r.md' 'go'"},
            {'call': 'parseLaunch', 'text': "cd '/x' && pi --model m '/r/notes.txt' 'go'"})
        launch, wrapped, claude, bad_thinking, bare, relative, not_markdown = results
        self.assertEqual({k: launch[k] for k in ('dir', 'provider', 'model', 'thinking', 'recapPath', 'instruction')}, {
            'dir': '/Users/u/git/y', 'provider': 'anthropic', 'model': 'claude-haiku-5-5', 'thinking': 'xhigh',
            'recapPath': '/Users/u/git/y/.git/agent-handoff-y-feat.md', 'instruction': INSTRUCTION})
        self.assertEqual({k: wrapped[k] for k in ('dir', 'provider', 'model', 'instruction')}, {
            'dir': '/x y', 'provider': 'openai-codex', 'model': 'gpt-6.2-sol', 'instruction': 'go'})
        self.assertNotIn('thinking', wrapped)
        self.assertIsNone(claude)
        self.assertIsNone(bad_thinking)
        # The model may drop the @ the launch template puts before the recap path.
        self.assertEqual((bare['recapPath'], bare['instruction']), ('/r/recap.md', 'go'))
        self.assertIsNone(relative)
        self.assertIsNone(not_markdown)

    def test_switch_with_a_bare_recap_path_opens_the_target(self):
        recap = self.launch_recap(self.other).replace(shq('@' + str(self.recap)), shq(str(self.recap)))
        _, _, switch = self.handoff(recap)
        self.assertIn('switchSession', [call[0] for call in switch])


class PiHandoffGeneratorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='pi handoff generator ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / 'source'
        (self.source / 'scripts').mkdir(parents=True)
        (self.source / pi_extension.SCRIPT).write_text('#!/bin/sh\n')
        (self.source / pi_extension.NOTICE).write_text('Notice.\n')
        (self.source / 'references').mkdir()
        self.settings = self.source / 'references/handoff-offer.json'
        self.settings.write_text(OFFER_SETTINGS)
        self.pi_home = self.root / 'pi'
        (self.pi_home / 'extensions').mkdir(parents=True)

    def test_prepare_manages_both_extensions(self):
        changes = pi_extension.prepare(self.pi_home, self.source)
        self.assertEqual([path.name for path, _, _ in changes], [pi_extension.NAME, pi_extension.HANDOFF_NAME])
        self.assertTrue(all(before is None for _, before, _ in changes))

    def test_threshold_comes_from_the_offer_settings(self):
        self.settings.write_text('{"handoffOfferContextTokens": 1234, "heavyModels": ["opus"]}')
        self.assertIn('const THRESHOLD = 1234;', pi_extension.render_handoff(self.source))

    def test_missing_offer_settings_fail_fast(self):
        self.settings.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing handoff offer settings'):
            pi_extension.prepare(self.pi_home, self.source)

    def test_unmanaged_handoff_file_is_not_overwritten(self):
        (self.pi_home / 'extensions' / pi_extension.HANDOFF_NAME).write_text('user code\n')
        with self.assertRaisesRegex(ValueError, 'not managed'):
            pi_extension.prepare(self.pi_home, self.source)

    def test_up_to_date_files_need_no_change(self):
        (self.pi_home / 'extensions' / pi_extension.NAME).write_text(pi_extension.render(self.source))
        (self.pi_home / 'extensions' / pi_extension.HANDOFF_NAME).write_text(pi_extension.render_handoff(self.source))
        self.assertEqual(pi_extension.prepare(self.pi_home, self.source), [])


if __name__ == '__main__':
    unittest.main()
