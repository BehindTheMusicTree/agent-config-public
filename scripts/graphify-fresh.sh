#!/usr/bin/env bash
# PreToolUse hook: keep graphify graphs fresh at read time. Never blocks, always exits 0.
# Usage: graphify-fresh.sh [--client claude|codex|pi]. The codex and pi clients only seed and refresh
# the graph, in silence: Codex Desktop rejects additionalContext on PreToolUse, and the Pi extension
# tells its sessions about the graph itself. The claude client also tells each session once how to use
# the graph, with the advice in graphify-notice.txt, which the Pi extension embeds too. It does not delegate to
# `graphify hook-guard`, whose per-call nudge is ignored after the first few calls and contradicts
# the refresh notice while the agent edits.
set -u
trap 'exit 0' ERR

# Fingerprint of the checkout the graph must describe: HEAD, tracked edits and untracked files.
freshness_key() {
  local top=$1 head_sha diff_sum untracked_sum
  head_sha=$(git -C "$top" rev-parse HEAD) || return 1
  diff_sum=$(git -C "$top" diff HEAD --no-ext-diff -- . ':!graphify-out' | shasum -a 256 | cut -d' ' -f1)
  untracked_sum=$(cd "$top" && git ls-files -o --exclude-standard | { grep -v '^graphify-out/' || true; } | tr '\n' '\0' | { xargs -0 shasum -a 256 2>/dev/null || true; } | shasum -a 256 | cut -d' ' -f1)
  printf '%s:%s' "$head_sha" "$(printf '%s%s' "$diff_sum" "$untracked_sum" | shasum -a 256 | cut -d' ' -f1)"
}

# Read-only status for callers that must not announce a stale graph. Prints one graph_status=... line.
graph_check() {
  local top out
  top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || { echo graph_status=unavailable; return; }
  git -C "$top" check-ignore -q graphify-out/graph.json || { echo graph_status=disabled; return; }
  command -v graphify >/dev/null 2>&1 || { echo graph_status=unavailable; return; }
  out="$top/graphify-out"
  key=$(freshness_key "$top") && [ -n "$key" ] || { echo graph_status=stale; return; }
  if [ -f "$out/graph.json" ] && [ "$(cat "$out/.fresh-key" 2>/dev/null)" = "$key" ]; then
    echo graph_status=ready
  else
    echo graph_status=stale
  fi
}

# Foreground rebuild for setup scripts: one attempt, exits with a graph_status line either way.
graph_ensure() {
  local top out key lock
  top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || { echo graph_status=unavailable; return; }
  git -C "$top" check-ignore -q graphify-out/graph.json || { echo graph_status=disabled; return; }
  command -v graphify >/dev/null 2>&1 || { echo graph_status=unavailable; return; }
  out="$top/graphify-out"
  mkdir -p "$out"
  key=$(freshness_key "$top") || { echo graph_status=failed; return; }
  if [ -f "$out/graph.json" ] && [ "$(cat "$out/.fresh-key" 2>/dev/null)" = "$key" ]; then
    echo graph_status=ready
    return
  fi
  lock="$out/.refresh.lock"
  # A lock left by a killed run is reclaimed after the hook's 10-minute rule; a live one reports busy.
  if [ -d "$lock" ] && [ -n "$(find "$lock" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
    rmdir "$lock" 2>/dev/null || true
  fi
  mkdir "$lock" 2>/dev/null || { echo graph_status=busy; return; }
  # A single-quoted trap reads a global, so no path is spliced into the trap command.
  _graphify_lock="$lock"
  trap 'rmdir "$_graphify_lock" 2>/dev/null; exit 1' INT TERM
  trap 'rmdir "$_graphify_lock" 2>/dev/null' EXIT
  rm -f "$out/.fresh-key"
  if (cd "$top" && GRAPHIFY_NO_BACKUP=1 graphify update . >"$out/refresh.log" 2>&1) \
    && [ -f "$out/graph.json" ] && [ "$(freshness_key "$top")" = "$key" ]; then
    printf '%s' "$key" >"$out/.fresh-key"
    echo graph_status=ready
  else
    echo graph_status=failed
  fi
  rmdir "$lock" 2>/dev/null || true
}

case "${1:-}" in
  --check) graph_check "${2:?usage: --check <path>}"; exit 0 ;;
  --ensure) graph_ensure "${2:?usage: --ensure <path>}"; exit 0 ;;
esac

client=claude
if [ $# -gt 0 ]; then
  [ "$1" = "--client" ] || exit 0
  client=${2:-}
fi
case "$client" in
  claude|codex|pi) ;;
  *) exit 0 ;;
esac

input=$(cat)
command -v graphify >/dev/null 2>&1 || exit 0
command -v python3 >/dev/null 2>&1 || exit 0

