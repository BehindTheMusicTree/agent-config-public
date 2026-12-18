#!/usr/bin/env bash
# Helper for the new-worktree command.
#
#   new-worktree-setup.sh <branch-name> [<base-ref>]
#
# Runs the deterministic steps of worktree creation in order: detect
# flow/trunk (unless <base-ref> is given), create the worktree+branch,
# copy gitignored env files, offset any PORT-style vars deterministically (and
# rewrite cross-file localhost:<port> references so they stay in sync), then
# install dependencies. Prints key=value lines; final line is always
# `status=ok` or `status=blocked reason=<reason>`.
#
# Run from any worktree of the repository.
set -uo pipefail

usage='usage: new-worktree-setup.sh <branch-name> [<base-ref>]'
branch="${1:?$usage}"
case "$branch" in -*) echo "status=blocked reason=unknown-option:$branch"; exit 0 ;; esac
# A pre-change call passed the client first; refuse it rather than reading the client as a branch.
if [[ "$branch" == codex || "$branch" == claude ]] && (( $# >= 2 )); then echo "status=blocked reason=legacy-client-argument"; exit 0; fi
(( $# <= 2 )) || { echo "status=blocked reason=too-many-arguments"; exit 0; }
base_ref="${2:-}"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1

repo_root="$(git worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')"
if [[ -z "$repo_root" ]]; then
  echo "status=blocked reason=not-a-git-repo"
  exit 0
fi
cd "$repo_root" || exit 1
echo "repo_root=$repo_root"

# Fetch before choosing the base: a stale remote-tracking ref must not become the task's starting point.
if git remote get-url origin >/dev/null 2>&1; then
  git fetch --quiet origin >/dev/null 2>&1 || { echo "status=blocked reason=fetch-failed"; exit 0; }
fi

# --- flow/trunk detection (mirrors refresh-worktree-precheck.sh) ---
if [[ -n "$base_ref" ]]; then
  trunk="$base_ref"
  flow="explicit"
else
  flow="" trunk=""
  detection="$("$script_dir/detect-branch-model.sh")" || { echo "status=blocked reason=branch-model-detection-failed"; exit 0; }
  while IFS='=' read -r key value; do
    case "$key" in
      flow) flow=$value ;;
      trunk) trunk=$value ;;
    esac
  done <<< "$detection"
fi
echo "flow=$flow"
echo "trunk=$trunk"

# --- worktree + branch ---
slug="$(echo "$branch" | tr '/' '-')"
wt_rel=".worktrees/$slug"
wt_abs="$repo_root/$wt_rel"

if [[ -L "$repo_root/.worktrees" ]]; then
  echo "status=blocked reason=worktrees-root-symlink"
  exit 0
fi

if ! git check-ignore -q "$wt_rel/"; then
  exclude="$(git rev-parse --path-format=absolute --git-common-dir)/info/exclude"
  printf '\n/.worktrees/\n' >> "$exclude" || { echo "status=blocked reason=exclude-write-failed"; exit 0; }
  git check-ignore -q "$wt_rel/" || { echo "status=blocked reason=worktree-not-ignored"; exit 0; }
fi

if [[ -e "$wt_abs" ]]; then
  echo "status=blocked reason=worktree-path-exists"
  exit 0
fi
if git show-ref --verify --quiet "refs/heads/$branch"; then
  echo "status=blocked reason=branch-exists"
  exit 0
fi

# The path and branch were verified absent above, so whatever is present after
# a failed step was created by this run and is removed here.
rollback_new_worktree() {
  local reason="$1"
  git worktree remove --force "$wt_abs" >/dev/null 2>&1
  git worktree prune >/dev/null 2>&1
  if git show-ref --verify --quiet "refs/heads/$branch"; then
    git branch -D "$branch" >/dev/null 2>&1
  fi
  if [[ -e "$wt_abs" ]] || git show-ref --verify --quiet "refs/heads/$branch" \
    || git worktree list --porcelain | grep -qxF "worktree $wt_abs"; then
    echo "status=blocked reason=$reason cleanup=manual worktree=$wt_abs branch=$branch"
  else
    echo "status=blocked reason=$reason"
  fi
  exit 0
}

base_for_add="$trunk"
if [[ "$flow" != "explicit" ]] && git rev-parse --verify --quiet "origin/$trunk^{commit}" >/dev/null; then
  base_for_add="origin/$trunk"
fi
base_sha=$(git rev-parse --verify --quiet "$base_for_add^{commit}") || { echo "status=blocked reason=base-ref-unresolved"; exit 0; }
if ! git worktree add -b "$branch" "$wt_rel" "$base_sha" >/dev/null 2>&1; then
  rollback_new_worktree worktree-add-failed
fi
# The marker lives in the checkout's private Git directory, so Git removes it with the checkout.
if ! marker_dir="$(git -C "$wt_abs" rev-parse --absolute-git-dir 2>/dev/null)" || ! printf 'v1\n' > "$marker_dir/agent-config-managed"; then
  rollback_new_worktree managed-marker-failed
fi
echo "worktree_path=$wt_abs"
echo "branch=$branch"
echo "base_ref=$base_for_add"
echo "base_sha=$base_sha"

# A repository-level core.excludesFile can override the managed global file.
if ! git -C "$wt_abs" check-ignore -q .agent-tmp/probe; then
  exclude="$(git rev-parse --path-format=absolute --git-common-dir)/info/exclude"
  printf '\n.agent-tmp/\n' >> "$exclude" || rollback_new_worktree ".agent-tmp-exclude-write-failed"
  git -C "$wt_abs" check-ignore -q .agent-tmp/probe || rollback_new_worktree ".agent-tmp-not-ignored"
fi

# --- discover + copy gitignored env files ---
mapfile -t env_files < <(git -C "$repo_root" status --ignored --porcelain=v1 | awk '/^!!/{print $2}' | grep -E '(^|/)\.env(\.[A-Za-z0-9._-]+)?$')
echo "env_files_copied=${#env_files[@]}"

declare -A old_to_new_port=()
copied_abs_paths=()
port_target_paths=()

for rel in "${env_files[@]}"; do
  src="$repo_root/$rel"
  dst="$wt_abs/$rel"
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  copied_abs_paths+=("$dst")
  # .example/.sample files are stable templates, not live config — never
  # offset their ports or rewrite cross-refs, or they stop being a reliable
  # "what's the repo's default port" reference for every worktree.
  case "$(basename "$dst")" in
    *.example|*.sample) ;;
    *) port_target_paths+=("$dst") ;;
  esac
