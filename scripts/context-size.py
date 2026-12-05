#!/usr/bin/env python3
"""Report the running session's context size and the PR-checkpoint offer it calls for.

Both clients record the prompt size of every model call in the session transcript, so the
size is measured, not estimated. references/handoff-offer.json (packaged with the plugin,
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


def measure(client, env=os.environ, home=Path.home()):
    if client == 'claude':
        session = env.get('CLAUDE_CODE_SESSION_ID')
        if not session:
            raise ValueError('CLAUDE_CODE_SESSION_ID is not set')
        return claude_usage(find_transcript(f'{home}/.claude/projects/*/{session}.jsonl'))
    session = env.get('CODEX_THREAD_ID')
    if not session:
        raise ValueError('CODEX_THREAD_ID is not set')
    return codex_usage(find_transcript(f'{home}/.codex/sessions/*/*/*/*{session}*.jsonl'))


def decide(tokens, model, threshold, heavy):
    if tokens >= threshold:
        return 'offer_handoff'
    if any(name in model for name in heavy):
        return 'offer_model_switch'
    return 'none'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', choices=('claude', 'codex'), required=True)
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
