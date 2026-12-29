#!/usr/bin/env bash
# Scans (or cleans) merged branches and their worktrees across every git repo
# found directly under a root directory (e.g. ~/git/*). `apply` deletes only what
# it proves safe, from a fresh fetch and merge check; `scan` is its dry run and
# shares the exact same candidate-selection logic.
# Every other worktree is still reported (unmerged-worktree) so the scan is a
# full inventory, but nothing in that category is removed unless it is proven
# equivalent to trunk (see --remove-equivalent).
# Trunk, main, master, develop, the remote default branch and long-lived
# deployment or release branches (staging, production, prod, gh-pages,
# release/*, hotfix/*, support/*) are never deleted.
#
# A worktree where a claude, codex, pi or kiro session runs (the agent, or an ancestor of a
# process using the worktree, by argv path, cwd or an open handle on its root) is kept whole with its
# branches and processes (agent-session). Only without an agent are the other
# processes treated as leftovers and killed. The calling process chain is
# never signaled. Its worktree is kept unless explicitly opted in.
#
# Usage:
#   clean-repos.sh scan  [git-root] [options]
#   clean-repos.sh apply [git-root] [options]
#   clean-repos.sh sessions [git-root] --only-path <abs path>...
#   clean-repos.sh caller-agent [git-root]
#
# `sessions` reports who uses each checkout named by --only-path, without
# fetching, signaling or removing anything, as
# `session<TAB>path<TAB>state<TAB>detail` with state unknown, agent,
# process-churn, caller, busy, leftover or idle. `caller-agent` prints
# `pid<TAB>start time<TAB>name` of the nearest agent above this process and
# exits 1 when there is none.
#
# Options (repeatable where noted):
#   --exclude <branch|path>  never touch this branch name, in any repo, or the
#                             worktree at this absolute path (and its branch);
#                             a path is the only handle on a detached HEAD
#   --only-repo <name>       limit to this repo (repeatable)
#   --only-path <abs path>   limit to the linked worktree at this absolute path
#                             (repeatable): only it, its branch (local and
#                             remote) and that branch's recaps and plans are
#                             candidates; repos without it are skipped
#   --require-merged-pr <abs path>
#                             keep the worktree at this path unless a merged pull
#                             request has its branch name and head commit; a
#                             detached HEAD is always kept (repeatable)
#   --exclude-repo <name>    skip this repo (repeatable)
#   --local-only              skip remote branch deletion
#   --remote-only              skip local branch deletion
#   --stale-empty-days <n>    never-committed worktrees whose branch is older
#                             than n days (default 1) and that are clean and
#                             idle are removed with their branch on apply
#   --handoff-days <n>        trunk and detached-HEAD handoff recaps older than
#                             n days (default 7) are removed on apply; a
#                             branch's recap goes when the branch is gone
#   --keep-handoffs           never remove handoff recaps
#   --remove-caller-worktree  allow merged cleanup of the caller's worktree
#   --min-idle-minutes <n>    keep worktrees created, checked out, reset or
#                             committed to within the last n minutes (default 0)
#   --remove-equivalent       apply only: also remove worktrees whose content is
#                             already on trunk (every commit cherry-merged, or a
#                             merge into trunk changes nothing) when they are
#                             clean, idle and without an open PR; the branch is
#                             deleted with them, a detached HEAD has none.
#                             Without it they are only reported.
#
# An absolute --exclude path that names a handoff recap protects that file.
# A detached HEAD has no branch: protect it with its absolute path or with its
# commit SHA (4 or more hex digits, full or abbreviated) via --exclude.
#
# A branch being rebased or bisected is never a candidate, and a detached
# checkout in that state is kept.
#
# Plans live in <store>/agent-plans/<repo>-<branch>/ next to the handoff
# recaps (<store> = ~/.local/share/agent-config/repos/<id>, see agent_store;
# the legacy location <git-common-dir> is still scanned) and follow the same lifecycle: the directory goes when its
# branch is gone (--exclude and --keep-handoffs protect it as they do a recap).
# Nothing about plans blocks or delays a worktree removal.
#
# git-root defaults to ~/git.
set -euo pipefail

# Git localizes diagnostics this script matches, including fsck's "unreachable commit".
# Not exported globally: process_locale below must differ.
git() {
  LC_ALL=C command git "$@"
}

# lsof and ps escape non-ASCII paths outside a UTF-8 locale, which would hide live sessions from the
# path comparisons. Not the caller's locale: launchd jobs have none. Empty when no candidate works.
process_locale=""
for candidate in C.UTF-8 en_US.UTF-8; do
  # An unknown locale silently falls back to C, so check the charmap it really gives.
  if [[ "$(LC_ALL="$candidate" locale charmap 2>/dev/null)" == UTF-8 ]]; then
    process_locale="$candidate"
    break
  fi
done

# Whether lsof and ps print this path as it is.
path_is_observable() {
  local LC_ALL=C
  # lsof doubles a backslash in every locale.
  [[ "$1" != *\\* ]] || return 1
  [[ "$1" != *[!\ -~]* ]] && return
  [[ -n "$process_locale" ]] || return 1
  # Even then they escape what is not printable (U+200D, a tab) or not UTF-8.
  printf %s "$1" | iconv -f UTF-8 -t UTF-8 >/dev/null 2>&1 || return 1
  LC_ALL="$process_locale"
  [[ "$1" != *[![:print:]]* ]]
}

usage='usage: clean-repos.sh <scan|apply|sessions|caller-agent> [git-root] [options]'
mode="${1:?$usage}"
shift
# Anything but `scan` takes the deleting branches, so an unknown mode must stop here.
case "$mode" in
  scan | apply | sessions | caller-agent) ;;
  *) echo "$usage" >&2; exit 2 ;;
