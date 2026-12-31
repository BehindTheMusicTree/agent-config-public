#!/usr/bin/env python3
"""Install the managed Pi extensions into the Pi extensions directory.

Pi has no plugin hooks, but its extensions receive every tool call. The generated extension forwards
read-like tool calls to scripts/graphify-fresh.sh with --client pi, so the graph is seeded and refreshed in
the background, at most once every 30 seconds per git repository; an `edit` or `write` lifts that limit for
the next call, and calls outside any git repository are not forwarded. When the working directory's repository
has a graph, it adds a graphify section with the
advice of scripts/graphify-notice.txt to the system prompt. It does not annotate tool results: Pi sessions
set such a note aside, because most of their searches are line-level work that graphify does not replace
(#238). It never blocks a tool call. Only the file names the release ships are
managed, each only while it starts with its marker.

A synchronization also removes an agent-config-*.ts extension that the release no longer ships, only while its first
line matches RETIRED_MARKER; any other file is left in place.

agent-config-handoff.ts offers a handoff when the context reaches the offer threshold in
references/handoff-offer.json, and hands off without asking at the automatic threshold. While that automatic handoff
is pending, it cancels threshold compactions (at most three per session before the recap starts), so the recap sees
the full context. On acceptance the handoff skill writes the recap, and the extension switches to a new Pi session in
the recap's resume directory, with the model and effort the recap names. It also registers a tool that switches the
session to the model the global Handoff models table gives a phase; that table comes from whichever source ships it.

agent-config-command-guard.ts blocks a bash call that runs `git worktree add` or `gh pr create`, directly, through a
wrapper, a shell's -c or a command substitution, before it runs. Task worktrees come from scripts/new-worktree-setup.sh,
which places them under <main>/.worktrees and sets them up; pull requests come from scripts/open-pr.py, which checks the
description against the PR template. The block names that command. It matches the command text only, so a script or an
expanded variable that runs git is not seen.

agent-config-sync-reload.ts reloads its session after a sync that changed Pi's files. The sync writes a new token
to RELOAD_TOKEN in the Pi home; an idle session reloads when it changes, and a busy one once its run settles.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid
from collections.abc import Iterable
from types import ModuleType
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT = 'scripts/graphify-fresh.sh'
NOTICE = 'scripts/graphify-notice.txt'
NAME = 'agent-config-graphify-fresh.ts'
MARKER = '// Managed by agent-config: graphify freshness. Do not edit.'
HANDOFF_NAME = 'agent-config-handoff.ts'
COMMAND_GUARD_NAME = 'agent-config-command-guard.ts'
COMMAND_GUARD_MARKER = '// Managed by agent-config: command guard. Do not edit.'
HANDOFF_MARKER = '// Managed by agent-config: automatic handoff. Do not edit.'
RELOAD_NAME = 'agent-config-sync-reload.ts'
RELOAD_MARKER = '// Managed by agent-config: sync reload. Do not edit.'
# Every managed extension, current or future, keeps this name prefix and marker shape so it can be retired.
RETIRED_MARKER = re.compile(r'^// Managed by agent-config: [^.\n]+\. Do not edit\.$')
RELOAD_TOKEN = '.agent-config-reload'

TEMPLATE = '''%(marker)s
import { spawn, spawnSync } from "node:child_process";
import { realpathSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import type { ExtensionAPI, SessionEntry } from "@earendil-works/pi-coding-agent";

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
// A repository is refreshed at most once per interval; an edit or write reopens it for its next call.
const REFRESH_INTERVAL_MS = 30_000;
const EDIT_TOOLS = new Set(["edit", "write"]);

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

// Top of the git repository containing path, or null outside any repository.
function repoTop(path: string): string | null {
  let dir = path;
  while (!isDir(dir)) {
    const up = dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
  for (;;) {
    if (isPresent(join(dir, ".git"))) return realpathSync(dir);
    const up = dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
}

// Read-only freshness check: the graph must describe the checkout as it is now, not merely exist.
function graphReady(top: string): boolean {
  const result = spawnSync(SCRIPT, ["--check", top], { encoding: "utf8", timeout: 10_000 });
  return result.status === 0 && result.stdout.trim() === "graph_status=ready";
}

// Top of the git repository containing path when its graphify graph is ready, else null.
function repoWithGraph(path: string): string | null {
  const top = repoTop(path);
  return top && graphReady(top) ? top : null;
}

export default function (pi: ExtensionAPI) {
  const lastRefresh = new Map<string, number>();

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
    const path = typeof input.path === "string" && input.path ? input.path : null;
    try {
      if (EDIT_TOOLS.has(event.toolName)) {
        const top = path ? repoTop(resolve(ctx.cwd, path)) : null;
        if (top) lastRefresh.delete(top);
        return;
      }
      const mapped = TOOLS[event.toolName];
      if (!mapped) return;
      const [tool, key] = mapped;
      // Same target as graphify-fresh.sh: the tool's path when it has one, else the working directory.
      const top = repoTop(key && path ? resolve(ctx.cwd, path) : ctx.cwd);
      if (!top) return;
      const now = Date.now();
      const last = lastRefresh.get(top);
      if (last !== undefined && now - last < REFRESH_INTERVAL_MS) return;
      const toolInput = key && path ? { [key]: path } : {};
      const child = spawn(SCRIPT, ["--client", "pi"], { detached: true, stdio: ["pipe", "ignore", "ignore"] });
      child.on("error", () => {});
      child.stdin?.on("error", () => {});
      child.stdin?.end(JSON.stringify({ cwd: ctx.cwd, tool_name: tool, tool_input: toolInput }));
      child.unref();
      lastRefresh.set(top, now);
    } catch {}
  });
}
'''


COMMAND_GUARD_TEMPLATE = r'''%(marker)s
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// Task worktrees come from scripts/new-worktree-setup.sh, which places them under <main>/.worktrees and sets them up.
// A raw `git worktree add` skips that and is refused before it runs; the reason names the supported path.
// A raw `gh pr create` skips the template check of scripts/open-pr.py and is refused the same way.
const WORKTREE_REASON = "Blocked: create task worktrees with the new-worktree skill (scripts/new-worktree-setup.sh <branch> [<base>]), not git worktree add.";
const PR_REASON = "Blocked: open pull requests with the create-pr skill, which runs scripts/open-pr.py, not gh pr create.";

const ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*=/;
const HEREDOC = /<<(-?)[ \t]*((?:\$?"(?:\\[^\n]|[^"\\\n])*"|\$'(?:\\[^\n]|[^'\\\n])*'|'[^'\n]*'|\\[^\n]|[^\s"'\\<>;&|()])+)/y;
const WRAPPERS = new Set(["env", "command", "exec", "nohup", "time", "builtin"]);
// Short options (letters, possibly grouped as in `-iu FOO`) and long options that take an operand, so the operand is
// not the wrapped command. A short operand is the rest of its group, or the next word when the letter ends the group.
const SHORT_OPERANDS: Record<string, string> = { env: "uCPa", exec: "a", time: "fo" };
// Long options as GNU getopt_long matches them: a unique prefix of one of these names is that option.
const LONG_NAMES: Record<string, string[]> = {
  env: ["--ignore-environment", "--null", "--unset", "--chdir", "--debug", "--default-signal", "--ignore-signal", "--block-signal", "--list-signal-handling", "--split-string", "--argv0", "--help", "--version"],
  time: ["--append", "--format", "--output", "--portability", "--verbose", "--quiet", "--help", "--version"],
};
const LONG_OPERANDS: Record<string, Set<string>> = {
  env: new Set(["--unset", "--chdir", "--argv0"]),
  time: new Set(["--format", "--output"]),
};
const ANSI_C_ESCAPES: Record<string, string> = {
  a: "\x07", b: "\b", e: "\x1b", E: "\x1b", f: "\f", n: "\n", r: "\r", t: "\t", v: "\v",
};
// Words that start a compound command when they are unquoted and first in a command.
const RESERVED = new Set(["if", "then", "elif", "else", "while", "until", "do", "{", "!"]);
const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh"]);
// Git global options that take their value as the next word (the `--opt=value` forms take none).
const GIT_OPTIONS_WITH_VALUE = new Set(["-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"]);

interface Heredoc { delimiter: string; strip: boolean; quoted: boolean }
interface Nested { text: string; inert: boolean }

// The value of the body of an ANSI-C quoted word (`$'...'`), escapes decoded as bash does.
function ansiC(body: string): string {
  // Bash ends the word at the first NUL, so a NUL escape truncates it.
  return body.replace(/\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|[\s\S])/g, (_, esc: string) => {
    if (/^[xuU]/.test(esc) && esc.length > 1) return String.fromCodePoint(parseInt(esc.slice(1), 16));
    if (/^[0-7]/.test(esc)) return String.fromCharCode(parseInt(esc, 8));
    if (esc[0] === "c" && esc.length > 1) return String.fromCharCode(esc.charCodeAt(1) & 31);
    // An unknown escape keeps its backslash, as bash does.
    return esc in ANSI_C_ESCAPES ? ANSI_C_ESCAPES[esc] : esc.length === 1 && "\\'\"?".includes(esc) ? esc : "\\" + esc;
  }).split("\x00")[0];
}

// The words of a `env -S` string, split as GNU env does: unquoted whitespace and `\_` separate words, `\c` ends the
// string, quotes group, and the escapes of a quoted or unquoted word are decoded. Expansions are not performed.
function splitEnvString(text: string): string[] {
  const words: string[] = [];
  let word: string | null = null;
  const add = (value: string) => { word = (word ?? "") + value; };
  const end = () => { if (word !== null) words.push(word); word = null; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "'") {
      // Inside single quotes only \' and \\ are escapes.
      add("");
      for (i++; i < text.length && text[i] !== "'"; i++) {
        if (text[i] === "\\" && (text[i + 1] === "'" || text[i + 1] === "\\")) { add(text[i + 1]); i++; }
        else add(text[i]);
      }
    } else if (c === '"') {
      add("");
      for (i++; i < text.length && text[i] !== '"'; i++) {
        if (text[i] !== "\\") { add(text[i]); continue; }
        const next = text[i + 1] ?? "";
        if (next === "_") add(" ");
        else if (next && "$`\"\\".includes(next)) add(next);
        else if (next && "tnrfv".includes(next)) add(ANSI_C_ESCAPES[next]);
        else add("\\" + next);
        i++;
      }
    } else if (c === "\\") {
      const next = text[i + 1] ?? "";
      i++;
      if (next === "c") { end(); return words; }
      if (next === "_") end();
      else add(next && "tnrfv".includes(next) ? ANSI_C_ESCAPES[next] : next);
    } else if (c === " " || c === "\t" || c === "\n") {
      end();
    } else if (c === "#" && word === null) {
      // An unquoted # that starts a word comments out the rest of the string; the words after it still run.
      break;
    } else {
      add(c);
    }
  }
  end();
  return words;
}

// The index of the quote closing an ANSI-C quoted word whose body starts at i: `\'` does not close it.
function ansiCEnd(text: string, i: number): number {
  while (i < text.length && text[i] !== "'") i += text[i] === "\\" ? 2 : 1;
  return i;
}

// Returns where a command substitution (`$(...)` or backticks) starting at i ends, and its body.
function substitution(text: string, i: number): { body: string; next: number } {
  if (text[i] === "`") {
    let j = i + 1;
    while (j < text.length && text[j] !== "`") j += text[j] === "\\" ? 2 : 1;
    return { body: text.slice(i + 1, j), next: j + 1 };
  }
  const end = scan(text, false, i + 2, true).end;
  return { body: text.slice(i + 2, end), next: end + 1 };
}

// Splits shell text into simple commands (their words, with quotes and escapes removed). Comments, heredoc bodies and
// the text of quoted words are not commands. Command substitutions and unquoted heredoc bodies (which the shell
// expands) are returned in nested. An inert text is only scanned for nested substitutions. A scan with untilParen
// starts at `from` and ends at the `)` closing a `$(`, reading heredoc bodies on the way as the shell does.
function scan(
  text: string,
  inert: boolean,
  from = 0,
  untilParen = false,
): { commands: string[][]; nested: Nested[]; end: number } {
  const commands: string[][] = [];
  const nested: Nested[] = [];
  let words: string[] = [];
  let word: string | null = null;
  let quoted = false;
  let depth = 0;
  // Open `case` statements: their `)` ends a pattern, not the substitution.
  let caseDepth = 0;
  let pending: Heredoc[] = [];
  let i = from;
  const append = (value: string) => { word = (word ?? "") + value; };
  const endWord = () => {
    if (word !== null && !(words.length === 0 && !quoted && RESERVED.has(word))) {
      // `function name {` opens a compound command: the brace starts a new command, not an argument.
      if (word === "{" && !quoted && words.length === 2 && words[0] === "function") words = [];
      else {
        if (words.length === 0 && !quoted && word === "case") caseDepth++;
        if (words.length === 0 && !quoted && word === "esac") caseDepth = Math.max(0, caseDepth - 1);
        words.push(word);
      }
    }
    word = null;
    quoted = false;
  };
  const endCommand = () => {
    endWord();
    if (words.length > 0 && !inert) commands.push(words);
    words = [];
  };
  while (i < text.length) {
    const c = text[i];
    if (c === "\\") {
      // A line continuation is removed before the shell reads words, so it does not quote the word.
      if (text[i + 1] !== "\n") { quoted = true; append(text[i + 1] ?? ""); }
      i += 2;
    } else if (text.startsWith("$'", i)) {
      const j = ansiCEnd(text, i + 2);
      quoted = true;
      append(ansiC(text.slice(i + 2, j)));
      i = j + 1;
    } else if (text.startsWith('$"', i)) {
      // A locale-translated string reads as its double-quoted text.
      i++;
    } else if (c === "'") {
      const end = text.indexOf("'", i + 1);
      const stop = end < 0 ? text.length : end;
      quoted = true;
      append(text.slice(i + 1, stop));
      i = stop + 1;
    } else if (c === '"') {
      quoted = true;
      append("");
      i++;
      while (i < text.length && text[i] !== '"') {
        if (text[i] === "\\") {
          // Within double quotes, a backslash escapes only $ ` " \ and a newline (a line continuation); before any
          // other character it stays.
          const next = text[i + 1] ?? "";
          if (next !== "\n") append("$`\"\\".includes(next) && next ? next : "\\" + next);
          i += 2;
        } else if (text[i] === "`" || text.startsWith("$(", i)) {
          const sub = substitution(text, i);
          nested.push({ text: sub.body, inert: false });
          append("$()");
          i = sub.next;
        } else { append(text[i]); i++; }
      }
      i++;
    } else if (c === "`" || text.startsWith("$(", i)) {
      const sub = substitution(text, i);
      nested.push({ text: sub.body, inert: false });
      append("$()");
      i = sub.next;
    } else if (c === " " || c === "\t") {
      endWord();
      i++;
    } else if (c === "\n") {
      endCommand();
      i++;
      for (const heredoc of pending) {
        const body = heredocBody(text, i, heredoc);
        if (!heredoc.quoted) nested.push({ text: body.text, inert: true });
        i = body.next;
      }
      pending = [];
    } else if (c === ")" && untilParen && depth === 0 && caseDepth === 0) {
      endCommand();
      return { commands, nested, end: i };
    } else if (c === ";" || c === "&" || c === "|" || c === "(" || c === ")") {
      if (c === "(") depth++;
      if (c === ")" && depth > 0) depth--;
      endCommand();
      i++;
    } else if (c === "#" && word === null) {
      const eol = text.indexOf("\n", i);
      i = eol < 0 ? text.length : eol;
    } else if (text.startsWith("<<", i) && text[i + 2] !== "<") {
      HEREDOC.lastIndex = i;
      const match = HEREDOC.exec(text);
      endWord();
      if (match) {
        pending.push({ delimiter: heredocWord(match[2]), strip: match[1] === "-", quoted: /["'\\]/.test(match[2]) });
        i += match[0].length;
      } else {
        i += 2;
      }
    } else {
      append(c);
      i++;
    }
  }
  endCommand();
  return { commands, nested, end: text.length };
}

// The delimiter word as the shell reads it: quotes removed, and escapes removed as bash does in each quoting context.
function heredocWord(raw: string): string {
  let out = "";
  for (let k = 0; k < raw.length; k++) {
    const c = raw[k];
    if (c === "$" && raw[k + 1] === "'") {
      const end = ansiCEnd(raw, k + 2);
      out += ansiC(raw.slice(k + 2, end));
      k = end;
    } else if (c === "$" && raw[k + 1] === '"') {
      // A locale-translated string (`$"..."`) delimits as its double-quoted text.
      continue;
    } else if (c === "'") {
      const end = raw.indexOf("'", k + 1);
      out += raw.slice(k + 1, end);
      k = end;
    } else if (c === '"') {
      for (k++; raw[k] !== '"'; k++) {
        if (raw[k] === "\\" && "$`\"\\".includes(raw[k + 1])) k++;
        out += raw[k];
      }
    } else if (c === "\\") {
      k++;
      out += raw[k];
    } else {
      out += c;
    }
  }
  return out;
}

// The body of a heredoc whose operator ends on the line before start, and the index after its delimiter line.
function heredocBody(text: string, start: number, heredoc: Heredoc): { text: string; next: number } {
  let j = start;
  while (j < text.length) {
    const eol = text.indexOf("\n", j);
    const end = eol < 0 ? text.length : eol;
    const line = text.slice(j, end);
    if ((heredoc.strip ? line.replace(/^\t+/, "") : line) === heredoc.delimiter) {
      return { text: text.slice(start, j), next: eol < 0 ? text.length : eol + 1 };
    }
    j = end + 1;
  }
  return { text: text.slice(start), next: text.length };
}

function base(word: string): string {
  return word.slice(word.lastIndexOf("/") + 1);
}

function isGitWorktreeAdd(args: string[]): boolean {
  let k = 0;
  while (k < args.length && args[k].startsWith("-")) k += GIT_OPTIONS_WITH_VALUE.has(args[k]) ? 2 : 1;
  if (args[k] !== "worktree") return false;
  let j = k + 1;
  while (j < args.length && args[j].startsWith("-")) j++;
  return args[j] === "add";
}

// Whether a gh invocation creates a pull request; `gh pr create --help` only prints usage.
function isGhPrCreate(args: string[]): boolean {
  let k = 0;
  while (k < args.length && args[k].startsWith("-")) k += args[k] === "-R" || args[k] === "--repo" ? 2 : 1;
  if (args[k] !== "pr") return false;
  let j = k + 1;
  while (j < args.length && args[j].startsWith("-")) j += args[j] === "-R" || args[j] === "--repo" ? 2 : 1;
  if (args[j] !== "create" && args[j] !== "new") return false;
  const rest = args.slice(j + 1);
  return !(rest.length === 1 && (rest[0] === "--help" || rest[0] === "-h"));
}

// The long option a word names: an exact name or its only prefix; an ambiguous word is GNU's error, so it stays as is.
function longOption(wrapper: string, given: string): string {
  const names = LONG_NAMES[wrapper] ?? [];
  if (names.includes(given)) return given;
  const matches = names.filter((name) => name.startsWith(given));
  return matches.length === 1 ? matches[0] : given;
}

// The reason one simple command is refused, or null: `git worktree add` or `gh pr create`, directly, through a wrapper
// or through a shell's -c or eval.
function refusalFor(command: string[]): string | null {
  let words = command;
  let k = 0;
  for (;;) {
    while (k < words.length && ASSIGNMENT.test(words[k])) k++;
    if (k >= words.length || !WRAPPERS.has(base(words[k]))) break;
    const wrapper = base(words[k]);
    k++;
    const shortOperands = SHORT_OPERANDS[wrapper] ?? "";
    const longOperands = LONG_OPERANDS[wrapper] ?? new Set<string>();
    while (k < words.length) {
      const word = words[k];
      if (wrapper === "env" && ASSIGNMENT.test(word)) { k++; continue; }
      if (word === "--") { k++; break; }
      if (!word.startsWith("-")) break;
      // `env -S STRING` (also `-iS`, `-SSTRING`, `--split-string[=]STRING`) splits its string into words that take
      // its place, followed by the remaining words; env then reads them as options, assignments and the command.
      let split: string | null = null;
      let next = k + 1;
      if (word.startsWith("--")) {
        const [given, value] = word.split(/=(.*)/s, 2);
        const name = longOption(wrapper, given);
        if (wrapper === "env" && name === "--split-string") split = value ?? words[next++] ?? "";
        else if (value === undefined && longOperands.has(name)) next++;
      } else {
        for (let p = 1; p < word.length; p++) {
          const letter = word[p];
          // `command -v` and `command -V` only look a name up; nothing runs.
          if (wrapper === "command" && (letter === "v" || letter === "V")) return null;
          if (wrapper === "env" && letter === "S") {
            split = p + 1 < word.length ? word.slice(p + 1) : words[next++] ?? "";
            break;
          }
          if (shortOperands.includes(letter)) {
            if (p + 1 === word.length) next++;
            break;
          }
        }
      }
      if (split !== null) {
        words = [...splitEnvString(split), ...words.slice(next)];
        k = 0;
      } else {
        k = next;
      }
    }
  }
  if (k >= words.length) return null;
  const name = base(words[k]);
  const args = words.slice(k + 1);
  if (name === "git") return isGitWorktreeAdd(args) ? WORKTREE_REASON : null;
  if (name === "gh") return isGhPrCreate(args) ? PR_REASON : null;
  if (name === "eval") return refusalIn(args.join(" "));
  if (SHELLS.has(name)) {
    const flag = args.findIndex((arg) => /^-[A-Za-z]*c[A-Za-z]*$/.test(arg));
    return flag >= 0 ? refusalIn(args[flag + 1] ?? "") : null;
  }
  return null;
}

// The reason the first refused command in the text gives, including commands nested in a shell or a substitution.
function refusalIn(text: string, inert = false): string | null {
  const { commands, nested } = scan(text, inert);
  for (const command of commands) {
    const reason = refusalFor(command);
    if (reason) return reason;
  }
  for (const part of nested) {
    const reason = refusalIn(part.text, part.inert);
    if (reason) return reason;
  }
  return null;
}

export default function (pi: ExtensionAPI) {
  pi.on("tool_call", (event) => {
    if (event.toolName !== "bash") return undefined;
    const command = (event.input as { command?: unknown }).command;
    const reason = typeof command === "string" ? refusalIn(command) : null;
    if (!reason) return undefined;
    return { block: true, reason };
  });
}
'''

HANDOFF_TEMPLATE = r'''%(marker)s
import { spawn } from "node:child_process";
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, realpathSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { SessionManager } from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI, ExtensionCommandContext, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

// Context tokens at which a handoff is offered, and at which it runs without asking (references/handoff-offer.json).
const THRESHOLD = %(threshold)d;
const AUTO_THRESHOLD = %(auto_threshold)d;
// A mid-run offer blocks the run, so it expires and is made again once the session is idle.
const OFFER_TIMEOUT_MS = %(offer_timeout_ms)d;
// Threshold compactions are cancelled while an automatic handoff is pending, at most MAX_CANCELS times per session before
// the recap starts: the recap then sees the full context, and a handoff that never starts cannot hold compaction off.
const MAX_CANCELS = 3;
// The global Handoff models table per column and phase (null without the table), and the execution models: those
// of implement or pr-bump-release that no reasoning phase uses. A run of a routed execution phase, or without a route
// a run on an execution model, is offered only when idle.
const PHASE_MODELS: Record<string, Record<string, { model: string; effort: string | null }>> | null = %(phase_models)s;
const EXECUTION_MODELS: Record<string, string[]> = %(execution_models)s;
const EXECUTION_PHASES: string[] = %(execution_phases)s;
// Phase -> [preferred, fallback] cells of the quota routes (null without settings/pi-routes.json).
type RouteCell = { provider: string; id: string; effort: ThinkingLevel };
// The cell in use (index) for a routed phase; failedOver is set once the other cell took over.
type ActiveRoute = { phase: string; cells: [RouteCell, RouteCell]; index: 0 | 1; failedOver: boolean };
const ROUTES: Record<string, [RouteCell, RouteCell]> | null = %(routes)s;
// Routes that replace ROUTES for their phases while a provider's limits are boosted, until `until` (epoch ms).
type Boost = { provider: string; mode: string; until: number; routes: Record<string, [RouteCell, RouteCell]> };
const BOOST: Boost | null = %(boost)s;
// The machine's own boost; it replaces BOOST until it expires.
const LOCAL_BOOST: Boost | null = %(local_boost)s;
const runningBoost = () => [LOCAL_BOOST, BOOST].find((boost) => boost && Date.now() < boost.until) ?? null;
const activeBoost = (phase: string) => {
  const boost = runningBoost();
  return boost?.routes[phase] ? boost : null;
};
const routeOf = (phase: string) => activeBoost(phase)?.routes[phase] ?? ROUTES?.[phase];
// Pi provider -> Handoff models column.
const COLUMNS: Record<string, string> = { anthropic: "claude", "openai-codex": "codex" };
const CLAUDE_TIERS = new Set(["opus", "sonnet", "haiku"]);
// The usage extension's identity in `pi --usage` output and the provider name it reports per Pi provider.
const QUOTA_EXTENSION = "@hk_net/pi-usage-bars";
const QUOTA_NAMES: Record<string, string> = { anthropic: "claude", "openai-codex": "codex" };
// The usage extension allows itself 12 s per request and 4 s for its cache lock, on top of Pi's startup on a loaded
// machine.
const QUOTA_PROBE_MS = 30_000;
const QUOTA_OUTPUT_MAX = 64 * 1024;
// The CLI flag that starts a session on a routed phase's cell, such as the separate deep reviewer.
const PHASE_FLAG = "agent-config-phase";
const TOOL = "agent_config_use_phase_model";
const TYPE = "agent-config-handoff";
const COMMAND = "agent-config-handoff";
const THINKING = new Set(["off", "minimal", "low", "medium", "high", "xhigh", "max"]);
// The recap runs at medium when the session is at a heavy effort; the original effort returns if the handoff fails.
const HEAVY_THINKING = new Set(["high", "xhigh", "max"]);
const CAPPED_FAMILY = new RegExp(%(capped_family)s, "i");
// The effort a model may run at when nobody asked for this one (scripts/effort_cap.py).
const capped = <T extends string>(id: string, level: T): T | "medium" =>
  CAPPED_FAMILY.test(id) && HEAVY_THINKING.has(level) ? "medium" : level;
// The result line of the handoff skill's write, naming the recap file.
const WRITTEN = /^written: (\/\S.*\.md)$/m;
const LAUNCH_PREFIX = "agent-config-launch-";
const LAUNCH_META = "agent-config-launch-v1: ";

type ThinkingLevel = Parameters<ExtensionAPI["setThinkingLevel"]>[0];
type Part = { type?: string; text?: unknown };
type Quota = { state: "exhausted" | "available" } | { state: "unknown"; why: string; timedOut?: boolean };
type Data = { state?: string; provider?: string; model?: string; thinking?: ThinkingLevel | null; phase?: string };
type Launch = {
  dir: string;
  provider?: string;
  model?: string;
  thinking?: ThinkingLevel;
  phase?: string;
  recapPath: string;
  instruction: string;
  line: string;
};
type Target = {
  dir: string;
  provider: string;
  model: string;
  thinking: ThinkingLevel | null;
  phase?: string;
  recapPath: string;
};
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
    let phase: string | undefined;
    let recapPath: string | undefined;
    let instruction: string | undefined;
    let valid = true;
    for (let i = 4; i < tokens.length; i++) {
      const token = tokens[i];
      if (token === "--provider") provider = tokens[++i];
      else if (token === "--model") model = tokens[++i];
      else if (token === "--thinking") thinking = tokens[++i] as ThinkingLevel;
      else if (token === `--${PHASE_FLAG}`) phase = tokens[++i];
      else if (token.startsWith("@")) recapPath = token.slice(1);
      else if (token.startsWith("-")) valid = false;
      else if (recapPath === undefined && i + 1 < tokens.length && /^\/.*\.md$/.test(token)) recapPath = token;
      else instruction = token;
    }
    if (!valid || !recapPath || instruction === undefined) continue;
    if (thinking !== undefined && !THINKING.has(thinking)) continue;
    if (model !== undefined && provider === undefined && model.includes("/")) {
      const slash = model.indexOf("/");
      provider = model.slice(0, slash);
      model = model.slice(slash + 1);
    }
    return { dir: tokens[1], provider, model, thinking, ...(phase ? { phase } : {}), recapPath, instruction, line };
  }
  return null;
}

// The record write-pi-handoff.py stores on the line after the header. A recap that carries the reserved prefix is
// trusted only through this record: a command in its prose is never used, and an invalid record fails the switch.
// A recap without the prefix is a legacy recap, read by parseLaunch.
export function readLaunch(recap: string, recapPath: string): { launch: Launch } | { invalid: string } | null {
  const lines = recap.split("\n");
  // Any version of the record counts as marked, so an unknown version fails instead of reading as a legacy recap.
  const marked = lines.filter((line) => line.startsWith(LAUNCH_PREFIX));
  if (marked.length === 0) return null;
  if (marked.length > 1 || !lines[1]?.startsWith(LAUNCH_META)) {
    return { invalid: "the launch record must be the only one and sit on the line after the header" };
  }
  let data: unknown;
  try {
    data = JSON.parse(lines[1].slice(LAUNCH_META.length));
  } catch {
    return { invalid: "the launch record is not valid JSON" };
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) {
    return { invalid: "the launch record is not an object" };
  }
  const record = data as Record<string, unknown>;
  const fields = ["client", "dir", "provider", "model", "thinking", "recapPath", "instruction"];
  // A routed launch adds its phase; the record of any other launch keeps the fields it always had.
  const expected = record.phase === undefined ? fields : [...fields, "phase"];
  if (Object.keys(record).sort().join() !== [...expected].sort().join()) {
    return { invalid: "the launch record does not have exactly the expected fields" };
  }
  const text = (value: unknown): string | null => (typeof value === "string" && value.length > 0 ? value : null);
  const dir = text(record.dir);
  const provider = text(record.provider);
  const model = text(record.model);
  const instruction = text(record.instruction);
  const thinking = record.thinking;
  if (record.client !== "pi") return { invalid: `the launch record names client ${String(record.client)}, not pi` };
  if (!dir?.startsWith("/") || !provider || !model || !instruction || instruction.includes("\n")) {
    return { invalid: "the launch record has an invalid dir, provider, model or instruction" };
  }
  if (record.recapPath !== recapPath) {
    return { invalid: `the launch record names recap ${String(record.recapPath)}, not ${recapPath}` };
  }
  if (thinking !== null && (typeof thinking !== "string" || !THINKING.has(thinking))) {
    return { invalid: "the launch record names an unknown thinking level" };
  }
  const level = thinking === null ? undefined : (thinking as ThinkingLevel);
  const phase = record.phase === undefined ? undefined : text(record.phase);
  if (phase === null) return { invalid: "the launch record names an invalid phase" };
  const line = launchLine({ dir, provider, model, thinking: level, ...(phase ? { phase } : {}), recapPath, instruction });
  return { launch: { dir, provider, model, thinking: level, ...(phase ? { phase } : {}), recapPath, instruction, line } };
}

// The resume line the writer prints, rebuilt from the record for manual use only. It is never executed from the recap.
function launchLine(launch: Omit<Launch, "line">): string {
  const quote = (text: string): string => (/^[\w@+=:,./-]+$/.test(text) ? text : `'${text.replace(/'/g, "'\\''")}'`);
  const parts = [`cd '${launch.dir.replace(/'/g, "'\\''")}' && pi --provider ${quote(launch.provider ?? "")} --model ${quote(launch.model ?? "")}`];
  if (launch.thinking) parts.push(`--thinking ${launch.thinking}`);
  if (launch.phase) parts.push(`--${PHASE_FLAG} ${quote(launch.phase)}`);
  parts.push(`'@${launch.recapPath.replace(/'/g, "'\\''")}' '${launch.instruction.replace(/'/g, "'\\''")}'`);
  return parts.join(" ");
}

const isMissingPath = (error: unknown): boolean => {
  const code = (error as { code?: unknown } | null)?.code;
  return code === "ENOENT" || code === "ENOTDIR";
};

// The root of the linked worktree that cwd sits in, or null for a main checkout, a path outside git or a path that no
// longer exists (nothing to hold). A submodule's .git file is not a worktree, so the walk goes on to its superproject.
export function worktreeRoot(cwd: string): string | null {
  let dir: string;
  try {
    dir = realpathSync(cwd);
  } catch (error) {
    if (isMissingPath(error)) return null;
    throw error;
  }
  for (;;) {
    const marker = join(dir, ".git");
    if (existsSync(marker)) {
      if (statSync(marker).isDirectory()) return null;
      const gitdir = readFileSync(marker, "utf8").match(/^gitdir: (.+)$/m)?.[1]?.trim() ?? "";
      if (/[\\/]worktrees[\\/][^\\/]+$/.test(gitdir)) return dir;
    }
    const parent = dirname(dir);
    if (parent === dir) return null;
    dir = parent;
  }
}

// Keeps the reaper from removing the worktree this session runs in: a session holds a directory handle on its root,
// which neither argv nor cwd shows. The handle lives on globalThis, so a reloaded copy of this extension replaces it.
const SESSION_ROOT = Symbol.for("agent-config.pi-session-root.v1");
const sessionRootHold = globalThis as unknown as Record<symbol, { root: string; fd: number } | null | undefined>;

export function holdSessionRoot(cwd: string): void {
  const root = worktreeRoot(cwd);
  const previous = sessionRootHold[SESSION_ROOT];
  // The new handle opens before the old one closes, so the root is never unheld in between.
  sessionRootHold[SESSION_ROOT] = root === null ? null : { root, fd: openSync(root, "r") };
  if (previous) closeSync(previous.fd);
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
    ...(target.phase ? { phase: target.phase } : {}),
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

// The assistant text of the last assistant message ends with a question, so the run waits for the user's reply.
// Trailing markup (emphasis, code, quotes, closing brackets) is ignored.
const TRAILING_MARKUP = /[\s*_`")»]+$/;
function endsOnQuestion(ctx: ExtensionContext): boolean {
  const branch = ctx.sessionManager.getBranch();
  for (let i = branch.length - 1; i >= 0; i--) {
    const entry = branch[i];
    if (entry.type !== "message") continue;
    const message = entry.message as { role?: string; content?: unknown };
    if (message.role !== "assistant") continue;
    const text = Array.isArray(message.content)
      ? (message.content as Part[]).filter((part) => part.type === "text").map((part) => String(part.text)).join("")
      : "";
    return text.replace(TRAILING_MARKUP, "").endsWith("?");
  }
  return false;
}

type ModelRef = { provider: string; id: string };

// Whether a Handoff models cell model (a Claude tier or an exact ID) names this Pi model ID.
function namesModel(cellModel: string, id: string): boolean {
  return CLAUDE_TIERS.has(cellModel) ? new RegExp(`^claude-${cellModel}-[0-9]`).test(id) : id === cellModel;
}

function isExecutionModel(model: ModelRef | undefined): boolean {
  const column = model ? COLUMNS[model.provider] : undefined;
  return !!model && !!column && (EXECUTION_MODELS[column] ?? []).some((name) => namesModel(name, model.id));
}

// The version numbers of a model ID, without a date stamp (8 digits) that marks a dated snapshot.
const versionOf = (id: string): number[] => (id.match(/[0-9]+/g) ?? []).filter((n) => n.length < 8).map(Number);
const isSnapshot = (id: string): boolean => /(^|-)[0-9]{8,}($|-)/.test(id);

// Resolves a cell model to a Pi model ID of the provider: an exact ID as is; a Claude tier to the current model when
// it is in that tier, otherwise to the latest available model of the tier, preferring an alias to a dated snapshot.
export function resolveModel(cellModel: string, provider: string, current: ModelRef | undefined, available: ModelRef[]): string {
  if (!CLAUDE_TIERS.has(cellModel)) return cellModel;
  if (current?.provider === provider && namesModel(cellModel, current.id)) return current.id;
  const candidates = available.filter((m) => m.provider === provider && namesModel(cellModel, m.id));
  if (candidates.length === 0) throw new Error(`no ${provider} model of the ${cellModel} tier is available`);
  const key = (id: string) => versionOf(id).slice(0, 2);
  const compare = (a: number[], b: number[]) => {
    for (let i = 0; i < Math.max(a.length, b.length); i++) if ((a[i] ?? -1) !== (b[i] ?? -1)) return (a[i] ?? -1) - (b[i] ?? -1);
    return 0;
  };
  const best = candidates.reduce((top, m) => (compare(key(m.id), key(top)) > 0 ? m.id : top), candidates[0].id);
  const latest = candidates.filter((m) => compare(key(m.id), key(best)) === 0).map((m) => m.id);
  const aliases = latest.filter((id) => !isSnapshot(id));
  if (latest.length === 1) return latest[0];
  if (aliases.length === 1) return aliases[0];
  throw new Error(`the ${cellModel} tier is ambiguous among ${latest.join(", ")}`);
}

export default function (pi: ExtensionAPI) {
  // offered: the user answered an offer in this session. autoDone: the automatic handoff ran or was cancelled.
  // midRunAsked: a mid-run offer expired, so later offers wait for idle. deferred: offer once the session is idle.
  let offered = false;
  let autoDone = false;
  let midRunAsked = false;
  let deferred = false;
  let armedNotice = false;
  // A handoff accepted during a run starts once the run has stopped.
  let pending: { tokens: number | null; instructions: string } | null = null;
  let handoff: Handoff | null = null;
  // A quota error counts only when the routed cell's own assistant message ended in error.
  let activeRoute: ActiveRoute | null = null;
  let quotaError = false;
  // The quotas read for that error when its attempt ended, which agent_before_settle acts on.
  let failoverReading: { route: ActiveRoute; active: RouteCell; quota: Quota; otherQuota: Quota | null } | null = null;
  // Threshold compactions cancelled in this session (see session_before_compact).
  let cancels = 0;

  const reportError = (ctx: ExtensionContext, error: unknown) => {
    try {
      if (ctx.hasUI) ctx.ui.notify(`Handoff: ${errorMessage(error)}`, "error");
    } catch {}
  };

  // Rebuilds from the branch what this session already answered.
  const scan = (ctx: ExtensionContext) => {
    offered = false;
    autoDone = false;
    midRunAsked = false;
    deferred = false;
    armedNotice = false;
    pending = null;
    cancels = 0;
    for (const entry of ctx.sessionManager.getBranch()) {
      if (entry.type !== "custom" || entry.customType !== TYPE) continue;
      const { state } = (entry.data ?? {}) as Data;
      if (state === "declined" || state === "requested") offered = true;
      if (state === "auto" || state === "auto-cancelled") offered = autoDone = true;
    }
  };

  // Offers only in a session the user drives: not in print mode, nor in an ephemeral (--no-session) one.
  const interactive = (ctx: ExtensionContext) => ctx.hasUI && !!ctx.sessionManager.getSessionFile();
  const tokensOf = (ctx: ExtensionContext): number | null => {
    const tokens = ctx.getContextUsage()?.tokens;
    return typeof tokens === "number" ? tokens : null;
  };
  const offerTitle = (tokens: number) =>
    `Context at ${tokens} tokens (offer at ${THRESHOLD}, automatic handoff at ${AUTO_THRESHOLD}). Enter: hand off ` +
    `now; type instructions first if needed (model/effort, answers). Esc: no, continue here.`;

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
    // A routed phase reads the quotas again here, before the kickoff, and blocks it when it cannot be routed.
    if (target.phase) {
      await routeLaunch(ctx, target.phase);
      pi.appendEntry(TYPE, { state: "started", applied: launchError === null });
      return;
    }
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

  // A launch with --agent-config-phase runs on the cell the phase's route chooses before the first request. A launch
  // that cannot be routed sends nothing (print mode exits 1) until the model changes. Registered before the handoff's
  // own input handler so a blocked launch starts no automatic handoff either.
  pi.registerFlag(PHASE_FLAG, { type: "string", description: "Start on the quota route of this phase (e.g. review-deep)" });
  let launch: Promise<void> | null = null;
  let launchError: string | null = null;
  const report = (ctx: ExtensionContext, message: string, level: "info" | "warning" | "error") => {
    if (ctx.hasUI) ctx.ui.notify(message, level);
    else process.stderr.write(`${message}\n`);
  };
  const routeLaunch = async (ctx: ExtensionContext, phase: string) => {
    try {
      const route = routeOf(phase);
      if (!route) throw new Error(`phase ${phase} has no quota route`);
      report(ctx, `--${PHASE_FLAG} ${phase}: ${await routePhase(ctx, phase, route)}`, "info");
    } catch (error) {
      launchError = `--${PHASE_FLAG} ${phase}: ${errorMessage(error)}; nothing was sent`;
    }
  };
  // `--models <model>:<level>` asks for that level on this run; `enabledModels` alone is a standing setting.
  const levelInModels = (ctx: ExtensionContext, model: { provider: string; id: string }) =>
    process.argv.includes("--models")
      ? ctx.scopedModels.find((scoped) => scoped.model.provider === model.provider && scoped.model.id === model.id)
        ?.thinkingLevel
      : undefined;
  const capCurrent = (ctx: ExtensionContext, model: { provider: string; id: string }) => {
    const level = pi.getThinkingLevel();
    const allowed = capped(model.id, level);
    const asked = levelInModels(ctx, model);
    if (allowed === level || asked === level) return;
    if (asked) {
      // Pi clamps a level to the model: the current one may be what the requested one becomes.
      pi.setThinkingLevel(asked);
      if (pi.getThinkingLevel() === level) return;
    }
    pi.setThinkingLevel(allowed);
  };
  const effortOnCommandLine = () => {
    if (process.argv.includes("--thinking")) return true;
    const at = process.argv.indexOf("--model");
    return at >= 0 && THINKING.has((process.argv[at + 1] ?? "").split(":").at(-1) ?? "");
  };
  // A resumed level counts only when recorded on the current model: the one Pi's getBranchSelection restores, which a
  // fallback or --model replaces. A session without a level gets Pi's default appended before session_start: a sole
  // level entry after the last message is that default, and any later entry was set on top of it.
  const keepsRecordedLevel = (branch: SessionEntry[], model: { provider: string; id: string }) => {
    const levels = branch.flatMap((entry, at) => (entry.type === "thinking_level_change" ? [at] : []));
    const lastMessage = branch.map((entry) => entry.type).lastIndexOf("message");
    if (lastMessage < 0 || levels.length === 0 || (levels.length === 1 && levels[0] > lastMessage)) return false;
    for (const entry of [...branch].reverse()) {
      if (entry.type === "model_change") return entry.provider === model.provider && entry.modelId === model.id;
      if (entry.type === "message" && entry.message.role === "assistant") {
        return entry.message.provider === model.provider && entry.message.model === model.id;
      }
    }
    return false;
  };
  // Pi starts a session on its standing default level. Registered before the route launch and applyTarget, which set
  // their own effort afterwards.
  pi.on("session_start", (event, ctx) => {
    if (event.reason === "reload" || process.argv.includes("--usage") || !ctx.model || effortOnCommandLine()) return;
    if (!keepsRecordedLevel(ctx.sessionManager.getBranch(), ctx.model)) capCurrent(ctx, ctx.model);
  });
  pi.on("session_start", async (event, ctx) => {
    // The quota probe is itself a `pi --usage` launch: it never routes.
    if (event.reason !== "startup" || process.argv.includes("--usage")) return;
    const phase = pi.getFlag(PHASE_FLAG);
    if (typeof phase !== "string" || phase === "") return;
    launch = routeLaunch(ctx, phase);
    await launch;
  });
  pi.on("input", async (_event, ctx) => {
    if (launch) await launch;
    if (!launchError) return;
    report(ctx, launchError, "error");
    if (!ctx.hasUI) process.exitCode = 1;
    return { action: "handled" as const };
  });
  // A model outside the route ends it; a cell of the route keeps the route on that cell, so a later quota error is read there.
  // Pi applies its default level on every model change, then awaits this: an effort the caller sets comes after.
  pi.on("model_select", (event, ctx) => {
    capCurrent(ctx, event.model);
    launchError = null;
    if (!activeRoute) return;
    const index = activeRoute.cells.findIndex((cell) => cell.provider === event.model.provider && cell.id === event.model.id);
    if (index < 0) activeRoute = null;
    else activeRoute.index = index as 0 | 1;
  });

  pi.on("session_tree", (_event, ctx) => scan(ctx));
  pi.on("session_start", (_event, ctx) => {
    try {
      holdSessionRoot(ctx.cwd);
      if (!isDirectory(ctx.cwd) && ctx.hasUI) {
        ctx.ui.notify(`Handoff: the session directory ${ctx.cwd} is no longer a directory; nothing holds it against the worktree reaper`, "warning");
      }
    } catch (error) {
      reportError(ctx, error);
    }
  });
  pi.on("session_start", async (event, ctx) => {
    scan(ctx);
    if (event.reason !== "resume") return;
    launch = applyTarget(ctx).catch((error) => reportError(ctx, error));
    await launch;
  });

  // The requested entry moves the leaf, so the recap search starts from the leaf read before it is appended.
  const start = async (ctx: ExtensionContext, tokens: number | null, instructions: string) => {
    if (handoff) {
      if (ctx.hasUI) ctx.ui.notify("A handoff is already running", "warning");
      return;
    }
    const after = ctx.sessionManager.getLeafId();
    const thinking = pi.getThinkingLevel();
    offered = true;
    pi.appendEntry(TYPE, { state: "requested", tokens });
    handoff = { after, thinking, recapPath: null };
    if (HEAVY_THINKING.has(thinking)) pi.setThinkingLevel("medium");
    pi.sendUserMessage(`/skill:handoff pi${instructions ? ` ${instructions}` : ""}`, { expandPromptTemplates: true });
  };

  // Asks during a run. The extension owns the timeout so that an expiry is told apart from Escape.
  const askMidRun = async (ctx: ExtensionContext, tokens: number) => {
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, OFFER_TIMEOUT_MS);
    const relay = () => controller.abort();
    ctx.signal?.addEventListener("abort", relay, { once: true });
    try {
      // timeout only draws Pi's countdown: our timer, created first with the same delay, still fires first, so an
      // expiry is not read as Escape.
      const answer = await ctx.ui.input(offerTitle(tokens), undefined, {
        signal: controller.signal,
        timeout: OFFER_TIMEOUT_MS,
      });
      return { answer, timedOut };
    } finally {
      clearTimeout(timer);
      ctx.signal?.removeEventListener("abort", relay);
    }
  };

  pi.on("turn_end", async (event, ctx) => {
    try {
      if (handoff || pending || !interactive(ctx) || event.outcome !== "completed") return;
      const tokens = tokensOf(ctx);
      if (tokens === null || tokens < THRESHOLD) return;
      // Another request follows only after tool results; a turn without them ends the run on the agent's message.
      const continues = event.toolResults.length > 0;
      if (tokens >= AUTO_THRESHOLD && !autoDone) {
        // Never cut a run that ended on its own (a question, a diagnosis, a plan): the user's reply hands off.
        if (!continues) {
          if (!armedNotice) {
            armedNotice = true;
            ctx.ui.notify(
              `Context at ${tokens} tokens: your next message starts a handoff and is carried into it ` +
                `(/${COMMAND} cancel to stay).`,
              "warning",
            );
          }
          return;
        }
        autoDone = offered = true;
        pending = { tokens, instructions: "" };
        ctx.ui.notify(`Context at ${tokens} tokens (automatic handoff at ${AUTO_THRESHOLD}): handing off`, "warning");
        ctx.abort();
        return { entries: [...event.entries, { type: "custom", customType: TYPE, data: { state: "auto", tokens } }] };
      }
      if (offered) return;
      if (!continues || midRunAsked ||
          (activeRoute ? EXECUTION_PHASES.includes(activeRoute.phase) : isExecutionModel(ctx.model))) {
        deferred = true;
        return;
      }
      const { answer, timedOut } = await askMidRun(ctx, tokens);
      if (answer === undefined && timedOut) {
        midRunAsked = deferred = true;
        return;
      }
      if (answer === undefined && ctx.signal?.aborted) return;
      offered = true;
      if (answer === undefined) {
        return { entries: [...event.entries, { type: "custom", customType: TYPE, data: { state: "declined", tokens } }] };
      }
      pending = { tokens, instructions: answer.trim() };
      ctx.abort();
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
        pi.appendEntry(TYPE, { state: "fallback", reason: event.aborted ? "aborted" : "no-recap-written" });
        if (ctx.hasUI) {
          ctx.ui.notify(
            event.aborted
              ? "Handoff recap was interrupted; staying in this session"
              : "Handoff wrote no recap file; staying in this session",
            "warning",
          );
        }
        return;
      }
      if (pending) {
        const accepted = pending;
        pending = null;
        await start(ctx, accepted.tokens, accepted.instructions);
        return;
      }
      if (event.aborted || !interactive(ctx) || offered || !deferred) return;
      // The user's reply comes first; the offer waits for the next idle stop.
      if (endsOnQuestion(ctx)) return;
      deferred = false;
      const tokens = tokensOf(ctx);
      // Above the automatic threshold the user's next message hands off instead.
      if (tokens !== null && tokens >= THRESHOLD && (tokens < AUTO_THRESHOLD || autoDone)) {
        pi.sendUserMessage(`/${COMMAND} offer`, { expandPromptTemplates: true });
      }
    } catch (error) {
      reportError(ctx, error);
    }
  });

  // Above the automatic threshold, the user's next message (not a command) starts the handoff and is carried into it
  // as settled input. `--` keeps the handoff skill from reading its first word as a client or model.
  pi.on("input", async (event, ctx) => {
    try {
      if (handoff || pending || autoDone || event.source === "extension" || event.streamingBehavior !== undefined) return;
      if (!interactive(ctx) || event.images?.length) return;
      const text = event.text.trim();
      if (text === "" || text.startsWith("/") || text.startsWith("!")) return;
      const tokens = tokensOf(ctx);
      if (tokens === null || tokens < AUTO_THRESHOLD) return;
      autoDone = true;
      pi.appendEntry(TYPE, { state: "auto", tokens });
      await start(ctx, tokens, `-- ${text}`);
      return { action: "handled" };
    } catch (error) {
      reportError(ctx, error);
    }
  });

  // A threshold compaction would summarize context the pending automatic handoff has not carried yet. Cancelling it
  // lets the run continue at full context, so the recap sees everything. Only a handoff that is still to run counts:
  // one that ended (recap switched, or fell back in this session) lets compaction proceed as usual. Before the recap
  // starts, cancels are capped so a handoff that never starts cannot hold compaction off forever. The recap run itself
  // is not capped: it makes several requests, and overflow recovery still compacts if the recap outgrows the window.
  pi.on("session_before_compact", (event, ctx) => {
    try {
      if (event.reason !== "threshold" || !interactive(ctx)) return;
      const tokens = tokensOf(ctx);
      if (tokens === null || tokens < AUTO_THRESHOLD) return;
      if (!handoff && !pending && autoDone) return;
      if (!handoff) {
        if (cancels >= MAX_CANCELS) return;
        cancels += 1;
      }
      if (ctx.hasUI) {
        const message = handoff
          ? "Compaction deferred until the recap finishes"
          : `Compaction deferred until the handoff runs (${cancels} of ${MAX_CANCELS})`;
        ctx.ui.notify(message, "info");
      }
      return { cancel: true };
    } catch (error) {
      reportError(ctx, error);
    }
  });

  const offer = async (ctx: ExtensionCommandContext) => {
    const tokens = tokensOf(ctx);
    if (tokens === null || tokens < THRESHOLD) return;
    const answer = await ctx.ui.input(offerTitle(tokens));
    if (answer === undefined) {
      offered = true;
      pi.appendEntry(TYPE, { state: "declined", tokens });
      return;
    }
    await start(ctx, tokens, answer.trim());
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
    const read = readLaunch(recap, recapPath);
    if (read && "invalid" in read) return fallback("invalid-launch", `${read.invalid}; the recap is ${recapPath}`);
    const launch = read ? read.launch : parseLaunch(recap);
    if (!launch) return fallback("not-pi", `the recap at ${recapPath} has no Pi launch line`);
    const resume = `resume by hand with: ${launch.line}`;
    if (!launch.model) return fallback("missing-model", `the Pi launch line names no --model; ${resume}`);
    if (!isDirectory(launch.dir)) return fallback("missing-dir", `${launch.dir} is not a directory; ${resume}`);
    const provider = launch.provider ?? ctx.model?.provider;
    if (!provider || !ctx.modelRegistry.find(provider, launch.model)) {
      return fallback("unknown-model", `${provider ?? "no provider"}/${launch.model} is unavailable; ${resume}`);
    }
    if (launch.phase) {
      const route = routeOf(launch.phase);
      if (!route) return fallback("unrouted-phase", `phase ${launch.phase} has no quota route; ${resume}`);
      // Chosen before any session exists, so a route that cannot run keeps this session and its resume line.
      let cell: RouteCell;
      try {
        ({ cell } = await chooseRoute(launch.phase, route));
      } catch (error) {
        return fallback("route-unavailable", `${errorMessage(error)}; ${resume}`);
      }
      const found = ctx.modelRegistry.find(cell.provider, cell.id);
      if (!found) return fallback("route-unavailable", `${cell.provider}/${cell.id} is not available; ${resume}`);
      if (!ctx.modelRegistry.hasConfiguredAuth(found)) {
        return fallback("route-unavailable", `${cell.provider}/${cell.id} has no configured authentication; ${resume}`);
      }
    }
    // Held from before the target session file is written until the switch settles, so the reaper cannot remove the
    // target worktree in between. A handle that cannot be opened abandons the handoff before any switch.
    let hold: number | null = null;
    try {
      const root = worktreeRoot(launch.dir);
      hold = root === null ? null : openSync(root, "r");
    } catch (error) {
      return fallback("error", errorMessage(error));
    }
    try {
      let target: string;
      try {
        target = createTargetSession(ctx, {
          dir: launch.dir,
          provider,
          model: launch.model,
          // A recap that names no effort keeps the session's own, not the one lowered for the recap.
          thinking: launch.thinking ?? capped(launch.model, current.thinking),
          phase: launch.phase,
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
    } finally {
      if (hold !== null) closeSync(hold);
    }
  };

  pi.registerCommand(COMMAND, {
    description:
      "Hand off to a new Pi session in the recap's resume directory (no argument: now; other text: handoff " +
      "instructions; cancel: no more offers nor automatic handoff in this session)",
    handler: async (args: string, ctx: ExtensionCommandContext) => {
      try {
        const action = args.trim();
        if (action === "offer") await offer(ctx);
        else if (action === "switch") await switchToRecap(ctx);
        else if (action === "cancel") {
          autoDone = offered = true;
          pi.appendEntry(TYPE, { state: "auto-cancelled" });
          ctx.ui.notify("No more handoff offers in this session", "info");
        } else await start(ctx, tokensOf(ctx), action);
      } catch (error) {
        reportError(ctx, error);
      }
    },
  });

  // Applies a provider model, then an effort, and returns the state before and after. Pi may keep another level than
  // the one requested (it clamps), so callers compare the returned state with what they asked for.
  const applyModel = async (ctx: ExtensionContext, target: { provider: string; id: string; effort: ThinkingLevel | null }) => {
    const current = ctx.model;
    const before = current ? `${current.provider}/${current.id} at ${pi.getThinkingLevel()}` : "no model";
    if (current?.provider !== target.provider || current?.id !== target.id) {
      const found = ctx.modelRegistry.find(target.provider, target.id);
      if (!found) throw new Error(`${target.provider}/${target.id} is not available`);
      if (!(await pi.setModel(found))) throw new Error(`${target.provider}/${target.id} has no configured authentication`);
    }
    if (target.effort) pi.setThinkingLevel(target.effort);
    const now = ctx.model;
    const after = now ? `${now.provider}/${now.id} at ${pi.getThinkingLevel()}` : "no model";
    return { before, after };
  };

  // Reads a cell's subscription quota through the usage extension, in its own `pi` process so this session is
  // untouched. "exhausted" only when a visible window is at 100 percent; anything unreadable is "unknown", with the reason why, never exhausted.
  const quotaOf = (cell: RouteCell, signal?: AbortSignal): Promise<Quota> =>
    new Promise((done) => {
      if (signal?.aborted) return done({ state: "unknown", why: "aborted" });
      const child = spawn("pi", ["-p", "--no-session", "--provider", cell.provider, "--model", cell.id, "--usage"], {
        stdio: ["ignore", "pipe", "pipe"],
      });
      let output = "";
      let settled = false;
      // Settles once. The pipes are released as well as the child: a grandchild holding them open would otherwise keep
      // writing into the output after the child is gone.
      const settle = (quota: Quota) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        signal?.removeEventListener("abort", onAbort);
        child.kill("SIGKILL");
        child.stdout.destroy();
        child.stderr.destroy();
        done(quota);
      };
      const unknown = (why: string) => settle({ state: "unknown", why });
      // Resolves at the deadline: a grandchild holding the pipes open must not keep the session waiting.
      const timer = setTimeout(
        () => settle({ state: "unknown", why: `no answer in ${QUOTA_PROBE_MS / 1000} s`, timedOut: true }),
        QUOTA_PROBE_MS,
      );
      const onAbort = () => unknown("aborted");
      signal?.addEventListener("abort", onAbort, { once: true });
      // The usage line is short; a probe that prints more is stopped and read as unknown.
      const collect = (chunk: Buffer) => {
        if (settled) return;
        output += chunk;
        if (output.length > QUOTA_OUTPUT_MAX) unknown("too much output");
      };
      child.stdout.on("data", collect);
      child.stderr.on("data", collect);
      child.on("error", (error) => unknown(`pi did not start: ${error.message}`));
      child.on("close", () => {
        const name = QUOTA_NAMES[cell.provider];
        for (const line of output.split("\n")) {
          let data: any;
          try {
            data = JSON.parse(line);
          } catch {
            continue;
          }
          if (data?.extension !== QUOTA_EXTENSION || data.provider !== name) continue;
          // During a cooldown the last successful reading can still have status "ok". Even in the fresh cache,
          // one window may have reset while the other is still exhausted.
          if (data.status !== "ok") return unknown(`usage error: ${data.error ?? data.status}`);
          if (data.stale === true) return unknown("stale reading");
          const now = Date.now();
          const current = (resetsAt: unknown) =>
            resetsAt == null || (typeof resetsAt === "string" && Date.parse(resetsAt) > now);
          const windows = [
            data.sessionHidden || !current(data.sessionResetsAt) ? null : data.session,
            data.weeklyHidden || !current(data.weeklyResetsAt) ? null : data.weekly,
          ];
          const visible = windows.filter((w): w is number => typeof w === "number" && Number.isFinite(w));
          if (!visible.length) return unknown("no current window");
          return settle({ state: visible.some((w) => w >= 100) ? "exhausted" : "available" });
        }
        unknown("no usage reading");
      });
    });
  const unread = (cell: RouteCell, quota: Quota) =>
    quota.state === "unknown" ? `, ${cell.provider} quota unknown: ${quota.why}` : "";

  // A phase with a quota route runs on its preferred cell unless that provider's quota is exhausted; then on the
  // fallback, which must not be exhausted too. The reason is reported with the change.
  const chooseRoute = async (phase: string, cells: [RouteCell, RouteCell]) => {
    const [preferred, fallback] = cells;
    const first = await quotaOf(preferred);
    const exhausted = first.state === "exhausted";
    const second = exhausted ? await quotaOf(fallback) : null;
    if (second?.state === "exhausted") {
      throw new Error(`both ${preferred.provider} and ${fallback.provider} quotas are exhausted for phase ${phase}`);
    }
    // The cells were picked before the probe: only name the boost when they are its own.
    const used = [LOCAL_BOOST, BOOST].find((boost) => boost?.routes[phase] === cells);
    const boost = used
      ? `, ${used.mode} limit boost until ${new Date(used.until).toISOString()}${used === LOCAL_BOOST ? ", set locally" : ""}`
      : "";
    const reason = second
      ? `${preferred.provider} quota exhausted${unread(fallback, second)}`
      : `${preferred.provider} preferred for ${phase}${boost}${unread(preferred, first)}`;
    return { index: (exhausted ? 1 : 0) as 0 | 1, cell: exhausted ? fallback : preferred, reason };
  };
  const routePhase = async (ctx: ExtensionContext, phase: string, route: [RouteCell, RouteCell]) => {
    const { index, cell, reason } = await chooseRoute(phase, route);
    const { before, after } = await applyModel(ctx, { provider: cell.provider, id: cell.id, effort: cell.effort });
    activeRoute = { phase, cells: route, index, failedOver: false };
    return after === before ? `Unchanged: ${after} (${reason}).` : `Switched from ${before} to ${after} (${reason}).`;
  };

  // Only the routed cell's own assistant message can make its error a quota candidate; any other message clears it.
  pi.on("message_end", (event) => {
    const message = event.message;
    const route = activeRoute;
    const cell = route?.cells[route.index];
    quotaError =
      message.role === "assistant" &&
      !!cell &&
      message.provider === cell.provider &&
      message.model === cell.id &&
      message.stopReason === "error";
    if (!quotaError) failoverReading = null;
  });
  // An aborted run can leave its quota error behind; a new run must not inherit it.
  pi.on("agent_start", () => {
    quotaError = false;
  });

  pi.on("agent_settled", () => {
    failoverReading = null;
  });

  // The quotas are read here rather than in agent_before_settle, where ctx.signal is undefined: here an abort stops the
  // probe, and Pi then skips that boundary. Retries of the same error reuse an exhausted reading, and a timed out one rather
  // than wait again before every attempt; any other is read again, since the quota can run out between attempts.
  pi.on("agent_end", async (_event, ctx) => {
    try {
      const route = activeRoute;
      if (!quotaError || !route || route.failedOver || handoff || pending) return;
      const active = route.cells[route.index];
      const known = failoverReading;
      const settledReading =
        known?.quota.state === "exhausted" || (known?.quota.state === "unknown" && known.quota.timedOut);
      if (settledReading && known?.route === route && known.active === active) return;
      failoverReading = null;
      const signal = ctx.signal;
      const quota = await quotaOf(active, signal);
      const other = route.cells[route.index === 0 ? 1 : 0];
      const otherQuota = quota.state === "exhausted" ? await quotaOf(other, signal) : null;
      if (!signal?.aborted) failoverReading = { route, active, quota, otherQuota };
    } catch (error) {
      report(ctx, `Quota failover: ${errorMessage(error)}`, "error");
    }
  });

  // A terminal error on the routed cell continues once on the other cell, from the same history, but only when the
  // cell's quota reading confirms exhaustion. Pi skips this boundary on abort, so an automatic handoff adds no second
  // continuation; failedOver makes a failure on the other cell a hard exit.
  pi.on("agent_before_settle", async (event, ctx) => {
    const failed = quotaError;
    const reading = failoverReading;
    quotaError = false;
    failoverReading = null;
    try {
      const route = activeRoute;
      if (!failed || !route || route.failedOver || event.outcome !== "error" || handoff || pending) return;
      // A model or phase chosen while the quotas were read wins.
      if (!reading || reading.route !== route || route.cells[route.index] !== reading.active) return;
      const { active, quota, otherQuota } = reading;
      if (quota.state === "unknown") {
        report(ctx, `No quota failover for phase ${route.phase}: ${active.provider} quota unknown: ${quota.why}`, "warning");
      }
      if (!otherQuota) return;
      const otherIndex = route.index === 0 ? 1 : 0;
      const other = route.cells[otherIndex];
      if (otherQuota.state === "exhausted") {
        report(ctx, `both ${active.provider} and ${other.provider} quotas are exhausted for phase ${route.phase}`, "error");
        return;
      }
      const { before, after } = await applyModel(ctx, { provider: other.provider, id: other.id, effort: other.effort });
      route.index = otherIndex;
      route.failedOver = true;
      report(ctx, `Switched from ${before} to ${after} (${active.provider} quota exhausted mid-run${unread(other, otherQuota)})`, "warning");
      const data = { state: "quota-failover", from: `${active.provider}/${active.id}`, to: `${other.provider}/${other.id}` };
      return {
        entries: [
          ...event.entries,
          { type: "custom", customType: TYPE, data },
          {
            type: "custom_message",
            customType: "agent-config-quota-failover",
            content: "The previous model hit its subscription quota; continue the task from where it stopped.",
            display: false,
          },
        ],
        continue: true,
      };
    } catch (error) {
      report(ctx, `Quota failover: ${errorMessage(error)}`, "error");
    }
  });

  // The model and effort the Handoff models table gives a phase, in the column of the current model's family.
  const tableCell = (ctx: ExtensionContext, phase: string) => {
    if (!PHASE_MODELS) throw new Error("no Handoff models table is installed");
    const current = ctx.model;
    const column = current ? COLUMNS[current.provider] : undefined;
    if (!current || !column) throw new Error(`provider ${current?.provider ?? "(none)"} has no Handoff models column`);
    const cell = PHASE_MODELS[column]?.[phase];
    if (!cell) throw new Error(`the Handoff models table has no ${column} model for phase ${phase}`);
    const id = resolveModel(cell.model, current.provider, current, ctx.modelRegistry.getAvailable());
    return { provider: current.provider, id, effort: (cell.effort as ThinkingLevel) || null };
  };

  // Switches this session to its phase's model: the quota route's choice for a routed phase, otherwise the Handoff
  // models table's cell, so a session moves to its execution model without a handoff.
  const usePhaseModel = async (ctx: ExtensionContext, phase: string): Promise<string> => {
    const route = routeOf(phase);
    if (route) return routePhase(ctx, phase, route);
    const { before, after } = await applyModel(ctx, tableCell(ctx, phase));
    activeRoute = null;
    return after === before ? `Unchanged: ${after}.` : `Switched from ${before} to ${after}.`;
  };

  // What usePhaseModel would choose now, without switching: for a separate process (the deep reviewer) or the
  // implementation approval question. A routed phase reads the quotas again and gives the launch flags with the phase.
  const previewPhase = async (ctx: ExtensionContext, phase: string): Promise<string> => {
    const named = (c: { provider: string; id: string; effort: string | null }) =>
      `${c.provider}/${c.id}${c.effort ? ` at ${c.effort}` : ""}`;
    const route = routeOf(phase);
    if (route) {
      const { cell, reason } = await chooseRoute(phase, route);
      return `Phase ${phase} is routed by quota: preferred ${named(route[0])}, fallback ${named(route[1])}. ` +
        `Current choice: ${named(cell)} (${reason}). Launch flags: --provider ${cell.provider} --model ${cell.id} ` +
        `--thinking ${cell.effort} --${PHASE_FLAG} ${phase}`;
    }
    if (phase === "review-deep") return "Phase review-deep has no quota route. Use the Review models table.";
    const cell = tableCell(ctx, phase);
    const thinking = cell.effort ? ` --thinking ${cell.effort}` : "";
    return `Phase ${phase} has no quota route. Current choice: ${named(cell)} (Handoff models table). ` +
      `Launch flags: --provider ${cell.provider} --model ${cell.id}${thinking}`;
  };

  // Switches to a model the user named, across providers: an exact ID, or a Claude tier with its provider. An exact
  // ID must be unique across providers unless the provider is given. Nothing is substituted when the request fails.
  const useNamedModel = async (
    ctx: ExtensionContext,
    request: { model: string; provider?: string; effort?: string },
  ): Promise<string> => {
    if (request.effort !== undefined && !THINKING.has(request.effort)) throw new Error(`${request.effort} is not a thinking level`);
    const available = ctx.modelRegistry.getAvailable();
    let provider = request.provider;
    if (provider === undefined) {
      if (CLAUDE_TIERS.has(request.model)) throw new Error("a Claude tier needs a provider");
      const matches = available.filter((m) => m.id === request.model);
      if (matches.length === 0) throw new Error(`no available model ${request.model}`);
      if (matches.length > 1) throw new Error(`${request.model} is ambiguous; give a provider`);
      provider = matches[0].provider;
    }
    const id = CLAUDE_TIERS.has(request.model) ? resolveModel(request.model, provider, ctx.model, available) : request.model;
    const effort = (request.effort as ThinkingLevel | undefined) ?? null;
    const { before, after } = await applyModel(ctx, { provider, id, effort });
    activeRoute = null;
    // Without a requested effort, the level Pi keeps after the switch is the expected one.
    const wanted = `${provider}/${id} at ${effort ?? pi.getThinkingLevel()}`;
    if (after !== wanted) {
      throw new Error(`${wanted} was requested but ${after} is in effect; the switch may be partial`);
    }
    return after === before ? `Unchanged: ${after}.` : `Switched from ${before} to ${after}.`;
  };

  pi.registerTool({
    name: TOOL,
    label: "Use phase model",
    description:
      "Switch this session to a model. Give a phase to use the model and effort that the global Handoff models table " +
      "gives it, in the column of the current model's family (for example implement or pr-bump-release). Or give a model, " +
      "an exact ID or a Claude tier with its provider, and an optional effort, to switch across providers. " +
      "Give either a phase or a model, not both. Reports the change. With preview and a phase, switches nothing and " +
      "reports the model the phase would use now, with the flags to launch a separate pi process on it.",
    parameters: Type.Object({
      phase: Type.Optional(Type.String({ description: "A phase of the Handoff models table" })),
      model: Type.Optional(Type.String({ description: "An exact model ID, or a Claude tier: opus, sonnet or haiku" })),
      provider: Type.Optional(Type.String({ description: "The provider of model; required for a Claude tier" })),
      effort: Type.Optional(Type.String({ description:
        "off, minimal, low, medium, high, xhigh or max. Above medium on an Opus or Astra model needs the user's explicit request",
      })),
      preview: Type.Optional(Type.Boolean({ description: "With a phase: report its current choice without switching" })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const named = params.model !== undefined || params.provider !== undefined || params.effort !== undefined;
      if (params.phase !== undefined && named) throw new Error("phase cannot be combined with model, provider or effort");
      if (params.provider === "") throw new Error("provider must not be empty");
      if (params.phase === undefined && !params.model) {
        throw new Error("give a phase, or a model with an optional provider and effort");
      }
      if (params.preview && params.phase === undefined) throw new Error("preview needs a phase");
      const text = params.phase !== undefined
        ? await (params.preview ? previewPhase(ctx, params.phase) : usePhaseModel(ctx, params.phase))
        : await useNamedModel(ctx, { model: params.model as string, provider: params.provider, effort: params.effort });
      return { content: [{ type: "text", text }], details: undefined };
    },
  });
}
'''


def _load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load {filename}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _routes_json(routes: dict[str, Any] | None) -> dict[str, Any] | None:
    if routes is None:
        return None

    def cell(c: dict[str, Any]) -> dict[str, Any]:
        return {'provider': c['provider'], 'id': c['id'], 'effort': c['effort']}

    return {phase: [cell(preferred), cell(fallback)] for phase, (preferred, fallback) in routes.items()}


def _boost_json(boost: dict[str, Any] | None) -> dict[str, Any] | None:
    if boost is None:
        return None
    return {**boost, 'routes': _routes_json(boost['routes'])}


RELOAD_TEMPLATE = """%(marker)s
import { readFileSync } from "node:fs";
import type { ExtensionAPI, ExtensionCommandContext, ExtensionContext } from "@earendil-works/pi-coding-agent";

