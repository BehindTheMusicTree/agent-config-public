#!/usr/bin/env python3
"""Install the graphify freshness extension into the Pi extensions directory.

Pi has no plugin hooks, but its extensions receive every tool call. The generated extension forwards
read-like tool calls to scripts/graphify-fresh.sh with --client pi, so the graph is seeded and refreshed in
the background. When the working directory's repository has a graph, it adds a graphify section with the
advice of scripts/graphify-notice.txt to the system prompt. It does not annotate tool results: Pi sessions
set such a note aside, because most of their searches are line-level work that graphify does not replace
(#238). It never blocks a tool call. Only the file named NAME is managed, and only while it starts with
MARKER.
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
import { dirname, join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const SCRIPT = %(script)s;
const NOTICE = %(notice)s;
// Pi tool -> [name and path field the hook understands, or null when the hook uses cwd].
const TOOLS: Record<string, [string, string | null]> = {
  bash: ["Bash", null],
  read: ["Read", "file_path"],
  grep: ["Grep", "path"],
  find: ["Glob", "path"],
  ls: ["Glob", "path"],
};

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

export default function (pi: ExtensionAPI) {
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
    const input = event.input as { path?: unknown };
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
