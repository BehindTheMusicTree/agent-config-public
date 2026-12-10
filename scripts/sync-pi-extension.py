#!/usr/bin/env python3
"""Install the graphify freshness extension into the Pi extensions directory.

Pi has no plugin hooks, but its extensions receive every tool call. The generated extension forwards
read-like tool calls to scripts/graphify-fresh.sh with --client pi, so the graph is seeded and refreshed in
the background. When the working directory's repository has a graph, it adds a graphify section to the
system prompt, and appends the advice of scripts/graphify-notice.txt once per session to the first search
result in such a repository, unless the session already ran graphify. It never blocks a tool call. Only the
file named NAME is managed, and only while it starts with MARKER.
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


def render(root):
    notice = (root / NOTICE).read_text(encoding='utf-8').strip()
    return TEMPLATE % {'marker': MARKER, 'script': json.dumps(str((root / SCRIPT).resolve())), 'notice': json.dumps(notice)}


def prepare(pi_home, root=ROOT):
    """Return (path, before, after) snapshots compatible with install-instructions.apply()."""
    if not (root / SCRIPT).is_file():
        raise ValueError(f'Missing graphify freshness hook: {root / SCRIPT}')
    if not (root / NOTICE).is_file():
        raise ValueError(f'Missing graphify notice: {root / NOTICE}')
    path = pi_home / 'extensions' / NAME
    if path.is_symlink() or not path.resolve().is_relative_to(pi_home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external Pi extension: {path}')
    text = render(root)
    before = None
    if path.exists():
        before = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
        if before['text'].split('\n', 1)[0] != MARKER:
            raise ValueError(f'{path}: not managed by agent-config (marker line missing), move it away first')
        if before['text'] == text:
            return []
    return [(path, before, {'text': text, 'mode': before['mode'] if before else 0o644})]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the managed extension')
    mode.add_argument('--check', action='store_true', help='exit nonzero if the managed extension is missing or stale')
    args = parser.parse_args()
    changes = prepare(args.pi_home.expanduser().resolve())
    if not changes:
        print('Up to date: graphify freshness extension is installed for Pi')
        return 0
    path = changes[0][0]
    if args.apply:
        spec = importlib.util.spec_from_file_location('global_instructions', ROOT / 'scripts/install-instructions.py')
        instructions = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(instructions)
        instructions.apply(changes)
        print(f'Updated {path}. Run /reload in Pi.')
        return 0
    print(f'Out of date: {path}')
    return 1 if args.check else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