// Written by agent-config after a sync that changed this Pi home. A missing file means no sync has happened yet.
const TOKEN_FILE = %(token)s;
const COMMAND = "agent-config-sync-reload";
// Busy sessions are also checked when their run settles; the poll covers an idle session that gets no event.
const POLL_MS = 5_000;

function readToken(): string {
  try {
    return readFileSync(TOKEN_FILE, "utf-8").trim();
  } catch {
    return "";
  }
}

// Pi reuses the loaded module on same-directory session switches. Keep its token until a reload or a reported failure.
let baseline = readToken();

export default function (pi: ExtensionAPI) {
  let current: ExtensionContext | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;
  let dispatched = false;
  // A dialogue waiting for the user (for example the handoff input) must not be cut off by a reload.
  let promptOpen = false;

  const canReload = (ctx: ExtensionContext) => ctx.isIdle() && !ctx.hasPendingMessages() && !promptOpen;

  const check = (ctx: ExtensionContext) => {
    if (current === undefined || dispatched || readToken() === baseline) return;
    if (!canReload(ctx)) return;
    dispatched = true;
    // Sent as an extension command, so it runs without a model turn once the settled handlers finish.
    pi.sendUserMessage(`/${COMMAND}`, { expandPromptTemplates: true });
  };

  pi.registerCommand(COMMAND, {
    description: "Reload Pi after agent-config synchronized its configuration",
    handler: async (_args: string, ctx: ExtensionCommandContext) => {
      // A shut-down session (replaced by a handoff switch) has a stale context: it must not touch it.
      if (current === undefined) return;
      // The session may have become busy between the dispatch and this run: the next poll retries, the baseline stays.
      if (!canReload(ctx)) {
        dispatched = false;
        return;
      }
      const token = readToken();
      try {
        await ctx.reload();
      } catch (error) {
        // Keep the failed token as the baseline: retrying on every poll would loop on the same error.
        baseline = token;
        dispatched = false;
        ctx.ui.notify(`Reload after sync failed, run /reload: ${error}`, "error");
        return;
      }
      // Pi reports a refused or failed reload itself and resolves. A reload that happened shut this session down;
      // otherwise the next check retries, so the baseline stays. The retried case is a response or a compaction that
      // starts while the reload is launching: Pi then refuses it ("Wait for the current response to finish" or "Wait for
      // compaction to finish", before reloading) before shutdown.
      if (current !== undefined) dispatched = false;
    },
  });

  pi.on("session_start", (_event, ctx) => {
    if (ctx.mode !== "tui") return;
    dispatched = false;
    promptOpen = false;
    current = ctx;
    timer = setInterval(() => {
      if (current) check(current);
    }, POLL_MS);
    timer.unref?.();
  });

  pi.on("agent_settled", (_event, ctx) => check(ctx));
  pi.on("ui_prompt_start", () => {
    promptOpen = true;
  });
  pi.on("ui_prompt_end", () => {
    promptOpen = false;
  });

  pi.on("session_shutdown", () => {
    if (timer) clearInterval(timer);
    timer = undefined;
    current = undefined;
    dispatched = false;
    promptOpen = false;
  });
}
"""


def render_reload(pi_home: Path) -> str:
    return RELOAD_TEMPLATE % {'marker': RELOAD_MARKER, 'token': json.dumps(str((pi_home / RELOAD_TOKEN).resolve()))}


def publish_reload(pi_home: Path) -> None:
    """Replace the reload token atomically so open sessions see a change; an unmanaged token path is refused."""
    path = pi_home / RELOAD_TOKEN
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'Refusing to replace unmanaged reload token: {path}')
    fd, name = tempfile.mkstemp(prefix='.agent-config-reload-', dir=pi_home)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(uuid.uuid4().hex + '\n')
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def render_handoff(root: Path, table_roots: Iterable[Path] | None = None, local: dict[str, Any] | None = None) -> str:
    """Render the handoff extension from root's offer settings and the Handoff models table of table_roots."""
    threshold, auto_threshold, timeout = _load('context_size', 'context-size.py').load_pi_settings(root)
    handoff_models = _load('handoff_models', 'handoff_models.py')
    pi_routes = _load('pi_routes', 'pi_routes.py')
    table = handoff_models.load(table_roots if table_roots is not None else [root])
    route_roots = table_roots if table_roots is not None else [root]
    return HANDOFF_TEMPLATE % {
        'marker': HANDOFF_MARKER,
        'capped_family': json.dumps(_load('effort_cap', 'effort_cap.py').FAMILY_PATTERN),
        'threshold': threshold,
        'auto_threshold': auto_threshold,
        'offer_timeout_ms': timeout * 1000,
        'phase_models': json.dumps(handoff_models.phase_models(table)) if table else 'null',
        'execution_models': json.dumps(handoff_models.execution_models(table) if table else {}),
        'execution_phases': json.dumps(handoff_models.EXECUTION_PHASES),
        'routes': json.dumps(_routes_json(pi_routes.load(route_roots, local))),
        'boost': json.dumps(_boost_json(pi_routes.load_boost(route_roots))),
        'local_boost': json.dumps(_boost_json(pi_routes.load_local_boost(route_roots, local))),
    }


