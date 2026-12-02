#!/usr/bin/env bash
# Removes a session worktree once it is done, without the session's help.
#
#   worktree-reaper.sh ensure <abs worktree path> [--interval <s>] [--max-days <n>]
#   worktree-reaper.sh run <marker dir>
#
# A session cannot remove the worktree it runs from: the agent, its MCP
# servers and hooks keep their cwd there. `ensure` (called by new-worktree and
# refresh-worktree) starts one detached runner per linked worktree and returns
# at once. The runner waits until no claude or codex process uses the
# worktree, then hands every safety check to
# `clean-repos.sh apply --only-path <worktree>`: merged branch, clean tree, no
# agent, no process churn. A kept worktree is retried every 10 min for 24 h,
# then hourly, until 14 days after `created`; then the runner gives up and
# leaves its marker for clean-repos to report. After a removal the worktree's
# own compose projects are downed (worktree-compose.sh).
#
# Marker: <git-common-dir>/agent-worktree-reaper/<key>/ with `path`, `main`,
# `branch`, `created` (epoch), `pid` + `lstart` of the runner, `log`, `bin/`
# (a copy of the scripts the runner uses, so a plugin update cannot pull them
# from under it), optional `interval` / `max-days` overrides and `gave-up`.
# The runner's argv never contains the worktree path: clean-repos would take
# it for a process of that worktree.
#
# ensure prints one line: reaper=started marker=<dir> |
# reaper=already-running marker=<dir> | reaper=disabled (AGENT_WORKTREE_REAPER=off,
# for test suites that create throwaway worktrees) | reaper=failed reason=<r>; exit 0.
set -uo pipefail

usage='usage: worktree-reaper.sh ensure <abs worktree path> [--interval <s>] [--max-days <n>] | run <marker dir>'
default_short_interval=600
default_long_interval=3600
short_phase_seconds=86400
default_max_days=14