parsed=$(printf '%s' "$input" | python3 -c '
import json, os, sys
d = json.load(sys.stdin)
cwd = d.get("cwd") or ""
tool = d.get("tool_name") or ""
ti = d.get("tool_input") or {}
# Read/Grep/Glob name their target in structured fields; Bash commands are not parsed.
p = ti.get("file_path") if tool == "Read" else ti.get("path") if tool in ("Grep", "Glob") else None
target = cwd
if isinstance(p, str) and p:
    p = p if os.path.isabs(p) else os.path.join(cwd, p)
    target = p if os.path.isdir(p) else os.path.dirname(p)
    while target and not os.path.isdir(target) and os.path.dirname(target) != target:
        target = os.path.dirname(target)
print(cwd)
print(tool)
print(d.get("session_id") or "")
print(target)
' 2>/dev/null) || exit 0
cwd=$(printf '%s\n' "$parsed" | sed -n 1p)
tool=$(printf '%s\n' "$parsed" | sed -n 2p)
session=$(printf '%s\n' "$parsed" | sed -n 3p)
target=$(printf '%s\n' "$parsed" | sed -n 4p)
[ -n "$cwd" ] || exit 0

case "$tool" in
  Bash|Grep|Read|Glob) ;;
  *) exit 0 ;;
esac

top=$(git -C "$target" rev-parse --show-toplevel 2>/dev/null) || exit 0
main=$(git -C "$top" worktree list --porcelain | sed -n 's/^worktree //p' | sed -n 1p)
# Opt-in: only repos that gitignore graphify-out/ (versioned signal; a graph is built if absent).
git -C "$top" check-ignore -q graphify-out/graph.json || exit 0

out="$top/graphify-out"
seed_from=
if [ "$top" != "$main" ] && [ ! -d "$out" ] && [ -f "$main/graphify-out/graph.json" ]; then
  seed_from="$main/graphify-out"
fi
mkdir -p "$out"

key=$(freshness_key "$top") || exit 0
# Snapshot before a refresh starts, so the notice below reflects the graph the session will read.
fresh=0
has_graph=0
[ -f "$out/graph.json" ] && has_graph=1
[ "$has_graph" = 1 ] && [ "$(cat "$out/.fresh-key" 2>/dev/null)" = "$key" ] && fresh=1

if [ -n "$seed_from" ] || [ "$(cat "$out/.fresh-key" 2>/dev/null)" != "$key" ]; then
  lock="$out/.refresh.lock"
  if [ -d "$lock" ] && [ -n "$(find "$lock" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
    rmdir "$lock" 2>/dev/null || true
  fi
  if { [ -n "$seed_from" ] || [ "$(cat "$out/.failed-key" 2>/dev/null)" != "$key" ]; } && mkdir "$lock" 2>/dev/null; then
    (
      trap '' HUP
      cd "$top" || exit 0
      if [ -n "$seed_from" ]; then
        for f in graph.json manifest.json GRAPH_REPORT.md .graphify_*; do
          [ -e "$seed_from/$f" ] && cp -R "$seed_from/$f" "$out/"
        done
        [ -d "$seed_from/cache" ] && cp -R "$seed_from/cache" "$out/"
      fi
      if GRAPHIFY_NO_BACKUP=1 graphify update . >"$out/refresh.log" 2>&1; then
        printf '%s' "$key" >"$out/.fresh-key"
      else
        printf '%s' "$key" >"$out/.failed-key"
      fi
      rmdir "$lock" 2>/dev/null || true
    ) </dev/null >/dev/null 2>&1 &
    disown 2>/dev/null || true
  fi
fi

[ "$client" = claude ] || exit 0
[ -n "$session" ] || exit 0

# One notice per session and graph state: a session that starts during the first build is told
# again once the graph exists.
# A stale graph stays silent: the refresh it triggers announces nothing, and the session keeps the earlier note.
if [ "$fresh" = 1 ]; then
  state=ready
elif [ "$has_graph" = 0 ]; then
  state=building
else
  exit 0
fi
marker="$session:$state"
[ "$(cat "$out/.notified-session" 2>/dev/null)" = "$marker" ] && exit 0
printf '%s' "$marker" >"$out/.notified-session"

if [ "$state" = building ]; then
  msg="The repository at $top has its graphify graph built for the first time (or seeded from the main checkout) in the background; use rg/Read for now."
else
  notice=$(cat "$(cd "$(dirname "$0")" && pwd)/graphify-notice.txt")
  msg="The repository at $top has a graphify knowledge graph in graphify-out/, refreshed in the background after edits; run graphify with the repository root as the working directory, not graphify-out/. $notice This note is shown once per session."
fi
MSG="$msg" python3 -c '
import json, os
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": os.environ["MSG"]}}), end="")
'
exit 0
