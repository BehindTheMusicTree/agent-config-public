#!/usr/bin/env bash
# Move plans and handoff recaps into the agent store
# ~/.local/share/agent-config/repos/<id>/ (<id> as in clean-repos.sh), from
# two legacy places: <worktree>/.agent-plans/ (to agent-plans/<repo>-<branch>/,
# keys as in clean-repos.sh) and <git-common-dir>/{agent-plans,agent-handoff-*.md}.
# Dry run by default; --apply moves files. Existing destination files are never
# overwritten (the source is kept and reported). Commits nothing.
set -euo pipefail

apply=false
if [[ "${1:-}" == "--apply" ]]; then apply=true; shift; fi
root="${1:-}"
[[ $# -eq 1 && -d "$root" ]] || { echo "usage: migrate-plans.sh [--apply] <root>" >&2; exit 2; }

key() { printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-' | tr -s '-'; }

store_of() { printf '%s/.local/share/agent-config/repos/%s' "$HOME" "$(printf '%s' "$1" | git hash-object --stdin | cut -c1-12)"; }

moved=0 kept=0 dirs=0
while IFS= read -r -d '' plans; do
  wt="${plans%/.agent-plans}"
  common="$(git -C "$wt" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
    || { echo "skip $plans: not in a git worktree" >&2; continue; }
  repo="$(basename "$(dirname "$common")")"
  branch="$(git -C "$wt" symbolic-ref --quiet --short HEAD 2>/dev/null)" \
    || branch="detached-$(git -C "$wt" rev-parse --short HEAD)" \
      || { echo "skip $plans: no commit" >&2; continue; }
  dest="$(store_of "$common")/agent-plans/$(key "$repo")-$(key "$branch")"
  dirs=$((dirs + 1))
  leftover=false
  while IFS= read -r -d '' src; do
    rel="${src#"$plans"/}"
    [[ "$rel" == ".gitignore" ]] && continue
    if [[ -e "$dest/$rel" ]]; then
      echo "keep   $src (exists: $dest/$rel)"; kept=$((kept + 1)); leftover=true; continue
    fi
    echo "move   $src -> $dest/$rel"
    if $apply; then
      mkdir -p "$(dirname "$dest/$rel")"
      mv "$src" "$dest/$rel"
    fi
    moved=$((moved + 1))
  done < <(find "$plans" -type f -print0 | sort -z)
  if $apply && ! $leftover; then
    rm -f "$plans/.gitignore"
    find "$plans" -depth -type d -empty -delete
  fi
done < <(find "$root" -maxdepth 6 -type d -name .agent-plans -not -path '*/node_modules/*' -print0 | sort -z)

# Legacy store inside .git: plans and recaps keep their relative paths.
while IFS= read -r -d '' gitdir; do
  common="$(git -C "$(dirname "$gitdir")" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || continue
  [[ "$common" == "$(cd "$gitdir" && pwd -P)" ]] || continue
  store="$(store_of "$common")"
  found=false
  while IFS= read -r -d '' src; do
    rel="${src#"$common"/}"
    found=true
    if [[ -e "$store/$rel" ]]; then
      echo "keep   $src (exists: $store/$rel)"; kept=$((kept + 1)); continue
    fi
    echo "move   $src -> $store/$rel"
    if $apply; then
      mkdir -p "$(dirname "$store/$rel")"
      mv "$src" "$store/$rel"
    fi
    moved=$((moved + 1))
  done < <({ find "$common/agent-plans" -type f -print0 2>/dev/null
             find "$common" -maxdepth 1 -type f -name 'agent-handoff-*.md' -print0 2>/dev/null; } | sort -z)
  $found && dirs=$((dirs + 1))
  if $apply && [[ -d "$common/agent-plans" ]]; then
    find "$common/agent-plans" -depth -type d -empty -delete 2>/dev/null || true
  fi
done < <(find "$root" -maxdepth 6 -type d -name .git -not -path '*/node_modules/*' -print0 | sort -z)

mode=dry-run; $apply && mode=apply
echo "migrate-plans mode=$mode dirs=$dirs moved=$moved kept=$kept"
