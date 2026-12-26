#!/usr/bin/env python3
"""Hand off instead of compacting in Kiro CLI V3 (hooks installed by scripts/sync-kiro-hooks.py).

Kiro exposes no context size to hooks, so its automatic compaction is the signal: sync-compact-limit.py sets
the threshold to handoffKiroContextTokens. `precompact` (PreCompact, matcher ^auto$) cancels automatic compactions
while the session's handoff is pending, at most MAX_CANCELS times, because a turn cut short by the user never reaches
Stop. `stop` (Stop) then makes the agent run one more turn that applies the handoff skill. Each session hands off
once; after that, or after MAX_CANCELS cancellations in a session that never reaches Stop (subagents), compactions run
normally. Invalid input never blocks anything. Markers live in the system temporary directory.
"""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import IO

STATE = Path(tempfile.gettempdir()) / 'agent-config-kiro-handoff'
SESSION = re.compile(r'[A-Za-z0-9_-]{1,128}')
MAX_AGE = 7 * 24 * 3600
MAX_CANCELS = 3
CANCEL = 'agent-config: automatic compaction cancelled until the session hands off'
REASON = ('The context reached the automatic handoff threshold, so agent-config cancelled the compaction. '
          'Apply the handoff skill now with no arguments, then end your turn with its report. '
          'If you already wrote a handoff recap in this session, do not rewrite it: reply with its path and resume '
          'command only.')


def session_id(stream: IO[str]) -> str | None:
    try:
        data = json.load(stream)
    except ValueError:
        return None
    sid = data.get('session_id') if isinstance(data, dict) else None
    return sid if isinstance(sid, str) and SESSION.fullmatch(sid) else None


def prune(now: float) -> None:
    for path in STATE.glob('*'):
        try:
            if now - path.stat().st_mtime > MAX_AGE:
                path.unlink()
        except OSError:
            pass


def cancels(path: Path) -> int:
    """Count the cancellations recorded in a pending marker. An empty marker comes from the previous version."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return 0
    if not text:
        return 1
    return int(text) if re.fullmatch(r'[0-9]+', text) else MAX_CANCELS


def precompact(sid: str) -> int:
    """Return the exit code: 2 cancels the compaction."""
    STATE.mkdir(mode=0o700, exist_ok=True)
    prune(time.time())
    if (STATE / f'{sid}.done').exists():
        return 0
    pending = STATE / f'{sid}.pending'
    count = cancels(pending)
    if count >= MAX_CANCELS:
        return 0
    temp = pending.with_name(f'{pending.name}.{os.getpid()}.tmp')
    try:
        temp.write_text(str(count + 1))
        os.replace(temp, pending)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    print(CANCEL, file=sys.stderr)
    return 2


def stop(sid: str) -> int:
    pending = STATE / f'{sid}.pending'
    if not pending.exists():
        return 0
    os.replace(pending, STATE / f'{sid}.done')
    print(json.dumps({'decision': 'block', 'reason': REASON}))
    return 0


def main(argv: list[str], stream: IO[str] = sys.stdin) -> int:
    if len(argv) != 2 or argv[1] not in ('precompact', 'stop'):
        print('usage: kiro-handoff-hook.py precompact|stop < event.json', file=sys.stderr)
        return 1
    sid = session_id(stream)
    if sid is None:
        return 0
    try:
        return precompact(sid) if argv[1] == 'precompact' else stop(sid)
    except Exception as error:  # A Stop hook exiting 1 would feed the error to the agent as an instruction.
        print(f'agent-config handoff hook: {error}', file=sys.stderr)
        return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
