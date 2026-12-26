#!/usr/bin/env python3
"""Report the running session's context size and the PR-checkpoint offer it calls for.

Pi records prompt usage in its session transcript, so the size is measured, not estimated.
references/handoff-offer.json holds the thresholds.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any
from collections.abc import Iterator, Mapping

ROOT = Path(__file__).resolve().parent.parent


def load_settings(root: Path = ROOT) -> int:
    path = root / 'references/handoff-offer.json'
    if not path.is_file():
        raise ValueError(f'Missing handoff offer settings: {path}')
    data = json.loads(path.read_text())
    threshold = data.get('handoffOfferContextTokens')
    if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold <= 0:
        raise ValueError('references/handoff-offer.json: handoffOfferContextTokens must be a positive integer')
    return threshold


def load_pi_settings(root: Path = ROOT) -> tuple[int, int, int]:
    """Return (offer threshold, automatic handoff threshold, mid-run offer timeout in seconds) for Pi."""
    threshold = load_settings(root)
    data = json.loads((root / 'references/handoff-offer.json').read_text())
    auto = data.get('handoffAutoContextTokens')
    if not isinstance(auto, int) or isinstance(auto, bool) or auto <= threshold:
        raise ValueError('references/handoff-offer.json: handoffAutoContextTokens must be an integer above '
                         'handoffOfferContextTokens')
    timeout = data.get('handoffOfferTimeoutSeconds')
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ValueError('references/handoff-offer.json: handoffOfferTimeoutSeconds must be a positive integer')
    return threshold, auto, timeout


def load_kiro_settings(root: Path = ROOT) -> int:
    """Return the context tokens at which Kiro compacts, so its PreCompact hook hands off instead."""
    path = root / 'references/handoff-offer.json'
    if not path.is_file():
        raise ValueError(f'Missing handoff offer settings: {path}')
    tokens = json.loads(path.read_text()).get('handoffKiroContextTokens')
    if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
        raise ValueError('references/handoff-offer.json: handoffKiroContextTokens must be a positive integer')
    return tokens


def records(path: Path) -> Iterator[dict[str, Any]]:
    with path.open() as handle:
        for line in handle:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def pi_branch(path: Path, session_id: str) -> list[dict[str, Any]]:
    rows = (row for row in records(path) if isinstance(row, dict))
    header = next(rows, {})
    if header.get('type') != 'session' or header.get('id') != session_id or header.get('version') not in (2, 3):
        raise ValueError('Pi session header does not match PI_SESSION_ID or a supported format')

    entries = {}
    leaf = None
    for row in rows:
        entry_id = row.get('id')
        if not isinstance(entry_id, str) or not entry_id or 'parentId' not in row or entry_id in entries:
            raise ValueError('Invalid Pi session entry')
        entries[entry_id] = row
        leaf = entry_id

    branch = []
    visited = set()
    while leaf is not None:
        if not isinstance(leaf, str) or leaf not in entries or leaf in visited:
            raise ValueError('Invalid Pi session branch')
        visited.add(leaf)
        row = entries[leaf]
        branch.append(row)
        leaf = row['parentId']
    return branch


def pi_usage(path: Path, session_id: str, provider: str, model: str) -> tuple[int | None, str | None]:
    edits: dict[str, bool] = {}
    for row in pi_branch(path, session_id):
        entry_type = row.get('type')
        if entry_type in ('compaction', 'branch_summary', 'model_change'):
            # Usage before a context rebuild or model change is not a measurement of the new prompt.
            break
        if entry_type == 'context_edit' and isinstance(row.get('targetId'), str) and 'replacement' in row:
            edits.setdefault(row['targetId'], row['replacement'] is None)
        message = row.get('message')
        if (entry_type != 'message' or edits.get(row['id']) or not isinstance(message, dict)
                or message.get('role') != 'assistant' or message.get('stopReason') in ('error', 'aborted')):
            continue
        if (message.get('provider'), message.get('model')) != (provider, model):
            raise ValueError('The latest Pi usage does not match the selected model')
        usage = message.get('usage')
        if not isinstance(usage, dict):
            raise ValueError('Missing Pi assistant usage')
        parts: list[Any] = [usage.get(key) for key in ('input', 'cacheRead', 'cacheWrite')]
        if any(type(part) is not int or part < 0 for part in parts):
            raise ValueError('Invalid Pi input usage')
        return sum(parts), model
    return None, None


def measure(client: str, env: Mapping[str, str] = os.environ) -> tuple[int | None, str | None]:
    if client == 'pi':
        keys = ('PI_SESSION_FILE', 'PI_SESSION_ID', 'PI_PROVIDER', 'PI_MODEL')
        for key in keys:
            if not env.get(key):
                raise ValueError(f'{key} is not set')
        path = Path(env['PI_SESSION_FILE'])
        if not path.is_absolute():
            raise ValueError('PI_SESSION_FILE must be absolute')
        return pi_usage(path, env['PI_SESSION_ID'], env['PI_PROVIDER'], env['PI_MODEL'])
    raise ValueError(f'Unsupported client: {client}')


def decide(tokens: int, threshold: int) -> str:
    return 'offer_handoff' if tokens >= threshold else 'none'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', choices=('pi',), required=True)
    args = parser.parse_args()
    try:
        threshold = load_settings()
        tokens, model = measure(args.client)
        if tokens is None or not model:
            raise ValueError('The transcript has no model call with usage yet')
    except (ValueError, OSError) as exc:
        print(f'context-size: {exc}', file=sys.stderr)
        return 1
    print(json.dumps({'client': args.client, 'tokens': tokens, 'model': model, 'threshold': threshold,
                      'action': decide(tokens, threshold)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
