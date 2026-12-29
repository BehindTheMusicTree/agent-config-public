#!/usr/bin/env bash
# Helper for the refresh-worktree command. Two subcommands:
#
#   refresh-worktree-precheck.sh precheck
#     Runs the non-destructive steps of a worktree refresh in order: detect
#     flow/trunk, stop this worktree's dev server(s), verify the current
#     branch, verify a clean tree, verify it's fully merged into trunk, then
#     fast-forward trunk. Stops at the first step that needs a human call and
#     reports why. Never deletes a branch, never touches uncommitted changes.
#     Prints key=value lines; final line is always `status=ok` or
#     `status=blocked reason=<reason>`.
#
#   refresh-worktree-precheck.sh check-port <port>
#     Reports whether a TCP port is free, held by a process in this worktree,
#     or held by something else. Prints key=value lines.
#
#   refresh-worktree-precheck.sh check-env-var <VARNAME> <project-dir>
#     Reports whether <project-dir>/.env already defines VARNAME. Use this
#     before prefixing an env var override (e.g. PORT=3001) onto a *combined*
#     multi-project command — dotenv doesn't override an already-set env var,
#     so a shell-level PORT=3001 leaks into every project the command launches,
#     silently hijacking any other project's own .env PORT instead of just the
#     one you meant to override. Prints `defines_<VARNAME>=true|false`.
#
# Run from inside the worktree to refresh.
set -uo pipefail

cmd="${1:?usage: refresh-worktree-precheck.sh <precheck|check-port> [args]}"
shift

# lsof escapes non-ASCII paths outside a UTF-8 locale, which would hide this worktree's servers.
process_locale=""
for candidate in C.UTF-8 en_US.UTF-8; do
  # An unknown locale silently falls back to C, so check the charmap it really gives.
  if [[ "$(LC_ALL="$candidate" locale charmap 2>/dev/null)" == UTF-8 ]]; then
    process_locale="$candidate"
    break
  fi
done

process_cwd() {
  LC_ALL="${process_locale:-C}" lsof -a -p "$1" -d cwd -Fn 2>/dev/null | grep '^n' | cut -c2-
}

# Start time tells a process apart from a later one reusing its PID; fixed locale and zone keep it comparable.
process_starts() {
  LC_ALL=C TZ=UTC0 ps "$@" 2>/dev/null
}

in_worktree() {
  local prefix
  # Match lsof's physical path; the appended slash also preserves trailing newlines.
  prefix="$(cd -P -- . && printf '%s/' "${PWD%/}")" || return 1
  # lsof's backslash and caret escapes can be indistinguishable from literal path bytes.
  [[ "$prefix" != *\\* && "$prefix" != *^* ]] || return 1
  [[ -n "$1" && ( "$1" == "${prefix%/}" || "$1" == "$prefix"* ) ]]
}

case "$cmd" in
  precheck)
    flow="" trunk=""
    detection="$("$(dirname "${BASH_SOURCE[0]}")/detect-branch-model.sh")" || { echo "status=blocked reason=branch-model-detection-failed"; exit 0; }
    while IFS='=' read -r key value; do
      case "$key" in
        flow) flow=$value ;;
        trunk) trunk=$value ;;
      esac
    done <<< "$detection"
    echo "flow=$flow"
    echo "trunk=$trunk"

    # Snapshot before listing, so a PID reused after the listing cannot match.
    snapshot="$(process_starts -axo pid=,lstart=)" && [[ -n "$snapshot" ]] \
      || { echo "status=blocked reason=process-table-unavailable"; exit 0; }

    killed=()
    while read -r pid; do
      [[ -z "$pid" ]] && continue
      cwd=$(process_cwd "$pid")
      if in_worktree "$cwd"; then
        listed=$(awk -v pid="$pid" '$1 == pid { $1 = ""; print }' <<< "$snapshot")
        current=$(process_starts -o lstart= -p "$pid" | awk '{ $1 = $1; print " " $0 }')
        # Read after the cwd; only the instant before kill stays unguarded (no process handle in bash).
        [[ -n "$listed" && "$listed" == "$current" ]] || continue
        kill "$pid" 2>/dev/null && killed+=("$pid")
      fi
    done < <(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $2}' | sort -u)
    if [[ ${#killed[@]} -gt 0 ]]; then
      echo "killed_pids=${killed[*]}"
    else
      echo "killed_pids=none"
    fi

    old_branch="$(git branch --show-current)"
    if [[ -z "$old_branch" ]]; then
      echo "status=blocked reason=detached-head"
      exit 0
    fi
    echo "old_branch=$old_branch"

    dirty="$(git status --short)"
    if [[ -n "$dirty" ]]; then
      echo "status=blocked reason=dirty-tree"
      echo "$dirty" | sed 's/^/dirty_file=/'
      exit 0
    fi

    if ! git fetch origin >/dev/null 2>&1; then
      echo "status=blocked reason=fetch-failed"
      exit 0
    fi

    if ! git diff --exit-code "origin/$trunk" HEAD >/dev/null 2>&1; then
      echo "status=blocked reason=not-merged"
      exit 0
    fi
    echo "merged=true"

    if ! git switch "$trunk" >/dev/null 2>&1; then
      echo "status=blocked reason=switch-trunk-failed"
      exit 0
    fi
    if ! git pull --ff-only origin "$trunk" >/dev/null 2>&1; then
      echo "status=blocked reason=trunk-diverged"
      exit 0
    fi
    base_sha=$(git rev-parse --verify --quiet "origin/$trunk^{commit}") || { echo "status=blocked reason=trunk-diverged"; exit 0; }
    if [ "$(git rev-parse HEAD)" != "$base_sha" ]; then
      echo "status=blocked reason=trunk-diverged"
      exit 0
    fi
    echo "trunk_updated=true"
    echo "base_sha=$base_sha"
    echo "status=ok"
    ;;

  check-port)
    port="${1:?usage: refresh-worktree-precheck.sh check-port <port>}"
    listener="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | awk 'NR==2{print $2}')"
    echo "port=$port"
    if [[ -z "$listener" ]]; then
      echo "status=free"
      exit 0
    fi
    cwd=$(process_cwd "$listener")
    if in_worktree "$cwd"; then
      echo "status=occupied-in-worktree"
    else
      echo "status=occupied-other"
    fi
    echo "cwd=$cwd"
    ;;

  check-env-var)
    varname="${1:?usage: refresh-worktree-precheck.sh check-env-var <VARNAME> <project-dir>}"
    projdir="${2:?usage: refresh-worktree-precheck.sh check-env-var <VARNAME> <project-dir>}"
    echo "var=$varname"
    echo "dir=$projdir"
    if [[ -f "$projdir/.env" ]] && grep -qE "^${varname}=" "$projdir/.env"; then
      echo "defines_${varname}=true"
    else
      echo "defines_${varname}=false"
    fi
    ;;

  *)
    echo "Unknown subcommand: $cmd" >&2
    exit 1
    ;;
esac
