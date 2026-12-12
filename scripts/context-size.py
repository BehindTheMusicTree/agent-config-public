#!/usr/bin/env python3
"""Report the running session's context size and the PR-checkpoint offer it calls for.

Supported clients record prompt usage in the session transcript, so the size is measured,
not estimated. references/handoff-offer.json (packaged with the plugin,
unlike settings/) holds the threshold and the heavy models (substring match on the model id)
for which a cheaper model is worth offering.
"""
import argparse
import glob
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent


def load_settings(root=ROOT):
    path = root / 'references/handoff-offer.json'
    if not path.is_file():
        raise ValueError(f'Missing handoff offer settings: {path}')
    data = json.loads(path.read_text())
    threshold = data.get('handoffOfferContextTokens')
    if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold <= 0:
        raise ValueError('references/handoff-offer.json: handoffOfferContextTokens must be a positive integer')
    heavy = data.get('heavyModels')
    if not isinstance(heavy, list) or not heavy or not all(isinstance(m, str) and m for m in heavy):
        raise ValueError('references/handoff-offer.json: heavyModels must be a non-empty list of strings')
    return threshold, heavy


def load_pi_settings(root=ROOT):
    """Return (offer threshold, automatic handoff threshold, mid-run offer timeout in seconds) for Pi."""
    threshold, _ = load_settings(root)
    data = json.loads((root / 'references/handoff-offer.json').read_text())
    auto = data.get('handoffAutoContextTokens')
    if not isinstance(auto, int) or isinstance(auto, bool) or auto <= threshold:
        raise ValueError('references/handoff-offer.json: handoffAutoContextTokens must be an integer above '
                         'handoffOfferContextTokens')
    timeout = data.get('handoffOfferTimeoutSeconds')
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ValueError('references/handoff-offer.json: handoffOfferTimeoutSeconds must be a positive integer')
    return threshold, auto, timeout


def load_kiro_settings(root=ROOT):
    """Return the context tokens at which Kiro compacts, so its PreCompact hook hands off instead."""
    path = root / 'references/handoff-offer.json'
    if not path.is_file():
        raise ValueError(f'Missing handoff offer settings: {path}')
    tokens = json.loads(path.read_text()).get('handoffKiroContextTokens')
    if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
        raise ValueError('references/handoff-offer.json: handoffKiroContextTokens must be a positive integer')
    return tokens


def find_transcript(pattern):
    matches = sorted(glob.glob(pattern), key=os.path.getmtime)
    if not matches:
        raise ValueError(f'No session transcript matches {pattern}')
    return Path(matches[-1])


def records(path):
    with path.open() as handle:
        for line in handle:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def claude_usage(path):
    tokens = model = None
    for rec in records(path):
        message = rec.get('message')
        if rec.get('type') != 'assistant' or rec.get('isSidechain') or not isinstance(message, dict):
            continue
        usage = message.get('usage')
        if not isinstance(usage, dict) or message.get('model') == '<synthetic>':
            continue
        tokens = sum(usage.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))
        model = message.get('model')
    return tokens, model


def codex_usage(path):
    tokens = model = None
    for rec in records(path):
        payload = rec.get('payload') or {}
        if rec.get('type') == 'turn_context':
            model = payload.get('model') or model
        elif rec.get('type') == 'event_msg' and payload.get('type') == 'token_count':
            last = (payload.get('info') or {}).get('last_token_usage')
            if isinstance(last, dict) and isinstance(last.get('input_tokens'), int):
                tokens = last['input_tokens']
    return tokens, model


def pi_branch(path, session_id):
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


def pi_usage(path, session_id, provider, model):
    edits = {}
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
        parts = [usage.get(key) for key in ('input', 'cacheRead', 'cacheWrite')]
        if any(type(part) is not int or part < 0 for part in parts):
            raise ValueError('Invalid Pi input usage')
        return sum(parts), model
    return None, None


def measure(client, env=os.environ, home=Path.home()):
    if client == 'claude':
        session = env.get('CLAUDE_CODE_SESSION_ID')
        if not session:
            raise ValueError('CLAUDE_CODE_SESSION_ID is not set')
        return claude_usage(find_transcript(f'{home}/.claude/projects/*/{session}.jsonl'))
    if client == 'codex':
        session = env.get('CODEX_THREAD_ID')
        if not session:
            raise ValueError('CODEX_THREAD_ID is not set')
        return codex_usage(find_transcript(f'{home}/.codex/sessions/*/*/*/*{session}*.jsonl'))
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


def decide(tokens, model, threshold, heavy):
    if tokens >= threshold:
        return 'offer_handoff'
    if any(name in model for name in heavy):
        return 'offer_model_switch'
    return 'none'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', choices=('claude', 'codex', 'pi'), required=True)
    args = parser.parse_args()
    try:
        threshold, heavy = load_settings()
        tokens, model = measure(args.client)
        if tokens is None or not model:
            raise ValueError('The transcript has no model call with usage yet')
    except (ValueError, OSError) as exc:
        print(f'context-size: {exc}', file=sys.stderr)
        return 1
    print(json.dumps({'client': args.client, 'tokens': tokens, 'model': model, 'threshold': threshold,
                      'action': decide(tokens, model, threshold, heavy)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