def render_command_guard() -> str:
    return COMMAND_GUARD_TEMPLATE % {'marker': COMMAND_GUARD_MARKER}


def _change(pi_home: Path, name: str, marker: str, text: str) -> tuple[Path, dict[str, Any] | None, dict[str, Any]] | None:
    """Return the (path, before, after) change for one managed file, or None when it is already up to date."""
    path = pi_home / 'extensions' / name
    if path.is_symlink() or not path.resolve().is_relative_to(pi_home.resolve()):
        raise ValueError(f'Refusing to edit symlinked or external Pi extension: {path}')
    before: dict[str, Any] | None = None
    if path.exists():
        before = {'text': path.read_text(encoding='utf-8'), 'mode': path.stat().st_mode & 0o777}
        if before['text'].split('\n', 1)[0] != marker:
            raise ValueError(f'{path}: not managed by agent-config (marker line missing), move it away first')
        if before['text'] == text:
            return None
    return (path, before, {'text': text, 'mode': before['mode'] if before else 0o644})


def _retired(pi_home: Path, shipped: set[str]) -> list[tuple[Path, dict[str, Any], None]]:
    """Return the removals of the managed extensions that are no longer shipped."""
    changes: list[tuple[Path, dict[str, Any], None]] = []
    for path in sorted((pi_home / 'extensions').glob('agent-config-*.ts')):
        if path.name in shipped or path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        if RETIRED_MARKER.match(text.split('\n', 1)[0]):
            changes.append((path, {'text': text, 'mode': path.stat().st_mode & 0o777}, None))
    return changes


