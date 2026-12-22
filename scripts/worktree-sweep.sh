#!/usr/bin/env bash
# Removes finished agent worktrees; run periodically by the launchd job of
# manage-worktree-reaper.py.
#
#   worktree-sweep.sh --git-root <dir> --min-idle-minutes <n> [--log <file>]
#
# Every linked worktree under <repo>/.worktrees, <repo>/.claude/worktrees or
# <repo>/.codex/worktrees of the repositories directly under the git root goes
# to one `clean-repos.sh apply --only-path ...` call, which owns every safety
# check (merged, clean, no agent session, no process churn, not recently
# active). A .worktrees checkout without the new-worktree-setup.sh marker may be
# manual: it also needs a merged pull request matching its head. The compose projects of each removed worktree are then downed.
#
# Only actions, merged worktrees kept in use, skips and failures are printed, so a
# run with nothing to report is silent.
# --log names the file stdout is appended to; it is truncated above 1 MiB.
set -uo pipefail

usage='usage: worktree-sweep.sh --git-root <dir> --min-idle-minutes <n> [--log <file>]'
log_limit=1048576

fail_usage() { echo "$usage" >&2; exit 2; }

emit() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

canonical_dir() { (cd -P "$1" 2>/dev/null && pwd -P); }

truncate_log() {
  local size
  [[ -n "$log" && -f "$log" ]] || return 0
  size="$(wc -c < "$log")" || return 0
  (( size > log_limit )) || return 0
  : > "$log" && emit log-truncated
}

# Temporary migration from the per-worktree runners: stop the live ones and
# drop their markers. Remove in a later major release.
remove_legacy_reapers() {
  local repo common dir marker pid lstart
  for repo in "$git_root"/*/; do
    common="$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || continue
    dir="$common/agent-worktree-reaper"
    [[ -d "$dir" ]] || continue
    for marker in "$dir"/*/; do
      pid="$(cat "$marker/pid" 2>/dev/null)" || continue
      lstart="$(cat "$marker/lstart" 2>/dev/null)" || continue
      [[ "$pid" =~ ^[1-9][0-9]*$ && -n "$lstart" ]] || continue
      # The start time guards against a reused pid.
      [[ "$(LC_ALL=C ps -o lstart= -p "$pid" 2>/dev/null)" == "$lstart" ]] && kill -TERM "$pid" 2>/dev/null
    done
    rm -rf -- "$dir" && emit "legacy-reaper-removed=$dir"
  done
}

add_target() {
  local main="$1" path="$2" physical marker
  [[ -n "$path" && -d "$path" ]] || return 0
  physical="$(canonical_dir "$path")" || return 0
  case "$physical" in
    "$main/.claude/worktrees/"*|"$main/.codex/worktrees/"*) ;;
    # .worktrees is also a manual location: unmarked checkouts need a matching merged pull request.
    "$main/.worktrees/"*)
      # Each skip is logged: a silent skip looks identical to a reaper that never ran.
      gitdir="$(git -C "$physical" rev-parse --absolute-git-dir 2>/dev/null)" || gitdir=""
      if [[ -z "$gitdir" ]]; then
        emit "repo=$(basename "$main") skip-worktree=$path reason=managed-marker-unreadable"; return 0
      fi
      marker="$gitdir/agent-config-managed"
      if [[ ! -e "$marker" && ! -L "$marker" ]]; then
        unmarked+=("$path")
      elif [[ ! -f "$marker" || -L "$marker" || "$(cat "$marker" 2>/dev/null)" != v1 ]]; then
        emit "repo=$(basename "$main") skip-worktree=$path reason=managed-marker-invalid"; return 0
      fi
      ;;
    *) return 0 ;;
  esac
  targets+=("$path")
}

collect_targets() {
  local repo listing line main path eligible prunable
  for repo in "$git_root"/*/; do
    [[ -d "$repo/.git" ]] || continue
    if ! listing="$(git -C "$repo" worktree list --porcelain 2>&1)"; then
      emit "repo=$(basename "$repo") status=worktree-list-failed"
      continue
    fi
    main="" path="" eligible=false prunable=false
    # The trailing blank line closes the last entry.
    while IFS= read -r line; do
      case "$line" in
        "worktree "*) path="${line#worktree }" ;;
        "branch refs/heads/"*|detached) eligible=true ;;
        prunable*) prunable=true ;;
        "")
          [[ -n "$path" ]] || continue
          if [[ -z "$main" ]]; then
            main="$(canonical_dir "$path")" || break
          elif $eligible && ! $prunable; then
            add_target "$main" "$path"
          fi
          path="" eligible=false prunable=false
          ;;
      esac
    done <<< "$listing"$'\n'
  done
}

sweep() {
  local here output status=0 line path compose
  local -a only=()
  # Resolved once: the release link may move during the run.
  here="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  truncate_log
  remove_legacy_reapers
  targets=() unmarked=()
  collect_targets
  (( ${#targets[@]} )) || return 0
  for path in "${targets[@]}"; do only+=(--only-path "$path"); done
  for path in ${unmarked[@]+"${unmarked[@]}"}; do only+=(--require-merged-pr "$path"); done
  output="$("$here/clean-repos.sh" apply "$git_root" --min-idle-minutes "$min_idle_minutes" "${only[@]}" 2>&1)" || status=$?
  while IFS= read -r line; do
    if (( status )); then
      emit "$line"
    elif [[ "$line" =~ ^repo=.*keep-worktree=.*\ reason=(agent-session|recent|process-churn|caller-worktree|equivalent-not-enabled|managed-marker-missing) ]] ||
         [[ "$line" =~ ^repo=.*(removed-worktree=|deleted-local=|deleted-remote=|deleted-handoff|skip-worktree=|skip-local=|skip-remote=|status=) ]]; then
      emit "$line"
    fi
  done <<< "$output"
  (( status )) && emit "clean-repos-exit=$status"
  for path in "${targets[@]}"; do
    [[ $'\n'"$output"$'\n' == *" removed-worktree=$path"[$' \n']* ]] || continue
    compose="$("$here/worktree-compose.sh" down "$path" 2>&1)"
    while IFS= read -r line; do
      [[ -z "$line" ]] || emit "$line"
    done <<< "$compose"
  done
  return "$status"
}

# Bash reads a script as it runs: parse everything before acting.
main() {
  git_root="" min_idle_minutes="" log=""
  while [[ $# -gt 0 ]]; do
    [[ $# -ge 2 && -n "$2" ]] || fail_usage
    case "$1" in
      --git-root) git_root="$2" ;;
      --min-idle-minutes) min_idle_minutes="$2" ;;
      --log) log="$2" ;;
      *) fail_usage ;;
    esac
    shift 2
  done
  [[ -d "$git_root" && "$min_idle_minutes" =~ ^[0-9]+$ ]] || fail_usage
  sweep
}
main "$@"
exit $?
