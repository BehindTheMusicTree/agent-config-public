"""Opus and Astra never run above `medium` unless the user asks for more.

The only definition of the capped family: configuration validators call check(), and the Pi handoff extension embeds
FAMILY_PATTERN. A whole name token matches, so aliases, provider-qualified IDs and future versions are covered.
"""
import re

FAMILY_PATTERN = r'(?<![a-z])(opus|astra)(?![a-z])'
CAP = 'medium'
EFFORTS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
_FAMILY = re.compile(FAMILY_PATTERN, re.IGNORECASE)


def exceeds(model: str, effort: str | None) -> bool:
    return effort is not None and bool(_FAMILY.search(model)) and EFFORTS.index(effort) > EFFORTS.index(CAP)


def check(model: str, effort: str | None, where: str) -> None:
    if exceeds(model, effort):
        raise ValueError(f'{where}: {model} must not exceed effort {CAP}, got {effort}')