def render(root: Path, *, runtime_root: Path | None = None) -> str:
    notice = (root / NOTICE).read_text(encoding='utf-8').strip()
    script = (runtime_root if runtime_root is not None else root.absolute()) / SCRIPT
    return TEMPLATE % {'marker': MARKER, 'script': json.dumps(str(script)), 'notice': json.dumps(notice)}


def prepare(pi_home: Path, root: Path = ROOT, table_roots: Iterable[Path] | None = None, local: dict[str, Any] | None = None, *, runtime_root: Path | None = None) -> list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]]:
    """Return (path, before, after) snapshots compatible with install-instructions.apply().

    root ships the hooks and the offer settings; table_roots (default: root) are the sources searched for the
    Handoff models table.
    """
    if not (root / SCRIPT).is_file():
        raise ValueError(f'Missing graphify freshness hook: {root / SCRIPT}')
    if not (root / NOTICE).is_file():
        raise ValueError(f'Missing graphify notice: {root / NOTICE}')
    changes = [
        _change(pi_home, NAME, MARKER, render(root, runtime_root=runtime_root)),
        _change(pi_home, HANDOFF_NAME, HANDOFF_MARKER, render_handoff(root, table_roots, local)),
        _change(pi_home, RELOAD_NAME, RELOAD_MARKER, render_reload(pi_home)),
        _change(pi_home, COMMAND_GUARD_NAME, COMMAND_GUARD_MARKER, render_command_guard()),
    ]
    shipped = {NAME, HANDOFF_NAME, RELOAD_NAME, COMMAND_GUARD_NAME}
    updates: list[tuple[Path, dict[str, Any] | None, dict[str, Any] | None]] = [change for change in changes if change]
    return updates + list(_retired(pi_home, shipped))