done

if [[ ${#port_target_paths[@]} -eq 0 ]]; then
  echo "port_vars=none"
else
  # --- port offset ---
  offset=$(( $(echo -n "$branch" | cksum | cut -d' ' -f1) % 1000 ))
  echo "port_offset=$offset"

  any_port=false
  for dst in "${port_target_paths[@]}"; do
    while IFS='=' read -r key val; do
      [[ -z "$key" ]] && continue
      new_val=$(( val + offset ))
      old_to_new_port["$val"]="$new_val"
      any_port=true
      echo "port_var=$dst:$key:$val->$new_val"
    done < <(grep -E '^[A-Za-z_]*PORT=[0-9]+$' "$dst" 2>/dev/null | grep -vE '^[A-Za-z_]*_REMOTE_PORT=')

    OFFSET="$offset" perl -i -pe 's/^([A-Za-z_]*PORT)=(\d+)$/(substr($1, -11) eq "_REMOTE_PORT") ? "$1=$2" : $1 . "=" . ($2 + $ENV{OFFSET})/e' "$dst"
  done
  $any_port || echo "port_vars=none"

  # --- cross-file reference rewrite ---
  if [[ ${#old_to_new_port[@]} -gt 0 ]]; then
    for dst in "${port_target_paths[@]}"; do
      for old_port in "${!old_to_new_port[@]}"; do
        new_port="${old_to_new_port[$old_port]}"
        if grep -qE "localhost:${old_port}([^0-9]|$)" "$dst" 2>/dev/null; then
          while IFS= read -r var; do
            echo "cross_ref_rewritten=$dst:$var:$old_port->$new_port"
          done < <(grep -E "localhost:${old_port}([^0-9]|$)" "$dst" | cut -d= -f1)
          perl -i -pe "s/localhost:${old_port}(?!\\d)/localhost:${new_port}/g" "$dst"
        fi
      done
    done
  fi

  # --- stale external refs: localhost port that is dead and differs from .env.example (warn only) ---
  for dst in "${port_target_paths[@]}"; do
    example="$(dirname "$dst")/.env.example"
    [[ -f "$example" ]] || continue
    while IFS='=' read -r key val; do
      port=$(grep -oE 'localhost:[0-9]+' <<<"$val" | head -n1 | cut -d: -f2)
      [[ -z "$port" || " ${old_to_new_port[*]:-} " == *" $port "* ]] && continue
      example_val=$(grep -E "^${key}=" "$example" | head -n1 | cut -d= -f2-)
      [[ -z "$example_val" || "$example_val" == "$val" ]] && continue
      (exec 3<>"/dev/tcp/localhost/$port") 2>/dev/null && continue
      echo "stale_ref=${dst}:${key}:localhost:${port} not listening; .env.example has $example_val"
    done < <(grep -E '^[A-Za-z0-9_]+=.*localhost:[0-9]+' "$dst")
  done
fi

# --- install dependencies ---
cd "$wt_abs" || exit 1
install_tool="none"
install_status="skipped"
install_log="$(cd "$(git rev-parse --git-dir)" && pwd)/install.log"
: >"$install_log"
if [[ -f pnpm-lock.yaml ]]; then
  install_tool="pnpm"; pnpm install >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f yarn.lock ]]; then
  install_tool="yarn"; yarn install >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f package-lock.json ]]; then
  install_tool="npm"; npm install >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f bun.lock || -f bun.lockb ]]; then
  install_tool="bun"; bun install >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f uv.lock ]]; then
  install_tool="uv"; uv sync >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f poetry.lock ]]; then
  install_tool="poetry"; poetry install >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f Pipfile.lock ]]; then
  install_tool="pipenv"; pipenv install >>"$install_log" 2>&1 && install_status="ok" || install_status="fail"