handoff_key() { printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-' | tr -s '-'; }

canonical_dir() {
  local path="$1"
  while [[ "$path" == */ && "$path" != / ]]; do path="${path%/}"; done
  if [[ -d "$path" ]]; then (cd "$path" && pwd -P); else printf '%s\n' "$path"; fi
}

runner_alive() {
  local marker="$1" pid lstart
  pid="$(cat "$marker/pid" 2>/dev/null)" || return 1
  lstart="$(cat "$marker/lstart" 2>/dev/null)" || return 1
  [[ "$pid" =~ ^[1-9][0-9]*$ && -n "$lstart" ]] || return 1
  [[ "$(LC_ALL=C ps -o lstart= -p "$pid" 2>/dev/null)" == "$lstart" ]]
}

# Whether <path> (physical spelling) is a worktree of the repository. No
# `| grep -q`: it exits on the first match, the writer gets SIGPIPE and
# pipefail turns the match into a failure for every worktree but the last.
worktree_listed() {
  local main="$1" path="$2" line
  while IFS= read -r line; do
    [[ "$(canonical_dir "$line")" == "$path" ]] && return 0
  done < <(git -C "$main" worktree list --porcelain 2>/dev/null | sed -n 's/^worktree //p')
  return 1
}

ensure() {
  local path="" interval="" max_days="" common main rel key marker branch
  path="${1:-}"; shift || true
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --interval) interval="${2:-}"; shift 2 ;;
      --max-days) max_days="${2:-}"; shift 2 ;;
      *) echo "reaper=failed reason=unknown-option:$1"; return 0 ;;
    esac
  done
  [[ "${AGENT_WORKTREE_REAPER:-}" != off ]] || { echo "reaper=disabled"; return 0; }
  [[ "$path" == /* ]] || { echo "reaper=failed reason=path-not-absolute"; return 0; }
  [[ -z "$interval" || "$interval" =~ ^[1-9][0-9]*$ ]] || { echo "reaper=failed reason=invalid-interval"; return 0; }
  [[ -z "$max_days" || "$max_days" =~ ^[0-9]+$ ]] || { echo "reaper=failed reason=invalid-max-days"; return 0; }
  [[ -d "$path" ]] || { echo "reaper=failed reason=path-missing"; return 0; }
  path="$(canonical_dir "$path")"
  command -v python3 >/dev/null 2>&1 || { echo "reaper=failed reason=python3-unavailable"; return 0; }
  common="$(git -C "$path" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
    || { echo "reaper=failed reason=not-a-git-worktree"; return 0; }
  main="$(git -C "$path" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')"
  [[ -n "$main" ]] || { echo "reaper=failed reason=worktree-list-failed"; return 0; }
  main="$(canonical_dir "$main")"
  [[ "$path" != "$main" ]] || { echo "reaper=failed reason=main-checkout"; return 0; }
  worktree_listed "$main" "$path" || { echo "reaper=failed reason=not-a-linked-worktree"; return 0; }
  branch="$(git -C "$path" branch --show-current 2>/dev/null)"

  rel="$path"
  [[ "$path" == "$main/"* ]] && rel="${path#"$main/"}"
  key="$(handoff_key "$rel")"
  marker="$common/agent-worktree-reaper/$key"
  mkdir -p "$marker/bin" || { echo "reaper=failed reason=marker-write-failed"; return 0; }
  # Concurrent ensure calls for one worktree start a single runner; a lock
  # left by a killed ensure expires after a minute.
  if ! mkdir "$marker/.lock" 2>/dev/null; then
    if [[ -n "$(find "$marker/.lock" -maxdepth 0 -mmin +1 2>/dev/null)" ]]; then
      rmdir "$marker/.lock" 2>/dev/null
      mkdir "$marker/.lock" 2>/dev/null || { echo "reaper=failed reason=locked marker=$marker"; return 0; }
    else
      echo "reaper=failed reason=locked marker=$marker"
      return 0
    fi
  fi
  ensure_locked "$marker" "$path" "$main" "$branch" "$interval" "$max_days"
  rmdir "$marker/.lock" 2>/dev/null
  return 0
}

ensure_locked() {
  local marker="$1" path="$2" main="$3" branch="$4" interval="$5" max_days="$6" here f tmp pid
  printf '%s\n' "$path" > "$marker/path"
  printf '%s\n' "$main" > "$marker/main"
  # The deadline counts from the start of the current task: a reused worktree
  # (refresh-worktree) switches branch and starts over.
  if [[ ! -f "$marker/created" || "$(cat "$marker/branch" 2>/dev/null)" != "$branch" ]]; then
    date +%s > "$marker/created"
  fi
  printf '%s\n' "$branch" > "$marker/branch"
  if [[ -n "$interval" ]]; then printf '%s\n' "$interval" > "$marker/interval"; else rm -f "$marker/interval"; fi
  if [[ -n "$max_days" ]]; then printf '%s\n' "$max_days" > "$marker/max-days"; else rm -f "$marker/max-days"; fi

  if runner_alive "$marker"; then
    echo "reaper=already-running marker=$marker"
    return 0
  fi

  rm -f "$marker/gave-up"
  date +%s > "$marker/created"
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for f in worktree-reaper.sh clean-repos.sh worktree-compose.sh; do
    # A new inode: never rewrite a script a dead runner's shell may still hold.
    tmp="$marker/bin/.$f.$$"
    cp "$here/$f" "$tmp" && chmod 755 "$tmp" && mv -f "$tmp" "$marker/bin/$f" \
      || { rm -f "$tmp"; echo "reaper=failed reason=copy-failed:$f"; return 0; }
  done

  # New session and process group: the client may kill the group of the
  # command that called ensure. macOS has no setsid(1).
  (
    cd "$main" || exit 1
    exec python3 -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' \
      bash "$marker/bin/worktree-reaper.sh" run "$marker" </dev/null >>"$marker/log" 2>&1
  ) &
  pid=$!
  printf '%s\n' "$pid" > "$marker/pid"
  LC_ALL=C ps -o lstart= -p "$pid" > "$marker/lstart" 2>/dev/null
  if ! runner_alive "$marker"; then
    echo "reaper=failed reason=runner-did-not-start marker=$marker"
    return 0
  fi
  echo "reaper=started marker=$marker"
}

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

# Prints the pid:agent of a claude or codex process that uses the worktree
# (cwd inside it or path in argv, itself or through an ancestor) and returns 0;
# returns 2 when processes cannot be observed. Cheap: no fetch, no gh.
agent_in_worktree() {
  local path="$1" table cwds status=0
  command -v lsof >/dev/null 2>&1 || return 2
  table="$(LC_ALL=C ps -ww -axo pid=,ppid=,command= 2>/dev/null)" && [[ -n "$table" ]] || return 2
  cwds="$(lsof -a -d cwd -Fpn 2>/dev/null)" || status=$?
  (( status <= 1 )) && [[ -n "$cwds" ]] || return 2
  printf '%s\n' '@ps' "$table" '@cwd' "$cwds" | WT_PATH="$path" awk '
    function inside(d) { return d == path || index(d, path "/") == 1 }
    function mentions(line,    i, after) {
      while ((i = index(line, path)) > 0) {
        after = substr(line, i + length(path), 1)
        if (after == "" || index("/ \t\"'"'"'", after) > 0) return 1
        line = substr(line, i + 1)
      }
      return 0
    }
    function agent(cmd,    n, a, i, b) {
      n = split(cmd, a, /[ \t]+/)
      for (i = 1; i <= 2 && i <= n; i++) {
        b = a[i]; sub(/.*\//, "", b)
        if (b == "claude" || b == "codex") return b
      }
      return ""
    }
    BEGIN { path = ENVIRON["WT_PATH"] }
    $0 == "@ps" { phase = 1; next }
    $0 == "@cwd" { phase = 2; next }
    phase == 1 {
      pid = $1; parent[pid] = $2
      line = $0
      sub(/^[ \t]*[^ \t]+[ \t]+[^ \t]+[ \t]*/, "", line)
      command[pid] = line
      if (mentions(line)) hit[pid] = 1
      next
    }
    phase == 2 && /^p[0-9]+$/ { pid = substr($0, 2); next }
    phase == 2 && /^n\// { if (inside(substr($0, 2))) hit[pid] = 1; next }
    END {
      for (pid in hit) {
        hops = 0
        for (p = pid; p != "" && p != 0 && (p in parent) && hops++ < 1000; p = parent[p]) {
          a = agent(command[p])
          if (a != "") { print p ":" a; found = 1; exit }
        }
      }
      exit !found
    }'
}

