# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ULIDs, the ids benchhand makes for projects, worktrees and calls (design-v8.7 §§1, 3).

A project id is read against the ``config/benchhand`` contract, not against :func:`is_ulid`: the contract takes any 26
characters of Crockford's base32, and a project whose ``benchhand.toml`` holds one that starts above 7 stays
openable. The stricter :func:`is_ulid` is for the ids benchhand makes and reads back itself, such as a worktree id."""

from __future__ import annotations

import secrets
import time

import pydantic
from benchhand_contracts.models.config.benchhand_schema import ProjectSettings

__all__ = ["is_project_id", "is_ulid", "new_ulid", "ulid_ms"]

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_CHARS = frozenset(_CROCKFORD)
_ULID_LENGTH = 26
_TIME_CHARS = 10


def new_ulid() -> str:
    """A new ULID: 48 bits of the time in milliseconds, then 80 random bits, in Crockford's base32."""
    value = (time.time_ns() // 1_000_000) << 80 | secrets.randbits(80)
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def is_ulid(text: str) -> bool:
    """Whether ``text`` is a ULID as :func:`new_ulid` writes one: 26 characters of Crockford's base32 whose first
    is at most 7, so its value fits in 128 bits."""
    return len(text) == _ULID_LENGTH and set(text) <= _ULID_CHARS and text[0] in "01234567"


def ulid_ms(text: str) -> int:
    """The time in milliseconds that the ULID ``text``, one :func:`is_ulid` takes, was made at: its first 10
    characters, which hold bits 80 and up, the time's 48 bits under two zero bits."""
    value = 0
    for char in text[:_TIME_CHARS]:
        value = value << 5 | _CROCKFORD.index(char)
    return value


def is_project_id(text: object) -> bool:
    """Whether ``text`` is a project id that the ``config/benchhand`` contract's ``[project] id`` takes."""
    if not isinstance(text, str):
        return False
    try:
        ProjectSettings.model_validate({"id": text})
    except pydantic.ValidationError:
        return False
    return True
