#!/usr/bin/env python3
"""Install the managed Pi extensions into the Pi extensions directory.

Pi has no plugin hooks, but its extensions receive every tool call. The generated extension forwards
read-like tool calls to scripts/graphify-fresh.sh with --client pi, so the graph is seeded and refreshed in
the background. When the working directory's repository has a graph, it adds a graphify section to the
system prompt, and appends the advice of scripts/graphify-notice.txt once per session to the first search
result in such a repository, unless the session already ran graphify. It never blocks a tool call. Each file is
managed only while its first line is its marker.

agent-config-handoff.ts offers a handoff when the idle session reaches the threshold in
references/handoff-offer.json. On acceptance the handoff skill writes the recap, and the extension switches to a
new Pi session in the recap's resume directory, with the model and effort the recap names.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT = 'scripts/graphify-fresh.sh'
NOTICE = 'scripts/graphify-notice.txt'
NAME = 'agent-config-graphify-fresh.ts'
MARKER = '// Managed by agent-config: graphify freshness. Do not edit.'
HANDOFF_NAME = 'agent-config-handoff.ts'
HANDOFF_MARKER = '// Managed by agent-config: automatic handoff. Do not edit.'

TEMPLATE = '''%(marker)s
import { spawn } from "node:child_process";
import { statSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const SCRIPT = %(script)s;
const NOTICE = %(notice)s;
// Marks the nudge in tool results, so a resumed session finds it in its branch and is not nudged again.
const NUDGE_TAG = "[agent-config graphify]";
const SEARCH = /(^|[\\s;&|(`])(rg|grep|find|fd|ag)(?=\\s|$)/;
const GRAPHIFY = /(^|[\\s;&|(`])graphify\\s+(query|explain|path)(?=\\s|$)/;
// Pi tool -> [name and path field the hook understands, or null when the hook uses cwd].
const TOOLS: Record<string, [string, string | null]> = {
  bash: ["Bash", null],
  read: ["Read", "file_path"],
  grep: ["Grep", "path"],
  find: ["Glob", "path"],
  ls: ["Glob", "path"],
};

type Part = { type?: string; name?: string; arguments?: { command?: unknown }; text?: unknown };

function isDir(path: string): boolean {
  try {
    return statSync(path).isDirectory();
  } catch {
    return false;
  }
}

function isPresent(path: string): boolean {
  try {
    statSync(path);
    return true;
  } catch {
    return false;
  }
}

// Top of the git repository containing path when it has a graphify graph, else null.
function repoWithGraph(path: string): string | null {
  let dir = path;
  while (!isDir(dir)) {
    const up = dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
  for (;;) {
    if (isPresent(join(dir, ".git"))) return isPresent(join(dir, "graphify-out", "graph.json")) ? dir : null;
    const up = dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
}

function absolute(path: string, cwd: string): string {
  const home = homedir();
  const expanded = path.replace(/^(~|\\$HOME|\\$\\{HOME\\})(?=\\/|$)/, () => home);
  return resolve(cwd, expanded);
}

// Directory a search runs in, or null when the call is not a search.
function searchTarget(toolName: string, input: Record<string, unknown>, cwd: string): string | null {
  if (toolName === "grep" || toolName === "find") {
    return absolute(typeof input.path === "string" && input.path ? input.path : ".", cwd);
  }
  if (toolName !== "bash" || typeof input.command !== "string" || !SEARCH.test(input.command)) return null;
  const cd = /^\\s*cd\\s+(?:"([^"]+)"|'([^']+)'|([^\\s;&|]+))\\s*(?:&&|;)/.exec(input.command);
  const dir = cd ? (cd[1] ?? cd[2] ?? cd[3]) : undefined;
  return dir ? absolute(dir, cwd) : cwd;
}

export default function (pi: ExtensionAPI) {
  let nudged = false;
  let used = false;

  const scan = (ctx: ExtensionContext) => {
    nudged = false;
    used = false;
    try {
      for (const entry of ctx.sessionManager.getBranch()) {
        if (entry.type !== "message") continue;
        const message = entry.message as { role?: string; content?: unknown };
        if (!Array.isArray(message.content)) continue;
        for (const part of message.content as Part[]) {
          if (message.role === "assistant" && part.type === "toolCall" && part.name === "bash"
            && GRAPHIFY.test(String(part.arguments?.command ?? ""))) used = true;
          if (message.role === "toolResult" && part.type === "text" && String(part.text).includes(NUDGE_TAG)) nudged = true;
        }
      }
    } catch {}
  };
  pi.on("session_start", (_event, ctx) => scan(ctx));
  pi.on("session_tree", (_event, ctx) => scan(ctx));

  pi.on("before_agent_start", (event, ctx) => {
    const sections = event.systemPromptOptions.sections;
    try {
      const top = repoWithGraph(ctx.cwd);
      if (top) {
        sections.graphify = `The repository at ${top} has a graphify knowledge graph in graphify-out/, refreshed in the background after edits; run graphify with the repository root as the working directory, not graphify-out/. ${NOTICE}`;
      } else {
        delete sections.graphify;
      }
    } catch {}
  });

  pi.on("tool_call", (event, ctx) => {
    const input = event.input as { path?: unknown; command?: unknown };
    if (event.toolName === "bash" && typeof input.command === "string" && GRAPHIFY.test(input.command)) used = true;
    const mapped = TOOLS[event.toolName];
    if (!mapped) return;
    const [tool, key] = mapped;
    const toolInput = key && typeof input.path === "string" ? { [key]: input.path } : {};
    try {
      const child = spawn(SCRIPT, ["--client", "pi"], { detached: true, stdio: ["pipe", "ignore", "ignore"] });
      child.on("error", () => {});
      child.stdin?.on("error", () => {});
      child.stdin?.end(JSON.stringify({ cwd: ctx.cwd, tool_name: tool, tool_input: toolInput }));
      child.unref();
    } catch {}
  });

  pi.on("tool_result", (event, ctx) => {
    if (nudged || used || event.isError) return;
    try {
      const target = searchTarget(event.toolName, event.input, ctx.cwd);
      const top = target && repoWithGraph(target);
      if (!top) return;
      nudged = true;
      const text = `\\n${NUDGE_TAG} Note from the agent-config Pi extension, not from the command output: ${top} has a graphify knowledge graph in graphify-out/. Before more searches, run graphify query '<question>' --budget 800 from that repository root, not from graphify-out/. ${NOTICE} This note is shown once per session.`;
      return { content: [...event.content, { type: "text", text }], structuredContent: event.structuredContent };
    } catch {
      return;
    }
  });
}
'''


HANDOFF_TEMPLATE = r'''%(marker)s
import { mkdirSync, readFileSync, realpathSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { SessionManager } from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI, ExtensionCommandContext, ExtensionContext } from "@earendil-works/pi-coding-agent";

// Context tokens at which an idle session is offered a handoff (references/handoff-offer.json).
const THRESHOLD = %(threshold)d;
const TYPE = "agent-config-handoff";
const COMMAND = "agent-config-handoff";
const THINKING = new Set(["off", "minimal", "low", "medium", "high", "xhigh", "max"]);
// The recap runs at medium when the session is at a heavy effort; the original effort returns if the handoff fails.
const HEAVY_THINKING = new Set(["high", "xhigh", "max"]);
// The result line of the handoff skill's write, naming the recap file.
const WRITTEN = /^written: (\/\S.*\.md)$/m;

type ThinkingLevel = Parameters<ExtensionAPI["setThinkingLevel"]>[0];
type Part = { type?: string; text?: unknown };
type Data = { state?: string; provider?: string; model?: string; thinking?: ThinkingLevel | null };
type Launch = {
  dir: string;
  provider?: string;
  model: string;
  thinking?: ThinkingLevel;
  recapPath: string;
  instruction: string;
  line: string;
};
type Target = { dir: string; provider: string; model: string; thinking: ThinkingLevel | null; recapPath: string };
type Handoff = { after: string | null; thinking: ThinkingLevel; recapPath: string | null };

const errorMessage = (error: unknown): string => (error instanceof Error ? error.message : String(error));

function isDirectory(path: string): boolean {
  try {
    return statSync(path).isDirectory();
  } catch {
    return false;
  }
}

// Splits a shell line the way the handoff skill quotes it: single quotes, and '\'' for a literal quote.
// Returns null for an unterminated quote.
function tokenize(line: string): string[] | null {
  const tokens: string[] = [];
  let word = "";
  let inWord = false;
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quoted) {
      if (c === "'") quoted = false;
      else word += c;
    } else if (c === "'") {
      quoted = true;
      inWord = true;
    } else if (c === "\\" && line[i + 1] === "'") {
      word += "'";
      inWord = true;
      i++;
    } else if (c === " " || c === "\t") {
      if (inWord) tokens.push(word);
      word = "";
      inWord = false;
    } else {
      word += c;
      inWord = true;
    }
  }
  if (quoted) return null;
  if (inWord) tokens.push(word);
  return tokens;
}

// The Pi launch line the handoff skill writes: cd '<dir>' && pi <flags> '@<recap>' '<instruction>'. An absolute
// .md path followed by the instruction is the recap even without its @, which the model sometimes drops.
export function parseLaunch(recap: string): Launch | null {
  for (const raw of recap.split("\n")) {
    const start = raw.indexOf("cd '");
    if (start < 0 || !raw.includes("' && pi ")) continue;
    const line = raw.slice(start).trim().replace(/`$/, "").trim();
    const tokens = tokenize(line);
    if (!tokens || tokens[0] !== "cd" || tokens[2] !== "&&" || tokens[3] !== "pi") continue;
    let provider: string | undefined;
    let model: string | undefined;
    let thinking: ThinkingLevel | undefined;
    let recapPath: string | undefined;
    let instruction: string | undefined;
    let valid = true;
    for (let i = 4; i < tokens.length; i++) {
      const token = tokens[i];
      if (token === "--provider") provider = tokens[++i];
      else if (token === "--model") model = tokens[++i];
      else if (token === "--thinking") thinking = tokens[++i] as ThinkingLevel;
      else if (token.startsWith("@")) recapPath = token.slice(1);
      else if (token.startsWith("-")) valid = false;
      else if (recapPath === undefined && i + 1 < tokens.length && /^\/.*\.md$/.test(token)) recapPath = token;
      else instruction = token;
    }
    if (!valid || !model || !recapPath || instruction === undefined) continue;
    if (thinking !== undefined && !THINKING.has(thinking)) continue;
    if (provider === undefined && model.includes("/")) {
      const slash = model.indexOf("/");
      provider = model.slice(0, slash);
      model = model.slice(slash + 1);
    }
    return { dir: tokens[1], provider, model, thinking, recapPath, instruction, line };
  }
  return null;
}

// Pi persists a session only once it holds a message, so the target file is written here, in the header and
// entry format Pi itself writes. Pi's SessionManager.open reads it like any other session.
export function createTargetSession(ctx: ExtensionCommandContext, target: Target): string {
  if (!isDirectory(target.dir)) throw new Error(`resume directory is not a directory: ${target.dir}`);
  const sessionDir = ctx.sessionManager.getSessionDir();
  const custom = sessionDir !== SessionManager.create(ctx.cwd).getSessionDir() ? sessionDir : undefined;
  const manager = SessionManager.create(realpathSync(target.dir), custom, {
    parentSession: ctx.sessionManager.getSessionFile(),
  });
  manager.appendCustomEntry(TYPE, {
    state: "target",
    provider: target.provider,
    model: target.model,
    thinking: target.thinking,
    recap: target.recapPath,
  });
  const file = manager.getSessionFile();
  const header = manager.getHeader();
  if (!file || !header) throw new Error("Pi did not create the target session");
  mkdirSync(dirname(file), { recursive: true });
  const text = [header, ...manager.getEntries()].map((line) => `${JSON.stringify(line)}\n`).join("");
  writeFileSync(file, text, { flag: "wx" });
  return file;
}

// The recap file named by the handoff skill's write, among the entries after the requested marker.
function recapWritten(ctx: ExtensionContext, after: string | null): string | null {
  const branch = ctx.sessionManager.getBranch();
  const index = after === null ? -1 : branch.findIndex((entry) => entry.id === after);
  if (after !== null && index < 0) return null;
  let found: string | null = null;
  for (const entry of branch.slice(index + 1)) {
    if (entry.type !== "message") continue;
    const message = entry.message as { role?: string; content?: unknown };
    if (message.role !== "toolResult" || !Array.isArray(message.content)) continue;
    for (const part of message.content as Part[]) {
      const match = part.type === "text" ? WRITTEN.exec(String(part.text)) : null;
      if (match) found = match[1];
    }
  }
  return found;
}

export default function (pi: ExtensionAPI) {
  let offered = false;
  let handoff: Handoff | null = null;

  const reportError = (ctx: ExtensionContext, error: unknown) => {
    try {
      if (ctx.hasUI) ctx.ui.notify(`Handoff: ${errorMessage(error)}`, "error");
    } catch {}
  };

  // Rebuilds from the branch whether this session was already offered a handoff.
  const scan = (ctx: ExtensionContext) => {
    offered = false;
    for (const entry of ctx.sessionManager.getBranch()) {
      if (entry.type !== "custom" || entry.customType !== TYPE) continue;
      const { state } = (entry.data ?? {}) as Data;
      if (state === "declined" || state === "requested") offered = true;
    }
  };

  // A session without messages does not restore its model from the branch, so the target entry is applied here.
  const applyTarget = async (ctx: ExtensionContext) => {
    let target: Data | null = null;
    for (const entry of ctx.sessionManager.getBranch()) {
      if (entry.type !== "custom" || entry.customType !== TYPE) continue;
      const data = (entry.data ?? {}) as Data;
      if (data.state === "target") target = data;
      else if (data.state === "started") target = null;
    }
    if (!target) return;
    const found = target.provider && target.model ? ctx.modelRegistry.find(target.provider, target.model) : undefined;
    const applied = found !== undefined && (await pi.setModel(found));
    if (applied && target.thinking) pi.setThinkingLevel(target.thinking);
    if (!applied && ctx.hasUI) {
      ctx.ui.notify(
        `Handoff: ${target.provider}/${target.model} is unavailable; keeping this session's model`,
        "error",
      );
    }
    pi.appendEntry(TYPE, { state: "started", applied });
  };

  pi.on("session_tree", (_event, ctx) => scan(ctx));
  pi.on("session_start", async (event, ctx) => {
    scan(ctx);
    if (event.reason !== "resume") return;
    try {
      await applyTarget(ctx);
    } catch (error) {
      reportError(ctx, error);
    }
  });

  pi.on("agent_settled", async (event, ctx) => {
    try {
      if (handoff) {
        if (handoff.recapPath) {
          // The switch sent on the previous settle never ran, so drop the handoff rather than block every later one.
          pi.setThinkingLevel(handoff.thinking);
          handoff = null;
          if (ctx.hasUI) ctx.ui.notify("Handoff switch did not run; the recap is kept for a manual resume", "warning");
          return;
        }
        const recapPath = event.aborted ? null : recapWritten(ctx, handoff.after);
        if (recapPath) {
          handoff.recapPath = recapPath;
          pi.sendUserMessage(`/${COMMAND} switch`, { expandPromptTemplates: true });
          return;
        }
        pi.setThinkingLevel(handoff.thinking);
        handoff = null;
        if (ctx.hasUI) ctx.ui.notify("Handoff wrote no recap file; staying in this session", "warning");
        return;
      }
      if (event.aborted || !ctx.hasUI || !ctx.sessionManager.getSessionFile() || offered) return;
      const tokens = ctx.getContextUsage()?.tokens;
      if (typeof tokens === "number" && tokens >= THRESHOLD) {
        pi.sendUserMessage(`/${COMMAND} offer`, { expandPromptTemplates: true });
      }
    } catch (error) {
      reportError(ctx, error);
    }
  });

  // The requested entry moves the leaf, so the recap search starts from the leaf read before it is appended.
  const start = async (ctx: ExtensionCommandContext, tokens: number | null) => {
    if (handoff) {
      ctx.ui.notify("A handoff is already running", "warning");
      return;
    }
    const after = ctx.sessionManager.getLeafId();
    const thinking = pi.getThinkingLevel();
    offered = true;
    pi.appendEntry(TYPE, { state: "requested", tokens });
    handoff = { after, thinking, recapPath: null };
    if (HEAVY_THINKING.has(thinking)) pi.setThinkingLevel("medium");
    pi.sendUserMessage("/skill:handoff pi", { expandPromptTemplates: true });
  };

  const offer = async (ctx: ExtensionCommandContext) => {
    const tokens = ctx.getContextUsage()?.tokens;
    if (typeof tokens !== "number" || tokens < THRESHOLD) return;
    const accepted = await ctx.ui.confirm(
      "Hand off this session?",
      `The context is ${tokens} tokens (threshold ${THRESHOLD}). Write a recap, then continue in a new Pi session?`,
    );
    if (!accepted) {
      offered = true;
      pi.appendEntry(TYPE, { state: "declined", tokens });
      return;
    }
    await start(ctx, tokens);
  };

  const switchToRecap = async (ctx: ExtensionCommandContext) => {
    const current = handoff;
    handoff = null;
    if (!current?.recapPath) {
      ctx.ui.notify("No handoff recap is waiting to be switched", "warning");
      return;
    }
    const recapPath = current.recapPath;
    // Every failure returns the original effort and leaves the session in place, with the resume line to run by hand.
    const fallback = (reason: string, detail: string) => {
      pi.setThinkingLevel(current.thinking);
      pi.appendEntry(TYPE, { state: "fallback", reason, detail });
      ctx.ui.notify(`Handoff not switched (${reason}): ${detail}`, "warning");
    };
    let recap: string;
    try {
      recap = readFileSync(recapPath, "utf8");
    } catch (error) {
      return fallback("no-recap", errorMessage(error));
    }
    const launch = parseLaunch(recap);
    if (!launch) return fallback("not-pi", `the recap at ${recapPath} has no Pi launch line`);
    const resume = `resume by hand with: ${launch.line}`;
    if (!isDirectory(launch.dir)) return fallback("missing-dir", `${launch.dir} is not a directory; ${resume}`);
    const provider = launch.provider ?? ctx.model?.provider;
    if (!provider || !ctx.modelRegistry.find(provider, launch.model)) {
      return fallback("unknown-model", `${provider ?? "no provider"}/${launch.model} is unavailable; ${resume}`);
    }
    let target: string;
    try {
      target = createTargetSession(ctx, {
        dir: launch.dir,
        provider,
        model: launch.model,
        // A recap that names no effort keeps the session's own, not the one lowered for the recap.
        thinking: launch.thinking ?? current.thinking,
        recapPath,
      });
    } catch (error) {
      return fallback("error", errorMessage(error));
    }
    pi.appendEntry(TYPE, { state: "switched", target, dir: launch.dir });
    const kickoff = `${launch.instruction}\n\n${recap}`;
    let result: { cancelled: boolean };
    try {
      result = await ctx.switchSession(target, {
        withSession: async (next) => {
          await next.sendUserMessage(kickoff);
        },
      });
    } catch (error) {
      return fallback("error", errorMessage(error));
    }
    if (result.cancelled) {
      unlinkSync(target);
      return fallback("cancelled", `the switch was cancelled; ${resume}`);
    }
  };

  pi.registerCommand(COMMAND, {
    description: "Hand off to a new Pi session in the recap's resume directory (no argument: run it now)",
    handler: async (args: string, ctx: ExtensionCommandContext) => {
      try {
        const action = args.trim();
        if (action === "") await start(ctx, ctx.getContextUsage()?.tokens ?? null);
        else if (action === "offer") await offer(ctx);
        else if (action === "switch") await switchToRecap(ctx);
        else ctx.ui.notify(`Unknown argument: ${action}`, "error");
      } catch (error) {
        reportError(ctx, error);
      }
    },
  });
}
'''


def render_handoff(root):
    spec = importlib.util.spec_from_file_location('context_size', ROOT / 'scripts/context-size.py')
    context_size = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(context_size)
    threshold, _ = context_size.load_settings(root)
    return HANDOFF_TEMPLATE % {'marker': HANDOFF_MARKER, 'threshold': threshold}


def _change(pi_home, name, marker, text):
    """Return the (path, before, after) change for one managed file, or None when it is already up to date."""
    path = pi_home / 'extensions' / name
    if path.is_symlink() or not path.resolve().is_relative_to(pi_home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external Pi extension: {path}')
    before = None
    if path.exists():
        before = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
        if before['text'].split('\n', 1)[0] != marker:
            raise ValueError(f'{path}: not managed by agent-config (marker line missing), move it away first')
        if before['text'] == text:
            return None
    return (path, before, {'text': text, 'mode': before['mode'] if before else 0o644})


def render(root):
    notice = (root / NOTICE).read_text(encoding='utf-8').strip()
    return TEMPLATE % {'marker': MARKER, 'script': json.dumps(str((root / SCRIPT).resolve())), 'notice': json.dumps(notice)}


def prepare(pi_home, root=ROOT):
    """Return (path, before, after) snapshots compatible with install-instructions.apply()."""
    if not (root / SCRIPT).is_file():
        raise ValueError(f'Missing graphify freshness hook: {root / SCRIPT}')
    if not (root / NOTICE).is_file():
        raise ValueError(f'Missing graphify notice: {root / NOTICE}')
    changes = [
        _change(pi_home, NAME, MARKER, render(root)),
        _change(pi_home, HANDOFF_NAME, HANDOFF_MARKER, render_handoff(root)),
    ]
    return [change for change in changes if change]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the managed extension')
    mode.add_argument('--check', action='store_true', help='exit nonzero if the managed extension is missing or stale')
    args = parser.parse_args()
    changes = prepare(args.pi_home.expanduser().resolve())
    if not changes:
        print('Up to date: Pi extensions are installed')
        return 0
    if args.apply:
        spec = importlib.util.spec_from_file_location('global_instructions', ROOT / 'scripts/install-instructions.py')
        instructions = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(instructions)
        instructions.apply(changes)
        for path, _, _ in changes:
            print(f'Updated {path}')
        print('Run /reload in Pi.')
        return 0
    for path, _, _ in changes:
        print(f'Out of date: {path}')
    return 1 if args.check else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
