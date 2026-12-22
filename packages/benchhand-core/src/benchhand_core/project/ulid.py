# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ULIDs, the ids benchhand makes for projects, worktrees and calls (design-v8.7 §§1, 3)."""

from __future__ import annotations

import secrets
import time

__all__ = ["is_ulid", "new_ulid"]

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_CHARS = frozenset(_CROCKFORD)
_ULID_LENGTH = 26


def new_ulid() -> str:
    """A new ULID: 48 bits of the time in milliseconds, then 80 random bits, in Crockford's base32."""
    value = (time.time_ns() // 1_000_000) << 80 | secrets.randbits(80)
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def is_ulid(text: str) -> bool:
    """Whether ``text`` is a ULID as :func:`new_ulid` writes one: 26 characters of Crockford's base32 whose first
    is at most 7, so its value fits in 128 bits."""
    return len(text) == _ULID_LENGTH and set(text) <= _ULID_CHARS and text[0] in "01234567"