def profile_sources(state: Path) -> list[Path]:
    """Return the sources recorded in the active profile state, which together ship the Handoff models table."""
    hint = 'pass --source for each source of the installed instructions'
    if not state.is_file():
        raise ValueError(f'No active profile state at {state}; {hint}')
    try:
        data = json.loads(state.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'Unreadable active profile state: {state} ({error}); {hint}') from error
    sources = data.get('sources') if isinstance(data, dict) and data.get('version') == 1 else None
    if not isinstance(sources, dict) or not sources:
        raise ValueError(f'Invalid active profile state: {state}; {hint}')
    roots = [Path(path) for path in sources.values() if isinstance(path, str)]
    if len(roots) != len(sources) or not all(root.is_absolute() and root.is_dir() for root in roots):
        raise ValueError(f'Active profile state names a missing or relative source: {state}; {hint}')
    return [root.resolve() for root in roots]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pi-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.pi/agent')))
    parser.add_argument('--source', type=Path, action='append',
                        help='a source searched for the Handoff models table (repeatable; default: the sources '
                             'of the active profile state)')
    parser.add_argument('--profile-state', type=Path,
                        default=Path.home() / '.local/share/agent-config/active-sources.json',
                        help='active profile state read when no --source is given')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='write the managed extension')
    mode.add_argument('--check', action='store_true', help='exit nonzero if the managed extension is missing or stale')
    args = parser.parse_args()
    # Without --source, a checkout-only search would silently drop a table shipped by another profile source.
    table_roots = ([path.expanduser().resolve() for path in args.source] if args.source
                   else profile_sources(args.profile_state.expanduser()))
    # Without --source the installed profile is checked, so its local settings apply too.
    local = None if args.source else _load('local_settings', 'local_settings.py').read(
        args.profile_state.expanduser().parent / 'local-settings.json')
    instructions = _load('global_instructions', 'install-instructions.py')
    changes = prepare(args.pi_home.expanduser().resolve(), ROOT, table_roots, local,
                      runtime_root=instructions.installed_runtime_root(ROOT))
    if not changes:
        print('Up to date: Pi extensions are installed')
        return 0
    if args.apply:
        instructions.apply(changes)
        for path, _, after in changes:
            print(f'{"Removed" if after is None else "Updated"} {path}')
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
