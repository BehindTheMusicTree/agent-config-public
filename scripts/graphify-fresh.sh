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

# The lock is a directory holding its owner's PID in "pid". The owner is alive while that PID is; a lock
# without a PID (a run killed before writing it, or made by an older script) is alive for 10 minutes.
# Only a canonical PID below 2**31 reaches kill: kill -0 0 and kill -0 -1 signal a process group or every process,
# so other values are judged by the lock's age, as the reclaim parser does.
lock_owner_alive() {
  case $2 in
    ''|0*|*[!0-9]*) ;;
    *) if [ "${#2}" -le 10 ] && [ "$2" -lt 2147483648 ]; then kill -0 "$2" 2>/dev/null; return; fi ;;
  esac
  [ -z "$(find "$1" -maxdepth 0 -mmin +10 2>/dev/null)" ]
}

# Runs graphify update in the current directory under the build guard. The process that takes the guard is
# graphify itself, so the guard stays held for the build's whole life, even if the shell that started it is killed.
run_build() {
  GRAPHIFY_NO_BACKUP=1 python3 - "$1" "${@:2}" <<'PY'
import fcntl, os, sys

guard, cmd = sys.argv[1], sys.argv[2:]
fd = os.open(guard, os.O_RDWR | os.O_CREAT, 0o644)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)  # another build holds the guard
os.set_inheritable(fd, True)
os.execvp(cmd[0], cmd)
PY
}

