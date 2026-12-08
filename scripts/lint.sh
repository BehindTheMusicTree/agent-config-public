#!/usr/bin/env bash
# Usage: scripts/lint.sh [static|unittest]. Without an argument both halves run. CI runs the unittest
# half as a routed job (BehindTheMusicTree/github-config#85) and the static half unconditionally.
set -euo pipefail
cd "$(dirname "$0")/.."
mode="${1:-all}"
case "$mode" in
  all | static | unittest) ;;
  *) echo "usage: $0 [static|unittest]" >&2; exit 2 ;;
esac

if [[ "$mode" != unittest ]]; then
  python3 scripts/validate.py
  python3 scripts/render-workflows.py
  for file in scripts/*.sh; do bash -n "$file"; done
  if command -v shellcheck >/dev/null 2>&1; then
    shellcheck --severity=warning scripts/*.sh
  else
    echo 'shellcheck unavailable; skipped' >&2
  fi
fi

if [[ "$mode" != static ]]; then
  python3 -m unittest discover -s tests -v
fi
