#!/usr/bin/env bash
# Machine-wide docker cleanup run by the clean-repos skill after its apply.
#
#   docker-cleanup.sh
#
# Runs docker-unstick (when installed) if docker does not answer, prunes
# stopped containers, dangling images and unused networks, and reports compose
# projects whose working directory is gone. Those are never downed here: their
# volumes would go with them, so the user decides.
#
# Output: docker=skipped reason=<r> | docker-unstick=<last line> |
# orphan-compose-project=<p> dir=<working dir> | pruned-<kind>=<docker summary>.
set -uo pipefail

command -v docker >/dev/null 2>&1 || { echo "docker=skipped reason=docker-unavailable"; exit 0; }

# macOS has no `timeout` and docker (Go) ignores SIGALRM: background it, SIGKILL on deadline.
deadline() {
  local secs=$1; shift
  "$@" & local pid=$!
  for ((i = 0; i < secs; i++)); do kill -0 "$pid" 2>/dev/null || { wait "$pid"; return; }; sleep 1; done
  kill -9 "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; return 124
}

if ! deadline 15 docker info >/dev/null 2>&1; then
  if command -v docker-unstick >/dev/null 2>&1; then
    echo "docker-unstick=$(docker-unstick 2>&1 | tail -1)"
  fi
  deadline 15 docker info >/dev/null 2>&1 || { echo "docker=skipped reason=docker-unresponsive"; exit 0; }
fi

ps_out="$(mktemp)" || exit 1
trap 'rm -f "$ps_out"' EXIT
deadline 30 docker ps -a --format '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}' > "$ps_out" \
  || { echo "docker=skipped reason=docker-unresponsive"; exit 0; }
while IFS=$'\t' read -r proj dir; do
  [[ -n "$proj" && -n "$dir" && ! -d "$dir" ]] || continue
  echo "orphan-compose-project=$proj dir=$dir"
done < <(sort -u "$ps_out")

echo "pruned-containers=$(docker container prune -f 2>&1 | tail -1)"
echo "pruned-images=$(docker image prune -f 2>&1 | tail -1)"
echo "pruned-networks=$(docker network prune -f 2>&1 | tail -1)"