# Deletes a stale lock only while it still names the owner judged dead ($2: its PID, or "" for a lock without
# one), read once by the caller. Reclaimers serialize on a guard file that is never removed, and the lock is never
# renamed: a live owner's lock must stay in place, or a third process could enter while it is moved aside.
# Python does the checks because macOS has no flock CLI; the hook already requires python3.
lock_reclaim() {
  python3 - "$1" "$2" "$(dirname "$1")/.refresh.reclaim.guard" "$(dirname "$1")/.refresh.build.guard" <<'PY' 2>/dev/null || true
import fcntl, os, re, sys, time

lock, dead, guard, build = sys.argv[1:5]
try:
    fd = os.open(guard, os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(0)  # another reclaimer is working, or the guard is unavailable: leave the lock alone
pid_file = os.path.join(lock, 'pid')
try:
    # Compared as bytes, normalized as the shell's $(cat) reads it: NUL bytes dropped, trailing newlines stripped.
    with open(pid_file, 'rb') as f:
        current = f.read().replace(b'\x00', b'').rstrip(b'\n')
except FileNotFoundError:
    current = b''
except OSError:
    sys.exit(0)
if current != os.fsencode(dead):
    sys.exit(0)  # the lock changed hands since the caller judged its owner dead
pid = int(dead) if re.fullmatch('[1-9][0-9]{0,9}', dead) else 0
if 0 < pid < 2**31:  # a PID os.kill cannot take is malformed, judged by age
    try:
        os.kill(pid, 0)
        sys.exit(0)  # owner alive
    except ProcessLookupError:
        pass  # no such process: the owner is gone
    except OSError:
        sys.exit(0)  # e.g. EPERM: the process exists
else:
    try:
        if os.stat(lock).st_mtime > time.time() - 600:
            sys.exit(0)  # a lock without a live PID is trusted for 10 minutes
    except OSError:
        sys.exit(0)
# A build holding the guard is still writing into this lock's directory, even when its shell is gone.
build_fd = os.open(build, os.O_RDWR | os.O_CREAT, 0o644)
try:
    fcntl.flock(build_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(0)
try:
    os.unlink(pid_file)
except FileNotFoundError:
    pass
try:
    os.rmdir(lock)
except OSError:
    pass
PY
  return 0
}

# Writes the owner's PID into a lock this process just created, waiting up to $3 seconds for the guard. It runs
# under the reclaim guard, so a reclaimer cannot delete the lock between this write and the owner's check, and
# O_EXCL refuses a lock already naming an owner. Exit 1: the lock was removed or taken over meanwhile, so the
# caller must not build. Exit 2: the guard stayed busy; the lock is left PID-less and ages out like one whose
# acquirer died, since removing it here could delete a successor's lock.
lock_publish() {
  python3 - "$1" "$2" "$3" "$(dirname "$1")/.refresh.reclaim.guard" <<'PY'
import fcntl, os, sys, time

lock, pid, wait, guard = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
guard_fd = os.open(guard, os.O_RDWR | os.O_CREAT, 0o644)
deadline = time.monotonic() + wait
while True:
    try:
        fcntl.flock(guard_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic() >= deadline:
            sys.exit(2)
        time.sleep(0.05)
try:
    fd = os.open(os.path.join(lock, 'pid'), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
except OSError:
    sys.exit(1)
with os.fdopen(fd, 'w') as f:
    f.write(pid)
PY
}

# Returns 0 when the caller holds the lock; the caller then publishes its own PID with lock_publish.
lock_acquire() {
  local pid
  mkdir "$1" 2>/dev/null && return 0
  pid=$(cat "$1/pid" 2>/dev/null)
  lock_owner_alive "$1" "$pid" && return 1
  lock_reclaim "$1" "$pid"
  mkdir "$1" 2>/dev/null
}

# Whether the graph describes the checkout behind freshness key $2.
graph_fresh() {
  [ -f "$1/graph.json" ] && [ "$(cat "$1/.fresh-key" 2>/dev/null)" = "$2" ]
}

# Removes the lock only while it still names the caller, so a lock taken over by another owner survives.
lock_release() {
  [ "$(cat "$1/pid" 2>/dev/null)" = "$2" ] || return 0
  rm -f "$1/pid"
  rmdir "$1" 2>/dev/null || true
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

# Foreground rebuild for setup scripts. Waits up to GRAPHIFY_ENSURE_WAIT seconds for a live build,
# then exits with one graph_status line either way.
graph_ensure() {
  local top out key lock deadline
  top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || { echo graph_status=unavailable; return; }
  git -C "$top" check-ignore -q graphify-out/graph.json || { echo graph_status=disabled; return; }
  command -v graphify >/dev/null 2>&1 || { echo graph_status=unavailable; return; }
  command -v python3 >/dev/null 2>&1 || { echo graph_status=unavailable; return; }
  out="$top/graphify-out"
  mkdir -p "$out"
  key=$(freshness_key "$top") || { echo graph_status=failed; return; }
  lock="$out/.refresh.lock"
  deadline=$(($(date +%s) + ${GRAPHIFY_ENSURE_WAIT:-300}))
  while :; do
    if graph_fresh "$out" "$key"; then
      echo graph_status=ready
      return
    fi
    lock_acquire "$lock" && break
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo graph_status=busy
      return
    fi
    sleep 1
  done
  # Single-quoted traps read globals, so no path is spliced into the trap command.
  _graphify_lock="$lock"
  _graphify_owner=$$
  trap 'lock_release "$_graphify_lock" "$_graphify_owner"; exit 1' INT TERM
  trap 'lock_release "$_graphify_lock" "$_graphify_owner"' EXIT
  lock_publish "$lock" "$$" $((deadline - $(date +%s))) || { echo graph_status=busy; return; }
  # The previous holder may have finished between the check and the acquisition: reuse its build.
  if graph_fresh "$out" "$key"; then
    echo graph_status=ready
    return
  fi
  rm -f "$out/.fresh-key"
  if (cd "$top" && run_build "$out/.refresh.build.guard" graphify update . >"$out/refresh.log" 2>&1) \
    && [ -f "$out/graph.json" ] && [ "$(freshness_key "$top")" = "$key" ]; then
    printf '%s' "$key" >"$out/.fresh-key"
    echo graph_status=ready
  else
    echo graph_status=failed
  fi
  lock_release "$lock" "$$"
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
  if { [ -n "$seed_from" ] || [ "$(cat "$out/.failed-key" 2>/dev/null)" != "$key" ]; } && lock_acquire "$lock"; then
    (
      trap '' HUP
      # The subshell's own PID: $BASHPID needs bash 4, and macOS /bin/bash is 3.2.
      owner=$(exec sh -c 'echo "$PPID"')
      lock_publish "$lock" "$owner" 30 || exit 0
      cd "$top" || exit 0
      if [ -n "$seed_from" ]; then
        for f in graph.json manifest.json GRAPH_REPORT.md .graphify_*; do
          [ -e "$seed_from/$f" ] && cp -R "$seed_from/$f" "$out/"
        done
        [ -d "$seed_from/cache" ] && cp -R "$seed_from/cache" "$out/"
      fi
      if run_build "$out/.refresh.build.guard" graphify update . >"$out/refresh.log" 2>&1; then
        printf '%s' "$key" >"$out/.fresh-key"
      else
        printf '%s' "$key" >"$out/.failed-key"
      fi
      lock_release "$lock" "$owner"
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