run() {
  local marker="${1:-}" path main created now interval max_days reason output status agent sleeper=""
  [[ -d "$marker" ]] || { echo "$usage" >&2; return 2; }
  path="$(cat "$marker/path" 2>/dev/null)" && main="$(cat "$marker/main" 2>/dev/null)" \
    || { log "done reason=marker-incomplete"; return 1; }
  trap '' HUP
  trap 'log "stopped reason=signal"; [[ -n "$sleeper" ]] && kill "$sleeper" 2>/dev/null; exit 0' TERM INT
  log "start pid=$$ path=$path"
  reason=""
  while true; do
    if [[ ! -d "$main" ]]; then
      log "done reason=repo-gone"
      return 0
    fi
    if ! worktree_listed "$main" "$path"; then
      log "done reason=gone"
      rm -rf -- "$marker"
      return 0
    fi
    status=0
    agent="$(agent_in_worktree "$path")" || status=$?
    if (( status == 0 )); then
      reason="agent-session [$agent]"
    elif (( status == 2 )); then
      reason=processes-unobservable
    else
      status=0
      output="$("$marker/bin/clean-repos.sh" apply "$(dirname "$main")" --only-repo "$(basename "$main")" \
        --only-path "$path" --remove-caller-worktree 2>&1)" || status=$?
      printf '%s\n' "$output"
      if [[ $'\n'"$output"$'\n' == *" removed-worktree=$path"[$' \n']* ]]; then
        "$marker/bin/worktree-compose.sh" down "$path" 2>&1
        log "done reason=removed"
        rm -rf -- "$marker"
        return 0
      fi
      reason="$(grep -F -e "skip-worktree=$path " -e "keep-worktree=$path " <<<"$output" | head -1 | sed 's/.* reason=//; s/ .*//')"
      if [[ -z "$reason" ]]; then
        reason="$(grep -oE 'status=[a-z-]+' <<<"$output" | head -1)"
      fi
      [[ -n "$reason" ]] || { (( status )) && reason="clean-repos-exit-$status"; }
      [[ -n "$reason" ]] || reason=not-removable
    fi
    log "kept reason=$reason"

    now="$(date +%s)"
    created="$(cat "$marker/created" 2>/dev/null)"
    [[ "$created" =~ ^[0-9]+$ ]] || created="$now"
    max_days="$(cat "$marker/max-days" 2>/dev/null)" || max_days=""
    [[ "$max_days" =~ ^[0-9]+$ ]] || max_days="$default_max_days"
    if (( now - created >= max_days * 86400 )); then
      printf '%s\n' "$reason" > "$marker/gave-up"
      log "gave-up reason=$reason"
      return 0
    fi
    interval="$(cat "$marker/interval" 2>/dev/null)" || interval=""
    if [[ ! "$interval" =~ ^[1-9][0-9]*$ ]]; then
      interval="$default_long_interval"
      (( now - created < short_phase_seconds )) && interval="$default_short_interval"
    fi
    sleep "$interval" &
    sleeper=$!
    wait "$sleeper"
    sleeper=""
  done
}

# Bash reads a script as it runs: parse everything before acting.
main() {
  case "${1:-}" in
    ensure) shift; ensure "$@" ;;
    run) shift; run "$@" ;;
    *) echo "$usage" >&2; return 2 ;;
  esac
}
main "$@"
exit $?
