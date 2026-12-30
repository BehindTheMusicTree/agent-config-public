import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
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
OFFER_SETTINGS = ('{"handoffOfferContextTokens": 77000, "handoffAutoContextTokens": 130000, '
                  '"handoffOfferTimeoutSeconds": 1}')
HANDOFF_TABLE = '''# Global

## Handoff models

| phase | claude | codex | kiro |
| --- | --- | --- | --- |
| plan | opus/medium | gpt-6.2-sol/medium | claude-opus-5.6 |
| plan-complex | opus/medium | gpt-6.3-astra/medium | claude-opus-5.6 |
| diag | opus/medium | gpt-6.2-sol/medium | claude-opus-5.6 |
| implement | haiku/xhigh | gpt-6.2-sol/medium | auto |
| pr-bump-release | haiku/medium | gpt-6.1-terra/medium | auto |

## Next
'''
FAKE_TYPEBOX = '{"name": "typebox", "type": "module", "exports": "./index.mjs"}\n'
FAKE_TYPEBOX_INDEX = 'export const Type = { Object: (properties) => ({ type: "object", properties }), String: (o) => ({ type: "string", ...o }), Boolean: (o) => ({ type: "boolean", ...o }), Optional: (schema) => ({ ...schema, optional: true }) };\n'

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
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, rmSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { SessionManager } from "@earendil-works/pi-coding-agent";

const [extension, scenario] = process.argv.slice(2);
const steps = JSON.parse(scenario);
const handlers = {};
const commands = {};
const tools = {};
const log = [];
const state = { thinking: "off", setModelOk: true, model: undefined, clamp: null, flags: {} };
const flags = {};
// Directories under the test root that this process holds open at a numbered fd, as lsof (the reaper's view) reports them.
// Node also keeps some directories of / open, which are not under the root.
const heldDirs = () => {
  const under = process.env.FAKE_HELD_ROOT;
  const held = [];
  let fd = "";
  let type = "";
  for (const line of execFileSync("lsof", ["-nP", "-Fftn", "-p", String(process.pid)], { encoding: "utf8" }).split("\n")) {
    if (line.startsWith("f")) fd = line.slice(1);
    else if (line.startsWith("t")) type = line.slice(1);
    else if (line.startsWith("n") && type === "DIR" && /^[0-9]+$/.test(fd) && line.slice(1).startsWith(under)) held.push(line.slice(1));
  }
  return held;
};
const pi = {
  on: (name, handler) => { (handlers[name] ??= []).push(handler); },
  registerCommand: (name, spec) => { commands[name] = spec; },
  registerTool: (spec) => { tools[spec.name] = spec; },
  registerFlag: (name, spec) => { flags[name] = spec; },
  getFlag: (name) => (name in flags ? state.flags[name] : undefined),
  appendEntry: (customType, data) => { log.push(["appendEntry", customType, data]); },
  sendUserMessage: (text, options) => { log.push(["sendUserMessage", text, options ?? null]); },
  getThinkingLevel: () => state.thinking,
  setThinkingLevel: (level) => { state.thinking = state.clamp ?? level; log.push(["setThinkingLevel", level]); },
  // As Pi does: a real change applies the model's default level, then awaits the model_select handlers.
  setModel: async (model) => {
    log.push(["setModel", `${model.provider}/${model.id}`]);
    if (!state.setModelOk) return false;
    const previous = state.model;
    state.model = { provider: model.provider, id: model.id };
    if (previous?.provider === model.provider && previous?.id === model.id) return true;
    state.thinking = state.defaultThinking ?? state.thinking;
    for (const handler of handlers.model_select ?? []) await handler({ model: state.model, previousModel: previous }, state.ctx);
    return true;
  },
};
process.stderr.write = (text) => { log.push(["stderr", String(text)]); return true; };
const extensionModule = await import(pathToFileURL(extension).href);
extensionModule.default(pi);

function context(step) {
  const branch = step.branch ?? [];
  const models = step.models ?? [MODEL_DEFAULT];
  const [provider, id] = (step.model ?? "anthropic/claude-opus-5-6").split("/");
  state.model = { provider, id };
  state.defaultThinking = step.defaultThinking;
  return state.ctx = {
    cwd: step.cwd,
    hasUI: step.hasUI ?? true,
    get model() { return state.model; },
    get signal() { return state.signal; },
    get scopedModels() {
      return (step.scoped ?? []).map((pattern) => {
        const [model, thinkingLevel] = pattern.split(":");
        const [provider, id] = model.split("/");
        return { model: { provider, id }, thinkingLevel };
      });
    },
    abort: () => { log.push(["abort"]); },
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
      hasConfiguredAuth: (model) => !(step.unauthenticated ?? []).includes(`${model.provider}/${model.id}`),
      getAvailable: () => models.map((name) => ({ provider: name.split("/")[0], id: name.split("/")[1] })),
    },
    ui: {
      confirm: async (title, message) => { log.push(["confirm", title, message]); return step.confirm ?? true; },
      notify: (message, level) => { log.push(["notify", message, level ?? "info"]); },
      input: async (title, placeholder, opts) => {
        log.push(["input"]);
        if (step.recordTimeout) log.push(["inputTimeout", opts?.timeout ?? null]);
        if (step.input === "wait") {
          await new Promise((resolve) => opts.signal.addEventListener("abort", resolve));
          return undefined;
        }
        return step.input;
      },
    },
    switchSession: async (path, options) => {
      log.push(["switchSession", path]);
      if (step.recordHeld) log.push(["held", heldDirs()]);
      if (step.switchCancelled) return { cancelled: true };
      await options.withSession({
        sendUserMessage: async (text, opts) => { log.push(["nextSendUserMessage", text, opts ?? null]); },
      });
      return { cancelled: false };
    },
  };
}
const MODEL_DEFAULT = "anthropic/claude-haiku-5-5";

const probes = (provider) => {
  const path = process.env.FAKE_PI_QUOTA_LOG;
  return path && existsSync(path) ? readFileSync(path, "utf8").split("\n").filter((line) => line === provider).length : 0;
};
// A /model choice made while the first handler of the step is still waiting.
async function emit(name, payload, ctx, step) {
  for (const handler of handlers[name] ?? []) {
    const running = handler(payload, ctx);
    if (step.selectDuring && !step.selected) {
      step.selected = true;
      for (const select of handlers.model_select ?? []) await select({ model: step.selectDuring }, ctx);
    }
    const result = await running;
    if (result !== undefined) log.push(["result", result]);
  }
}
// Pi ends the last attempt with agent_end, whose ctx.signal is live, then reaches agent_before_settle, which has none.
// An abort in the first skips the second; `abortDuring` aborts once that provider's quota probe of this step started.
async function settleRun(ctx, step) {
  const controller = new AbortController();
  const before = probes(step.abortDuring);
  let aborted = false;
  const watch = step.abortDuring && setInterval(() => {
    if (probes(step.abortDuring) === before) return;
    aborted = true;
    controller.abort();
  }, 20);
  state.signal = controller.signal;
  await emit("agent_end", { type: "agent_end", messages: [] }, ctx, step);
  state.signal = undefined;
  if (!aborted) await emit("agent_before_settle", step.payload, ctx, step);
  clearInterval(watch);
}

const out = [];
for (const step of steps) {
  log.length = 0;
  if (step.thinking !== undefined) state.thinking = step.thinking;
  state.setModelOk = step.setModelOk ?? true;
  state.clamp = step.clamp ?? null;
  state.flags = step.flags ?? {};
  const argv = process.argv.length;
  process.argv.push(...(step.argv ?? []));
  if (step.call === "remove") {
    rmSync(step.path, { recursive: true, force: true });
    out.push(null);
    continue;
  }
  if (step.call === "held") {
    out.push(heldDirs());
    continue;
  }
  if (step.call === "reload") {
    // A reload runs the factory again on a fresh module; the handlers of the old copy go with it.
    for (const name of Object.keys(handlers)) delete handlers[name];
    const fresh = await import(`${pathToFileURL(extension).href}?reload=${step.n}`);
    fresh.default(pi);
    out.push(["reloaded"]);
    continue;
  }
  if (step.call === "parseLaunch") {
    out.push(extensionModule.parseLaunch(step.text));
    continue;
  }
  const ctx = context(step);
  if (step.command !== undefined) {
    await commands[step.command].handler(step.args ?? "", ctx);
  } else if (step.tool !== undefined) {
    try {
      const result = await tools[step.tool].execute("call", step.params, undefined, undefined, ctx);
      log.push(["toolResult", result.content[0].text]);
    } catch (error) {
      log.push(["toolError", error.message]);
    }
  } else if (step.event === "agent_before_settle") {
    await settleRun(ctx, step);
  } else {
    state.signal = step.event === "agent_end" ? new AbortController().signal : undefined;
    await emit(step.event, step.payload ?? {}, ctx, step);
    state.signal = undefined;
  }
  process.argv.length = argv;
  if (process.exitCode) log.push(["exitCode", process.exitCode]);
  process.exitCode = 0;
  out.push([...log]);
}
console.log(JSON.stringify(out));
'''


# Stand-in for `pi ... --usage`: answers each provider's successive probes from FAKE_PI_QUOTA, the last answer repeating.
# The line has the usage extension's shape; "unknown" prints nothing; "hang" outlasts any short deadline.
QUOTA_PROBE = '''#!%(python)s
import json, os, sys, time
provider = sys.argv[4]
log = os.environ['FAKE_PI_QUOTA_LOG']
with open(log, 'a') as handle:
    handle.write(provider + '\\n')
with open(log) as handle:
    calls = sum(line.strip() == provider for line in handle)
answers = json.loads(os.environ['FAKE_PI_QUOTA'])[provider]
answer = answers[min(calls, len(answers)) - 1]
if answer == 'hang':
    time.sleep(60)
    answer = 'exhausted'
if answer == 'flood':
    print('x' * 200000)
    answer = 'exhausted'
if answer != 'unknown':
    name = {'anthropic': 'claude', 'openai-codex': 'codex'}[provider]
    weekly = 100 if answer == 'exhausted' else 70
    line = {'extension': '@hk_net/pi-usage-bars', 'provider': name, 'status': 'ok', 'session': 20, 'weekly': weekly}
    if isinstance(answer, dict):
        line.update(answer)
    print(json.dumps(line))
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