esac
git_root="$HOME/git"
if [[ $# -gt 0 && "$1" != --* ]]; then
  git_root="$1"
  shift
fi
[[ -d "$git_root" ]] || { echo "git-root not found: $git_root" >&2; exit 1; }

local_only=false
remote_only=false
excludes=()
exclude_paths=()
only_repos=()
only_paths=()
merged_pr_paths=()
exclude_repos=()
stale_empty_days=1
handoff_days=7
min_idle_minutes=0
keep_handoffs=false
remove_equivalent=false
remove_caller_worktree=false
entry_cwd="$(pwd -P)"

# Physical path when it exists (git and the user may spell symlinked parents
# differently, e.g. /var vs /private/var), without trailing slashes.
canonical_path() {
  local path="$1" tail="" dir
  while [[ "$path" == */ && "$path" != / ]]; do path="${path%/}"; done
  # A worktree directory deleted by hand (git lists it as prunable) no longer
  # exists: resolve its deepest existing ancestor and keep the missing tail.
  while [[ ! -d "$path" && "$path" == /?* ]]; do
    tail="/${path##*/}$tail"
    path="${path%/*}"
    [[ -n "$path" ]] || path=/
  done
  dir="$(cd "$path" 2>/dev/null && pwd -P)" || dir="$path"
  [[ "$dir" != / || -z "$tail" ]] || dir=""
  printf '%s\n' "$dir$tail"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    # Ref names never start with "/", so an absolute value is unambiguously a worktree path.
    --exclude)
      if [[ "$2" == /* ]]; then
        exclude_paths+=("$(canonical_path "$2")")
      else
        excludes+=("$2")
      fi
      shift 2 ;;
    --only-repo) only_repos+=("$2"); shift 2 ;;
    --only-path)
      [[ "${2:-}" == /* ]] || { echo "--only-path needs an absolute path: ${2:-}" >&2; exit 1; }
      only_paths+=("$(canonical_path "$2")")
      shift 2 ;;
    --require-merged-pr)
      [[ "${2:-}" == /* ]] || { echo "--require-merged-pr needs an absolute path: ${2:-}" >&2; exit 1; }
      merged_pr_paths+=("$(canonical_path "$2")")
      shift 2 ;;
    --exclude-repo) exclude_repos+=("$2"); shift 2 ;;
    --local-only) local_only=true; shift ;;
    --remote-only) remote_only=true; shift ;;
    --stale-empty-days) stale_empty_days="$2"; shift 2 ;;
    --handoff-days) handoff_days="$2"; shift 2 ;;
    --min-idle-minutes) min_idle_minutes="$2"; shift 2 ;;
    --keep-handoffs) keep_handoffs=true; shift ;;
    --remove-equivalent) remove_equivalent=true; shift ;;
    --remove-caller-worktree) remove_caller_worktree=true; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

[[ "$mode" != sessions || ${#only_paths[@]} -gt 0 ]] || { echo "sessions needs at least one --only-path" >&2; exit 2; }
[[ "$stale_empty_days" =~ ^[0-9]+$ ]] || { echo "--stale-empty-days needs a non-negative integer: $stale_empty_days" >&2; exit 1; }
[[ "$handoff_days" =~ ^[0-9]+$ ]] || { echo "--handoff-days needs a non-negative integer: $handoff_days" >&2; exit 1; }
[[ "$min_idle_minutes" =~ ^[0-9]+$ ]] || { echo "--min-idle-minutes needs a non-negative integer: $min_idle_minutes" >&2; exit 1; }
# A leading zero would make Bash arithmetic read the value as octal.
stale_empty_days=$((10#$stale_empty_days))
handoff_days=$((10#$handoff_days))
min_idle_minutes=$((10#$min_idle_minutes))

contains() {
  local needle="$1"; shift
  local x
  for x in "$@"; do [[ "$x" == "$needle" ]] && return 0; done
  return 1
}

path_excluded() {
  [[ ${#exclude_paths[@]} -gt 0 ]] && contains "$(canonical_path "$1")" "${exclude_paths[@]}"
}

needs_merged_pr() {
  [[ ${#merged_pr_paths[@]} -gt 0 ]] && contains "$(canonical_path "$1")" "${merged_pr_paths[@]}"
}

# --exclude <sha> protects a detached HEAD, which has no branch name to match.
sha_excluded() {
  local sha="$1" x
  for x in ${excludes[@]+"${excludes[@]}"}; do
    [[ "$x" =~ ^[0-9a-fA-F]{4,40}$ && "$sha" == "${x,,}"* ]] && return 0
  done
  return 1
}

# Direct tree comparison (tree(branch) vs tree(mergeCommit)) produces false
# negatives once trunk has had other PRs merged after this squash-merge
# landed: mergeCommit's tree then carries that later content too, so it no
# longer matches the branch's tree even though the branch's own change is
# still fully represented on trunk. Isolate each side's own patch instead —
# diff the branch against its own merge-base with trunk, and diff the merge
# commit against its parent (a squash commit has one parent) or between its
# two parents (a real, non-squash merge commit has two — comparing it to a
# single "parent" would just show trunk's own history, not the PR's diff).
# Matching patch-ids mean the branch's own change is fully represented on
# trunk, independent of anything unrelated merged afterward.
patch_id_equivalent() {
  local b="$1" oid="$2" mb pid_a pid_b parents
  mb="$(git merge-base "$b" "origin/$trunk" 2>/dev/null)" || return 1
  [[ -n "$mb" ]] || return 1
  pid_a="$(git diff "$mb" "$b" -- 2>/dev/null | git patch-id --stable 2>/dev/null | awk '{print $1}')"
  parents="$(git cat-file -p "$oid" 2>/dev/null | grep -c '^parent ' || true)"
  if [[ "$parents" -gt 1 ]]; then
    pid_b="$(git diff "${oid}^1" "${oid}^2" -- 2>/dev/null | git patch-id --stable 2>/dev/null | awk '{print $1}')"
  else
    pid_b="$(git diff "${oid}^" "$oid" -- 2>/dev/null | git patch-id --stable 2>/dev/null | awk '{print $1}')"
  fi
  [[ -n "$pid_a" && "$pid_a" == "$pid_b" ]]
}

# patch_id_equivalent only tests one hypothesis: the branch's *entire*
# merge-base..tip diff matches *one* PR's merge commit. That misses branches
# whose tip carries commits from several separate merges (e.g. a squashed fix
# plus a later chore commit that itself landed on trunk as a different,
# non-identical commit) — the aggregate diff then matches no single merge
# commit even though every individual change is on trunk. `git cherry` already
# does per-commit patch-id matching walking the branch's unique history, so
# fall back to it: every commit unique to the branch (vs trunk) is marked '-'
# (equivalent patch found upstream) rather than '+' (not found) only when the
# branch's full contents are represented on trunk, regardless of how many
# separate commits/PRs they arrived as.
branch_fully_cherry_merged() {
  local b="$1" out
  out="$(git cherry "origin/$trunk" "$b" 2>/dev/null)" || return 1
  [[ -n "$out" ]] || return 1
  ! grep -q '^+' <<<"$out"
}

# Last-resort tree-level check: simulate merging the branch into trunk. If the
# result is identical to trunk's tree, the branch adds nothing trunk lacks —
# covers squash merges with edited messages/fixups that patch-id can't match.
# Conflicts (non-zero exit) or a differing tree stay unverified.
branch_adds_nothing_to_trunk() {
  local b="$1" merged trunk_tree
  merged="$(git merge-tree --write-tree "origin/$trunk" "$b" 2>/dev/null)" || return 1
  trunk_tree="$(git rev-parse "origin/$trunk^{tree}" 2>/dev/null)" || return 1
  [[ "$(head -1 <<<"$merged")" == "$trunk_tree" ]]
}

# A worktree branch with zero commits ahead of trunk is ambiguous: it could be
# a brand-new worktree whose branch was created but never worked in, or a
# branch whose real work is fully merged/squashed back into trunk. Both look
# identical by ancestry alone. The branch's own reflog disambiguates: a branch
# that was only ever created (never committed to) has exactly one reflog
# entry, "branch: Created from ...". Anything else means it had commits at
# some point, so its removal is "real" work being cleaned up, not a no-op.
worktree_branch_is_new_empty() {
  local br="$1" reflog
  reflog="$(git reflog show "refs/heads/$br" 2>/dev/null)"
  [[ "$(wc -l <<<"$reflog" | tr -d ' ')" == "1" ]] && grep -q 'branch: Created from' <<<"$reflog"
}

# Unix time of the branch's creation, read from its single reflog entry.
branch_created_at() {
  local selector
  selector="$(git reflog show -n1 --date=unix --format=%gd "refs/heads/$1" 2>/dev/null)" || return 1
  selector="${selector##*@\{}"
  selector="${selector%\}}"
  [[ "$selector" =~ ^[0-9]+$ ]] || return 1
  echo "$selector"
}

# A never-committed worktree left alone for days is an abandoned setup, not a
# session about to start. Only call it stale when nothing uses it.
worktree_is_stale_empty() {
  local br="$1" path="$2" created
  created="$(branch_created_at "$br")" || return 1
  (( $(date +%s) - created > stale_empty_days * 86400 )) || return 1
  worktree_is_idle "$path" "$3"
}

# Last checkout, reset or commit in the worktree, or its creation: a session
# may have just set it up (a reset onto trunk looks merged).
worktree_recently_active() {
  local path="$1" newest=0 t
  (( min_idle_minutes > 0 )) || return 1
  t="$(git -C "$path" reflog show -n1 --date=unix --format=%gd HEAD 2>/dev/null)" || t=""
  t="${t##*@\{}"; t="${t%\}}"
  [[ "$t" =~ ^[0-9]+$ ]] && (( t > newest )) && newest=$t
  # GNU form first: GNU `stat -f` describes the file system and still prints.
  t="$(stat -c %Y "$path/.git" 2>/dev/null || stat -f %m "$path/.git" 2>/dev/null)" || t=""
  [[ "$t" =~ ^[0-9]+$ ]] && (( t > newest )) && newest=$t
  (( newest == 0 )) && return 0 # unknown: keep
  (( $(date +%s) - newest < min_idle_minutes * 60 ))
}

# Nothing uses the worktree: no process mentions its path and none holds a file
# or cwd in it. Fail closed when lsof is unavailable or reports errors, since an
# in-use worktree would otherwise look idle.
worktree_is_idle() {
  local path="$1" state="$2"
  [[ -z "$state" ]] || return 1
  command -v lsof >/dev/null 2>&1 || return 1
  local out err
  err="$(mktemp)" || return 1
  local status=0
  out="$(lsof -t +D "$path" 2>"$err")" || status=$?
  # lsof exits 1 with no output when nothing is open; any stderr (unreadable
  # path, permission problem) means the answer is unknown, so fail closed.
  # An unprivileged lsof also cannot see other users' processes.
  if (( status > 1 )) || [[ -s "$err" ]]; then rm -f "$err"; return 1; fi
  rm -f "$err"
  [[ -z "$out" ]]
}

# Keep the original chain even if a caller exits and cleanup is reparented.
startup_chain() {
  local table
  table="$(ps -axo pid=,ppid= 2>/dev/null)" || return 1
  printf '%s\n' "$table" | awk -v self="$$" '
    $1 ~ /^[1-9][0-9]*$/ && $2 ~ /^[0-9]+$/ { parent[$1] = $2 }
    END {
      for (p = self; p != 0; p = parent[p]) {
        if (!(p in parent) || seen[p]++) exit 1
        print p
      }
    }'
}

read_cwd_records() {
  local output err status=0
  err="$(mktemp)" || return 1
  output="$(LC_ALL="${process_locale:-C}" lsof -a -d cwd -Fptn "$@" 2>"$err")" || status=$?
  # A targeted query can find no cwd because a process just exited.
  if [[ -s "$err" ]] || (( status > 1 )); then rm -f "$err"; return 1; fi
  rm -f "$err"
  printf '%s\n' "$output"
}

# Directories an agent holds open at exactly this root: an idle Pi session keeps one there, which
# neither argv nor the process cwd shows. Only the PIDs are kept; the cwd descriptor is read_cwd_records.
read_root_fds() {
  local root="$1" output err status=0
  err="$(mktemp)" || return 1
  output="$(LC_ALL="${process_locale:-C}" lsof -nP -Fpftn "$root" 2>"$err")" || status=$?
  if [[ -s "$err" ]] || (( status > 1 )); then rm -f "$err"; return 1; fi
  rm -f "$err"
  LC_ALL=C awk -v root="$root" '
    /^p[1-9][0-9]*$/ { pid = substr($0, 2); next }
    /^f/ { fd = substr($0, 2); next }
    /^t/ { type = substr($0, 2); next }
    /^n/ {
      if (fd ~ /^[0-9]+$/ && type == "DIR" && substr($0, 2) == root && !seen[pid]++) print pid
    }
  ' <<< "$output"
}

process_table() {
  LC_ALL="${process_locale:-C}" ps -ww -axo pid=,ppid=,stat=,lstart=,command= 2>/dev/null
}

# awk test naming the agent (claude, codex, pi, kiro) a command line runs.
awk_agent='
    function agent(cmd,    n, a, i, b) {
      n = split(cmd, a, /[ \t]+/)
      for (i = 1; i <= 2 && i <= n; i++) {
        b = a[i]; sub(/.*\//, "", b)
        if (b == "claude" || b == "codex" || b == "pi" || b == "kiro" || b == "kiro-cli" || b == "kiro-cli-chat") return b
      }
      # Pi installed as an npm package can show its script path instead of its name.
      if (a[1] ~ /(^|\/)(node|bun)$/) {
        for (i = 2; i <= n; i++) {
          if (a[i] ~ /^-/) continue
          if (a[i] ~ /\/@earendil-works\/pi-coding-agent\/dist\/bundle\/cli\.js$/) return "pi"
          break
        }
      }
      return ""
    }
'

classify_process_snapshot() {
  local path="$1" physical="$2" nested="$3" previous="$4" cwd_records="$5" targeted_cwds="$6"
  local root_fds="$7" table
  # Read argv and process identity after the slower cwd query.
  table="$(process_table)" && [[ -n "$table" ]] || { echo unknown; return; }

  if ! printf '%s\n' "$previous" '@ps' "$table" '@cwd' "$cwd_records" "$targeted_cwds" '@root-fds' "$root_fds" | WT_PATH="$path" WT_REAL="$physical" \
    WT_ENTRY="$entry_cwd" WT_CHAIN="$original_chain" WT_NESTED="$nested" LC_ALL=C awk -v self="$$" -v q="'" "$awk_agent"'
    function inside(n, p,    i) {
      if (!(n == p || index(n, p "/") == 1)) return 0
      for (i in child) if (child[i] != "" && (n == child[i] || index(n, child[i] "/") == 1)) return 0
      return 1
    }
    function path_end(c) { return c == "" || index("/ \t\"" q, c) > 0 }
    function in_nested_arg(line,    i, p) {
      for (i in child) {
        p = child[i]
        if (p != "" && index(line, p) == 1 && path_end(substr(line, length(p) + 1, 1))) return 1
      }
      return 0
    }
    function mentions(line, p,    i, before, after) {
      before = ""
      while ((i = index(line, p)) > 0) {
        if (i > 1) before = substr(line, i - 1, 1)
        after = substr(line, i + length(p), 1)
        if ((before == "" || index(" =:@\"" q, before) > 0) &&
            path_end(after) && !in_nested_arg(substr(line, i))) return 1
        before = substr(line, i, 1)
        line = substr(line, i + 1)
      }
      return 0
    }
    # A plain shell that only names the worktree in its argv (e.g. a wrapper that
    # runs clean-repos for it) is not using the worktree when its cwd is observed elsewhere.
    function plain_shell(cmd,    a, b) {
      split(cmd, a, /[ \t]+/); b = a[1]; sub(/.*\//, "", b); sub(/^-/, "", b)
      return b ~ /^(sh|bash|zsh|dash|ksh|fish)$/
    }
    # Another cleanup run names the worktrees it cleans in its argv without using them.
    function cleaner(cmd,    n, a, i, b) {
      n = split(cmd, a, /[ \t]+/)
      for (i = 1; i <= 3 && i <= n; i++) {
        b = a[i]; sub(/.*\//, "", b)
        if (b == "clean-repos.sh" || b == "worktree-sweep.sh") return 1
      }
      return 0
    }
    # A `sessions` run and its children only read the worktrees they name or enter.
    # The shell must come first: `ps` drops quoting, so an agent prompt can read the same.
    function session_reader(p,    hops, a, sh, b) {
      for (; (p in command) && !(p in own) && hops++ <= count; p = parent[p]) {
        if (agent(command[p]) != "") return 0
        split(command[p], a, /[ \t]+/)
        sh = a[1]; sub(/.*\//, "", sh)
        b = a[2]; sub(/.*\//, "", b)
        if (sh == "bash" && b == "clean-repos.sh" && a[3] == "sessions") return 1
      }
      return 0
    }
    BEGIN {
      path = ENVIRON["WT_PATH"]; real = ENVIRON["WT_REAL"]
      n = split(ENVIRON["WT_CHAIN"], chain, "\n")
      for (i = 1; i <= n; i++) own[chain[i]] = 1
      split(ENVIRON["WT_NESTED"], child, "\n")
    }
    $0 == "@ps" { phase = 1; next }
    $0 == "@cwd" { phase = 2; next }
    $0 == "@targeted-identities" { phase = 3; pid = ""; next }
    $0 == "@targeted-cwd" { phase = 4; pid = ""; next }
    $0 == "@root-fds" { phase = 5; next }
    phase <= 1 {
      if (NF < 9 || $1 !~ /^[1-9][0-9]*$/ || $2 !~ /^[0-9]+$/ || $7 !~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]$/) {
        invalid = 1
        next
      }
      pid = $1
      start = $4 " " $5 " " $6 " " $7 " " $8
      line = $0
      for (i = 1; i <= 8; i++) sub(/^[ \t]*[^ \t]+/, "", line)
      sub(/^[ \t]+/, "", line)
      identity = $2 " " start " " line
      gsub(/[ \t]+$/, "", identity)
      gsub(/\t/, " ", identity)
      if (phase == 0) {
        previous[pid] = identity
        next
      }
      count++
      parent[pid] = $2; live[pid] = ($3 !~ /^Z/)
      started[pid] = start; current[pid] = identity
      command[pid] = line
      argv_match[pid] = mentions(line, path) || (path != real && mentions(line, real))
      next
    }
    phase == 3 {
      tab = index($0, "\t")
      if (tab) requested[substr($0, 1, tab - 1)] = substr($0, tab + 1)
      next
    }
    phase == 5 {
      if ($0 ~ /^[1-9][0-9]*$/) root_fd[$0] = 1
      next
    }
    /^p[1-9][0-9]*$/ { pid = substr($0, 2); directory = 0; next }
    /^tDIR$/ { directory = 1; next }
    /^n\// && pid {
      dir = substr($0, 2)
      matches = inside(dir, real) || (path != real && inside(dir, path))
      if (matches || directory) cwd_match[pid] = matches
      # lsof can put a read failure in the name field without a directory type.
      if (!directory) next
      cwd_seen = 1
      if (phase == 4) checked_cwd[pid] = requested[pid]
      else cwd_observed[pid] = 1
    }
    END {
      if (invalid || !cwd_seen) exit 1
      for (p = self; p != 0; p = parent[p]) {
        if (!(p in parent) || seen[p]++) exit 1
        own[p] = 1
      }
      caller = inside(ENVIRON["WT_ENTRY"], real)
      # A tool shell under an agent keeps counting on its argv: that work belongs to the agent.
      for (p in own) if (agent(command[p]) != "") has_agent = 1
      for (pid in live) {
        if (!live[pid] || session_reader(pid)) continue
        matches = argv_match[pid] || cwd_match[pid] || root_fd[pid]
        if (pid in own) {
          argv_only = !has_agent && !cwd_match[pid] && !root_fd[pid] && (pid in cwd_observed || checked_cwd[pid] == current[pid]) && plain_shell(command[pid])
          if (pid != self && matches && !argv_only) caller = 1
          continue
        }
        # The refresh can only resolve missing observations with a cwd record.
        stable = previous[pid] == current[pid] && (pid in cwd_observed)
        if (!matches && (stable || checked_cwd[pid] == current[pid])) continue
        hops = 0; cleaning = 0
        for (p = pid; p != 0 && !(p in own); p = parent[p]) {
          if (!(p in parent) || ++hops > count) {
            if (matches) exit 1
            break
          }
          if (cleaner(command[p])) cleaning = 1
          a = agent(command[p])
          if (a != "") {
            if (matches) print "agent\t" pid ":" a
            else {
              split(command[pid], words, /[ \t]+/); sub(/.*\//, "", words[1])
              print "unobserved\t" pid "\t" words[1] "<" p ":" a "\t" current[pid]
            }
            break
          }
        }
        if (!matches || cleaning || p == self || (!(p in own) && p != 0)) continue
        if (argv_match[pid]) print "leftover\t" pid "\t" started[pid]
        else print "busy\t" pid
      }
      if (caller) print "caller"
    }'; then
    echo unknown
  fi
}

# One classification for reporting, idle checks and signaling. Recheck cwd
# only for ambiguous new processes and then take a fresh argv/ancestry snapshot.
classify_worktree_processes() {
  local path="$1" physical previous cwd_records root_fds child nested=""
  local state reads kind pid label identity extra pid_list requested targeted_cwds="" blockers
  local min_reads=2 max_reads=4
  local -a unobserved=()
  local -A pending=()
  [[ -n "$original_chain" ]] && command -v lsof >/dev/null 2>&1 || { echo unknown; return; }
  physical="$(canonical_path "$path")"
  path_is_observable "$path$physical" || { echo unknown; return; }
  if [[ "$physical" == "$main_worktree" ]]; then
    for child in "${worktree_paths[@]}" "${detached_paths[@]}"; do
      if [[ "$child" == "$path/"* ]]; then
        nested+="$child"$'\n'"$physical${child#"$path"}"$'\n'
      elif [[ "$child" == "$physical/"* ]]; then
        nested+="$child"$'\n'"$path${child#"$physical"}"$'\n'
      fi
    done
  fi
  previous="$(process_table)" && [[ -n "$previous" ]] || { echo unknown; return; }
  cwd_records="$(read_cwd_records)" && [[ -n "$cwd_records" ]] || { echo unknown; return; }
  root_fds="$(read_root_fds "$physical")" || { echo unknown; return; }
  for ((reads = 0; ; reads++)); do
    state="$(classify_process_snapshot "$path" "$physical" "$nested" "$previous" "$cwd_records" "$targeted_cwds" "$root_fds")"
    unobserved=()
    requested=""
    blockers=""
    while IFS=$'\t' read -r kind pid label identity; do
      case "$kind" in
        unobserved)
          (( reads > 0 )) || pending["$pid"]=1
          unobserved+=("$pid")
          requested+="$pid"$'\t'"$identity"$'\n'
          [[ -z "${pending[$pid]:-}" ]] || blockers+="$pid:$label "
          ;;
        unknown|agent) printf '%s\n' "$state"; return ;;
      esac
    done <<< "$state"
    if [[ ${#unobserved[@]} -eq 0 ]] || { [[ -z "$blockers" ]] && (( reads >= min_reads )); }; then
      awk -F '\t' '$1 != "unobserved"' <<< "$state"
      return
    fi
    (( reads < max_reads )) || break
    pid_list="$(IFS=,; printf '%s' "${unobserved[*]}")"
    extra="$(read_cwd_records -p "$pid_list")" || { echo unknown; return; }
    targeted_cwds+=$'\n@targeted-identities\n'"$requested"$'@targeted-cwd\n'"$extra"
  done
  printf 'process-churn\t%s\n' "${blockers% }"
}

process_keep_reason() {
  local state="$1" kind detail
  while IFS=$'\t' read -r kind detail; do
    case "$kind" in
      unknown) echo agent-session; return ;;
      agent) echo agent-session; return ;;
      process-churn) echo process-churn; return ;;
    esac
  done <<< "$state"
  if ! $remove_caller_worktree && [[ $'\n'"$state"$'\n' == *$'\ncaller\n'* ]]; then
    echo caller-worktree
  fi
}

# Keep reason of a skip line, naming the processes that kept the check from settling.
process_skip_reason() {
  local reason detail=""
  reason="$(process_keep_reason "$1")"
  [[ "$reason" != process-churn ]] || detail="$(show_agents "$1")"
  printf '%s%s\n' "$reason" "${detail:+ [${detail% }]}"
}

show_processes() {
  local state="$1" kind pid rest
  while IFS=$'\t' read -r kind pid rest; do
    case "$kind" in
      leftover) printf '%s:%s ' "$pid" "$(ps -o comm= -p "$pid" 2>/dev/null | sed 's|.*/||')" ;;
    esac
  done <<< "$state"
}

show_agents() {
  local state="$1" kind detail
  while IFS=$'\t' read -r kind detail; do
    case "$kind" in
      agent|process-churn) printf '%s ' "$detail" ;;
      unknown) printf '?:unknown ' ;;
    esac
  done <<< "$state"
}

stop_worktree_processes() {
  local path="$1" state kind pid started attempt killed
  local -a targets=()
  local -A term_start=()
  state="$(classify_worktree_processes "$path")"
  stop_reason="$(process_skip_reason "$state")"
  [[ -z "$stop_reason" ]] || return 1
  while IFS=$'\t' read -r kind pid started; do
    [[ "$kind" == leftover ]] || continue
    term_start["$pid"]="$started"
    targets+=("$pid")
  done <<< "$state"
  [[ ${#targets[@]} -gt 0 ]] || return 0

  # Named before the kill: ps no longer knows a dead pid's command.
  killed="$(show_processes "$state")"
  kill -TERM -- "${targets[@]}" 2>/dev/null || true
  echo "repo=$name killed-processes=$path [${killed% }]"
  for attempt in 0 1 2 3 4 5; do
    if (( attempt > 0 )); then sleep 1; fi
    state="$(classify_worktree_processes "$path")"
    stop_reason="$(process_skip_reason "$state")"
    [[ -z "$stop_reason" ]] || return 1
    targets=()
    while IFS=$'\t' read -r kind pid started; do
      [[ "$kind" == leftover ]] || continue
      if [[ "${term_start[$pid]:-}" != "$started" ]]; then
        stop_reason=processes-changed
        return 1
      fi
      targets+=("$pid")
    done <<< "$state"
    [[ ${#targets[@]} -gt 0 ]] || return 0
  done

  kill -KILL -- "${targets[@]}" 2>/dev/null || true
  state="$(classify_worktree_processes "$path")"
  stop_reason="$(process_skip_reason "$state")"
  [[ -z "$stop_reason" ]] || return 1
  if [[ $'\n'"$state" == *$'\nleftover\t'* ]]; then
    stop_reason=processes-changed
    return 1
  fi
  return 0
}

# True when the worktree has an initialized submodule, or a leftover modules/
# dir (git refuses `worktree remove` on either, even after `submodule deinit`).
worktree_has_submodules() {
  local path="$1" gitdir
  gitdir="$(git -C "$path" rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  [[ -d "$gitdir/modules" ]] && return 0
  # grep -q would SIGPIPE the writer, which pipefail reports as no match.
  git -C "$path" submodule status --recursive 2>/dev/null | grep '^[^-]' >/dev/null
}

# rc 0: no submodule, or every one is proven free of local work. Otherwise rc 1
# and the reason on stdout. The submodule git dirs live under the worktree's own
# git dir, which `worktree remove --force` destroys, so unpushed work must be
# ruled out first. Any failure of the check counts as unsafe.
worktree_submodules_safe() {
  local path="$1" out gitdir
  gitdir="$(git -C "$path" rev-parse --absolute-git-dir 2>/dev/null)" || { echo "submodule-check-failed"; return 1; }
  # Any failing git call aborts foreach (rc != 0), so an unreadable submodule is never "clean".
  if ! out="$(CLEANUP_SUPERPROJECT_GITDIR="$gitdir" git -C "$path" submodule foreach --quiet --recursive '
      sub_gitdir=$(git rev-parse --absolute-git-dir) || exit 1
      echo "@gitdir $sub_gitdir"
      # Only the superproject-owned Git dirs are covered by the nested module check below.
      case "$sub_gitdir" in
        "$CLEANUP_SUPERPROJECT_GITDIR"/modules/*) ;;
        *) echo "submodule-external-gitdir:$displaypath"; exit 0 ;;
      esac
      listings=$(git worktree list --porcelain) || exit 1
      count=$(printf "%s\n" "$listings" | grep -c "^worktree ") || exit 1
      [ "$count" = 1 ] || { echo "submodule-linked-worktrees:$displaypath"; exit 0; }
      s=$(git status --porcelain --untracked-files=all --ignore-submodules=none) || exit 1
      [ -z "$s" ] || { echo "submodule-dirty:$displaypath"; exit 0; }
      s=$(git ls-files -v) || exit 1
      if printf "%s\n" "$s" | grep -Eq "^[a-zS] "; then
        echo "submodule-index-hides-paths:$displaypath"
        exit 0
      fi
      s=$(git stash list) || exit 1
      [ -z "$s" ] || { echo "submodule-stash:$displaypath"; exit 0; }
      # Tags the remotes publish count as pushed even when on no branch; a local
      # tag absent from (or moved off) the remote is not excluded and still blocks.
      excl=""
      for r in $(git remote); do
        # foreach marks protocols as not user-initiated, which rejects file remotes; allow
        # common transports explicitly (never ext::) for this read-only call.
        t=$(GIT_ALLOW_PROTOCOL=file:https:ssh:git git ls-remote --tags "$r") || exit 1
        x=$(printf "%s\n" "$t" | awk "NF{print \"^\" \$1}")
        [ -z "$x" ] || excl="$excl$x
"
      done
      s=$(printf "%s" "$excl" | git rev-list -n1 --ignore-missing --stdin HEAD --all --reflog --not --remotes) || exit 1
      [ -z "$s" ] || { echo "submodule-unpushed:$displaypath"; exit 0; }
      s=$(git fsck --connectivity-only --unreachable --no-progress) || exit 1
      if printf "%s\n" "$s" | grep -q "^unreachable commit "; then
        echo "submodule-unpushed:$displaypath"
      fi
    ' 2>/dev/null)"; then
    echo "submodule-check-failed"
    return 1
  fi
  # `foreach` skips deinitialized submodules, but their git dir (and any local
  # commits in it, nested ones included) survives under modules/ and dies with
  # --force: refuse when a git dir there was not visited above.
  local visited="" d
  visited="$(grep '^@gitdir ' <<<"$out" | sed 's/^@gitdir //')" || true
  out="$(grep -v '^@gitdir ' <<<"$out")" || true
  if [[ -d "$gitdir/modules" ]]; then
    # Fail closed: an unreadable part of modules/ must not read as "nothing there".
    find "$gitdir/modules/" -type f -name HEAD >/dev/null 2>&1 || { echo "submodule-check-failed"; return 1; }
    while IFS= read -r -d '' d; do
      d="${d%/HEAD}"
      [[ -d "$d/objects" ]] || continue
      grep -Fxq -- "$d" <<<"$visited" && continue
      echo "submodule-uninitialized:${d#"$gitdir/modules/"}"
      return 1
    done < <(find "$gitdir/modules/" -type f -name HEAD -print0 2>/dev/null)
  fi
  if [[ -n "$out" ]]; then
    head -1 <<<"$out"
    return 1
  fi
  return 0
}

# Remove a worktree. rc 0 on success (remove_forced=true when git needed
# --force because of clean submodules); rc 1 with remove_reason set otherwise.
remove_worktree() {
  local path="$1" err status index_flags
  remove_reason="" remove_forced=false
  if err="$(git worktree remove "$path" 2>&1)"; then return 0; fi
  if [[ "$err" == *"containing submodules"* ]]; then
    if ! remove_reason="$(worktree_submodules_safe "$path")"; then return 1; fi
    # --force also skips git's own cleanliness check of the superproject: redo it.
    if ! status="$(git -C "$path" status --porcelain --untracked-files=all --ignore-submodules=none 2>/dev/null)"; then
      remove_reason=worktree-status-check-failed
      return 1
    fi
    if [[ -n "$status" ]]; then
      remove_reason=changed-before-force
      return 1
    fi
    # Status trusts assume-unchanged and skip-worktree even when files differ.
    if ! index_flags="$(git -C "$path" ls-files -v 2>/dev/null)"; then
      remove_reason=worktree-index-check-failed
      return 1
    fi
    if grep -Eq "^[a-zS] " <<<"$index_flags"; then
      remove_reason=worktree-index-hides-paths
      return 1
    fi
    if err="$(git worktree remove --force "$path" 2>&1)"; then remove_forced=true; return 0; fi
  fi
  remove_reason="remove-failed: $(head -1 <<<"$err" | sed 's/^fatal: //')"
  return 1
}

# Report a worktree that could not be removed and keep its branch.
report_worktree_kept() {
  local path="$1" br="$2"
  echo "repo=$name skip-worktree=$path${br:+ branch=$br} reason=$remove_reason"
  skipped=$((skipped + 1))
  if [[ -n "$br" ]]; then
    late_protected["$br"]=1
    echo "repo=$name skip-local=$br reason=worktree-kept"
    skipped=$((skipped + 1))
  fi
}

# Scan annotation for a removal candidate; empty when it has no submodules.
worktree_submodule_note() {
  local path="$1" reason
  worktree_has_submodules "$path" || return 0
  if reason="$(worktree_submodules_safe "$path")"; then
    echo " [submodules: clean, removal requires --force]"
  else
    echo " [submodules: $reason, will be kept]"
  fi
}

# Reason for a failed `git branch -D` (err is its stderr): where the branch is
# checked out, else git's first line.
branch_delete_reason() {
  local b="$1" err="$2" wt
  wt="$(git worktree list --porcelain | awk -v ref="branch refs/heads/$b" '/^worktree /{p=substr($0,10)} $0==ref{print p; exit}')"
  if [[ -n "$wt" ]]; then echo "checked-out:$wt"; return; fi
  err="$(head -1 <<<"$err" | sed 's/^\(error\|fatal\): //')"
  echo "delete-failed: ${err:-unknown}"
}

worktree_branch_proven_on_trunk() {
  branch_fully_cherry_merged "refs/heads/$1" || branch_adds_nothing_to_trunk "refs/heads/$1"
}

# Filters branch names on stdin down to those cleanup may delete locally. The current
# branch is compared literally: it is empty on a detached HEAD, and may hold regex characters.
deletable_local_branches() {
  local b
  while IFS= read -r b; do
    [[ -n "$b" && "$b" != "$current_branch" && ! "$b" =~ ^($keep_re)$ ]] || continue
    printf '%s\n' "$b"
  done
}

git_operation_in_progress() {
  local gitdir
  gitdir="$(git -C "$1" rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  [[ -d "$gitdir/rebase-merge" || -d "$gitdir/rebase-apply" || -f "$gitdir/BISECT_START" ]]
}

# The branches a rebase or bisect still holds, from one checkout's git dir. HEAD
# is detached meanwhile, so `git worktree list` does not name them.
git_operation_branches() {
  local gitdir="$1"
  cat "$gitdir/rebase-merge/head-name" "$gitdir/rebase-merge/update-refs" "$gitdir/rebase-apply/head-name" 2>/dev/null \
    | sed -n 's#^refs/heads/##p' || true
  cat "$gitdir/BISECT_START" 2>/dev/null || true
}

# Check the Git conditions for equivalence before inspecting processes.
# br is empty for a detached HEAD.
worktree_equivalence_eligible() {
  local path="$1" ref="$2" br="$3"
  [[ -d "$path" ]] || return 1
  ! git_operation_in_progress "$path" || return 1
  # Long-lived branches sit at or behind trunk, so they would always look
  # "merged"; and a detached HEAD already contained in trunk has no work of its own.
  if [[ -n "$br" ]]; then
    [[ ! "$br" =~ ^($keep_re)$ ]] || return 1
    [[ "$br" != "${current_branch:-}" ]] || return 1
  fi
  if [[ -z "$br" ]] && git merge-base --is-ancestor "$ref" "origin/$trunk" 2>/dev/null; then
    return 1
  fi
  branch_fully_cherry_merged "$ref" || branch_adds_nothing_to_trunk "$ref" || return 1
  [[ -z "$(git -C "$path" status --porcelain 2>/dev/null)" ]] || return 1
  if [[ -n "$br" ]]; then
    $open_prs_known || return 1
    [[ -z "${open_pr_number[$br]:-}" ]] || return 1
  fi
  return 0
}

# One-line description of a worktree's uncommitted state, so the user can tell
# throwaway edits (tracked deletions of build output) from real work (new files).
worktree_dirty_summary() {
  local path="$1" line tracked=0 deletions=0 untracked=0 shown=0 listed="" summary
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    if [[ "${line:0:2}" == "??" ]]; then
      untracked=$((untracked + 1))
      if [[ $shown -lt 5 ]]; then
        listed+="${listed:+, }${line:3}"
        shown=$((shown + 1))
      fi
    else
      tracked=$((tracked + 1))
      [[ "${line:0:2}" == *D* ]] && deletions=$((deletions + 1))
    fi
  done < <(git -C "$path" status --porcelain 2>/dev/null)
  summary="tracked=$tracked"
  [[ $tracked -gt 0 && $deletions -eq $tracked ]] && summary+=" (deletions only)"
  summary+=" untracked=$untracked"
  if [[ $untracked -gt 0 ]]; then
    summary+=": $listed"
    [[ $untracked -gt $shown ]] && summary+=" (+$((untracked - shown)) more)"
  fi
  echo "$summary"
}

# yes when the remote holds every local commit, no when there is no remote
# counterpart, partial:K when K local commits are not on it.
branch_push_state() {
  local br="$1" remote count
  # The branch's own remote counterpart, not its upstream: a branch cut from origin/main tracks that instead.
  remote="$(git rev-parse -q --verify "refs/remotes/origin/$br" 2>/dev/null)" \
    || { echo no; return; }
  count="$(git rev-list --count "$remote..refs/heads/$br" 2>/dev/null)" || { echo unknown; return; }
  if [[ "$count" == 0 ]]; then echo yes; else echo "partial:$count"; fi
}

# Hint only, never a deletion signal: a squash merged under another branch name
# keeps the commit subject (plus " (#N)"), but the PR may have changed the
# content, or a later PR reworked it, so a matching subject proves nothing about
# loss. Compares the subjects of the branch's commits (via `git cherry`) with
# trunk subjects since the merge-base, then with merged PR titles.
superseded_hint() {
  local ref="$1" mb sha subject key n total=0 matched=0 refs=""
  local -A trunk_subjects=()
  mb="$(git merge-base "$ref" "origin/$trunk" 2>/dev/null)" || return 0
  while IFS=$'\t' read -r sha subject; do
    if [[ "$subject" =~ ^(.*)\ \(#([0-9]+)\)$ ]]; then
      key="${BASH_REMATCH[1]}"; n="#${BASH_REMATCH[2]}"
    else
      key="$subject"; n="$sha"
    fi
    [[ -n "$key" && -z "${trunk_subjects[$key]:-}" ]] && trunk_subjects["$key"]="$n"
  done < <(git log --format='%h%x09%s' "$mb..origin/$trunk" 2>/dev/null)
  while read -r _ sha; do
    total=$((total + 1))
    subject="$(git log -1 --format=%s "$sha" 2>/dev/null)"
    [[ "$subject" =~ ^(.*)\ \(#([0-9]+)\)$ ]] && subject="${BASH_REMATCH[1]}"
    [[ -n "$subject" ]] || continue
    n="${trunk_subjects[$subject]:-${merged_pr_by_title[$subject]:-}}"
    [[ -n "$n" ]] || continue
    matched=$((matched + 1))
    [[ ",$refs," == *",$n,"* ]] || refs+="${refs:+,}$n"
  done < <(git cherry "origin/$trunk" "$ref" 2>/dev/null)
  if [[ $matched -gt 0 && $matched -eq $total ]]; then
    echo "likely-superseded-by=$refs"
  elif [[ $matched -gt 0 ]]; then
    echo "subject-matches=$matched/$total:$refs"
  fi
}

# Context for deciding a worktree's fate by hand. br is empty for a detached HEAD.
unmerged_worktree_summary() {
  local path="$1" ref="$2" br="$3" summary hint
  if [[ ! -d "$path" ]]; then
    echo missing
    return
  fi
  summary="ahead=$(git rev-list --count "origin/$trunk..$ref" 2>/dev/null || echo '?')"
  if [[ -n "$br" ]]; then
    summary+=" pushed=$(branch_push_state "$br")"
    if $open_prs_known; then
      summary+=" pr=${open_pr_number[$br]:-none}"
    else
      summary+=" pr=unknown"
    fi
  elif [[ -n "$(git for-each-ref --contains "$ref" refs/remotes/origin 2>/dev/null)" ]]; then
    summary+=" pushed=yes"
  else
    summary+=" pushed=no"
  fi
  summary+=" $(worktree_dirty_summary "$path")"
  if branch_fully_cherry_merged "$ref" || branch_adds_nothing_to_trunk "$ref"; then
    summary+=" content-on-trunk=yes"
  fi
  hint="$(superseded_hint "$ref")"
  [[ -z "$hint" ]] || summary+=" $hint"
  echo "$summary"
}

# The handoff workflow replaces characters; tr replaces bytes, so a multibyte
# character yields several dashes. Squeezing dashes makes both spellings agree.
handoff_key() { printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-' | tr -s '-'; }

# Per-repo agent store, outside .git (clients always prompt on writes there).
# <id> is the first 12 hex chars of git hash-object of the absolute common dir.
agent_store_root() { printf '%s/.local/share/agent-config/repos' "$HOME"; }
agent_store() { printf '%s/%s' "$(agent_store_root)" "$(printf '%s' "$1" | git hash-object --stdin | cut -c1-12)"; }

# The handoff workflow writes one recap per branch to the agent store (earlier
# versions: the common git dir, still scanned) as agent-handoff-<repo>-<branch>[.task-<task>].md (earlier versions:
# agent-handoff-<branch>.md),
# with both names reduced to [A-Za-z0-9._-]. A recap only serves resuming its
# branch, so it is obsolete once the branch is gone. Plan directories
# (agent-plans/<repo>-<branch>/) follow the same rules. Trunk and detached-HEAD
# recaps have no branch lifecycle to follow, so age bounds them instead.
# A branch that exists only on origin (pushed, local copy deleted) is still live.
# Arguments: refs apply is about to delete (heads/<b> or remotes/origin/<b>),
# treated as gone (scan's prediction). Prints "<path>\t<reason>" per recap to
# remove.
stale_handoffs() {
  local common store d refs file stem full rest c b is_protected is_live is_aged is_deleting is_targeted
  local -a cands=()
  local -A live=() protected=() trunks=() deleting=() deleting_refs=() targeted=()
  common="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 0
  store="$(agent_store "$common")"
  # Without the branch list every recap would look orphaned.
  refs="$(git for-each-ref --format='%(refname:lstrip=1)' refs/heads refs/remotes/origin)" \
    || { echo "repo=$name warning: cannot list branches, handoff recaps kept" >&2; return 0; }
  for b in "$@"; do
    [[ -n "$b" ]] || continue
    deleting_refs["$b"]=1
    b="${b#heads/}"
    deleting["$(handoff_key "${b#remotes/origin/}")"]=1
  done
  # Keys can collide (feature/x and feature-x): only the exact refs being
  # deleted leave the live set, so a surviving namesake keeps its recap.
  while IFS= read -r b; do
    [[ -n "$b" && "$b" != remotes/origin/HEAD && -z "${deleting_refs[$b]:-}" ]] || continue
    b="${b#heads/}"
    live["$(handoff_key "${b#remotes/origin/}")"]=1
  done <<< "$refs"
  for b in ${repo_excludes[@]+"${repo_excludes[@]}"}; do protected["$(handoff_key "$b")"]=1; done
  for b in "$trunk" main master develop; do trunks["$(handoff_key "$b")"]=1; done
  for b in ${only_branches[@]+"${only_branches[@]}"}; do targeted["$(handoff_key "$b")"]=1; done
  while IFS= read -r -d '' file; do
    path_excluded "$file" && continue
    if [[ -d "$file" ]]; then
      stem="$(handoff_key "${file##*/}")"
    else
      stem="${file##*/agent-handoff-}"
      stem="$(handoff_key "${stem%.md}")"
    fi
    [[ -n "$stem" ]] || continue
    # A task suffix (<branch>.task-<task>) keeps sessions sharing a trunk or
    # detached HEAD apart; the recap follows the branch lifecycle without it.
    # The unstripped stem stays a candidate for branches named like that.
    full="$stem"
    stem="${stem%%.task-*}"
    [[ -n "$stem" ]] || continue
    # The repo prefix is the directory name when the recap was written; a
    # renamed or symlinked repo leaves another prefix, and legacy names have
    # none. Every dash-separated suffix of the stem is a possible branch key.
    cands=("$stem")
    [[ "$full" != "$stem" ]] && cands+=("$full")
    rest="$stem"
    while [[ "$rest" == *-* ]]; do
      rest="${rest#*-}"
      cands+=("$rest" "-$rest")
    done
    is_protected=false; is_live=false; is_aged=false; is_deleting=false; is_targeted=false
    for c in "${cands[@]}"; do
      [[ -n "$c" ]] || continue
      [[ -n "${targeted[$c]:-}" ]] && is_targeted=true
      [[ -n "${protected[$c]:-}" ]] && is_protected=true
      # Trunks never count as live; a live branch named detached-<hex> does.
      if [[ -n "${trunks[$c]:-}" ]]; then
        is_aged=true
      elif [[ -n "${live[$c]:-}" ]]; then
        is_live=true
      elif [[ "$c" =~ ^detached-[0-9a-f]+$ ]]; then
        is_aged=true
      fi
      [[ -n "${deleting[$c]:-}" ]] && is_deleting=true
    done
    # A live branch's recap is never removed, even when a suffix also reads as
    # a trunk (feature-main); trunk and detached recaps expire by age.
    $is_protected && continue
    $is_live && continue
    # --only-path touches the recaps and plans of the targeted branches only.
    [[ ${#only_paths[@]} -eq 0 ]] || $is_targeted || continue
    if $is_aged; then
      # A directory's own mtime ignores in-place edits of the files inside.
      if [[ -d "$file" ]]; then
        [[ -z "$(find "$file" -mmin -"$((handoff_days * 1440))" -print -quit 2>/dev/null)" ]] \
          && printf '%s\t%s\n' "$file" "older-than-${handoff_days}d"
        continue
      fi
      [[ -n "$(find "$file" -mmin +"$((handoff_days * 1440))" 2>/dev/null)" ]] \
        && printf '%s\t%s\n' "$file" "older-than-${handoff_days}d"
      continue
    fi
    if $is_deleting; then
      printf '%s\t%s\n' "$file" branch-deleted-on-apply
    else
      printf '%s\t%s\n' "$file" branch-gone
    fi
  done < <({ for d in "$store" "$common"; do
               find "$d" -maxdepth 1 -type f -name 'agent-handoff-*.md' -print0 2>/dev/null || true
               find "$d/agent-plans" -mindepth 1 -maxdepth 1 -type d -print0 2>/dev/null || true
             done; } | sort -z)
}

# Include the primary checkout when protecting refs. Only linked worktrees
# enter the worktree deletion lists.
read_worktrees() {
  local list line br common gitdir current_path="" current_head=""
  list="$(git worktree list --porcelain 2>/dev/null)" && [[ -n "$list" ]] || return 1
  worktree_paths=()
  worktree_branches=()
  detached_paths=()
  detached_heads=()
  operation_branches=()
  while IFS= read -r line; do
    if [[ "$line" == worktree\ * ]]; then
      current_path="${line#worktree }"
      current_head=""
    elif [[ "$line" == HEAD\ * ]]; then
      current_head="${line#HEAD }"
    elif [[ "$line" == detached ]]; then
      if [[ "$current_path" != "$main_worktree" ]]; then
        detached_paths+=("$current_path")
        detached_heads+=("$current_head")
      fi
    elif [[ "$line" == branch\ refs/heads/* ]]; then
      br="${line#branch refs/heads/}"
      worktree_paths+=("$current_path")
      worktree_branches+=("$br")
    fi
  done <<< "$list"
  # Read from the admin dirs, not through each checkout: one switched to another
  # branch mid-operation is not detached, and a broken one cannot be asked.
  common="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 1
  for gitdir in "$common" "$common"/worktrees/*; do
    while IFS= read -r br; do
      [[ -z "$br" ]] || operation_branches+=("$br")
    done < <(git_operation_branches "$gitdir")
  done

}

original_chain="$(startup_chain)" || original_chain=""

if [[ "$mode" == caller-agent ]]; then
  table="$(TZ=UTC0 LC_ALL=C ps -ww -axo pid=,ppid=,lstart=,command= 2>/dev/null)" && [[ -n "$table" ]] \
    || { echo "cannot read the process table" >&2; exit 1; }
  printf '%s\n' "$table" | awk -v self="$$" "$awk_agent"'
    $1 ~ /^[1-9][0-9]*$/ {
      parent[$1] = $2
      started[$1] = $3 " " $4 " " $5 " " $6 " " $7
      line = $0
      for (i = 1; i <= 7; i++) sub(/^[ \t]*[^ \t]+/, "", line)
      sub(/^[ \t]+/, "", line)
      command[$1] = line
    }
    END {
      for (p = parent[self]; (p in command) && !seen[p]++; p = parent[p]) {
        name = agent(command[p])
        if (name != "") { print p "\t" started[p] "\t" name; exit 0 }
      }
      exit 1
    }' || exit 1
  exit 0
fi

report_session() {
  local path="$1" state found=idle kind
  state="$(classify_worktree_processes "$path")"
  for kind in unknown agent process-churn caller busy leftover; do
    if awk -F '\t' -v k="$kind" '$1 == k { found = 1 } END { exit !found }' <<< "$state"; then
      found="$kind"
      break
    fi
  done
  printf 'session\t%s\t%s\t%s\n' "$(canonical_path "$path")" "$found" "$(show_agents "$state")"
}

scanned=0; with_candidates=0; clean=0; errors=0; unmerged_total=0; kept_unmerged=0
deleted_local=0; deleted_remote=0; removed_worktrees=0; skipped=0; deleted_handoffs=0

for repo in "$git_root"/*/; do
  repo="${repo%/}"
  [[ -d "$repo/.git" ]] || continue
  name="$(basename "$repo")"
  main_worktree="$(canonical_path "$repo")"

  [[ ${#only_repos[@]} -gt 0 ]] && ! contains "$name" "${only_repos[@]}" && continue
  [[ ${#exclude_repos[@]} -gt 0 ]] && contains "$name" "${exclude_repos[@]}" && continue

  only_branches=()
  if [[ ${#only_paths[@]} -gt 0 ]]; then
    cd "$repo"
    read_worktrees || continue
    has_target=false
    for i in "${!worktree_paths[@]}"; do
      [[ "${worktree_paths[$i]}" != "$main_worktree" ]] || continue
      if contains "$(canonical_path "${worktree_paths[$i]}")" "${only_paths[@]}"; then
        has_target=true
        only_branches+=("${worktree_branches[$i]}")
      fi
    done
    for p in ${detached_paths[@]+"${detached_paths[@]}"}; do
      contains "$(canonical_path "$p")" "${only_paths[@]}" && has_target=true
    done
    # `sessions` also reports the primary checkout, detached or not.
    [[ "$mode" != sessions ]] || ! contains "$(canonical_path "$main_worktree")" "${only_paths[@]}" || has_target=true
    $has_target || continue
  fi

  if [[ "$mode" == sessions ]]; then
    reported_main=""
    for p in "$main_worktree" ${worktree_paths[@]+"${worktree_paths[@]}"} ${detached_paths[@]+"${detached_paths[@]}"}; do
      [[ "$p" != "$main_worktree" || -z "${reported_main:-}" ]] || continue
      [[ "$p" != "$main_worktree" ]] || reported_main=1
      ! contains "$(canonical_path "$p")" "${only_paths[@]}" || report_session "$p"
    done
    continue
  fi

  scanned=$((scanned + 1))
  cd "$repo"

  if ! git fetch --prune origin >/dev/null 2>&1; then
    echo "repo=$name status=fetch-failed"
    errors=$((errors + 1))
    continue
  fi

  # Trust actual remote refs over naming heuristics — a repo can adopt
  # git-flow-style branch names (docs, feature/* prefixes) without ever
  # having pushed a develop branch, which would otherwise misfire "gitflow"
  # and point at a trunk ref that doesn't exist.
  flow="github"
  trunk="main"
  git show-ref --verify --quiet refs/remotes/origin/master && trunk="master"
  if git show-ref --verify --quiet refs/remotes/origin/develop; then
    flow="gitflow"
    trunk="develop"
  fi

  if ! git show-ref --verify --quiet "refs/remotes/origin/$trunk"; then
    echo "repo=$name status=no-trunk"
    errors=$((errors + 1))
    continue
  fi

  current_branch="$(git branch --show-current)"
  # Deployment and release branches stay merged into trunk by design, and the
  # remote default branch may differ from trunk: never delete them.
  default_branch="$(git symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  default_branch="${default_branch#origin/}"
  # Matched as a regex below: escape it so an odd name stays literal.
  default_branch="$(printf '%s' "$default_branch" | sed 's/[][\.*^$+?(){}|]/\\&/g')"
  keep_re="$trunk|main|master|develop|HEAD|staging|production|prod|gh-pages|release/.*|hotfix/.*|support/.*${default_branch:+|$default_branch}"

  # Use the full refname and strip refs/heads/ ourselves rather than
  # %(refname:short): a local branch whose name collides with a remote name
  # (e.g. a stray branch literally called "origin") gets disambiguated by
  # :short into "heads/origin", which git branch -d then rejects outright.
  mapfile -t local_candidates < <(git branch --merged "origin/$trunk" --format='%(refname)' \
    | sed -n 's#^refs/heads/##p' | deletable_local_branches)

  mapfile -t remote_candidates < <(git branch -r --merged "origin/$trunk" --format='%(refname:short)' \
    | sed -n 's#^origin/##p' | grep -vE "^($keep_re)$" || true)

  # Squash-merged PRs never land as an ancestor of trunk, so --merged above
  # misses them (common under GitHub flow). Cross-check via gh, best-effort —
  # but keep these in separate buckets (local_squash_verified/unverified) rather than
  # folding them into local_candidates: `git branch -d` verifies ancestry
  # against trunk, and a squash-merged branch structurally never satisfies
  # that (the squash creates a new commit trunk-side), so -d will always
  # refuse it. Reporting it identically to a real --merged candidate in scan
  # promised a deletion apply could never deliver, and the resulting "skip
  # ... not-fully-merged" read as a false claim when gh had just said the PR
  # *was* merged. Keeping the bucket distinct lets both modes describe it
  # accurately instead of retrying a check that's guaranteed to fail.
  local_squash_verified=()
  local_squash_unverified=()
  declare -A merged_pr_by_title=()
  declare -A merged_heads=()
  if command -v gh >/dev/null 2>&1 && gh repo view >/dev/null 2>&1; then
    # A branch name can be reused across several merged PRs over time (e.g.
    # feature/x merged, then reopened and merged again later). Collect every
    # merge-commit oid gh reports for a given headRefName before deciding
    # verified/unverified, instead of classifying per PR row as they stream
    # in — otherwise the same branch can land in both buckets depending on
    # which merge commit happened to be checked last.
    declare -A branch_oids=()
    while IFS=$'\x1f' read -r b head_oid oid pr_number pr_title; do
      [[ -z "$b" ]] && continue
      [[ -n "$pr_title" && -z "${merged_pr_by_title[$pr_title]:-}" ]] && merged_pr_by_title["$pr_title"]="#$pr_number"
      branch_oids["$b"]="${branch_oids[$b]:-}${branch_oids[$b]:+ }$oid"
      merged_heads["$b"]="${merged_heads[$b]:-} $head_oid "
      # A branch name reused after its PR merged (e.g. a bot force-pushing one stable name) carries new, unmerged
      # commits: only treat the remote as merged when its tip is exactly what the PR merged.
      [[ "$(git rev-parse -q --verify "refs/remotes/origin/$b" 2>/dev/null)" == "$head_oid" ]] && remote_candidates+=("$b")
    done < <(gh pr list --state merged --base "$trunk" --json headRefName,mergeCommit,headRefOid,number,title \
      --jq '.[] | "\(.headRefName)\u001f\(.headRefOid)\u001f\(.mergeCommit.oid // "")\u001f\(.number)\u001f\(.title)"' --limit 100 2>/dev/null || true)

    for b in "${!branch_oids[@]}"; do
      git show-ref --verify --quiet "refs/heads/$b" || continue
      [[ "$b" != "$current_branch" ]] || continue
      contains "$b" "${local_candidates[@]}" && continue
      # A squash merge lands as a new commit on trunk, so this branch is
      # never a git ancestor of trunk and --merged above can't see it.
      # `gh` confirming the PR merged only proves headRefName matched at
      # merge time — it says nothing about whether the local branch has
      # since picked up extra commits. Compare each side's own patch (see
      # patch_id_equivalent above): a match on any of the branch's merge
      # commits means nothing would be lost, so it's safe to auto -D;
      # otherwise fall back to manual review.
      verified=false
      for oid in ${branch_oids[$b]}; do
        if [[ -n "$oid" ]] && git cat-file -e "$oid" 2>/dev/null \
           && patch_id_equivalent "$b" "$oid"; then
          verified=true
          break
        fi
      done
      if [[ "$verified" == true ]] || branch_fully_cherry_merged "$b" \
         || branch_adds_nothing_to_trunk "$b"; then
        local_squash_verified+=("$b")
      else
        local_squash_unverified+=("$b")
      fi
    done
  fi

  # Re-apply the trunk/main/master/develop/HEAD safety exclusion here, not just
  # to the --merged-based list above: the gh cross-check below appends branch
  # names from PR headRefName unfiltered, and a real "sync main back into
  # develop" PR has headRefName=main — without this, that would let the
  # protected trunk names back into the candidate list.
  mapfile -t local_candidates < <(printf '%s\n' "${local_candidates[@]}" \
    | deletable_local_branches | sort -u)
  mapfile -t local_squash_verified < <(printf '%s\n' "${local_squash_verified[@]}" \
    | deletable_local_branches | sort -u)
  mapfile -t local_squash_unverified < <(printf '%s\n' "${local_squash_unverified[@]}" \
    | deletable_local_branches | sort -u)
  mapfile -t remote_candidates < <(printf '%s\n' "${remote_candidates[@]}" \
    | grep -vE "^($keep_re)$" | grep -v '^$' | sort -u || true)

  # A branch with an open PR is never cleanup material, even if an earlier PR under the same name merged.
  # Fail closed: if the lookup fails we cannot know which remote branches back an
  # open PR, and deleting one closes that PR, so remote deletion is skipped.
  open_prs_known=true
  open_pr_branches=()
  declare -A open_pr_number=()
  if open_pr_out="$(gh pr list --state open --json headRefName,number --jq '.[] | "\(.headRefName)\t\(.number)"' --limit 200 2>/dev/null)"; then
    while IFS=$'\t' read -r b pr_number; do
      [[ -n "$b" ]] || continue
      open_pr_branches+=("$b")
      open_pr_number["$b"]="${pr_number:+#$pr_number}"
      open_pr_number["$b"]="${open_pr_number[$b]:-open}"
    done <<<"$open_pr_out"
  else
    open_prs_known=false
  fi
  drop_open_pr_branches() {
    local b
    for b in "$@"; do
      contains "$b" "${open_pr_branches[@]}" || echo "$b"
    done
  }
  mapfile -t local_candidates < <(drop_open_pr_branches "${local_candidates[@]}")
  mapfile -t local_squash_verified < <(drop_open_pr_branches "${local_squash_verified[@]}")
  mapfile -t local_squash_unverified < <(drop_open_pr_branches "${local_squash_unverified[@]}")
  mapfile -t remote_candidates < <(drop_open_pr_branches "${remote_candidates[@]}")

  $local_only && remote_candidates=()
  $remote_only && local_candidates=() && local_squash_verified=() && local_squash_unverified=()
  remote_skipped_unknown=false
  if ! $open_prs_known && [[ ${#remote_candidates[@]} -gt 0 ]]; then
    remote_skipped_unknown=true
    remote_candidates=()
  fi

  if ! read_worktrees; then
    echo "repo=$name status=worktree-list-failed"
    errors=$((errors + 1))
    continue
  fi

  repo_excludes=("${excludes[@]}")
  repo_excludes+=(${operation_branches[@]+"${operation_branches[@]}"})
  # A checkout may have switched branch during the fetch: target what it holds now, so the branch it left is protected.
  only_branches=()
  for i in "${!worktree_paths[@]}"; do
    [[ ${#only_paths[@]} -gt 0 && "${worktree_paths[$i]}" != "$main_worktree" ]] || continue
    ! contains "$(canonical_path "${worktree_paths[$i]}")" "${only_paths[@]}" || only_branches+=("${worktree_branches[$i]}")
  done
  if [[ ${#only_paths[@]} -gt 0 ]]; then
    # Everything outside the targeted worktrees is excluded, so the regular
    # selection below only ever sees them and their branches.
    for i in "${!worktree_paths[@]}"; do
      contains "$(canonical_path "${worktree_paths[$i]}")" "${only_paths[@]}" \
        || exclude_paths+=("$(canonical_path "${worktree_paths[$i]}")")
    done
    for p in ${detached_paths[@]+"${detached_paths[@]}"}; do
      contains "$(canonical_path "$p")" "${only_paths[@]}" || exclude_paths+=("$(canonical_path "$p")")
    done
    while IFS= read -r b; do
      [[ -n "$b" && "$b" != remotes/origin/HEAD ]] || continue
      b="${b#heads/}"
      b="${b#remotes/origin/}"
      contains "$b" ${only_branches[@]+"${only_branches[@]}"} || repo_excludes+=("$b")
    done < <(git for-each-ref --format='%(refname:lstrip=1)' refs/heads refs/remotes/origin)
  fi
  for i in "${!worktree_paths[@]}"; do
    path_excluded "${worktree_paths[$i]}" && repo_excludes+=("${worktree_branches[$i]}")
  done

  # Linked worktrees outside the managed layouts are reported as discovery only: the report neither selects nor protects
  # them. The removal rules below decide each one as for any linked worktree.
  candidate_worktrees=()
  [[ ${#worktree_paths[@]} -eq 0 ]] || candidate_worktrees+=("${worktree_paths[@]}")
  [[ ${#detached_paths[@]} -eq 0 ]] || candidate_worktrees+=("${detached_paths[@]}")
  if [[ ${#candidate_worktrees[@]} -gt 0 ]]; then
    for p in "${candidate_worktrees[@]}"; do
      [[ -d "$p" ]] || continue
      cp="$(canonical_path "$p")"
      [[ "$cp" != "$main_worktree" ]] || continue
      case "$cp" in
        "$main_worktree/.worktrees/"*) continue ;;
      esac
      path_excluded "$p" && continue
      if [[ ${#only_paths[@]} -gt 0 ]]; then contains "$cp" "${only_paths[@]}" || continue; fi
      echo "repo=$name misplaced-worktree=$cp"
    done
  fi

  kept_local=()
  for b in "${local_candidates[@]}"; do
    contains "$b" "${repo_excludes[@]}" || kept_local+=("$b")
  done
  kept_local_squash_verified=()
  for b in "${local_squash_verified[@]}"; do
    contains "$b" "${repo_excludes[@]}" || kept_local_squash_verified+=("$b")
  done
  kept_local_squash_unverified=()
  for b in "${local_squash_unverified[@]}"; do
    contains "$b" "${repo_excludes[@]}" || kept_local_squash_unverified+=("$b")
  done
  kept_remote=()
  for b in "${remote_candidates[@]}"; do
    contains "$b" "${repo_excludes[@]}" || kept_remote+=("$b")
  done

  # A branch can look fully merged (zero commits ahead of trunk — e.g. it was
  # created off trunk and trunk simply moved past it) while its worktree still
  # holds real, uncommitted edits. Deleting the branch/worktree in that case
  # would discard work that was never merged, just never committed. Detect
  # that before deciding what to remove, and pull the branch out of the
  # deletion candidates entirely — the worktree is the only ref holding it.
  # A branch that was only ever created, never committed to, isn't "merged"
  # work — it just trivially satisfies the ancestry check because it has zero
  # commits. Deleting it could throw away a workspace someone set up to start
  # on, not a completed task. Protect it the same way as a dirty worktree:
  # pull it out of every deletion candidate list, report it separately.
  dirty_worktrees=()
  dirty_details=()
  dirty_reasons=()
  new_empty_worktrees=()
  stale_empty_worktrees=()
  active_worktrees=()
  active_details=()
  active_reasons=()
  declare -A process_states=() late_protected=()
  active_branches=()
  protected_branches=()
  remote_kept_branches=()
  for i in "${!worktree_branches[@]}"; do
    br="${worktree_branches[$i]}"
    path="${worktree_paths[$i]}"
    if needs_merged_pr "$path"; then
      tip="$(git rev-parse -q --verify "refs/heads/$br" 2>/dev/null)" || tip=""
      if [[ -z "$tip" || "${merged_heads[$br]:-}" != *" $tip "* ]]; then
        active_worktrees+=("$path:$br")
        active_branches+=("$br")
        active_details+=("")
        active_reasons+=(managed-marker-missing)
        protected_branches+=("$br")
        # Also shields trunk recaps and plans, which expire by age.
        repo_excludes+=("$br")
        continue
      fi
    fi
    local_candidate=false
    if contains "$br" "${kept_local[@]}" || contains "$br" "${kept_local_squash_verified[@]}" \
      || contains "$br" "${kept_local_squash_unverified[@]}"; then
      local_candidate=true
    fi
    if ! $local_candidate && ! contains "$br" "${kept_remote[@]}"; then continue; fi
    # Switched to another branch mid-operation: removing the checkout would lose the operation's state.
    if [[ "$path" != "$main_worktree" ]] && git_operation_in_progress "$path"; then
      active_worktrees+=("$path:$br")
      active_branches+=("$br")
      active_details+=("")
      active_reasons+=(git-operation)
      protected_branches+=("$br")
      continue
    fi
    state="$(classify_worktree_processes "$path")"
    process_states["$path"]="$state"
    reason="$(process_keep_reason "$state")"
    [[ -z "$reason" ]] && worktree_recently_active "$path" && reason=recent
    if [[ -n "$reason" ]]; then
      active_worktrees+=("$path:$br")
      active_branches+=("$br")
      active_details+=("$(show_agents "$state")")
      active_reasons+=("$reason")
      protected_branches+=("$br")
    elif ! $local_candidate; then
      # Only its remote is a candidate (--remote-only, or local commits past the
      # merged tip): uncommitted or new work there still needs that remote.
      if [[ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]] || worktree_branch_is_new_empty "$br"; then
        remote_kept_branches+=("$br")
      fi
      continue
    elif [[ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]]; then
      dirty_worktrees+=("$path:$br")
      dirty_details+=("$(worktree_dirty_summary "$path")")
      dirty_reasons+=(uncommitted-changes)
      protected_branches+=("$br")
      remote_kept_branches+=("$br")
    elif worktree_branch_is_new_empty "$br"; then
      if worktree_is_stale_empty "$br" "$path" "$state"; then
        stale_empty_worktrees+=("$path:$br")
      else
        new_empty_worktrees+=("$path:$br")
        remote_kept_branches+=("$br")
      fi
      protected_branches+=("$br")
    fi
  done
  if [[ ${#protected_branches[@]} -gt 0 ]]; then
    tmp=()
    for b in "${kept_local[@]}"; do contains "$b" "${protected_branches[@]}" || tmp+=("$b"); done
    kept_local=("${tmp[@]}")
    tmp=()
    for b in "${kept_local_squash_verified[@]}"; do contains "$b" "${protected_branches[@]}" || tmp+=("$b"); done
    kept_local_squash_verified=("${tmp[@]}")
    tmp=()
    for b in "${kept_local_squash_unverified[@]}"; do contains "$b" "${protected_branches[@]}" || tmp+=("$b"); done
    kept_local_squash_unverified=("${tmp[@]}")
  fi

  worktree_removals=()
  for i in "${!worktree_branches[@]}"; do
    [[ "${worktree_paths[$i]}" != "$main_worktree" ]] || continue
    br="${worktree_branches[$i]}"
    (contains "$br" "${kept_local[@]}" || contains "$br" "${kept_local_squash_verified[@]}" \
     || contains "$br" "${kept_local_squash_unverified[@]}") \
      && worktree_removals+=("${worktree_paths[$i]}:$br")
  done

  # Everything else is only reported: not proven merged, so never removed.
  unmerged_worktrees=()
  unmerged_details=()
  unmerged_branches=()
  equivalent_worktrees=()
  equivalent_details=()
  equivalent_branches=()
  equivalent_refs=()
  if ! $remote_only; then
    for i in "${!worktree_branches[@]}"; do
      br="${worktree_branches[$i]}"
      path="${worktree_paths[$i]}"
      [[ "$path" != "$main_worktree" ]] || continue
      contains "$br" "${repo_excludes[@]}" && continue
      contains "$path:$br" "${worktree_removals[@]}" && continue
      contains "$path:$br" "${dirty_worktrees[@]}" && continue
      contains "$path:$br" "${new_empty_worktrees[@]}" && continue
      contains "$path:$br" "${stale_empty_worktrees[@]}" && continue
      contains "$path:$br" "${active_worktrees[@]}" && continue
      if ! worktree_recently_active "$path" && worktree_equivalence_eligible "$path" "refs/heads/$br" "$br"; then
        state="$(classify_worktree_processes "$path")"
        if [[ "$state" == process-churn* ]]; then
          active_worktrees+=("$path:$br")
          active_branches+=("$br")
          active_details+=("$(show_agents "$state")")
          active_reasons+=(process-churn)
          continue
        fi
        if worktree_is_idle "$path" "$state"; then
          equivalent_worktrees+=("$path:$br")
          equivalent_branches+=("$br")
          equivalent_refs+=("refs/heads/$br")
          equivalent_details+=("$(unmerged_worktree_summary "$path" "refs/heads/$br" "$br")")
          continue
        fi
      fi
      unmerged_worktrees+=("$path:$br")
      unmerged_branches+=("$br")
      unmerged_details+=("$(unmerged_worktree_summary "$path" "refs/heads/$br" "$br")")
    done
    for i in "${!detached_paths[@]}"; do
      path="${detached_paths[$i]}"
      sha="${detached_heads[$i]}"
      path_excluded "$path" && continue
      sha_excluded "$sha" && continue
      if git_operation_in_progress "$path"; then
        active_worktrees+=("$path:(detached ${sha:0:7})")
        active_details+=("")
        active_reasons+=(git-operation)
        continue
      fi
      if needs_merged_pr "$path"; then
        active_worktrees+=("$path:(detached ${sha:0:7})")
        active_details+=("")
        active_reasons+=(managed-marker-missing)
        continue
      fi
      state="$(classify_worktree_processes "$path")"
      reason="$(process_keep_reason "$state")"
      if [[ -n "$reason" ]]; then
        active_worktrees+=("$path:(detached ${sha:0:7})")
        active_details+=("$(show_agents "$state")")
        active_reasons+=("$reason")
        continue
      fi
      if ! worktree_recently_active "$path" && worktree_equivalence_eligible "$path" "$sha" "" && worktree_is_idle "$path" "$state"; then
        equivalent_worktrees+=("$path:(detached ${sha:0:7})")
        equivalent_branches+=("")
        equivalent_refs+=("$sha")
        equivalent_details+=("$(unmerged_worktree_summary "$path" "$sha" "")")
        continue
      fi
      unmerged_worktrees+=("$path:(detached ${sha:0:7})")
      unmerged_branches+=("")
      unmerged_details+=("$(unmerged_worktree_summary "$path" "$sha" "")")
    done
  fi

  # Deleting the remote branch of a live session would break its next push; a
  # dirty or new-empty worktree still needs its remote to push its work.
  remote_kept_branches+=(${active_branches[@]+"${active_branches[@]}"})
  if [[ ${#remote_kept_branches[@]} -gt 0 ]]; then
    tmp=()
    for b in "${kept_remote[@]}"; do contains "$b" "${remote_kept_branches[@]}" || tmp+=("$b"); done
    kept_remote=("${tmp[@]}")
  fi

  # Scan predicts the recaps of branches apply will delete; apply re-derives
  # them after its deletions, so a branch that fails to delete keeps its recap.
  handoff_removals=()
  handoff_reasons=()
  if ! $keep_handoffs && ! $remote_only; then
    apply_deletes=()
    for b in "${kept_local[@]}" "${kept_local_squash_verified[@]}"; do apply_deletes+=("heads/$b"); done
    for wt in "${stale_empty_worktrees[@]}"; do apply_deletes+=("heads/${wt##*:}"); done
    $remove_equivalent && for b in "${equivalent_branches[@]}"; do [[ -n "$b" ]] && apply_deletes+=("heads/$b"); done
    for b in "${kept_remote[@]}"; do apply_deletes+=("remotes/origin/$b"); done
    while IFS=$'\t' read -r f r; do
      handoff_removals+=("$f")
      handoff_reasons+=("$r")
    done < <(stale_handoffs ${apply_deletes[@]+"${apply_deletes[@]}"})
  fi

  if [[ "$mode" == apply ]]; then
    # The marker lets the orphan pass below find the store of a deleted clone.
    common="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
    if [[ -n "$common" && -d "$(agent_store "$common")" ]]; then
      [[ "$(cat "$(agent_store "$common")/git-common-dir" 2>/dev/null)" == "$common" ]] \
        || printf '%s\n' "$common" > "$(agent_store "$common")/git-common-dir" 2>/dev/null || true
    fi
  fi

  if [[ ${#kept_local[@]} -eq 0 && ${#kept_local_squash_verified[@]} -eq 0 \
        && ${#kept_local_squash_unverified[@]} -eq 0 && ${#kept_remote[@]} -eq 0 \
        && ${#worktree_removals[@]} -eq 0 && ${#dirty_worktrees[@]} -eq 0 \
        && ${#active_worktrees[@]} -eq 0 \
        && ${#new_empty_worktrees[@]} -eq 0 && ${#stale_empty_worktrees[@]} -eq 0 \
        && ${#unmerged_worktrees[@]} -eq 0 && ${#equivalent_worktrees[@]} -eq 0 \
        && ${#handoff_removals[@]} -eq 0 ]] \
        && ! $remote_skipped_unknown; then
    clean=$((clean + 1))
    continue
  fi
  with_candidates=$((with_candidates + 1))
  unmerged_total=$((unmerged_total + ${#unmerged_worktrees[@]}))

  if [[ "$mode" == "scan" ]]; then
    echo "repo=$name flow=$flow trunk=$trunk"
    [[ ${#kept_local[@]} -gt 0 ]] && echo "  local: ${kept_local[*]}"
    [[ ${#kept_local_squash_verified[@]} -gt 0 ]] && echo "  local-squash-merged-verified (branch's content confirmed on trunk, via merge-commit patch match, per-commit cherry match, or merge-tree no-op: will auto -D): ${kept_local_squash_verified[*]}"
    [[ ${#kept_local_squash_unverified[@]} -gt 0 ]] && echo "  local-squash-merged-unverified (confirmed via merged PR but branch's own patch differs from the merge commit or it's unavailable locally — git branch -d will safely refuse, needs manual -D after review): ${kept_local_squash_unverified[*]}"
    [[ ${#kept_remote[@]} -gt 0 ]] && echo "  remote: ${kept_remote[*]}"
    [[ ${#worktree_removals[@]} -gt 0 ]] && echo "  worktrees: ${worktree_removals[*]}"
    for wt in "${worktree_removals[@]}"; do
      path="${wt%:*}"
      pids="$(show_processes "${process_states[$path]}")"
      [[ -n "$pids" ]] && echo "  running-processes (will be killed on apply): ${wt%:*}: $pids"
    done
    for wt in "${worktree_removals[@]}" "${stale_empty_worktrees[@]}" "${equivalent_worktrees[@]}"; do
      note="$(worktree_submodule_note "${wt%:*}")"
      [[ -z "$note" ]] || echo "  worktree-submodules: ${wt%:*}$note"
    done
    for i in "${!active_worktrees[@]}"; do
      case "${active_reasons[$i]}" in
        caller-worktree) echo "  caller-worktree (caller uses it, worktree and branch kept): ${active_worktrees[$i]}" ;;
        process-churn) echo "  process-churn (cwd observation incomplete, worktree and branch kept): ${active_worktrees[$i]} [${active_details[$i]% }]" ;;
        git-operation) echo "  git-operation (rebase or bisect in progress, worktree and branch kept): ${active_worktrees[$i]}" ;;
        recent) echo "  recent (active within ${min_idle_minutes}m, worktree and branch kept): ${active_worktrees[$i]}" ;;
        managed-marker-missing) echo "  managed-marker-missing (no merged pull request matches its head, worktree and branch kept): ${active_worktrees[$i]}" ;;
        agent-session) echo "  agent-session (worktree and branch kept): ${active_worktrees[$i]} [pid:agent=${active_details[$i]% }]" ;;
      esac
    done
    for i in "${!dirty_worktrees[@]}"; do
      echo "  dirty-worktree (uncommitted changes, branch kept, not touched): ${dirty_worktrees[$i]} [${dirty_details[$i]}]"
    done
    for i in "${!equivalent_worktrees[@]}"; do
      echo "  worktree-equivalent (content on trunk, removable with --remove-equivalent): ${equivalent_worktrees[$i]} [${equivalent_details[$i]}]"
    done
    for i in "${!unmerged_worktrees[@]}"; do
      echo "  unmerged-worktree (not proven merged, never removed): ${unmerged_worktrees[$i]} [${unmerged_details[$i]}]"
    done
    $remote_skipped_unknown && echo "  open-prs-unknown (gh pr list failed, remote deletion skipped for this repo)"
    [[ ${#new_empty_worktrees[@]} -gt 0 ]] && echo "  worktrees-new-empty (branch created but never committed to, branch kept, not touched): ${new_empty_worktrees[*]}"
    [[ ${#stale_empty_worktrees[@]} -gt 0 ]] && echo "  worktrees-stale-empty (never committed to, branch older than ${stale_empty_days}d, clean and idle: worktree and branch removed on apply): ${stale_empty_worktrees[*]}"
    for i in "${!handoff_removals[@]}"; do
      echo "  stale-handoff (recap or plans of a gone branch, or trunk/detached ones older than ${handoff_days}d: removed on apply): ${handoff_removals[$i]} [${handoff_reasons[$i]}]"
    done
  else
    for wt in "${stale_empty_worktrees[@]}"; do
      path="${wt%:*}"
      br="${wt##*:}"
      # Re-check right before acting: the worktree may have been picked up
      # since the scan. Never kill anything here; an in-use one is skipped.
      state=""
      if git_operation_in_progress "$path"; then
        late_protected["$br"]=1
        echo "repo=$name skip-worktree=$path branch=$br reason=git-operation"
        skipped=$((skipped + 1))
        continue
      fi
      if [[ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]] \
         || ! worktree_branch_is_new_empty "$br" \
         || ! { state="$(classify_worktree_processes "$path")"; worktree_is_stale_empty "$br" "$path" "$state"; }; then
        late_protected["$br"]=1
        reason=stale-empty-changed
        [[ "$state" == process-churn* ]] && reason="$(process_skip_reason "$state")"
        echo "repo=$name skip-worktree=$path branch=$br reason=$reason"
        skipped=$((skipped + 1))
        continue
      fi
      if ! remove_worktree "$path"; then
        report_worktree_kept "$path" "$br"
        continue
      fi
      echo "repo=$name removed-worktree=$path reason=stale-empty$($remove_forced && echo ' submodules=removed-clean')"
      removed_worktrees=$((removed_worktrees + 1))
      if ! git merge-base --is-ancestor "$br" "origin/$trunk" 2>/dev/null; then
        echo "repo=$name skip-local=$br reason=not-fully-merged"
        skipped=$((skipped + 1))
      elif err="$(git branch -D "$br" 2>&1 >/dev/null)"; then
        echo "repo=$name deleted-local=$br reason=stale-empty"
        deleted_local=$((deleted_local + 1))
      else
        echo "repo=$name skip-local=$br reason=$(branch_delete_reason "$br" "$err")"
        skipped=$((skipped + 1))
      fi
    done
    for wt in "${worktree_removals[@]}"; do
      path="${wt%:*}"
      br="${wt##*:}"
      if worktree_recently_active "$path"; then
        late_protected["$br"]=1
        echo "repo=$name skip-worktree=$path branch=$br reason=recent"
        skipped=$((skipped + 1))
        continue
      fi
      if ! stop_worktree_processes "$path"; then
        late_protected["$br"]=1
        echo "repo=$name skip-worktree=$path branch=$br reason=$stop_reason"
        skipped=$((skipped + 1))
        continue
      fi
      if git_operation_in_progress "$path"; then
        late_protected["$br"]=1
        echo "repo=$name skip-worktree=$path branch=$br reason=git-operation"
        skipped=$((skipped + 1))
        continue
      fi
      if remove_worktree "$path"; then
        echo "repo=$name removed-worktree=$path$($remove_forced && echo ' submodules=removed-clean')"
        removed_worktrees=$((removed_worktrees + 1))
      else
        report_worktree_kept "$path" "$br"
      fi
    done
    for i in "${!equivalent_worktrees[@]}"; do
      ew="${equivalent_worktrees[$i]}"
      path="${ew%:*}"
      br="${equivalent_branches[$i]}"
      if ! $remove_equivalent; then
        echo "repo=$name keep-worktree=$path branch=${ew##*:} reason=equivalent-not-enabled ${equivalent_details[$i]}"
        kept_unmerged=$((kept_unmerged + 1))
        continue
      fi
      # The bucket was derived moments ago in this run; re-prove right before acting.
      state=""
      if ! worktree_equivalence_eligible "$path" "${equivalent_refs[$i]}" "$br" \
         || ! { state="$(classify_worktree_processes "$path")"; worktree_is_idle "$path" "$state"; }; then
        if [[ -n "$br" ]]; then late_protected["$br"]=1; fi
        reason=equivalent-changed
        [[ "$state" == process-churn* ]] && reason="$(process_skip_reason "$state")"
        echo "repo=$name skip-worktree=$path branch=${ew##*:} reason=$reason"
        skipped=$((skipped + 1))
        continue
      fi
      if ! remove_worktree "$path"; then
        report_worktree_kept "$path" "$br"
        continue
      fi
      echo "repo=$name removed-worktree=$path reason=content-on-trunk$($remove_forced && echo ' submodules=removed-clean')"
      removed_worktrees=$((removed_worktrees + 1))
      [[ -n "$br" ]] || continue
      if ! worktree_branch_proven_on_trunk "$br"; then
        echo "repo=$name skip-local=$br reason=not-proven-on-trunk"
        skipped=$((skipped + 1))
      elif err="$(git branch -D "$br" 2>&1 >/dev/null)"; then
        echo "repo=$name deleted-local=$br reason=content-on-trunk"
        deleted_local=$((deleted_local + 1))
      else
        echo "repo=$name skip-local=$br reason=$(branch_delete_reason "$br" "$err")"
        skipped=$((skipped + 1))
      fi
    done
    for i in "${!active_worktrees[@]}"; do
      aw="${active_worktrees[$i]}"
      details="${active_details[$i]% }"
      echo "repo=$name keep-worktree=${aw%:*} branch=${aw##*:} reason=${active_reasons[$i]}${details:+ [$details]}"
      skipped=$((skipped + 1))
    done
    for i in "${!dirty_worktrees[@]}"; do
      dw="${dirty_worktrees[$i]}"
      echo "repo=$name skip-worktree=${dw%:*} branch=${dw##*:} reason=${dirty_reasons[$i]} [${dirty_details[$i]}]"
      skipped=$((skipped + 1))
    done
    for nw in "${new_empty_worktrees[@]}"; do
      echo "repo=$name keep-worktree=${nw%:*} branch=${nw##*:} reason=new-empty"
    done
    for i in "${!unmerged_worktrees[@]}"; do
      uw="${unmerged_worktrees[$i]}"
      echo "repo=$name keep-worktree=${uw%:*} branch=${uw##*:} reason=unmerged-worktree ${unmerged_details[$i]}"
      kept_unmerged=$((kept_unmerged + 1))
    done
    for b in "${kept_local[@]}"; do
      [[ -z "${late_protected[$b]:-}" ]] || continue
      # Ancestry vs origin/$trunk, not `git branch -d`'s HEAD/upstream check: a stale local trunk would refuse merged branches.
      if ! git merge-base --is-ancestor "$b" "origin/$trunk" 2>/dev/null; then
        echo "repo=$name skip-local=$b reason=not-fully-merged"
        skipped=$((skipped + 1))
      elif err="$(git branch -D "$b" 2>&1 >/dev/null)"; then
        echo "repo=$name deleted-local=$b"
        deleted_local=$((deleted_local + 1))
      else
        echo "repo=$name skip-local=$b reason=$(branch_delete_reason "$b" "$err")"
        skipped=$((skipped + 1))
      fi
    done
    for b in "${kept_local_squash_verified[@]}"; do
      [[ -z "${late_protected[$b]:-}" ]] || continue
      # Safe to force-delete: verified above that this branch's own patch
      # matches the PR's merge commit, so -D can't lose anything that -d's
      # ancestry check would have caught.
      if err="$(git branch -D "$b" 2>&1 >/dev/null)"; then
        echo "repo=$name deleted-local=$b reason=squash-merged-verified"
        deleted_local=$((deleted_local + 1))
      else
        echo "repo=$name skip-local=$b reason=$(branch_delete_reason "$b" "$err")"
        skipped=$((skipped + 1))
      fi
    done
    for b in "${kept_local_squash_unverified[@]}"; do
      [[ -z "${late_protected[$b]:-}" ]] || continue
      # Never attempt `git branch -d` here: by construction, membership in
      # this bucket means the branch failed both plain --merged (not a real
      # ancestor of trunk) and the squash patch-id/cherry checks above, so it
      # is NOT safely mergeable. `git branch -d`'s ancestry check compares
      # against the branch's own @{upstream} when one is configured, not
      # against trunk — if the branch's upstream is its own identical remote
      # counterpart, that check trivially passes regardless of whether the
      # branch is actually merged into trunk, silently deleting unmerged
      # work. Explicitly gate on ancestry-to-trunk first so this bucket can
      # never be deleted through that loophole; it always requires manual -D.
      if git merge-base --is-ancestor "$b" "origin/$trunk" 2>/dev/null \
         && git branch -d "$b" >/dev/null 2>&1; then
        echo "repo=$name deleted-local=$b"
        deleted_local=$((deleted_local + 1))
      else
        echo "repo=$name skip-local=$b reason=squash-merged-verify-manually"
        skipped=$((skipped + 1))
      fi
    done
    if $remote_skipped_unknown; then
      echo "repo=$name skip-remote-all reason=open-prs-unknown"
      skipped=$((skipped + 1))
    fi
    for b in "${kept_remote[@]}"; do
      [[ -z "${late_protected[$b]:-}" ]] || continue
      if ! read_worktrees; then
        echo "repo=$name skip-remote=$b reason=worktree-list-failed"
        skipped=$((skipped + 1))
        continue
      fi
      if contains "$b" ${operation_branches[@]+"${operation_branches[@]}"}; then
        echo "repo=$name skip-remote=$b reason=git-operation"
        skipped=$((skipped + 1))
        continue
      fi
      for i in "${!worktree_branches[@]}"; do
        [[ "${worktree_branches[$i]}" == "$b" ]] || continue
        path="${worktree_paths[$i]}"
        [[ -d "$path" ]] || continue
        reason="$(process_skip_reason "$(classify_worktree_processes "$path")")"
        if [[ -n "$reason" ]]; then
          echo "repo=$name skip-remote=$b reason=$reason"
          skipped=$((skipped + 1))
          continue 2
        fi
      done
      if git push origin --delete "$b" >/dev/null 2>&1; then
        echo "repo=$name deleted-remote=$b"
        deleted_remote=$((deleted_remote + 1))
      elif ! git ls-remote --exit-code --heads origin "$b" >/dev/null 2>&1; then
        echo "repo=$name already-deleted-remote=$b"
      else
        echo "repo=$name skip-remote=$b reason=push-delete-failed"
        skipped=$((skipped + 1))
      fi
    done
    if ! $keep_handoffs && ! $remote_only; then
      while IFS=$'\t' read -r f r; do
        if { if [[ -d "$f" ]]; then rm -rf -- "$f"; else rm -f -- "$f"; fi; } 2>/dev/null; then
          echo "repo=$name deleted-handoff=$f reason=$r"
          deleted_handoffs=$((deleted_handoffs + 1))
        else
          echo "repo=$name skip-handoff=$f reason=remove-failed"
          skipped=$((skipped + 1))
        fi
      done < <(stale_handoffs)
    fi
  fi
done

[[ "$mode" != sessions ]] || exit 0

# Stores whose recorded repository no longer exists (its parent directory still
# does). A store without a marker is never removed; a moved or renamed clone gets
# a new id and orphans its old store.
if ! $keep_handoffs && ! $remote_only && [[ ${#only_paths[@]} -eq 0 ]]; then
  for marker in "$(agent_store_root)"/*/git-common-dir; do
    [[ -f "$marker" ]] || continue
    recorded="$(cat "$marker")"
    [[ -n "$recorded" && ! -d "$recorded" ]] || continue
    # An unmounted volume or an unavailable parent is not a deleted clone.
    [[ -d "$(dirname "$(dirname "$recorded")")" ]] || continue
    dir="${marker%/git-common-dir}"
    path_excluded "$dir" && continue
    if [[ "$mode" == "scan" ]]; then
      echo "  stale-handoff (store of a deleted repository: removed on apply): $dir [repo-gone-on-apply]"
    elif rm -rf -- "$dir" 2>/dev/null; then
      echo "deleted-handoff=$dir reason=repo-gone"
      deleted_handoffs=$((deleted_handoffs + 1))
    else
      echo "skip-handoff=$dir reason=remove-failed"
      skipped=$((skipped + 1))
    fi
  done
fi

if [[ "$mode" == "scan" ]]; then
  echo "summary: scanned=$scanned with-candidates=$with_candidates clean=$clean errors=$errors unmerged-worktrees=$unmerged_total"
else
  echo "summary: deleted-local=$deleted_local deleted-remote=$deleted_remote removed-worktrees=$removed_worktrees skipped=$skipped kept-unmerged=$kept_unmerged deleted-handoffs=$deleted_handoffs"
fi