elif [[ -f pyproject.toml || -f requirements-dev.txt || -f requirements.txt ]]; then
  install_tool="venv"
  install_status="fail"
  if command -v uv >/dev/null 2>&1; then
    uv venv --seed .venv >>"$install_log" 2>&1 && venv_ready=true || venv_ready=false
  else
    venv_python=python3
    if [[ -f .python-version ]]; then
      venv_python="python$(tr -d '[:space:]' < .python-version)"
    fi
    if ! command -v "$venv_python" >/dev/null 2>&1; then
      echo "Required Python interpreter not found: $venv_python" >>"$install_log"
      venv_ready=false
    else
      "$venv_python" -m venv .venv >>"$install_log" 2>&1 && venv_ready=true || venv_ready=false
    fi
  fi
  if [[ "$venv_ready" == true ]]; then
    install_python=$(.venv/bin/python --version 2>>"$install_log") || install_python="unknown"
    echo "install_python=$install_python"
    if [[ ! -f pyproject.toml ]]; then
      requirements=()
      for file in requirements.txt requirements-dev.txt; do
        [[ -f "$file" ]] && requirements+=(-r "$file")
      done
      .venv/bin/python -m pip install "${requirements[@]}" >>"$install_log" 2>&1 && install_status="ok"
    elif awk '/^[[:space:]]*\[/{section = ($0 ~ /^[[:space:]]*\[[[:space:]]*["\047]?project["\047]?[[:space:]]*\.[[:space:]]*["\047]?optional-dependencies["\047]?[[:space:]]*\][[:space:]]*(#.*)?$/)} section && /^[[:space:]]*["\047]?dev["\047]?[[:space:]]*=/ {found=1} END {exit !found}' pyproject.toml; then
      .venv/bin/python -m pip install -e ".[dev]" >>"$install_log" 2>&1 && install_status="ok"
    else
      .venv/bin/python -m pip install -e . >>"$install_log" 2>&1 && install_status="ok"
    fi
  fi
fi
echo "install_tool=$install_tool"
echo "install_status=$install_status"
echo "install_log=$install_log"
# Only point the agent at instruction files that document a setup section, so it skips a read otherwise.
setup_docs=()
for doc in CLAUDE.md AGENTS.md; do
  if [[ -f "$wt_abs/$doc" ]] && grep -Eiq '^#{1,6}[[:space:]].*(setup|install|getting[[:space:]-]+started|quick[[:space:]-]*start|prerequisites|bootstrap)' "$wt_abs/$doc"; then
    setup_docs+=("$doc")
  fi
done
if (( ${#setup_docs[@]} )); then
  echo "setup_docs=$(IFS=,; echo "${setup_docs[*]}")"
else
  echo "setup_docs=none"
fi

# --- convention: repo-specific dev-server launcher, if the repo has one ---
if [[ -f "$wt_abs/scripts/dev-up.sh" ]]; then
  echo "dev_up_script=scripts/dev-up.sh"
else
  echo "dev_up_script=none"
fi

# Index the new worktree at its base: a stale or failed graph is reported, never announced as ready.
echo "graph_status=$("$script_dir/graphify-fresh.sh" --ensure "$wt_abs" | sed -n 's/^graph_status=//p')"

echo "status=ok"
