#!/usr/bin/env bash
# Usage: scripts/lint.sh [static|unittest]. Without an argument both halves run (static also checks types
# with mypy). CI runs the unittest half as a routed job (BehindTheMusicTree/github-config#85) and the static
# half unconditionally.
set -euo pipefail
cd "$(dirname "$0")/.."
# A worktree venv (created by new-worktree) carries the dev dependencies; CI has none and uses the runner Python.
python=python3
[[ -x .venv/bin/python ]] && python=.venv/bin/python
mode="${1:-all}"
case "$mode" in
  all | static | unittest) ;;
  *) echo "usage: $0 [static|unittest]" >&2; exit 2 ;;
esac

if [[ "$mode" != unittest ]]; then
  "$python" scripts/validate.py
  "$python" scripts/render-workflows.py
  "$python" -m mypy --platform linux
  "$python" -m mypy --platform darwin
  for file in scripts/*.sh; do bash -n "$file"; done
  if command -v shellcheck >/dev/null 2>&1; then
    shellcheck --severity=warning scripts/*.sh
  else
    echo 'shellcheck unavailable; skipped' >&2
  fi
fi

if [[ "$mode" != static ]]; then
  "$python" -m unittest discover -s tests -v
fi