def assistant_entry(n, text):
    return {'id': f'a{n}', 'type': 'message', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}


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
        typebox = self.root / 'node_modules/typebox'
        typebox.mkdir(parents=True)
        (typebox / 'package.json').write_text(FAKE_TYPEBOX)
        (typebox / 'index.mjs').write_text(FAKE_TYPEBOX_INDEX)
        source = self.root / 'source'
        (source / 'references').mkdir(parents=True)
        (source / 'instructions').mkdir()
        (source / 'instructions/global.md').write_text(HANDOFF_TABLE)
        (source / 'references/handoff-offer.json').write_text(OFFER_SETTINGS)
        self.extension = self.root / 'extension.ts'
        self.write_extension()
        self.harness = self.root / 'harness.mjs'
        self.harness.write_text(HARNESS)
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})

    def write_extension(self, probe_ms=600_000):
        """Renders the extension with its own quota deadline, so a slow fake probe cannot change a routing result."""
        text, count = re.subn(r'(?m)^const QUOTA_PROBE_MS = [\d_]+;$', f'const QUOTA_PROBE_MS = {probe_ms};',
                              pi_extension.render_handoff(self.root / 'source', local=self.local))
        self.assertEqual(count, 1)
        self.extension.write_text(text)

    def run_steps(self, *steps):
        env = {**os.environ, 'FAKE_PI_HOME': str(self.pi_home), 'FAKE_HELD_ROOT': str(self.root), **self.extra_env}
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
        return self.handoff_written(self.recap, branch=branch, thinking=thinking, switch_extra=switch_extra)

    def handoff_written(self, path, branch=None, thinking='xhigh', switch_extra=None):
        """The same steps for a recap already written at path, by the real writer or a test."""
        before = branch or [user_entry(1)]
        written = before + [written_entry(9, path)]
        return self.run_steps(
            self.session_step(command=COMMAND, args='', branch=before, thinking=thinking, tokens=80000),
            self.settled(written),
            self.session_step(command=COMMAND, args='switch', branch=written, **(switch_extra or {})))

    def turn(self, tokens, tools=True, branch=None, **extra):
        """A completed turn; with tools, the run continues after it."""
        payload = {'outcome': 'completed', 'toolResults': [{}] if tools else [], 'entries': []}
        return self.session_step(event='turn_end', payload=payload, tokens=tokens, branch=branch or [user_entry(1)],
                                 **extra)

    def typed(self, text, tokens, **extra):
        payload = {'text': text, 'source': 'interactive', **extra.pop('payload', {})}
        return self.session_step(event='input', payload=payload, tokens=tokens, branch=[user_entry(1)], **extra)

    ROUTED = {'plan': ['openai-codex/gpt-6.3-astra:medium', 'anthropic/claude-opus-5-6:medium'],
              'diag': ['openai-codex/gpt-6.3-astra:medium', 'anthropic/claude-opus-5-6:medium'],
              'implement': ['anthropic/claude-haiku-5-5:high', 'openai-codex/gpt-6.2-sol:medium']}
    ROUTE_MODELS = ['openai-codex/gpt-6.3-astra', 'anthropic/claude-opus-5-6', 'anthropic/claude-haiku-5-5',
                    'openai-codex/gpt-6.2-sol']
    USAGE_LIMIT = 'You have hit your ChatGPT usage limit (plus plan). Try again in ~42 min.'

    local = None

    def use_routes(self, routes, **extra):
        """Ships the quota routes with the extension's source and renders the extension again."""
        (self.root / 'source/settings').mkdir(exist_ok=True)
        (self.root / 'source/settings/pi-routes.json').write_text(json.dumps({'routes': routes, **extra}))
        self.write_extension()

    def use_boost(self, until):
        """ROUTED with an Anthropic boost on implement, ending at until."""
        self.use_routes(self.ROUTED, boostRoutes={'anthropic': {'max': {
            'implement': ['anthropic/claude-sonnet-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']}}},
            activeBoost={'provider': 'anthropic', 'mode': 'max', 'until': until})
        self.ROUTE_MODELS = type(self).ROUTE_MODELS + ['anthropic/claude-sonnet-5-6']

    def with_quota_probe(self, plan):
        """Puts a fake usage probe first on PATH; plan maps each provider to its successive answers."""
        bin_dir = self.root / 'bin'
        bin_dir.mkdir(exist_ok=True)
        probe = bin_dir / 'pi'
        probe.write_text(QUOTA_PROBE % {'python': sys.executable})
        probe.chmod(0o755)
        log = self.root / 'probes.log'
        log.unlink(missing_ok=True)
        self.extra_env = {'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', 'FAKE_PI_QUOTA': json.dumps(plan),
                          'FAKE_PI_QUOTA_LOG': str(log)}

    def use_phase(self, phase, model, thinking='medium'):
        return {'tool': 'agent_config_use_phase_model', 'params': {'phase': phase}, 'models': self.ROUTE_MODELS,
                'model': model, 'thinking': thinking}

    def message_end(self, provider, model, stop='error'):
        message = {'role': 'assistant', 'provider': provider, 'model': model, 'stopReason': stop,
                   'errorMessage': self.USAGE_LIMIT if stop == 'error' else None}
        return self.session_step(event='message_end', payload={'message': message}, model=f'{provider}/{model}')

    def selected(self, provider, model):
        """A /model choice: Pi reports the new model in model_select."""
        return self.session_step(event='model_select', payload={'model': {'provider': provider, 'id': model},
                                                               'source': 'set'},
                                 model=f'{provider}/{model}', models=self.ROUTE_MODELS)

    def settle(self, model, outcome='error'):
        return self.session_step(event='agent_before_settle', payload={'outcome': outcome, 'entries': []}, model=model,
                                 models=self.ROUTE_MODELS)

    SKILL = ['sendUserMessage', '/skill:handoff pi', {'expandPromptTemplates': True}]
    OFFER = ['sendUserMessage', f'/{COMMAND} offer', {'expandPromptTemplates': True}]

    def test_mid_run_offer_at_the_threshold_hands_off_once_the_run_stops(self):
        below, unknown = self.run_steps(self.turn(76999), self.turn(None))
        self.assertEqual((below, unknown), ([], []))
        offered, settled = self.run_steps(self.turn(77000, input=''), self.settled([user_entry(1)], tokens=77000))
        self.assertEqual(offered, [['input'], ['abort']])
        self.assertEqual(settled, [['appendEntry', TYPE, {'state': 'requested', 'tokens': 77000}], self.SKILL])

    def test_typed_instructions_reach_the_handoff_skill(self):
        _, settled = self.run_steps(self.turn(80000, input='sonnet/low, oui pour la Q1'), self.settled([user_entry(1)]))
        self.assertEqual(settled[-1], ['sendUserMessage', '/skill:handoff pi sonnet/low, oui pour la Q1',
                                       {'expandPromptTemplates': True}])

    def test_declined_mid_run_offer_lets_the_run_continue_and_is_not_repeated(self):
        declined, again, settled = self.run_steps(
            self.turn(80000), self.turn(90000), self.settled([user_entry(1)], tokens=90000))
        self.assertEqual(declined, [['input'], ['result', {'entries': [
            {'type': 'custom', 'customType': TYPE, 'data': {'state': 'declined', 'tokens': 80000}}]}]])
        self.assertEqual((again, settled), ([], []))
        branch = [user_entry(1), custom_entry(2, 'declined', tokens=80000)]
        resumed = self.run_steps(self.session_step(event='session_start', payload={'reason': 'resume'}, branch=branch),
                                 self.turn(90000, branch=branch), self.settled(branch, tokens=90000))
        self.assertEqual(resumed, [[], [], []])

    def test_run_that_ends_on_its_own_is_offered_when_idle(self):
        last, settled, again = self.run_steps(self.turn(80000, tools=False), self.settled([user_entry(1)], tokens=80000),
                                              self.settled([user_entry(1)], tokens=80000))
        self.assertEqual(last, [])
        self.assertEqual(settled, [self.OFFER])
        self.assertEqual(again, [])

    def test_routed_execution_phase_is_offered_when_idle_whatever_its_model(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'anthropic': ['exhausted'], 'openai-codex': ['available']})
        sol = 'openai-codex/gpt-6.2-sol'
        switched, mid_run, settled = self.run_steps(
            self.use_phase('implement', 'anthropic/claude-opus-5-6'), self.turn(80000, model=sol),
            self.settled([user_entry(1)], tokens=80000))
        self.assertEqual(switched[0], ['setModel', sol])
        self.assertEqual(mid_run, [])
        self.assertEqual(settled, [self.OFFER])

    def test_routed_reasoning_phase_is_offered_mid_run_even_on_an_execution_model(self):
        self.use_routes({'plan': ['anthropic/claude-haiku-5-5:medium', 'openai-codex/gpt-6.3-astra:medium']})
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        _, mid_run = self.run_steps(self.use_phase('plan', 'anthropic/claude-opus-5-6'),
                                    self.turn(80000, model=MODEL, input=''))
        self.assertEqual(mid_run, [['input'], ['abort']])

    def test_expired_mid_run_offer_is_made_again_once_when_idle(self):
        expired, later, settled, again = self.run_steps(
            self.turn(80000, input='wait'), self.turn(85000), self.settled([user_entry(1)], tokens=85000),
            self.settled([user_entry(1)], tokens=85000))
        self.assertEqual(expired, [['input']])
        self.assertEqual(later, [])
        self.assertEqual(settled, [self.OFFER])
        self.assertEqual(again, [])

    def test_only_the_mid_run_offer_shows_a_countdown(self):
        mid_run, idle = self.run_steps(
            self.turn(80000, input='', recordTimeout=True),
            self.session_step(command=COMMAND, args='offer', tokens=80000, recordTimeout=True, branch=[user_entry(1)]))
        self.assertEqual(mid_run[:2], [['input'], ['inputTimeout', 1000]])
        self.assertEqual(idle[:2], [['input'], ['inputTimeout', None]])

    def test_execution_model_is_offered_only_when_idle(self):
        haiku, settled = self.run_steps(self.turn(80000, model=MODEL), self.settled([user_entry(1)], tokens=80000))
        self.assertEqual(haiku, [])
        self.assertEqual(settled, [self.OFFER])
        terra, = self.run_steps(self.turn(80000, model='openai-codex/gpt-6.1-terra'))
        self.assertEqual(terra, [])
        # gpt-6.2-sol also plans, so it is not an execution model.
        sol, = self.run_steps(self.turn(80000, model='openai-codex/gpt-6.2-sol', input=''))
        self.assertEqual(sol, [['input'], ['abort']])

    def test_idle_offer_records_a_decline_or_starts_the_handoff(self):
        declined, = self.run_steps(self.session_step(command=COMMAND, args='offer', tokens=80000, branch=[user_entry(1)]))
        self.assertEqual(declined, [['input'], ['appendEntry', TYPE, {'state': 'declined', 'tokens': 80000}]])
        accepted, = self.run_steps(self.session_step(command=COMMAND, args='offer', tokens=80000, thinking='xhigh',
                                                     input=' opus/high ', branch=[user_entry(1)]))
        self.assertEqual(accepted, [
            ['input'],
            ['appendEntry', TYPE, {'state': 'requested', 'tokens': 80000}],
            ['setThinkingLevel', 'medium'],
            ['sendUserMessage', '/skill:handoff pi opus/high', {'expandPromptTemplates': True}],
        ])

    def test_automatic_handoff_mid_run_asks_nothing_even_after_a_decline(self):
        declined = [user_entry(1), custom_entry(2, 'declined', tokens=80000)]
        for name, steps in {
            'fresh': [self.turn(130000)],
            'declined': [self.session_step(event='session_start', payload={'reason': 'resume'}, branch=declined),
                         self.turn(130000, branch=declined)],
            'execution model': [self.turn(130000, model=MODEL)],
        }.items():
            with self.subTest(name):
                *_, auto, settled = self.run_steps(*steps, self.settled([user_entry(1)], tokens=130000))
                self.assertEqual(auto[0][0], 'notify')
                self.assertEqual(auto[1:], [['abort'], ['result', {'entries': [
                    {'type': 'custom', 'customType': TYPE, 'data': {'state': 'auto', 'tokens': 130000}}]}]])
                self.assertEqual(settled[-1], self.SKILL)
        below, = self.run_steps(self.turn(129999, input=''))
        self.assertEqual(below, [['input'], ['abort']])

    def test_automatic_handoff_waits_for_the_reply_to_a_run_that_ended_on_its_own(self):
        last, settled, command, bash, queued, reply = self.run_steps(
            self.turn(130000, tools=False), self.settled([user_entry(1)], tokens=130000),
            self.typed('/skill:review', 130000), self.typed('!ls', 130000),
            self.typed('later', 130000, payload={'streamingBehavior': 'followUp'}),
            self.typed('opus, oui vas-y', 130000))
        self.assertEqual([call[0] for call in last], ['notify'])
        self.assertIn(f'/{COMMAND} cancel', last[0][1])
        self.assertEqual((settled, command, bash, queued), ([], [], [], []))
        self.assertEqual(reply, [
            ['appendEntry', TYPE, {'state': 'auto', 'tokens': 130000}],
            ['appendEntry', TYPE, {'state': 'requested', 'tokens': 130000}],
            ['sendUserMessage', '/skill:handoff pi -- opus, oui vas-y', {'expandPromptTemplates': True}],
            ['result', {'action': 'handled'}],
        ])
        extension, = self.run_steps(self.typed('x', 130000, payload={'source': 'extension'}))
        self.assertEqual(extension, [])

    def test_automatic_handoff_runs_once_and_can_be_cancelled(self):
        cancelled, reply, turn = self.run_steps(
            self.session_step(command=COMMAND, args='cancel', tokens=130000, branch=[user_entry(1)]),
            self.typed('go on', 140000), self.turn(140000))
        self.assertEqual(cancelled[0], ['appendEntry', TYPE, {'state': 'auto-cancelled'}])
        self.assertEqual((reply, turn), ([], []))
        done = [user_entry(1), custom_entry(2, 'auto', tokens=130000)]
        resumed = self.run_steps(self.session_step(event='session_start', payload={'reason': 'resume'}, branch=done),
                                 self.typed('go on', 140000))
        self.assertEqual(resumed, [[], []])

    def compaction(self, tokens, reason='threshold', **extra):
        payload = {'reason': reason, 'willRetry': False}
        return self.session_step(event='session_before_compact', payload=payload, tokens=tokens,
                                 branch=[user_entry(1)], **extra)

    CANCEL = ['result', {'cancel': True}]

    def test_threshold_compaction_is_cancelled_while_the_automatic_handoff_is_pending(self):
        _, *compactions = self.run_steps(self.turn(130000), *[self.compaction(130000) for _ in range(4)])
        self.assertEqual([self.CANCEL in step for step in compactions], [True, True, True, False])
        armed, = self.run_steps(self.compaction(130000))
        self.assertIn(self.CANCEL, armed)

    def test_threshold_compaction_during_the_recap_run_is_always_cancelled(self):
        _, started, *compactions = self.run_steps(
            self.turn(130000), self.settled([user_entry(1)], tokens=130000),
            *[self.compaction(130000) for _ in range(5)])
        self.assertIn(self.SKILL, started)
        self.assertEqual([self.CANCEL in step for step in compactions], [True] * 5)

    def test_threshold_compaction_runs_once_the_automatic_handoff_has_ended(self):
        _, started, fallback, compaction = self.run_steps(
            self.turn(130000), self.settled([user_entry(1)], tokens=130000),
            self.settled([user_entry(1)]), self.compaction(130000))
        self.assertIn(self.SKILL, started)
        self.assertNotIn(self.CANCEL, compaction)

    def test_manual_and_overflow_compactions_are_never_cancelled(self):
        _, manual, overflow = self.run_steps(
            self.turn(130000), self.compaction(130000, reason='manual'), self.compaction(130000, reason='overflow'))
        self.assertNotIn(self.CANCEL, manual)
        self.assertNotIn(self.CANCEL, overflow)

    def test_compaction_is_cancelled_only_at_the_automatic_threshold_in_an_interactive_session(self):
        below, print_mode = self.run_steps(
            self.compaction(129999), self.compaction(130000, hasUI=False))
        self.assertNotIn(self.CANCEL, below)
        self.assertNotIn(self.CANCEL, print_mode)

    def test_nothing_is_offered_without_ui_after_an_abort_or_in_an_ephemeral_session(self):
        results = self.run_steps(
            self.turn(80000, hasUI=False), self.turn(130000, sessionFile=None), self.typed('x', 130000, hasUI=False),
            self.session_step(event='turn_end', payload={'outcome': 'aborted', 'toolResults': [{}], 'entries': []},
                              tokens=130000, branch=[user_entry(1)]),
            self.session_step(event='agent_settled', payload={'aborted': True}, tokens=80000, branch=[user_entry(1)]))
        self.assertEqual(results, [[], [], [], [], []])

    def test_phase_model_tool_switches_within_the_current_family(self):
        claude = ['anthropic/claude-haiku-4-5', 'anthropic/claude-haiku-5-5', 'anthropic/claude-haiku-5-5-20261001',
                  'anthropic/claude-opus-5-6']
        codex = ['openai-codex/gpt-6.2-sol', 'openai-codex/gpt-6.1-terra']
        tool = 'agent_config_use_phase_model'
        implement, pr, same, unknown_phase, other, no_auth = self.run_steps(
            {'tool': tool, 'params': {'phase': 'implement'}, 'models': claude, 'thinking': 'medium'},
            {'tool': tool, 'params': {'phase': 'pr-bump-release'}, 'models': codex,
             'model': 'openai-codex/gpt-6.2-sol', 'thinking': 'medium'},
            {'tool': tool, 'params': {'phase': 'implement'}, 'models': codex, 'model': 'openai-codex/gpt-6.2-sol',
             'thinking': 'medium'},
            {'tool': tool, 'params': {'phase': 'ship'}, 'models': claude},
            {'tool': tool, 'params': {'phase': 'implement'}, 'models': claude, 'model': 'google/gemini-x'},
            {'tool': tool, 'params': {'phase': 'implement'}, 'models': claude, 'setModelOk': False})
        self.assertEqual(implement, [
            ['setModel', 'anthropic/claude-haiku-5-5'], ['setThinkingLevel', 'xhigh'],
            ['toolResult', 'Switched from anthropic/claude-opus-5-6 at medium to anthropic/claude-haiku-5-5 at xhigh.']])
        self.assertEqual(pr[0], ['setModel', 'openai-codex/gpt-6.1-terra'])
        self.assertEqual(same, [['setThinkingLevel', 'medium'],
                                ['toolResult', 'Unchanged: openai-codex/gpt-6.2-sol at medium.']])
        self.assertEqual(unknown_phase, [['toolError', 'the Handoff models table has no claude model for phase ship']])
        self.assertEqual(other, [['toolError', 'provider google has no Handoff models column']])
        self.assertEqual(no_auth[-1], ['toolError', 'anthropic/claude-haiku-5-5 has no configured authentication'])

    def test_explicit_model_switches_provider_in_place(self):
        codex = ['openai-codex/gpt-6.2-sol', 'anthropic/claude-haiku-5-5']
        tool = 'agent_config_use_phase_model'
        exact, tier, same_model, effort_only, kept_effort, = self.run_steps(
            {'tool': tool, 'params': {'model': 'claude-haiku-5-5', 'provider': 'anthropic', 'effort': 'xhigh'},
             'models': codex, 'model': 'openai-codex/gpt-6.3-astra', 'thinking': 'medium'},
            {'tool': tool, 'params': {'model': 'haiku', 'provider': 'anthropic', 'effort': 'xhigh'},
             'models': codex, 'model': 'openai-codex/gpt-6.3-astra', 'thinking': 'medium'},
            {'tool': tool, 'params': {'model': 'claude-haiku-5-5', 'provider': 'anthropic', 'effort': 'high'},
             'models': codex, 'model': 'anthropic/claude-haiku-5-5', 'thinking': 'medium'},
            {'tool': tool, 'params': {'model': 'claude-haiku-5-5', 'provider': 'anthropic', 'effort': 'high'},
             'models': codex, 'model': 'anthropic/claude-haiku-5-5', 'thinking': 'high'},
            {'tool': tool, 'params': {'model': 'claude-haiku-5-5', 'provider': 'anthropic'},
             'models': codex, 'model': 'openai-codex/gpt-6.2-sol', 'thinking': 'medium'})
        self.assertEqual(exact, [
            ['setModel', 'anthropic/claude-haiku-5-5'], ['setThinkingLevel', 'xhigh'],
            ['toolResult', 'Switched from openai-codex/gpt-6.3-astra at medium to anthropic/claude-haiku-5-5 at xhigh.']])
        self.assertEqual(tier, exact)
        self.assertEqual(same_model, [['setThinkingLevel', 'high'],
                                      ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at medium to anthropic/claude-haiku-5-5 at high.']])
        self.assertEqual(effort_only, [['setThinkingLevel', 'high'], ['toolResult', 'Unchanged: anthropic/claude-haiku-5-5 at high.']])
        self.assertEqual(kept_effort, [['setModel', 'anthropic/claude-haiku-5-5'],
                                       ['toolResult', 'Switched from openai-codex/gpt-6.2-sol at medium to anthropic/claude-haiku-5-5 at medium.']])

    CAP_MODELS = ['anthropic/claude-haiku-5-5', 'anthropic/claude-opus-5-6', 'anthropic/claude-sonnet-5-6',
                  'openai-codex/gpt-6.3-astra']

    def named_step(self, model, provider, current='anthropic/claude-haiku-5-5', thinking='high', **params):
        return {'tool': 'agent_config_use_phase_model', 'params': {'model': model, 'provider': provider, **params},
                'models': self.CAP_MODELS, 'model': current, 'thinking': thinking}

    def test_opus_and_astra_never_inherit_an_effort_above_medium(self):
        opus, astra, future, default = self.run_steps(
            self.named_step('opus', 'anthropic'),
            self.named_step('gpt-6.3-astra', 'openai-codex'),
            {**self.named_step('claude-opus-7', 'anthropic', thinking='max'),
             'models': ['anthropic/claude-opus-7']},
            {**self.named_step('opus', 'anthropic', thinking='medium'), 'defaultThinking': 'high'})
        self.assertEqual(opus, [
            ['setModel', 'anthropic/claude-opus-5-6'], ['setThinkingLevel', 'medium'],
            ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at high to anthropic/claude-opus-5-6 at medium.']])
        self.assertEqual(astra[-1], ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at high to '
                                                   'openai-codex/gpt-6.3-astra at medium.'])
        self.assertEqual(future[-1], ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at max to '
                                                    'anthropic/claude-opus-7 at medium.'])
        self.assertEqual(default[-1], ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at medium to '
                                                     'anthropic/claude-opus-5-6 at medium.'])

    def test_effort_cap_leaves_requested_lower_and_other_models_alone(self):
        explicit, low, sonnet = self.run_steps(
            self.named_step('opus', 'anthropic', effort='high'),
            self.named_step('opus', 'anthropic', thinking='low'),
            self.named_step('sonnet', 'anthropic'))
        self.assertTrue(explicit[-1][1].endswith('anthropic/claude-opus-5-6 at high.'), explicit)
        self.assertTrue(low[-1][1].endswith('anthropic/claude-opus-5-6 at low.'), low)
        self.assertTrue(sonnet[-1][1].endswith('anthropic/claude-sonnet-5-6 at high.'), sonnet)

    def test_a_model_selected_by_hand_is_capped(self):
        opus, haiku = self.run_steps(
            self.session_step(event='model_select', payload={'model': {'provider': 'anthropic', 'id': 'claude-opus-5-6'}},
                              thinking='xhigh'),
            self.session_step(event='model_select', payload={'model': {'provider': 'anthropic', 'id': 'claude-haiku-5-5'}},
                              thinking='xhigh'))
        self.assertEqual(opus, [['setThinkingLevel', 'medium']])
        self.assertEqual(haiku, [])

    def test_a_level_given_in_models_is_kept(self):
        opus = 'anthropic/claude-opus-5-6'
        asked = {'argv': ['--models', f'{opus}:high'], 'scoped': [f'{opus}:high'], 'thinking': 'high'}
        select = {'event': 'model_select', 'payload': {'model': {'provider': 'anthropic', 'id': 'claude-opus-5-6'}}}
        start = {'event': 'session_start', 'payload': {'reason': 'startup'}, 'model': opus}
        outputs = self.run_steps(
            self.session_step(**start, **asked),
            self.session_step(**select, **asked),
            # The same scope coming from the standing enabledModels setting.
            self.session_step(**select, scoped=[f'{opus}:high'], thinking='high'),
            self.session_step(**select, **{**asked, 'thinking': 'xhigh'}),
            # Pi runs a requested xhigh at the model's highest level.
            self.session_step(**select, argv=['--models', f'{opus}:xhigh'], scoped=[f'{opus}:xhigh'], thinking='high',
                              clamp='high'))
        changes = [[call for call in output if call[0] == 'setThinkingLevel'] for output in outputs]
        capped = [['setThinkingLevel', 'medium']]
        self.assertEqual(changes, [[], [], capped, [['setThinkingLevel', 'high'], *capped],
                                   [['setThinkingLevel', 'xhigh']]])

    def test_session_start_caps_an_effort_nobody_asked_for(self):
        def chosen(model_id):
            return {'type': 'model_change', 'provider': 'anthropic', 'modelId': model_id}

        level = {'type': 'thinking_level_change', 'thinkingLevel': 'high'}
        recorded = [chosen('claude-opus-5-6'), level, user_entry(1)]
        other_model = [chosen('claude-haiku-5-5'), level, user_entry(1)]
        answered = {'type': 'message', 'message': {'role': 'assistant', 'provider': 'anthropic', 'model': 'claude-opus-5-6'}}

        def start(reason='startup', model='anthropic/claude-opus-5-6', **extra):
            return self.session_step(event='session_start', payload={'reason': reason}, model=model,
                                     thinking='high', **extra)

        capped = [['setThinkingLevel', 'medium']]
        cases = {
            'startup': (start(), capped),
            'new session': (start('new'), capped),
            'resumed session': (start(branch=recorded), []),
            'resume from the picker': (start('resume', branch=recorded), []),
            'same model named on the command line': (start(argv=['--model', 'opus'], branch=recorded), []),
            'last answered by this model': (start(branch=[*other_model, answered]), []),
            'level chosen after Pi recorded its default': (
                start(branch=[chosen('claude-opus-5-6'), user_entry(1), level, level]), []),
            'another model than the recorded one': (start('resume', branch=other_model), capped),
            # Pi records its default level on such a session before session_start.
            'resumed session without a recorded level': (start(branch=[chosen('claude-opus-5-6'), user_entry(1), level]),
                                                         capped),
            'thinking flag': (start(argv=['--thinking', 'high']), []),
            'model with an effort': (start(argv=['--model', 'anthropic/claude-opus-5-6:high']), []),
            'reload': (start('reload'), []),
            'usage probe': (start(argv=['--usage']), []),
            'uncapped model': (start(model='anthropic/claude-haiku-5-5'), []),
        }
        outputs = self.run_steps(*(step for step, _ in cases.values()))
        for (name, (_, expected)), output in zip(cases.items(), outputs):
            with self.subTest(name):
                self.assertEqual([call for call in output if call[0] == 'setThinkingLevel'], expected)

    def test_explicit_model_rejects_ambiguous_or_partial_requests_without_a_substitute(self):
        models = ['openai-codex/shared-model', 'anthropic/shared-model', 'openai-codex/gpt-6.2-sol']
        tool = 'agent_config_use_phase_model'
        tier_without_provider, ambiguous, bad_effort, mixed, empty_model, unauthenticated, clamped = self.run_steps(
            {'tool': tool, 'params': {'model': 'haiku'}, 'models': models, 'model': 'openai-codex/gpt-6.2-sol'},
            {'tool': tool, 'params': {'model': 'shared-model'}, 'models': models, 'model': 'openai-codex/gpt-6.2-sol'},
            {'tool': tool, 'params': {'model': 'gpt-6.2-sol', 'effort': 'turbo'}, 'models': models,
             'model': 'openai-codex/gpt-6.2-sol'},
            {'tool': tool, 'params': {'phase': 'implement', 'effort': 'high'}, 'models': models,
             'model': 'openai-codex/gpt-6.2-sol'},
            {'tool': tool, 'params': {'provider': 'anthropic'}, 'models': models, 'model': 'openai-codex/gpt-6.2-sol'},
            {'tool': tool, 'params': {'model': 'shared-model', 'provider': 'anthropic', 'effort': 'high'},
             'models': models, 'model': 'openai-codex/gpt-6.2-sol', 'setModelOk': False},
            {'tool': tool, 'params': {'model': 'shared-model', 'provider': 'anthropic', 'effort': 'xhigh'},
             'models': models, 'model': 'openai-codex/gpt-6.2-sol', 'clamp': 'high'})
        self.assertEqual(tier_without_provider, [['toolError', 'a Claude tier needs a provider']])
        self.assertEqual(ambiguous, [['toolError', 'shared-model is ambiguous; give a provider']])
        self.assertEqual(bad_effort, [['toolError', 'turbo is not a thinking level']])
        self.assertEqual(mixed, [['toolError', 'phase cannot be combined with model, provider or effort']])
        self.assertEqual(empty_model, [['toolError', 'give a phase, or a model with an optional provider and effort']])
        self.assertEqual(unauthenticated[-1], ['toolError', 'anthropic/shared-model has no configured authentication'])
        self.assertEqual(clamped[-1], ['toolError', 'anthropic/shared-model at xhigh was requested but anthropic/shared-model at high is in effect; the switch may be partial'])

    def test_phase_model_tool_reports_the_level_pi_keeps_without_failing(self):
        claude = ['anthropic/claude-haiku-5-5', 'anthropic/claude-opus-5-6']
        clamped, = self.run_steps(
            {'tool': 'agent_config_use_phase_model', 'params': {'phase': 'implement'}, 'models': claude,
             'model': 'anthropic/claude-opus-5-6', 'thinking': 'medium', 'clamp': 'high'})
        self.assertEqual(clamped, [['setModel', 'anthropic/claude-haiku-5-5'], ['setThinkingLevel', 'xhigh'],
                                   ['toolResult', 'Switched from anthropic/claude-opus-5-6 at medium to anthropic/claude-haiku-5-5 at high.']])

    def test_phase_model_tool_prefers_the_latest_version_and_its_alias_over_snapshots(self):
        tool = 'agent_config_use_phase_model'
        for models, expected in (
            (['anthropic/claude-haiku-4-20250514', 'anthropic/claude-haiku-4-5', 'anthropic/claude-opus-5-6'],
             'anthropic/claude-haiku-4-5'),
            (['anthropic/claude-haiku-4-20250514', 'anthropic/claude-haiku-4', 'anthropic/claude-opus-5-6'],
             'anthropic/claude-haiku-4'),
        ):
            with self.subTest(expected=expected):
                result, = self.run_steps({'tool': tool, 'params': {'phase': 'implement'}, 'models': models})
                self.assertEqual(result[0], ['setModel', expected])
        ambiguous, = self.run_steps({'tool': tool, 'params': {'phase': 'implement'}, 'models': [
            'anthropic/claude-haiku-4-20250514', 'anthropic/claude-haiku-4-20250601', 'anthropic/claude-opus-5-6']})
        self.assertEqual(ambiguous[0][0], 'toolError')
        self.assertIn('ambiguous', ambiguous[0][1])

    def test_pi_route_plan_from_anthropic(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available'], 'anthropic': ['available']})
        plan, = self.run_steps(self.use_phase('plan', 'anthropic/claude-opus-5-6'))
        self.assertEqual(plan, [
            ['setModel', 'openai-codex/gpt-6.3-astra'], ['setThinkingLevel', 'medium'],
            ['toolResult', 'Switched from anthropic/claude-opus-5-6 at medium to openai-codex/gpt-6.3-astra at medium '
                           '(openai-codex preferred for plan).']])

    def test_pi_route_falls_back_when_the_preferred_quota_is_exhausted(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': ['available']})
        fallback, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5', thinking='high'))
        self.assertEqual(fallback, [
            ['setModel', 'anthropic/claude-opus-5-6'], ['setThinkingLevel', 'medium'], ['setThinkingLevel', 'medium'],
            ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at high to anthropic/claude-opus-5-6 at medium '
                           '(openai-codex quota exhausted).']])

    def test_pi_route_pr_bump_release_falls_back_to_terra_when_anthropic_is_exhausted(self):
        self.use_routes({**self.ROUTED, 'pr-bump-release': ['anthropic/claude-haiku-5-5:medium', 'openai-codex/gpt-6.1-terra:medium']})
        self.with_quota_probe({'anthropic': ['exhausted'], 'openai-codex': ['available']})
        fallback, = self.run_steps({**self.use_phase('pr-bump-release', 'anthropic/claude-opus-5-6'),
                                    'models': self.ROUTE_MODELS + ['openai-codex/gpt-6.1-terra']})
        self.assertEqual(fallback, [
            ['setModel', 'openai-codex/gpt-6.1-terra'], ['setThinkingLevel', 'medium'],
            ['toolResult', 'Switched from anthropic/claude-opus-5-6 at medium to openai-codex/gpt-6.1-terra at medium '
                           '(anthropic quota exhausted).']])

    def test_pi_route_stops_when_both_quotas_are_exhausted(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': ['exhausted']})
        both, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
        self.assertEqual(both, [['toolError', 'both openai-codex and anthropic quotas are exhausted for phase plan']])

    def test_unknown_quota_keeps_the_preferred_cell(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['unknown']})
        preferred, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
        self.assertEqual(preferred, [
            ['setModel', 'openai-codex/gpt-6.3-astra'], ['setThinkingLevel', 'medium'],
            ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at medium to openai-codex/gpt-6.3-astra at medium '
                           '(openai-codex preferred for plan, openai-codex quota unknown: no usage reading).']])

    STALE = {'weekly': 100, 'stale': True, 'warning': 'rate limited; retry in 4m'}
    PAST_RESET = '2000-01-01T00:00:00.000Z'

    def test_only_a_current_visible_exhausted_window_triggers_fallback(self):
        self.use_routes(self.ROUTED)
        cases = [
            (self.STALE, 'stale reading'),
            ({'weekly': 100, 'weeklyResetsAt': self.PAST_RESET, 'sessionHidden': True}, 'no current window'),
            ({'weekly': 100, 'weeklyResetsAt': self.PAST_RESET}, 'available'),
            ({'session': 100, 'sessionHidden': True, 'weekly': 99.9}, 'available'),
            ({'weekly': 100, 'status': 'error'}, 'usage error: error'),
            ({'status': 'error', 'error': 'HTTP 401'}, 'usage error: HTTP 401'),
            ({'weekly': 100, 'weeklyResetsAt': 'invalid'}, 'available'),
            ({'session': 100, 'weeklyResetsAt': self.PAST_RESET}, 'exhausted'),
            ({'sessionResetsAt': self.PAST_RESET, 'weekly': 100}, 'exhausted'),
        ]
        for reading, expected in cases:
            with self.subTest(reading=reading):
                self.with_quota_probe({'openai-codex': [reading], 'anthropic': ['available']})
                chosen, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
                exhausted = expected == 'exhausted'
                self.assertIn(['setModel', 'anthropic/claude-opus-5-6' if exhausted else 'openai-codex/gpt-6.3-astra'],
                              chosen)
                reason = {'exhausted': '(openai-codex quota exhausted).',
                          'available': '(openai-codex preferred for plan).'}.get(
                    expected, f'(openai-codex preferred for plan, openai-codex quota unknown: {expected}).')
                self.assertIn(reason, chosen[-1][1])

    def test_quota_probe_timeout_is_named(self):
        self.use_routes(self.ROUTED)
        self.write_extension(probe_ms=500)
        self.with_quota_probe({'openai-codex': ['hang']})
        chosen, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
        self.assertIn(['setModel', 'openai-codex/gpt-6.3-astra'], chosen)
        self.assertIn('(openai-codex preferred for plan, openai-codex quota unknown: no answer in 0.5 s).', chosen[-1][1])

    def test_unknown_fallback_quota_is_named(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': [self.STALE]})
        chosen, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
        self.assertIn('(openai-codex quota exhausted, anthropic quota unknown: stale reading).', chosen[-1][1])

    def test_stale_fallback_reading_does_not_block_the_route(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': [self.STALE]})
        fallback, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
        self.assertIn(['setModel', 'anthropic/claude-opus-5-6'], fallback)

    def test_quota_error_on_the_routed_cell_fails_over_once_mid_run(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted', 'available'], 'anthropic': ['available', 'exhausted']})
        routed, error, switched, fallback_error, fallback_settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            self.message_end('openai-codex', 'gpt-6.3-astra'),
            self.settle('openai-codex/gpt-6.3-astra'),
            self.message_end('anthropic', 'claude-opus-5-6'),
            self.settle('anthropic/claude-opus-5-6'))
        self.assertEqual(routed[-1][0], 'toolResult')
        self.assertEqual((error, fallback_error), ([], []))
        self.assertEqual(switched, [
            ['setModel', 'anthropic/claude-opus-5-6'], ['setThinkingLevel', 'medium'],
            ['notify', 'Switched from openai-codex/gpt-6.3-astra at medium to anthropic/claude-opus-5-6 at medium '
                       '(openai-codex quota exhausted mid-run)', 'warning'],
            ['result', {'entries': [
                {'type': 'custom', 'customType': TYPE, 'data': {'state': 'quota-failover',
                                                               'from': 'openai-codex/gpt-6.3-astra',
                                                               'to': 'anthropic/claude-opus-5-6'}},
                {'type': 'custom_message', 'customType': 'agent-config-quota-failover',
                 'content': 'The previous model hit its subscription quota; continue the task from where it stopped.',
                 'display': False}], 'continue': True}]])
        self.assertEqual(fallback_settle, [])

    def test_only_selecting_the_phase_again_rearms_failover(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted', 'available', 'exhausted'],
                               'anthropic': ['available']})
        choose = self.use_phase('plan', 'anthropic/claude-haiku-5-5')
        error = self.message_end('openai-codex', 'gpt-6.3-astra')
        settle = self.settle('openai-codex/gpt-6.3-astra')
        _, _, first, _, _, manual, _, _, rearmed = self.run_steps(
            choose, error, settle, self.selected('openai-codex', 'gpt-6.3-astra'), error, settle,
            choose, error, settle)
        self.assertEqual(manual, [])
        for switched in (first, rearmed):
            self.assertIn(['setModel', 'anthropic/claude-opus-5-6'], switched)

    def test_quota_failover_stops_when_both_quotas_are_exhausted(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': ['exhausted']})
        _, _, settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            self.message_end('openai-codex', 'gpt-6.3-astra'),
            self.settle('openai-codex/gpt-6.3-astra'))
        self.assertEqual(settle, [['notify', 'both openai-codex and anthropic quotas are exhausted for phase plan', 'error']])

    def test_print_reviewer_reports_mid_run_failover_or_failure_on_stderr(self):
        self.use_routes({'review-deep': self.ROUTED['plan']})
        model = 'openai-codex/gpt-6.3-astra'
        cases = [
            ('available', True, 'anthropic/claude-opus-5-6 at medium (openai-codex quota exhausted mid-run)'),
            ('exhausted', True, 'both openai-codex and anthropic quotas are exhausted for phase review-deep'),
            ('available', False, 'anthropic/claude-opus-5-6 has no configured authentication'),
        ]
        for quota, auth, message in cases:
            with self.subTest(quota=quota, auth=auth):
                self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': [quota]})
                _, _, settled = self.run_steps(
                    self.launch('review-deep', model), self.message_end('openai-codex', 'gpt-6.3-astra'),
                    {**self.settle(model), 'hasUI': False, 'setModelOk': auth})
                self.assertIn(message, ''.join(text for kind, text in settled if kind == 'stderr'))
                self.assertEqual(settled[-1][0] == 'result', auth and quota == 'available')

    def test_quota_failover_needs_a_confirmed_quota_error_on_the_routed_cell(self):
        self.use_routes(self.ROUTED)
        cases = {
            'quota still available': ({'openai-codex': ['available', 'available']},
                                      [self.message_end('openai-codex', 'gpt-6.3-astra')]),
            'quota unknown': ({'openai-codex': ['available', 'unknown']},
                              [self.message_end('openai-codex', 'gpt-6.3-astra')]),
            'error from another cell': ({'openai-codex': ['available', 'exhausted']},
                                        [self.message_end('anthropic', 'claude-opus-5-6')]),
            'message ended normally': ({'openai-codex': ['available', 'exhausted']},
                                       [self.message_end('openai-codex', 'gpt-6.3-astra', stop='stop')]),
        }
        for name, (plan, messages) in cases.items():
            with self.subTest(name):
                self.with_quota_probe(plan)
                *_, settle = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'), *messages,
                                            self.settle('openai-codex/gpt-6.3-astra'))
                expected = [['notify', 'No quota failover for phase plan: openai-codex quota unknown: no usage reading',
                             'warning']] if name == 'quota unknown' else []
                self.assertEqual(settle, expected)

    def test_quota_failover_names_an_unknown_other_quota(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': ['unknown']})
        *_, settle = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
                                    self.message_end('openai-codex', 'gpt-6.3-astra'),
                                    self.settle('openai-codex/gpt-6.3-astra'))
        self.assertIn(['setModel', 'anthropic/claude-opus-5-6'], settle)
        self.assertIn(['notify', 'Switched from openai-codex/gpt-6.3-astra at medium to anthropic/claude-opus-5-6 at '
                       'medium (openai-codex quota exhausted mid-run, anthropic quota unknown: no usage reading)',
                       'warning'], settle)

    def test_model_chosen_during_the_failover_probes_is_kept(self):
        self.use_routes(self.ROUTED)
        cases = {'outside the route': 'claude-haiku-5-5', 'the other cell': 'claude-opus-5-6'}
        for name, model in cases.items():
            with self.subTest(name):
                self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': ['available']})
                *_, settle = self.run_steps(
                    self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
                    self.message_end('openai-codex', 'gpt-6.3-astra'),
                    {**self.settle('openai-codex/gpt-6.3-astra'), 'selectDuring': {'provider': 'anthropic', 'id': model}})
                self.assertEqual(settle, [])

    def test_abort_during_the_failover_probes_changes_nothing(self):
        self.use_routes(self.ROUTED)
        cases = {
            'other cell': ('anthropic', {'openai-codex': ['available', 'exhausted'], 'anthropic': ['hang']}),
            'active cell': ('openai-codex', {'openai-codex': ['available', 'hang'], 'anthropic': ['available']}),
        }
        for name, (provider, plan) in cases.items():
            with self.subTest(name):
                self.with_quota_probe(plan)
                *_, settle = self.run_steps(
                    self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
                    self.message_end('openai-codex', 'gpt-6.3-astra'),
                    {**self.settle('openai-codex/gpt-6.3-astra'), 'abortDuring': provider})
                self.assertEqual(settle, [])

    def test_a_retried_quota_error_keeps_only_an_exhausted_reading(self):
        self.use_routes(self.ROUTED)
        model = 'openai-codex/gpt-6.3-astra'
        error = self.message_end('openai-codex', 'gpt-6.3-astra')
        cases = {
            'exhausted at the first attempt': (['available', 'exhausted'], ['openai-codex', 'openai-codex', 'anthropic']),
            'exhausted between attempts': (['available', 'available', 'exhausted'],
                                           ['openai-codex', 'openai-codex', 'openai-codex', 'anthropic']),
        }
        for name, (answers, probed) in cases.items():
            with self.subTest(name):
                self.with_quota_probe({'openai-codex': answers, 'anthropic': ['available']})
                *_, settle = self.run_steps(
                    self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
                    error,
                    self.session_step(event='agent_end', payload={'messages': []}, model=model,
                                      models=self.ROUTE_MODELS),
                    self.session_step(event='agent_start', payload={}, model=model),
                    error,
                    self.settle(model))
                self.assertIn(['setModel', 'anthropic/claude-opus-5-6'], settle)
                self.assertEqual((self.root / 'probes.log').read_text().splitlines(), probed)

    def test_a_retried_quota_error_waits_for_a_hanging_probe_once(self):
        self.use_routes(self.ROUTED)
        self.write_extension(probe_ms=5000)
        self.with_quota_probe({'openai-codex': ['available', 'hang'], 'anthropic': ['available']})
        model = 'openai-codex/gpt-6.3-astra'
        error = self.message_end('openai-codex', 'gpt-6.3-astra')
        *_, settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            error,
            self.session_step(event='agent_end', payload={'messages': []}, model=model, models=self.ROUTE_MODELS),
            self.session_step(event='agent_start', payload={}, model=model),
            error,
            self.settle(model))
        self.assertEqual(settle, [['notify', 'No quota failover for phase plan: openai-codex quota unknown: '
                                             'no answer in 5 s', 'warning']])
        self.assertEqual((self.root / 'probes.log').read_text().splitlines(), ['openai-codex', 'openai-codex'])

    def test_quota_error_is_cleared_by_a_new_run_and_by_any_other_message(self):
        self.use_routes(self.ROUTED)
        clearing = {
            'new run': self.session_step(event='agent_start', payload={}, model='openai-codex/gpt-6.3-astra'),
            'message of another model': self.message_end('anthropic', 'claude-haiku-5-5'),
        }
        for name, step in clearing.items():
            with self.subTest(name):
                self.with_quota_probe({'openai-codex': ['available', 'exhausted']})
                *_, settle = self.run_steps(
                    self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
                    self.message_end('openai-codex', 'gpt-6.3-astra'),
                    step,
                    self.settle('openai-codex/gpt-6.3-astra'))
                self.assertEqual(settle, [])

    def test_model_chosen_outside_the_route_ends_it(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted']})
        *_, settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            self.selected('anthropic', 'claude-haiku-5-5'),
            self.selected('openai-codex', 'gpt-6.3-astra'),
            self.message_end('openai-codex', 'gpt-6.3-astra'),
            self.settle('openai-codex/gpt-6.3-astra'))
        self.assertEqual(settle, [])

    def test_cell_chosen_by_hand_keeps_the_route_on_that_cell(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available'], 'anthropic': ['exhausted']})
        *_, settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            self.selected('anthropic', 'claude-opus-5-6'),
            self.message_end('anthropic', 'claude-opus-5-6'),
            self.settle('anthropic/claude-opus-5-6'))
        self.assertIn(['setModel', 'openai-codex/gpt-6.3-astra'], settle)

    def test_quota_probe_that_prints_too_much_reads_as_unknown(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['flood']})
        preferred, = self.run_steps(self.use_phase('plan', 'anthropic/claude-haiku-5-5'))
        self.assertEqual(preferred, [
            ['setModel', 'openai-codex/gpt-6.3-astra'], ['setThinkingLevel', 'medium'],
            ['toolResult', 'Switched from anthropic/claude-haiku-5-5 at medium to openai-codex/gpt-6.3-astra at medium '
                           '(openai-codex preferred for plan, openai-codex quota unknown: too much output).']])

    def test_explicit_model_choice_ends_the_route(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': ['available']})
        routed, named, error, settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            {'tool': 'agent_config_use_phase_model', 'params': {'model': 'gpt-6.3-astra', 'provider': 'openai-codex'},
             'models': self.ROUTE_MODELS, 'model': 'openai-codex/gpt-6.3-astra', 'thinking': 'medium'},
            self.message_end('openai-codex', 'gpt-6.3-astra'),
            self.settle('openai-codex/gpt-6.3-astra'))
        self.assertEqual(named, [['toolResult', 'Unchanged: openai-codex/gpt-6.3-astra at medium.']])
        self.assertEqual((error, settle), ([], []))

    def test_automatic_handoff_in_progress_adds_no_quota_continuation(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': ['available']})
        _, _, handoff, settle = self.run_steps(
            self.use_phase('plan', 'anthropic/claude-haiku-5-5'),
            self.message_end('openai-codex', 'gpt-6.3-astra'),
            self.turn(130000, model='openai-codex/gpt-6.3-astra'),
            self.settle('openai-codex/gpt-6.3-astra'))
        self.assertIn(['abort'], handoff)
        self.assertEqual(settle, [])

    def preview(self, phase, model='anthropic/claude-opus-5-6'):
        return {**self.use_phase(phase, model), 'params': {'phase': phase, 'preview': True}}

    def launch(self, phase, model, has_ui=False, thinking='medium', **extra):
        return self.session_step(event='session_start', payload={'reason': 'startup'}, flags={'agent-config-phase': phase},
                                 model=model, models=self.ROUTE_MODELS, thinking=thinking, hasUI=has_ui, **extra)

    def prompt(self, model, has_ui=False):
        return self.session_step(event='input', payload={'text': 'review', 'source': 'interactive'}, model=model,
                                 hasUI=has_ui)

    BOOSTED = 'anthropic/claude-sonnet-5-6'

    def test_active_boost_replaces_the_route_of_its_phases_only(self):
        self.use_boost('2999-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        implement, preview, diag = self.run_steps(self.use_phase('implement', 'anthropic/claude-opus-5-6'),
                                                  self.preview('implement'), self.preview('diag'))
        reason = '(anthropic preferred for implement, max limit boost until 2999-01-01T00:00:00.000Z)'
        self.assertEqual(implement, [
            ['setModel', self.BOOSTED], ['setThinkingLevel', 'medium'],
            ['toolResult', f'Switched from anthropic/claude-opus-5-6 at medium to {self.BOOSTED} at medium {reason}.']])
        self.assertIn(f'Current choice: {self.BOOSTED} at medium {reason}', preview[0][1])
        self.assertIn('Current choice: openai-codex/gpt-6.3-astra at medium (openai-codex preferred for diag).',
                      diag[0][1])

    def test_a_local_boost_is_reported_as_set_locally(self):
        self.local = {'version': 1, 'boost': {'provider': 'anthropic', 'mode': 'max', 'until': '2999-01-01T00:00:00+00:00'}}
        self.use_boost('2000-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        implement, diag = self.run_steps(self.preview('implement'), self.preview('diag'))
        self.assertIn('(anthropic preferred for implement, max limit boost until 2999-01-01T00:00:00.000Z, set locally)',
                      implement[0][1])
        self.assertIn('(openai-codex preferred for diag)', diag[0][1])

    def test_an_expired_local_boost_returns_to_the_released_boost(self):
        self.local = {'version': 1, 'boost': {'provider': 'anthropic', 'mode': 'max', 'until': '2000-01-01T00:00:00+00:00'}}
        self.use_boost('2999-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        preview, = self.run_steps(self.preview('implement'))
        self.assertIn('(anthropic preferred for implement, max limit boost until 2999-01-01T00:00:00.000Z)',
                      preview[0][1])

    def test_a_running_local_boost_replaces_the_running_released_one(self):
        self.local = {'version': 1, 'boost': {'provider': 'anthropic', 'mode': 'medium',
                                             'until': '2999-01-01T00:00:00+00:00'}}
        released = ['anthropic/claude-sonnet-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']
        self.use_routes(self.ROUTED, boostRoutes={'anthropic': {
            'max': {'implement': released, 'plan': ['anthropic/claude-sonnet-5-6:medium', self.ROUTED['plan'][0]]},
            'medium': {'implement': ['anthropic/claude-opus-5-6:medium', 'openai-codex/gpt-6.2-sol:medium']}}},
            activeBoost={'provider': 'anthropic', 'mode': 'max', 'until': '2999-01-01T00:00:00+00:00'})
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        implement, plan = self.run_steps(self.preview('implement'), self.preview('plan'))
        self.assertIn('Current choice: anthropic/claude-opus-5-6 at medium (anthropic preferred for implement, '
                      'medium limit boost until 2999-01-01T00:00:00.000Z, set locally)', implement[0][1])
        self.assertIn('Current choice: openai-codex/gpt-6.3-astra at medium (openai-codex preferred for plan).',
                      plan[0][1])

    def test_exhausted_boosted_provider_falls_back(self):
        self.use_boost('2999-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['exhausted'], 'openai-codex': ['available']})
        fallback, = self.run_steps(self.use_phase('implement', 'anthropic/claude-opus-5-6'))
        self.assertEqual(fallback[0], ['setModel', 'openai-codex/gpt-6.2-sol'])
        self.assertIn('(anthropic quota exhausted).', fallback[-1][1])

    def test_expired_boost_uses_the_normal_route(self):
        self.use_boost('2000-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        implement, = self.run_steps(self.use_phase('implement', 'anthropic/claude-opus-5-6'))
        self.assertEqual(implement, [
            ['setModel', 'anthropic/claude-haiku-5-5'], ['setThinkingLevel', 'high'],
            ['toolResult', 'Switched from anthropic/claude-opus-5-6 at medium to anthropic/claude-haiku-5-5 at high '
                           '(anthropic preferred for implement).']])

    def test_launch_phase_flag_uses_the_active_boost(self):
        self.use_boost('2999-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        start, = self.run_steps(self.launch('implement', 'anthropic/claude-opus-5-6'))
        self.assertEqual(start[0], ['setModel', self.BOOSTED])

    def test_handoff_launch_checks_the_boosted_cell(self):
        self.use_boost('2999-01-01T00:00:00+00:00')
        self.with_quota_probe({'anthropic': ['available'], 'openai-codex': ['available']})
        flags = '--provider anthropic --model claude-haiku-5-5 --thinking xhigh --agent-config-phase implement'
        *_, switch = self.handoff(self.launch_recap(self.other, flags=flags), switch_extra={
            'models': self.ROUTE_MODELS, 'unauthenticated': [self.BOOSTED]})
        self.assertIn(f'{self.BOOSTED} has no configured authentication', switch[-1][1])

    def test_preview_reports_the_current_choice_without_switching(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': ['available']})
        plan, diag = self.run_steps(self.preview('plan'), self.preview('diag'))
        self.assertEqual(plan, [['toolResult',
            'Phase plan is routed by quota: preferred openai-codex/gpt-6.3-astra at medium, fallback '
            'anthropic/claude-opus-5-6 at medium. Current choice: anthropic/claude-opus-5-6 at medium (openai-codex quota '
            'exhausted). Launch flags: --provider anthropic --model claude-opus-5-6 --thinking medium '
            '--agent-config-phase plan']])
        self.assertEqual(diag, [['toolResult',
            'Phase diag is routed by quota: preferred openai-codex/gpt-6.3-astra at medium, fallback '
            'anthropic/claude-opus-5-6 at medium. Current choice: anthropic/claude-opus-5-6 at medium (openai-codex quota '
            'exhausted). Launch flags: --provider anthropic --model claude-opus-5-6 --thinking medium '
            '--agent-config-phase diag']])

    def test_unrouted_review_preview_defers_to_the_review_table_without_probing(self):
        for routes in (None, self.ROUTED):
            with self.subTest(routes=routes):
                if routes:
                    self.use_routes(routes)
                review, typo = self.run_steps(self.preview('review-deep'), self.preview('review-typo'))
                self.assertEqual(review, [['toolResult', 'Phase review-deep has no quota route. Use the Review models table.']])
                self.assertEqual(typo[0][0], 'toolError')
                self.assertFalse((self.root / 'probes.log').exists())

    def test_phase_routes_from_each_provider_and_independent_review_launch(self):
        routes = {**self.ROUTED, 'plan-complex': self.ROUTED['plan'], 'review-deep': self.ROUTED['plan']}
        self.use_routes(routes)
        for phase, cells in routes.items():
            for initial in ('anthropic/claude-haiku-5-5', 'openai-codex/gpt-6.2-sol'):
                for exhausted in (False, True):
                    with self.subTest(phase=phase, initial=initial, exhausted=exhausted):
                        preferred = cells[0].split('/')[0]
                        fallback = cells[1].split('/')[0]
                        self.with_quota_probe({preferred: ['exhausted' if exhausted else 'available'],
                                               fallback: ['available']})
                        model, effort = cells[int(exhausted)].split(':')
                        if phase == 'review-deep':
                            preview, = self.run_steps(self.preview(phase, initial))
                            flags = shlex.split(preview[0][1].split('Launch flags: ')[1])
                            provider, model_id = model.split('/')
                            self.assertEqual(flags, ['--provider', provider, '--model', model_id, '--thinking', effort,
                                                     '--agent-config-phase', phase])
                            # A new process starts with the advertised flags and probes again before its first request.
                            args = dict(zip(flags[::2], flags[1::2]))
                            launch = self.launch(args['--agent-config-phase'], f"{args['--provider']}/{args['--model']}",
                                                 thinking=args['--thinking'])
                            chosen, = self.run_steps(launch)
                            self.assertEqual(chosen[-1][0], 'stderr')
                            self.assertEqual((self.root / 'probes.log').read_text().splitlines().count(preferred), 2)
                        else:
                            chosen, = self.run_steps(self.use_phase(phase, initial, thinking='low'))
                            self.assertEqual(chosen[-1][0], 'toolResult')
                        self.assertIn(['setThinkingLevel', effort], chosen)
                        self.assertIn(f'{model} at {effort} (', chosen[-1][1])
                        self.assertIn(f'{preferred} quota exhausted' if exhausted else f'{preferred} preferred', chosen[-1][1])

    def test_preview_needs_a_phase_and_reports_exhausted_quotas(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': ['exhausted']})
        named, both = self.run_steps(
            {**self.use_phase('plan', 'anthropic/claude-opus-5-6'), 'params': {'model': 'opus', 'preview': True}},
            self.preview('plan'))
        self.assertEqual(named, [['toolError', 'preview needs a phase']])
        self.assertEqual(both, [['toolError', 'both openai-codex and anthropic quotas are exhausted for phase plan']])

    def test_launch_phase_flag_routes_before_the_first_request_and_arms_the_failover(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available', 'exhausted'], 'anthropic': ['available']})
        start, prompt, _, settle = self.run_steps(
            self.launch('plan', 'anthropic/claude-opus-5-6'),
            self.prompt('openai-codex/gpt-6.3-astra'),
            self.message_end('openai-codex', 'gpt-6.3-astra'),
            self.settle('openai-codex/gpt-6.3-astra'))
        self.assertEqual(start, [
            ['setModel', 'openai-codex/gpt-6.3-astra'], ['setThinkingLevel', 'medium'],
            ['stderr', '--agent-config-phase plan: Switched from anthropic/claude-opus-5-6 at medium to '
                       'openai-codex/gpt-6.3-astra at medium (openai-codex preferred for plan).\n']])
        self.assertEqual(prompt, [])
        self.assertEqual(settle[-1][1]['continue'], True)

    def test_launch_phase_that_cannot_be_routed_sends_nothing(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': ['exhausted']})
        cases = {'plan': 'both openai-codex and anthropic quotas are exhausted for phase plan',
                 'pr-bump-release': 'phase pr-bump-release has no quota route'}
        for phase, reason in cases.items():
            with self.subTest(phase):
                message = f'--agent-config-phase {phase}: {reason}; nothing was sent'
                start, prompt = self.run_steps(self.launch(phase, 'anthropic/claude-opus-5-6'),
                                               self.prompt('anthropic/claude-opus-5-6'))
                self.assertEqual(start, [])
                self.assertEqual(prompt, [['stderr', message + '\n'], ['result', {'action': 'handled'}],
                                          ['exitCode', 1]])

    def test_blocked_launch_in_the_tui_waits_for_a_model_change(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['exhausted'], 'anthropic': ['exhausted']})
        _, blocked, _, after = self.run_steps(
            self.launch('plan', 'anthropic/claude-opus-5-6', has_ui=True),
            self.prompt('anthropic/claude-opus-5-6', has_ui=True),
            self.session_step(event='model_select', payload={
                'source': 'set', 'model': {'provider': 'anthropic', 'id': 'claude-opus-5-6'}}),
            self.prompt('anthropic/claude-opus-5-6', has_ui=True))
        self.assertEqual(blocked, [
            ['notify', '--agent-config-phase plan: both openai-codex and anthropic quotas are exhausted for phase plan; '
                       'nothing was sent', 'error'],
            ['result', {'action': 'handled'}]])
        self.assertEqual(after, [])

    def test_usage_launch_or_launch_without_the_flag_never_routes(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'openai-codex': ['available'], 'anthropic': ['available']})
        usage, plain, resumed = self.run_steps(
            self.launch('plan', 'anthropic/claude-opus-5-6', argv=['--usage']),
            {**self.launch('plan', 'anthropic/claude-opus-5-6'), 'flags': {}},
            {**self.launch('plan', 'anthropic/claude-opus-5-6'), 'payload': {'reason': 'new'}})
        self.assertEqual((usage, plain, resumed), ([], [], []))
        self.assertFalse((self.root / 'probes.log').exists())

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
            'missing-model': self.launch_recap(self.other, flags='--provider anthropic'),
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

    def linked_worktree(self, name):
        path = self.root / name
        path.mkdir()
        (path / '.git').write_text(f'gitdir: {self.repo / ".git" / "worktrees" / name}\n')
        return path

    def require_lsof(self):
        if not shutil.which('lsof'):
            self.skipTest('lsof is not available')

    def session_started(self, cwd, reason='startup'):
        return self.session_step(cwd=str(cwd), event='session_start', payload={'reason': reason})

    def test_session_holds_the_root_of_its_linked_worktree(self):
        self.require_lsof()
        linked = self.linked_worktree('linked')
        _, held = self.run_steps(self.session_started(linked), {'call': 'held'})
        self.assertEqual(held, [str(linked)])

    def test_session_in_a_main_checkout_holds_nothing(self):
        self.require_lsof()
        _, held = self.run_steps(self.session_started(self.repo), {'call': 'held'})
        self.assertEqual(held, [])

    def test_reload_replaces_the_root_handle_without_leaking_one(self):
        self.require_lsof()
        linked = self.linked_worktree('linked')
        second = self.linked_worktree('second')
        _, reloaded, _, same, _, moved = self.run_steps(
            self.session_started(linked),
            {'call': 'reload', 'n': 1},
            self.session_started(linked, reason='reload'),
            {'call': 'held'},
            self.session_started(second, reason='reload'),
            {'call': 'held'},
        )
        self.assertEqual(reloaded, ['reloaded'])
        self.assertEqual(same, [str(linked)])
        self.assertEqual(moved, [str(second)])

    def test_session_in_a_deleted_directory_holds_nothing_and_warns(self):
        self.require_lsof()
        gone = self.root / 'gone'
        started, held = self.run_steps(self.session_started(gone), {'call': 'held'})
        self.assertEqual(held, [])
        self.assertIn(['notify', f'Handoff: the session directory {gone} is no longer a directory; '
                                 'nothing holds it against the worktree reaper', 'warning'], started)
        self.assertEqual([call for call in started if call[0] == 'notify' and call[2] == 'error'], [])

    def test_reload_after_the_held_worktree_is_deleted_releases_it(self):
        self.require_lsof()
        linked = self.linked_worktree('linked')
        started, held, _, reloaded, held_after = self.run_steps(
            self.session_started(linked),
            {'call': 'held'},
            {'call': 'remove', 'path': str(linked)},
            self.session_started(linked, reason='reload'),
            {'call': 'held'},
        )
        self.assertEqual(held, [str(linked)])
        self.assertEqual(held_after, [])
        self.assertIn(['notify', f'Handoff: the session directory {linked} is no longer a directory; '
                                 'nothing holds it against the worktree reaper', 'warning'], reloaded)
        self.assertEqual([call for call in reloaded if call[0] == 'notify' and call[2] == 'error'], [])

    def test_other_filesystem_errors_are_still_reported(self):
        self.require_lsof()
        loop = self.root / 'loop'
        loop.symlink_to(loop)
        started, held = self.run_steps(self.session_started(loop), {'call': 'held'})
        self.assertEqual(held, [])
        errors = [call for call in started if call[0] == 'notify' and call[2] == 'error']
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0][1].startswith('Handoff: ELOOP'), errors[0][1])

    def test_switch_holds_the_target_root_until_the_switch_settles(self):
        self.require_lsof()
        target = self.linked_worktree('target')
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                self.recap.write_text(self.launch_recap(target))
                before = [user_entry(1)]
                written = before + [written_entry(9, self.recap)]
                *_, switch, held = self.run_steps(
                    self.session_step(command=COMMAND, args='', branch=before, thinking='xhigh', tokens=80000),
                    self.settled(written),
                    self.session_step(command=COMMAND, args='switch', branch=written,
                                      switchCancelled=cancelled, recordHeld=True),
                    {'call': 'held'},
                )
                self.assertIn(['held', [str(target)]], switch)
                self.assertEqual(held, [])

    def test_recap_without_a_written_file_restores_the_effort_and_stays(self):
        start, settled = self.run_steps(
            self.session_step(command=COMMAND, args='', branch=[user_entry(1)], thinking='xhigh', tokens=80000),
            self.settled([user_entry(1)]))
        self.assertEqual(settled, [
            ['setThinkingLevel', 'xhigh'],
            ['appendEntry', TYPE, {'state': 'fallback', 'reason': 'no-recap-written'}],
            ['notify', 'Handoff wrote no recap file; staying in this session', 'warning'],
        ])

    def test_interrupted_recap_is_logged_as_aborted(self):
        start, settled = self.run_steps(
            self.session_step(command=COMMAND, args='', branch=[user_entry(1)], thinking='xhigh', tokens=80000),
            self.session_step(event='agent_settled', payload={'aborted': True}, branch=[user_entry(1)], tokens=80000))
        self.assertEqual(settled, [
            ['setThinkingLevel', 'xhigh'],
            ['appendEntry', TYPE, {'state': 'fallback', 'reason': 'aborted'}],
            ['notify', 'Handoff recap was interrupted; staying in this session', 'warning'],
        ])

    def test_idle_offer_waits_for_the_reply_to_a_question(self):
        question = [user_entry(1), assistant_entry(1, 'Which option, a or b?')]
        bold = [user_entry(1), assistant_entry(1, 'Ship it? **')]
        done = [user_entry(1), assistant_entry(1, 'Done.')]
        _, asked, bold_asked, answered = self.run_steps(
            self.turn(80000, tools=False), self.settled(question, tokens=80000),
            self.settled(bold, tokens=80000), self.settled(done, tokens=80000))
        self.assertEqual(asked, [])
        self.assertEqual(bold_asked, [])
        self.assertEqual(answered, [self.OFFER])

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
        start = self.session_step(event='session_start', payload={'reason': 'resume', 'previousSessionFile': 'x'},
                                  model=MODEL)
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

    def test_switch_records_the_launch_phase_and_rejects_an_unrouted_one(self):
        self.use_routes(self.ROUTED)
        flags = '--provider anthropic --model claude-haiku-5-5 --thinking xhigh --agent-config-phase'
        *_, switch = self.handoff(self.launch_recap(self.other, flags=f'{flags} implement'))
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        data = json.loads(Path(target).read_text().splitlines()[1])['data']
        self.assertEqual((data['state'], data['phase']), ('target', 'implement'))
        *_, unrouted = self.handoff(self.launch_recap(self.other, flags=f'{flags} pr-bump-release'))
        self.assertEqual(unrouted[-1][0:2], ['notify', 'Handoff not switched (unrouted-phase): phase pr-bump-release has no quota '
                                                       f'route; resume by hand with: {self.launch_recap(self.other, flags=f"{flags} pr-bump-release").splitlines()[2]}'])

    def test_switch_on_a_route_that_cannot_run_stays_in_the_source_session(self):
        self.use_routes(self.ROUTED)
        flags = '--provider anthropic --model claude-haiku-5-5 --thinking xhigh --agent-config-phase implement'
        recap = self.launch_recap(self.other, flags=flags)
        cases = {
            'both quotas exhausted': ({'anthropic': ['exhausted'], 'openai-codex': ['exhausted']}, {},
                                      'both anthropic and openai-codex quotas are exhausted for phase implement'),
            'chosen cell without authentication': ({'anthropic': ['exhausted'], 'openai-codex': ['available']},
                                                   {'models': self.ROUTE_MODELS,
                                                    'unauthenticated': ['openai-codex/gpt-6.2-sol']},
                                                   'openai-codex/gpt-6.2-sol has no configured authentication'),
        }
        for name, (plan, extra, detail) in cases.items():
            with self.subTest(name):
                self.with_quota_probe(plan)
                *_, switch = self.handoff(recap, switch_extra=extra)
                self.assertNotIn('switchSession', [call[0] for call in switch])
                self.assertEqual(self.fallback_reasons(switch), ['route-unavailable'])
                self.assertEqual(switch[-1][0:2], ['notify', 'Handoff not switched (route-unavailable): '
                                                   f'{detail}; resume by hand with: {recap.splitlines()[2]}'])

    def test_launch_record_phase_is_read_and_an_empty_one_falls_back(self):
        self.use_routes(self.ROUTED)
        *_, switch = self.handoff(self.record(phase='implement'))
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        data = json.loads(Path(target).read_text().splitlines()[1])['data']
        self.assertEqual(data['phase'], 'implement')
        _, _, invalid = self.handoff(self.record(phase=''))
        self.assertNotIn('switchSession', [call[0] for call in invalid])
        self.assertEqual(self.fallback_reasons(invalid), ['invalid-launch'])

    def test_resumed_target_with_a_phase_routes_again_before_the_kickoff(self):
        self.use_routes(self.ROUTED)
        self.with_quota_probe({'anthropic': ['available', 'exhausted'], 'openai-codex': ['exhausted']})
        target = custom_entry(1, 'target', provider='anthropic', model='claude-haiku-5-5', thinking='high',
                              phase='implement', recap=str(self.recap))
        start = self.session_step(event='session_start', payload={'reason': 'resume', 'previousSessionFile': 'x'},
                                  branch=[target], models=self.ROUTE_MODELS, model='anthropic/claude-haiku-5-5',
                                  thinking='high')
        kickoff = {**self.prompt('anthropic/claude-haiku-5-5', has_ui=True), 'payload': {'text': 'go', 'source': 'extension'}}
        routed, sent, blocked, held = self.run_steps(start, kickoff, start, kickoff)
        self.assertEqual(routed, [
            ['setThinkingLevel', 'high'],
            ['notify', '--agent-config-phase implement: Unchanged: anthropic/claude-haiku-5-5 at high (anthropic '
                       'preferred for implement).', 'info'],
            ['appendEntry', TYPE, {'state': 'started', 'applied': True}]])
        self.assertEqual(sent, [])
        self.assertEqual(blocked, [['appendEntry', TYPE, {'state': 'started', 'applied': False}]])
        self.assertEqual(held[-1], ['result', {'action': 'handled'}])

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
            {'call': 'parseLaunch', 'text': "cd '/x' && pi --model m '/r/notes.txt' 'go'"},
            {'call': 'parseLaunch', 'text': "cd '/x' && pi '@/r.md' 'go'"},
            {'call': 'parseLaunch', 'text': "cd '/x' && pi --model m --agent-config-phase plan '@/r.md' 'go'"})
        launch, wrapped, claude, bad_thinking, bare, relative, not_markdown, no_model, phased = results
        self.assertNotIn('phase', launch)
        self.assertEqual((phased['model'], phased['phase'], phased['recapPath']), ('m', 'plan', '/r.md'))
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
        # A Pi line without --model is kept, so that the switch can name the missing model.
        self.assertEqual((no_model['dir'], no_model['recapPath'], no_model['instruction']), ('/x', '/r.md', 'go'))
        self.assertNotIn('model', no_model)

    def test_switch_with_metadata_only_opens_the_target(self):
        metadata = {'client': 'pi', 'dir': str(self.other), 'provider': 'anthropic', 'model': 'claude-haiku-5-5',
                    'thinking': 'xhigh', 'recapPath': str(self.recap), 'instruction': INSTRUCTION}
        recap = (f'# Handoff — task: 271\n'
                 f'agent-config-launch-v1: {json.dumps(metadata)}\n\nBody without any command.\n')
        start, settled, switch = self.handoff(recap)
        self.assertEqual(start[-1], ['sendUserMessage', '/skill:handoff pi', {'expandPromptTemplates': True}])
        self.assertEqual(settled, [['sendUserMessage', f'/{COMMAND} switch', {'expandPromptTemplates': True}]])
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertEqual(switch, [
            ['appendEntry', TYPE, {'state': 'switched', 'target': target, 'dir': str(self.other)}],
            ['switchSession', target],
            ['nextSendUserMessage', f'{INSTRUCTION}\n\n{self.recap.read_text()}', None],
        ])

    def test_switch_with_a_misleading_command_in_prose_uses_the_metadata(self):
        metadata = {'client': 'pi', 'dir': str(self.other), 'provider': 'anthropic', 'model': 'claude-haiku-5-5',
                    'thinking': 'xhigh', 'recapPath': str(self.recap), 'instruction': INSTRUCTION}
        misleading = f"cd {shq(str(self.repo))} && pi --model openai-codex/gpt-6.2-sol {shq('@' + str(self.recap))} 'go'"
        recap = f'# Handoff — task: 271\nagent-config-launch-v1: {json.dumps(metadata)}\n\n{misleading}\n'
        _, _, switch = self.handoff(recap)
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertEqual(switch[0], ['appendEntry', TYPE, {'state': 'switched', 'target': target, 'dir': str(self.other)}])

    def record(self, directory=None, **changes):
        metadata = {'client': 'pi', 'dir': str(directory or self.other), 'provider': 'anthropic',
                    'model': 'claude-haiku-5-5', 'thinking': 'xhigh', 'recapPath': str(self.recap),
                    'instruction': INSTRUCTION, **changes}
        return f'# Handoff \u2014 task: 271\nagent-config-launch-v1: {json.dumps(metadata)}\n\nBody.\n'

    def fallback_reasons(self, switch):
        return [call[2]['reason'] for call in switch if call[0] == 'appendEntry' and call[2].get('state') == 'fallback']

    def test_launch_record_naming_another_recap_falls_back_without_switching(self):
        _, _, switch = self.handoff(self.record(recapPath=str(self.root / 'other.md')))
        self.assertNotIn('switchSession', [call[0] for call in switch])
        self.assertEqual(self.fallback_reasons(switch), ['invalid-launch'])

    def test_unknown_launch_record_version_falls_back(self):
        _, _, switch = self.handoff(self.record().replace('agent-config-launch-v1: ', 'agent-config-launch-v2: '))
        self.assertNotIn('switchSession', [call[0] for call in switch])
        self.assertEqual(self.fallback_reasons(switch), ['invalid-launch'])

    def test_launch_record_without_a_model_falls_back(self):
        _, _, switch = self.handoff(self.record(model=None))
        self.assertEqual(self.fallback_reasons(switch), ['invalid-launch'])

    def test_launch_record_without_effort_keeps_the_sessions_own_effort(self):
        _, _, switch = self.handoff(self.record(thinking=None), thinking='high')
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertEqual(json.loads(Path(target).read_text().splitlines()[1])['data']['thinking'], 'high')

    def test_launch_record_without_effort_caps_an_opus_target_only(self):
        for name, thinking, expected in (('inherited', None, 'medium'), ('requested', 'high', 'high')):
            with self.subTest(name):
                _, _, switch = self.handoff(self.record(model='claude-opus-5-6', thinking=thinking), thinking='high',
                                            switch_extra={'models': ['anthropic/claude-opus-5-6']})
                target = next(call[1] for call in switch if call[0] == 'switchSession')
                self.assertEqual(json.loads(Path(target).read_text().splitlines()[1])['data']['thinking'], expected)

    def test_switch_with_a_bare_recap_path_opens_the_target(self):
        recap = self.launch_recap(self.other).replace(shq('@' + str(self.recap)), shq(str(self.recap)))
        _, _, switch = self.handoff(recap)
        self.assertIn('switchSession', [call[0] for call in switch])

    def test_writer_phase_round_trips_into_the_target_and_the_manual_command(self):
        self.use_routes(self.ROUTED)
        checkout = self.root / "phase checkout"
        checkout.mkdir()
        git = ['git', '-C', str(checkout), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid']
        subprocess.run([*git, 'init', '-q', '-b', 'feature/271-x'], check=True, capture_output=True)
        subprocess.run([*git, 'commit', '-q', '--allow-empty', '-m', 'init'], check=True, capture_output=True)
        recap = '# Handoff \u2014 agent-config-public, task: 271\n\nBody.\n'
        writer = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/write-pi-handoff.py'), '--dir', str(checkout), '--task', '271',
             '--provider', 'anthropic', '--model', 'claude-haiku-5-5', '--thinking', 'xhigh',
             '--instruction', INSTRUCTION, '--phase', 'implement'],
            input=recap, capture_output=True, text=True, env={**os.environ, 'HOME': str(self.root / 'writer-home')})
        self.assertEqual(writer.returncode, 0, writer.stderr)
        written, command = writer.stdout.splitlines()
        path = written.removeprefix('written: ')
        _, _, switch = self.handoff_written(path)
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        target_data = json.loads(Path(target).read_text().splitlines()[1])['data']
        self.assertEqual(target_data['phase'], 'implement')
        argv = shlex.split(command)
        self.assertEqual(argv[argv.index('--thinking'):argv.index('--thinking') + 4],
                         ['--thinking', 'xhigh', '--agent-config-phase', 'implement'])

    def test_writer_output_round_trips_through_the_switch(self):
        """The real writer's file and launch line drive the switch; the manual command names the same target and kickoff."""
        checkout = self.root / "checkout's copy"
        checkout.mkdir()
        git = ['git', '-C', str(checkout), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid']
        subprocess.run([*git, 'init', '-q', '-b', 'feature/271-x'], check=True, capture_output=True)
        subprocess.run([*git, 'commit', '-q', '--allow-empty', '-m', 'init'], check=True, capture_output=True)
        # The prose launch line disagrees with the metadata: only the metadata may drive the switch.
        misleading = f"cd {shq(str(self.repo))} && pi --model openai-codex/gpt-6.2-sol {shq('@__RECAP_PATH__')} 'go'"
        recap = f'# Handoff \u2014 agent-config-public, task: 271\n{misleading}\n\nBody.\n'
        writer = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/write-pi-handoff.py'), '--dir', str(checkout), '--task', '271',
             '--provider', 'anthropic', '--model', 'claude-haiku-5-5', '--thinking', 'xhigh',
             '--instruction', INSTRUCTION],
            input=recap, capture_output=True, text=True, env={**os.environ, 'HOME': str(self.root / 'writer-home')})
        self.assertEqual(writer.returncode, 0, writer.stderr)
        written, command = writer.stdout.splitlines()
        path = written.removeprefix('written: ')
        stored = Path(path).read_text()
        self.assertNotIn('__RECAP_PATH__', stored)

        start, _, switch = self.handoff_written(path)
        self.assertEqual(start[-1], ['sendUserMessage', '/skill:handoff pi', {'expandPromptTemplates': True}])
        target = next(call[1] for call in switch if call[0] == 'switchSession')
        self.assertEqual(switch[0], ['appendEntry', TYPE, {'state': 'switched', 'target': target, 'dir': str(checkout)}])
        lines = [json.loads(line) for line in Path(target).read_text().splitlines()]
        self.assertEqual(lines[0]['cwd'], str(checkout))
        target_data = lines[1]['data']

        argv = shlex.split(command)
        self.assertEqual(len(argv), 12, argv)
        self.assertEqual(argv[:4], ['cd', str(checkout), '&&', 'pi'])
        self.assertEqual([argv[4], argv[6], argv[8]], ['--provider', '--model', '--thinking'])
        manual = {'provider': argv[5], 'model': argv[7], 'thinking': argv[9],
                  'recap': argv[10].removeprefix('@'), 'instruction': argv[11]}
        self.assertEqual(manual, {'provider': target_data['provider'], 'model': target_data['model'],
                                  'thinking': target_data['thinking'], 'recap': target_data['recap'],
                                  'instruction': INSTRUCTION})
        self.assertEqual(manual['recap'], path)
        self.assertEqual(switch[2], ['nextSendUserMessage', f"{manual['instruction']}\n\n{stored}", None])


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
        self.assertEqual([path.name for path, _, _ in changes],
                         [pi_extension.NAME, pi_extension.HANDOFF_NAME, pi_extension.RELOAD_NAME, pi_extension.COMMAND_GUARD_NAME])
        self.assertTrue(all(before is None for _, before, _ in changes))

    def test_prepare_removes_the_retired_worktree_guard(self):
        old = self.pi_home / 'extensions' / 'agent-config-worktree-guard.ts'
        old.write_text('// Managed by agent-config: worktree creation guard. Do not edit.\nexport default {};\n')
        changes = pi_extension.prepare(self.pi_home, self.source)
        self.assertEqual([path for path, _, after in changes if after is None], [old])

    def test_thresholds_come_from_the_offer_settings(self):
        self.settings.write_text('{"handoffOfferContextTokens": 1234, "handoffAutoContextTokens": 5678, '
                                 '"handoffOfferTimeoutSeconds": 7}')
        text = pi_extension.render_handoff(self.source)
        for line in ('const THRESHOLD = 1234;', 'const AUTO_THRESHOLD = 5678;', 'const OFFER_TIMEOUT_MS = 7000;'):
            self.assertIn(line, text)

    def test_invalid_automatic_threshold_or_timeout_fails_fast(self):
        for extra in ('"handoffAutoContextTokens": 77000, "handoffOfferTimeoutSeconds": 1',
                      '"handoffOfferTimeoutSeconds": 1',
                      '"handoffAutoContextTokens": 130000, "handoffOfferTimeoutSeconds": 0',
                      '"handoffAutoContextTokens": 130000'):
            with self.subTest(extra):
                self.settings.write_text(f'{{"handoffOfferContextTokens": 77000, {extra}}}')
                with self.assertRaises(ValueError):
                    pi_extension.render_handoff(self.source)

    def test_handoff_models_table_comes_from_the_source_that_ships_it(self):
        private = self.root / 'private'
        (private / 'instructions').mkdir(parents=True)
        (private / 'instructions/global.md').write_text(HANDOFF_TABLE)
        text = pi_extension.render_handoff(self.source, [self.source, private])
        self.assertIn('"implement": {"model": "haiku", "effort": "xhigh"}', text)
        self.assertIn('const EXECUTION_MODELS: Record<string, string[]> = {"claude": ["haiku"], "codex": ["gpt-6.1-terra"]};',
                      text)
        self.assertIn('= null;', pi_extension.render_handoff(self.source))
        (self.source / 'instructions').mkdir()
        (self.source / 'instructions/global.md').write_text(HANDOFF_TABLE)
        with self.assertRaisesRegex(ValueError, 'Exactly one source'):
            pi_extension.render_handoff(self.source, [self.source, private])

    def test_handoff_table_cells_above_medium_on_opus_or_astra_fail_rendering(self):
        (self.source / 'instructions').mkdir()
        for column, old, new in (('claude', 'haiku/xhigh', 'opus/high'), ('codex', 'gpt-6.1-terra/medium', 'gpt-6.3-astra/high')):
            with self.subTest(column):
                (self.source / 'instructions/global.md').write_text(HANDOFF_TABLE.replace(old, new, 1))
                with self.assertRaisesRegex(ValueError, f'{column}: .* must not exceed effort medium'):
                    pi_extension.render_handoff(self.source)

    def test_kiro_cells_above_medium_on_opus_fail_rendering(self):
        (self.source / 'instructions').mkdir()
        (self.source / 'instructions/global.md').write_text(
            '## Handoff models\n\n| phase | claude | codex | kiro |\n| --- | --- | --- | --- |\n'
            '| plan | opus/medium | gpt-6.2-sol/medium | claude-opus-5.6/high |\n')
        with self.assertRaisesRegex(ValueError, 'plan kiro: claude-opus-5.6 must not exceed effort medium'):
            pi_extension.render_handoff(self.source)

    def test_production_quota_deadline_outlasts_a_slow_usage_reading(self):
        # The routing tests replace this value, so only this one sees the shipped deadline.
        self.assertIn('\nconst QUOTA_PROBE_MS = 30_000;\n', pi_extension.render_handoff(self.source))

    def test_quota_routes_come_from_the_single_source_that_ships_them(self):
        routes = {'routes': {'plan': ['openai-codex/gpt-6.3-astra:medium', 'anthropic/claude-opus-5-6:medium']}}
        (self.source / 'settings').mkdir(exist_ok=True)
        (self.source / 'settings/pi-routes.json').write_text(json.dumps(routes))
        text = pi_extension.render_handoff(self.source)
        self.assertIn('const ROUTES: Record<string, [RouteCell, RouteCell]> | null = {"plan": [{"provider": "openai-codex", "id": "gpt-6.3-astra", "effort": "medium"}, {"provider": "anthropic", "id": "claude-opus-5-6", "effort": "medium"}]};', text)
        (self.source / 'settings/pi-routes.json').unlink()
        self.assertIn('const ROUTES: Record<string, [RouteCell, RouteCell]> | null = null;', pi_extension.render_handoff(self.source))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/sync-pi-extension.py'), '--pi-home', str(self.pi_home),
                               *args], capture_output=True, text=True, check=False)

    def test_cli_without_source_reads_the_table_from_the_active_profile(self):
        private = self.root / 'private'
        (private / 'instructions').mkdir(parents=True)
        (private / 'instructions/global.md').write_text(HANDOFF_TABLE)
        state = self.root / 'active-sources.json'
        state.write_text(json.dumps({'version': 1, 'sources': {'public': str(self.source), 'private': str(private)}}))
        result = self.run_cli('--profile-state', str(state), '--apply')
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.pi_home / 'extensions' / pi_extension.HANDOFF_NAME).read_text()
        self.assertIn('"implement": {"model": "haiku", "effort": "xhigh"}', text)

    def test_cli_without_source_or_valid_profile_state_fails_fast(self):
        state = self.root / 'active-sources.json'
        for content in (None, '{not json', '{"version": 2, "sources": {}}', '{"version": 1, "sources": {"public": 1}}',
                        '{"version": 1, "sources": {"public": "relative"}}',
                        json.dumps({'version': 1, 'sources': {'public': str(self.root / 'missing')}})):
            with self.subTest(content):
                if content is None:
                    state.unlink(missing_ok=True)
                else:
                    state.write_text(content)
                result = self.run_cli('--profile-state', str(state), '--apply')
                self.assertEqual(result.returncode, 1)
                self.assertIn('--source', result.stderr)
                self.assertEqual(list((self.pi_home / 'extensions').iterdir()), [])

    def test_cli_source_needs_no_profile_state(self):
        result = self.run_cli('--profile-state', str(self.root / 'missing.json'), '--source', str(self.source), '--apply')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('= null;', (self.pi_home / 'extensions' / pi_extension.HANDOFF_NAME).read_text())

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
        (self.pi_home / 'extensions' / pi_extension.RELOAD_NAME).write_text(pi_extension.render_reload(self.pi_home))
        (self.pi_home / 'extensions' / pi_extension.COMMAND_GUARD_NAME).write_text(pi_extension.render_command_guard())
        self.assertEqual(pi_extension.prepare(self.pi_home, self.source), [])


if __name__ == '__main__':
    unittest.main()
