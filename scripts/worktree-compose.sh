#!/usr/bin/env bash
# Downs the docker compose projects of one removed worktree.
#
#   worktree-compose.sh down <absolute worktree path>
#
# Only projects started from inside that worktree and named after it are
# downed (with their volumes): machine-wide stacks (e.g. a shared S3) can be
# started from a worktree and are reported as skipped=shared. No prune, no
# docker-unstick: those belong to clean-repos (docker-cleanup.sh).
#
# Output: compose-project=<p> downed | compose-project=<p> skipped=shared |
# compose-project=<p> down-failed | docker=skipped reason=<r>. Exit 0 unless
# the arguments are invalid.
set -uo pipefail

usage='usage: worktree-compose.sh down <absolute worktree path>'
[[ "${1:-}" == down ]] || { echo "$usage" >&2; exit 2; }
path="${2:-}"
[[ "$path" == /* ]] || { echo "$usage" >&2; exit 2; }
while [[ "$path" == */ && "$path" != / ]]; do path="${path%/}"; done

command -v docker >/dev/null 2>&1 || { echo "docker=skipped reason=docker-unavailable"; exit 0; }

# macOS has no `timeout` and docker (Go) ignores SIGALRM: background it, SIGKILL on deadline.
deadline() {
  local secs=$1; shift
  "$@" & local pid=$!
  for ((i = 0; i < secs; i++)); do kill -0 "$pid" 2>/dev/null || { wait "$pid"; return; }; sleep 1; done
  kill -9 "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; return 124
}

deadline 15 docker info >/dev/null 2>&1 || { echo "docker=skipped reason=docker-unresponsive"; exit 0; }

ps_out="$(mktemp)" || exit 1
trap 'rm -f "$ps_out"' EXIT
deadline 30 docker ps -a --format '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}' > "$ps_out" \
  || { echo "docker=skipped reason=docker-unresponsive"; exit 0; }

# Compose lowercases the directory name it derives a project name from.
slug="$(basename "$path" | tr '[:upper:]' '[:lower:]')"
seen=$'\n'
while IFS=$'\t' read -r proj dir; do
  [[ -n "$proj" && "$seen" != *$'\n'"$proj"$'\n'* ]] || continue
  [[ "$dir" == "$path" || "$dir" == "$path/"* ]] || continue
  seen+="$proj"$'\n'
  if [[ "$(tr '[:upper:]' '[:lower:]' <<<"$proj")" != *"$slug"* ]]; then
    echo "compose-project=$proj skipped=shared"
    continue
  fi
  if docker compose -p "$proj" down -v --remove-orphans >/dev/null 2>&1; then
    echo "compose-project=$proj downed"
  else
    echo "compose-project=$proj down-failed"
  fi
done < <(sort -u "$ps_out")
exit 0
